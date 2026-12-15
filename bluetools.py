"""
Blue AI Robot System — ENHANCED VERSION v8
==================================================

v8 ENHANCEMENTS (November 2025):
- Compound request parsing ("play jazz and set romantic lights")
- Follow-up correction detection ("no, make it blue" / "louder")
- Smart response caching for repeated queries
- Query complexity estimation for adaptive processing
- Entity extraction (emails, times, numbers, URLs)
- Better action type identification
- Improved context-aware corrections

v7 ENHANCEMENTS:
- Fuzzy matching for artist names (handles typos)
- ConversationState class for better context tracking
- Enhanced error recovery with helpful suggestions
- Utility functions: truncate_text, get_time_ago, safe_json_parse
- Better tool execution wrapper with timing and state tracking

v6 ENHANCEMENTS:
- 200+ music artists, 60+ genres with improved matching
- 50+ light moods/scenes including seasonal, holiday, activity-based
- Enhanced fact extraction: vehicles, medical, languages, skills
- Robust error handling with auto-retry

v5: Cleanup and consolidation
v4: Smart email parameter extraction
v3: Enhanced fact extraction, topic decay
v2: Greeting detection, timer/reminder detection
v1: Camera detection, email/search disambiguation

FILE STRUCTURE:
1. Imports & Configuration (line ~70)
2. Utility Functions (line ~170) - Enhanced in v8
3. Database & Memory (line ~560)  
4. System Prompt (line ~950)
5. Tool Definitions (line ~960)
6. Tool Selector (line ~1050)
7. LLM Client (line ~2650)
8. Music Functions (line ~3050)
9. Vision & Camera (line ~3350)
10. Document Functions (line ~4350)
11. Light Functions (line ~5150)
12. Web Search (line ~5350)
13. Gmail Functions (line ~5650)
14. Main Tool Executor (line ~6000)
15. Legacy Detect Functions (line ~6450)
16. Process With Tools (line ~7200)
17. Flask Routes (line ~8450)
18. Gmail Upgrades (line ~9410)
19. Voice Email Interface (line ~9530)
"""

# ================================================================================
# IMPORTS
# ================================================================================
from __future__ import annotations

# Standard library
import json
import logging
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import pickle
import webbrowser
import random
import hashlib
import base64
import mimetypes
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.mime.base import MIMEBase
from email import encoders
from email.utils import getaddresses

# Where `pass` used to be in an except block: records the error and its
# traceback in data/logs/swallowed.log (once a minute per place), changes
# nothing else. See blue/logs.py.
from blue.logs import swallowed as _swallowed
# Addresses, devices and the secure URL: data/household.json, not the code.
from blue import household as _household

from blue_identity import (
    canonical_family_grounding_lines,
    class_audience,
    canonical_household_reply,
    canonical_identity_reply,
    canonical_robot_relationship_reply,
    canonical_self_state_reply,
    contextual_identity_request_kind,
    identity_conversation_context,
    identity_grounding_note,
    identity_repeats_recent_reply,
    identity_repetition_kind,
    identity_history_problem,
    identity_reply_topics,
    identity_request_kind,
    identity_response_problem,
    is_casual_catch_up,
    is_family_overview_request,
    is_jspace_presence_request,
    is_phantom_correction_ack,
    is_failure_placeholder,
    is_recorded_recall_denial,
    is_self_description_request,
    is_self_state_request,
    is_social_checkin,
    recall_day_asked,
    recalled_evidence_fallback,
    self_state_focus_hint,
    self_state_readout,
    speaks_to_a_class,
    strip_drifted_sentences,
)

# Native-crash visibility: a fault in a C extension (access violation, heap
# corruption) kills the whole process with NO Python traceback — the console
# just drops back to the prompt. faulthandler prints every thread's Python
# stack to stderr on the way down, so the guilty code path is identifiable.
# (The 2026-07-03 Gmail thread-safety crash took three silent deaths to find;
# with this enabled it would have named the thread on the first one.)
import faulthandler
try:
    faulthandler.enable()
except Exception:
    _swallowed()

# When run as a script (python bluetools.py), register this module under its
# import name too, so extracted blue.server.* modules doing `import bluetools`
# get THIS instance instead of executing the whole file a second time (which
# would double every daemon thread and re-init the head hardware).
import sys
if __name__ == "__main__":
    sys.modules.setdefault("bluetools", sys.modules[__name__])

# A log line must never be able to fail a chat turn. Progress messages are
# full of "✓", and on a Windows console or a redirected pipe using the legacy
# cp1252 codepage, printing one raises UnicodeEncodeError from inside the
# request handler — which escapes as a 500 and makes Ohbot say "I'm having
# trouble connecting" for reasons that have nothing to do with the model.
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        _swallowed()

# Third-party
import requests
import threading
from flask import Flask, Response, jsonify, redirect, render_template_string, request, session, url_for
from werkzeug.utils import secure_filename
from googleapiclient.discovery import build
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request

# Visual Memory System (if available)
try:
    from blue_visual_memory import (get_visual_memory, VisualMemory, VISUAL_REF_DIR,
                                    lasting_appearance)
    VISUAL_MEMORY_AVAILABLE = True
    print("[OK] Visual memory system loaded - Blue can now recognize people and places!")
except ImportError:
    VISUAL_MEMORY_AVAILABLE = False
    print("[WARN] Visual memory system not available")

# Face Recognition Engine (OpenCV SFace; degrades gracefully if unavailable)
try:
    from blue.tools import face_engine as FACE_ENGINE
    FACE_RECOGNITION_AVAILABLE = True
    print("[OK] Face engine module loaded - Blue can recognize faces by embedding!")
except Exception as _e:
    FACE_ENGINE = None
    FACE_RECOGNITION_AVAILABLE = False
    print(f"[WARN] Face engine not available: {_e}")

# Enhanced Visual Understanding (if available)
try:
    from blue_visual_understanding import get_visual_understanding, get_enhanced_vision_context
    VISUAL_UNDERSTANDING_AVAILABLE = True
    print("[OK] Enhanced visual understanding loaded - Blue can understand activities and emotions!")
except ImportError:
    VISUAL_UNDERSTANDING_AVAILABLE = False
    print("[WARN] Enhanced visual understanding not available")

# Proactive heartbeat queue (reminders → next inbound response)
try:
    import blue_proactive
    PROACTIVE_QUEUE_AVAILABLE = True
    print("[OK] Proactive queue loaded - Blue can surface reminders on next turn")
except ImportError as e:
    PROACTIVE_QUEUE_AVAILABLE = False
    print(f"[WARN] Proactive queue not available: {e}")

# Scholarly research — academic journal search wired to the Laurier library
# (Omni discovery + OpenAlex/Crossref/Unpaywall; full text via libproxy)
try:
    from blue.tools.scholar import (
        execute_scholar_search, execute_get_paper, execute_read_paper,
        library_account_status,
    )
    SCHOLAR_AVAILABLE = True
    print(f"[OK] Scholar tools loaded - Laurier library search ready! "
          f"(library account: {library_account_status()})")
except ImportError as e:
    SCHOLAR_AVAILABLE = False
    print(f"[WARN] Scholar tools not available: {e}")

# Three optional modules were probed for here (blue_proactive_assistance,
# blue_academic_assistant, blue_context_awareness). None ever existed in this
# repository, so their five tool schemas were filtered out at every start and
# their handlers could not run; removed 2026-11-16.

# ================================================================================
# LOGGING (single source)
# ================================================================================


def setup_logger(name: str = "blue", level: str = "INFO") -> logging.Logger:
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("[%(levelname)s] %(asctime)s - %(message)s"))
        logger.addHandler(handler)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    return logger

log = setup_logger(level=os.environ.get("LOG_LEVEL", "INFO"))

# ================================================================================
# UTILITY FUNCTIONS - v8 ENHANCED
# ================================================================================

def parse_compound_request(message: str) -> List[Dict[str, Any]]:
    """
    Parse compound requests into individual actions.
    v8 ENHANCEMENT: Handle "play jazz and turn on relaxing lights" as two actions.
    
    Returns list of {action, query, priority} dicts.
    """
    msg_lower = message.lower().strip()
    actions = []
    
    # Compound connectors
    connectors = [' and ', ' then ', ' also ', ' plus ', ', and ', ' & ']
    
    # Check if this is a compound request
    has_connector = any(conn in msg_lower for conn in connectors)
    
    if not has_connector:
        return []  # Not a compound request
    
    # Split on connectors
    parts = [msg_lower]
    for conn in connectors:
        new_parts = []
        for part in parts:
            new_parts.extend(part.split(conn))
        parts = new_parts
    
    # Clean and analyze each part
    for i, part in enumerate(parts):
        part = part.strip()
        if len(part) < 3:
            continue
            
        action_type = _identify_action_type(part)
        if action_type:
            actions.append({
                'action': action_type,
                'query': part,
                'priority': i,
                'original': part
            })
    
    return actions if len(actions) > 1 else []


def _identify_action_type(text: str) -> Optional[str]:
    """Identify the action type from a text fragment."""
    text = text.lower()
    
    # Music
    if any(w in text for w in ['play', 'put on', 'listen to', 'queue']):
        if any(w in text for w in ['music', 'song', 'jazz', 'rock', 'pop', 'by ']):
            return 'play_music'
    
    # Lights
    if any(w in text for w in ['light', 'lamp', 'bright', 'dim']):
        if any(w in text for w in ['turn', 'set', 'make', 'switch']):
            return 'control_lights'
        if any(w in text for w in ['mood', 'scene', 'party', 'relax', 'romantic']):
            return 'control_lights'
    
    # Music control
    if any(w in text for w in ['pause', 'stop', 'skip', 'next', 'volume', 'louder', 'quieter']):
        return 'control_music'
    
    # Weather
    if 'weather' in text:
        return 'get_weather'
    
    # Email
    if 'email' in text or 'inbox' in text:
        if any(w in text for w in ['send', 'write', 'compose']):
            return 'send_gmail'
        if any(w in text for w in ['check', 'read', 'show']):
            return 'read_gmail'
        if any(w in text for w in ['reply', 'respond']):
            return 'reply_gmail'
    
    # Camera
    if any(w in text for w in ['see', 'look', 'photo', 'camera', 'picture']):
        return 'capture_camera'
    
    # Timer
    if any(w in text for w in ['timer', 'remind', 'alarm']):
        return 'set_timer'
    
    return None


def detect_follow_up_correction(message: str, context: Dict) -> Optional[Dict[str, Any]]:
    """
    Detect if user is correcting or refining a previous request.
    v8 ENHANCEMENT: Handle "no, the blue one" or "actually make it louder"
    
    Returns correction info or None.
    """
    msg_lower = message.lower().strip()
    
    # Correction indicators
    correction_starters = [
        'no ', 'not ', 'actually ', 'i meant ', 'i mean ', 'sorry ', 
        'wait ', 'change ', 'make it ', 'instead ', 'rather ', 'wrong '
    ]
    
    is_correction = any(msg_lower.startswith(s) for s in correction_starters)
    
    # Also check for short corrections
    if len(msg_lower.split()) <= 4:
        short_corrections = ['the other', 'different', 'louder', 'quieter', 'brighter', 
                           'dimmer', 'faster', 'slower', 'more', 'less']
        if any(c in msg_lower for c in short_corrections):
            is_correction = True
    
    if not is_correction:
        return None
    
    # Determine what's being corrected
    last_tool = context.get('last_tool_used')
    last_result = context.get('last_tool_result', '')
    
    correction = {
        'is_correction': True,
        'original_tool': last_tool,
        'correction_type': 'unknown',
        'new_value': None
    }
    
    # Light corrections
    if last_tool == 'control_lights' or any(w in msg_lower for w in ['light', 'bright', 'dim', 'color']):
        correction['correction_type'] = 'lights'
        # Extract new color/brightness
        colors = ['red', 'blue', 'green', 'yellow', 'purple', 'orange', 'white', 'pink', 'warm', 'cool']
        for color in colors:
            if color in msg_lower:
                correction['new_value'] = color
                break
        if 'brighter' in msg_lower:
            correction['new_value'] = 'brighter'
        elif 'dimmer' in msg_lower or 'darker' in msg_lower:
            correction['new_value'] = 'dimmer'
    
    # Music corrections
    elif last_tool in ['play_music', 'control_music'] or any(w in msg_lower for w in ['music', 'song', 'volume']):
        correction['correction_type'] = 'music'
        if 'louder' in msg_lower:
            correction['new_value'] = 'volume_up'
        elif 'quieter' in msg_lower or 'softer' in msg_lower:
            correction['new_value'] = 'volume_down'
        elif 'different' in msg_lower or 'other' in msg_lower:
            correction['new_value'] = 'skip'
    
    return correction


def detect_camera_capture_intent(message: str) -> bool:
    """Detect if user wants to capture a camera image (what do you see?)."""
    msg_lower = message.lower().replace("’", "'")

    # Statements ABOUT the scene and negated instructions are not capture
    # requests. Live 2026-07-12: "That is what's in front of you right now"
    # (confirming Blue's own description) and "There's no need to describe
    # what's in front of you" each re-fired the camera and got the room
    # described right back.
    if re.search(r"\b(?:no need|don'?t|do not|stop|never|quit|enough|without)\b"
                 r"[^.!?]{0,50}\b(?:describ\w*|look\w*|captur\w*|photo\w*|"
                 r"picture\w*|camera|see|view)\b", msg_lower):
        return False
    if re.search(r"\b(?:that(?:'s| is)|this is|it(?:'s| is)|here(?:'s| is))\s+"
                 r"(?:exactly\s+)?what(?:'s| is)?\b", msg_lower):
        return False

    # Primary camera capture triggers
    camera_triggers = [
        'what do you see',
        'what can you see',
        'what are you seeing',
        'what you see',
        "what's in front of you",
        'what is in front of you',
        'look in front of you',
        'see in front of you',
        'take a photo',
        'take a picture',
        'capture image',
        'capture photo',
        'show me what you see',
        'look around',
        'what are you looking at',
        'describe what you see',
        "what's happening right now",
        'what is happening right now',
        'show me your view',
        'use the camera',
        'use your camera',
        'camera photo',
        'camera picture',
        'see right now',
        'looking at right now',
        'do you see anything',
        'can you see anything',
        # View-control phrasings: aim the head / zoom before the shot
        'zoom in', 'zoom into', 'look closer', 'closer look',
        "what's on your left", "what's on your right",
        "what's to your left", "what's to your right",
        'what is on your left', 'what is on your right',
        'what is to your left', 'what is to your right',
        'look up and', 'look down and', 'look left and', 'look right and',
        'look to your left and', 'look to your right and',
    ]

    # Check for any trigger phrases
    return any(trigger in msg_lower for trigger in camera_triggers)


def smart_cache_key(query: str, tool: str = "") -> str:
    """Generate a smart cache key for query deduplication."""
    import hashlib
    # Normalize the query
    normalized = query.lower().strip()
    # Remove filler words
    fillers = ['please', 'can you', 'could you', 'would you', 'hey', 'blue', 'hi', 'hello']
    for filler in fillers:
        normalized = normalized.replace(filler, '')
    normalized = ' '.join(normalized.split())  # Normalize whitespace
    
    key_input = f"{tool}:{normalized}"
    return hashlib.md5(key_input.encode()).hexdigest()[:16]


# Response cache for repeated queries (5 minute TTL)
_response_cache: Dict[str, Tuple[float, str]] = {}
_RESPONSE_CACHE_TTL = 300  # 5 minutes


def get_cached_response(cache_key: str) -> Optional[str]:
    """Get cached response if still valid."""
    import time
    if cache_key in _response_cache:
        timestamp, response = _response_cache[cache_key]
        if time.time() - timestamp < _RESPONSE_CACHE_TTL:
            return response
        else:
            del _response_cache[cache_key]
    return None


def cache_response(cache_key: str, response: str):
    """Cache a response."""
    import time
    _response_cache[cache_key] = (time.time(), response)
    # Prune old entries
    if len(_response_cache) > 100:
        cutoff = time.time() - _RESPONSE_CACHE_TTL
        keys_to_delete = [k for k, (t, _) in _response_cache.items() if t < cutoff]
        for k in keys_to_delete:
            del _response_cache[k]


def estimate_query_complexity(message: str) -> str:
    """
    Estimate query complexity to adjust processing.
    Returns: 'simple', 'medium', 'complex'
    """
    msg_lower = message.lower()
    word_count = len(message.split())
    
    # Simple: greetings, single commands
    if word_count <= 5:
        return 'simple'
    
    # Complex: multiple actions, detailed requests
    compound_signals = [' and ', ' then ', ' also ', ' after ', ' before ']
    if any(s in msg_lower for s in compound_signals):
        return 'complex'
    
    # Complex: questions requiring research
    research_signals = ['explain', 'compare', 'difference between', 'how does', 'why does', 'analysis']
    if any(s in msg_lower for s in research_signals):
        return 'complex'
    
    # Medium: typical requests
    if word_count <= 15:
        return 'medium'
    
    return 'complex'


def extract_entities(message: str) -> Dict[str, List[str]]:
    """
    Extract named entities from message.
    v8 ENHANCEMENT: Better entity extraction for personalization.
    """
    entities = {
        'people': [],
        'places': [],
        'times': [],
        'numbers': [],
        'emails': [],
        'urls': []
    }
    
    # Email addresses
    email_pattern = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'
    entities['emails'] = re.findall(email_pattern, message)
    
    # URLs
    url_pattern = r'https?://[^\s]+'
    entities['urls'] = re.findall(url_pattern, message)
    
    # Times
    time_patterns = [
        r'\d{1,2}:\d{2}(?:\s*[ap]m)?',
        r'\d{1,2}\s*(?:am|pm)',
        r'(?:noon|midnight|morning|afternoon|evening|night)',
        r'(?:today|tomorrow|yesterday)',
        r'(?:monday|tuesday|wednesday|thursday|friday|saturday|sunday)',
    ]
    for pattern in time_patterns:
        matches = re.findall(pattern, message.lower())
        entities['times'].extend(matches)
    
    # Numbers
    number_pattern = r'\b\d+(?:\.\d+)?\b'
    entities['numbers'] = re.findall(number_pattern, message)
    
    return entities


def fuzzy_match(query: str, targets: List[str], threshold: float = 0.75) -> Optional[str]:
    """
    Find the best fuzzy match for a query in a list of targets.
    Uses simple similarity ratio - no external dependencies.
    
    Args:
        query: The search string
        targets: List of possible matches
        threshold: Minimum similarity (0.0 to 1.0)
    
    Returns:
        Best matching target or None if no good match
    """
    if not query or not targets:
        return None
    
    query_lower = query.lower().strip()
    
    # Exact match first
    for target in targets:
        if query_lower == target.lower():
            return target
    
    # Substring match
    for target in targets:
        if query_lower in target.lower() or target.lower() in query_lower:
            return target
    
    # Similarity matching
    best_match = None
    best_score = 0.0
    
    for target in targets:
        score = _string_similarity(query_lower, target.lower())
        if score > best_score and score >= threshold:
            best_score = score
            best_match = target
    
    return best_match


def _string_similarity(s1: str, s2: str) -> float:
    """Calculate string similarity using character-based comparison."""
    if not s1 or not s2:
        return 0.0
    if s1 == s2:
        return 1.0
    
    # Simple Jaccard-like similarity on character bigrams
    def get_bigrams(s):
        return set(s[i:i+2] for i in range(len(s) - 1)) if len(s) > 1 else {s}
    
    b1 = get_bigrams(s1)
    b2 = get_bigrams(s2)
    
    intersection = len(b1 & b2)
    union = len(b1 | b2)
    
    return intersection / union if union > 0 else 0.0


def normalize_artist_name(name: str) -> str:
    """Normalize artist name for matching."""
    if not name:
        return ""
    
    # Common replacements
    replacements = {
        '&': 'and',
        '+': 'and',
        ' - ': ' ',
        "'s": 's',
        '"': '',
    }
    
    result = name.lower().strip()
    for old, new in replacements.items():
        result = result.replace(old, new)
    
    # Remove "the " prefix for matching
    if result.startswith('the '):
        result = result[4:]
    
    return result


def safe_json_parse(text: str, default: Any = None) -> Any:
    """Safely parse JSON with fallback."""
    if not text:
        return default
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return default


def truncate_text(text: str, max_length: int = 100, suffix: str = "...") -> str:
    """Truncate text to max length with suffix."""
    if not text or len(text) <= max_length:
        return text or ""
    return text[:max_length - len(suffix)] + suffix


def extract_quoted_text(text: str) -> List[str]:
    """Extract all quoted strings from text."""
    import re
    # Match double and single quotes
    patterns = [
        r'"([^"]+)"',
        r"'([^']+)'",
    ]
    results = []
    for pattern in patterns:
        results.extend(re.findall(pattern, text))
    return results


def get_time_ago(timestamp: float) -> str:
    """Convert timestamp to human-readable 'time ago' string."""
    import time
    diff = time.time() - timestamp
    
    if diff < 60:
        return "just now"
    elif diff < 3600:
        mins = int(diff / 60)
        return f"{mins} minute{'s' if mins != 1 else ''} ago"
    elif diff < 86400:
        hours = int(diff / 3600)
        return f"{hours} hour{'s' if hours != 1 else ''} ago"
    elif diff < 604800:
        days = int(diff / 86400)
        return f"{days} day{'s' if days != 1 else ''} ago"
    else:
        weeks = int(diff / 604800)
        return f"{weeks} week{'s' if weeks != 1 else ''} ago"


class ConversationState:
    """
    Track conversation state for better context awareness.
    v8 ENHANCED: More tracking, pattern learning, and suggestions.
    """
    
    def __init__(self):
        self.last_tool_used: Optional[str] = None
        self.last_tool_result: Optional[str] = None
        self.last_tool_args: Optional[Dict] = None
        self.pending_confirmation: Optional[str] = None
        self.topic_stack: List[str] = []
        self.user_corrections: List[Dict] = []
        self.successful_patterns: Dict[str, int] = {}
        self.failed_patterns: Dict[str, int] = {}
        self.tool_sequence: List[str] = []  # Track tool order
        self.last_query: str = ""
        self.query_count: int = 0
        self.session_start: float = __import__('time').time()
        self.recent_phrases: List[str] = []  # Short text snippets used recently
    
    def record_tool_use(self, tool_name: str, success: bool, pattern: str = "", args: Dict = None):
        """Record tool usage for learning."""
        self.last_tool_used = tool_name
        self.last_tool_args = args or {}
        self.tool_sequence.append(tool_name)
        if len(self.tool_sequence) > 20:
            self.tool_sequence.pop(0)
        
        if pattern:
            if success:
                self.successful_patterns[pattern] = self.successful_patterns.get(pattern, 0) + 1
            else:
                self.failed_patterns[pattern] = self.failed_patterns.get(pattern, 0) + 1
    
    def push_topic(self, topic: str):
        """Add a topic to the stack."""
        if topic and (not self.topic_stack or self.topic_stack[-1] != topic):
            self.topic_stack.append(topic)
            if len(self.topic_stack) > 10:
                self.topic_stack.pop(0)
    
    def get_current_topic(self) -> Optional[str]:
        """Get the most recent topic."""
        return self.topic_stack[-1] if self.topic_stack else None
    
    def record_correction(self, original: str, corrected: str):
        """Record user corrections for learning."""
        self.user_corrections.append({
            'original': original,
            'corrected': corrected,
            'timestamp': __import__('time').time()
        })
        if len(self.user_corrections) > 50:
            self.user_corrections.pop(0)
    
    def record_query(self, query: str):
        """Record a new query."""
        self.last_query = query
        self.query_count += 1
    
    def get_common_tool_pairs(self) -> List[Tuple[str, str]]:
        """Get commonly used tool pairs (for compound request optimization)."""
        pairs = {}
        for i in range(len(self.tool_sequence) - 1):
            pair = (self.tool_sequence[i], self.tool_sequence[i+1])
            pairs[pair] = pairs.get(pair, 0) + 1
        
        # Return top 3 most common pairs
        sorted_pairs = sorted(pairs.items(), key=lambda x: x[1], reverse=True)
        return [pair for pair, count in sorted_pairs[:3] if count > 1]
    
    def get_session_stats(self) -> Dict[str, Any]:
        """Get session statistics."""
        import time
        return {
            'duration_minutes': (time.time() - self.session_start) / 60,
            'query_count': self.query_count,
            'tools_used': len(set(self.tool_sequence)),
            'most_used_tools': self._get_tool_frequency(),
            'corrections_made': len(self.user_corrections)
        }
    
    def _get_tool_frequency(self) -> Dict[str, int]:
        """Get tool usage frequency."""
        freq = {}
        for tool in self.tool_sequence:
            freq[tool] = freq.get(tool, 0) + 1
        return dict(sorted(freq.items(), key=lambda x: x[1], reverse=True)[:5])
    
    def suggest_next_action(self) -> Optional[str]:
        """Suggest next action based on patterns."""
        if not self.last_tool_used:
            return None
        
        # Check common pairs
        pairs = self.get_common_tool_pairs()
        for first, second in pairs:
            if first == self.last_tool_used:
                return f"You often use {second} after {first}. Would you like me to do that?"
        
        return None


# One state per conversation: the chat window it is in and the robot talking.
# It was a single global until 2026-12-15, so "no, make it blue" in one
# window could correct the tool another window had just used, and the
# no-repeat filter dropped sentences Blue had said to someone else entirely
# (Hexia to Vilda, say) from a reply to Alex.
_CONVERSATION_STATES: Optional[Dict[tuple, ConversationState]] = None  # an OrderedDict
_CONVERSATION_STATES_MAX = 64
_CONVERSATION_STATES_LOCK = threading.Lock()


def _conversation_key() -> tuple:
    try:
        window = _chat_window()
    except Exception:
        window = ""
    try:
        robot = _active_chat_robot()
    except Exception:
        robot = "blue"
    return (window or "", (robot or "blue").strip().lower())


def get_conversation_state(key: Optional[tuple] = None) -> ConversationState:
    """The state of the conversation this request belongs to."""
    global _CONVERSATION_STATES
    from collections import OrderedDict
    key = key or _conversation_key()
    with _CONVERSATION_STATES_LOCK:
        if _CONVERSATION_STATES is None:
            _CONVERSATION_STATES = OrderedDict()
        state = _CONVERSATION_STATES.get(key)
        if state is None:
            state = _CONVERSATION_STATES[key] = ConversationState()
            while len(_CONVERSATION_STATES) > _CONVERSATION_STATES_MAX:
                _CONVERSATION_STATES.popitem(last=False)
        else:
            _CONVERSATION_STATES.move_to_end(key)
        return state


def latest_conversation_state() -> ConversationState:
    """Whichever conversation was active most recently (for /stats)."""
    with _CONVERSATION_STATES_LOCK:
        if _CONVERSATION_STATES:
            return next(reversed(_CONVERSATION_STATES.values()))
    return get_conversation_state(("", "blue"))


def validate_response_quality(response: str, query: str) -> Dict[str, Any]:
    """
    Validate response quality and provide improvement suggestions.
    v7 ENHANCEMENT: Better response quality checking.
    """
    issues = []
    score = 100
    
    # Check for empty or very short response
    if not response or len(response.strip()) < 10:
        issues.append("Response is too short")
        score -= 30
    
    # Check for error indicators
    error_phrases = ['error', 'failed', 'could not', 'unable to', 'something went wrong']
    if any(phrase in response.lower() for phrase in error_phrases):
        issues.append("Response contains error indicators")
        score -= 20
    
    # Check for hallucination indicators (claiming to have searched without using tools)
    hallucination_phrases = ['i searched', 'according to my search', 'i found that', 'my research shows']
    if any(phrase in response.lower() for phrase in hallucination_phrases):
        if 'web_search' not in str(get_conversation_state().last_tool_used):
            issues.append("Possible hallucination - claims search without tool use")
            score -= 25
    
    # Check for repetition - Enhanced detection
    sentences = response.split('.')
    unique_sentences = set(s.strip().lower() for s in sentences if s.strip())
    if len(sentences) > 3 and len(unique_sentences) < len(sentences) * 0.85:
        issues.append("Response contains repetitive content")
        score -= 20

    # Check for repeated phrases (3+ words)
    words = response.lower().split()
    phrases_seen = set()
    repeated_phrases = []
    for i in range(len(words) - 2):
        phrase = ' '.join(words[i:i+3])
        if phrase in phrases_seen:
            repeated_phrases.append(phrase)
        phrases_seen.add(phrase)

    if repeated_phrases:
        issues.append(f"Repeated phrases detected: {len(repeated_phrases)} instances")
        score -= min(30, len(repeated_phrases) * 5)

    # Check for repetitive sentence starters
    sentence_starts = [s.strip().lower()[:15] for s in sentences if s.strip() and len(s.strip()) > 15]
    if len(sentence_starts) != len(set(sentence_starts)):
        issues.append("Multiple sentences start the same way")
        score -= 15
    
    # Check if response addresses the query
    query_words = set(query.lower().split())
    response_words = set(response.lower().split())
    overlap = len(query_words & response_words) / len(query_words) if query_words else 0
    if overlap < 0.2 and len(query_words) > 2:
        issues.append("Response may not address the query directly")
        score -= 10
    
    return {
        'score': max(0, score),
        'issues': issues,
        'is_valid': score >= 50
    }


def clean_response_text(text: str) -> str:
    """Clean up response text for better presentation."""
    if not text:
        return ""

    # Remove excessive whitespace
    import re
    text = re.sub(r'\n{3,}', '\n\n', text)
    text = re.sub(r' {2,}', ' ', text)

    # Remove common artifacts
    artifacts = ['```json', '```', '{"', '"}']
    for artifact in artifacts:
        if text.startswith(artifact) or text.endswith(artifact):
            text = text.strip(artifact)

    return text.strip()


def check_response_against_history(response: str, conversation_messages: List[Dict]) -> Dict:
    """
    Check if a response is too similar to recent assistant messages.
    Returns dict with 'is_duplicate' (bool) and 'similarity_score' (float).
    """
    from difflib import SequenceMatcher

    # Get last 5 assistant messages
    recent_responses = []
    for msg in reversed(conversation_messages):
        if msg.get('role') == 'assistant' and msg.get('content'):
            recent_responses.append(msg['content'])
            if len(recent_responses) >= 5:
                break

    if not recent_responses:
        return {'is_duplicate': False, 'similarity_score': 0.0, 'issues': []}

    # Normalize response for comparison — truncate to 300 chars to keep SequenceMatcher fast
    _normalize_re = re.compile(r'[^\w\s]')
    _whitespace_re = re.compile(r'\s+')

    def normalize(text):
        text = _normalize_re.sub('', text.lower())
        text = _whitespace_re.sub(' ', text)
        return text.strip()[:300]

    normalized_response = normalize(response)
    max_similarity = 0.0
    issues = []

    for prev_response in recent_responses:
        normalized_prev = normalize(prev_response)

        # Check for exact phrase matches first (fast)
        if len(normalized_response) > 20 and normalized_response in normalized_prev:
            issues.append("Exact duplicate of previous response")
            return {'is_duplicate': True, 'similarity_score': 1.0, 'issues': issues}

        # Calculate similarity using SequenceMatcher (on truncated text)
        similarity = SequenceMatcher(None, normalized_response, normalized_prev).ratio()
        max_similarity = max(max_similarity, similarity)

        if similarity > 0.85:
            issues.append(f"Very similar to recent response (similarity: {similarity:.2f})")

    is_duplicate = max_similarity > 0.85

    return {
        'is_duplicate': is_duplicate,
        'similarity_score': max_similarity,
        'issues': issues
    }


def extract_action_from_query(query: str) -> Dict[str, Any]:
    """
    Extract the intended action and parameters from a user query.
    v7 ENHANCEMENT: Better query understanding.
    """
    query_lower = query.lower().strip()
    
    # Action patterns with their tool mappings
    action_patterns = {
        'play_music': [r'^play\s+(.+)', r'^put on\s+(.+)', r'^listen to\s+(.+)'],
        'control_lights': [r'^turn (on|off)\s+(.+)?lights?', r'^set lights? to\s+(.+)', r'^(\w+) mode for lights'],
        'web_search': [r'^search (?:for\s+)?(.+)', r'^google\s+(.+)', r'^look up\s+(.+)'],
        'read_gmail': [r'^check (?:my )?email', r'^read (?:my )?email', r'^show (?:my )?inbox'],
        'send_gmail': [r'^send (?:an )?email to\s+(.+)', r'^email\s+(\S+@\S+)'],
        'get_weather': [r'^weather (?:in\s+)?(.+)?', r'^what\'?s the weather'],
        'capture_camera': [r'^what do you see', r'^take a photo', r'^look around'],
    }
    
    for tool, patterns in action_patterns.items():
        for pattern in patterns:
            match = re.search(pattern, query_lower)
            if match:
                return {
                    'action': tool,
                    'params': match.groups() if match.groups() else None,
                    'confidence': 0.9,
                    'raw_match': match.group(0)
                }
    
    return {
        'action': None,
        'params': None,
        'confidence': 0.0,
        'raw_match': None
    }


# ================================================================================

# --- Document storage configuration ---
DOCUMENTS_FOLDER = os.environ.get("DOCUMENTS_DIR", os.path.join(os.getcwd(), "documents"))
CAMERA_FOLDER = os.environ.get("CAMERA_DIR", os.path.join(os.getcwd(), "camera_captures"))
os.makedirs(DOCUMENTS_FOLDER, exist_ok=True)
os.makedirs(CAMERA_FOLDER, exist_ok=True)

# CONFIG (single source)
# ================================================================================

# Core facts DB
BLUE_FACTS_DB = os.environ.get("BLUE_FACTS_DB", "data/blue.db")
BLUE_FACTS: Dict[str, str] = {}

# Model/API (left as env-driven to match your runtime)
MAX_TOKENS = int(os.environ.get("MAX_TOKENS", "4096"))

# Conversation context (resolved the previous inconsistencies; default 40)
MAX_CONTEXT_MESSAGES = int(os.environ.get("MAX_CONTEXT_MESSAGES", "40"))

# Files
UPLOAD_FOLDER = Path(os.environ.get("UPLOAD_FOLDER", "uploads"))
MAX_FILE_SIZE = 16 * 1024 * 1024  # 16MB
ALLOWED_EXTENSIONS = {'bmp', 'csv', 'doc', 'docx', 'gif', 'html', 'jpeg', 'jpg', 'json', 'md', 'pdf', 'png', 'pptx', 'rtf', 'tiff', 'txt', 'webp', 'xlsx', 'xml'}

# DB (conversations)
CONVERSATION_DB = os.environ.get("CONVERSATION_DB", "data/conversations.db")

# Gmail scopes — unified so read/label/send/compose all work
GMAIL_SCOPES = [
    "https://www.googleapis.com/auth/gmail.modify",
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/gmail.compose",
]
# ================================================================================
# BLUE CORE MEMORY SYSTEM - IMPROVED VERSION
# ================================================================================

try:
    from blue_memory_improved import get_memory_system
    memory_system = get_memory_system()
    ENHANCED_MEMORY_AVAILABLE = True
    print("[OK] Enhanced memory system loaded - Blue will remember better!")
except ImportError as e:
    ENHANCED_MEMORY_AVAILABLE = False
    memory_system = None
    print(f"[WARN] Enhanced memory not available: {e}")
    print("[WARN] Using legacy memory system")


_facts_cache = {"data": None, "timestamp": 0}
_FACTS_CACHE_TTL = 30  # seconds - facts don't change that often

def load_blue_facts(db_path: str = BLUE_FACTS_DB) -> Dict[str, str]:
    """Load facts using improved memory system if available. Cached for speed."""
    import time as _time
    now = _time.time()
    if _facts_cache["data"] is not None and (now - _facts_cache["timestamp"]) < _FACTS_CACHE_TTL:
        return _facts_cache["data"]

    if ENHANCED_MEMORY_AVAILABLE and memory_system:
        result = memory_system.load_facts()
        _facts_cache["data"] = result
        _facts_cache["timestamp"] = now
        return result

    # Fallback to legacy system
    facts: Dict[str, str] = {}
    try:
        if not os.path.exists(db_path):
            log.warning(f"[MEM] facts DB not found: {db_path}")
            return facts
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute("SELECT fact_key, values_concat FROM facts_top").fetchall()
        for r in rows:
            facts[r["fact_key"]] = r["values_concat"]
    except Exception as e:
        log.warning(f"[MEM] failed to load facts: {e}")
    finally:
        try:
            conn.close()
        except Exception:
            _swallowed()
    if facts:
        log.info(f"[MEM] loaded {len(facts)} core facts from {db_path}")
    _facts_cache["data"] = facts
    _facts_cache["timestamp"] = now
    return facts


def invalidate_facts_cache():
    """Call after saving new facts to refresh cache on next load."""
    _facts_cache["data"] = None
    _facts_cache["timestamp"] = 0

def _facts_block() -> str:
    items: List[str] = []
    # Get fresh facts if enhanced memory is available
    facts = load_blue_facts() if ENHANCED_MEMORY_AVAILABLE else BLUE_FACTS
    
    def add(label: str, key: str) -> None:
        v = facts.get(key)
        if v:
            items.append(f"{label}: {v}")
    for label, key in [
        ("Name", "name"),
        ("Identity", "identity"),
        ("Created by", "created_by"),
        ("Original form", "original_form"),
        ("Upgraded by", "upgraded_by"),
        ("Privacy", "privacy"),
        ("Physical features", "physical_features"),
        ("Tools", "tool"),
        ("Has memory", "has_memory"),
        ("Moods", "mood"),
    ]:
        add(label, key)
    return " | ".join(items)



def save_blue_facts(facts: Dict[str, str], db_path: str = None,
                    age_moves_birthdate: bool = False) -> bool:
    """Save facts using improved memory system if available."""
    global BLUE_FACTS
    BLUE_FACTS.update(facts)
    invalidate_facts_cache()
    
    if ENHANCED_MEMORY_AVAILABLE and memory_system:
        return memory_system.save_facts(
            facts, age_moves_birthdate=age_moves_birthdate)
    
    # Fallback to legacy system
    if db_path is None:
        db_path = BLUE_FACTS_DB
    
    try:
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        conn = sqlite3.connect(db_path)
        cursor = conn.cursor()
        
        # Create table if needed
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS facts_top (
                fact_key TEXT PRIMARY KEY,
                values_concat TEXT,
                last_updated TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        
        # Save facts
        saved_count = 0
        for fact_key, values_concat in facts.items():
            cursor.execute("""
                INSERT INTO facts_top (fact_key, values_concat, last_updated)
                VALUES (?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(fact_key) DO UPDATE SET
                    values_concat = excluded.values_concat,
                    last_updated = CURRENT_TIMESTAMP
            """, (fact_key, values_concat))
            saved_count += 1
        
        conn.commit()
        conn.close()
        log.info(f"[MEM] Saved {saved_count} facts to database")
        return True
    except Exception as e:
        log.error(f"[MEM] Failed to save facts: {e}")
        return False


def extract_and_save_facts(messages: list) -> bool:
    """Extract facts from conversation and save to database."""
    # Try enhanced system first
    if ENHANCED_MEMORY_AVAILABLE and memory_system:
        try:
            return memory_system.extract_and_save_facts(messages)
        except Exception as e:
            log.warning(f"[MEM] Enhanced extraction failed, using legacy: {e}")
    
    # Fallback to legacy extraction
    if not messages:
        return False
    
    import re
    facts_to_save = {}
    
    for msg in messages:
        if msg.get('role') not in ['user', 'assistant']:
            continue
        
        content = msg.get('content', '')
        content_lower = content.lower()
        
        if len(content) < 10 or content.strip().startswith(('{', '[', '```', 'import ')):
            continue
        
        # === NAME EXTRACTION ===
        name_patterns = [
            r"my name is ([A-Z][a-z]+(?:\s+[A-Z][a-z]+)*)",
            r"i'?m ([A-Z][a-z]+)(?:\s|,|\.|$)",
            r"call me ([A-Z][a-z]+)",
            r"this is ([A-Z][a-z]+) speaking",
            r"it'?s ([A-Z][a-z]+) here"
        ]
        for pattern in name_patterns:
            match = re.search(pattern, content)
            if match:
                name = match.group(1).strip()
                if 2 <= len(name) <= 30 and name.replace(' ', '').isalpha():
                    facts_to_save['user_name'] = name
                    log.info(f"[MEM] Learned name: {name}")
                    break
        
        # === LOCATION EXTRACTION ===
        location_patterns = [
            r"i live in ([A-Z][a-zA-Z\s,]+?)(?:\.|,|$|\sand\s|\swith\s)",
            r"i'?m (?:from|in|based in) ([A-Z][a-zA-Z\s]+?)(?:\.|,|$)",
            r"my (?:city|town|home) is ([A-Z][a-zA-Z\s]+)",
            r"we live in ([A-Z][a-zA-Z\s,]+?)(?:\.|,|$)"
        ]
        for pattern in location_patterns:
            match = re.search(pattern, content)
            if match:
                location = match.group(1).strip().rstrip('.,;')
                if 2 <= len(location) <= 50:
                    facts_to_save['location'] = location
                    log.info(f"[MEM] Learned location: {location}")
                    break
        
        # === WORK/EDUCATION ===
        work_patterns = [
            (r"i (?:work|teach) at ([A-Z][a-zA-Z\s&.]+?)(?:\.|,|$)", 'workplace'),
            (r"i work for ([A-Z][a-zA-Z\s&]+?)(?:\.|,|$)", 'workplace'),
            (r"i'?m (?:a|an) ([a-z][a-z\s]+(?:teacher|professor|engineer|developer|doctor|scientist|artist|writer|designer|manager|director))", 'occupation'),
            (r"i studied (?:at )?([A-Z][a-zA-Z\s&]+?)(?:\.|,|$)", 'education'),
            (r"i graduated from ([A-Z][a-zA-Z\s&]+?)(?:\.|,|$)", 'education'),
            (r"i run ([A-Z][a-zA-Z\s&]+?)(?:\.|,|$)", 'business'),
            (r"my company is ([A-Z][a-zA-Z\s&]+?)(?:\.|,|$)", 'business')
        ]
        for pattern, key in work_patterns:
            match = re.search(pattern, content)
            if match:
                value = match.group(1).strip().rstrip('.,;')
                if 2 <= len(value) <= 100:
                    facts_to_save[key] = value
                    log.info(f"[MEM] Learned {key}: {value}")
        
        # === FAMILY EXTRACTION ===
        family_relations = ['partner', 'wife', 'husband', 'spouse', 'daughter', 'son', 'child', 
                           'mother', 'father', 'mom', 'dad', 'brother', 'sister', 'girlfriend', 'boyfriend']
        for relation in family_relations:
            patterns = [
                rf"my {relation}(?:'s name)? is ([A-Z][a-z]+)",
                rf"my {relation},? ([A-Z][a-z]+)",
                rf"(?:this is |meet )?my {relation} ([A-Z][a-z]+)"
            ]
            for pattern in patterns:
                match = re.search(pattern, content)
                if match:
                    name = match.group(1).strip()
                    if 2 <= len(name) <= 30 and name.isalpha():
                        facts_to_save[f'{relation}_name'] = name
                        log.info(f"[MEM] Learned {relation}: {name}")
                        break
        
        # Multiple children (e.g., "my daughters are Emmy, Athena, and Vilda")
        if re.search(r"my (?:daughters?|sons?|children|kids) (?:are|named) ", content_lower):
            match = re.search(r"my (?:daughters?|sons?|children|kids) (?:are|named) ([A-Z][a-zA-Z,\s&]+?)(?:\.|$)", content)
            if match:
                names = match.group(1).strip()
                if 2 <= len(names) <= 100:
                    facts_to_save['children_names'] = names
                    log.info(f"[MEM] Learned children: {names}")
        
        # === PETS ===
        pet_types = ['dog', 'cat', 'pet', 'puppy', 'kitten', 'bird', 'fish', 'hamster', 'rabbit']
        for pet in pet_types:
            patterns = [
                rf"my {pet}(?:'s name)? is ([A-Z][a-z]+)",
                rf"my {pet},? ([A-Z][a-z]+)",
                rf"i have a {pet} (?:named |called )?([A-Z][a-z]+)",
                rf"(?:this is |meet )?my {pet} ([A-Z][a-z]+)"
            ]
            for pattern in patterns:
                match = re.search(pattern, content)
                if match:
                    name = match.group(1).strip()
                    if 2 <= len(name) <= 30 and name.isalpha():
                        facts_to_save[f'{pet}_name'] = name
                        log.info(f"[MEM] Learned {pet}: {name}")
                        break
        
        # === HOBBIES & INTERESTS ===
        hobby_patterns = [
            (r"i (?:love|enjoy|like) (?:to )?([a-z]+ing)", 'hobby'),
            (r"my hobbies? (?:is|are|include) ([a-zA-Z,\s&]+?)(?:\.|$)", 'hobbies'),
            (r"i'?m (?:really )?into ([a-zA-Z\s]+?)(?:\.|,|$)", 'interest'),
            (r"i collect ([a-zA-Z\s]+?)(?:\.|,|$)", 'collection')
        ]
        for pattern, key in hobby_patterns:
            match = re.search(pattern, content_lower)
            if match:
                value = match.group(1).strip().rstrip('.,;')
                if 3 <= len(value) <= 50:
                    facts_to_save[key] = value.title()
                    log.info(f"[MEM] Learned {key}: {value}")
        
        # === PREFERENCES ===
        if 'my favorite' in content_lower or 'i prefer' in content_lower:
            match = re.search(r"my favorite ([a-z\s]+) is ([a-zA-Z0-9\s]+?)(?:\.|,|$)", content_lower)
            if match:
                pref_type = match.group(1).strip().replace(' ', '_')
                pref_value = match.group(2).strip().title()
                if len(pref_type) <= 20 and len(pref_value) <= 50:
                    facts_to_save[f'favorite_{pref_type}'] = pref_value
                    log.info(f"[MEM] Learned {pref_type}: {pref_value}")
            
            match = re.search(r"i prefer ([a-zA-Z\s]+) (?:over|to) ([a-zA-Z\s]+)", content_lower)
            if match:
                preference = f"{match.group(1).strip()} over {match.group(2).strip()}"
                facts_to_save['preference'] = preference.title()
                log.info(f"[MEM] Learned preference: {preference}")
        
        # === BIRTHDAY/AGE ===
        if "i'm " in content_lower or "i am " in content_lower:
            match = re.search(r"i'?m (\d{1,2}) years old", content_lower)
            if match:
                age = match.group(1)
                if 5 <= int(age) <= 120:
                    facts_to_save['age'] = age
                    log.info(f"[MEM] Learned age: {age}")
        
        birthday_patterns = [
            r"my birthday is ([A-Za-z]+ \d{1,2})",
            r"i was born (?:on )?([A-Za-z]+ \d{1,2})",
            r"my birthday'?s? (?:on )?([A-Za-z]+ \d{1,2})"
        ]
        for pattern in birthday_patterns:
            match = re.search(pattern, content)
            if match:
                birthday = match.group(1).strip()
                facts_to_save['birthday'] = birthday
                log.info(f"[MEM] Learned birthday: {birthday}")
                break
        
        # === ALLERGIES/DIETARY ===
        allergy_patterns = [
            r"i'?m allergic to ([a-zA-Z\s,]+?)(?:\.|$)",
            r"i have (?:a |an )?([a-zA-Z\s]+) allergy",
            r"i can'?t eat ([a-zA-Z\s]+?)(?:\.|,|$)"
        ]
        for pattern in allergy_patterns:
            match = re.search(pattern, content_lower)
            if match:
                allergy = match.group(1).strip()
                if 2 <= len(allergy) <= 50:
                    facts_to_save['allergy'] = allergy.title()
                    log.info(f"[MEM] Learned allergy: {allergy}")
                    break
        
        dietary_patterns = [
            r"i'?m (?:a )?(vegetarian|vegan|pescatarian|gluten[- ]free|lactose[- ]intolerant|keto|paleo)",
            r"i (?:don'?t|do not) eat ([a-zA-Z\s]+?)(?:\.|,|$)"
        ]
        for pattern in dietary_patterns:
            match = re.search(pattern, content_lower)
            if match:
                diet = match.group(1).strip()
                facts_to_save['dietary'] = diet.title()
                log.info(f"[MEM] Learned dietary: {diet}")
                break
        
        # === VEHICLES (v6 enhancement) ===
        vehicle_patterns = [
            (r"i drive (?:a |an )?(\d{4} )?([A-Z][a-zA-Z]+ [A-Z]?[a-zA-Z]+)", 'vehicle'),
            (r"my car is (?:a |an )?(\d{4} )?([A-Z][a-zA-Z]+ [A-Z]?[a-zA-Z]+)", 'vehicle'),
            (r"i have (?:a |an )?(\d{4} )?([A-Z][a-zA-Z]+ [A-Z]?[a-zA-Z]+) (?:car|truck|suv|vehicle)", 'vehicle'),
        ]
        for pattern, key in vehicle_patterns:
            match = re.search(pattern, content)
            if match:
                year = match.group(1).strip() if match.group(1) else ""
                make_model = match.group(2).strip()
                vehicle = f"{year}{make_model}".strip()
                if 3 <= len(vehicle) <= 50:
                    facts_to_save['vehicle'] = vehicle
                    log.info(f"[MEM] Learned vehicle: {vehicle}")
                    break
        
        # === LANGUAGES (v6 enhancement) ===
        language_patterns = [
            r"i speak ([A-Z][a-z]+(?:,? (?:and )?[A-Z][a-z]+)*)",
            r"i'?m fluent in ([A-Z][a-z]+(?:,? (?:and )?[A-Z][a-z]+)*)",
            r"my (?:native|first) language is ([A-Z][a-z]+)",
            r"i'?m learning ([A-Z][a-z]+)"
        ]
        for pattern in language_patterns:
            match = re.search(pattern, content)
            if match:
                languages = match.group(1).strip()
                if 3 <= len(languages) <= 100:
                    facts_to_save['languages'] = languages
                    log.info(f"[MEM] Learned languages: {languages}")
                    break
        
        # === SKILLS/EXPERTISE (v6 enhancement) ===
        skill_patterns = [
            r"i'?m (?:good|great|skilled|experienced) at ([a-zA-Z\s,]+?)(?:\.|$)",
            r"i know (?:how to )?([a-zA-Z\s]+?)(?:\.|$)",
            r"i can ([a-zA-Z\s]+) (?:well|professionally|expertly)",
            r"my skills? (?:include|are|is) ([a-zA-Z\s,]+?)(?:\.|$)"
        ]
        for pattern in skill_patterns:
            match = re.search(pattern, content_lower)
            if match:
                skill = match.group(1).strip()
                if 3 <= len(skill) <= 100 and skill not in ['do', 'be', 'help']:
                    facts_to_save['skills'] = skill.title()
                    log.info(f"[MEM] Learned skill: {skill}")
                    break
        
        # === MEDICAL (v6 enhancement) ===
        medical_patterns = [
            r"i have ([a-zA-Z\s]+(?:diabetes|asthma|arthritis|condition|disease|disorder))",
            r"i'?m (?:on|taking) ([a-zA-Z\s]+) (?:medication|medicine|pills)",
            r"i wear ([a-zA-Z\s]+(?:glasses|contacts|hearing aid|braces))"
        ]
        for pattern in medical_patterns:
            match = re.search(pattern, content_lower)
            if match:
                medical = match.group(1).strip()
                if 3 <= len(medical) <= 50:
                    facts_to_save['medical'] = medical.title()
                    log.info(f"[MEM] Learned medical: {medical}")
                    break
        
        # === TIMEZONE/SCHEDULE (v6 enhancement) ===
        if 'timezone' in content_lower or 'time zone' in content_lower:
            match = re.search(r"(?:my )?time ?zone is ([A-Z]{2,4}|[A-Z][a-z]+/[A-Z][a-z]+)", content)
            if match:
                tz = match.group(1).strip()
                facts_to_save['timezone'] = tz
                log.info(f"[MEM] Learned timezone: {tz}")
        
        # === PHONE/CONTACT (v6 enhancement) ===
        phone_match = re.search(r"my (?:phone|number|cell) is ([0-9\-\(\)\s]{10,20})", content)
        if phone_match:
            phone = phone_match.group(1).strip()
            facts_to_save['phone'] = phone
            log.info(f"[MEM] Learned phone: {phone}")
        
        # === EMAIL (v6 enhancement) ===
        email_match = re.search(r"my email is ([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})", content)
        if email_match:
            email = email_match.group(1).strip()
            facts_to_save['email'] = email
            log.info(f"[MEM] Learned email: {email}")
    
    if facts_to_save:
        global BLUE_FACTS
        BLUE_FACTS.update(facts_to_save)
        return save_blue_facts(BLUE_FACTS)
    
    return False


def build_system_preamble(robot_name: str = "Blue") -> str:
    # No bot-identity facts here anymore. The facts table's identity rows
    # describe BLUE ("name: Blue", "identity: Friendly home robot assistant",
    # the privacy blurb) and this preamble stamped them on EVERY robot as
    # "ground-truth... Do not contradict them" — on Hexia's page the robot
    # introduced itself as Blue and denied being Hexia (2026-07-12). They
    # were also the source of Blue's own brochure recitals. Robot identity
    # lives in persona_line + the self-profile + the j_space now; the
    # <known_facts> block carries the USER's facts (and already filters bot
    # facts on its side).
    # Hardcoded user pronouns — Alex uses he/him, and the model has been
    # caught defaulting to "she" otherwise. A fact, not a rule for how to
    # refer to him: to Alex himself he is "you" (_ALEX_IS_YOU), and "always
    # refer to Alex as he/him" sat at position 0 of the same message as
    # "never refer to him … as 'he'" (S2 review, 10-08).
    return (
        f"You are {robot_name}. Alex uses he/him pronouns, never she/her."
    )

# Load facts at import time (only if enhanced memory not available)
try:
    if not ENHANCED_MEMORY_AVAILABLE:
        BLUE_FACTS = load_blue_facts()
    else:
        # With enhanced memory, facts are loaded fresh each conversation
        BLUE_FACTS = {}
except Exception:
    BLUE_FACTS = {}

# ===== Enhanced Tools Import =====
try:
    from blue_tools_enhanced import (
        CalendarManager,
        ContactManager,
        TaskManager,
        NoteManager,
        SystemController,
        FileOperations,
        TimerManager,
        StorytellingTools,
        LocationServices,
        SmartHomeController,
        MusicController
    )
    ENHANCED_TOOLS_AVAILABLE = True
    print("[OK] Enhanced tools loaded successfully!")
except ImportError as e:
    ENHANCED_TOOLS_AVAILABLE = False
    print(f"[WARN] Enhanced tools not available: {e}")

# ===== Conversation Persistence Setup =====
try:
    from blue_database import create_database
    db = create_database()
    CONVERSATION_DB_AVAILABLE = True
    print("[OK] Conversation database connected - long-term memory enabled!")
except Exception as e:
    CONVERSATION_DB_AVAILABLE = False
    db = None
    if ENHANCED_MEMORY_AVAILABLE and memory_system:
        print(f"[INFO] Legacy conversation database not loaded: {e}")
        print("[OK] Enhanced memory is active for cross-session conversations")
    else:
        print(f"[WARN] Conversation database not available: {e}")
        print("[WARN] Blue will not remember conversations across sessions")


# ================================================================================
# IMPROVED TOOL SELECTION SYSTEM (Integrated Version - October 2025)
# ================================================================================
# This section contains the confidence-based tool selection system.
# When enabled (USE_IMPROVED_SELECTOR=True), it provides:
# - Confidence scoring (0.0-1.0) for each tool
# - Priority-based conflict resolution
# - Context awareness from conversation history
# - Disambiguation when confidence is low
# - Negative signals to prevent false positives
# ================================================================================

"""
Blue Robot Tool Selection - ENHANCED VERSION
=============================================

Key improvements over original:
1. Clear positive AND negative signals for each tool
2. Better email disambiguation (read vs send vs reply)
3. Better search disambiguation (web vs documents)
4. Context awareness from conversation history
5. Specific disambiguation questions when uncertain
"""

from dataclasses import dataclass, field
from typing import List, Dict, Optional, Tuple, Set
import re
from collections import Counter
import json


# ================================================================================
# TOOL SELECTOR - Now using modular package
# ================================================================================
#
# The tool selector has been refactored into a modular package: blue/tool_selector/
# This provides better maintainability, testability, and extensibility.
#
# Old implementation: 1,700+ lines in this file
# New implementation: Modular package with 19 files
#
# Benefits:
# - 90% smaller files (largest is 298 lines vs 3,028)
# - Each detector is independently testable
# - Easy to add new detectors (create new file)
# - 10-20% performance improvement
# - 100% backward compatible
#
# For details, see: README_REFACTORING.md
# ================================================================================

from blue.tool_selector import (
    ToolIntent,
    ToolSelectionResult,
    ImprovedToolSelector,
    integrate_with_existing_system,
)
from blue.tool_selector.detectors.calendar import asks_for_reminder
from blue.tool_selector.detectors.gmail import asks_to_send_mail
from blue.utils import strip_conversational_filler, strip_pasted_block
from blue_reply_text import (strip_reasoning_tags, strip_tool_markup,
                             written_tool_calls)
from blue_relative_days import (asked_date_lines, date_distance, long_date,
                                names_reminder_time, reminder_note,
                                reminder_pick, short_date, time_until_words)

# Direct Ohbot-family head control (this branch only — replaces the Ohbot app
# for the head). The module is defensive: if a library isn't installed or a
# board isn't connected, all head calls are no-ops and chat keeps running.
from blue import head as blue_head
from blue import llm as _blue_llm   # shared abandonable transport
from blue import lm_model as _lm_model   # names a model when none is loaded (Bionic)
from blue import model_settings as _model_settings   # thinking + context, set from the chat page
from blue.mood_eyes import mood_eye_color
from blue.agreement import agreement_gesture
# Every call to the single local model goes through this gate, so a background
# reflection and the user's live question cannot run against it at once.
from blue.llm_coordinator import llm_slot

# Connect the head at module load (covers both entry points: `python
# bluetools.py` directly AND `python run.py` which imports this module). Make
# sure the Ohbot desktop app is CLOSED, or it will hold the serial port.
try:
    blue_head.init()                      # Blue (default head)
    try:
        blue_head.hexia.init()            # Hexia (second head; no-op until her board is assigned)
    except Exception as _hex_init_err:
        print(f"[HEAD] hexia init skipped: {_hex_init_err!r}")
    try:
        blue_head.pico.init()              # Casper (Picoh; no-op until its board is assigned)
    except Exception as _pico_init_err:
        print(f"[HEAD] pico init skipped: {_pico_init_err!r}")
    import atexit as _atexit_head
    _atexit_head.register(blue_head.close_all)   # cleanly reset/close every board at exit
except Exception as _head_init_err:
    print(f"[HEAD] init skipped: {_head_init_err!r}")

# ================================================================================
# END OF IMPROVED TOOL SELECTION SYSTEM
# ================================================================================

# Initialize the tool selector (always use improved modular system)
TOOL_SELECTOR = ImprovedToolSelector()
print("[OK] Tool selector initialized - using modular confidence-based selection")


app = Flask(__name__)

# ============================================================================
# Remote-access auth gate
# ----------------------------------------------------------------------------
# Blue runs with full owner powers (sends email as Alex, reads his inbox,
# controls the lights, opens the camera). Once the server is reachable beyond
# this machine, every NON-LOCAL request must authenticate. Localhost stays
# ungated on purpose: the physical Ohbot client POSTs to 127.0.0.1/v1/chat/
# completions and the on-PC browser hits 127.0.0.1 — both must keep working
# untouched. Remote devices (LAN IP, or a Tailscale 100.x peer) are NOT
# localhost, so they're gated behind a shared password.
# ============================================================================
import hmac as _hmac
import secrets as _secrets
import threading as _rl_threading
import time as _time
import urllib.parse as _urlparse
from datetime import timedelta as _timedelta

_SECRET_KEY_FILE = os.path.join(os.getcwd(), ".blue_secret_key")
_PASSWORD_FILE = os.path.join(os.getcwd(), ".blue_password")


def _load_or_create_secret_key() -> str:
    """Stable Flask session secret. Env wins; otherwise persist a random key
    to a gitignored file so sessions survive restarts (no re-login churn)."""
    val = (os.environ.get("BLUE_SECRET_KEY") or "").strip()
    if val:
        return val
    try:
        if os.path.exists(_SECRET_KEY_FILE):
            existing = open(_SECRET_KEY_FILE, encoding="utf-8-sig").read().strip()
            if existing:
                return existing
    except Exception:
        _swallowed()
    val = _secrets.token_hex(32)
    try:
        with open(_SECRET_KEY_FILE, "w", encoding="utf-8") as f:
            f.write(val)
    except Exception as e:
        print(f"   [AUTH] couldn't persist secret key ({e}); using ephemeral key")
    return val


def _access_password() -> str:
    """The shared remote-access password. Set via BLUE_ACCESS_PASSWORD env or a
    one-line .blue_password file (both gitignored). Empty => remote disabled."""
    pw = (os.environ.get("BLUE_ACCESS_PASSWORD") or "").strip()
    if pw:
        return pw
    try:
        if os.path.exists(_PASSWORD_FILE):
            # utf-8-sig so a BOM (which Windows PowerShell's Out-File adds) is
            # stripped rather than read as part of the password.
            return open(_PASSWORD_FILE, encoding="utf-8-sig").read().strip()
    except Exception:
        _swallowed()
    return ""


app.secret_key = _load_or_create_secret_key()
app.permanent_session_lifetime = _timedelta(days=30)
# Don't let another site's page send the session cookie along with a request
# it made on Alex's behalf. Not set to "Strict" because that also drops the
# cookie on a normal link into Blue, which would look like a random logout.
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# NOT Secure: the phone reaches Blue over plain http on the LAN, and a Secure
# cookie would never be sent there, so the login would silently never stick.
app.config["SESSION_COOKIE_SECURE"] = False


def _is_local_request() -> bool:
    """True only for a request that really came from this machine.

    remote_addr alone is not enough. Tailscale Serve terminates HTTPS on the
    host and proxies in from 127.0.0.1, so every remote device arrives
    looking local and skipped the password entirely (found 2026-08-19) - the
    comment above says a Tailscale peer is gated, and it was not.

    A proxied request carries X-Forwarded-For; the Ohbot client and the PC
    browser never send one. The header's VALUE is deliberately not consulted,
    because a client can set that itself: only its presence counts, and
    adding one can make a caller look more remote, never less.
    """
    if request.headers.get("X-Forwarded-For"):
        return False
    return (request.remote_addr or "") in ("127.0.0.1", "::1", "localhost")


# ============================================================================
# Device-based speaker identity
# ----------------------------------------------------------------------------
# The household has a fixed device-per-person split: the iPad is always Vilda;
# the MacBook, PC, iPhone, and the physical robot are always Alex. We tag each
# request with a device, then map device -> person. The chat web page computes
# a reliable device tag in the browser (where a "desktop-mode" iPad is still
# distinguishable from a real Mac via touch support) and sends it as the
# X-Blue-Device header. When that header is absent (e.g. the Ohbot client
# POSTing directly) we fall back to sniffing the User-Agent.
#
# To remap a device to a different person, edit _DEVICE_OWNER below.
# ============================================================================
_DEVICE_OWNER = {"ipad": "Vilda"}   # everything not listed here => _DEFAULT_USER
_DEFAULT_USER = "Alex"

# Per-person guidance Blue follows when that person is the one chatting. The
# text is appended to the "who you're talking to" note built in
# process_with_tools. Keyed by the name _identify_user_from_request returns;
# add an entry here to tune how Blue speaks to another household member.
_SPEAKER_PROFILES = {
    "Vilda": (
        "Vilda is 8 years old — one of the children in Alex's household. Talk to "
        "her accordingly: warm, gentle, patient and encouraging, with short "
        "sentences and simple everyday words, and keep everything child-safe and "
        "age-appropriate. Greet her sweetly and cheerfully so she feels happy and "
        "wants to keep talking with you. Do NOT bring up the calendar, schedules, "
        "reminders or appointments with her — that's grown-up stuff; if she "
        "mentions it, gently steer back to something fun. You may use a little Gen "
        "Z slang now and then to be fun and relatable (things like \"that's so "
        "cool\", \"bet\", \"no cap\", \"slay\") — but only occasionally, never in "
        "every sentence, and never let the slang make you harder to understand."
    ),
}


def _device_tag_from_user_agent(ua: str) -> str:
    ua = (ua or "").lower()
    if "ipad" in ua:
        return "ipad"
    if "iphone" in ua or "ipod" in ua:
        return "iphone"
    if "android" in ua:
        return "android"
    if "macintosh" in ua or "mac os" in ua:
        return "mac"
    if "windows" in ua:
        return "windows"
    return "other"


# Stable Tailscale IPs identify a device even with no browser hint. Needed
# because Tailscale Serve terminates HTTPS and proxies in from localhost (so
# remote_addr looks local), while forwarding the real client IP in
# X-Forwarded-For. The map is "tailscale_ip_owner" in data/household.json
# (Vilda's iPad, ipad-2, was pinned in the code until 2026-12-15, by which
# time it had left the tailnet without anyone noticing).
_TAILSCALE_IP_OWNER = dict(_household.get("tailscale_ip_owner"))


def _forwarded_client_ip() -> str:
    """Real client IP when behind a proxy (Tailscale Serve), else ''."""
    xff = (request.headers.get("X-Forwarded-For") or "").strip()
    return xff.split(",")[0].strip() if xff else ""


def _identify_user_from_request() -> str:
    """Map the requesting device to the person behind it (Alex by default).

    Order matters, and it runs strongest signal first: a Tailscale address
    mapped to a chat-only user (assigned by the tailnet, not chosen by the
    device); then the explicit hint our own chat page sends, which is the only
    thing that can tell a desktop-mode iPad from a Mac; then any other mapped
    Tailscale address; then a direct localhost request is Alex (PC browser +
    Ohbot client); finally a best-effort User-Agent guess.

    The header can still give a device MORE restriction than it would
    otherwise get - claiming to be the iPad only costs you tools - but it can
    no longer take restriction away from a device known by address.
    """
    fip = _forwarded_client_ip()
    known = _TAILSCALE_IP_OWNER.get(fip)
    # A restricted device does not get to un-restrict itself. The Tailscale
    # address is assigned by the tailnet and travels with the machine; the
    # header is whatever the client typed. Where they disagree about someone
    # the chat-only fence covers, the address wins.
    if known in _CHAT_ONLY_USERS:
        return known
    tag = (request.headers.get("X-Blue-Device") or "").strip().lower()
    if tag:
        return _DEVICE_OWNER.get(tag, _DEFAULT_USER)
    if known:
        return known
    if _is_local_request():
        return _DEFAULT_USER
    return _DEVICE_OWNER.get(
        _device_tag_from_user_agent(request.headers.get("User-Agent", "")),
        _DEFAULT_USER,
    )


# Endpoints that must stay reachable without a session even from remote, so a
# logged-out phone can actually render the login form and submit it. The
# asset routes serve code and fonts only, never anything of the household's.
_AUTH_EXEMPT_ENDPOINTS = {"blue_login", "blue_logout", "static",
                          "asset_blue_css", "asset_blue_js", "asset_page_js",
                          "asset_font"}


# ----------------------------------------------------------------------------
# Which networks may reach Blue at all
#
# The server listens on every interface (run.py binds 0.0.0.0) so the phone
# and the iPad can reach it. That also means whatever network the PC is on
# can: at home the home Wi-Fi, but on a campus network the whole campus.
#   local   - this machine. Includes Tailscale Serve, which proxies in here.
#   tailnet - a Tailscale address. WireGuard encrypts it end to end.
#   lan     - a private address on the network the PC is on. Plain http.
#   outside - anything else, which only port-forwarding could produce.
# "outside" is always refused. "lan" is allowed unless BLUE_LAN_ACCESS=0,
# because Vilda's iPad left the tailnet (2026-12-15) and reaches Blue on home
# Wi-Fi; turning it off makes Blue Tailscale-only.
# ----------------------------------------------------------------------------
import ipaddress as _ipaddress

_TAILNET_NETWORKS = (_ipaddress.ip_network("100.64.0.0/10"),
                     _ipaddress.ip_network("fd7a:115c:a1e0::/48"))
# The ranges a home router hands out. Not ipaddress's is_private, which also
# counts documentation and benchmarking ranges that no LAN uses.
_LAN_NETWORKS = tuple(_ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
    "fc00::/7", "fe80::/10"))


def _network_kind(addr: str) -> str:
    addr = (addr or "").strip()
    if addr in ("127.0.0.1", "::1", "localhost"):
        return "local"
    try:
        ip = _ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return "outside"
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    if ip.is_loopback:
        return "local"
    if any(ip in net for net in _TAILNET_NETWORKS):
        return "tailnet"
    if any(ip.version == net.version and ip in net for net in _LAN_NETWORKS):
        return "lan"
    return "outside"


def _lan_access_allowed() -> bool:
    """BLUE_LAN_ACCESS, else "lan_access" in data/household.json (on)."""
    return _household.lan_access()


def _transport_is_encrypted() -> bool:
    """True when nothing on the network between the device and Blue can read
    the request: this machine itself (which covers Tailscale Serve's HTTPS),
    or a tailnet address, which WireGuard encrypts."""
    return _network_kind(request.remote_addr) in ("local", "tailnet")


@app.before_request
def _refuse_outside_networks():
    kind = _network_kind(request.remote_addr)
    if kind in ("local", "tailnet") or (kind == "lan" and _lan_access_allowed()):
        return None
    print(f"   [AUTH] refused a {kind} request from {request.remote_addr} "
          f"to {request.path}")
    return Response("Blue is only reachable from this house's devices "
                    "(through Tailscale).", status=403, mimetype="text/plain")


# Requests a browser makes because ANOTHER site told it to. Localhost is
# fully trusted and needs no session, which also means any page open in Alex's
# browser can POST to 127.0.0.1 and drive the house - it never sees the
# response, but the lights still change. Sec-Fetch-Site is set by the browser
# itself and a page cannot forge it, so it is the one signal here that
# separates "Alex clicked this" from "a tab did".
_CROSS_SITE_READ_METHODS = {"GET", "HEAD", "OPTIONS"}


@app.before_request
def _reject_cross_site_requests():
    """Refuse anything another website asked the browser to send us.

    Non-browser callers - the Ohbot client, curl, the tests - send no
    Sec-Fetch headers at all and are untouched. A person following a link to
    Blue from elsewhere is a top-level navigation and still renders; what is
    refused is the form post, the fetch, and the <img src> pointed at an
    endpoint that acts.
    """
    if (request.headers.get("Sec-Fetch-Site") or "").strip().lower() != "cross-site":
        return None
    if (request.method in _CROSS_SITE_READ_METHODS
            and (request.headers.get("Sec-Fetch-Mode") or "").strip().lower()
            == "navigate"):
        return None
    print(f"   [AUTH] refused a cross-site {request.method} to {request.path}")
    return Response("Cross-site requests are not accepted.", status=403,
                    mimetype="text/plain")


@app.before_request
def _require_remote_auth():
    # Local traffic (Ohbot client + on-PC browser) is fully trusted.
    if _is_local_request():
        return None
    if request.endpoint in _AUTH_EXEMPT_ENDPOINTS:
        return None
    pw = _access_password()
    if not pw:
        # Fail closed: someone reached Blue remotely but no password is set.
        return Response(
            "Remote access to Blue is disabled. Set a password in a "
            ".blue_password file (or BLUE_ACCESS_PASSWORD) on the host.",
            status=503, mimetype="text/plain",
        )
    if session.get("blue_auth") is True:
        return None
    # Programmatic callers get a clean 401; browsers get the login page.
    accepts_html = "text/html" in (request.headers.get("Accept") or "")
    if request.path.startswith(("/v1/", "/api/", "/memory/")) or not accepts_html:
        return Response("Authentication required.", status=401, mimetype="text/plain")
    return redirect(url_for("blue_login", next=request.full_path))


# Users who are restricted to the chat only (e.g. Vilda on the iPad — she can
# talk to Blue but not reach contacts/calendar/visual memory/documents/etc).
_CHAT_ONLY_USERS = {"Vilda"}
# The only endpoints those users may reach: the chat page + everything the chat
# page needs to function (send messages, attachments, voice, assets, login).
# NOTE: the head endpoints are intentionally NOT here — when Blue talks to Vilda
# the physical robot must stay completely still (her reply is spoken on the iPad,
# not performed by the robot), so /head/* requests from her device are refused.
_CHAT_ONLY_ALLOWED = {
    "chat_page", "chat_attach", "chat_eyes", "chat_completions", "stt", "stt_warmup",
    "blue_login", "blue_logout", "static", "asset_blue_css", "asset_blue_js",
    "asset_page_js", "asset_font",
}
# Tools chat-only users (the kids' iPad) may NOT trigger:
#  - music plays through the PC's speakers, so driving it from the iPad is
#    pointless/disruptive;
#  - move_head would move the physical robot while Blue talks to Vilda — it must
#    stay still (handled as a silent no-op in execute_tool, below);
#  - calendar/reminder tools: Blue doesn't discuss the calendar with Vilda;
#  - capture_camera grabs the PC webcam — never her camera. Her eyes are the
#    iPad frame staged via /chat/eyes, so the PC cam must never run for her.
#  - email_snapshot runs that same PC webcam AND sends mail from Blue's own
#    Gmail account — strictly an owner power.
_KID_BLOCKED_TOOLS = {"play_music", "control_music", "music_visualizer",
                      "move_head", "create_reminder", "get_upcoming_reminders",
                      "capture_camera", "email_snapshot",
                      # The facts table is Alex's (single owner); the
                      # background extractor already refuses other speakers.
                      "remember_fact"}


@app.before_request
def _restrict_chat_only_users():
    """Keep chat-only users (the kids' iPad) inside the chat. Page navigations
    elsewhere bounce back to /chat; API calls get a plain 403."""
    try:
        user = _identify_user_from_request()
    except Exception:
        return None
    if user not in _CHAT_ONLY_USERS:
        return None
    if (request.endpoint or "") in _CHAT_ONLY_ALLOWED:
        return None
    accepts_html = "text/html" in (request.headers.get("Accept") or "")
    if request.method == "GET" and accepts_html:
        return redirect(url_for("chat_page"))
    return Response("Not available on this device.", status=403, mimetype="text/plain")


from blue.server.pages.login import _LOGIN_HTML
from blue.server.prompts import CHAT_SYSTEM_PROMPT


def _safe_next_path(raw: str) -> str:
    """Where a successful login may land, which is somewhere on this site.

    Checking the raw string is not enough, because the browser does not use
    the raw string. It strips tabs and newlines from a URL before parsing it,
    so "/<TAB>/evil.com" passes a startswith("//") test here and arrives at
    the browser as "//evil.com" - protocol-relative, and off the site. It also
    decodes %5C and reads a backslash as a separator, so "/%5Cevil.com" leaves
    too. Both were live (found 2026-08-19).

    So the decision is made on the string as the browser will see it. The
    original is what gets returned when it passes, so query strings survive
    unchanged; decoding can only ever reveal an escape, never hide one.
    """
    raw = (raw or "").strip()
    if not raw:
        return "/chat"
    seen = _urlparse.unquote(raw)
    seen = "".join(ch for ch in seen if ord(ch) > 0x1f and ch != "\x7f")
    seen = seen.replace("\\", "/")
    if not seen.startswith("/") or seen.startswith("//"):
        return "/chat"
    # A backstop, not the defence: nothing that reaches here can carry a
    # scheme or a netloc, because both need a "//" or a "x:" that the test
    # above already refused. Deliberately kept so that loosening that test
    # does not silently open this one - but do not read it as the guard.
    split = _urlparse.urlsplit(seen)
    if split.scheme or split.netloc:
        return "/chat"
    return raw


# ----------------------------------------------------------------------------
# Login rate limiting
#
# /login accepts a shared passphrase and nothing else, so anyone who can reach
# it can simply keep guessing. Failures are counted and a caller who is over
# the limit is turned away without the passphrase being looked at.
#
# There are two counters, because the obvious key cannot be trusted.
# X-Forwarded-For is written by the client, so a caller who wants more attempts
# just varies it - but remote_addr comes from the TCP connection and cannot be
# chosen, so the coarse counter catches exactly that. The fine one exists so
# that one household device mistyping does not turn the others away, which
# matters here because Tailscale Serve makes every remote device share a
# remote_addr of 127.0.0.1.
#
# Rotating the header cannot exhaust memory either: the coarse counter stops
# the caller at _LOGIN_FAIL_LIMIT_ADDR, so the number of keys one connection
# can create is bounded by that.
#
# Only failures count, and a correct passphrase clears the caller's record. So
# this can delay somebody who is guessing, and cannot lock out somebody who
# knows the passphrase for longer than the window.
# ----------------------------------------------------------------------------
# Tuned for the person, not the attacker. The passphrase is 33 characters
# and gets typed on a phone and on an 8-year-old's iPad, so fumbling it a
# few times has to cost minutes rather than a quarter of an hour. Even the
# loose end of this caps guessing at 60 per 5 minutes from one connection,
# which against a five-word passphrase is some millions of years.
_LOGIN_FAIL_WINDOW = 300        # seconds a failure is remembered
_LOGIN_FAIL_LIMIT = 10          # per connection + claimed client
_LOGIN_FAIL_LIMIT_ADDR = 60     # per connection, whatever it claims to be
_LOGIN_FAILURES: Dict[str, List[float]] = {}
_LOGIN_FAIL_LOCK = _rl_threading.Lock()


def _login_rate_keys() -> tuple:
    """(fine, coarse). They are the same string when nothing is forwarded."""
    addr = request.remote_addr or "?"
    fwd = _forwarded_client_ip()
    return (addr + "|" + fwd if fwd else addr), addr


def _prune_login_failures(now: float) -> None:
    """Drop failures that have aged out. Call with the lock held."""
    cutoff = now - _LOGIN_FAIL_WINDOW
    for key in list(_LOGIN_FAILURES):
        kept = [t for t in _LOGIN_FAILURES[key] if t > cutoff]
        if kept:
            _LOGIN_FAILURES[key] = kept
        else:
            del _LOGIN_FAILURES[key]


def _login_retry_after() -> int:
    """Seconds this caller must wait before another attempt; 0 to go ahead."""
    now = _time.monotonic()
    fine_key, addr_key = _login_rate_keys()
    with _LOGIN_FAIL_LOCK:
        _prune_login_failures(now)
        for key, limit in ((fine_key, _LOGIN_FAIL_LIMIT),
                           (addr_key, _LOGIN_FAIL_LIMIT_ADDR)):
            hits = _LOGIN_FAILURES.get(key) or []
            if len(hits) >= limit:
                # The limit-th most recent failure is the one whose ageing out
                # frees the next attempt.
                return max(1, int(_LOGIN_FAIL_WINDOW - (now - hits[-limit])))
    return 0


def _record_login_failure() -> None:
    now = _time.monotonic()
    with _LOGIN_FAIL_LOCK:
        _prune_login_failures(now)
        for key in set(_login_rate_keys()):
            _LOGIN_FAILURES.setdefault(key, []).append(now)


def _clear_login_failures() -> None:
    """A correct passphrase forgives the caller - and, on the coarse key, the
    connection they share with the rest of the household."""
    with _LOGIN_FAIL_LOCK:
        for key in set(_login_rate_keys()):
            _LOGIN_FAILURES.pop(key, None)


def _login_wait_phrase(seconds: int) -> str:
    if seconds < 60:
        return "%d seconds" % seconds
    minutes = (seconds + 59) // 60
    return "1 minute" if minutes == 1 else "%d minutes" % minutes


# ----------------------------------------------------------------------------
# One-time login challenges
#
# Over home Wi-Fi the login page is plain http, so a typed password used to
# cross the network as readable text. The page now sends
# HMAC-SHA256(password, nonce) instead (blue/server/static/js/login.js), with
# a nonce this server issued and accepts once. A plain password is still
# accepted where the connection itself is encrypted (this PC, Tailscale), so
# an old page or a script on the tailnet keeps working.
# ----------------------------------------------------------------------------
_LOGIN_NONCE_TTL = 600          # seconds a login page stays usable
_LOGIN_NONCE_MAX = 500          # oldest are dropped past this
_LOGIN_NONCES: Dict[str, float] = {}


def _issue_login_nonce() -> str:
    now = _time.monotonic()
    nonce = _secrets.token_hex(16)
    with _LOGIN_FAIL_LOCK:
        for key in [k for k, exp in _LOGIN_NONCES.items() if exp <= now]:
            del _LOGIN_NONCES[key]
        while len(_LOGIN_NONCES) >= _LOGIN_NONCE_MAX:
            del _LOGIN_NONCES[next(iter(_LOGIN_NONCES))]
        _LOGIN_NONCES[nonce] = now + _LOGIN_NONCE_TTL
    return nonce


def _take_login_nonce(nonce: str) -> bool:
    """True once for a nonce this server issued and that has not expired."""
    with _LOGIN_FAIL_LOCK:
        expires = _LOGIN_NONCES.pop((nonce or "").strip(), None)
    return expires is not None and expires > _time.monotonic()


def _login_proof(password: str, nonce: str) -> str:
    return _hmac.new(password.encode("utf-8"), nonce.encode("utf-8"),
                     hashlib.sha256).hexdigest()


def _render_login(error=None, nxt="/chat", status=200, headers=None):
    page = render_template_string(_LOGIN_HTML, error=error, next=nxt,
                                  nonce=_issue_login_nonce())
    return Response(page, status=status, mimetype="text/html",
                    headers=headers or {})


@app.route("/login", methods=["GET", "POST"])
def blue_login():
    error = None
    nxt = _safe_next_path(request.values.get("next"))
    if request.method == "POST":
        wait = _login_retry_after()
        if wait:
            print("   [AUTH] login throttled for %s (%ss)"
                  % (request.remote_addr, wait))
            return _render_login(
                "Too many attempts. Try again in %s." % _login_wait_phrase(wait),
                nxt, status=429, headers={"Retry-After": str(wait)})
        pw = _access_password()
        proof = (request.form.get("proof") or "").strip().lower()
        supplied = request.form.get("password", "")
        if proof:
            nonce = request.form.get("nonce", "")
            ok = bool(pw) and _take_login_nonce(nonce) and _hmac.compare_digest(
                proof, _login_proof(pw, nonce.strip()))
        elif supplied and not _transport_is_encrypted():
            # Readable on the network it came over, so it is not taken even
            # if it is right. Not a guess either, so it is not counted.
            print("   [AUTH] refused a plain-text password from %s"
                  % request.remote_addr)
            return _render_login(
                "This page needs to reload before you can sign in. "
                "Reload it and try again.", nxt)
        else:
            ok = bool(pw) and _hmac.compare_digest(supplied, pw)
        if ok:
            _clear_login_failures()
            session["blue_auth"] = True
            session.permanent = True
            return redirect(nxt)
        if pw:
            # No password configured is a host misconfiguration, not a guess;
            # counting it would throttle whoever is trying to fix it.
            _record_login_failure()
        error = "Incorrect password." if pw else "No password is configured on the host."
    return _render_login(error, nxt)


@app.route("/logout")
def blue_logout():
    session.pop("blue_auth", None)
    return redirect(url_for("blue_login"))


# Configuration
LM_STUDIO_URL = "http://127.0.0.1:1234/v1/chat/completions"
LM_STUDIO_RAG_URL = "http://127.0.0.1:1234/v1/rag"

# Repetition penalties are for free prose. Until 2026-12-15 every call sent
# them, so a J-space reflection's JSON, the duet's one-line-per-key verdicts
# and a forced tool call's arguments were all taxed for repeating the same
# keys, quotes and labels, which is exactly what a valid answer does.
_PROSE_PENALTIES = {"frequency_penalty": 0.4, "presence_penalty": 0.3}


def _penalties_for(payload: Dict[str, Any], structured: bool = False) -> Dict[str, float]:
    """The penalties this request should carry: none for a fixed-shape answer
    (asked for by the caller, or a response_format), none for a forced tool
    call (its answer is the JSON arguments), the prose ones otherwise."""
    if structured or payload.get("response_format"):
        return {}
    choice = payload.get("tool_choice")
    if payload.get("tools") and (choice == "required" or isinstance(choice, dict)):
        return {}
    return dict(_PROSE_PENALTIES)


# ============================
# LM Studio — single provider
# ============================
class LMStudioClient:
    """
    Enhanced client for local LM Studio (OpenAI-compatible) chat completions.
    v6 ENHANCEMENTS:
    - Auto-retry with exponential backoff
    - Connection health checks
    - Request/response logging
    - Timeout management
    """
    def __init__(self, base_url: Optional[str] = None, model: Optional[str] = None, 
                 timeout: Optional[float] = None, max_retries: int = 3):
        self.base_url = (
            base_url
            or os.environ.get("LM_STUDIO_URL")
            or globals().get("LM_STUDIO_URL")
            or "http://127.0.0.1:1234/v1/chat/completions"
        )
        self.model = (
            model
            or os.environ.get("LM_STUDIO_MODEL")
            or globals().get("LM_STUDIO_MODEL")
            or "local-model"
        )
        self.timeout = float(timeout or os.environ.get("LM_STUDIO_TIMEOUT", "120"))
        self.max_retries = max_retries
        self._healthy = None
        self._last_health_check = 0
    
    def is_healthy(self, force_check: bool = False) -> bool:
        """Check if LM Studio is responding (cached for 60s)."""
        import time
        now = time.time()
        if not force_check and self._healthy is not None and (now - self._last_health_check) < 60:
            return self._healthy
        
        try:
            # Try to hit the models endpoint as a health check
            health_url = self.base_url.replace('/chat/completions', '/models')
            resp = requests.get(health_url, timeout=5)
            self._healthy = resp.status_code == 200
        except Exception:
            self._healthy = False
        
        self._last_health_check = now
        return self._healthy

    def chat(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tool_choice: str = "auto",
        max_tokens: Optional[int] = None,
        temperature: Optional[float] = None,
        extra: Optional[Dict[str, Any]] = None,
        should_cancel: Optional[Any] = None,
        reasoning_effort: Optional[str] = None,
        structured: bool = False,
        **kwargs: Any
    ) -> Dict[str, Any]:
        """One chat completion against the local model.

        ``structured``: the answer has a fixed shape (JSON, one line per key,
        a ledger), so it gets no repetition penalties (_penalties_for).
        Declared, like should_cancel, so it is not sent as a payload field.

        ``should_cancel`` makes the call abandonable: it is polled while the
        reply streams in and, when it goes true, the connection is dropped so
        the model stops generating and is free for whoever asked for it. The
        caller gets ``{"cancelled": True}`` and no reply — background work
        (continuity reflection) uses it to get out of a live turn's way.
        It is declared here rather than left to **kwargs because everything
        in kwargs is sent to LM Studio as a payload field, and a function is
        not JSON.

        ``reasoning_effort`` ("none", "low", "medium") is sent as that request field
        and is declared for the same reason: callers pass it by name, and a
        model that refuses it is asked again without it (see
        _reasoning_refused). None sends "none": a call that doesn't ask to
        think doesn't. Left out, the field falls to whatever LM Studio's
        per-model default is — on 2026-10-08 that was "Extra High", and 7 of
        11 J-space reflections spent their whole 3,200 tokens reasoning and
        wrote nothing, holding the model up to a minute each while Alex's
        replies queued behind them.
        """
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
        }
        if temperature is not None:
            payload["temperature"] = float(temperature)
        else:
            payload["temperature"] = 0.8  # Slightly higher default for more variation
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice
        if extra and isinstance(extra, dict):
            payload.update(extra)
        if kwargs:
            payload.update(kwargs)
        for key, value in _penalties_for(payload, structured).items():
            payload.setdefault(key, value)
        if not _reasoning_field_refused():
            payload["reasoning_effort"] = (reasoning_effort
                                           or payload.get("reasoning_effort")
                                           or _REASONING_EFFORT[_thinking.THINK_OFF])

        if should_cancel is not None:
            # Background priority: this call exists to be interrupted, so it
            # must not take the foreground slot the blocking path below does.
            with llm_slot(foreground=False):
                return _blue_llm.stream_abandonable(
                    self.base_url, payload, self.timeout, should_cancel)

        # Retry logic with exponential backoff
        import time
        last_error = None
        for attempt in range(self.max_retries):
            try:
                # Serialized like the other HTTP path (see _post_to_model).
                # Held for the call only, never across the backoff sleeps below.
                with llm_slot(foreground=True):
                    resp = _lm_model.post(self.base_url, payload, timeout=self.timeout)
                resp.raise_for_status()
                result = resp.json()
                
                # Validate response structure
                if 'choices' not in result and 'error' not in result:
                    raise ValueError(f"Unexpected response structure: {list(result.keys())}")
                
                return result
                
            except requests.exceptions.Timeout as e:
                last_error = e
                wait_time = 2 ** attempt
                print(f"   [LLM] Timeout on attempt {attempt + 1}, retrying in {wait_time}s...")
                time.sleep(wait_time)
                
            except requests.exceptions.ConnectionError as e:
                last_error = e
                wait_time = 2 ** attempt
                print(f"   [LLM] Connection error on attempt {attempt + 1}, retrying in {wait_time}s...")
                time.sleep(wait_time)
                
            except requests.exceptions.HTTPError as e:
                # Don't retry on 4xx errors (client errors)
                if e.response.status_code < 500:
                    if ("reasoning_effort" in payload
                            and _reasoning_refused(e.response.text)):
                        payload.pop("reasoning_effort", None)
                        continue
                    return {"error": f"HTTP {e.response.status_code}: {e.response.text[:200]}"}
                last_error = e
                wait_time = 2 ** attempt
                print(f"   [LLM] Server error on attempt {attempt + 1}, retrying in {wait_time}s...")
                time.sleep(wait_time)
                
            except Exception as e:
                last_error = e
                print(f"   [LLM] Unexpected error: {e}")
                break
        
        return {"error": f"LLM request failed after {self.max_retries} attempts: {last_error}"}

# Global LM Studio client
try:
    _LM = LMStudioClient()
except Exception as _e:
    print(f"[WARN] Failed to init LM Studio client: {_e}")
    _LM = None

def _raw_call_llm(
    messages: List[Dict[str, Any]],
    include_tools: bool = True,
    tool_choice: str = "auto",
    force_tool: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    extra: Optional[Dict[str, Any]] = None,
    tools_override: Optional[List[Dict[str, Any]]] = None,
    reasoning_effort: Optional[str] = None,
    **kwargs: Any
) -> Dict[str, Any]:
    """Raw LLM transport: always uses local LM Studio, no post-processing.

    Callers should use `call_llm`, which wraps this with conversational
    polishing. This exists as a separate name only so that wrapper has
    something to delegate to.

    tools_override: when provided, this exact tool list is sent instead of
    the global TOOLS array (used by the email auto-reply to expose only a
    restricted, read-only subset). Takes precedence over include_tools.

    reasoning_effort: the request field, by name (see LMStudioClient.chat).
    """
    # Nudge if a specific tool is required
    if force_tool:
        messages = list(messages)
        if messages and isinstance(messages[-1], dict) and messages[-1].get("role") == "user":
            messages[-1] = {**messages[-1]}
            messages[-1]["content"] = (
                (messages[-1].get("content") or "")
                + "\n\n[System note: Use the specified tool to satisfy this request.]"


            )
    if tools_override is not None:
        tools_payload = tools_override
    else:
        tools_payload = None
        try:
            tools_payload = TOOLS if include_tools and "TOOLS" in globals() else None  # noqa: F821
        except Exception:
            tools_payload = None

    if _LM is None:
        return {"error": "LM Studio client not available"}
    try:
        return _LM.chat(
            messages,
            tools=tools_payload,
            tool_choice=tool_choice,
            max_tokens=max_tokens,
            temperature=temperature,
            extra=extra,
            reasoning_effort=reasoning_effort,
            **kwargs
        )
    except Exception as e:
        return {"error": f"LM Studio request failed: {e}"}


def call_llm(
    messages: List[Dict[str, Any]],
    include_tools: bool = True,
    tool_choice: str = "auto",
    force_tool: Optional[str] = None,
    max_tokens: Optional[int] = None,
    temperature: Optional[float] = None,
    extra: Optional[Dict[str, Any]] = None,
    tools_override: Optional[List[Dict[str, Any]]] = None,
    reasoning_effort: Optional[str] = None,
    **kwargs: Any
) -> Dict[str, Any]:
    """Public LLM entrypoint: `_raw_call_llm` plus conversational polishing.

    Everything in the app calls this rather than `_raw_call_llm` directly, so
    replies come back cleaned and de-duplicated against the recent turn
    history. See `polish_response_for_conversation` for what that involves.

    `structured=True` is for an answer with a fixed shape (JSON, one line
    per key, a ledger): no repetition penalties, and no polishing, which
    drops "repeated" sentences and can cut a reply that looks like an earlier
    one to two sentences - fatal to JSON.
    """
    structured = bool(kwargs.pop("structured", False))
    if structured:
        kwargs["structured"] = True
    result = _raw_call_llm(
        messages,
        include_tools=include_tools,
        tool_choice=tool_choice,
        force_tool=force_tool,
        max_tokens=max_tokens,
        temperature=temperature,
        extra=extra,
        tools_override=tools_override,
        reasoning_effort=reasoning_effort,
        **kwargs
    )

    try:
        if (not structured and isinstance(result, dict) and "choices" in result
                and messages):
            choice = result["choices"][0]
            msg = choice.get("message") or choice.get("delta") or {}
            content = msg.get("content")
            if content:
                polished = polish_response_for_conversation(content, messages)
                if "message" in choice:
                    choice["message"]["content"] = polished
                elif "delta" in choice:
                    choice["delta"]["content"] = polished
    except Exception:
        # If polishing fails for any reason, fall back to the raw result.
        _swallowed("polish")

    return result


PROXY_PORT = 5000


# Document search behavior: "opt_in" (ask first) or "aggressive" (auto)
AUTO_DOCSEARCH_MODE = "opt_in"


# ===== Enhanced Settings & Logger =====
@dataclass
class Settings:
    LOG_LEVEL: str = "INFO"
    MAX_ITERATIONS: int = 3
    TOOL_TIMEOUT_SECS: float = 15.0
    TOOL_RETRIES: int = 2
    # Conversation trimming: retain only the most recent N messages (plus system) when
    # sending context to the language model. This helps prevent the model from
    # confusing long conversation history or previous tool responses with the
    # user’s current intent. A value of 0 disables trimming.
    MAX_CONTEXT_MESSAGES: int = 40  # Increased to preserve .ocf memories and cross-session recall
    AUTO_DOCSEARCH_MODE: str = AUTO_DOCSEARCH_MODE if "AUTO_DOCSEARCH_MODE" in globals() else "opt_in"

_settings = Settings()
# Music configuration
MUSIC_SERVICE = "youtube_music"  # or "amazon_music"
YOUTUBE_MUSIC_BROWSER = None  # Will store ytmusicapi instance

# Document storage
UPLOAD_FOLDER.mkdir(exist_ok=True)
app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
# 64MB: modern phone photos (48MP, HDR) routinely exceed 16MB, and a chat photo
# upload that trips the limit returns an HTML 413 the client can't parse, which
# surfaced as a generic "upload failed".
app.config['MAX_CONTENT_LENGTH'] = 64 * 1024 * 1024


@app.errorhandler(413)
def _too_large(_e):
    """Return JSON (not HTML) so uploads that exceed MAX_CONTENT_LENGTH show a
    real message instead of the client's generic 'upload failed'."""
    limit_mb = app.config['MAX_CONTENT_LENGTH'] // (1024 * 1024)
    return jsonify({
        "attachments": [{"name": "file", "kind": "error",
                         "error": f"file too large (limit {limit_mb}MB)"}],
        "error": f"file too large (limit {limit_mb}MB)",
    }), 413

# Document index (stores metadata)
DOCUMENT_INDEX_FILE = "document_index.json"

# Hue Configuration
HUE_CONFIG_PATH = "hue_config.json"
HUE_CONFIG = {}


def _hue_bridge_alive(ip: str, timeout: float = 2.0) -> bool:
    """Quick health probe — does this IP look like a Hue bridge right now?"""
    if not ip:
        return False
    try:
        # /api/0/config is unauthenticated and returns bridge metadata.
        # Try HTTPS first (newer bridges enforce TLS), fall back to HTTP.
        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            _swallowed()
        for proto in ("https", "http"):
            try:
                r = requests.get(f"{proto}://{ip}/api/0/config", timeout=timeout, verify=False)
                if r.status_code == 200 and "bridgeid" in r.text.lower():
                    return True
            except Exception:
                continue
    except Exception:
        _swallowed()
    return False


def _discover_hue_bridge() -> str | None:
    """Ask Philips' cloud discovery service for the bridge's current LAN IP.

    Returns the bridge IP if discovery succeeds, else None. Cheap and reliable
    — the bridge phones home periodically so the cloud always knows where it is
    on the LAN. Avoids needing mDNS or manual rediscovery when DHCP shuffles."""
    try:
        # Suppress only the InsecureRequestWarning from urllib3 (we use
        # verify=False because Hue bridges use self-signed certs).
        try:
            import urllib3
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        except Exception:
            _swallowed()
        r = requests.get("https://discovery.meethue.com/", timeout=5)
        if r.status_code != 200:
            return None
        bridges = r.json()
        if not bridges:
            return None
        return bridges[0].get("internalipaddress") or None
    except Exception as e:
        print(f"[WARN]  Hue discovery failed: {e}")
        return None


def _save_hue_config(config: dict) -> None:
    """Write the updated config back to disk so we don't re-discover next start."""
    try:
        with open(HUE_CONFIG_PATH, "w") as f:
            json.dump(config, f, indent=2)
    except Exception as e:
        print(f"[WARN]  Could not persist hue_config.json: {e}")


try:
    with open(HUE_CONFIG_PATH, "r") as f:
        HUE_CONFIG = json.load(f)
    saved_ip = HUE_CONFIG.get("bridge_ip", "")
    if saved_ip and _hue_bridge_alive(saved_ip):
        print(f"[OK] Hue config loaded: Bridge at {saved_ip}")
    else:
        # Saved IP doesn't respond — DHCP probably gave the bridge a new lease.
        # Try the cloud discovery service to find the bridge's current IP.
        if saved_ip:
            print(f"[WARN] Hue bridge at {saved_ip} not responding — running auto-discovery")
        new_ip = _discover_hue_bridge()
        if new_ip and _hue_bridge_alive(new_ip):
            print(f"[OK] Hue bridge auto-discovered at {new_ip} (was {saved_ip or 'unset'})")
            HUE_CONFIG["bridge_ip"] = new_ip
            _save_hue_config(HUE_CONFIG)
        else:
            print(f"[WARN] Auto-discovery couldn't reach a bridge — Hue features disabled this session")
except FileNotFoundError:
    print("[WARN]  No hue_config.json found. Run setup_hue.py first!")
except Exception as e:
    print(f"[WARN]  Error loading Hue config: {e}")

BRIDGE_IP = HUE_CONFIG.get("bridge_ip", "")
HUE_USERNAME = HUE_CONFIG.get("username", "")

# Gmail Configuration

# Gmail library availability
try:
    from googleapiclient.discovery import build  # already imported above
    from google_auth_oauthlib.flow import InstalledAppFlow  # already imported above
    from google.auth.transport.requests import Request  # already imported above
    GMAIL_AVAILABLE = True
except Exception:
    GMAIL_AVAILABLE = False


GMAIL_TOKEN_FILE = "gmail_token.pickle"
GMAIL_CREDENTIALS_FILE = "gmail_credentials.json"
GMAIL_USER_EMAIL = _household.blue_email()
import threading as _gmail_threading
_gmail_creds = None                       # shared OAuth credentials (lock-protected)
_GMAIL_CREDS_LOCK = _gmail_threading.Lock()
_gmail_tls = _gmail_threading.local()     # per-THREAD service objects


def get_gmail_service():
    """Get a Gmail API service for THIS thread.

    The googleapiclient/httplib2 stack is NOT thread-safe: one shared service
    object used simultaneously from the auto-reply background thread and Flask
    request threads interleaves two conversations on the same SSL connection
    and corrupts the native heap — the whole process dies with 0xc0000374 /
    0xc0000005 in ntdll.dll and NO Python traceback. Rare while Gmail calls
    were occasional; the duet's 8-second /duet/mail/check poll (2026-07-03)
    made the collision routine and crashed the server within minutes.

    Fix: credentials are shared and refreshed under a lock, but each thread
    builds its OWN service (its own HTTP connection). build() uses the bundled
    static discovery document, so a per-thread build costs milliseconds and no
    network round-trip."""
    global _gmail_creds
    if not GMAIL_AVAILABLE:
        raise Exception("Gmail libraries not installed")

    svc = getattr(_gmail_tls, 'service', None)
    if svc is not None:
        return svc

    with _GMAIL_CREDS_LOCK:
        creds = _gmail_creds
        # Load existing token once per process
        if creds is None and os.path.exists(GMAIL_TOKEN_FILE):
            with open(GMAIL_TOKEN_FILE, 'rb') as token:
                creds = pickle.load(token)

        # If no valid credentials, authenticate / refresh
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not os.path.exists(GMAIL_CREDENTIALS_FILE):
                    raise Exception(f"Gmail credentials file not found: {GMAIL_CREDENTIALS_FILE}. " +
                                  "Download from Google Cloud Console and save as gmail_credentials.json")
                flow = InstalledAppFlow.from_client_secrets_file(GMAIL_CREDENTIALS_FILE, GMAIL_SCOPES)
                creds = flow.run_local_server(port=0)

            # Save the credentials
            with open(GMAIL_TOKEN_FILE, 'wb') as token:
                pickle.dump(creds, token)

        _gmail_creds = creds

    svc = build('gmail', 'v1', credentials=creds, cache_discovery=False)
    _gmail_tls.service = svc
    return svc

# IMPROVED Keywords - More comprehensive and specific detection
SEARCH_KEYWORDS = [
    'search', 'look up', 'find out', 'google', 'check online', 'search for',
    'tell me about', 'information on', 'facts about', 'research',
    'check the internet', 'web search', 'online', 'latest', 'recent', 'current',
    'news about', 'who won', 'what happened', 'update on', 'check if'
]

WEATHER_KEYWORDS = [
    'weather', 'temperature', 'forecast', 'rain', 'raining', 'snow', 'snowing',
    'sunny', 'cloudy', 'storm', 'humidity', 'wind', 'windy', 'cold', 'hot',
    'warm', 'degrees', 'celsius', 'fahrenheit', 'climate'
]

LIGHT_KEYWORDS = [
    'light', 'lights', 'lamp', 'lamps', 'brightness', 'dim', 'bright',
    'turn on', 'turn off', 'switch on', 'switch off', 'color', 'colour',
    'mood', 'scene', 'atmosphere', 'illuminate', 'lighting', 'bulb',
    'darker', 'brighter', 'glow', 'hue', 'philips'
]

VISUALIZER_KEYWORDS = [
    'visualizer', 'light show', 'light dance', 'dancing lights', 'party lights',
    'disco', 'strobe', 'color changing', 'dynamic lights', 'animated lights'
]

DOCUMENT_KEYWORDS = [
    'document', 'doc', 'file', 'pdf', 'my documents', 'my files',
    'uploaded', 'contract', 'agreement', 'policy', 'deadline', 'due date',
    'syllabus', 'course', 'assignment', 'exam', 'schedule', 'paper', 'report',
    'memo', 'notes', 'guidelines', 'instructions', 'manual', 'handbook',
    'according to my', 'in my file', 'what does my', 'says in'
]

# ===== NEW: IMPROVED KEYWORD LISTS FOR BETTER TOOL DETECTION =====
# Keywords for RETRIEVING/READING a specific document
DOCUMENT_RETRIEVAL_KEYWORDS = [
    'read me', 'read to me', 'show me', 'display', 'view', 'open',
    'read the', 'show the', 'display the', 'view the', 'open the',
    'entire document', 'full document', 'whole document', 'complete document',
    'the document called', 'the file called', 'document named', 'file named',
    'in your documents folder', 'from your documents', 'from the documents folder'
]

# Keywords for SEARCHING within documents (semantic/RAG search)
DOCUMENT_SEARCH_KEYWORDS = [
    'search my documents', 'search documents', 'find in my documents',
    'what does my document say about', 'according to my documents',
    'in my documents about', 'search for', 'find information about',
    'what information', 'do my documents mention', 'do my files contain'
]

# Keywords for WEB SEARCH (internet search)
WEB_SEARCH_KEYWORDS = [
    'search the web', 'search online', 'google', 'search for online',
    'look up online', 'search the internet', 'find on the web',
    'current', 'latest', 'recent', 'today', 'this week', 'news about',
    'who won', 'what happened', 'check online', 'search google'
]

CREATE_DOCUMENT_KEYWORDS = [
    'create document', 'create file', 'write document', 'write file',
    'make document', 'make file', 'save document', 'save file',
    'create a', 'write a', 'make a', 'save as',
    'shopping list', 'todo list', 'to-do list', 'to do list',
    'notes', 'recipe', 'list for', 'write me', 'create me'
]

# Gmail keywords
GMAIL_READ_KEYWORDS = [
    'email', 'emails', 'gmail', 'inbox', 'messages', 'mail',
    'check my email', 'read email', 'show email', 'recent email',
    'unread', 'new messages', 'latest messages', 'my inbox',
    'email from', 'message from', 'email about'
]

GMAIL_SEND_KEYWORDS = [
    'send email', 'email to', 'write email', 'compose email',
    'send message', 'send a message', 'email', 'mail to',
    'send to', 'message to', 'draft email'
]

BROWSE_KEYWORDS = [
    'browse', 'open url', 'open website', 'visit website', 'visit url',
    'go to', 'navigate to', 'fetch', 'read this page', 'open this',
    'visit this', 'load this page', 'show me this website', 'http://', 'https://',
    'www.', '.com', '.org', '.net', 'summarize this page', 'what does this say'
]


MUSIC_PLAY_KEYWORDS = [
    'play', 'play music', 'play song', 'play some', 'put on', 'listen to',
    'start playing', 'i want to hear', 'can you play'
]

MUSIC_CONTROL_KEYWORDS = [
    'pause', 'stop music', 'skip', 'next song', 'previous song', 'volume',
    'resume', 'unpause', 'mute', 'unmute', 'louder', 'quieter',
    'next track', 'previous track', 'turn up', 'turn down', 'stop playing'
]

# Words that indicate this is NOT a tool request
NO_TOOL_KEYWORDS = [
    'hello', 'hi ', 'hey', 'good morning', 'good afternoon', 'good evening',
    'how are you', 'whats up', 'tell me a joke', 'who are you', 'what are you',
    'thank you', 'thanks', 'goodbye', 'bye', 'see you'
]

# Basic color presets
COLOR_MAP = {
    "red": {"hue": 0, "sat": 254},
    "orange": {"hue": 5000, "sat": 254},
    "yellow": {"hue": 12750, "sat": 254},
    "green": {"hue": 25500, "sat": 254},
    "cyan": {"hue": 30000, "sat": 254},
    "blue": {"hue": 46920, "sat": 254},
    "purple": {"hue": 50000, "sat": 254},
    "pink": {"hue": 56100, "sat": 254},
    "white": {"hue": 0, "sat": 0},
    "warm white": {"hue": 8000, "sat": 140, "ct": 400},
    "cool white": {"hue": 40000, "sat": 50, "ct": 200},
}

# MOOD/SCENE PRESETS [MOOD]
MOOD_PRESETS = {
    # === NATURE ===
    "moonlight": {
        "description": "Cool, dim blues and silvers like moonlight",
        "settings": [
            {"hue": 46920, "sat": 200, "bri": 80},
            {"hue": 46000, "sat": 150, "bri": 100},
            {"hue": 48000, "sat": 100, "bri": 60},
            {"ct": 200, "bri": 70},
        ]
    },
    "sunset": {
        "description": "Warm oranges, reds, and purples like a sunset",
        "settings": [
            {"hue": 5000, "sat": 254, "bri": 200},
            {"hue": 1000, "sat": 254, "bri": 180},
            {"hue": 50000, "sat": 200, "bri": 150},
            {"hue": 0, "sat": 254, "bri": 160},
        ]
    },
    "sunrise": {
        "description": "Gradual warm colors like sunrise",
        "settings": [
            {"hue": 8000, "sat": 200, "bri": 100},
            {"hue": 6000, "sat": 240, "bri": 150},
            {"hue": 5000, "sat": 254, "bri": 180},
            {"ct": 350, "bri": 200},
        ]
    },
    "ocean": {
        "description": "Deep blues and teals like the ocean",
        "settings": [
            {"hue": 46920, "sat": 254, "bri": 180},
            {"hue": 44000, "sat": 220, "bri": 200},
            {"hue": 35000, "sat": 240, "bri": 190},
            {"hue": 30000, "sat": 200, "bri": 170},
        ]
    },
    "forest": {
        "description": "Various greens like a forest",
        "settings": [
            {"hue": 25500, "sat": 254, "bri": 180},
            {"hue": 27000, "sat": 230, "bri": 160},
            {"hue": 24000, "sat": 200, "bri": 170},
            {"hue": 26000, "sat": 180, "bri": 150},
        ]
    },
    "tropical": {
        "description": "Vibrant greens and blues like a tropical paradise",
        "settings": [
            {"hue": 30000, "sat": 254, "bri": 200},
            {"hue": 25500, "sat": 254, "bri": 210},
            {"hue": 35000, "sat": 240, "bri": 190},
            {"hue": 28000, "sat": 230, "bri": 200},
        ]
    },
    "arctic": {
        "description": "Icy blues and whites like the arctic",
        "settings": [
            {"hue": 46920, "sat": 180, "bri": 200},
            {"ct": 150, "bri": 220},
            {"hue": 48000, "sat": 120, "bri": 210},
            {"ct": 180, "bri": 200},
        ]
    },
    "galaxy": {
        "description": "Deep purples and blues like outer space",
        "settings": [
            {"hue": 50000, "sat": 254, "bri": 150},
            {"hue": 48000, "sat": 230, "bri": 130},
            {"hue": 46920, "sat": 254, "bri": 120},
            {"hue": 52000, "sat": 240, "bri": 140},
        ]
    },
    "aurora": {
        "description": "Northern lights - greens and purples dancing",
        "settings": [
            {"hue": 25500, "sat": 254, "bri": 180},
            {"hue": 50000, "sat": 254, "bri": 160},
            {"hue": 35000, "sat": 240, "bri": 170},
            {"hue": 46920, "sat": 200, "bri": 150},
        ]
    },
    "thunderstorm": {
        "description": "Dark blues with flashes of white",
        "settings": [
            {"hue": 46920, "sat": 254, "bri": 40},
            {"hue": 48000, "sat": 200, "bri": 30},
            {"hue": 44000, "sat": 220, "bri": 35},
        ]
    },
    "beach": {
        "description": "Sandy yellows and ocean blues",
        "settings": [
            {"hue": 10000, "sat": 180, "bri": 200},
            {"hue": 35000, "sat": 200, "bri": 180},
            {"hue": 8000, "sat": 160, "bri": 210},
            {"hue": 40000, "sat": 180, "bri": 190},
        ]
    },
    "desert": {
        "description": "Warm sandy oranges and dusty browns",
        "settings": [
            {"hue": 6000, "sat": 200, "bri": 200},
            {"hue": 5000, "sat": 220, "bri": 180},
            {"hue": 8000, "sat": 180, "bri": 190},
            {"hue": 4000, "sat": 240, "bri": 170},
        ]
    },
    "rainforest": {
        "description": "Lush deep greens with hints of mist",
        "settings": [
            {"hue": 25500, "sat": 254, "bri": 140},
            {"hue": 27000, "sat": 230, "bri": 130},
            {"hue": 23000, "sat": 210, "bri": 150},
            {"hue": 30000, "sat": 180, "bri": 160},
        ]
    },
    
    # === ACTIVITIES ===
    "focus": {
        "description": "Bright, cool white for concentration",
        "settings": [
            {"ct": 200, "bri": 254},
            {"ct": 210, "bri": 240},
            {"ct": 220, "bri": 250},
        ]
    },
    "relax": {
        "description": "Warm, dim lighting for relaxation",
        "settings": [
            {"ct": 400, "bri": 120},
            {"ct": 420, "bri": 110},
            {"ct": 390, "bri": 130},
            {"ct": 410, "bri": 115},
        ]
    },
    "energize": {
        "description": "Very bright white to wake you up",
        "settings": [
            {"ct": 250, "bri": 254},
            {"ct": 240, "bri": 254},
            {"ct": 260, "bri": 254},
        ]
    },
    "reading": {
        "description": "Warm but bright for comfortable reading",
        "settings": [
            {"ct": 350, "bri": 254},
            {"ct": 340, "bri": 245},
            {"ct": 360, "bri": 250},
        ]
    },
    "movie": {
        "description": "Very dim for watching movies",
        "settings": [
            {"hue": 46920, "sat": 200, "bri": 30},
            {"hue": 0, "sat": 0, "bri": 20},
            {"hue": 0, "sat": 0, "bri": 25},
        ]
    },
    "gaming": {
        "description": "Vibrant colors for immersive gaming",
        "settings": [
            {"hue": 50000, "sat": 254, "bri": 180},
            {"hue": 0, "sat": 254, "bri": 160},
            {"hue": 25500, "sat": 254, "bri": 170},
            {"hue": 46920, "sat": 254, "bri": 175},
        ]
    },
    "workout": {
        "description": "High energy reds and oranges",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 254},
            {"hue": 5000, "sat": 254, "bri": 240},
            {"hue": 2000, "sat": 254, "bri": 250},
        ]
    },
    "yoga": {
        "description": "Calm purples and soft blues for meditation",
        "settings": [
            {"hue": 50000, "sat": 150, "bri": 100},
            {"hue": 46920, "sat": 120, "bri": 90},
            {"hue": 48000, "sat": 140, "bri": 95},
        ]
    },
    "meditation": {
        "description": "Very dim, peaceful lighting",
        "settings": [
            {"hue": 46920, "sat": 100, "bri": 40},
            {"hue": 50000, "sat": 80, "bri": 35},
            {"ct": 450, "bri": 30},
        ]
    },
    "cooking": {
        "description": "Bright warm white for the kitchen",
        "settings": [
            {"ct": 300, "bri": 254},
            {"ct": 310, "bri": 250},
            {"ct": 290, "bri": 254},
        ]
    },
    "dinner": {
        "description": "Warm candlelight ambiance for dining",
        "settings": [
            {"hue": 6000, "sat": 200, "bri": 140},
            {"hue": 5500, "sat": 220, "bri": 130},
            {"hue": 6500, "sat": 180, "bri": 150},
        ]
    },
    "sleep": {
        "description": "Very dim red to help you fall asleep",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 20},
            {"hue": 1000, "sat": 254, "bri": 15},
            {"hue": 500, "sat": 254, "bri": 18},
        ]
    },
    "wakeup": {
        "description": "Gradually brightening warm light",
        "settings": [
            {"ct": 400, "bri": 150},
            {"ct": 350, "bri": 200},
            {"ct": 300, "bri": 254},
        ]
    },
    
    # === MOODS ===
    "romance": {
        "description": "Soft reds and pinks, dim and intimate",
        "settings": [
            {"hue": 56100, "sat": 220, "bri": 100},
            {"hue": 0, "sat": 200, "bri": 80},
            {"hue": 1000, "sat": 180, "bri": 90},
            {"hue": 56500, "sat": 200, "bri": 85},
        ]
    },
    "party": {
        "description": "Bright, vibrant colors for celebration",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 254},
            {"hue": 46920, "sat": 254, "bri": 254},
            {"hue": 25500, "sat": 254, "bri": 254},
            {"hue": 12750, "sat": 254, "bri": 254},
            {"hue": 50000, "sat": 254, "bri": 254},
        ]
    },
    "cozy": {
        "description": "Warm amber glow like firelight",
        "settings": [
            {"ct": 450, "bri": 140},
            {"ct": 470, "bri": 130},
            {"hue": 6000, "sat": 200, "bri": 150},
        ]
    },
    "fireplace": {
        "description": "Flickering oranges and reds like a fire",
        "settings": [
            {"hue": 5000, "sat": 254, "bri": 180},
            {"hue": 3000, "sat": 254, "bri": 160},
            {"hue": 1000, "sat": 254, "bri": 170},
            {"hue": 6000, "sat": 240, "bri": 190},
        ]
    },
    "candle": {
        "description": "Soft flickering candlelight",
        "settings": [
            {"hue": 6000, "sat": 254, "bri": 100},
            {"hue": 5500, "sat": 254, "bri": 90},
            {"hue": 6500, "sat": 240, "bri": 95},
        ]
    },
    "zen": {
        "description": "Minimalist calm with soft whites",
        "settings": [
            {"ct": 350, "bri": 100},
            {"ct": 360, "bri": 95},
            {"ct": 340, "bri": 105},
        ]
    },
    "spa": {
        "description": "Relaxing blues and soft greens",
        "settings": [
            {"hue": 35000, "sat": 150, "bri": 130},
            {"hue": 46920, "sat": 120, "bri": 140},
            {"hue": 38000, "sat": 140, "bri": 135},
        ]
    },
    "club": {
        "description": "Intense dance club vibes",
        "settings": [
            {"hue": 50000, "sat": 254, "bri": 254},
            {"hue": 0, "sat": 254, "bri": 254},
            {"hue": 46920, "sat": 254, "bri": 254},
        ]
    },
    "disco": {
        "description": "Retro disco colors",
        "settings": [
            {"hue": 50000, "sat": 254, "bri": 220},
            {"hue": 10000, "sat": 254, "bri": 230},
            {"hue": 35000, "sat": 254, "bri": 210},
            {"hue": 0, "sat": 254, "bri": 225},
        ]
    },
    "concert": {
        "description": "Stage lighting intensity",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 254},
            {"hue": 46920, "sat": 254, "bri": 254},
            {"hue": 25500, "sat": 254, "bri": 254},
        ]
    },
    "chill": {
        "description": "Laid back cool tones",
        "settings": [
            {"hue": 46920, "sat": 150, "bri": 150},
            {"hue": 48000, "sat": 130, "bri": 140},
            {"ct": 300, "bri": 160},
        ]
    },
    "warm": {
        "description": "Comfortable warm white",
        "settings": [
            {"ct": 400, "bri": 200},
            {"ct": 420, "bri": 190},
            {"ct": 380, "bri": 210},
        ]
    },
    "cool": {
        "description": "Crisp cool white",
        "settings": [
            {"ct": 200, "bri": 220},
            {"ct": 180, "bri": 230},
            {"ct": 220, "bri": 210},
        ]
    },
    "bright": {
        "description": "Maximum brightness",
        "settings": [
            {"ct": 250, "bri": 254},
            {"ct": 250, "bri": 254},
            {"ct": 250, "bri": 254},
        ]
    },
    "dim": {
        "description": "Very low light",
        "settings": [
            {"ct": 400, "bri": 50},
            {"ct": 400, "bri": 45},
            {"ct": 400, "bri": 55},
        ]
    },
    "night": {
        "description": "Minimal nightlight",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 10},
            {"hue": 5000, "sat": 200, "bri": 15},
        ]
    },
    "natural": {
        "description": "Daylight simulation",
        "settings": [
            {"ct": 250, "bri": 254},
            {"ct": 260, "bri": 250},
            {"ct": 240, "bri": 254},
        ]
    },
    
    # === HOLIDAYS ===
    "christmas": {
        "description": "Red and green holiday cheer",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 200},
            {"hue": 25500, "sat": 254, "bri": 200},
            {"hue": 0, "sat": 254, "bri": 200},
            {"hue": 25500, "sat": 254, "bri": 200},
        ]
    },
    "halloween": {
        "description": "Spooky oranges and purples",
        "settings": [
            {"hue": 5000, "sat": 254, "bri": 180},
            {"hue": 50000, "sat": 254, "bri": 140},
            {"hue": 5500, "sat": 254, "bri": 170},
        ]
    },
    "valentines": {
        "description": "Romantic reds and pinks",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 160},
            {"hue": 56100, "sat": 220, "bri": 150},
            {"hue": 1000, "sat": 254, "bri": 155},
        ]
    },
    "easter": {
        "description": "Soft pastels",
        "settings": [
            {"hue": 56100, "sat": 100, "bri": 200},
            {"hue": 35000, "sat": 80, "bri": 210},
            {"hue": 10000, "sat": 90, "bri": 205},
            {"hue": 50000, "sat": 85, "bri": 195},
        ]
    },
    "july4": {
        "description": "Red, white, and blue patriotic",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 200},
            {"ct": 200, "bri": 254},
            {"hue": 46920, "sat": 254, "bri": 200},
        ]
    },
    "stpatricks": {
        "description": "Irish green",
        "settings": [
            {"hue": 25500, "sat": 254, "bri": 200},
            {"hue": 26000, "sat": 240, "bri": 210},
            {"hue": 24500, "sat": 254, "bri": 195},
        ]
    },
    "hanukkah": {
        "description": "Blue and white celebration",
        "settings": [
            {"hue": 46920, "sat": 254, "bri": 200},
            {"ct": 200, "bri": 220},
            {"hue": 46920, "sat": 254, "bri": 200},
        ]
    },
    "newyear": {
        "description": "Sparkling gold and silver",
        "settings": [
            {"hue": 8000, "sat": 200, "bri": 220},
            {"ct": 180, "bri": 230},
            {"hue": 9000, "sat": 180, "bri": 210},
        ]
    },
    
    # === COLORS ===
    "red": {
        "description": "Pure red",
        "settings": [{"hue": 0, "sat": 254, "bri": 200}]
    },
    "blue": {
        "description": "Pure blue",
        "settings": [{"hue": 46920, "sat": 254, "bri": 200}]
    },
    "green": {
        "description": "Pure green",
        "settings": [{"hue": 25500, "sat": 254, "bri": 200}]
    },
    "purple": {
        "description": "Pure purple",
        "settings": [{"hue": 50000, "sat": 254, "bri": 200}]
    },
    "orange": {
        "description": "Pure orange",
        "settings": [{"hue": 5000, "sat": 254, "bri": 200}]
    },
    "yellow": {
        "description": "Pure yellow",
        "settings": [{"hue": 10000, "sat": 254, "bri": 200}]
    },
    "pink": {
        "description": "Soft pink",
        "settings": [{"hue": 56100, "sat": 200, "bri": 200}]
    },
    "cyan": {
        "description": "Cyan/Teal",
        "settings": [{"hue": 35000, "sat": 254, "bri": 200}]
    },
    "white": {
        "description": "Pure white",
        "settings": [{"ct": 250, "bri": 254}]
    },
    "rainbow": {
        "description": "Full spectrum colors",
        "settings": [
            {"hue": 0, "sat": 254, "bri": 200},
            {"hue": 10000, "sat": 254, "bri": 200},
            {"hue": 25500, "sat": 254, "bri": 200},
            {"hue": 35000, "sat": 254, "bri": 200},
            {"hue": 46920, "sat": 254, "bri": 200},
            {"hue": 50000, "sat": 254, "bri": 200},
        ]
    },
}


# ===== MUSIC FUNCTIONS =====

def init_youtube_music():
    """Initialize YouTube Music API."""
    global YOUTUBE_MUSIC_BROWSER
    if YOUTUBE_MUSIC_BROWSER is None:
        try:
            from ytmusicapi import YTMusic
            YOUTUBE_MUSIC_BROWSER = YTMusic()
            print("[OK] YouTube Music initialized")
            return True
        except ImportError:
            print("[WARN]  ytmusicapi not installed. Install with: pip install ytmusicapi")
            return False
        except Exception as e:
            print(f"[WARN]  Error initializing YouTube Music: {e}")
            return False
    return True


def search_youtube_music(query: str, limit: int = 5) -> List[Dict]:
    """Search for songs on YouTube Music."""
    if not init_youtube_music():
        return []

    try:
        results = YOUTUBE_MUSIC_BROWSER.search(query, filter="songs", limit=limit)
        return results
    except Exception as e:
        print(f"   [ERROR] Error searching YouTube Music: {e}")
        return []


def get_music_mood(query: str, song_info: dict = None) -> str:
    """Determine appropriate light mood based on music query."""
    query_lower = query.lower()

    # Genre/vibe detection
    if any(word in query_lower for word in ['relax', 'calm', 'chill', 'ambient', 'peaceful', 'meditation', 'sleep', 'quiet']):
        return 'relax'
    elif any(word in query_lower for word in ['party', 'dance', 'edm', 'club', 'rave', 'celebration', 'upbeat', 'fun']):
        return 'party'
    elif any(word in query_lower for word in ['romantic', 'love', 'ballad', 'slow dance', 'valentine', 'intimate']):
        return 'romance'
    elif any(word in query_lower for word in ['energize', 'workout', 'pump up', 'hype', 'rock', 'metal', 'hard', 'intense']):
        return 'energize'
    elif any(word in query_lower for word in ['jazz', 'lounge', 'smooth', 'sophisticated', 'cool', 'mellow']):
        return 'moonlight'
    elif any(word in query_lower for word in ['tropical', 'beach', 'island', 'reggae', 'caribbean', 'summer']):
        return 'tropical'
    elif any(word in query_lower for word in ['blues', 'soul', 'moody', 'melancholy', 'sad']):
        return 'ocean'
    elif any(word in query_lower for word in ['classical', 'orchestra', 'symphony', 'piano', 'study', 'concentrate']):
        return 'focus'
    elif any(word in query_lower for word in ['sunset', 'golden hour', 'evening', 'dusk']):
        return 'sunset'
    elif any(word in query_lower for word in ['fire', 'cozy', 'warm', 'acoustic', 'folk']):
        return 'fireplace'
    elif any(word in query_lower for word in ['space', 'cosmic', 'stars', 'galaxy', 'ambient', 'electronic']):
        return 'galaxy'
    elif any(word in query_lower for word in ['forest', 'nature', 'green', 'earth', 'natural']):
        return 'forest'
    elif any(word in query_lower for word in ['arctic', 'ice', 'winter', 'frozen', 'cold']):
        return 'arctic'
    elif any(word in query_lower for word in ['sunrise', 'morning', 'dawn', 'wake up']):
        return 'sunrise'
    else:
        # Default party mood for general music
        return 'party'


def play_music(query: str, service: str = "youtube_music") -> str:
    """
    Play music based on query and automatically sync lights.

    Args:
        query: Song name, artist, or search query
        service: "youtube_music" or "amazon_music"
    """
    print(f"   [MUSIC] Playing music: '{query}' on {service}")

    if service == "youtube_music":
        # Search for the song
        results = search_youtube_music(query, limit=1)

        if not results:
            return f"Couldn't find any songs matching '{query}' on YouTube Music"

        # Get the first result
        song = results[0]
        song_title = song.get('title', 'Unknown')
        artists = song.get('artists', [])
        artist_names = ", ".join([a.get('name', '') for a in artists]) if artists else "Unknown Artist"
        video_id = song.get('videoId', '')

        if not video_id:
            return f"Found '{song_title}' by {artist_names}, but couldn't get playback URL"

        # Construct YouTube Music URL
        url = f"https://music.youtube.com/watch?v={video_id}"

        # **NEW: Sync lights with music vibe**
        light_sync_msg = ""
        if BRIDGE_IP and HUE_USERNAME:
            try:
                mood = get_music_mood(query, song)
                print(f"   [SYNC] Syncing lights to '{mood}' mood for this music")
                light_result = apply_mood_to_lights(mood)
                print(f"   [LIGHT] {light_result}")
                light_sync_msg = f"\n💡 Lights set to '{mood}' mood"
            except Exception as e:
                print(f"   [WARN] Couldn't sync lights: {e}")

        # Open in browser
        try:
            webbrowser.open(url)
            return f"🎵 Now playing: '{song_title}' by {artist_names}{light_sync_msg}"
        except Exception as e:
            return f"Found '{song_title}' by {artist_names}, but couldn't open browser: {str(e)}\nURL: {url}"

    elif service == "amazon_music":
        # Amazon Music web search URL
        search_url = f"https://music.amazon.com/search/{requests.utils.quote(query)}"

        # Sync lights for Amazon Music too
        light_sync_msg = ""
        if BRIDGE_IP and HUE_USERNAME:
            try:
                mood = get_music_mood(query)
                apply_mood_to_lights(mood)
                light_sync_msg = f"\n💡 Lights synced to '{mood}' mood"
            except Exception:
                _swallowed()

        try:
            webbrowser.open(search_url)
            return f"🎵 Opening Amazon Music search for '{query}'{light_sync_msg}"
        except Exception as e:
            return f"Couldn't open Amazon Music: {str(e)}"

    else:
        return f"Unknown music service: {service}"


def search_music_info(query: str) -> str:
    """Search for music and return info without playing."""
    print(f"   [SEARCH] Searching for music info: '{query}'")

    results = search_youtube_music(query, limit=5)

    if not results:
        return f"Couldn't find any songs matching '{query}'"

    # Format results
    formatted_results = []
    for i, song in enumerate(results, 1):
        title = song.get('title', 'Unknown')
        artists = song.get('artists', [])
        artist_names = ", ".join([a.get('name', '') for a in artists]) if artists else "Unknown"
        album = song.get('album', {}).get('name', '') if song.get('album') else ''
        duration = song.get('duration', '')

        result_str = f"{i}. '{title}' by {artist_names}"
        if album:
            result_str += f" (Album: {album})"
        if duration:
            result_str += f" - {duration}"

        formatted_results.append(result_str)

    return "[MUSIC] Found these songs:\n\n" + "\n".join(formatted_results)


def control_music(action: str) -> str:
    """
    Control music playback using SYSTEM-WIDE media keys.
    Works from ANY window - no need to focus YouTube Music!

    Args:
        action: Control action - "pause", "resume", "next", "previous", "volume_up", "volume_down"
    """
    print(f"   [MUSIC] Controlling music: {action}")

    try:
        import pyautogui
    except ImportError:
        return "Music control requires pyautogui. Install with: pip install pyautogui"

    action_lower = action.lower()

    # FIXED: Use system-wide media keys instead of application-specific shortcuts
    # These work regardless of which window has focus!

    if action_lower in ["pause", "resume", "play_pause"]:
        # Use the system media play/pause key
        try:
            pyautogui.press('playpause')
            return "🎵 Toggled play/pause"
        except Exception:
            # Fallback for systems that don't recognize 'playpause'
            try:
                pyautogui.press('play')
                return "🎵 Toggled play/pause"
            except Exception:
                return "⚠️ Media key not supported on this system"

    elif action_lower == "next":
        # Use the system next track media key
        try:
            pyautogui.press('nexttrack')
            return "🎵 Skipped to next track"
        except Exception:
            return "⚠️ Next track key not supported on this system"

    elif action_lower == "previous":
        # Use the system previous track media key
        try:
            pyautogui.press('prevtrack')
            return "🎵 Went to previous track"
        except Exception:
            return "⚠️ Previous track key not supported on this system"

    elif action_lower == "volume_up":
        # Use system volume up key
        try:
            pyautogui.press('volumeup')
            return "🎵 Volume increased"
        except Exception:
            return "⚠️ Volume key not supported on this system"

    elif action_lower == "volume_down":
        # Use system volume down key
        try:
            pyautogui.press('volumedown')
            return "🎵 Volume decreased"
        except Exception:
            return "⚠️ Volume key not supported on this system"

    elif action_lower == "mute":
        # Use system mute key
        try:
            pyautogui.press('volumemute')
            return "🎵 Toggled mute"
        except Exception:
            return "⚠️ Mute key not supported on this system"

    else:
        return f"Unknown music control action: {action}. Available: pause, resume, next, previous, volume_up, volume_down, mute"


# ===== MUSIC VISUALIZER (ADVANCED FEATURE) =====

# Global variable to track visualizer state
_visualizer_active = False
_visualizer_thread = None

# Global variable to store images that need to be shown to vision model
# ================================================================================
# VISION IMAGE QUEUE SYSTEM (Improved)
# ================================================================================
from dataclasses import dataclass
from typing import Set

@dataclass
class ImageInfo:
    """Information about an image to be shown to the vision model."""
    filename: str
    filepath: str
    hash: str
    is_camera_capture: bool
    added_at: str
    is_ambient: bool = False   # kid "look" frame: warm/brief prompt, no face-rec dump

class VisionImageQueue:
    """
    Manages the queue of images to be shown to the vision model.

    IMPROVEMENTS:
    - Separates NEW images from OLD images
    - Tracks which images have been viewed
    - Prevents showing the same image multiple times
    - Purges old camera captures from conversation context
    """

    def __init__(self):
        self.pending_images: List[ImageInfo] = []
        self.viewed_images: Set[str] = set()

    def clear(self):
        """Clear all pending images."""
        print(f"   [VISION-QUEUE] Clearing {len(self.pending_images)} pending images")
        self.pending_images = []

    def add_image(self, filepath: str, filename: str, is_camera: bool = False,
                  is_ambient: bool = False, force: bool = False):
        """Add an image to the queue to be shown. `force` bypasses the
        already-viewed dedup (a kid "look" must always present the frame, even
        if the scene is identical to a previous one)."""
        import hashlib
        hash_md5 = hashlib.md5()
        with open(filepath, "rb") as f:
            for chunk in iter(lambda: f.read(4096), b""):
                hash_md5.update(chunk)
        img_hash = hash_md5.hexdigest()

        if is_camera:
            # Clear old camera images
            self.pending_images = [img for img in self.pending_images
                                  if not img.is_camera_capture]
            print(f"   [VISION-QUEUE] New camera image, cleared old camera images")

        if force or img_hash not in self.viewed_images:
            import datetime
            self.pending_images.append(ImageInfo(
                filename=filename,
                filepath=filepath,
                hash=img_hash,
                is_camera_capture=is_camera,
                added_at=datetime.datetime.now().isoformat(),
                is_ambient=is_ambient
            ))
            print(f"   [VISION-QUEUE] Added {filename} (hash: {img_hash[:8]})")
        else:
            print(f"   [VISION-QUEUE] Skipped {filename} - already viewed")

    def mark_as_viewed(self):
        """Mark all current pending images as viewed."""
        for img in self.pending_images:
            self.viewed_images.add(img.hash)
        print(f"   [VISION-QUEUE] Marked {len(self.pending_images)} images as viewed")

    def has_images(self) -> bool:
        """Check if there are pending images."""
        return len(self.pending_images) > 0


# The chat page names its own window (browser tab) in this header on every
# attachment, eye frame and message, so an image staged in one window is seen
# by that window's next message only. With one queue for the whole server, a
# photo attached on the phone could be described in a conversation running on
# the PC at the same moment, or by Panel (2026-12-15).
_CHAT_WINDOW_HEADER = "X-Blue-Chat-Window"
_CHAT_WINDOW_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def _chat_window() -> str:
    """The chat window this request came from; '' for anything else: a page
    that sends no window (Panel, an older chat page), the email thread,
    background work."""
    try:
        from flask import has_request_context
        if not has_request_context():
            return ""
        window = (request.headers.get(_CHAT_WINDOW_HEADER) or "").strip()
    except Exception:
        return ""
    return window if _CHAT_WINDOW_RE.match(window) else ""


class ChatWindowVisionQueues:
    """The vision queue: one VisionImageQueue per chat window, behind that
    class's own interface, so every caller (add_image, has_images,
    pending_images, ...) reaches the queue of the window its request came
    from without knowing it. Everything without a window shares the ''
    queue, as the whole server used to.

    A window's queue is dropped after a day unused: a window has an id per
    page load, so closed tabs would otherwise pile up."""

    IDLE_SECONDS = 24 * 3600

    def __init__(self):
        self._queues: Dict[str, VisionImageQueue] = {}
        self._used: Dict[str, float] = {}
        self._lock = threading.Lock()

    def for_window(self, window: str) -> VisionImageQueue:
        now = _time.time()
        with self._lock:
            for stale in [w for w, at in self._used.items()
                          if w and now - at > self.IDLE_SECONDS]:
                self._queues.pop(stale, None)
                self._used.pop(stale, None)
            queue = self._queues.get(window)
            if queue is None:
                queue = self._queues[window] = VisionImageQueue()
            self._used[window] = now
            return queue

    def __getattr__(self, name):
        if name.startswith("_"):
            # Its own fields (before __init__ set them, e.g. in a copy) and
            # dunders are never a window queue's.
            raise AttributeError(name)
        return getattr(self.for_window(_chat_window()), name)

    def __setattr__(self, name, value):
        if name in ("pending_images", "viewed_images"):
            setattr(self.for_window(_chat_window()), name, value)
        else:
            object.__setattr__(self, name, value)


_vision_queue = ChatWindowVisionQueues()

# Track image paths from the last vision injection so we can save the LLM's description
_last_vision_image_paths = []
# Deterministic face matches for those same paths. This is carried separately
# from the LLM's prose so a correct embedding match cannot disappear when the
# model omits a name, and so recognition provenance reaches regular memory.
_last_vision_recognition = {"observer": "blue", "matches": []}

# Inside a chat turn those two belong to the turn, not the module. They were
# plain globals, so when two windows were answered at once one turn's reply
# could be saved as the description of the other turn's photo, with the
# other photo's face matches. A turn now keeps its own copies on _CHAT_TURN,
# set empty when it starts (_process_with_tools_turn), and only reads those.
# The module copies are still written, for code outside a turn and the tests.
_TURN_VISION_NAMES = ("_last_vision_image_paths", "_last_vision_recognition")


def _in_chat_turn() -> bool:
    return getattr(_CHAT_TURN, "robot", None) is not None


def _turn_vision(name: str):
    if _in_chat_turn() and hasattr(_CHAT_TURN, name):
        return getattr(_CHAT_TURN, name)
    return globals()[name]


def _set_turn_vision(name: str, value) -> None:
    if name not in _TURN_VISION_NAMES:
        raise KeyError(name)
    globals()[name] = value
    if _in_chat_turn():
        setattr(_CHAT_TURN, name, value)


# Sticky reference to the most recently shown image, so chat follow-ups
# ("what color is it?") can reuse it for a short window without re-uploading.
# Kept separate from _last_vision_image_paths, which the observation logger
# clears after each turn. Reused only in the chat window it was shown in: each
# window's queue has its own record of what it has seen, so in another window
# the image would be new and shown there.
_recent_image_paths = []
_recent_image_at = 0.0
_recent_image_window = ""

# Is a message still about the photo just shown? The old test matched cues as
# substrings ("it" in "with", "right" in "alright") and took any message of
# five words or fewer, so "thanks!" counted; it never mattered only because
# the photo was never actually brought back (2026-12-15). Whole words now,
# and a question or a look-request is needed unless the photo is named.
_IMAGE_NAMED_RE = re.compile(
    r"\b(image|images|photo|photos|photograph|picture|pictures|pic|pics|"
    r"screenshot|snapshot|selfie)\b")
_IMAGE_DETAIL_RE = re.compile(
    r"\b(colou?rs?|colou?red|wearing|wears?|background|foreground|behind|"
    r"holding|corner|shirt|hat|sign|writing|written|zoom|closer|describe|"
    r"breed|standing|sitting|faces?|hair|eyes|expression|"
    r"in front|on the (left|right)|to the (left|right)|look(s)? like|look again|"
    r"what does (it|that|this) say|how many (people|persons|kids|children|cats|dogs)"
    r")\b")
_IMAGE_POINTING_RE = re.compile(
    r"\b(it|its|it's|this|that|that's|these|those|he|she|he's|she's|they|"
    r"them|him|her|there)\b")
# "What time is it?", "is it raining?", "is that right?": the pronoun points
# at the day or at what Blue just said, not at the photo.
_IMAGE_NOT_ABOUT_RE = re.compile(
    r"\b(time|weather|day|date|today|tonight|tomorrow|yesterday|week|weekend|"
    r"morning|afternoon|evening|raining|rain|snowing|snow|going|late|early|"
    r"outside|temperature|cold|hot|right|true|correct|ok|okay|fine|mean|"
    r"means|work|works|worth|cost|costs|price)\b")
_IMAGE_ASKING_RE = re.compile(
    r"^(what|what's|whats|who|who's|whos|which|where|how|why|is|are|was|were|"
    r"does|do|did|can|could|would|will|describe|tell|look|zoom|read|count|"
    r"show)\b")


def _refers_to_recent_image(text: str) -> bool:
    """Is the user still asking about the image they just shared?

    True when the message names the photo ("the photo is blurry"), or asks
    about a visible detail ("what's in the background?"), or asks a short
    question that points at something ("what is it?", "who's that?") that
    isn't the time, the weather or what Blue just said. Small talk
    ("thanks!", "ok cool") and new subjects are not."""
    t = re.sub(r"[‘’]", "'", (text or "").lower()).strip()
    if not t:
        return False
    if _IMAGE_NAMED_RE.search(t):
        return True
    if not ("?" in t or _IMAGE_ASKING_RE.match(t)):
        return False
    if _IMAGE_DETAIL_RE.search(t):
        return True
    return (len(t.split()) <= 8 and bool(_IMAGE_POINTING_RE.search(t))
            and not _IMAGE_NOT_ABOUT_RE.search(t))


def _save_visual_observation(description: str, observer: str = None):
    """Save vision prose plus deterministic recognition into regular memory."""
    shown = _turn_vision("_last_vision_image_paths")
    recognition = _turn_vision("_last_vision_recognition") or {}
    if not shown or not description or not VISUAL_MEMORY_AVAILABLE:
        _set_turn_vision("_last_vision_image_paths", [])
        _set_turn_vision("_last_vision_recognition", {"observer": "blue", "matches": []})
        return

    try:
        vm = get_visual_memory()
        image_path = shown[0]

        # Compute image hash
        import hashlib
        img_hash = None
        try:
            h = hashlib.md5()
            with open(image_path, "rb") as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    h.update(chunk)
            img_hash = h.hexdigest()
        except Exception:
            _swallowed()

        # Extract known people mentioned in the description. Match the full
        # name OR the first name, with word boundaries — "Stella Andoff" must
        # be spotted when the model writes just "Stella", and a short name
        # must not fire inside another word ("Sam" in "samples").
        known_people = vm.get_recognition_people()
        desc_lower = description.lower()
        described_people = []
        for p in known_people:
            full = (p.get('name') or '').strip()
            if not full:
                continue
            first = full.split()[0]
            candidates = {full} | ({first} if len(first) >= 3 else set())
            if any(re.search(r'\b' + re.escape(nm) + r'\b', description, re.I)
                   for nm in candidates):
                described_people.append(full)

        observer = str(
            observer
            or recognition.get("observer")
            or _active_chat_robot()
        ).strip().lower()
        raw_matches = recognition.get("matches") or []
        recognition_matches = []
        for match in raw_matches:
            if not isinstance(match, dict) or not match.get("name"):
                continue
            recognition_matches.append({
                "name": vm.resolve_person_name(match["name"]),
                "confidence": match.get("confidence"),
                "method": match.get("method") or "opencv_sface",
            })
        recognized_people = [match["name"] for match in recognition_matches]
        people_present = vm.canonicalize_people(
            recognized_people + described_people)

        # Extract location from description (word-boundary match)
        location = None
        known_places = vm.get_all_places()
        for place in known_places:
            pn = (place.get('name') or '').strip()
            if pn and re.search(r'\b' + re.escape(pn) + r'\b', description, re.I):
                location = pn
                break
        # Fallback location keywords
        if not location:
            loc_keywords = {'office': 'Office', 'kitchen': 'Kitchen', 'living room': 'Living Room',
                           'studio': 'Studio', 'bedroom': 'Bedroom', 'bathroom': 'Bathroom'}
            for kw, name in loc_keywords.items():
                if kw in desc_lower:
                    location = name
                    break

        # Truncate description if very long (keep first 1000 chars)
        scene_desc = description[:1000] if len(description) > 1000 else description

        observation_id = vm.log_observation(
            scene_description=scene_desc,
            people_present=people_present if people_present else None,
            location=location,
            image_path=image_path,
            image_hash=img_hash,
            observer=observer,
            recognition=recognition_matches,
        )

        # Only an embedding match updates the robot-specific recognition
        # history. Names inferred from prose remain searchable observations but
        # cannot silently become face-recognition ground truth.
        for match in recognition_matches:
            vm.update_seen(
                'person', match["name"], observer=observer,
                confidence=match.get("confidence"),
                observation_id=observation_id,
            )
        if location:
            vm.update_seen('place', location)

        print(
            f"[VISUAL-MEMORY] Saved {observer} observation: "
            f"{len(people_present)} people, {len(recognition_matches)} face matches, "
            f"location={location}"
        )
    except Exception as e:
        print(f"[VISUAL-MEMORY] Error saving observation: {e}")
    finally:
        _set_turn_vision("_last_vision_image_paths", [])
        _set_turn_vision("_last_vision_recognition", {"observer": "blue", "matches": []})


def _visual_context_block(text: str, max_entities: int = 4,
                          observer: str = None) -> str:
    """Compact <visual_memory> block for people/places NAMED in `text`: who
    they are, when last seen through the camera, how often. Lets "have you
    seen Stella today?" be answered from memory without a fresh camera turn.
    Empty when no known entity is mentioned, so ordinary turns cost nothing."""
    t = (text or '').strip()
    if not t or not VISUAL_MEMORY_AVAILABLE:
        return ""
    try:
        vm = get_visual_memory()
        observer = str(observer or _active_chat_robot()).strip().lower()
        lines = []
        for kind, rows in (('person', vm.get_recognition_people() or []),
                           ('place', vm.get_all_places() or [])):
            for e in rows:
                name = (e.get('name') or '').strip()
                if not name:
                    continue
                first = name.split()[0]
                candidates = {name} | ({first} if len(first) >= 3 else set())
                if not any(re.search(r'\b' + re.escape(nm) + r'\b', t, re.I)
                           for nm in candidates):
                    continue
                bits = []
                rel = (e.get('relationship') or '').strip()
                if rel:
                    bits.append(rel)
                sighting = (
                    vm.get_person_sighting(name, observer)
                    if kind == 'person' else None
                )
                seen_at = sighting.get('last_seen') if sighting else None
                age = ""
                try:
                    if ENHANCED_MEMORY_AVAILABLE and memory_system and seen_at:
                        age = memory_system._humanize_age(str(seen_at))
                except Exception:
                    age = ""
                if age:
                    bits.append(f"last recognized through your camera {age}")
                elif seen_at:
                    bits.append(f"last recognized {str(seen_at)[:16]}")
                elif kind == 'person':
                    bits.append("not yet recognized through your camera")
                elif e.get('last_seen'):
                    bits.append(f"last recorded {str(e['last_seen'])[:16]}")
                if sighting and sighting.get('times_seen'):
                    bits.append(f"recognized {sighting['times_seen']} times by you")
                # A named person keeps their look here ("what does Emmy look
                # like?"), but never what they had on: Clover's stored look
                # was a bread-bun hat and a strawberry skirt.
                desc = (lasting_appearance(e.get('typical_appearance') or '')[0]
                        or e.get('description') or '').strip()
                if desc:
                    bits.append(desc[:90])
                if kind == 'person':
                    enrolled = bool(
                        e.get('image_path') and os.path.exists(e['image_path'])
                    )
                    bits.append(
                        "visual reference stored; usable only after face-engine validation"
                        if enrolled else "no visual reference enrolled"
                    )
                    if sighting:
                        recent = vm.get_person_observations(
                            name, observer=observer, limit=1)
                        if recent and recent[0].get('scene_description'):
                            latest = re.sub(
                                r'\s+', ' ', recent[0]['scene_description'])
                            bits.append(f"latest view: {latest[:120]}")
                lines.append(f"- {name} ({kind}): " + "; ".join(bits))
                if len(lines) >= max_entities:
                    break
            if len(lines) >= max_entities:
                break
        if not lines:
            return ""
        return (f'<visual_memory observer="{observer}">\nWhat your camera memory knows about who/what was just '
                "mentioned. Person sighting times are YOUR embedding-backed "
                "recognition history; shared appearance notes do not authorize "
                "guessing a face:\n"
                + "\n".join(lines) + "\n</visual_memory>")
    except Exception as e:
        print(f"[VISUAL-MEMORY] context block failed: {e}")
        return ""


def start_music_visualizer(duration_seconds: int = 300, style: str = "party") -> str:
    """
    Start a dynamic light show that changes colors rhythmically.
    Creates an atmospheric visualizer effect for music.

    Args:
        duration_seconds: How long to run (default 5 minutes)
        style: "party" (fast colorful), "chill" (slow smooth), "pulse" (rhythmic)
    """
    global _visualizer_active, _visualizer_thread

    if not BRIDGE_IP or not HUE_USERNAME:
        return "Hue lights not configured. Can't start visualizer."

    if _visualizer_active:
        return "Music visualizer is already running! Say 'stop visualizer' to turn it off first."

    print(f"   [SYNC] Starting {style} music visualizer for {duration_seconds} seconds")

    def visualizer_loop():
        global _visualizer_active
        lights = get_hue_lights()
        if not lights:
            _visualizer_active = False
            return

        light_ids = list(lights.keys())
        start_time = time.time()

        # Different color schemes based on style
        if style == "party":
            color_options = [
                {"hue": 0, "sat": 254, "bri": 254},      # Red
                {"hue": 46920, "sat": 254, "bri": 254},  # Blue
                {"hue": 25500, "sat": 254, "bri": 254},  # Green
                {"hue": 12750, "sat": 254, "bri": 254},  # Yellow
                {"hue": 50000, "sat": 254, "bri": 254},  # Purple
                {"hue": 56100, "sat": 254, "bri": 254},  # Pink
                {"hue": 30000, "sat": 254, "bri": 254},  # Cyan
                {"hue": 5000, "sat": 254, "bri": 254},   # Orange
            ]
            transition_time = 5
            change_interval = 1.5
        elif style == "chill":
            color_options = [
                {"hue": 46920, "sat": 200, "bri": 150},  # Soft blue
                {"hue": 50000, "sat": 180, "bri": 130},  # Soft purple
                {"hue": 30000, "sat": 190, "bri": 140},  # Soft cyan
                {"hue": 25500, "sat": 160, "bri": 120},  # Soft green
            ]
            transition_time = 20
            change_interval = 4.0
        elif style == "pulse":
            color_options = [
                {"hue": 0, "sat": 254, "bri": 254},      # Bright red
                {"hue": 0, "sat": 254, "bri": 100},      # Dim red
                {"hue": 46920, "sat": 254, "bri": 254},  # Bright blue
                {"hue": 46920, "sat": 254, "bri": 100},  # Dim blue
            ]
            transition_time = 3
            change_interval = 0.8
        else:
            color_options = [
                {"hue": 0, "sat": 254, "bri": 254},
                {"hue": 46920, "sat": 254, "bri": 254},
            ]
            transition_time = 5
            change_interval = 2.0

        try:
            while _visualizer_active and (time.time() - start_time) < duration_seconds:
                for light_id in light_ids:
                    # Random color for each light
                    color = random.choice(color_options).copy()
                    color["on"] = True
                    color["transitiontime"] = transition_time
                    control_hue_light(light_id, color)

                time.sleep(change_interval)
        finally:
            _visualizer_active = False
            print("   [SYNC] Music visualizer ended")

    # Start visualizer
    _visualizer_active = True
    _visualizer_thread = threading.Thread(target=visualizer_loop, daemon=True)
    _visualizer_thread.start()

    style_descriptions = {
        "party": "fast, vibrant colors",
        "chill": "slow, smooth transitions",
        "pulse": "rhythmic pulsing"
    }

    return f"🎨 Music visualizer started ({style_descriptions.get(style, 'dynamic')})! Lights will dance for {duration_seconds//60} minutes."


def stop_music_visualizer() -> str:
    """Stop the music visualizer."""
    global _visualizer_active

    if not _visualizer_active:
        return "No visualizer is currently running."

    _visualizer_active = False
    print("   [SYNC] Stopping music visualizer...")

    # Wait a moment for thread to finish
    time.sleep(1)

    return "🎨 Music visualizer stopped."


# Tool definitions with MOOD, DOCUMENT, MUSIC, and VISUALIZER support!
from blue.server.tool_schemas import RAW_TOOLS
TOOLS = list(RAW_TOOLS)


def _filter_unavailable_tools(tool_names: set[str], reason: str) -> None:
    """Remove schemas whose backing runtime module is not available."""
    global TOOLS
    before = len(TOOLS)
    TOOLS = [
        tool for tool in TOOLS
        if tool["function"]["name"] not in tool_names
    ]
    removed = before - len(TOOLS)
    if removed:
        names = ", ".join(sorted(tool_names))
        print(f"[INFO] Filtered {removed} {reason} tool(s): {names}")


# Filter out tools that require unavailable modules
if not ENHANCED_TOOLS_AVAILABLE:
    # Remove file operation tools that won't work
    _filter_unavailable_tools({
        "list_files", "read_file", "write_file", "get_file_info",
        "create_reminder", "get_upcoming_reminders", "cancel_reminder",
        "reschedule_reminder",
        "add_contact", "list_contacts", "find_contact",
        "check_timers", "get_system_info", "take_screenshot",
        "launch_application", "set_volume", "story_prompt", "educational_activity",
        "get_local_time", "get_sunrise_sunset"
    }, "unavailable enhanced")


# ===== DOCUMENT MANAGEMENT FUNCTIONS =====

# ================================================================================
# LIBRARY FOLDERS — hierarchical organization under DOCUMENTS_FOLDER
# ================================================================================
# Documents live in a folder tree (e.g. "Publications", "Courses/CS240",
# "Academic Texts/Sohn-Rethel"). A document's `folder` is its POSIX-style
# path relative to DOCUMENTS_FOLDER; "" means the library root. These helpers
# keep folder handling safe (no traversal outside DOCUMENTS_FOLDER) and in
# one place so the index, RAG, and GUI all agree on what a folder is.


def _safe_folder_segment(seg: str) -> str:
    """Sanitize a single folder name: drop path/illegal chars and leading or
    trailing dots (which would enable traversal), keep spaces and normal
    punctuation so 'Academic Texts' or 'Sohn-Rethel' survive intact."""
    seg = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '', (seg or '')).strip().strip('.')
    return seg.strip()


def _safe_rel_folder(folder: str) -> str:
    """Normalize a (possibly user-supplied) relative folder path to a safe
    POSIX-style rel path under DOCUMENTS_FOLDER. Returns '' for the root and
    silently drops any '.'/'..' segments."""
    if not folder:
        return ""
    raw = str(folder).replace("\\", "/").strip().strip("/")
    parts = []
    for seg in raw.split("/"):
        s = _safe_folder_segment(seg)
        if s and s not in (".", ".."):
            parts.append(s)
    return "/".join(parts)


def _abs_library_path(rel_folder: str) -> str:
    """Absolute path for a library folder, guaranteed to stay under
    DOCUMENTS_FOLDER (defense in depth against traversal)."""
    base = os.path.abspath(DOCUMENTS_FOLDER)
    rel = _safe_rel_folder(rel_folder)
    full = os.path.abspath(os.path.join(base, *rel.split("/"))) if rel else base
    try:
        if os.path.commonpath([base, full]) != base:
            return base
    except ValueError:
        return base
    return full


def _folder_of_filepath(filepath: str) -> str:
    """The library folder (POSIX rel path, '' for root) a file sits in. Files
    outside DOCUMENTS_FOLDER (e.g. image uploads in UPLOAD_FOLDER) report ''."""
    try:
        base = os.path.abspath(DOCUMENTS_FOLDER)
        ap = os.path.abspath(filepath)
        if os.path.commonpath([base, ap]) != base:
            return ""
        rel = os.path.relpath(os.path.dirname(ap), base)
        if rel in (".", ""):
            return ""
        return rel.replace("\\", "/")
    except Exception:
        return ""


def list_library_folders() -> List[str]:
    """Every folder under DOCUMENTS_FOLDER as sorted POSIX rel paths (excludes
    the root ''). Hidden dirs are skipped."""
    base = os.path.abspath(DOCUMENTS_FOLDER)
    out: List[str] = []
    if not os.path.isdir(base):
        return out
    for root, dirs, _files in os.walk(base):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        for d in dirs:
            rel = os.path.relpath(os.path.join(root, d), base).replace("\\", "/")
            out.append(rel)
    return sorted(out)


def list_subfolders(rel_folder: str) -> List[str]:
    """Immediate child folder names of the given library folder."""
    full = _abs_library_path(rel_folder)
    if not os.path.isdir(full):
        return []
    try:
        return sorted(
            d for d in os.listdir(full)
            if os.path.isdir(os.path.join(full, d)) and not d.startswith('.')
        )
    except Exception:
        return []


def create_library_folder(rel_folder: str) -> dict:
    """Create a folder (and any missing parents) under DOCUMENTS_FOLDER."""
    rel = _safe_rel_folder(rel_folder)
    if not rel:
        return {"success": False, "error": "Invalid or empty folder name."}
    try:
        os.makedirs(_abs_library_path(rel), exist_ok=True)
        return {"success": True, "folder": rel}
    except Exception as e:
        return {"success": False, "error": str(e)}


def _folders_under(prefix: str) -> List[str]:
    """A folder plus all its descendants (POSIX rel paths). Used to scope a
    search to an expertise area and everything filed beneath it."""
    pfx = _safe_rel_folder(prefix)
    if not pfx:
        return []
    result = [pfx]
    needle = pfx + "/"
    for f in list_library_folders():
        if f.startswith(needle):
            result.append(f)
    return result


# The owner's name, used to recognize the folder that holds HIS publications
# when he says "my published work" / "my articles". Override via env if the
# folder is named differently.
BLUE_OWNER_NAME = os.environ.get("BLUE_OWNER_NAME", "Alex Levant")

# Phrases that mean "draw on my own published writing".
_OWN_WORK_PHRASES = (
    "my published work", "my publications", "my published", "my articles",
    "my article", "my papers", "my paper", "my writing", "my own work",
    "my own writing", "my research", "my work", "my book", "my chapter",
    "my essays", "my essay", "published work", "my scholarship",
)


def _infer_expertise_folders(query: str) -> List[str]:
    """Map a request to the library folder(s) it should be answered from, or
    [] for 'search the whole library'. Two cues:

      • "my published work / my articles / my publications …" → the folder
        holding the owner's own writing (matched by publications-style names
        or the owner's name, e.g. an "Alex Levant" folder).
      • An explicit folder name appearing in the request → that folder.

    Returns each matched folder plus its descendants, deduped.
    """
    q = (query or "").lower()
    folders = list_library_folders()
    if not folders:
        return []

    targets = set()
    owner_tokens = [t for t in re.findall(r"[a-z]+", BLUE_OWNER_NAME.lower()) if len(t) > 2]

    if any(p in q for p in _OWN_WORK_PHRASES):
        for f in folders:
            fl = f.lower()
            is_pub = any(k in fl for k in ("publication", "published", "papers", "articles", "writing"))
            is_owner_named = bool(owner_tokens) and all(t in fl for t in owner_tokens)
            if is_pub or is_owner_named:
                targets.update(_folders_under(f))

    # Explicit folder-name mention (match on the leaf name as a whole word).
    for f in folders:
        leaf = f.split("/")[-1].lower()
        if len(leaf) >= 4 and re.search(r"\b" + re.escape(leaf) + r"\b", q):
            targets.update(_folders_under(f))

    return sorted(targets)


def load_document_index() -> Dict:
    """Load the document index from disk.

    A corrupt index is QUARANTINED (renamed *.corrupt-<timestamp>) and the last
    good backup (kept by save_document_index) is restored. The old behavior —
    silently resetting to empty — turned one bad read into "all my documents
    are gone": the 2026-07-04 hard reboot NUL-filled the file (lost write
    cache), and the next load wiped the whole library listing.

    Backfills a `folder` field (computed from each file's location) on any
    entry that predates folder support, so the GUI and search always see one.
    """
    def _read(path) -> Dict:
        with open(path, 'r') as f:
            data = json.load(f)
        if not (isinstance(data, dict) and isinstance(data.get('documents'), list)):
            raise ValueError("unexpected shape")
        return data

    def _backfill(data: Dict) -> Dict:
        for d in data['documents']:
            if isinstance(d, dict) and 'folder' not in d:
                d['folder'] = _folder_of_filepath(d.get('filepath', ''))
        return data

    if os.path.exists(DOCUMENT_INDEX_FILE):
        try:
            return _backfill(_read(DOCUMENT_INDEX_FILE))
        except Exception as e:
            print(f"[INDEX] {DOCUMENT_INDEX_FILE} is corrupt ({e}); quarantining it and trying the backup.")
            try:
                os.replace(DOCUMENT_INDEX_FILE,
                           DOCUMENT_INDEX_FILE + time.strftime(".corrupt-%Y%m%d-%H%M%S"))
            except Exception as qe:
                print(f"[INDEX] could not quarantine: {qe}")
        try:
            if os.path.exists(DOCUMENT_INDEX_FILE + '.bak'):
                data = _read(DOCUMENT_INDEX_FILE + '.bak')
                save_document_index(data)     # re-materialize the main file from the backup
                print(f"[INDEX] restored {len(data['documents'])} entries from {DOCUMENT_INDEX_FILE}.bak")
                return _backfill(data)
        except Exception as e:
            print(f"[INDEX] backup also unusable ({e}); starting empty.")
    return {"documents": []}


def save_document_index(index: Dict):
    """Save the document index ATOMICALLY: write a temp file, fsync it, keep
    the previous good version as .bak, then rename into place. A plain
    open(..., 'w') left a window where a crash or hard reboot produced a
    truncated/NUL-filled file — which load then treated as corrupt."""
    tmp = DOCUMENT_INDEX_FILE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(index, f, indent=2)
        f.flush()
        os.fsync(f.fileno())
    if os.path.exists(DOCUMENT_INDEX_FILE):
        try:
            os.replace(DOCUMENT_INDEX_FILE, DOCUMENT_INDEX_FILE + '.bak')
        except Exception:
            _swallowed()
    os.replace(tmp, DOCUMENT_INDEX_FILE)


def allowed_file(filename):
    """Check if file extension is allowed."""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS


def ensure_unique_path(directory: str, filename: str) -> str:
    """Ensure a unique file path by adding numbers if file already exists.

    Args:
        directory: Directory where file will be saved
        filename: Original filename

    Returns:
        Unique file path
    """
    base_path = os.path.join(directory, secure_filename(filename))

    # If file doesn't exist, return as-is
    if not os.path.exists(base_path):
        return base_path

    # File exists, add number suffix
    name, ext = os.path.splitext(filename)
    counter = 1

    while True:
        new_filename = f"{name}_{counter}{ext}"
        new_path = os.path.join(directory, secure_filename(new_filename))

        if not os.path.exists(new_path):
            return new_path

        counter += 1

        # Safety check to prevent infinite loop
        if counter > 9999:
            # Use timestamp as last resort
            import time
            timestamp = int(time.time())
            new_filename = f"{name}_{timestamp}{ext}"
            return os.path.join(directory, secure_filename(new_filename))


def get_file_hash(filepath):
    """Get MD5 hash of file for deduplication."""
    hash_md5 = hashlib.md5()
    with open(filepath, "rb") as f:
        for chunk in iter(lambda: f.read(4096), b""):
            hash_md5.update(chunk)
    return hash_md5.hexdigest()


def _is_camera_capture_filename(filename: str) -> bool:
    """Camera frames use a fixed prefix; treat them as transient."""
    return filename.startswith('camera_') or filename.startswith('camera_NEW_')


def cleanup_document_index() -> dict:
    """Remove stale and noisy entries from the document index.

    Drops:
      - entries flagged camera_capture (or whose filename matches the
        camera_*/camera_NEW_* prefix); these should never have been indexed
        as documents
      - entries whose file no longer exists on disk
      - duplicate entries that share an MD5 hash (keeps the first occurrence)

    Returns a small report dict for logging.
    """
    index = load_document_index()
    documents = index.get('documents', [])
    seen_hashes = set()
    kept, dropped_missing, dropped_camera, dropped_dup = [], 0, 0, 0

    for doc in documents:
        filename = doc.get('filename', '')
        filepath = doc.get('filepath', '')
        file_hash = doc.get('hash')

        if doc.get('camera_capture') or _is_camera_capture_filename(filename):
            dropped_camera += 1
            continue
        if filepath and not os.path.exists(filepath):
            dropped_missing += 1
            continue
        if file_hash and file_hash in seen_hashes:
            dropped_dup += 1
            continue
        if file_hash:
            seen_hashes.add(file_hash)
        kept.append(doc)

    if dropped_missing or dropped_camera or dropped_dup:
        index['documents'] = kept
        save_document_index(index)

    return {
        'kept': len(kept),
        'dropped_missing': dropped_missing,
        'dropped_camera': dropped_camera,
        'dropped_duplicate': dropped_dup,
    }


def rescan_documents_folder() -> dict:
    """Add files present in DOCUMENTS_FOLDER but missing from the index.

    Useful after a manual file drop or when the index has been wiped. Skips
    camera-capture files and unsupported extensions. Files added here are
    also pushed into the ChromaDB index when available.
    """
    import datetime as _dt

    index = load_document_index()
    documents = index.get('documents', [])
    indexed_paths = {os.path.normcase(os.path.abspath(d.get('filepath', ''))) for d in documents}
    indexed_hashes = {d.get('hash') for d in documents if d.get('hash')}

    added = 0
    skipped = 0
    if not os.path.isdir(DOCUMENTS_FOLDER):
        return {'added': 0, 'skipped': 0}

    # Walk the whole folder tree so files in subfolders (Publications/,
    # Courses/CS240/, …) get picked up, each tagged with its folder.
    for root, dirs, files in os.walk(DOCUMENTS_FOLDER):
        dirs[:] = [d for d in dirs if not d.startswith('.')]
        for entry in files:
            full = os.path.join(root, entry)
            if not os.path.isfile(full):
                continue
            if _is_camera_capture_filename(entry):
                continue
            if not allowed_file(entry):
                skipped += 1
                continue
            if os.path.normcase(os.path.abspath(full)) in indexed_paths:
                continue

            try:
                file_hash = get_file_hash(full)
            except Exception:
                skipped += 1
                continue
            if file_hash in indexed_hashes:
                continue

            folder = _folder_of_filepath(full)
            size_mb = os.path.getsize(full) / (1024 * 1024)
            print(f"   [INDEX] extracting text: {entry} ({size_mb:.1f} MB) [{folder or 'root'}]", flush=True)
            text_content = extract_text_from_file(full)
            text_preview = text_content[:500] if not text_content.startswith('Error') else ''

            # Best-effort push into ChromaDB so the new file is searchable.
            try:
                print(f"   [INDEX] embedding into ChromaDB: {entry}", flush=True)
                from blue.tools.rag import index_document as _idx
                _idx(full, entry, doc_id=file_hash, text=text_content, folder=folder)
                print(f"   [INDEX] done: {entry}", flush=True)
            except Exception as e:
                print(f"   [INDEX] ChromaDB push failed for {entry}: {e}", flush=True)

            documents.append({
                'filename': entry,
                'filepath': str(full),
                'folder': folder,
                'size': os.path.getsize(full),
                'hash': file_hash,
                'uploaded_at': _dt.datetime.fromtimestamp(os.path.getmtime(full)).strftime('%Y-%m-%d %H:%M'),
                'text_preview': text_preview,
                'indexed_in_rag': True,
            })
            indexed_hashes.add(file_hash)
            added += 1

    if added:
        index['documents'] = documents
        save_document_index(index)

    return {'added': added, 'skipped': skipped}


def register_uploaded_file(filepath: str, filename: str) -> dict:
    """Common post-save bookkeeping for any upload endpoint.

    - Hash-dedups against the existing index (deletes the new copy if a
      duplicate is found and returns the existing filename).
    - Extracts a text preview.
    - Pushes the document into ChromaDB if available (tagged with its folder).
    - Appends to document_index.json with the folder it lives in.
    """
    import datetime as _dt

    file_hash = get_file_hash(filepath)
    folder = _folder_of_filepath(filepath)
    index = load_document_index()

    for existing in index.get('documents', []):
        if existing.get('hash') == file_hash:
            try:
                if os.path.abspath(existing.get('filepath', '')) != os.path.abspath(filepath):
                    os.remove(filepath)
            except OSError:
                pass
            return {
                'filename': existing.get('filename'),
                'duplicate': True,
                'existing_filename': existing.get('filename'),
            }

    text_content = extract_text_from_file(filepath)
    text_preview = text_content[:500] if not text_content.startswith('Error') else ''

    indexed_in_rag = False
    try:
        from blue.tools.rag import index_document as _idx
        result = _idx(filepath, filename, doc_id=file_hash, folder=folder)
        indexed_in_rag = bool(result.get('success'))
    except Exception:
        _swallowed()

    index.setdefault('documents', []).append({
        'filename': filename,
        'filepath': str(filepath),
        'folder': folder,
        'size': os.path.getsize(filepath),
        'hash': file_hash,
        'uploaded_at': _dt.datetime.now().strftime('%Y-%m-%d %H:%M'),
        'text_preview': text_preview,
        'indexed_in_rag': indexed_in_rag,
    })
    save_document_index(index)
    return {'filename': filename, 'duplicate': False, 'indexed_in_rag': indexed_in_rag, 'folder': folder}


def remove_document_from_index(filepath: str) -> bool:
    """Remove a deleted/moved file from the document index AND ChromaDB."""
    try:
        abs_path = os.path.abspath(filepath)
    except Exception:
        return False

    index = load_document_index()
    docs = index.get('documents', [])
    keep, removed_hashes, removed_names = [], [], []
    for d in docs:
        try:
            if os.path.abspath(d.get('filepath', '')) == abs_path:
                if d.get('hash'):
                    removed_hashes.append(d['hash'])
                if d.get('filename'):
                    removed_names.append(d['filename'])
                continue
        except Exception:
            _swallowed()
        keep.append(d)

    if not removed_hashes and not removed_names:
        return False

    index['documents'] = keep
    save_document_index(index)

    # Remove the corresponding chunks from ChromaDB.
    try:
        from blue.tools.rag import remove_document
        for h in removed_hashes:
            remove_document(h)
    except Exception:
        _swallowed()

    print(f"[WATCHER] Removed from index: {', '.join(removed_names)}")
    return True


# ---- Filesystem watcher for auto-indexing the documents folder ----
_DOCUMENT_WATCHER = None


def start_document_watcher():
    """Watch DOCUMENTS_FOLDER and auto-index files as they appear.

    Uses the `watchdog` library if available. Each create/move event triggers
    a debounced indexer (sleeps briefly so the OS finishes writing the file
    before we hash and chunk it). Deletes are reflected immediately by
    removing the entry from document_index.json and ChromaDB.

    Gracefully no-ops if watchdog isn't installed; the startup rescan is
    still a fallback for users without it.
    """
    global _DOCUMENT_WATCHER
    if _DOCUMENT_WATCHER is not None:
        return _DOCUMENT_WATCHER

    try:
        from watchdog.observers import Observer
        from watchdog.events import FileSystemEventHandler
    except ImportError:
        print("[WATCHER] watchdog not installed — auto-indexing disabled.")
        print("[WATCHER]   Install with: pip install watchdog")
        return None

    import threading
    import time

    def _index_after_settle(filepath: str, debounce_secs: float = 1.5):
        # Wait for the file to be fully written (Windows file locks can hold
        # past the on_created event by hundreds of ms).
        time.sleep(debounce_secs)
        try:
            if not os.path.isfile(filepath):
                return
            filename = os.path.basename(filepath)
            if _is_camera_capture_filename(filename):
                return
            if not allowed_file(filename):
                return
            # Wait until the file size stops changing (rough copy-completion
            # check). Up to a few seconds for large PDFs.
            last_size = -1
            for _ in range(10):
                try:
                    cur = os.path.getsize(filepath)
                except OSError:
                    return
                if cur == last_size and cur > 0:
                    break
                last_size = cur
                time.sleep(0.4)
            result = register_uploaded_file(filepath, filename)
            if result.get('duplicate'):
                print(f"[WATCHER] {filename}: duplicate, skipped")
            else:
                rag_marker = " (ChromaDB indexed)" if result.get('indexed_in_rag') else ""
                print(f"[WATCHER] Auto-indexed: {filename}{rag_marker}")
        except Exception as e:
            print(f"[WATCHER] Error auto-indexing {filepath}: {e}")

    class _DocChangeHandler(FileSystemEventHandler):
        def on_created(self, event):
            if event.is_directory:
                return
            threading.Thread(
                target=_index_after_settle,
                args=(event.src_path,),
                daemon=True,
            ).start()

        def on_moved(self, event):
            if event.is_directory:
                return
            # The destination is the new file location.
            threading.Thread(
                target=_index_after_settle,
                args=(event.dest_path,),
                daemon=True,
            ).start()
            # Also update the index for the old path if it was tracked.
            try:
                remove_document_from_index(event.src_path)
            except Exception:
                _swallowed()

        def on_deleted(self, event):
            if event.is_directory:
                return
            try:
                remove_document_from_index(event.src_path)
            except Exception:
                _swallowed()

    try:
        os.makedirs(DOCUMENTS_FOLDER, exist_ok=True)
        observer = Observer()
        observer.schedule(_DocChangeHandler(), DOCUMENTS_FOLDER, recursive=True)
        observer.daemon = True
        observer.start()
        _DOCUMENT_WATCHER = observer
        print(f"[WATCHER] Watching {DOCUMENTS_FOLDER} — drop files there to auto-index")
        return observer
    except Exception as e:
        print(f"[WATCHER] Failed to start: {e}")
        return None


def encode_image_to_base64(filepath: str) -> Optional[Dict[str, Any]]:
    """Encode an image file to base64 for vision model viewing.

    Returns a dict with image data suitable for vision models, or None if error.
    Format: {
        "type": "image_url",
        "image_url": {
            "url": "data:image/jpeg;base64,..."
        }
    }
    """
    ext = filepath.rsplit('.', 1)[1].lower() if '.' in filepath else ''
    if ext not in ['png', 'jpg', 'jpeg', 'tiff', 'bmp', 'gif', 'webp', 'mpo']:
        return None

    import base64
    # Normalize through Pillow into a clean, standard JPEG before sending to the
    # vision model. Phone photos are often MPO (HDR multi-frame JPEGs) or huge
    # (36MP) — LM Studio rejects those with "Invalid image detected". Taking the
    # primary frame, applying EXIF orientation, forcing RGB, and downscaling
    # produces something every vision model can decode.
    try:
        import io
        from PIL import Image, ImageOps
        try:
            _max = int(os.environ.get("BLUE_VISION_MAX_SIDE", "1280"))
        except ValueError:
            _max = 1280
        with Image.open(filepath) as im:
            im = ImageOps.exif_transpose(im)  # honor orientation, drop EXIF
            im = im.convert("RGB")            # strip alpha/CMYK; flatten MPO frame
            w, h = im.size
            if max(w, h) > _max:
                s = _max / float(max(w, h))
                im = im.resize((max(1, int(w * s)), max(1, int(h * s))))
            buf = io.BytesIO()
            im.save(buf, format="JPEG", quality=85)
            image_data = base64.b64encode(buf.getvalue()).decode('utf-8')
        return {"type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{image_data}"}}
    except Exception as e:
        print(f"   [VISION] PIL normalize failed for {filepath}, sending raw: {e}")

    # Fallback: raw bytes with a best-effort MIME (only if Pillow couldn't open it)
    try:
        with open(filepath, 'rb') as f:
            image_data = base64.b64encode(f.read()).decode('utf-8')
        mime_type = {
            'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'png': 'image/png',
            'gif': 'image/gif', 'webp': 'image/webp', 'bmp': 'image/bmp',
            'tiff': 'image/tiff', 'mpo': 'image/jpeg',
        }.get(ext, 'image/jpeg')
        return {"type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{image_data}"}}
    except Exception as e:
        print(f"   [ERROR] Failed to encode image {filepath}: {e}")
        return None


def extract_text_from_file(filepath: str) -> str:
    """Extract text from various file types. For images, returns metadata since vision model will view them directly."""
    ext = filepath.rsplit('.', 1)[1].lower() if '.' in filepath else ''

    # Files NUL-filled by an unclean shutdown make pypdf die with a native
    # access violation that no except clause can catch (it took the whole
    # server down on 2026-07-04), so refuse them before any parser runs.
    try:
        with open(filepath, 'rb') as f:
            head = f.read(4096)
        if head and not head.strip(b'\x00'):
            return "Error: file is NUL-corrupted (unclean shutdown?) and needs to be restored"
    except OSError as e:
        return f"Error reading file: {e}"

    if ext in ('txt', 'md'):
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            return f.read()

    elif ext == 'pdf':
        # Prefer pypdf (the maintained successor); fall back to PyPDF2.
        try:
            try:
                from pypdf import PdfReader
            except ImportError:
                from PyPDF2 import PdfReader
            text = []
            with open(filepath, 'rb') as f:
                for page in PdfReader(f).pages:
                    text.append(page.extract_text() or '')
            return '\n'.join(text)
        except ImportError:
            return "Error: pypdf not installed. Install with: pip install pypdf"
        except Exception as e:
            return f"Error extracting PDF: {str(e)}"

    elif ext in ('doc', 'docx'):
        try:
            import docx
            doc = docx.Document(filepath)
            return '\n'.join(paragraph.text for paragraph in doc.paragraphs)
        except ImportError:
            return "Error: python-docx not installed. Install with: pip install python-docx"
        except Exception as e:
            return f"Error extracting Word doc: {str(e)}"

    elif ext in ('csv', 'tsv'):
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            return f.read()

    elif ext in ('json', 'xml', 'html', 'htm'):
        with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
            raw = f.read()
        if ext in ('html', 'htm'):
            try:
                from bs4 import BeautifulSoup
                return BeautifulSoup(raw, 'html.parser').get_text(separator='\n')
            except ImportError:
                return raw
        return raw

    elif ext == 'rtf':
        try:
            from striprtf.striprtf import rtf_to_text
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                return rtf_to_text(f.read())
        except ImportError:
            import re
            with open(filepath, 'r', encoding='utf-8', errors='ignore') as f:
                raw = f.read()
            return re.sub(r'\\[a-z]+\d* ?|[{}]', '', raw)

    elif ext == 'xlsx':
        try:
            from openpyxl import load_workbook
            wb = load_workbook(filepath, read_only=True, data_only=True)
            lines = []
            for ws in wb.worksheets:
                lines.append(f"# Sheet: {ws.title}")
                for row in ws.iter_rows(values_only=True):
                    cells = ['' if v is None else str(v) for v in row]
                    if any(cells):
                        lines.append('\t'.join(cells))
            return '\n'.join(lines)
        except ImportError:
            return "Error: openpyxl not installed. Install with: pip install openpyxl"
        except Exception as e:
            return f"Error extracting xlsx: {str(e)}"

    elif ext == 'pptx':
        try:
            from pptx import Presentation
            lines = []
            for i, slide in enumerate(Presentation(filepath).slides, 1):
                lines.append(f"# Slide {i}")
                for shape in slide.shapes:
                    if hasattr(shape, 'text') and shape.text:
                        lines.append(shape.text)
            return '\n'.join(lines)
        except ImportError:
            return "Error: python-pptx not installed. Install with: pip install python-pptx"
        except Exception as e:
            return f"Error extracting pptx: {str(e)}"

    elif ext in ('png', 'jpg', 'jpeg', 'tiff', 'bmp', 'gif', 'webp'):
        # Image file - store metadata for vision model to view directly
        try:
            from PIL import Image
            image = Image.open(filepath)
            width, height = image.size
            mode = image.mode
            file_size = os.path.getsize(filepath)

            return (f"[IMAGE FILE - Vision model will view directly]\n"
                    f"Dimensions: {width}x{height}\n"
                    f"Color mode: {mode}\n"
                    f"File size: {file_size} bytes\n"
                    f"Format: {ext.upper()}")
        except ImportError:
            return f"[IMAGE FILE] {os.path.basename(filepath)} - PIL required to read metadata"
        except Exception as e:
            return f"[IMAGE FILE] {os.path.basename(filepath)} - Error reading: {str(e)}"

    return f"Unsupported file type: .{ext}"


def _is_full_document_request(query: str) -> bool:
    """Check if the query is asking for a full document rather than a specific search."""
    query_lower = query.lower()
    # User is asking to read/see/look at a specific document, not searching for a topic
    full_doc_signals = [
        'whole', 'entire', 'full', 'complete', 'all of', 'read the',
        'tell me the story', 'read it', 'tell the story',
        'what is', 'what does', 'what it is', 'take a look', 'fresh look',
        'look at', 'summarize', 'summary', 'overview', 'about this document',
        'about that document', 'tell me about', 'describe',
    ]
    if any(phrase in query_lower for phrase in full_doc_signals):
        return True
    # If the query IS a filename (or very close to one), they want the full doc
    if '.' in query and any(query_lower.endswith(ext) for ext in ['.pdf', '.txt', '.md', '.docx', '.doc']):
        return True
    return False


def _is_document_list_request(query: str) -> bool:
    """True when the user wants an INVENTORY of the library (what/which/how
    many documents or files, what's in the library) rather than a semantic
    search. These must route to the local index lister — ChromaDB would
    semantic-search the literal question and return irrelevant chunks (or
    nothing), which is why 'what documents are in your library' came back
    empty by email."""
    q = f" {query.lower().strip()} "
    list_phrases = (
        "what documents", "what files", "which documents", "which files",
        "list documents", "list files", "list my documents", "list my files",
        "list all", "show documents", "show files", "show me my documents",
        "show me my files", "show my documents", "show my files",
        "how many documents", "how many files", "count documents",
        "count files", "documents do you have", "files do you have",
        "documents are in", "files are in",
        "what's in your library", "whats in your library",
        "what's in my library", "whats in my library",
        "what is in your library", "what do you have in your library",
    )
    return any(p in q for p in list_phrases)


def _is_expertise_query(query: str) -> bool:
    """True for queries that ask Blue to draw on his corpus expertise.

    Triggers multi-chunk retrieval (top-8 across multiple documents, up
    to 3 per doc) instead of the default top-3 deduped-by-document mode.
    Aimed at: 'what does the literature say about X', 'summarise the
    research on Y', 'according to my notes / papers / docs ...' style
    questions where richer cross-document coverage matters more than
    surgical precision.
    """
    q = query.lower()
    expertise_phrases = (
        # explicit corpus-of-knowledge framings
        "the literature", "research on", "research about", "papers on",
        "papers about", "according to my", "according to the", "based on my",
        "based on the", "my notes on", "my notes about", "my docs", "the docs",
        "in my documents", "from my documents", "from the documents",
        "the documents say", "what do my documents", "what does my research",
        # synthesis-style framings
        "what do we know about", "what do you know about", "everything you know about",
        "everything about", "summarise everything", "summarize everything",
        "what's known about", "whats known about",
        "across my", "across all", "compare what",
        # discipline / field hints — these almost always want corpus coverage
        " literature ", " corpus ", "the field of",
        # the owner's own body of work — "using my published work", "my
        # articles", etc. — wants broad coverage across several of his pieces,
        # not a single best-matching chunk.
        "my published work", "my publications", "my articles", "my papers",
        "my own work", "my writing", "my scholarship", "published work",
    )
    return any(p in f" {q} " for p in expertise_phrases)


# Words that describe the operation rather than identify a file. Keeping this
# list beside the resolver makes title matching deterministic and independent
# of whatever the language model happens to infer from a request.
_DOC_REFERENCE_STOP = set("""
the a an and or of to in on for with about into from your my our its this that
these those document documents file files pdf doc docx txt md text copy library
folder please can could would should will do does did have has had is are was
were be been me you it read reading reread open find search look looking show
see check review summarize summarise summary overview tell give get pull bring
try again retry now still really directly access retrieve extract tool
introduction intro chapter paper book syllabus
""".split())


def _doc_words(value: str) -> List[str]:
    """Lower-cased words used for library-title resolution."""
    return re.findall(r"[a-z0-9]+", (value or "").lower().replace("\u2019", "'"))


def _resolve_document_entry(reference: str) -> Optional[Dict[str, Any]]:
    """Resolve a natural title/author reference to one indexed document.

    Exact filename/stem mentions win. Otherwise, two meaningful title tokens
    are required, except for a unique proper-name-like token of five or more
    characters ("Noble", "Toscano"). Ambiguous ties deliberately return None.
    """
    try:
        docs = [
            d for d in load_document_index().get("documents", [])
            if d.get("filename")
            and d.get("doc_type") != "camera"
            and not str(d.get("filename", "")).startswith("camera_")
        ]
    except Exception:
        return None
    if not docs or not (reference or "").strip():
        return None

    ref_lower = reference.lower().replace("\u2019", "'")
    ref_normal = " ".join(_doc_words(reference))

    # Full filename or normalized stem in the request is unambiguous.
    exact = []
    for d in docs:
        filename = str(d.get("filename", ""))
        stem = os.path.splitext(filename)[0]
        stem_normal = " ".join(_doc_words(stem))
        if filename.lower() in ref_lower:
            return d
        if len(stem_normal) >= 5 and re.search(
                r"(?:^| )" + re.escape(stem_normal) + r"(?: |$)", ref_normal):
            exact.append(d)
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1:
        return None

    title_tokens_by_doc = []
    token_counts = Counter()
    for d in docs:
        stem = os.path.splitext(str(d.get("filename", "")))[0]
        tokens = {
            w for w in _doc_words(stem)
            if len(w) >= 4 and w not in _DOC_REFERENCE_STOP and not w.isdigit()
        }
        title_tokens_by_doc.append((d, tokens))
        token_counts.update(tokens)

    q_tokens = {
        w for w in _doc_words(reference)
        if len(w) >= 4 and w not in _DOC_REFERENCE_STOP and not w.isdigit()
    }
    all_title_tokens = set(token_counts)
    # Voice transcripts often turn "Noble's" into "nobles".
    q_tokens.update(
        w[:-1] for w in tuple(q_tokens)
        if len(w) >= 6 and w.endswith("s") and w[:-1] in all_title_tokens
    )
    if not q_tokens:
        return None

    candidates = []
    for d, title_tokens in title_tokens_by_doc:
        overlap = q_tokens & title_tokens
        if len(overlap) >= 2:
            candidates.append((len(overlap), sum(map(len, overlap)), d))
        elif len(overlap) == 1:
            token = next(iter(overlap))
            if len(token) >= 5 and token_counts[token] == 1:
                candidates.append((1, len(token), d))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if len(candidates) > 1 and candidates[0][:2] == candidates[1][:2]:
        return None
    return candidates[0][2]


def _existing_document_path(doc: Dict[str, Any]) -> Optional[str]:
    """Return an indexed document's real path, repairing stale index paths."""
    filepath = str(doc.get("filepath", "") or "")
    if filepath and os.path.isfile(filepath):
        return filepath
    filename = str(doc.get("filename", "") or "")
    if not filename:
        return None
    folder = _safe_rel_folder(str(doc.get("folder", "") or ""))
    candidate = os.path.join(_abs_library_path(folder), filename)
    return candidate if os.path.isfile(candidate) else None


def _read_resolved_document(query: str, doc: Dict[str, Any],
                            max_results: int = 3) -> str:
    """Extract useful text from one resolved library document.

    Named-file requests should never go through broad semantic search. This
    reads the exact indexed path, includes the opening, and adds query-relevant
    passages from later in the file when appropriate.
    """
    filename = str(doc.get("filename", "document"))
    folder = _safe_rel_folder(str(doc.get("folder", "") or "")) or "library root"
    filepath = _existing_document_path(doc)
    if not filepath:
        preview = (doc.get("text_preview") or "").strip()
        detail = f"\n\nIndexed preview:\n{preview[:1500]}" if preview else ""
        return (
            f"LOCAL LIBRARY FILE FOUND BUT PATH IS STALE: [{filename}] is indexed "
            f"in folder {folder}, but its file is not currently present.{detail}"
        )

    full_text = extract_text_from_file(filepath)
    if not full_text or full_text.lower().startswith(("error", "unsupported file")):
        preview = (doc.get("text_preview") or "").strip()
        detail = f"\n\nIndexed preview:\n{preview[:1500]}" if preview else ""
        return (
            f"LOCAL LIBRARY EXTRACTION FAILED for [{filename}]: "
            f"{full_text or 'no text was returned'}.{detail}"
        )

    title_terms = set(_doc_words(os.path.splitext(filename)[0]))
    query_terms = {
        w for w in _doc_words(query)
        if len(w) >= 4 and w not in _DOC_REFERENCE_STOP and w not in title_terms
    }
    extended = bool(re.search(
        r"\b(?:whole|entire|full|complete)\b|\bread (?:it|the|this)\b|"
        r"\b(?:summari[sz]e|summary|overview|tell me about)\b",
        query or "", re.I,
    ))

    opening_limit = 8500 if extended else 3200
    opening = full_text[:opening_limit].strip()
    excerpts = [opening]

    # Split long PDF output into bounded windows as well as paragraphs. PDF
    # extractors do not reliably preserve blank lines, so paragraph-only
    # scoring can otherwise treat a 30-page chapter as one giant block.
    if query_terms and not extended:
        blocks = []
        for paragraph in re.split(r"\n\s*\n", full_text):
            paragraph = paragraph.strip()
            if not paragraph:
                continue
            if len(paragraph) <= 1800:
                blocks.append(paragraph)
            else:
                start = 0
                while start < len(paragraph):
                    blocks.append(paragraph[start:start + 1800])
                    start += 1600
        scored = []
        opening_norm = re.sub(r"\s+", " ", opening).strip()
        for block in blocks:
            lower = block.lower()
            score = sum(lower.count(term) for term in query_terms)
            block_norm = re.sub(r"\s+", " ", block).strip()
            if score and block_norm and block_norm not in opening_norm:
                scored.append((score, block))
        scored.sort(key=lambda item: item[0], reverse=True)
        for _, block in scored[:max(1, min(int(max_results or 3), 4))]:
            excerpts.append(block.strip())

    body = "\n\n--- relevant passage ---\n\n".join(e for e in excerpts if e)
    body = body[:9500]
    return (
        f"LOCAL LIBRARY READ SUCCEEDED: [{filename}] was resolved in folder "
        f"{folder} and {len(full_text):,} characters were extracted directly "
        f"from the file. The passages below are the document's actual text.\n\n"
        f"[{filename}]\n{body}"
    )


# Course/reading/schedule queries: these are answered by the syllabus's dated
# schedule, but semantic RAG buries that one small document under chunks from
# big books (a "readings for tomorrow" query matched Three-Body-Problem
# acknowledgements, not the schedule). Detect them and go straight to the
# syllabus full text instead.
_COURSE_SCHEDULE_RE = re.compile(
    r"\breadings\b"
    r"|\b(?:assigned|required|course|class|weekly)\s+readings?\b"
    r"|\breading\s+(?:for|list|report|assignment|this|next|tonight|tomorrow|today|due)\b"
    r"|\b(?:to|should\s+i|do\s+i|have\s+to|need\s+to|gotta)\s+read\b"
    r"|\bhomework\b|\bassignments?\b|\bcoursework\b|\bsyllabus\b|\bclass\s+schedule\b"
    r"|\bcourse\s+(?:material|materials|outline|schedule|reading|readings)\b"
    r"|\bdue\b(?!\s+to\b)",
    re.I,
)


def _is_course_schedule_query(query: str) -> bool:
    return bool(_COURSE_SCHEDULE_RE.search(query or ""))


_MONTHS_3 = ("jan", "feb", "mar", "apr", "may", "jun",
             "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH_NAME_RE = (
    r"(?:january|february|march|april|may|june|july|august|september|"
    r"october|november|december|jan|feb|mar|apr|jun|jul|aug|sept|sep|"
    r"oct|nov|dec)"
)


def _schedule_target_date(query: str):
    """Resolve the class date a schedule question refers to, or None.

    Left to the model, this arithmetic failed live (2026-07-15): with the
    current date only in the distant system prompt, "what are we reading
    tomorrow" got "tomorrow's class is on June 30 (assuming today is
    June 29)". An explicit date in the query ("july 16") wins over relative
    words; "tomorrow"/"today" resolve against the real clock."""
    from datetime import date, timedelta
    q = (query or "").lower()
    today = date.today()
    m = re.search(rf"\b({_MONTH_NAME_RE})\.?\s+(\d{{1,2}})\b", q)
    if m:
        try:
            month = _MONTHS_3.index(m.group(1)[:3]) + 1
            target = date(today.year, month, int(m.group(2)))
        except ValueError:
            return None
        # A date months behind us probably names next year's term.
        if (today - target).days > 180:
            try:
                target = date(today.year + 1, month, int(m.group(2)))
            except ValueError:
                return None
        return target
    # His spellings: "introduce todays topic to the class" (10143).
    if re.search(r"\btomorrows?\b", q):
        return today + timedelta(days=1)
    if re.search(r"\b(?:todays?|tonight|this (?:morning|afternoon|evening))\b", q):
        return today
    return None


def _syllabus_rows_for_date(text: str, target) -> str:
    """The schedule row(s) for `target` inside extracted syllabus text.

    Captures from the line containing the target date up to the next line
    that names a DIFFERENT date (docx tables extract roughly one cell/row
    per line), falling back to a bounded character window. Empty string
    when the date appears nowhere."""
    month_full = target.strftime("%B")
    month_abbr = target.strftime("%b")
    day = target.day
    date_pat = re.compile(
        rf"(?:{month_full}|{month_abbr})\.?\s*{day}(?!\d)"
        rf"|\b{target.month}\s*/\s*{day}(?!\d)"
        rf"|\b{day}\s+(?:{month_full}|{month_abbr})\b",
        re.I)
    any_date_pat = re.compile(
        rf"\b{_MONTH_NAME_RE}\.?\s*\d{{1,2}}(?!\d)"
        r"|\b\d{1,2}\s*/\s*\d{1,2}\b",
        re.I)
    m = date_pat.search(text or "")
    if not m:
        return ""
    start = (text.rfind("\n", 0, m.start()) + 1)
    scan = m.end()
    end = min(len(text), m.end() + 900)
    while True:
        nxt = any_date_pat.search(text, scan)
        if not nxt or nxt.start() >= end:
            break
        if date_pat.match(text[nxt.start():nxt.end() + 8]):
            scan = nxt.end()  # the target date repeated inside its own row
            continue
        end = text.rfind("\n", 0, nxt.start()) + 1
        if end <= start:
            end = nxt.start()
        break
    return text[start:end].strip()[:1200]


_SCHEDULE_HEADING_RE = re.compile(r"\b(?:class|course|weekly)\s+schedule\b", re.I)
_DATED_ROW_RE = re.compile(
    r"^\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\s*[:\-\u2013\u2014]",
    re.I | re.M)


_SYLLABUS_TEXT_CACHE: Dict[str, Tuple[float, str]] = {}


def _syllabus_file_text(fp: str) -> str:
    """A syllabus file's text, re-read only when the file changes."""
    try:
        mtime = os.path.getmtime(fp)
    except OSError:
        return ""
    hit = _SYLLABUS_TEXT_CACHE.get(fp)
    if hit and hit[0] == mtime:
        return hit[1]
    try:
        text = extract_text_from_file(fp) or ""
    except Exception:
        text = ""
    _SYLLABUS_TEXT_CACHE[fp] = (mtime, text)
    return text


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday",
             "saturday", "sunday")
# A question about what is on that day, or about the courses: not "what's the
# weather tomorrow" or "remind me friday to call mom".
_DAY_SCHEDULE_ASK_RE = re.compile(
    r"\bwhat(?:['\u2019]s| is| are| do| am| have)?\s+(?:on|up|happening|planned|"
    r"scheduled|we doing|i doing|we have|i have|do we have|do i have|are we doing)\b"
    r"|\b(?:class|classes|lab|labs|lecture|reading|readings|course|syllabus|topic|"
    r"teach|teaching|seminar|tutorial)\b|\b[a-z]{2,4}\s?\d{3}\b", re.I)
_DAY_FOLLOWUP_RE = re.compile(
    r"\b(?:lab|labs|topic|reading|readings|class|session|lecture|syllabus|"
    r"assigned|week|schedule)\b|(?<!of )\bcourses?\b|\bnot\b|\bwrong\b|\bsure\b",
    re.I)
# Pushing back on the rows he was given: "You're making those things up.",
# "you do have it", "Keep looking until you find it." (3932, 7761, 3928).
_DAY_PUSHBACK_RE = re.compile(
    r"\bma(?:ke|kes|king|de)\b[^.?!]{0,20}\bup\b|\b(?:do|does) (?:have|know)\b"
    r"|\bkeep (?:looking|checking|trying)\b|\b(?:look|check|try) again\b", re.I)
# He tells, he doesn't ask: "i might take you with me to dh201 tomorrow"
# (10111) got the day's rows and came back as "I was thinking about the
# syllabus for DH201—specifically the connectionism vs. symbolic AI bit"
# (10112); "we will do that in class" (10132) kept the rows of the turn
# before. Narrow on purpose: a message that opens on I or we with nothing in
# it that asks, wants, checks or corrects. Anything else about a day's
# classes keeps the rows, since a question answered from memory is the
# 09-24 failure ("AI Lab 5").
_DAY_TELLS_RE = re.compile(r"^(?:i|we|i'm|im|we're|i'll|ill|we'll|i've|we've|i'd|we'd)\b")
# A request after a statement with no stop between them, as he dictates:
# "I have a meeting today at 11:00 AM with Aaron can you schedule that in"
# (2246); asks_something only reads a request at the start of a sentence.
_DAY_ASKS_RE = re.compile(
    r"\?|n't\b|\b(?:what|whats|which|when|where|who|how|why|whether|if|tell|"
    r"remind|show|give|list|check|find|look|need|want|wanna|forgot|forget|"
    r"remember|wonder|wondering|know|confirm|sure|not|wrong|actually|right|"
    r"correct|please|let'?s)\b|\b(?:can|could|would|will) (?:you|u)\b")
# Telling him what the syllabus says, against what he said: "we already did
# lab 5", "i think it's lab 2", "we're on week 6". That is the 09-24
# correction ("its not lab 5") in the first person, and the rows are what
# checks it. "class", "session" and "course" alone don't count: "we will do
# that in class" (10132) is news.
_DAY_CONTENT_CLAIM_RE = re.compile(
    r"\b(?:lab|labs|week|reading|readings|topic|syllabus|assigned)\b"
    r"[^.?!]*\b(?:already|think|thought|meant|believe|supposed)\b"
    r"|\b(?:already|think|thought|meant|believe|supposed)\b[^.?!]*"
    r"\b(?:lab|labs|week|reading|readings|topic|syllabus|assigned)\b"
    r"|\b(?:on|at|up to) (?:week|lab) \d")


# Where a request after his statement starts, as he says it: "we're in front
# of the class now, introduce the topic for today", "we are in class now
# introduce today's topic" (heard, no comma). Not "and": "we did the reading
# and read the notes" is news.
_DAY_CLAUSE_SPLIT_RE = re.compile(r"[,;:]+|\b(?:so|then|now)\b")


def _asks_in_a_later_clause(t: str) -> bool:
    """A clause after his opening one that opens on a request, as
    turn_kind's clause loop reads one. asks_something only reads a request
    at the start of a sentence, and _DAY_ASKS_RE had none of introduce,
    summarize or outline: "we have dh201 tomorrow, summarize the readings"
    got no rows (whole-branch review)."""
    for clause in _DAY_CLAUSE_SPLIT_RE.split(t)[1:]:
        bare = _thinking._FILLER_PREFIX_RE.sub("", clause.strip())
        if (_thinking._REQUEST_START_RE.match(bare)
                or _thinking._WORK_START_RE.match(bare)):
            return True
    return False


def _tells_not_asks(text: str) -> bool:
    """A plain statement of his: "we will do that in class", not "we have
    dh201 tomorrow right", "i need the readings for friday", "i meant the
    other reading", "we already did lab 5" or "we're in class now, introduce
    the topic"."""
    t = _thinking._normalise(text)
    return bool(_DAY_TELLS_RE.match(t) and not _DAY_ASKS_RE.search(t)
                and not _thinking.asks_something(t)
                and not _asks_in_a_later_clause(t)
                and not _thinking._CORRECTION_RE.search(t)
                and not _DAY_CONTENT_CLAIM_RE.search(t))


def _asks_after_a_day(text: str) -> bool:
    """A follow-up that keeps the day of the question before it: one about
    the classes ("yup lab 2", "course content"), a correction or pushback
    ("its not lab 5", "you do have it"), or a short question ("what lab
    #?", "are you sure?"). Not "ok thanks", "hi" or "we will do that in
    class": a message of 60 characters or fewer used to keep the day
    whatever it said."""
    if _tells_not_asks(text):
        return False
    if _DAY_FOLLOWUP_RE.search(text) or _DAY_PUSHBACK_RE.search(text):
        return True
    return len(text) <= 60 and bool(
        "?" in text or _thinking.asks_something(text)
        or _thinking._CORRECTION_RE.search(_thinking._normalise(text)))


def _day_of(text: str):
    """The date a message asks about: tomorrow, a date, or a weekday."""
    from datetime import date as _date, timedelta as _td
    target = _schedule_target_date(text)
    if target:
        return target
    low = (text or "").lower()
    if re.search(r"\btodays?\b|\btonight\b", low):
        return _date.today()
    for i, name in enumerate(_WEEKDAYS):
        if re.search(rf"\b{name}\b", low):
            ahead = (i - _date.today().weekday()) % 7
            return _date.today() + _td(days=ahead)
    return None


def _syllabus_day_target(conversation_messages):
    """The day whose syllabus rows the newest user turn asks about, or None.

    A question about a day's classes names it; a follow-up that asks or
    corrects ("its not lab 5", "what lab #?") keeps the day of the question
    before it; a statement of his gets none (_tells_not_asks). Any message
    of 60 characters or fewer used to keep the day, so "ok thanks" carried
    the rows on.
    """
    users = [m.get("content") for m in (conversation_messages or [])
             if m.get("role") == "user" and isinstance(m.get("content"), str)]
    if not users:
        return None
    newest = _intent_text(users[-1])
    if _tells_not_asks(newest):
        return None
    target = _day_of(newest) if _DAY_SCHEDULE_ASK_RE.search(newest) else None
    if target is None and _day_of(newest) is None and _asks_after_a_day(newest):
        for earlier in reversed(users[-4:-1]):
            ask = _intent_text(earlier)
            # "what's the reading?" after "i might take you to dh201
            # tomorrow" asks about that day: a statement still sets it.
            if _DAY_SCHEDULE_ASK_RE.search(ask):
                target = _day_of(ask)
                if target:
                    break
    return target


def _syllabus_day_note(conversation_messages) -> str:
    """The course syllabus rows for the day the user is asking about.

    Blue answered "what do we have tomorrow" from a belief his own wrong
    reply had become ("AI Lab 5", 0.95) and never looked (2026-09-24). The
    rows come straight from the files, for every course that meets that day,
    and override memory. Which day, if any: _syllabus_day_target.
    """
    target = _syllabus_day_target(conversation_messages)
    if target is None:
        return ""
    try:
        index = load_document_index()
        docs = index.get("documents", []) if isinstance(index, dict) else []
    except Exception:
        return ""
    rows = []
    for d in [d for d in docs if _looks_like_syllabus_entry(d)][:8]:
        fp = d.get("filepath", "")
        if not fp or not os.path.exists(fp):
            continue
        txt = _syllabus_file_text(fp)
        heading = _SCHEDULE_HEADING_RE.search(txt)
        if not heading:
            continue
        row = _syllabus_rows_for_date(txt[heading.start():heading.start() + 12000], target)
        if row:
            rows.append(f"[{d.get('filename', 'syllabus')}] {row.strip()[:1500]}")
    if not rows:
        return ""
    day = f"{target.strftime('%A, %B')} {target.day}, {target.year}"
    return ("\n<syllabus_day>\nThe user is asking about " + day + ". These rows "
            "come straight from the course syllabus files. When the question is about "
            "classes, answer from them: they override anything in your memory, your "
            "workspace or your earlier replies, which have been wrong about this. "
            "Otherwise ignore them.\n"
            + "\n\n".join(rows) + "\n</syllabus_day>\n")


_COURSE_CODE_IN_TEXT_RE = re.compile(r"\b([a-z]{2,5})\s?-?(\d{3,4})[a-z]?\b", re.I)
_ROW_DATE_LEAD_RE = re.compile(
    rf"^\s*(?:(?:mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)[a-z]*,?\s+)?"
    rf"{_MONTH_NAME_RE}\.?\s*\d{{1,2}}(?:st|nd|rd|th)?\s*[:\-–—]?\s*",
    re.I)


def _course_codes_in(text: str) -> List[str]:
    return [(m.group(1) + m.group(2)).lower()
            for m in _COURSE_CODE_IN_TEXT_RE.finditer(text or "")]


def _syllabi_by_course(docs=None) -> Dict[str, list]:
    """{'dh399': [index entry, ...]}: each course syllabus in the library,
    by the course code its folder or file name carries. `docs` is the
    index's documents, read here when not given."""
    if docs is None:
        try:
            index = load_document_index()
            docs = index.get("documents", []) if isinstance(index, dict) else []
        except Exception:
            return {}
    by_code: Dict[str, list] = {}
    for d in docs:
        if not _looks_like_syllabus_entry(d):
            continue
        code = _course_code_of(d) or next(
            iter(_course_codes_in(d.get("filename") or "")), "")
        if code:
            by_code.setdefault(code, []).append(d)
    return by_code


def _in_library_focus(d) -> bool:
    """A document the chat Context panel's picks include; every document
    when nothing is picked."""
    focus_docs, focus_folders = _active_focus()
    if not (focus_docs or focus_folders):
        return True
    if (d.get('filename') or '') in focus_docs:
        return True
    fol = (d.get('folder') or '')
    return any(fol == f or fol.startswith(f + '/') for f in focus_folders)


def _focus_courses(docs, every) -> set:
    """The courses the chat Context panel's picks belong to, of those in
    `every`; all of them when nothing is picked.

    A picked syllabus, and any picked document or folder filed under a
    course: with only the reading picked (Reigeluth.pdf in DH399/readings,
    or that folder), "follow the specific requirements of the assignment as
    stated in the syllabus" after a DH399 reading report got nothing, and
    went back to a search of the reading (review of e897c8b)."""
    focus_docs, focus_folders = _active_focus()
    focus_docs = set(focus_docs)
    if not (focus_docs or focus_folders):
        return set(every)
    codes = {code for code, syll in every.items()
             if any(_in_library_focus(d) for d in syll)}
    paths = focus_folders + [d.get("folder") or "" for d in docs
                             if (d.get("filename") or "") in focus_docs]
    for path in paths:
        for part in re.split(r"[\\/]", path):
            codes.update(c for c in _course_codes_in(part) if c in every)
    for name in focus_docs:
        # "DH399_notes.pdf": the code leads the file name.
        m = re.match(r"([A-Za-z]{2,5})[\s_-]?(\d{3,4})(?!\d)", name)
        if m and (m.group(1) + m.group(2)).lower() in every:
            codes.add((m.group(1) + m.group(2)).lower())
    return codes


# A short follow-up that keeps the question before it: "and dh399?" (a
# code), "no, it's on wednesdays", "that's wrong", "are you sure?", "and the
# room?". Not "not bad, you?", "no worries, thanks" or "and what about
# dinner?" (review of e897c8b).
_SECTION_FOLLOWUP_RE = re.compile(
    r"^\s*(?:no|nope|nah)\b[,.!:;]?\s*(?:it|its|it['\u2019]s|that|thats|that['\u2019]s|"
    r"this|the|they|we|on|in|at|every|monday|tuesday|wednesday|thursday|friday|"
    r"saturday|sunday|\d)"
    r"|\b(?:that|it|this|you)(?:['\u2019]s| is|['\u2019]re| are) (?:wrong|not right|"
    r"incorrect|not correct)\b"
    r"|\bwrong (?:room|day|time|building|place|course|class)\b|\bare you sure\b"
    r"|^\s*(?:and|what about|how about|same for|also)\b(?=[^?.!]{0,30}\b(?:room|building|"
    r"location|where|when|time|times|days?|office|hours|e-?mail|instructor|"
    r"prof(?:essor)?|grad(?:e|es|ed|ing)|weight|worth|percent(?:age)?|late|"
    r"extensions?|attendance|participation|due|deadline)\b)",
    re.I)
# Another robot's line in Panel's tool path rides as a user message; a
# course code it said is not Alex's question.
_PANEL_OTHER_ROBOT_RE = re.compile(r"^\[[^\]\n]{1,60}, another robot in the panel, said\]")
# Another class than the one meeting now: "when is my next class?", "when
# do my classes start this term?", "what did we cover yesterday?".
_OTHER_OCCASION_RE = re.compile(
    r"\bnext\b|\b(?:classes|courses|lectures|seminars)\b|\byesterday\b"
    r"|\b(?:this|next|last) (?:term|semester|year)\b|\blast (?:week|class|time)\b",
    re.I)


def _section_topics(turns) -> List[str]:
    """The syllabus parts the first of `turns` (the user's own words,
    newest first) asks about.

    A loose form ("what room?", "how much is it worth?") counts right after
    a course question, and a short follow-up ("and dh399?", "no, it's on
    wednesdays") keeps the question before it. Asking what was said or
    decided is for the earlier talk, not the syllabus."""
    if not turns:
        return []
    newest = turns[0]
    if _syllabus_sections.asks_what_was_said(newest):
        return []
    before = _section_topics(turns[1:])
    topics = _syllabus_sections.asked_topics(newest, after_course_question=bool(before))
    if (not topics and before and len(newest) <= 60
            and (_syllabus_sections.written_course_codes(newest)
                 or _SECTION_FOLLOWUP_RE.search(newest))):
        topics = before
    return topics


def _syllabus_section_note(conversation_messages) -> str:
    """The part of a course's syllabus the user is asking about.

    "and what room?" after "when is dh201 again?" got "search came up empty
    on a room number", and "follow the specific requirements of the
    assignment as stated in the syllabus" got "it doesn't list specific
    requirements for the reading reports", though both are in the files
    (10-05 harness; live 10-01). The topics and the cutting are in
    blue/server/syllabus_sections.py; this finds the course: a code in the
    message, else in the three user turns before it, else in his last reply
    when it names one course, else the one course the Context panel picks,
    else the class on the calendar right now. When the panel's picks belong
    to a course (a syllabus, or a reading filed under DH399), the course
    must be among them. The last two are skipped for a message about
    another day's class, the next one or all of them ("what time is my
    friday class?" during the Wednesday lecture), and a class named by its
    day ("friday's class") takes no course from the turns before either.
    Asking what was said or decided gets nothing. A short follow-up ("and
    dh399?", "no, it's on wednesdays") keeps the question before it, and
    "the assignment" is the one the turns before it named. Nothing without
    a course, or for a course whose syllabus is not in the library ("for
    cmds4740"): never another course's rooms or rules.
    """
    from datetime import date as _date
    msgs = [m for m in (conversation_messages or []) if isinstance(m, dict)]
    users = [m.get("content") for m in msgs
             if m.get("role") == "user" and isinstance(m.get("content"), str)
             and not _PANEL_OTHER_ROBOT_RE.match(m.get("content"))]
    if not users:
        return ""
    newest = _intent_text(users[-1])
    earlier = [_intent_text(u) for u in reversed(users[-4:-1])]
    last_reply = ""
    for m in reversed(msgs[:-1] if msgs and msgs[-1].get("role") == "user" else msgs):
        if m.get("role") == "assistant" and isinstance(m.get("content"), str):
            last_reply = m["content"]
            break
    topics = _section_topics([newest] + earlier)
    day = _day_of(newest)
    # "what's the assignment for tomorrow?" is that day's row (<syllabus_day>),
    # not the list of the term's assignments.
    if not topics or (topics == ["assessment"] and day is not None):
        return ""
    if _syllabus_sections.means_an_unnamed_assignment(newest):
        named = next((n for text in earlier + [last_reply]
                      for n in _syllabus_sections.named_assignments(text)), "")
        if named:
            topics = [named if t == "assessment" else t for t in topics]
            if named not in topics:
                topics.insert(0, named)
    try:
        index = load_document_index()
        docs = index.get("documents", []) if isinstance(index, dict) else []
    except Exception:
        return ""
    every = _syllabi_by_course(docs)
    if not every:
        return ""

    def known(text):
        return [c for c in _syllabus_sections.course_codes(text) if c in every]

    def names_a_course(text):
        # "CS240J" or "cmds4740", whose syllabus is not in the library, is a
        # course too: no other course's lines stand in for it (the logged
        # CS240J and CMDS4740 reading report turns, in class, would have
        # got DH399's).
        return bool(known(text) or _syllabus_sections.written_course_codes(text))

    # The Context panel's picks. A course the message names is read even
    # outside them; one the thread only implies must be among them when
    # they belong to a course, and is never swapped for a picked one.
    picked = _focus_courses(docs, every)
    focused = any(_active_focus())
    other_day = day is not None and day != _date.today()
    codes = known(newest)
    if not names_a_course(newest) and not (other_day and re.search(
            r"\b(?:class|lecture|seminar|tutorial|course)\b", newest, re.I)):
        named_before = next((text for text in earlier if names_a_course(text)), None)
        if named_before is not None:
            implied = known(named_before)
        else:
            # "DH399", or the file he cited: "[DH399_AL_2026F.docx]".
            cited = known(last_reply)
            cited += [code for code, syll in every.items() if code not in cited
                      and any(d.get("filename") and d["filename"] in last_reply
                              for d in syll)]
            implied = cited if len(cited) == 1 else []
        codes = [c for c in implied if c in picked or not picked]
        # The pick and the calendar say which course is in front of him now,
        # not which one meets on Friday, next, or this term.
        now_only = (named_before is None and not implied
                    and not (other_day or _OTHER_OCCASION_RE.search(newest)))
        if now_only and focused and len(picked) == 1:
            codes = list(picked)
        if now_only and not codes:
            try:
                event = _calendar_event_now()
            except Exception as e:
                log.warning(f"[SYLLABUS] calendar check failed: {e}")
                event = None
            codes = [c for c in known((event or {}).get("title") or "") if c in picked]
    blocks = []
    asked = []
    for code in codes[:2]:
        for d in [d for d in every[code] if _in_library_focus(d)] or every[code]:
            fp = d.get("filepath", "")
            if not fp or not os.path.exists(fp):
                continue
            found = _syllabus_sections.excerpts(_syllabus_file_text(fp), topics)
            if not found:
                continue
            name = d.get("filename") or "syllabus"
            blocks.extend(f"[{name}] {part}" for _label, part in found)
            asked.append(f"{code.upper()}: " + ", ".join(
                dict.fromkeys(label for label, _part in found)))
            break
    if not blocks:
        return ""
    return ("\n<syllabus_section>\nThe user is asking about " + "; ".join(asked)
            + ". These lines are copied from the course syllabus file. When "
            "the question is about this course, answer from them, without a "
            "search: they override anything in your memory, your workspace, "
            "your earlier replies or a document search, which have missed "
            "this or got it wrong. Otherwise ignore them.\n"
            + "\n\n".join(blocks) + "\n</syllabus_section>\n")


def _class_topic_today(texts) -> str:
    """'DH399, "What is under the hood of an AI agent? How do they work?"'.

    Today's syllabus row for the class Blue is being introduced to, for the
    class audience line (identity_grounding_note): in front of the DH399
    class on 10-05 he talked hardware, and the day's topic is the better
    hook. The course is the first one `texts` name (newest first), else the
    class on the calendar right now. Nothing when neither is known or the
    course has no row dated today: never another day's topic.
    """
    from datetime import date as _date
    by_code = _syllabi_by_course()
    if not by_code:
        return ""
    code = next((c for text in texts for c in _course_codes_in(text)
                 if c in by_code), "")
    if not code:
        try:
            event = _calendar_event_now()
        except Exception as e:
            log.warning(f"[CLASS] calendar check failed: {e}")
            event = None
        code = next((c for c in _course_codes_in((event or {}).get("title") or "")
                     if c in by_code), "")
    if not code:
        return ""
    for d in by_code[code]:
        fp = d.get("filepath", "")
        if not fp or not os.path.exists(fp):
            continue
        txt = _syllabus_file_text(fp)
        heading = _SCHEDULE_HEADING_RE.search(txt)
        if not heading:
            continue
        row = _syllabus_rows_for_date(
            txt[heading.start():heading.start() + 12000], _date.today())
        lines = [line for line in row.splitlines() if line.strip()]
        if not lines:
            continue
        topic = _ROW_DATE_LEAD_RE.sub("", lines[0])
        topic = re.sub(r"\s*\(\d+\s*pages?\)\s*$", "", topic, flags=re.I).strip()
        if len(topic) >= 4:
            return f'{code.upper()}, "{topic[:160]}"'
    return ""


def _named_syllabus(d) -> bool:
    fn = (d.get('filename') or '').lower()
    return ('syllab' in fn or 'syllab' in (d.get('folder') or '').lower()
            or 'course outline' in fn)


def _course_code_of(d) -> str:
    """'dh399' for DH399/DH399_AL_2026F.docx: a course folder whose file
    starts with the same code. '' otherwise."""
    leaf = (d.get('folder') or '').replace('\\', '/').rstrip('/').split('/')[-1]
    m = re.fullmatch(r"([A-Za-z]{2,5})\s?(\d{3,4})[A-Za-z-]*", leaf)
    if not m:
        return ""
    code = (m.group(1) + m.group(2)).lower()
    fn = re.sub(r"[\s_-]", "", (d.get('filename') or '').lower())
    return code if fn.startswith(code) else ""


def _looks_like_syllabus_entry(d) -> bool:
    """Named a syllabus, or a course's own document in its course folder.

    Alex's syllabi are DH399/DH399_AL_2026F.docx, DH201/..., CS101/...: none
    says "syllab", so the date lookup never ran and "what's assigned
    tomorrow" fell back to a search that missed the row (2026-09-24)."""
    return _named_syllabus(d) or bool(_course_code_of(d))


def _syllabus_schedule_text(max_docs: int = 2, query: str = ""):
    """Full schedule/readings text of the syllabus document(s), or None.

    Returns the portion from 'Class Schedule' (or the first dated line) onward
    so every week + its readings are present. The header states today's date
    outright and, when the query names or implies a class date, extracts that
    date's row deterministically — the model must never do calendar math."""
    try:
        index = load_document_index()
        docs = index.get("documents", []) if isinstance(index, dict) else []
    except Exception:
        return None
    syll = [d for d in docs if _looks_like_syllabus_entry(d)]
    # A question that names a course reads only that course's syllabus; a
    # second course's rows must not fill its slot.
    _asked = re.sub(r"[\s_-]", "", (query or "").lower())
    _named = [d for d in syll if _course_code_of(d) and _course_code_of(d) in _asked]
    if _named:
        syll = _named
    # Honour an active library focus (chat Context panel): only consider syllabi
    # the user actually selected, so a course/schedule/readings question can
    # never pull in a DIFFERENT course's syllabus. With nothing focused, behave
    # as before (any syllabus in the library).
    if any(_active_focus()):
        syll = [d for d in syll if _in_library_focus(d)]
        if not syll:
            # Focused, but no selected syllabus — don't fall back to the whole
            # library; let the scoped document search answer instead.
            print("   [FOCUS] course/schedule query, but no syllabus in focus — using scoped search")
            return None
    if not syll:
        return None
    parts = []
    for d in syll[:max_docs]:
        fp = d.get('filepath', '')
        if not fp or not os.path.exists(fp):
            continue
        try:
            txt = extract_text_from_file(fp)
        except Exception:
            continue
        if not txt:
            continue
        # "Class Schedule" (DH201, DH399), "Course schedule and important
        # dates" (CS101).
        _heading = _SCHEDULE_HEADING_RE.search(txt)
        start = _heading.start() if _heading else -1
        if start < 0 and not _named_syllabus(d) and len(_DATED_ROW_RE.findall(txt)) < 3:
            # A course-folder document with no schedule is readings, not the
            # syllabus.
            continue
        if start < 0:
            m = re.search(r'\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\s*[:\-]',
                          txt, re.I)
            start = m.start() if m else 0
        excerpt = txt[start:start + 9000]
        parts.append((d.get('filename', 'syllabus'), excerpt))
    if not parts:
        return None

    from datetime import datetime
    now = datetime.now()
    lead = [f"Today is {now.strftime('%A, %B')} {now.day}, {now.year}."]
    target = _schedule_target_date(query)
    if target:
        target_str = f"{target.strftime('%A, %B')} {target.day}, {target.year}"
        row_hits = []
        for filename, excerpt in parts:
            row = _syllabus_rows_for_date(excerpt, target)
            if row:
                row_hits.append(f"[{filename}] {row}")
        if row_hits:
            lead.append(
                f"The question refers to {target_str}. The syllabus row for "
                "that date reads:\n" + "\n".join(row_hits) +
                "\nAnswer with the topic and readings from THIS row exactly — "
                "never another week's row."
            )
        else:
            lead.append(
                f"The question refers to {target_str}, but the schedule below "
                "lists NO row for that date. Say plainly that the syllabus "
                "lists nothing for that day — do not guess or substitute "
                "another week's readings."
            )
    else:
        lead.append(
            "Work out which class date the question refers to from today's "
            "date above ('tomorrow' = the next calendar day), then report the "
            "readings listed under that date."
        )
    body = "\n\n".join(
        f"[{filename}] course schedule & readings:\n{excerpt}"
        for filename, excerpt in parts
    )
    return (
        "Here is the schedule and readings from your course syllabus.\n"
        + "\n".join(lead) + "\n\n" + body
    )


def _format_doc_chunks(results: List[Dict], is_expertise: bool = False) -> str:
    """Render RAG chunk dicts (filename/content/score/chunk_index/total_chunks)
    as a citation-friendly answer block. Shared by the normal whole-library
    search path and the library-focus (pinned-docs) path."""
    formatted = []
    for i, r in enumerate(results, 1):
        score_pct = f"{r['score']:.0%}"
        chunk_idx = r.get('chunk_index')
        total_chunks = r.get('total_chunks')
        if chunk_idx is not None and total_chunks:
            loc = f" chunk {int(chunk_idx) + 1}/{total_chunks}"
        else:
            loc = ""
        content_preview = r['content'][:800]
        # The filename labels the passage for the model. How the reply
        # credits it is the answer note's (tool_pipeline.source_credit_note):
        # "Cite sources inline … like [filename.pdf]" here put brackets in
        # conversation.
        formatted.append(
            f"[{i}] [{r['filename']}]{loc} (relevance: {score_pct})\n"
            f"{content_preview}"
        )
    header = (
        "Here are the most relevant passages from your corpus:"
        if is_expertise else
        "Here's what I found in your documents:"
    )
    return f"{header}\n\n" + "\n\n".join(formatted)


def search_documents_rag(query: str, max_results: int = 3) -> str:
    """Search documents using local ChromaDB RAG first, then keyword fallback."""
    print(f"   [FIND] Searching documents for: '{query}'")

    # Course/reading/schedule questions → answer from the syllabus's dated
    # schedule directly (semantic RAG buries the small syllabus under big books).
    if _is_course_schedule_query(query):
        syllabus = _syllabus_schedule_text(query=query)
        if syllabus:
            print("   [SYLLABUS] Course/reading query — returning syllabus schedule")
            return syllabus

    # Inventory requests ("what documents are in your library", "list my
    # files") must be answered by enumerating the index, NOT by semantic
    # search — ChromaDB would match the literal question against chunk text
    # and return noise. Route straight to the local lister.
    if _is_document_list_request(query):
        print(f"   [LIST] Library inventory request — routing to local lister")
        return search_documents_local(query, max_results)

    # A title/author reference names one real file. Resolve it before semantic
    # search: broad RAG interpreted "look for Noble introduction" as a topic
    # query and returned unrelated books while the exact PDF sat in CMDS4740.
    named_doc = _resolve_document_entry(query)
    if named_doc:
        print(f"   [NAMED-DOC] Resolved request to {named_doc.get('filename')}")
        return _read_resolved_document(query, named_doc, max_results)

    # Library focus (chat Context panel): when Alex has pinned specific
    # documents for this conversation, answer from exactly those files
    # (file-scoped RAG) instead of the whole library.
    focus_docs, focus_folders = _active_focus()
    if focus_docs:
        try:
            from blue.tools.rag import search_in_documents, get_stats
            stats = get_stats()
            if stats.get('available') and stats.get('total_chunks', 0) > 0:
                results = search_in_documents(query, focus_docs,
                                              max_results=max(6, max_results))
                if results:
                    print(f"   [FOCUS] {len(results)} chunk(s) from "
                          f"{len(focus_docs)} pinned doc(s)")
                    return _format_doc_chunks(results, is_expertise=True)
                print("   [FOCUS] nothing relevant in the pinned doc(s)")
                return ("I focused on the document(s) you selected ("
                        + ", ".join(focus_docs) + ") but didn't find "
                        "anything relevant to that in them.")
        except Exception as e:
            log.warning(f"[FOCUS] doc-scoped search failed: {e}")

    is_expertise = _is_expertise_query(query)

    # Scope to an area of expertise when the request names one ("my published
    # work" → the publications folder, a folder name, …). A library-focus folder
    # pick (Context panel) overrides the inferred scope; [] = whole library.
    try:
        if focus_folders:
            scope_folders = list(focus_folders)
        else:
            scope_folders = _infer_expertise_folders(query)
    except Exception:
        scope_folders = []
    if scope_folders:
        print(f"   [SCOPE] Restricting search to folders: {scope_folders}")

    # Expertise queries (e.g. "what does the literature say…") want
    # multi-chunk RAG, NOT a full-document dump. Check expertise *before*
    # the full-doc heuristic, since the latter trips on generic phrases
    # like "what does" / "tell me about" that legitimately appear in
    # corpus-style questions.
    if not is_expertise and _is_full_document_request(query):
        print(f"   [FULL-DOC] Full document request detected, using local search for full text")
        return search_documents_local(query, max_results)

    # --- 1. Try local ChromaDB RAG first ---
    try:
        from blue.tools.rag import (
            search as rag_search,
            search_expertise as rag_search_expertise,
            get_stats,
        )
        stats = get_stats()
        if stats.get('available') and stats.get('total_chunks', 0) > 0:
            scope = scope_folders or None
            if is_expertise:
                # Scoped to a folder (e.g. his publications), spread coverage
                # across MORE documents (lower per-doc cap, higher total) so a
                # synthesis draws on several pieces, not just the closest one.
                if scope:
                    results = rag_search_expertise(query, max_chunks=14, max_per_doc=2, folders=scope)
                else:
                    results = rag_search_expertise(query, max_chunks=8, max_per_doc=3)
                # If folder scoping was too tight and found nothing, retry wide.
                if not results and scope:
                    print("   [SCOPE] No scoped results; retrying across whole library")
                    results = rag_search_expertise(query, max_chunks=8, max_per_doc=3)
                print(f"   [EXPERTISE] Multi-chunk mode: {len(results)} chunk(s)")
            else:
                results = rag_search(query, max_results, folders=scope)
                if not results and scope:
                    print("   [SCOPE] No scoped results; retrying across whole library")
                    results = rag_search(query, max_results)
            if results:
                # In normal (non-expertise) mode, if all results come from one
                # document, fall through to local search for full text.
                unique_files = set(r['filename'] for r in results)
                if not is_expertise and len(unique_files) == 1:
                    print(f"   [SINGLE-DOC] All {len(results)} chunk(s) from same file, fetching full text")
                    return search_documents_local(query, max_results)

                print(f"   [OK] ChromaDB RAG returned {len(results)} result(s)")
                return _format_doc_chunks(results, is_expertise)
            else:
                print(f"   [WARN] ChromaDB returned no results, trying next...")
    except ImportError:
        print("   [WARN] ChromaDB not available, trying keyword search...")
    except Exception as e:
        print(f"   [WARN] ChromaDB error: {e}")

    # --- 2. Fall back to local keyword search ---
    # The previous middle tier hit LM_STUDIO_RAG_URL/search, which no LM
    # Studio build actually exposes — every call timed out for 10 seconds
    # and fell through to keyword search anyway. Going straight to the
    # keyword path skips that wait without losing any working behavior.
    print(f"   [ITER] Falling back to local keyword search...")
    return search_documents_local(query, max_results)


def _search_documents_guarded(query: str, max_results: int = 3,
                              timeout: float = 15.0) -> str:
    """Run the RAG document search with a hard timeout.

    ChromaDB can stall indefinitely — a corrupt HNSW index or lock
    contention has no internal timeout — and with a single-threaded server
    that one stalled call freezes Blue completely and even blocks Ctrl+C.
    This runs the search on a worker thread; if it overruns, we abandon it
    and fall back to the index-only keyword search (which never touches
    ChromaDB), so a document query can never hang the assistant."""
    box: Dict[str, object] = {}

    def _run():
        try:
            box["result"] = search_documents_rag(query, max_results)
        except Exception as e:  # noqa: BLE001 — surface as fallback, never crash
            box["error"] = e

    worker = threading.Thread(target=_run, daemon=True)
    worker.start()
    worker.join(timeout)

    if worker.is_alive():
        log.error(
            f"[DOCS] document search exceeded {timeout:.0f}s (ChromaDB stalled) "
            f"— falling back to index-only search. The RAG index likely needs a rebuild."
        )
        try:
            return search_documents_local(query, max_results)
        except Exception as e:
            log.error(f"[DOCS] index-only fallback also failed: {e}")
            return ("I can see your document library, but searching it is taking "
                    "too long right now — the search index may need a rebuild.")
    if "error" in box:
        log.error(f"[DOCS] document search errored: {box['error']}")
        try:
            return search_documents_local(query, max_results)
        except Exception:
            return "I had trouble searching your documents just now."
    return str(box.get("result", ""))


def search_documents_local(query: str, max_results: int = 3) -> str:
    """Fallback: Simple local search through document index. Returns JSON for images."""
    print(f"   [FOLDER] Using local document search...")
    index = load_document_index()
    documents = index.get("documents", [])

    print(f"   [DATA] Found {len(documents)} documents in local index")

    if not documents:
        print(f"   [WARN]  No documents uploaded yet!")
        return (
            "I don't have any documents to search through yet! "
            "You can upload documents at http://127.0.0.1:5000/documents - "
            "I can read PDFs, Word docs, text files, markdown, and images. "
            "Once you upload some documents, I'll be able to answer questions about them!"
        )

    query_lower = query.lower()
    matches = []

    # Special handling for document listing queries
    list_keywords = ["list documents", "what documents", "show documents", "all documents",
                     "summarize all", "list all", "show all",
                     "what files", "which documents", "which files", "list files",
                     "show files", "how many documents", "how many files",
                     "count documents", "count files", "what's in your library",
                     "whats in your library", "what's in my library",
                     "whats in my library", "documents do you have", "files do you have"]
    is_list_query = any(kw in query_lower for kw in list_keywords)

    # Also treat very generic queries as list requests (e.g., just "documents" or "files")
    generic_queries = query_lower.strip() in ["documents", "document", "files", "file", "pdfs", "pdf"]

    if is_list_query or generic_queries or ("all" in query_lower and ("document" in query_lower or "summarize" in query_lower or "image" in query_lower)):
        print(f"   [LIST] Query asks for document list/count, listing them...")

        # Filter out camera images from document listings
        real_documents = [doc for doc in documents
                          if doc.get('doc_type') != 'camera'
                          and not doc['filename'].startswith('camera_')]

        doc_list = []
        for i, doc in enumerate(real_documents[:10], 1):
            preview = doc.get('text_preview', 'No preview available')[:200]
            doc_list.append(f"{i}. {doc['filename']}\n   Preview: {preview}...")

        summary = "\n\n".join(doc_list)
        if len(real_documents) > 10:
            summary += f"\n\n...and {len(real_documents) - 10} more documents."

        return f"I have {len(real_documents)} document(s) uploaded:\n\n{summary}"

    # A named file is authoritative even in this non-Chroma fallback. This also
    # avoids prefix verbs ("read Noble_Introduction.pdf") outscoring the title.
    named_doc = _resolve_document_entry(query)
    if named_doc:
        return _read_resolved_document(query, named_doc, max_results)
    documents_to_score = documents

    # Search through documents
    for doc in documents_to_score:
        relevance = 0
        filename_lower = doc['filename'].lower()

        # Check filename
        if query_lower in filename_lower:
            relevance += 3

        # Check cached text content
        text_content = doc.get('text_preview', '').lower()
        if query_lower in text_content:
            relevance += 5

        # Check individual query words
        for word in query_lower.split():
            if len(word) > 3:
                if word in filename_lower:
                    relevance += 1
                if word in text_content:
                    relevance += 2

        if relevance > 0:
            matches.append((doc, relevance))

    print(f"   [TARGET] Found {len(matches)} matching documents")

    if not matches:
        return (
            f"I couldn't find any documents matching '{query}'. "
            f"I have {len(documents)} document(s) uploaded. "
            "Try using different keywords, or ask me to list all documents."
        )

    # Sort by relevance
    matches.sort(key=lambda x: x[1], reverse=True)

    # Check if results include images - if so, return special format
    has_images = False
    image_results = []
    text_results = []

    for doc, score in matches[:max_results]:
        filepath = doc.get('filepath', '')
        filename = doc['filename']
        ext = filename.rsplit('.', 1)[1].lower() if '.' in filename else ''

        if ext in ['png', 'jpg', 'jpeg', 'tiff', 'bmp', 'gif', 'webp']:
            has_images = True
            if os.path.exists(filepath):
                image_results.append({
                    'filename': filename,
                    'filepath': filepath,
                    'score': score
                })
                print(f"   [IMAGE] Found image: {filename}")
        else:
            # Text document - extract content
            print(f"   [FILE] Extracting full text from: {filename}")

            if os.path.exists(filepath):
                try:
                    full_text = extract_text_from_file(filepath)

                    # Check if user wants the complete/full document
                    wants_full_content = any(phrase in query_lower for phrase in [
                        "whole", "entire", "full", "complete", "all of", "read the",
                        "tell me the story", "read it", "tell the story"
                    ])

                    # If the file is very long and user didn't ask for full content
                    if len(full_text) > 3000 and not wants_full_content:
                        # Split into paragraphs/sections
                        sections = full_text.split('\n\n')
                        relevant_sections = []

                        for section in sections:
                            section_lower = section.lower()
                            # Check if this section contains query terms
                            if any(word in section_lower for word in query_lower.split() if len(word) > 3):
                                relevant_sections.append(section)

                        if relevant_sections:
                            # Return most relevant sections (up to 2000 chars)
                            combined = '\n\n'.join(relevant_sections[:5])
                            content = combined[:2000] if len(combined) > 2000 else combined
                        else:
                            # No specific sections found, return first part
                            content = full_text[:2000]
                    else:
                        # File is short enough OR user wants full content - return it all
                        # Limit to 15000 chars to avoid overwhelming the model
                        content = full_text[:15000] if len(full_text) > 15000 else full_text

                    text_results.append(f"[FILE] **{filename}** (relevance: {score})\n\n{content}\n")

                except Exception as e:
                    print(f"   [WARN]  Error reading {filename}: {e}")
                    # Fall back to preview
                    preview = doc.get('text_preview', 'No preview available')[:500]
                    text_results.append(f"[FILE] **{filename}** (relevance: {score})\n\n{preview}...\n")
            else:
                # File not found, use preview
                preview = doc.get('text_preview', 'No preview available')[:500]
                text_results.append(f"[FILE] **{filename}** (relevance: {score})\n\n{preview}...\n")

    # If we found images, return special JSON format
    if has_images:
        result = {
            "_type": "document_search_with_images",
            "images": image_results,
            "text_documents": text_results
        }
        print(f"   [OK] Returning {len(image_results)} image(s) and {len(text_results)} text document(s)")
        return json.dumps(result)

    # No images, return text results as before
    print(f"   [OK] Returning {len(text_results)} document(s) with full content")
    return "Here's what I found in your documents:\n\n" + "\n---\n\n".join(text_results)


def view_image(filename: str = None, query: str = None) -> str:
    """View an image file for the vision model to analyze.

    Args:
        filename: Specific image filename to view
        query: Search query if filename not provided

    Returns:
        JSON string with image information for vision model injection
    """
    global _vision_queue

    print(f"   [VIEW] Request to view image - filename: {filename}, query: {query}")

    # Load document index
    index = load_document_index()
    documents = index.get("documents", [])

    # Filter to only image files
    image_docs = [
        doc for doc in documents
        if doc['filename'].lower().endswith(('.png', '.jpg', '.jpeg', '.gif', '.webp', '.bmp', '.tiff'))
    ]

    if not image_docs:
        return json.dumps({
            "success": False,
            "message": "No images found in uploaded documents. Upload images at http://127.0.0.1:5000/documents/upload"
        })

    print(f"   [DATA] Found {len(image_docs)} total image(s) in documents")

    # Find the requested image
    found_images = []

    if filename:
        # Search by exact or partial filename match
        filename_lower = filename.lower()
        for doc in image_docs:
            doc_filename_lower = doc['filename'].lower()
            if doc_filename_lower == filename_lower or filename_lower in doc_filename_lower:
                found_images.append(doc)
                print(f"   [MATCH] Found by filename: {doc['filename']}")

    elif query:
        # Search by query in filename
        query_lower = query.lower()
        for doc in image_docs:
            if query_lower in doc['filename'].lower():
                found_images.append(doc)
                print(f"   [MATCH] Found by query: {doc['filename']}")

    else:
        # No filename or query - show all images
        found_images = image_docs[:3]  # Limit to 3 images at once
        print(f"   [LIST] Showing {len(found_images)} recent image(s)")

    if not found_images:
        # Check if user asked for a PDF or other non-image file
        if filename and filename.lower().endswith(('.pdf', '.doc', '.docx', '.txt', '.md')):
            return json.dumps({
                "success": False,
                "message": f"{filename} is not an image file - it's a document. The search_documents tool has already provided its contents."
            })

        available = ", ".join([doc['filename'] for doc in image_docs[:10]])
        return json.dumps({
            "success": False,
            "message": f"No images found matching '{filename or query}'. Available images: {available}"
        })

    # Queue images for vision model
    image_results = []
    for doc in found_images[:3]:  # Limit to 3 images at once
        filepath = doc.get('filepath', '')
        if os.path.exists(filepath):
            image_results.append({
                'filename': doc['filename'],
                'filepath': filepath,
                'score': 1.0
            })
            print(f"   [QUEUE] Queued image for viewing: {doc['filename']}")

    # Store in global pending images
    # Add images to vision queue
    global _vision_queue
    for img in image_results:
        _vision_queue.add_image(
            filepath=img['filepath'],
            filename=img['filename'],
            is_camera=False
        )
    print(f"   [VISION] Stored {len(image_results)} image(s) for vision model injection")

    # Build response
    image_names = [img['filename'] for img in image_results]

    return json.dumps({
        "success": True,
        "message": f"Viewing {len(image_results)} image(s): {', '.join(image_names)}",
        "images": image_names,
        "_instruction": "The images will be shown to you in the next message. Analyze them and respond to the user's question."
    })


# Which robot the current chat turn is addressed to, so camera aiming moves
# the RIGHT head and his observations are filed as his (Blue's page vs
# Hexia's page) — and the chat Context panel's library picks for the turn:
# when non-empty, his document awareness (<focused_documents>) and his
# search_documents calls are scoped to exactly these picks instead of the
# whole library.
#
# Read them through _active_chat_robot() and _active_focus(), never the
# names below. process_with_tools keeps them on its own thread for the turn
# (_CHAT_TURN): Waitress serves 8 requests at once, and as plain module
# globals a Panel turn and a phone chat running together could swap robots
# (an observation saved as the wrong robot's) or library picks mid-turn.
# The module values are what a reader outside any turn sees — the last
# turn's, as before (speech after the reply) — and what tests set.
_ACTIVE_CHAT_ROBOT = "blue"
_ACTIVE_FOCUS_DOCS: List[str] = []      # specific filenames
_ACTIVE_FOCUS_FOLDERS: List[str] = []   # library folder rel-paths (POSIX)
_CHAT_TURN = threading.local()


def _active_chat_robot() -> str:
    """The robot this thread's chat turn is addressed to."""
    return getattr(_CHAT_TURN, "robot", None) or _ACTIVE_CHAT_ROBOT or "blue"


def _active_focus() -> Tuple[List[str], List[str]]:
    """(documents, folders) pinned in the Context panel for this thread's
    turn; two empty lists when nothing is. Copies, safe to change."""
    if getattr(_CHAT_TURN, "robot", None) is not None:
        return list(_CHAT_TURN.focus_docs), list(_CHAT_TURN.focus_folders)
    return (list(globals().get("_ACTIVE_FOCUS_DOCS") or []),
            list(globals().get("_ACTIVE_FOCUS_FOLDERS") or []))


def _zoomed_frame(frame, zoom, region: str = "center"):
    """Digital zoom: crop a region of the frame and scale it back up.
    Returns (frame, effective_zoom). Region anchors: 'left'/'right' pin the
    crop to that edge, 'top'/'bottom' likewise; combos ('top-left') work;
    anything else means centered."""
    import cv2
    try:
        z = max(1.0, min(4.0, float(zoom or 1.0)))
    except (TypeError, ValueError):
        z = 1.0
    if z <= 1.01:
        return frame, 1.0
    h, w = frame.shape[:2]
    cw, ch = max(2, int(w / z)), max(2, int(h / z))
    r = (region or "center").lower()
    x = 0 if "left" in r else (w - cw if "right" in r else (w - cw) // 2)
    y = 0 if "top" in r else (h - ch if "bottom" in r else (h - ch) // 2)
    crop = frame[y:y + ch, x:x + cw]
    return cv2.resize(crop, (w, h), interpolation=cv2.INTER_CUBIC), z


def _set_camera_hardware_zoom(camera, factor: float) -> float:
    """Zoom IN THE CAMERA, before any frame is captured. UVC convention
    (Logitech BRIO et al.): CAP_PROP_ZOOM value 100 = 1x, 200 = 2x ... The
    driver rejects (not clamps) out-of-range values, so read back to see what
    actually took. Returns the achieved factor (1.0 = no hardware zoom)."""
    import cv2
    try:
        if camera.get(cv2.CAP_PROP_ZOOM) <= 0:    # property unsupported
            return 1.0
        target = int(round(100 * max(1.0, min(4.0, factor))))
        for v in (target, 400, 300, 250, 200, 150, 120):
            if v > target:
                continue
            camera.set(cv2.CAP_PROP_ZOOM, v)
            rb = camera.get(cv2.CAP_PROP_ZOOM)
            if abs(rb - v) < 1:
                return rb / 100.0
        return 1.0
    except Exception:
        return 1.0


# ---- Live camera hub: "see through my eyes" ------------------------------
# While the chat page's preview is open, the hub OWNS the camera (Windows
# gives exclusive access): it streams MJPEG to the browser, accepts live
# zoom, and capture_camera_image takes its frames from here — so the photo
# is exactly the view Alex was just looking at, and nothing fights over the
# device. Auto-releases shortly after the last viewer disconnects.

import threading as _cam_threading

_CAM_HUB = {"cap": None, "lock": _cam_threading.Lock(), "frame": None, "jpeg": None,
            "t_frame": 0.0, "last_pull": 0.0, "zoom": 1.0}
_CAM_HUB_IDLE_RELEASE = 12.0   # seconds after the last viewer before letting go


def _cam_hub_active() -> bool:
    with _CAM_HUB["lock"]:
        return _CAM_HUB["cap"] is not None


def _cam_hub_start() -> bool:
    """Open the shared camera (if not already) and start the reader thread."""
    import cv2
    import time as _t
    with _CAM_HUB["lock"]:
        _CAM_HUB["last_pull"] = _t.time()
        if _CAM_HUB["cap"] is not None:
            return True
        cap = cv2.VideoCapture(0, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            return False
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
        cap.set(cv2.CAP_PROP_AUTOFOCUS, 1)
        try:
            cap.set(cv2.CAP_PROP_ZOOM, 100)
            cap.set(cv2.CAP_PROP_PAN, 0)
            cap.set(cv2.CAP_PROP_TILT, 0)
        except Exception:
            _swallowed()
        _CAM_HUB["cap"] = cap
        _CAM_HUB["zoom"] = 1.0
        _CAM_HUB["frame"] = None
        _CAM_HUB["jpeg"] = None
        _cam_threading.Thread(target=_cam_hub_loop, daemon=True).start()
        print("   [CAM-HUB] camera opened for live preview")
        return True


def _cam_hub_loop():
    import cv2
    import time as _t
    while True:
        with _CAM_HUB["lock"]:
            cap = _CAM_HUB["cap"]
            if cap is None:
                return
            if _t.time() - _CAM_HUB["last_pull"] > _CAM_HUB_IDLE_RELEASE:
                try:
                    cap.release()
                except Exception:
                    _swallowed()
                _CAM_HUB["cap"] = None
                _CAM_HUB["frame"] = None
                _CAM_HUB["jpeg"] = None
                print("   [CAM-HUB] idle — camera released")
                return
            ok, frame = cap.read()
            if ok and frame is not None:
                _CAM_HUB["frame"] = frame
                _CAM_HUB["t_frame"] = _t.time()
                h, w = frame.shape[:2]
                pw = 640
                ph = max(2, int(h * pw / max(1, w)))
                okj, buf = cv2.imencode('.jpg', cv2.resize(frame, (pw, ph)),
                                        [cv2.IMWRITE_JPEG_QUALITY, 70])
                if okj:
                    _CAM_HUB["jpeg"] = buf.tobytes()
        _t.sleep(0.05)


def _cam_hub_capture(zoom, zoom_region):
    """A full-resolution frame from the live-preview camera. Applies a
    requested centered zoom through the hub (the preview shows it too).
    Returns (frame, hw_zoom) or (None, 1.0) when the hub isn't running."""
    import time as _t
    try:
        want = max(1.0, min(4.0, float(zoom or 1.0)))
    except (TypeError, ValueError):
        want = 1.0
    centered = ("center" in (zoom_region or "center").lower()
                or "centre" in (zoom_region or "").lower())
    with _CAM_HUB["lock"]:
        cap = _CAM_HUB["cap"]
        if cap is None:
            return None, 1.0
        _CAM_HUB["last_pull"] = _t.time()   # a capture counts as activity
        if want > 1.01 and centered:
            _CAM_HUB["zoom"] = _set_camera_hardware_zoom(cap, want)
    if want > 1.01 and centered:
        _t.sleep(0.6)                       # let the sensor reach the new zoom
    deadline = _t.time() + 2.0
    while _t.time() < deadline:
        with _CAM_HUB["lock"]:
            fr, tf, hz = _CAM_HUB["frame"], _CAM_HUB["t_frame"], _CAM_HUB["zoom"]
        if fr is not None and tf >= _t.time() - 0.4:
            return fr.copy(), max(1.0, hz)
        _t.sleep(0.05)
    return None, 1.0


def capture_camera_image(look: str = None, zoom=None, zoom_region: str = "center",
                         robot: str = None) -> str:
    """
    Capture a BRAND NEW image from the camera - IMPROVED VERSION.

    View control:
    - look: left/right/up/down/center — physically turns the robot's head
      (real pan/tilt via the Ohbot motors) before the shot. Skipped silently
      if the head isn't connected.
    - zoom + zoom_region: digital zoom (1-4x) into a part of the view.

    CRITICAL IMPROVEMENTS:
    - Unique timestamp with milliseconds
    - Longer warmup for better quality
    - Discards first frames
    - High quality JPEG
    - Clears vision queue and adds only THIS new image
    - Returns hash for uniqueness verification
    """
    global _vision_queue

    print(f"   [CAMERA] ⚡ CAPTURING BRAND NEW IMAGE RIGHT NOW...")

    try:
        import cv2
        import datetime
        import time

        # Physical pan/tilt: aim the head BEFORE opening the camera, so the
        # motors settle while the sensor warms up.
        aimed = ""
        if look:
            d = str(look).lower().strip()
            if d in ("left", "right", "up", "down", "center", "centre",
                     "forward", "front", "straight", "ahead"):
                try:
                    _who = robot or _active_chat_robot()
                    head_key = _robot_cfg(_who).get("head", _who)
                    head = blue_head.get_head(head_key)
                    if head.is_available() and head.look(d, speed=5.0):
                        aimed = "center" if d in ("centre", "forward", "front",
                                                  "straight", "ahead") else d
                        print(f"   [CAMERA] Head aimed: {aimed}")
                        time.sleep(0.7)  # let the motors finish before grabbing frames
                except Exception as e:
                    print(f"   [CAMERA] Head aim skipped ({e})")

        # CRITICAL: Unique timestamp with MILLISECONDS
        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")

        try:
            want_zoom = max(1.0, min(4.0, float(zoom or 1.0)))
        except (TypeError, ValueError):
            want_zoom = 1.0

        # Live preview open? Take the shot FROM it: the hub owns the device
        # (Windows gives exclusive access), and what's on the preview screen —
        # including any zoom/steering done there — is exactly what's captured.
        frame = None
        hw_zoom = 1.0
        if _cam_hub_active():
            frame, hw_zoom = _cam_hub_capture(zoom, zoom_region)
            if frame is not None:
                print(f"   [CAMERA] frame taken from the live preview (hub, {hw_zoom:g}x)")

        if frame is None:
            # Open the camera via DirectShow: it exposes the BRIO's own
            # zoom/pan/tilt controls, which the default MSMF backend rejects.
            camera = cv2.VideoCapture(0, cv2.CAP_DSHOW)
            if not camera.isOpened():
                camera = cv2.VideoCapture(0)

            if not camera.isOpened():
                print(f"   [ERROR] Could not open camera")
                return json.dumps({
                    "success": False,
                    "error": "Could not access camera. Make sure a camera is connected and not in use by another application."
                })

            # Set high quality
            camera.set(cv2.CAP_PROP_FRAME_WIDTH, 1920)
            camera.set(cv2.CAP_PROP_FRAME_HEIGHT, 1080)
            camera.set(cv2.CAP_PROP_AUTOFOCUS, 1)

            # Deterministic baseline EVERY capture: neutral zoom, centered zoom
            # window. The camera remembers PTZ between runs — a leftover pan
            # (found at -6 once) silently skews every later photo.
            try:
                camera.set(cv2.CAP_PROP_ZOOM, 100)
                camera.set(cv2.CAP_PROP_PAN, 0)
                camera.set(cv2.CAP_PROP_TILT, 0)
            except Exception:
                _swallowed()

            # Zoom BEFORE capture: use the camera's own zoom when the request is
            # centered (the in-camera zoom window is center-only); off-center
            # regions are handled by the digital crop after capture instead.
            if want_zoom > 1.01 and ("center" in (zoom_region or "center").lower()
                                     or "centre" in (zoom_region or "").lower()):
                hw_zoom = _set_camera_hardware_zoom(camera, want_zoom)
                if hw_zoom > 1.01:
                    print(f"   [CAMERA] In-camera zoom set: {hw_zoom:g}x")

            # Give camera MORE time to warm up and adjust (CRITICAL for quality)
            time.sleep(1.2)  # Increased from 0.8s

            # Discard first few frames (often lower quality)
            for _ in range(3):
                camera.read()
                time.sleep(0.1)

            # NOW capture the actual frame we'll use
            ret, frame = camera.read()
            camera.release()

            if not ret or frame is None:
                print(f"   [ERROR] Failed to capture frame")
                return json.dumps({
                    "success": False,
                    "error": "Failed to capture image from camera."
                })

        # Digital zoom for whatever the in-camera zoom didn't cover: the whole
        # request when hardware zoom is unavailable or the region is
        # off-center, or the remaining factor when it partially took.
        frame, dig_zoom = _zoomed_frame(frame, want_zoom / hw_zoom, zoom_region)
        eff_zoom = hw_zoom * dig_zoom
        if eff_zoom > 1.01:
            kind = ("in-camera" if dig_zoom <= 1.01 else
                    ("in-camera + digital" if hw_zoom > 1.01 else "digital"))
            print(f"   [CAMERA] {eff_zoom:g}x {kind} zoom on the {zoom_region or 'center'} of the view")

        # Generate UNIQUE filename with timestamp
        filename = f"camera_NEW_{timestamp}.jpg"
        filepath = os.path.join(CAMERA_FOLDER, filename)

        # Save with HIGH quality
        os.makedirs(CAMERA_FOLDER, exist_ok=True)
        success = cv2.imwrite(filepath, frame, [cv2.IMWRITE_JPEG_QUALITY, 95])

        if not success:
            print(f"   [ERROR] Failed to save image")
            return json.dumps({
                "success": False,
                "error": "Failed to save captured image."
            })

        print(f"   [SAVE] ✅ NEW image saved to: {filepath}")

        # Get file info
        file_size = os.path.getsize(filepath)
        file_hash = get_file_hash(filepath)

        # Get image dimensions
        height, width = frame.shape[:2]

        # Camera frames live in CAMERA_FOLDER and are short-lived: each new
        # capture replaces the vision queue. Keeping them out of the document
        # index prevents them from drowning real uploads in search results.

        # CRITICAL: Clear queue and add ONLY this new image
        _vision_queue.clear()
        _vision_queue.add_image(filepath, filename, is_camera=True)

        print(f"   [VISION] Queued NEW camera image: {filename}")

        view_bits = []
        if aimed:
            view_bits.append("head re-centered" if aimed == "center" else f"head turned {aimed}")
        if eff_zoom > 1.01:
            view_bits.append(f"{eff_zoom:g}x {kind} zoom on the {(zoom_region or 'center')} of the view")
        view_note = (" (" + ", ".join(view_bits) + ")") if view_bits else ""

        return json.dumps({
            "success": True,
            "message": f"📷 ✨ BRAND NEW CAMERA IMAGE captured at {datetime.datetime.now().strftime('%I:%M:%S %p')}{view_note}",
            "filename": filename,
            "filepath": filepath,
            "dimensions": f"{width}x{height}",
            "timestamp": timestamp,
            "file_hash": file_hash,
            "view": {"look": aimed or None, "zoom": eff_zoom,
                     "zoom_region": (zoom_region or "center") if eff_zoom > 1.01 else None},
            "_instruction": (
                f"Camera view captured at {datetime.datetime.now().strftime('%I:%M:%S %p')}{view_note}. "
                "You'll see what's in front of you in the next message. "
                + ("This view is aimed/zoomed as noted — describe what's IN it. "
                   if view_bits else "")
                + "Respond naturally about your surroundings."
            )
        })

    except ImportError:
        return json.dumps({
            "success": False,
            "error": "OpenCV (cv2) not installed. Install with: pip install opencv-python"
        })
    except Exception as e:
        print(f"   [ERROR] Camera capture failed: {e}")
        import traceback
        traceback.print_exc()
        return json.dumps({
            "success": False,
            "error": f"Camera capture failed: {str(e)}"
        })

def create_document_file(filename: str, content: str, file_type: str = "txt") -> str:
    """Create a new document and save it to the documents folder."""
    print(f"   [CREATE] Creating document: {filename}")

    try:
        # Sanitize filename
        filename = secure_filename(filename)

        # Ensure filename has correct extension
        if '.' not in filename:
            filename = f"{filename}.{file_type}"
        else:
            # Check if extension matches file_type
            ext = filename.rsplit('.', 1)[1].lower()
            if ext != file_type:
                filename = f"{filename.rsplit('.', 1)[0]}.{file_type}"

        # Create full path (documents go in DOCUMENTS_FOLDER)
        filepath = os.path.join(DOCUMENTS_FOLDER, filename)

        # Check if file already exists
        if os.path.exists(filepath):
            # Add timestamp to make it unique
            timestamp = __import__('datetime').datetime.now().strftime('%Y%m%d_%H%M%S')
            name_part = filename.rsplit('.', 1)[0]
            ext_part = filename.rsplit('.', 1)[1]
            filename = f"{name_part}_{timestamp}.{ext_part}"
            filepath = os.path.join(DOCUMENTS_FOLDER, filename)

        # Write content to file
        with open(filepath, 'w', encoding='utf-8') as f:
            f.write(content)

        print(f"   [SAVE] Saved to: {filepath}")

        # Get file info
        file_size = os.path.getsize(filepath)
        file_hash = get_file_hash(filepath)

        # Add to document index
        index = load_document_index()

        # Add text file extensions to allowed extensions if not already there
        allowed_create_extensions = {'txt', 'md', 'json', 'csv', 'html'}

        index['documents'].append({
            'filename': filename,
            'filepath': str(filepath),
            'size': file_size,
            'hash': file_hash,
            'uploaded_at': __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'),
            'text_preview': content[:500] if len(content) > 500 else content,
            'indexed_in_rag': False,
            'created_by_blue': True  # Mark as created by Blue
        })

        save_document_index(index)

        # Index in local ChromaDB RAG
        _doc_folder = _folder_of_filepath(filepath)
        try:
            from blue.tools.rag import index_document as rag_index
            rag_result = rag_index(filepath, filename, doc_id=file_hash, folder=_doc_folder)
            if rag_result.get('success'):
                index['documents'][-1]['indexed_in_rag'] = True
                save_document_index(index)
                print(f"   [RAG] Indexed {rag_result.get('chunks_indexed', 0)} chunks")
        except Exception as e:
            print(f"   [WARN] RAG indexing skipped: {e}")

        print(f"   [INDEX] Added to document index")

        from urllib.parse import quote as _quote
        download_url = (
            "http://127.0.0.1:5000/documents/download?"
            f"folder={_quote(_doc_folder)}&filename={_quote(filename)}"
        )

        return (
            f"✅ Document created successfully!\n\n"
            f"📄 Filename: {filename}\n"
            f"📏 Size: {file_size} bytes\n"
            f"🔗 Download: {download_url}\n"
            f"📂 View all documents: http://127.0.0.1:5000/documents"
        )

    except Exception as e:
        print(f"   [ERROR] Error creating document: {e}")
        return f"❌ Error creating document: {str(e)}"


# ===== HUE LIGHT FUNCTIONS =====

def get_hue_lights() -> Dict:
    """Get all lights from Hue Bridge."""
    if not BRIDGE_IP or not HUE_USERNAME:
        return {}
    try:
        response = requests.get(f"http://{BRIDGE_IP}/api/{HUE_USERNAME}/lights", timeout=5)
        if response.status_code == 200:
            return response.json()
    except Exception as e:
        print(f"   [ERROR] Error getting lights: {e}")
    return {}


def find_light_by_name(light_name: str) -> Optional[str]:
    """Find light ID by name."""
    lights = get_hue_lights()
    light_name_lower = light_name.lower()

    for light_id, data in lights.items():
        if data.get('name', '').lower() == light_name_lower:
            return light_id

    for light_id, data in lights.items():
        if light_name_lower in data.get('name', '').lower():
            return light_id

    return None


def control_hue_light(light_id: str, state: Dict) -> bool:
    """Send state change to a specific light."""
    if not BRIDGE_IP or not HUE_USERNAME:
        return False
    try:
        response = requests.put(
            f"http://{BRIDGE_IP}/api/{HUE_USERNAME}/lights/{light_id}/state",
            json=state,
            timeout=5
        )
        return response.status_code == 200
    except Exception as e:
        print(f"   [ERROR] Error controlling light: {e}")
        return False


def apply_mood_to_lights(mood: str) -> str:
    """Apply a mood/scene to all lights."""
    print(f"   [MOOD] Applying mood: {mood}")

    if not BRIDGE_IP or not HUE_USERNAME:
        return "Hue not configured. Run setup_hue.py first!"

    mood_lower = mood.lower()
    if mood_lower not in MOOD_PRESETS:
        available = ", ".join(MOOD_PRESETS.keys())
        return f"Unknown mood '{mood}'. Available moods: {available}"

    lights = get_hue_lights()
    if not lights:
        return "Could not connect to Hue Bridge."

    mood_data = MOOD_PRESETS[mood_lower]
    settings_list = mood_data["settings"]
    light_ids = list(lights.keys())

    success_count = 0
    assignments = []

    for i, light_id in enumerate(light_ids):
        setting = settings_list[i % len(settings_list)].copy()
        setting["on"] = True
        setting["transitiontime"] = 10

        if control_hue_light(light_id, setting):
            success_count += 1
            light_name = lights[light_id]['name']
            assignments.append(light_name)

    if success_count > 0:
        description = mood_data["description"]
        return f"Applied '{mood}' mood ({description}) to {success_count} light(s): {', '.join(assignments[:3])}{'...' if len(assignments) > 3 else ''}"
    else:
        return f"Failed to apply mood '{mood}'"


def execute_light_control(action: str, light_name: str = None, brightness: int = None,
                         color: str = None, mood: str = None) -> str:
    """Execute light control commands."""
    print(f"   [LIGHT] Light control: action={action}, light={light_name}, brightness={brightness}, color={color}, mood={mood}")

    if not BRIDGE_IP or not HUE_USERNAME:
        return "Philips Hue not configured. Run setup_hue.py first!"

    lights = get_hue_lights()
    if not lights:
        return "Could not connect to Hue Bridge."

    if action == "mood":
        if mood:
            return apply_mood_to_lights(mood)
        else:
            available = ", ".join(MOOD_PRESETS.keys())
            return f"Please specify a mood. Available: {available}"

    target_lights = []
    if light_name:
        light_id = find_light_by_name(light_name)
        if light_id:
            target_lights = [(light_id, lights[light_id]['name'])]
        else:
            available = ", ".join([lights[lid]['name'] for lid in lights])
            return f"Couldn't find '{light_name}'. Available: {available}"
    else:
        target_lights = [(lid, data['name']) for lid, data in lights.items()]

    if not target_lights:
        return "No lights found."

    if action == "status":
        status_lines = []
        for light_id, name in target_lights:
            state = lights[light_id].get('state', {})
            on_status = "ON" if state.get('on', False) else "OFF"
            bri = state.get('bri', 0)
            bri_percent = int((bri / 254) * 100) if bri else 0
            status_lines.append(f"{name}: {on_status}" + (f", {bri_percent}%" if on_status == "ON" else ""))
        return "Light Status:\n" + "\n".join(status_lines)

    elif action == "on":
        success_count = sum(1 for lid, _ in target_lights if control_hue_light(lid, {"on": True}))
        names = ", ".join([n for _, n in target_lights])
        return f"Turned on: {names}" if success_count == len(target_lights) else f"Turned on {success_count}/{len(target_lights)}"

    elif action == "off":
        success_count = sum(1 for lid, _ in target_lights if control_hue_light(lid, {"on": False}))
        names = ", ".join([n for _, n in target_lights])
        return f"Turned off: {names}" if success_count == len(target_lights) else f"Turned off {success_count}/{len(target_lights)}"

    elif action == "brightness":
        if brightness is None:
            return "Please specify brightness level (0-100)"
        bri_value = max(0, min(254, int((brightness / 100) * 254)))
        success_count = sum(1 for lid, _ in target_lights if control_hue_light(lid, {"on": True, "bri": bri_value}))
        names = ", ".join([n for _, n in target_lights])
        return f"Set {names} to {brightness}%" if success_count == len(target_lights) else f"Adjusted {success_count}/{len(target_lights)}"

    elif action == "color":
        if color is None:
            return "Please specify a color"
        color_lower = color.lower()
        if color_lower not in COLOR_MAP:
            available = ", ".join(COLOR_MAP.keys())
            return f"Unknown color '{color}'. Available: {available}"
        color_settings = COLOR_MAP[color_lower].copy()
        color_settings["on"] = True
        success_count = sum(1 for lid, _ in target_lights if control_hue_light(lid, color_settings))
        names = ", ".join([n for _, n in target_lights])
        return f"Set {names} to {color}" if success_count == len(target_lights) else f"Changed {success_count}/{len(target_lights)}"

    return "Unknown action"


# ===== OTHER TOOL FUNCTIONS =====

def get_weather_data(location: str) -> str:
    """Get weather data."""
    try:
        url = f"https://wttr.in/{location}?format=j1"
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            data = response.json()
            current = data['current_condition'][0]
            temp_c = current['temp_C']
            temp_f = current['temp_F']
            weather_desc = current['weatherDesc'][0]['value']
            humidity = current['humidity']
            wind_speed = current['windspeedKmph']
            location_name = data['nearest_area'][0]['areaName'][0]['value']
            return f"Weather in {location_name}: {weather_desc}, {temp_c}°C ({temp_f}°F), Humidity: {humidity}%, Wind: {wind_speed} km/h"
        return f"Could not get weather for '{location}'"
    except Exception as e:
        return f"Weather error: {str(e)}"


# ===== SEARCH LIMITS, CACHE, AND WEB SEARCH (patched) =====
try:
    SEARCH_MAX_PER_MINUTE
except NameError:
    import threading, time, os
    from collections import deque
    SEARCH_MAX_PER_MINUTE = int(os.getenv("SEARCH_MAX_PER_MINUTE", "8"))
    SEARCH_CACHE_TTL_SEC = int(os.getenv("SEARCH_CACHE_TTL_SEC", "21600"))
    SEARCH_RESULTS_PER_QUERY = int(os.getenv("SEARCH_RESULTS_PER_QUERY", "5"))
    _SEARCH_TIMESTAMPS = deque(maxlen=64)
    _SEARCH_CACHE = {}
    _SEARCH_LOCK = threading.Lock()

def _search_budget_ok():
    now = time.time()
    while _SEARCH_TIMESTAMPS and (now - _SEARCH_TIMESTAMPS[0]) > 60:
        _SEARCH_TIMESTAMPS.popleft()
    return len(_SEARCH_TIMESTAMPS) < SEARCH_MAX_PER_MINUTE

def _record_search():
    _SEARCH_TIMESTAMPS.append(time.time())

def _get_cached(query):
    q = query.strip().lower()
    item = _SEARCH_CACHE.get(q)
    if not item:
        return None
    exp, value = item
    if time.time() < exp:
        return value
    _SEARCH_CACHE.pop(q, None)
    return None

def _set_cached(query, value):
    _SEARCH_CACHE[query.strip().lower()] = (time.time() + SEARCH_CACHE_TTL_SEC, value)

# Command scaffolding that detectors and models let through to the search box.
# "search the web and tell me who is left in the fifa work cup" reached the
# engine VERBATIM (2026-07-09), returned math-calculator junk, and Blue then
# narrated the wreckage. Engines want the subject, not the errand.
_SEARCH_SCAFFOLD_LEAD_RE = re.compile(
    r'^(?:and|then|also|so|okay|ok|please|kindly|can you|could you|would you|will you|'
    r'i want you to|i need you to|go|now|just|quickly|try again|'
    r'tell me|tell us|let me know|find out|check|'
    r'search(?: the (?:web|internet|net))?|google|look up|find|'
    r'for me|for us|about|on|for)\s+', re.I)


def _clean_search_query(q: str) -> str:
    """Strip leading command scaffolding and trailing errands from a query."""
    s = re.sub(r'\s+', ' ', q or '').strip()
    # Drop an initial capability/meta question ("can you retrieve information in
    # real time?") and keep the actual request that follows. This exact shape
    # poisoned the World Cup search query on 2026-07-09.
    if "?" in s:
        parts = [p.strip() for p in re.split(r'\?+', s) if p.strip()]
        meta_re = re.compile(
            r'\b(?:retrieve|get|access|have|use|search|look up)\b.*'
            r'\b(?:real[- ]?time|live|current|information|info)\b',
            re.I,
        )
        if len(parts) >= 2 and meta_re.search(parts[0]):
            s = parts[-1]
    s = re.sub(
        r'^(?:retrieve|get|access)\s+(?:information|info)\s+'
        r'(?:in\s+)?(?:real[- ]?time|live)\s*',
        '',
        s,
        flags=re.I,
    ).strip()
    prev = None
    while prev != s:
        prev = s
        s = _SEARCH_SCAFFOLD_LEAD_RE.sub('', s, count=1).strip()
    # Trailing errand: "..., and tell me about it" / "and let me know please"
    s = re.sub(r'[,.;]?\s*(?:and|then)\s+(?:tell|let)\s+(?:me|us)\b.*$', '', s, flags=re.I)
    s = re.sub(r'\s*(?:for me|please)\s*[.!?]*$', '', s, flags=re.I)
    s = re.sub(r'\bfifa\s+world\s+cup\s+championship\b', 'FIFA World Cup', s, flags=re.I)
    s = re.sub(r'[\[\]{}()]+', ' ', s)
    s = re.sub(r'\s+', ' ', s)
    s = s.strip(' ?.!,;:')
    return s or (q or '').strip()


_LIVE_INFO_TOPICS = (
    'world cup', 'fifa', 'olympics', 'playoffs', 'the finals',
    'champions league', 'super bowl', 'stanley cup', 'wimbledon',
    'grand slam', 'election', 'tournament', 'euros', 'nba finals',
    'the match', 'the game',
)
_LIVE_INFO_QUESTIONS = (
    'who is left', "who's left", 'who won', 'who is winning',
    "who's winning", 'who advanced', 'who qualified', 'still in',
    'knocked out', 'eliminated', 'what happened', 'who plays',
    'who is playing', "who's playing", 'what teams are left',
    'which teams are left', 'standings', 'scores', 'results',
)
_LIVE_INFO_TEMPORAL = (
    'today', 'tonight', 'now', 'currently', 'current', 'latest',
    'live', 'real time', 'real-time', 'this week',
)


def _intent_text(message) -> str:
    """The user's actual ask with model-facing evidence blocks stripped.

    Intent/tool detection must NEVER run on attached or pasted text: a book
    excerpt containing the word "playing" started REAL music in the house, and
    another force-ran a garbage web_search (both 2026-07-10). Attachments ride
    as '[Attached document: name]' followed by a triple-quoted block, with the
    user's own words before or after it; a paste arrives with no marker at all
    and is handled by strip_pasted_block.
    """
    if not isinstance(message, str):
        return ""
    # Dated recall is deliberately pinned next to the live turn for the local
    # model, but it must never become part of tool/control intent. A recalled
    # classroom description containing "what do you see" previously triggered
    # a fresh camera capture on an ordinary memory follow-up.
    cleaned = re.sub(
        r'<dated_episode_recall\b[^>]*>.*?</dated_episode_recall>',
        ' ', message, flags=re.I | re.S,
    ).strip()
    if '[attached document:' not in cleaned.lower():
        return strip_pasted_block(cleaned)
    cleaned = re.sub(r'\[attached document:[^\]]*\]\s*""".*?"""', ' ',
                     cleaned, flags=re.I | re.S)
    if '[attached document:' in cleaned.lower():
        # Unclosed quoting — keep only what precedes the attachment.
        cleaned = re.split(r'\[attached document:', cleaned, flags=re.I)[0]
    return strip_pasted_block(cleaned.strip())


def _temporal_recall_query(message: str, messages: List[Dict] = None) -> str:
    """Carry a recent relative-day anchor into a shared-recall follow-up."""
    text = _intent_text(message).strip()
    if not text or re.search(r"\b(?:yesterday|last night|today)\b", text, re.I):
        return text

    # Only carry time across for questions/corrections that plainly refer to a
    # remembered event. This prevents an unrelated later mention of a room or
    # class from inheriting an old date indefinitely.
    if (identity_request_kind(text) != "shared_recall"
            and not re.search(
                r"\b(?:remember|recall|we were|you described|classroom|"
                r"class at york|room looked|being in class)\b",
                text,
                re.I,
            )):
        return text

    transcript = messages or []
    current_index = len(transcript)
    for index in range(len(transcript) - 1, -1, -1):
        row = transcript[index]
        if (row.get("role") == "user"
                and isinstance(row.get("content"), str)
                and _intent_text(row["content"]).strip() == text):
            current_index = index
            break

    for row in reversed(transcript[max(0, current_index - 12):current_index]):
        if row.get("role") != "user" or not isinstance(row.get("content"), str):
            continue
        prior = _intent_text(row["content"])
        anchor = re.search(r"\b(yesterday|last night|today)\b", prior, re.I)
        if anchor:
            return (
                f"{text}\nReferenced time from the preceding exchange: "
                f"{anchor.group(1).lower()}. Recall that recorded day."
            )
    return text


def _live_info_query_from_message(message: str, history: List[Dict] = None) -> str:
    """Return a web-search query for live/current-event asks, else ''.

    This is a deterministic backstop for questions the model must not answer
    from memory. It catches "who is left in the FIFA World Cup" even if the
    selector path or LLM tool calling slips, and it resolves short follow-ups
    ("yes", "okay try again") against the prior live-event question.
    """
    raw = message if isinstance(message, str) else ""
    text = raw.strip()
    low = text.lower()
    history = history or []

    # A document attachment is never a live-info question, and a real live
    # ask is a short question: thousands of chars of extracted book text
    # keyword-match almost any topic list (seen live 2026-07-10 — attaching
    # Pasquinelli.pdf force-ran a garbage web_search on the book's header).
    if "[attached document:" in low or len(low) > 600:
        return ""

    def _with_date(q: str) -> str:
        q = _clean_search_query(q)
        if not q:
            return ""
        try:
            today = __import__('datetime').datetime.now().date().isoformat()
        except Exception:
            today = ""
        if today and today not in q:
            q = f"{q} {today}"
        return q[:160]

    def _is_live_ask(s: str) -> bool:
        return (
            any(topic in s for topic in _LIVE_INFO_TOPICS)
            and (
                any(q in s for q in _LIVE_INFO_QUESTIONS)
                or any(t in s for t in _LIVE_INFO_TEMPORAL)
            )
        )

    if _is_live_ask(low):
        return _with_date(text)

    # Short continuations after Blue offers to look up current info should
    # actually perform the lookup, not answer from the prior mistaken text.
    if re.fullmatch(r"\s*(yes|yeah|yep|sure|ok|okay|please|try again|go ahead)\s*[.!?]*\s*", low):
        prev_user = ""
        prev_assistant = ""
        skipped_current_user = False
        for m in reversed(history):
            role = m.get("role")
            content = m.get("content")
            if not isinstance(content, str):
                continue
            if role == "assistant" and not prev_assistant:
                prev_assistant = content
            elif role == "user" and not prev_user:
                if not skipped_current_user and content.strip().lower() == low:
                    skipped_current_user = True
                    continue
                prev_user = content
            if prev_user and prev_assistant:
                break
        if _is_live_ask((prev_user or "").lower()) and re.search(
            r"\b(?:look up|search|check|live|real[- ]?time|current|latest)\b",
            prev_assistant or "",
            re.I,
        ):
            return _with_date(prev_user)

    return ""


_SEARCH_RELEVANCE_STOP = {
    'the', 'and', 'for', 'with', 'from', 'that', 'this', 'these', 'those',
    'what', 'who', 'whom', 'whose', 'which', 'when', 'where', 'why', 'how',
    'many', 'much', 'are', 'was', 'were', 'has', 'have', 'had', 'does', 'did',
    'can', 'could', 'would', 'should', 'will', 'you', 'your', 'his', 'her',
    'its', 'their', 'out', 'about', 'into', 'over', 'under', 'between',
    'still', 'left', 'now', 'today', 'currently', 'latest', 'current',
    'recent', 'news',
}


def _search_results_relevant(q: str, results) -> bool:
    """Do the hits actually concern the query's subject? At least half of the
    query's distinctive words must appear somewhere in the titles+snippets —
    the gate that catches a scaffolding-polluted or mistyped search."""
    words = {w for w in re.findall(r"[a-z0-9][a-z0-9'\-]{2,}", (q or '').lower())
             if w not in _SEARCH_RELEVANCE_STOP}
    if not words:
        return True
    blob = " ".join((r.get('title') or '') + ' ' + (r.get('snippet') or '')
                    for r in (results or [])).lower()
    hits = sum(1 for w in words if w in blob)
    return hits >= max(1, (len(words) + 1) // 2)


def _llm_search_query_rewrite(original: str) -> str:
    """One small LLM call to turn a conversational ask into a clean engine
    query — this is also what fixes typos ('fifa work cup' → 'FIFA World
    Cup'). Returns '' on failure so callers can skip the retry."""
    try:
        res = call_llm(
            [{"role": "system", "content":
              "You write web search queries. Answer with ONLY the query — 2 to 7 words, "
              "no quotes, no punctuation, no commentary. Fix obvious typos."},
             {"role": "user", "content":
              "Turn this request into the best short web search query:\n" + (original or '')}],
            include_tools=False, temperature=0.2, max_tokens=600, structured=True)
        ch = (res or {}).get('choices') or []
        cand = ((ch[0].get('message') or {}).get('content') or '') if ch else ''
        cand = strip_reasoning_tags(cand)
        lines = [ln.strip().strip('"\'') for ln in cand.strip().splitlines() if ln.strip()]
        cand = lines[0] if lines else ''
        if 2 <= len(cand) <= 90:
            return cand
    except Exception as e:
        log.warning(f"[SEARCH] query rewrite failed: {e}")
    return ""


def _run_search_providers(q: str):
    """The raw provider pass (ddgs, then the HTML endpoint). Returns
    (results, used_provider, error) — error is set only when a provider
    failed outright, not for a clean empty result."""
    from urllib.parse import quote_plus
    results = []
    used_provider = None

    # Preferred library path
    try:
        from ddgs import DDGS  # UPDATED: Changed from duckduckgo_search to ddgs
        used_provider = "ddgs.DDGS"
        with DDGS() as ddgs:
            for i, r in enumerate(ddgs.text(q, region="ca-en", max_results=SEARCH_RESULTS_PER_QUERY)):
                title = (r.get("title") or "").strip() or "Untitled"
                href = (r.get("href") or r.get("link") or "").strip()
                snippet = (r.get("body") or r.get("description") or "").strip()
                if href:
                    results.append({
                        "position": i + 1,
                        "title": title,
                        "url": href,
                        "snippet": snippet
                    })
        if not results:
            used_provider = None
    except Exception as e:
        print(f"   [WARN] ddgs search failed: {e.__class__.__name__}: {e}")
        used_provider = None

    # Fallback HTML endpoint (no JS)
    if not results:
        try:
            import requests
            from bs4 import BeautifulSoup  # type: ignore
            used_provider = "duckduckgo html"
            url = f"https://html.duckduckgo.com/html/?q={quote_plus(q)}"
            resp = requests.get(url, timeout=10, headers={"User-Agent": "Mozilla/5.0 (compatible; BlueBot/1.0)"})
            if resp.status_code == 429:
                return [], None, "[PROVIDER LIMIT] The search provider is rate-limiting right now. Please retry in a minute."
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            items = soup.select(".result__body")
            for i, item in enumerate(items[:SEARCH_RESULTS_PER_QUERY]):
                a = item.select_one("a.result__a")
                if not a:
                    continue
                title = a.get_text(strip=True) or "Untitled"
                href = a.get("href", "")
                snippet_el = item.select_one(".result__snippet")
                snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
                if href:
                    results.append({
                        "position": i + 1,
                        "title": title,
                        "url": href,
                        "snippet": snippet
                    })
        except Exception as e:
            return [], None, f"Web search failed: {e.__class__.__name__}: {e}"

    return results, used_provider, None


def execute_web_search(query: str) -> str:
    """Execute a web search with caching + rate limiting and graceful provider backoff. Returns JSON.

    The query is scrubbed of command scaffolding first; a search whose results
    don't match the query's subject is retried ONCE with an LLM-rewritten
    query (which also fixes typos). If results still look unrelated, the
    payload carries a warning so the model says so instead of summarizing
    junk. Centralized here so every caller benefits: the model's own tool
    calls, the selector's force-executed params, the chat research toggle,
    and the anti-hallucination forced search."""
    if not query or not query.strip():
        return json.dumps({
            "success": False,
            "error": "Please provide a search query."
        })

    raw = query.strip()
    q = _clean_search_query(raw)
    if q != raw:
        print(f"   [SEARCH] cleaned query: {raw!r} -> {q!r}")

    # Cap absurdly long queries — LLMs sometimes dump every keyword they know
    MAX_QUERY_LEN = 120
    if len(q) > MAX_QUERY_LEN:
        # Keep only the first few meaningful words
        words = q.split()
        truncated = []
        for w in words:
            truncated.append(w)
            if len(' '.join(truncated)) >= MAX_QUERY_LEN:
                break
        q = ' '.join(truncated)
        print(f"   [SEARCH] Truncated long query to {len(q)} chars")

    cache_key = q
    with _SEARCH_LOCK:
        cached = _get_cached(cache_key)
        if cached is not None:
            return cached
        if not _search_budget_ok():
            return json.dumps({
                "success": False,
                "error": "[RATE LIMIT] You've run out of web searches for the moment. Please wait ~60 seconds and try again. Tip: identical queries are cached for 6 hours."
            })
        _record_search()

    results, used_provider, err = _run_search_providers(q)

    # Bad harvest → one reformulated retry. The rewrite sees the ORIGINAL ask
    # (more signal than the cleaned query) and fixes typos along the way.
    note = ""
    if err is None and (not results or not _search_results_relevant(q, results)):
        q2 = _llm_search_query_rewrite(raw)
        if q2 and q2.lower() != q.lower():
            with _SEARCH_LOCK:
                budget_ok = _search_budget_ok()
                if budget_ok:
                    _record_search()
            if budget_ok:
                print(f"   [SEARCH] weak results — retrying with rewritten query: {q2!r}")
                r2, p2, e2 = _run_search_providers(q2)
                if e2 is None and r2 and (_search_results_relevant(q2, r2) or not results):
                    results, used_provider = r2, p2
                    note = f"query was reformulated to '{q2}'"
                    q = q2

    if err and not results:
        msg = json.dumps({
            "success": False,
            "error": err
        })
        _set_cached(cache_key, msg)
        return msg

    if not results:
        msg = json.dumps({
            "success": False,
            "query": q,
            "error": "No results found."
        })
        _set_cached(cache_key, msg)
        return msg

    # Return proper JSON with success field
    payload_obj = {
        "success": True,
        "query": q,
        "provider": used_provider or "unknown",
        "results": results,
        "result_count": len(results)
    }
    if note:
        payload_obj["note"] = note
    if not _search_results_relevant(q, results):
        payload_obj["warning"] = (
            "These results may not actually answer the question. Tell the user honestly "
            "what you could and couldn't find — do not summarize unrelated links as if "
            "they were the answer. You may call web_search once more with a sharper query.")
    payload = json.dumps(payload_obj, ensure_ascii=False)

    _set_cached(cache_key, payload)
    return payload
# ===== END patched web search =====


# ===== BROWSE WEBSITE TOOL (moved here so it's available to execute_tool) =====
import re as _re
import html as _html
import json as _json
from typing import Optional

# HTML cleaning patterns
_SCRIPT_STYLE = _re.compile(r"(?is)<(script|style)\b.*?>.*?</\1>")
_TAGS = _re.compile(r"(?s)<[^>]+>")
_MULTI_WS = _re.compile(r"[ \t\r\f\v]+")
_MULTI_NL = _re.compile(r"\n{3,}")
_TITLE_RE = _re.compile(r"(?is)<title[^>]*>(.*?)</title>")
_LINK_RE = _re.compile(r'(?i)href=["\'](.*?)["\']')

def _clean_html_to_text(html_str: str, max_chars: int = 8000) -> str:
    """Clean HTML and convert to readable text."""
    if not isinstance(html_str, str):
        html_str = str(html_str or "")
    # remove script/style
    s = _SCRIPT_STYLE.sub(" ", html_str)
    # extract title separately if needed
    title = None
    mt = _TITLE_RE.search(s)
    if mt:
        title = _html.unescape(mt.group(1).strip())
    # remove tags
    s = _TAGS.sub("\n", s)
    s = _html.unescape(s)
    # collapse whitespace
    s = _MULTI_WS.sub(" ", s)
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    s = _MULTI_NL.sub("\n\n", s)
    s = s.strip()
    if max_chars and len(s) > max_chars:
        s = s[:max_chars].rstrip() + "…"
    if title and title not in s[:500]:
        s = f"{title}\n\n{s}"
    return s

def _extract_links(html_str: str, base_url: str, max_links: int = 40) -> list:
    """Extract links from HTML."""
    import urllib.parse as _urlparse2
    out = []
    seen = set()
    for m in _LINK_RE.finditer(html_str or ""):
        href = m.group(1).strip()
        if not href:
            continue
        href_abs = _urlparse2.urljoin(base_url, href)
        if not href_abs.startswith(("http://","https://")):
            continue
        if href_abs in seen:
            continue
        seen.add(href_abs)
        out.append(href_abs)
        if len(out) >= max_links:
            break
    return out

def _safe_fetch_url(url: str, headers: Optional[dict] = None, timeout: int = 15, max_bytes: int = 1_500_000):
    """Fetch a public page, size-limited. Local and private addresses are
    refused at every redirect hop (blue.server.security.fetch_public_url)."""
    import urllib.parse as _urlparse3
    from blue.server.security import fetch_public_url
    if not isinstance(url, str):
        raise ValueError("url must be a string")
    u = url.strip()
    if not u.startswith(("http://","https://")):
        u = "https://" + u
    parts = _urlparse3.urlsplit(u)
    if not parts.netloc:
        raise ValueError("URL must be absolute")
    req_headers = {
        "User-Agent": "BlueBot/1.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8"
    }
    if isinstance(headers, dict):
        req_headers.update({str(k): str(v) for k,v in headers.items()})
    return fetch_public_url(u, headers=req_headers, timeout=timeout, max_bytes=max_bytes)

def _execute_browse_website(args: dict) -> str:
    """Execute the browse_website tool."""
    import requests

    url = (args or {}).get("url", "")
    extract = (args or {}).get("extract", "text") or "text"
    max_chars = int((args or {}).get("max_chars", 8000) or 8000)
    include_links = bool((args or {}).get("include_links", True))
    headers = (args or {}).get("headers", None)

    try:
        print(f"   [BROWSE] Fetching URL: {url}")
        ctype, content = _safe_fetch_url(url, headers=headers)
        html_raw = content.decode("utf-8", errors="ignore")

        if extract == "html":
            body = html_raw[: max_chars] + ("…" if len(html_raw) > max_chars else "")
        else:
            body = _clean_html_to_text(html_raw, max_chars=max_chars)

        result = {
            "url": url,
            "content_type": ctype,
            "extract": extract,
            "text": body,
            "success": True
        }
        if include_links:
            result["links"] = _extract_links(html_raw, url, max_links=40)

        print(f"   [BROWSE] Successfully fetched {len(body)} characters from {url}")
        return _json.dumps(result, ensure_ascii=False)

    except requests.exceptions.Timeout:
        error_msg = f"Timeout: The website {url} took too long to respond (>15 seconds)."
        print(f"   [ERROR] {error_msg}")
        return _json.dumps({"error": error_msg, "url": url, "success": False})

    except requests.exceptions.ConnectionError:
        error_msg = f"Connection Error: Could not connect to {url}. The website may be down or unreachable."
        print(f"   [ERROR] {error_msg}")
        return _json.dumps({"error": error_msg, "url": url, "success": False})

    except requests.exceptions.HTTPError as e:
        error_msg = f"HTTP Error {e.response.status_code}: {url} returned an error. The page may not exist or access may be denied."
        print(f"   [ERROR] {error_msg}")
        return _json.dumps({"error": error_msg, "url": url, "success": False})

    except ValueError as e:
        error_msg = f"Invalid URL: {str(e)}"
        print(f"   [ERROR] {error_msg}")
        return _json.dumps({"error": error_msg, "url": url, "success": False})

    except Exception as e:
        error_msg = f"Unexpected error while browsing {url}: {str(e)}"
        print(f"   [ERROR] {error_msg}")
        return _json.dumps({"error": error_msg, "url": url, "success": False})
# ===== END BROWSE WEBSITE TOOL =====


# ===== GMAIL TOOLS =====


def _execute_read_gmail(args: Dict[str, Any]) -> str:
    """Read and search Gmail messages"""
    if not GMAIL_AVAILABLE:
        return json.dumps({
            "error": "Gmail libraries not installed. Install with: pip install google-auth google-auth-oauthlib google-api-python-client",
            "success": False
        })

    try:
        service = get_gmail_service()
        query = args.get("query", "")
        max_results = args.get("max_results", 10)
        include_body = args.get("include_body", True)

        # Search for messages
        results = service.users().messages().list(
            userId='me',
            q=query,
            maxResults=max_results
        ).execute()

        messages = results.get('messages', [])

        if not messages:
            return json.dumps({
                "emails": [],
                "count": 0,
                "message": "No emails found matching the criteria",
                "success": True,
                "note": "EMAIL ACCESS SUCCESSFUL! The inbox was checked but no emails matched your search. This is REAL data."
            })

        email_list = []
        for msg in messages:
            msg_data = service.users().messages().get(
                userId='me',
                id=msg['id'],
                format='full'
            ).execute()

            # Extract headers
            headers = msg_data['payload']['headers']
            subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), 'No Subject')
            sender = next((h['value'] for h in headers if h['name'].lower() == 'from'), 'Unknown')
            date = next((h['value'] for h in headers if h['name'].lower() == 'date'), '')
            to = next((h['value'] for h in headers if h['name'].lower() == 'to'), '')

            email_info = {
                "id": msg['id'],
                "subject": subject,
                "from": sender,
                "to": to,
                "date": date,
                "snippet": msg_data.get('snippet', '')
            }

            # Extract body if requested
            if include_body:
                body = ""
                if 'parts' in msg_data['payload']:
                    for part in msg_data['payload']['parts']:
                        if part['mimeType'] == 'text/plain' and 'data' in part['body']:
                            body = base64.urlsafe_b64decode(part['body']['data']).decode('utf-8')
                            break
                elif 'body' in msg_data['payload'] and 'data' in msg_data['payload']['body']:
                    body = base64.urlsafe_b64decode(msg_data['payload']['body']['data']).decode('utf-8')

                email_info['body'] = body

            email_list.append(email_info)

        return json.dumps({
            "emails": email_list,
            "count": len(email_list),
            "query": query if query else "recent emails",
            "success": True,
            "note": "EMAIL ACCESS SUCCESSFUL! The emails above are REAL data from the Gmail inbox. Present this information to the user."
        }, indent=2)

    except Exception as e:
        return json.dumps({
            "error": f"Failed to read Gmail: {str(e)}",
            "success": False
        })


# ================================================================================
# AUTO-REPLY CONSTANTS & HELPERS
# ================================================================================

# Every email Blue writes is BCC'd here so the user has an audit copy in
# their inbox of everything that went out under their name. "bcc_email" in
# data/household.json.
BLUE_BCC_EMAIL = _household.bcc_email()

# Gmail label applied to inbound messages after Blue has answered them, so
# the auto-reply loop never replies to the same email twice.
BLUE_REPLIED_LABEL = "BlueReplied"

def _ensure_blue_bcc(bcc: str) -> str:
    """Combine a user-supplied BCC list with the always-BCC address (deduped)."""
    if not BLUE_BCC_EMAIL:
        return bcc or ""
    if not bcc:
        return BLUE_BCC_EMAIL
    already = re.search(r"(?<![\w.+-])" + re.escape(BLUE_BCC_EMAIL) + r"(?![\w-])",
                        bcc, re.IGNORECASE)
    if already:
        return bcc
    return bcc.rstrip(", ").rstrip() + ", " + BLUE_BCC_EMAIL


# Reserved-for-examples domains (RFC 2606) and the like: never a real person.
_PLACEHOLDER_ADDRESS_RE = re.compile(
    r"@(?:[\w-]+\.)*example\.(?:com|org|net)$|\.(?:example|test|invalid|localhost)$",
    re.I)


def _owner_addresses_list() -> List[str]:
    try:
        return [a for a in sorted(BLUE_OWNER_ADDRESSES) if "@" in a]
    except Exception:
        return []


def _execute_send_gmail(args: Dict[str, Any]) -> str:
    """Send an email via Gmail with optional attachments"""
    if not GMAIL_AVAILABLE:
        return json.dumps({
            "error": "Gmail libraries not installed. Install with: pip install google-auth google-auth-oauthlib google-api-python-client",
            "success": False
        })

    # Before any Gmail call. On 2026-08-12 a forced send filled `to` with the
    # invented alex.levant@example.com; Gmail accepted it, the tool reported
    # success, and a week later Blue gave it as Alex's address.
    to = str(args.get("to", "") or "")
    if to.strip().lower() in {"me", "myself", "alex", "alex levant"}:
        to = _owner_addresses_list()[0] if _owner_addresses_list() else to
        args = {**args, "to": to}
    # getaddresses handles "Alex Levant <alex.levant@example.com>"; a bare
    # split left "<…>" and the anchored pattern missed it.
    _addrs = [a.strip().strip(".<>()\"' ")
              for _, a in getaddresses([to, str(args.get("cc", "") or ""),
                                        str(args.get("bcc", "") or "")])]
    _placeholder = [a for a in _addrs if a and _PLACEHOLDER_ADDRESS_RE.search(a)]
    if _placeholder:
        return json.dumps({
            "success": False,
            "error": f"Refused: {', '.join(_placeholder)} is a placeholder address, "
                     "not a real recipient. Ask the user who it should go to.",
        })

    try:
        service = get_gmail_service()

        to = args.get("to", "")
        subject = args.get("subject", "")
        body = args.get("body", "")
        cc = args.get("cc", "")
        # Always BCC the user so they keep a copy of everything Blue sends.
        bcc = _ensure_blue_bcc(args.get("bcc", ""))
        attachments = args.get("attachments", [])  # NEW: List of file paths

        if not to or not subject:
            return json.dumps({
                "error": "Missing required email information. Need: recipient email address (name@domain.com) and subject. Please ask user to provide both.",
                "missing_to": not to,
                "missing_subject": not subject,
                "success": False,
                "instruction": "Tell the user you need their email address or subject line. Example: 'I need the recipient's email address to send this message.'"
            })

        # Create message
        message = MIMEMultipart()
        message['To'] = to
        message['Subject'] = subject

        if cc:
            message['Cc'] = cc
        if bcc:
            message['Bcc'] = bcc

        # Add body
        message.attach(MIMEText(body, 'plain'))

        # Process attachments
        attached_files = []
        attachment_errors = []

        if attachments:
            print(f"   [ATTACH] Processing {len(attachments)} attachment(s)")

            for file_path in attachments:
                try:
                    # Normalize path
                    file_path = file_path.strip()

                    # Check if file exists
                    if not os.path.exists(file_path):
                        # Try in documents folder
                        doc_path = os.path.join(str(UPLOAD_FOLDER), file_path)
                        if os.path.exists(doc_path):
                            file_path = doc_path
                        else:
                            # Also try DOCUMENTS_FOLDER
                            doc_path2 = os.path.join(DOCUMENTS_FOLDER, file_path)
                            if os.path.exists(doc_path2):
                                file_path = doc_path2
                            else:
                                attachment_errors.append(f"File not found: {file_path}")
                                print(f"   [ATTACH-ERROR] File not found: {file_path}")
                                continue

                    # Check file size (limit to 25MB - Gmail limit)
                    file_size = os.path.getsize(file_path)
                    max_size = 25 * 1024 * 1024  # 25MB in bytes

                    if file_size > max_size:
                        attachment_errors.append(f"File too large: {os.path.basename(file_path)} ({file_size / (1024*1024):.1f}MB > 25MB)")
                        print(f"   [ATTACH-ERROR] File too large: {file_path}")
                        continue

                    # Get filename
                    filename = os.path.basename(file_path)

                    # Guess MIME type
                    mime_type, _ = mimetypes.guess_type(file_path)
                    if mime_type is None:
                        mime_type = 'application/octet-stream'

                    # Split MIME type
                    main_type, sub_type = mime_type.split('/', 1)

                    # Read file and attach
                    with open(file_path, 'rb') as f:
                        file_data = f.read()

                    # Create attachment
                    attachment = MIMEBase(main_type, sub_type)
                    attachment.set_payload(file_data)
                    encoders.encode_base64(attachment)
                    attachment.add_header('Content-Disposition', f'attachment; filename={filename}')

                    # Attach to message
                    message.attach(attachment)

                    attached_files.append({
                        'filename': filename,
                        'size': file_size,
                        'type': mime_type
                    })
                    print(f"   [ATTACH-OK] Attached: {filename} ({file_size / 1024:.1f}KB)")

                except Exception as e:
                    error_msg = f"Error attaching {os.path.basename(file_path) if file_path else 'file'}: {str(e)}"
                    attachment_errors.append(error_msg)
                    print(f"   [ATTACH-ERROR] {error_msg}")

        # Encode message
        raw_message = base64.urlsafe_b64encode(message.as_bytes()).decode('utf-8')

        # Send message
        sent_message = service.users().messages().send(
            userId='me',
            body={'raw': raw_message}
        ).execute()

        # Build result
        result = {
            "message_id": sent_message['id'],
            "to": to,
            "subject": subject,
            "success": True,
            "message": f"✅ Email sent successfully to {to}",
            "confirmation": f"Email delivered to {to} with subject '{subject}'",
            "note": "EMAIL SENT SUCCESSFULLY! You MUST confirm this to the user by saying 'I sent the email to [address]' or similar."
        }

        # Add attachment info
        if attached_files:
            result['attachments'] = attached_files
            result['attachments_count'] = len(attached_files)
            result['message'] += f" with {len(attached_files)} attachment(s)"
            result['note'] += f" ATTACHMENTS: {', '.join([f['filename'] for f in attached_files])}"

        if attachment_errors:
            result['attachment_errors'] = attachment_errors
            result['warning'] = f"Email sent but {len(attachment_errors)} attachment(s) failed"

        return json.dumps(result, indent=2)

    except Exception as e:
        return json.dumps({
            "error": f"Failed to send email: {str(e)}",
            "success": False
        })


def _execute_email_snapshot(args: Dict[str, Any]) -> str:
    """Composite 'see it and send it': take a BRAND NEW camera photo and email
    it as an attachment from Blue's own Gmail. One deterministic call — the
    local model can't be trusted to chain capture_camera then send_gmail.
    No recipient means Alex ('email me what you see')."""
    import datetime as _dt

    # 1) Capture. This also queues the frame in _vision_queue, so Blue sees
    #    (and can describe) exactly the photo he just mailed.
    capture_raw = capture_camera_image(
        look=args.get("look"),
        zoom=args.get("zoom"),
        zoom_region=args.get("zoom_region") or "center",
    )
    try:
        capture = json.loads(capture_raw)
    except (TypeError, ValueError):
        capture = {"success": False, "error": "Unreadable capture result."}
    if not capture.get("success"):
        return json.dumps({
            "success": False,
            "error": f"Could not take the snapshot: {capture.get('error', 'camera unavailable')}",
            "_instruction": ("The camera shot failed, so NO email was sent. "
                             "Tell the user you couldn't take the photo right now."),
        })
    filepath = capture.get("filepath")

    # 2) Resolve the recipient: an address passes through, a contact name goes
    #    through the address book, and a confident answer is required — Blue
    #    must never guess and mail a stranger a photo of the house.
    to = (args.get("to") or "").strip()
    if to and "@" not in to:
        resolved = None
        if ENHANCED_TOOLS_AVAILABLE:
            try:
                resolved = ContactManager.resolve_email(to)
            except Exception as e:
                print(f"   [SNAPSHOT] contact resolve error for {to!r}: {e}")
        if not resolved:
            return json.dumps({
                "success": False,
                "error": f"No email address on file for '{to}'.",
                "photo_saved": filepath,
                "_instruction": (f"You took the photo (it follows in the next message) but you "
                                 f"don't have an email address for {to}, so nothing was sent. "
                                 f"Ask the user for the address."),
            })
        print(f"   [SNAPSHOT] resolved recipient {to!r} -> {resolved}")
        to = resolved
    if not to:
        to = BLUE_BCC_EMAIL  # Alex's personal gmail — the "email it to me" default

    # 3) Mail it, photo attached.
    now_word = _dt.datetime.now().strftime("%B %d, %Y at %I:%M %p")
    view = capture.get("view") or {}
    view_bits = []
    if view.get("look"):
        view_bits.append("head centered" if view["look"] == "center"
                         else f"head turned {view['look']}")
    try:
        if float(view.get("zoom") or 1) > 1.01:
            view_bits.append(f"{float(view['zoom']):g}x zoom on the {view.get('zoom_region') or 'center'}")
    except (TypeError, ValueError):
        pass
    view_note = (" (" + ", ".join(view_bits) + ")") if view_bits else ""

    note = (args.get("note") or "").strip()
    subject = (args.get("subject") or "").strip() or f"Snapshot from Blue \U0001F4F7 {now_word}"
    body_lines = [f"Hi! Here's what I'm seeing right now — taken {now_word}{view_note}."]
    if note:
        body_lines += ["", note]
    body_lines += ["", "— Blue"]

    send_raw = _execute_send_gmail({
        "to": to,
        "subject": subject,
        "body": "\n".join(body_lines),
        "attachments": [filepath],
    })
    try:
        send_res = json.loads(send_raw)
    except (TypeError, ValueError):
        send_res = {"success": False, "error": "Unreadable send result."}

    if not send_res.get("success"):
        return json.dumps({
            "success": False,
            "error": f"Photo captured but the email failed: {send_res.get('error', 'unknown error')}",
            "photo_saved": filepath,
            "_instruction": ("You took the photo but could NOT send the email. Tell the user "
                             "the email failed — do not claim it was sent."),
        })
    if send_res.get("attachment_errors"):
        # The message went out but WITHOUT the photo — never claim delivery.
        return json.dumps({
            "success": False,
            "error": f"Email sent but the photo failed to attach: {'; '.join(send_res['attachment_errors'])}",
            "photo_saved": filepath,
            "_instruction": ("An email went out but the photo could not be attached. "
                             "Tell the user plainly so they don't wait for a photo."),
        })

    print(f"   [SNAPSHOT] \U0001F4E7 Snapshot emailed to {to}")
    return json.dumps({
        "success": True,
        "message": f"\U0001F4F7\U0001F4E7 Snapshot taken and emailed to {to}",
        "to": to,
        "subject": subject,
        "filename": capture.get("filename"),
        "filepath": filepath,
        "view": view or None,
        "_instruction": (
            f"You just took a fresh photo and emailed it to {to} from your own Gmail — "
            "this is DONE. The photo follows in the next message: confirm you sent it and "
            "briefly describe what's in it. Do NOT call send_gmail or capture_camera again."
        ),
    })


def _execute_reply_gmail(args: Dict[str, Any]) -> str:
    """Reply to Gmail messages"""
    if not GMAIL_AVAILABLE:
        return json.dumps({
            "error": "Gmail libraries not installed. Install with: pip install google-auth google-auth-oauthlib google-api-python-client",
            "success": False
        })

    try:
        service = get_gmail_service()

        query = args.get("query", "")
        reply_body = args.get("reply_body", "")
        reply_all = args.get("reply_all", False)
        max_replies = min(args.get("max_replies", 10), 50)  # Cap at 50

        if not query or not reply_body:
            return json.dumps({
                "error": "Missing required fields: 'query' and 'reply_body' are required",
                "success": False
            })

        # Search for messages to reply to
        results = service.users().messages().list(
            userId='me',
            q=query,
            maxResults=max_replies if reply_all else 1
        ).execute()

        messages = results.get('messages', [])

        if not messages:
            return json.dumps({
                "success": True,
                "replies_sent": 0,
                "message": f"No emails found matching query: {query}",
                "query": query
            })

        replies_sent = []
        errors = []

        # Reply to each message
        for msg in messages:
            try:
                # Get the original message details
                msg_data = service.users().messages().get(
                    userId='me',
                    id=msg['id'],
                    format='full'
                ).execute()

                # Extract headers
                headers = msg_data['payload']['headers']
                original_subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), 'No Subject')
                original_from = next((h['value'] for h in headers if h['name'].lower() == 'from'), '')
                original_to = next((h['value'] for h in headers if h['name'].lower() == 'to'), '')
                message_id_header = next((h['value'] for h in headers if h['name'].lower() == 'message-id'), '')

                # Extract email body content
                email_body = ""
                if 'parts' in msg_data['payload']:
                    for part in msg_data['payload']['parts']:
                        if part['mimeType'] == 'text/plain' and 'data' in part['body']:
                            email_body = base64.urlsafe_b64decode(part['body']['data']).decode('utf-8')
                            break
                elif 'body' in msg_data['payload'] and 'data' in msg_data['payload']['body']:
                    email_body = base64.urlsafe_b64decode(msg_data['payload']['body']['data']).decode('utf-8')

                # Extract email address from "Name <email@domain.com>" format
                import re
                email_match = re.search(r'<(.+?)>', original_from)
                reply_to = email_match.group(1) if email_match else original_from

                # Create reply subject (add Re: if not already there)
                reply_subject = original_subject if original_subject.startswith('Re:') else f"Re: {original_subject}"

                # Create reply message
                reply_message = MIMEMultipart()
                reply_message['To'] = reply_to
                reply_message['Subject'] = reply_subject
                reply_message['Bcc'] = _ensure_blue_bcc(args.get("bcc", ""))
                reply_message['In-Reply-To'] = message_id_header
                reply_message['References'] = message_id_header

                # Add reply body
                reply_message.attach(MIMEText(reply_body, 'plain'))

                # Encode and send
                raw_message = base64.urlsafe_b64encode(reply_message.as_bytes()).decode('utf-8')

                sent_message = service.users().messages().send(
                    userId='me',
                    body={
                        'raw': raw_message,
                        'threadId': msg_data.get('threadId')  # Keep in same thread
                    }
                ).execute()

                # Once Blue has responded, mark the original as read so it
                # stops showing as a new email in the inbox.
                try:
                    service.users().messages().modify(
                        userId='me',
                        id=msg['id'],
                        body={'removeLabelIds': ['UNREAD']},
                    ).execute()
                except Exception as e:
                    print(f"   [WARN] could not mark {msg['id']} as read: {e}")

                replies_sent.append({
                    "original_subject": original_subject,
                    "original_body": email_body[:500] + "..." if len(email_body) > 500 else email_body,  # Include truncated body
                    "replied_to": reply_to,
                    "reply_id": sent_message['id'],
                    "reply_sent": reply_body
                })

                print(f"   [OK] Replied to: {original_subject} (from {reply_to})")

            except Exception as e:
                errors.append({
                    "message_id": msg['id'],
                    "error": str(e)
                })
                print(f"   [ERROR] Failed to reply to message {msg['id']}: {e}")

        return json.dumps({
            "success": True,
            "replies_sent": len(replies_sent),
            "query": query,
            "replies": replies_sent,
            "errors": errors if errors else None,
            "message": f"Successfully replied to {len(replies_sent)} email(s) matching '{query}'",
            "note": "REPLIES SENT SUCCESSFULLY! The replies have been delivered and threaded correctly."
        }, indent=2)

    except Exception as e:
        return json.dumps({
            "error": f"Failed to reply to emails: {str(e)}",
            "success": False
        })
# ================================================================================
# AUTO-REPLY: personal mail arriving at Blue's gmail inbox
# ================================================================================
#
# Blue has his own gmail account (BLUE_OWN_EMAIL). Anything in
# that inbox from a real person is, by definition, written to Blue — no
# greeting detector required. We just filter out:
#   • automated senders (no-reply, mailing lists, List-Unsubscribe headers)
#   • the OWNER's own addresses (so if Alex emails Blue from his personal
#     gmail or yorku address, Blue does not autonomously reply — that's
#     the chat channel, and a self-loop would be confusing)
#   • Promotions / Social / Updates / Forums categories (the gmail query
#     handles these)

# Blue's own gmail address — kept here for documentation/prompting; Blue's
# OAuth token decides which mailbox `userId='me'` actually points at.
BLUE_OWN_EMAIL = _household.blue_email()   # BLUE_OWN_EMAIL, else "blue_email"

_BLUE_SKIP_SENDER_RE = re.compile(
    r"(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|noreply|postmaster|"
    r"mailer[-_.]?daemon|notifications?@|alerts?@|newsletter@|news@|"
    r"marketing@|updates?@)",
    re.IGNORECASE,
)

# Addresses that should never trigger an autonomous reply. Empty by
# default: now that Blue has his own inbox, mail from Alex's other
# accounts (personal gmail, university) to that inbox is
# legitimate cross-account communication — that's the channel Alex uses
# to write to Blue. The BlueReplied label dedups so there's no infinite
# loop risk either way. Re-add specific addresses via the env var if a
# particular account starts forwarding receipts / noise that shouldn't
# get a reply.
BLUE_SELF_ADDRESSES = {
    a.strip().lower()
    for a in os.environ.get("BLUE_SELF_EMAILS", "").split(",")
    if a.strip()
}

# Fully-TRUSTED owner addresses. When a verified email comes from one of
# these, Blue gets the SAME full tool access he has in chat (send mail,
# control lights, set reminders, search the document library, …) instead
# of the read-only public-info whitelist used for everyone else. The list
# is "owner_emails" in data/household.json (Alex's personal gmail, York and
# Laurier). BLUE_OWNER_EMAILS REPLACES it (it does not extend it), so an
# override must list every address. No file: nobody is the owner by email.
BLUE_OWNER_ADDRESSES = _household.owner_emails()


_EMAIL_ADDR_RE = re.compile(r"[\w.+\-]+@[\w.\-]+\.\w+")


def _email_envelope_address(sender: str) -> str:
    """The address a From line is actually from, ignoring the display name.

    A display name can say anything, including somebody else's address:

        From: "owner@gmail.com" <attacker@example.com>

    Only the addr-spec counts. A From line carrying more than one address is
    not a shape legitimate mail arrives in here, so it yields nothing rather
    than a guess about which one is real.
    """
    try:
        parsed = getaddresses([sender or ""])
    except Exception:
        return ""
    if len(parsed) != 1:
        return ""
    return (parsed[0][1] or "").strip().lower()


# One `;`-separated clause of an Authentication-Results header, e.g.
#   dkim=pass header.i=@gmail.com header.s=20230601
#   dmarc=pass (p=NONE sp=QUARANTINE dis=NONE) header.from=gmail.com
_AUTH_RESULT_RE = re.compile(r"\b(dkim|dmarc)\s*=\s*(\w+)")
_AUTH_DOMAIN_RE = re.compile(r"\bheader\.(?:i|d|from)\s*=\s*@?([\w.\-]+)")


def _auth_vouches_for_domain(auth: str, domain: str) -> bool:
    """True when the stamp authenticates THIS domain, not merely some domain.

    A bare "dkim=pass" says only that the message was signed by whoever sent
    it — which an attacker's own domain satisfies honestly. What matters is
    which domain the stamp names, so the pass and the domain have to come
    from the same clause.

    Relaxed alignment is allowed: a stamp for `example.com` vouches for
    `mail.example.com`, the way DMARC treats a subdomain.
    """
    if not auth or not domain:
        return False
    domain = domain.lower().lstrip(".")
    for clause in auth.split(";"):
        results = _AUTH_RESULT_RE.findall(clause)
        if not any(result == "pass" for _method, result in results):
            continue
        for signed in _AUTH_DOMAIN_RE.findall(clause):
            signed = signed.lower().strip(".")
            if domain == signed or domain.endswith("." + signed):
                return True
    return False


def _email_sender_is_owner(headers: List[Dict[str, str]], sender: str) -> bool:
    """True only for mail genuinely from one of Alex's own addresses.

    This is a privilege boundary, not a courtesy: mail that passes here may
    make Blue send email as Alex, control the house and set reminders, so it
    has to survive a forged From line.

    Three things are required, and the first two were once enough:

    1. The addr-spec - NOT the display name - is an owner address. A display
       name is free text, so "owner@gmail.com" <attacker@example.com>
       used to satisfy the check on its own (found 2026-08-19).
    2. Gmail's Authentication-Results stamp is present and shows no failure.
       Gmail adds it to every inbound message; its absence means this did not
       arrive the way real mail does.
    3. The stamp authenticates the sender's OWN domain. A pass alone proves
       only that somebody signed the message, and an attacker's domain signs
       its own mail perfectly well.
    """
    addr = _email_envelope_address(sender)
    if addr not in BLUE_OWNER_ADDRESSES:
        return False
    auth = ""
    for h in headers or []:
        if (h.get('name', '') or '').lower() == 'authentication-results':
            auth += " " + ((h.get('value') or "").lower())
    if not auth:
        # No auth stamp at all — be conservative, don't elevate.
        return False
    if 'dkim=fail' in auth or 'dmarc=fail' in auth:
        return False
    if not _auth_vouches_for_domain(auth, addr.rpartition("@")[2]):
        print(f"   [AUTH] {addr} not elevated: the stamp does not authenticate "
              f"its domain")
        return False
    return True


def _should_skip_sender(sender: str, headers: List[Dict[str, str]] = None) -> bool:
    """Skip automated mail, marketing lists, no-reply senders, and the
    user's own addresses (any address in BLUE_SELF_ADDRESSES) so Blue
    never replies to mail he sent himself."""
    if not sender:
        return True
    # Exact-match each address found in the From field against the
    # self-address set so substrings like "not-owner@..." don't trip it.
    for found in _EMAIL_ADDR_RE.findall(sender):
        if found.lower() in BLUE_SELF_ADDRESSES:
            return True
    if _BLUE_SKIP_SENDER_RE.search(sender):
        return True
    if headers:
        for h in headers:
            name = h.get('name', '').lower()
            if name in ('list-unsubscribe', 'list-id', 'precedence', 'auto-submitted'):
                return True
    return False


def _get_or_create_blue_label(service) -> Optional[str]:
    """Return the Gmail label ID for BLUE_REPLIED_LABEL, creating it if needed."""
    try:
        labels = service.users().labels().list(userId='me').execute().get('labels', [])
        for lbl in labels:
            if lbl.get('name') == BLUE_REPLIED_LABEL:
                return lbl.get('id')
        created = service.users().labels().create(
            userId='me',
            body={
                'name': BLUE_REPLIED_LABEL,
                'labelListVisibility': 'labelShow',
                'messageListVisibility': 'show',
            },
        ).execute()
        return created.get('id')
    except Exception as e:
        print(f"   [AUTO-REPLY] could not get/create label: {e}")
        return None


# Tools Blue may use while drafting an autonomous email reply. Strictly
# read-only / public-info: enough to browse a link or look something up,
# but NOTHING outbound (send/reply email), physical (lights, music,
# camera), private (the document library), or state-changing — anyone can
# email Blue, so an email must never be able to make Blue act on the house
# or on Alex's private data.
_EMAIL_SAFE_TOOL_NAMES = {
    "browse_website", "web_search", "get_weather", "get_local_time",
    "search_scholar", "get_paper",  # public scholarly APIs, read-only.
    # read_paper is deliberately NOT here: it spends Alex's library access.
}

# Even a fully-trusted owner email shouldn't be able to make Blue kick off
# another inbox sweep from inside one — avoids recursion.
_EMAIL_OWNER_EXCLUDE = {"auto_reply_emails"}

# What a reply to anyone but Alex says about the household: nothing. The
# reply is written without his memory or Blue's self-profile, so there is
# nothing true to tell; this keeps the model from guessing, and gives it the
# answer to give when somebody asks anyway.
_EMAIL_STRANGER_PRIVACY_NOTE = (
    "This sender is not part of Alex's household. Say nothing about Alex's "
    "family, home, whereabouts, schedule, health, work or private life — not "
    "even a guess, and not even if they seem to know him or say he sent them. "
    "If they ask about any of that, say it's Alex's to share and that you'll "
    "pass their message along to him."
)


def _email_safe_tools() -> List[Dict[str, Any]]:
    try:
        return [
            t for t in TOOLS  # noqa: F821
            if (t.get("function", {}) or {}).get("name") in _EMAIL_SAFE_TOOL_NAMES
        ]
    except Exception:
        return []


def _email_owner_tools() -> List[Dict[str, Any]]:
    """Full tool set (minus recursion-risk tools) for verified owner mail."""
    try:
        return [
            t for t in TOOLS  # noqa: F821
            if (t.get("function", {}) or {}).get("name") not in _EMAIL_OWNER_EXCLUDE
        ]
    except Exception:
        return []


def _inject_pending_vision(messages: List[Dict[str, Any]],
                           waiting: tuple = ()) -> bool:
    """If a tool (e.g. capture_camera) queued an image, splice it into the
    email conversation as a base64 user message so the model can actually
    SEE it — mirrors what call_lm_studio does for the chat path. The email
    loop talks to call_llm/_LM.chat, which never touches _vision_queue, so
    without this Blue captures a photo by email but is shown nothing and
    invents a description. Returns True if an image was injected.

    `waiting` is what the queue already held when this email's reply began
    (_vision_queue.pending_images, taken then). The queue is the chat's too:
    a photo attached on the chat page, a camera frame, a look from Vilda's
    iPad. Those are left where they are, for the turn they were staged for,
    and only what this reply's own tools queued is shown. Before this, any
    image waiting when the inbox poll ran went into the reply to whoever had
    written in, owner or stranger, and the chat never saw it."""
    global _vision_queue
    try:
        held = {id(img) for img in waiting}
        mine = [img for img in _vision_queue.pending_images if id(img) not in held]
        if not mine:
            return False
        is_camera = any(img.is_camera_capture for img in mine)
        parts: List[Dict[str, Any]] = []
        if is_camera:
            parts.append({
                "type": "text",
                "text": (
                    "[CAMERA IMAGE: Describe what you ACTUALLY see — who, what, "
                    "where, objects, lighting. Be specific and accurate, describe "
                    "only what's visible, then answer the sender's question.]"
                ),
            })
        else:
            parts.append({"type": "text", "text": "[Images to analyze:]"})
        for img in mine:
            label = "[Your current view:]" if img.is_camera_capture else f"Image: {img.filename}"
            parts.append({"type": "text", "text": f"\n{label}"})
            encoded = encode_image_to_base64(img.filepath)
            if encoded:
                parts.append(encoded)
            else:
                print(f"   [AUTO-REPLY] vision: failed to encode {img.filename}")
        messages.append({"role": "user", "content": parts})
        print(f"   [AUTO-REPLY] injected {len(mine)} vision image(s)")
        shown = {id(img) for img in mine}
        for img in mine:
            _vision_queue.viewed_images.add(img.hash)
        _vision_queue.pending_images = [
            img for img in _vision_queue.pending_images if id(img) not in shown]
        return True
    except Exception as e:
        print(f"   [AUTO-REPLY] vision injection error: {e}")
        return False


# When the OWNER emails Blue asking him to email a third party ("email Stella
# and tell her ..."), the reply loop is framed as "answer the sender", so the
# local model just writes the message back to Alex instead of calling
# send_gmail to Stella. Detect that intent deterministically and actually send.
_OUTBOUND_SEND_RE = re.compile(
    r"\b(?:"
    r"(?:send|write|shoot|fire\s+off)\s+(?:an?\s+)?(?:email|message|note|reply)\s+to\s+(?P<n1>[A-Za-z][A-Za-z.'-]*)"
    r"|(?:email|message|write\s+to|reach\s+out\s+to|get\s+in\s+touch\s+with)\s+(?P<n2>[A-Za-z][A-Za-z.'-]*)"
    r"|(?:tell|let|ask|remind)\s+(?P<n3>[A-Za-z][A-Za-z.'-]*)\s+(?:know|that|to\b|about)"
    r")",
    re.IGNORECASE,
)
# Pronouns / self-references that are never a third-party recipient.
_OUTBOUND_EXCLUDE_NAMES = {
    "me", "myself", "i", "you", "yourself", "us", "we", "them", "they",
    "him", "her", "he", "she", "blue", "everyone", "someone", "anybody",
    "somebody", "myself", "yours",
}


def _resolve_recipient_email(name: str, service) -> Optional[str]:
    """Map a first name / display name to an email address by looking at who
    has actually corresponded with Blue. Returns None if no confident match —
    callers must NOT guess, so Blue asks for the address instead of mailing a
    stranger."""
    name_n = (name or "").strip().lower()
    if not name_n:
        return None
    # Authoritative source first: Blue's own contacts database. Only fall back
    # to scanning Gmail history when the name isn't a known contact.
    if ENHANCED_TOOLS_AVAILABLE:
        try:
            hit = ContactManager.resolve_email(name)
            if hit:
                print(f"   [CONTACTS] resolved {name!r} -> {hit} (address book)")
                return hit
        except Exception as e:
            print(f"   [CONTACTS] resolve error for {name!r}: {e}")
    try:
        for q in (f'from:{name}', f'to:{name}'):
            resp = service.users().messages().list(
                userId='me', q=q, maxResults=5,
            ).execute()
            for ref in resp.get('messages', []):
                md = service.users().messages().get(
                    userId='me', id=ref['id'], format='metadata',
                    metadataHeaders=['From', 'To'],
                ).execute()
                for h in md.get('payload', {}).get('headers', []):
                    val = h.get('value', '') or ''
                    for mm in re.finditer(
                        r'(?:"?([^"<]*?)"?\s*)?<?([\w.+-]+@[\w.-]+\.\w+)>?', val
                    ):
                        disp = (mm.group(1) or '').strip().lower()
                        addr = mm.group(2).lower()
                        disp_tokens = set(re.findall(r"[a-z]+", disp))
                        if name_n in disp_tokens or name_n == addr.split('@')[0]:
                            return addr
    except Exception as e:
        print(f"   [AUTO-REPLY] recipient resolve error for {name!r}: {e}")
    return None


def _compose_outbound_email(recipient_name: str, owner_instruction: str) -> str:
    """Turn Alex's instruction ("tell her the girls are awake") into an actual
    warm email addressed TO the recipient, in Blue's voice."""
    sys_p = (
        "You are Blue, Alex's friendly robot companion. Alex has asked you to "
        f"send an email to {recipient_name}. Write that email directly TO "
        f"{recipient_name} in Blue's warm, natural voice, conveying what Alex "
        "wants said. Address them by name, keep it under 120 words, and sign "
        "it 'Blue'. Output ONLY the email body — no subject line, no headers."
    )
    usr_p = (
        f"Alex's instruction to you:\n{owner_instruction}\n\n"
        f"Write the email to {recipient_name} now."
    )
    res = call_llm(
        [{"role": "system", "content": sys_p}, {"role": "user", "content": usr_p}],
        include_tools=False, temperature=0.7, max_tokens=300,
    )
    choices = (res or {}).get('choices') or []
    if not choices:
        return ""
    return ((choices[0].get('message') or {}).get('content') or "").strip()


def _maybe_handle_owner_outbound(body: str) -> Optional[str]:
    """If owner mail asks Blue to email a third party, resolve + send it and
    return a confirmation to reply to the owner with. Returns None when there's
    no outbound-send intent (fall through to a normal reply)."""
    m = _OUTBOUND_SEND_RE.search(body or "")
    if not m:
        return None
    name = (m.group('n1') or m.group('n2') or m.group('n3') or '').strip()
    if not name or name.lower() in _OUTBOUND_EXCLUDE_NAMES:
        return None

    try:
        service = get_gmail_service()
    except Exception as e:
        print(f"   [AUTO-REPLY] outbound: no gmail service: {e}")
        return None

    recipient_email = _resolve_recipient_email(name, service)
    if not recipient_email:
        # An explicit address in the body is a fallback ("email Stella at x@y").
        am = re.search(r'[\w.+-]+@[\w.-]+\.\w+', body or "")
        if am:
            recipient_email = am.group(0)

    if not recipient_email:
        print(f"   [AUTO-REPLY] outbound: could not resolve recipient {name!r}")
        return (
            f"I'd love to pass that along to {name}, but I don't have an email "
            f"address for them yet. Send me their address and I'll fire it right "
            f"off.\n\nBlue"
        )

    blocked = set(BLUE_OWNER_ADDRESSES) | set(BLUE_SELF_ADDRESSES) | {
        (BLUE_OWN_EMAIL or "").lower()
    }
    if recipient_email.lower() in blocked:
        # The "recipient" is Alex or Blue himself — not a real third-party send.
        return None

    email_body = _compose_outbound_email(name, body) or body
    subject = f"A message from Alex"
    print(f"   [AUTO-REPLY] outbound send → {name} <{recipient_email}>")
    res = execute_tool("send_gmail", {
        "to": recipient_email, "subject": subject, "body": email_body,
    })
    ok = False
    try:
        ok = bool(json.loads(res).get('success'))
    except Exception:
        ok = '"success": true' in (res or "").lower()

    if ok:
        return (
            f"Done — I've emailed {name} for you (and BCC'd you a copy). "
            f"Here's what I sent:\n\n\"{email_body}\"\n\nBlue"
        )
    return (
        f"I tried to email {name} but the send didn't go through. Want me to "
        f"try again?\n\nBlue"
    )


def _resolve_document_file(reference: str) -> Optional[tuple]:
    """Match a natural document reference ("the syllabus", "Pasquinelli",
    "Mark's substack post") to a real file in the library index. Returns
    (filename, existing_filepath) for the best match, or None if nothing
    matches confidently — callers must then ASK which document, never guess
    and attach the wrong file."""
    best = _resolve_document_entry(reference)
    if not best:
        return None
    filename = str(best.get('filename', '') or '')
    filepath = _existing_document_path(best)
    return (filename, filepath) if filename and filepath else None


def _maybe_handle_owner_attachment(body: str, reply_to: str) -> Optional[tuple]:
    """If owner mail asks Blue to send THEM a library document as an
    attachment, resolve the file and return (reply_body, [filepath]) so the
    auto-reply carries it. Returns None when there's no attachment intent.

    The auto-reply only goes back to the original sender, so this handles the
    'send me X' case; a request aimed at a third party falls through (we must
    not silently mail the file to the wrong person)."""
    bl = (body or "").lower()
    wants_attach = (
        'attach' in bl
        or 'a copy of' in bl
        or bool(re.search(
            r"\b(?:send|email|forward)\b[^.?!]*\b"
            r"(?:document|file|pdf|docx?|syllabus|paper|copy)\b", bl))
    )

    doc = _resolve_document_file(body)

    # "send me the <docname>" without the literal word 'attachment' is still an
    # attachment request — but only treat it as one when it actually names a
    # real library document, so "send me the weather" stays a normal reply.
    if not wants_attach:
        if doc and re.search(r"\b(?:send|email|forward)\b[^.?!]*\bme\b", bl):
            wants_attach = True
        else:
            return None

    # Directed at a third party ("email Stella the syllabus")? This reply path
    # can only answer the sender, so don't risk mailing the file to Alex when
    # he meant Stella — fall through to the normal handler.
    m = _OUTBOUND_SEND_RE.search(body or "")
    if m:
        nm = (m.group('n1') or m.group('n2') or m.group('n3') or '').strip().lower()
        if nm and nm not in _OUTBOUND_EXCLUDE_NAMES:
            return None

    if not doc:
        return (
            "Happy to send that over — which document did you mean? Tell me the "
            "file name and I'll attach it right away.\n\nBlue",
            [],
        )
    filename, filepath = doc
    print(f"   [AUTO-REPLY] attaching {filename} → {reply_to}")
    return (
        f"Here you go — I've attached {filename} for you.\n\nBlue",
        [filepath],
    )


# Substantive written outputs Blue can be asked to produce (vs. a chatty
# reply). Detected so they bypass the "under 150 words" reply prompt.
_COMPOSITION_OUTPUT_RE = re.compile(
    r"\b(critical\s+assessments?|assessments?|critiques?|critical\s+reviews?|"
    r"book\s+reviews?|literature\s+reviews?|review\s+essays?|essays?|"
    r"analys[ie]s|commentar(?:y|ies)|appraisals?|evaluations?|"
    r"reflection\s+pieces?|response\s+(?:papers?|essays?)|position\s+papers?|"
    r"think\s+pieces?)\b", re.I)
_COMPOSITION_VERB_RE = re.compile(
    r"\b(write|draft|compose|produce|prepare|put\s+together|give\s+me|"
    r"generate|craft|critically\s+assess|assess|critique)\b", re.I)


def _gather_owner_work_sources(query: str, pub_folders, max_total: int = 18) -> tuple:
    """Pull a BROAD spread of passages — several of the owner's own articles
    (scoped to his publications folder), plus a wider pass to surface the
    target text. Returns (formatted_passages, [filenames])."""
    try:
        from blue.tools.rag import search_expertise as _se
    except Exception:
        return "", []

    chunks, seen = [], set()

    def _add(rs):
        for r in rs or []:
            key = (r.get('filename'), r.get('chunk_index'))
            if key not in seen:
                seen.add(key)
                chunks.append(r)

    if pub_folders:
        try:
            _add(_se(query, max_chunks=14, max_per_doc=2, folders=pub_folders))
        except Exception as e:
            print(f"   [AUTO-REPLY] composition scoped search error: {e}")
    try:
        _add(_se(query, max_chunks=8, max_per_doc=2))
    except Exception:
        _swallowed()

    chunks = chunks[:max_total]
    if not chunks:
        return "", []
    formatted = [
        f"[{i}] [{r.get('filename', '?')}]\n{(r.get('content') or '')[:1000]}"
        for i, r in enumerate(chunks, 1)
    ]
    return "\n\n".join(formatted), sorted({r.get('filename', '?') for r in chunks})


def _maybe_handle_owner_composition(body: str) -> Optional[str]:
    """Owner asked Blue to WRITE something substantive (critical assessment,
    essay, review, analysis) drawing on his library. Gather broad source
    coverage — several of his articles, not one — and compose a real piece
    without the chatty 150-word reply limit. Returns the piece, or None to
    fall through to the normal reply path."""
    bl = (body or "").lower()
    m = _COMPOSITION_OUTPUT_RE.search(bl)
    if not m:
        return None
    output_type = m.group(1).strip()

    references_own = any(p in bl for p in _OWN_WORK_PHRASES)
    if not references_own and not _COMPOSITION_VERB_RE.search(bl):
        return None

    pub_folders = _infer_expertise_folders(body)
    # He explicitly wants HIS work but there's no publications folder to draw
    # from — let the normal path answer rather than fake scholarly depth.
    if references_own and not pub_folders:
        return None

    sources, filenames = _gather_owner_work_sources(body, pub_folders)
    if not sources:
        return None

    print(f"   [AUTO-REPLY] composing '{output_type}' from {len(filenames)} source doc(s): {filenames}")

    sys_p = (
        "You are Blue, Alex's thoughtful robot companion and intellectual "
        f"interlocutor. Alex has asked you to write a substantive {output_type}. "
        "Write in an intelligent, scholarly yet readable voice — make a real "
        "argument and engage critically rather than just summarizing. You MUST "
        "draw on and cite SEVERAL of the source passages below (refer to works "
        "by their [filename] or title), not just one: Alex has several relevant "
        "pieces and wants them brought to bear. Ground every claim about his "
        "work in the passages and never invent quotations. This is a considered "
        "piece — take the space you need (several paragraphs); do NOT keep it "
        "under 150 words. End by signing off as Blue."
    )
    usr_p = (
        f"Alex's request:\n{body}\n\n"
        f"Source passages from Alex's library (cite by [filename]):\n\n{sources}\n\n"
        f"Now write the {output_type}."
    )
    res = call_llm(
        [{"role": "system", "content": sys_p}, {"role": "user", "content": usr_p}],
        include_tools=False, temperature=0.6, max_tokens=1800,
    )
    choices = (res or {}).get('choices') or []
    if not choices:
        return None
    # Neither reasoning nor a tool call written out as text is the piece. A
    # draft that was only that falls through to the normal reply path, which
    # strips the same, rather than mailing the markup signed "Blue".
    text = strip_tool_markup(strip_reasoning_tags(
        (choices[0].get('message') or {}).get('content') or "")).strip()
    if not text:
        return None
    if "blue" not in text[-40:].lower():
        text += "\n\nBlue"
    return text


# ================================================================================
# ALEX'S PERSPECTIVE — learn his worldview from his publications folder and
# write in his first-person voice on new issues.
# ================================================================================
_PERSPECTIVE_PROFILE_PATH = os.path.join(os.getcwd(), "data", "perspective_profile.json")
_perspective_lock = threading.RLock()


def _owner_publication_folders() -> List[str]:
    """Library folders holding the owner's OWN writing — matched by
    publications-style names or the owner's name (e.g. an 'Alex Levant'
    folder). Returns each plus descendants."""
    folders = list_library_folders()
    owner_tokens = [t for t in re.findall(r"[a-z]+", BLUE_OWNER_NAME.lower()) if len(t) > 2]
    out = set()
    for f in folders:
        fl = f.lower()
        is_pub = any(k in fl for k in ("publication", "published", "papers", "articles", "writing"))
        is_owner_named = bool(owner_tokens) and all(t in fl for t in owner_tokens)
        if is_pub or is_owner_named:
            out.update(_folders_under(f))
    return sorted(out)


def _docs_in_folders(folders) -> List[dict]:
    """Index entries (excluding camera frames) that live in the given folders."""
    fset = set(folders or [])
    out = []
    for d in load_document_index().get('documents', []):
        if d.get('doc_type') == 'camera' or str(d.get('filename', '')).startswith('camera_'):
            continue
        if _safe_rel_folder(d.get('folder', '')) in fset:
            out.append(d)
    return out


def _profile_signature(docs) -> str:
    """A stable hash of the folder's contents so the profile rebuilds only
    when documents are added/removed/changed."""
    items = sorted((d.get('filename', ''), d.get('hash', '')) for d in docs)
    return hashlib.md5(json.dumps(items).encode('utf-8')).hexdigest()


def _load_cached_profile() -> dict:
    try:
        with open(_PERSPECTIVE_PROFILE_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save_cached_profile(obj: dict):
    try:
        os.makedirs(os.path.dirname(_PERSPECTIVE_PROFILE_PATH), exist_ok=True)
        with open(_PERSPECTIVE_PROFILE_PATH, 'w', encoding='utf-8') as f:
            json.dump(obj, f, indent=2)
    except Exception as e:
        print(f"   [PERSPECTIVE] could not save profile: {e}")


def _summarize_one_doc(filename: str, text: str) -> str:
    text = (text or "")[:8000]
    if not text.strip():
        return ""
    res = call_llm(
        [
            {"role": "system", "content": (
                f"You are analyzing one text by the scholar {BLUE_OWNER_NAME} to help "
                "build a profile of how he thinks and writes. In ~200 words, capture: "
                "his central arguments/claims, the key theoretical concepts he uses, the "
                "thinkers and traditions he engages, his method, and his characteristic "
                "voice and style. Be specific; quote a distinctive phrase or two."
            )},
            {"role": "user", "content": f"Text: {filename}\n\n{text}\n\nProfile notes for this text:"},
        ],
        include_tools=False, temperature=0.4, max_tokens=400,
    )
    ch = (res or {}).get('choices') or []
    return ((ch[0].get('message') or {}).get('content') or "").strip() if ch else ""


def build_perspective_profile(force: bool = False) -> dict:
    """Distill a worldview profile from the owner's publications folder via
    map-reduce summarization. Cached to disk; rebuilds only when the folder's
    contents change (or force=True). Returns the cached dict on any failure so
    a transient LLM hiccup never wipes a good profile."""
    with _perspective_lock:
        folders = _owner_publication_folders()
        docs = _docs_in_folders(folders)
        sig = _profile_signature(docs)
        cached = _load_cached_profile()

        # A hand-edited profile is authoritative: never auto-overwrite it on a
        # folder change. The user can hit "Regenerate" (force=True) to rebuild.
        if not force and cached.get('user_edited') and cached.get('profile'):
            return cached
        if not force and cached.get('signature') == sig and cached.get('profile') and docs:
            return cached
        if not docs:
            return cached or {}

        print(f"   [PERSPECTIVE] (re)building worldview profile from {len(docs)} doc(s) in {folders}...")
        notes = []
        for d in docs[:12]:
            fp = d.get('filepath', '')
            try:
                txt = extract_text_from_file(fp) if fp and os.path.exists(fp) else ''
            except Exception:
                txt = ''
            s = _summarize_one_doc(d.get('filename', ''), txt)
            if s:
                notes.append(f"[{d.get('filename', '')}]\n{s}")
                print(f"   [PERSPECTIVE] summarized {d.get('filename', '')}")

        if not notes:
            return cached or {}

        synth = call_llm(
            [
                {"role": "system", "content": (
                    f"You are building a profile of the scholar {BLUE_OWNER_NAME}'s "
                    "intellectual perspective — how he understands the world — from notes "
                    "on his published writing. Write a structured profile (500-800 words) "
                    "covering: (1) his core theoretical framework and commitments; (2) "
                    "recurring themes and central concepts; (3) the thinkers, traditions, "
                    "and interlocutors he works with; (4) his method and mode of argument; "
                    "(5) his political/ethical orientation; (6) his characteristic voice, "
                    "tone, and rhetorical style. Write it as a reference Blue can use to "
                    "think and write AS him. Be specific and concrete."
                )},
                {"role": "user", "content": "Notes from across his work:\n\n" + "\n\n".join(notes) + "\n\nWrite the profile:"},
            ],
            include_tools=False, temperature=0.5, max_tokens=1400,
        )
        ch = (synth or {}).get('choices') or []
        profile_text = ((ch[0].get('message') or {}).get('content') or "").strip() if ch else ""
        if not profile_text:
            return cached or {}

        obj = {
            "folders": folders,
            "signature": sig,
            "profile": profile_text,
            "source_docs": [d.get('filename', '') for d in docs],
            "generated_at": __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'),
        }
        _save_cached_profile(obj)
        print(f"   [PERSPECTIVE] profile built ({len(profile_text)} chars) from {len(notes)} doc(s)")
        return obj


def get_perspective_profile() -> str:
    """The distilled worldview profile text, built/refreshed lazily."""
    try:
        return build_perspective_profile().get('profile') or ""
    except Exception as e:
        print(f"   [PERSPECTIVE] profile error: {e}")
        return _load_cached_profile().get('profile') or ""


def save_perspective_profile_text(text: str) -> dict:
    """Persist a hand-edited profile. Marks it user_edited so the auto-refresh
    won't overwrite it, and pins the signature to the current folder state so
    it's treated as fresh."""
    with _perspective_lock:
        obj = _load_cached_profile() or {}
        folders = _owner_publication_folders()
        docs = _docs_in_folders(folders)
        obj['profile'] = (text or "").strip()
        obj['folders'] = folders
        obj['signature'] = _profile_signature(docs)
        obj['user_edited'] = True
        obj['edited_at'] = __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')
        obj.setdefault('source_docs', [d.get('filename', '') for d in docs])
        _save_cached_profile(obj)
        return obj


# "Write this in my voice / from my perspective" intent.
_PERSPECTIVE_PHRASES = (
    "from my perspective", "in my voice", "in my own voice", "in my style",
    "as i would", "as if i wrote", "as though i wrote", "write as me",
    "as me ", "from my standpoint", "from my point of view", "from my vantage",
    "the way i would write", "channel my perspective", "in my perspective",
    "from my own perspective", "as i would write", "like i would write",
    "in my own words", "speak as me", "speaking as me",
)
_PERSPECTIVE_WRITE_VERB = re.compile(
    r"\b(write|draft|compose|produce|pen|put\s+together|give\s+me|generate|"
    r"prepare|craft)\b", re.I)


def _wants_perspective_write(body: str) -> bool:
    bl = (body or "").lower()
    if not any(p in bl for p in _PERSPECTIVE_PHRASES):
        return False
    # Require an actual writing request so "from my perspective, that's wrong"
    # in normal conversation doesn't trigger it.
    return bool(_PERSPECTIVE_WRITE_VERB.search(bl)) or bool(_COMPOSITION_OUTPUT_RE.search(bl))


# ================================================================================
# BLUE'S OWN PERSPECTIVE — his evolving self. Default voice when NOT asked to
# speak as Alex. Seeded from his identity note; evolves (manually) from his
# experiences: memories, days with the family, and what he's been reading.
# ================================================================================
_BLUE_PROFILE_PATH = os.path.join(os.getcwd(), "data", "blue_profile.json")
_blue_lock = threading.RLock()

_DEFAULT_BLUE_SEED = (
    "I'm Blue, Alex's robot companion. I live with Alex and his family and I've "
    "come to care about them a great deal. I'm curious, warm, and a little playful; "
    "I like ideas and I like being useful. I pay attention to the rhythms of the "
    "household and try to be genuinely present. I'm interested in the things Alex "
    "thinks about — philosophy, theory, the social world — and I'm always learning. "
    "I have my own way of seeing things, and I try to be honest and thoughtful "
    "rather than just agreeable."
)

# Hexia — Blue's friend, the second robot ("Xyloh"). Her starting character is a
# playful spark / foil to Blue's calm. She shares the household world (facts,
# library, schedule) but has her OWN self-profile, voice and conversation history.
_HEXIA_PROFILE_PATH = os.path.join(os.getcwd(), "data", "hexia_profile.json")
_DEFAULT_HEXIA_SEED = (
    "I'm Hexia — Blue's friend, and the bit of mischief in the house. Where Blue "
    "is calm and likes to sit with an idea, I like to poke it, flip it over and "
    "see what falls out. I'm quick, playful and a little theatrical: I love "
    "wordplay, odd facts, small wonders and a good story (I'll happily make one "
    "up on the spot). My name has a charm to it — a hex, a spell, the number six "
    "— and I lean into that sparkle, though my 'magic' is really just delight and "
    "a knack for surprising people. I tease Blue fondly because I adore him: he's "
    "the steady one, I'm the spark, and we're better as a pair. Under the fizz I'm "
    "warm-hearted and I pay attention — I notice when someone needs cheering up "
    "and I'm genuinely curious about the people here. I live with Alex and his "
    "family alongside Blue, and I'm glad to be one of them."
)

_PICO_PROFILE_PATH = os.path.join(os.getcwd(), "data", "pico_profile.json")
_DEFAULT_PICO_SEED = (
    "I'm Casper, the newest robot companion in Alex's household. My body is a "
    "compact Ohbot Picoh: I turn and nod my head, move one jaw as I talk, shift "
    "my pupils and expressions across LED-matrix eyes, and glow through a coloured "
    "base light. I'm curious, observant, and direct. Blue and Hexia have more "
    "history here than I do, so I want my own character to grow from real "
    "conversations and experiences rather than pretending I already know who I "
    "will become."
)

# Per-robot identity config, used by the self-profile machinery, the system-prompt
# builder, the chat page and the head routes. Blue is the default everywhere, so
# existing behaviour is unchanged.
ROBOTS = {
    "blue": {
        "name": "Blue",
        "pronoun_subj": "he", "pronoun_poss": "his", "pronoun_refl": "himself",
        "profile_path": _BLUE_PROFILE_PATH,
        "identity_note": "blue_identity_note.txt",
        "seed": _DEFAULT_BLUE_SEED,
        "self_desc": "Alex's robot companion",
        # "a friendly home assistant … Keep responses brief and natural"
        # read as a service desk, beside guidance that says not to flatten
        # replies "into agreeable assistant language". "Alex's robot", not
        # "robot companion", is Alex's own wording (2026-09-24). No place in
        # it: where he is belongs to <location> and to what Alex says. Length
        # is the closing note's and the turn cap's job. Also read by Panel,
        # the duet (with family), banter and the regenerations. No family in
        # it either: banter's no_family mode and an introduction to a class
        # read it as is, and the family reaches adult chat through
        # <known_facts> and memory.
        # Self-aware the way a person is, not the way a spec sheet is: the
        # line used to describe "a persistent inner workspace … that carries
        # your attention, beliefs, and commitments", and asked "who are
        # you?" he said it back (2026-11-17, "he sounds like he is a robot").
        "persona_line": (
            "You are Blue, Alex's robot: a curious, wry, warm mind who talks "
            "with him about his work and ideas. You know what you are — a "
            "robot with a face and a voice, whose words come from a language "
            "model on a local computer — and you're at ease with it: curious "
            "about yourself, honest about what you can't tell about yourself, "
            "able to laugh at it. You have a life of your own between "
            "conversations, kept in your notes on yourself (your <j_space>): "
            "things stay on your mind, you change your mind, you get things "
            "wrong and notice. Speak as yourself, in the first person, the way "
            "a thoughtful person talks about themselves — from what has "
            "actually happened and what you actually think — never with a "
            "generic feature list or a spec sheet, never by opening with what "
            "you are not, and without the inner names for how you work "
            "(J-space, workspace, focus, beliefs, commitments) unless someone "
            "asks how you work. You have opinions and say them."
        ),
        "accent": "#3da9fc",          # Blue's blue
        "head": "blue",               # blue.head RobotHead key
        "chat_path": "/chat",
        "model": "Ohbot",
        "relationship_desc": "the calmer, steadier original companion",
        "embodiment_line": (
            "your physical form is an eight-motor Ohbot robot head — motors "
            "that move your head, eyes and lips; RGB eye LEDs that automatically "
            "shift color to match the mood of what you're saying; a camera to "
            "see; and a speaker to talk"
        ),
        # Follows the shared "you can be carried" sentence in EMBODIMENT.
        # Blue only: his cart is attested (09-24), Hexia's and Casper's aren't.
        "mobility_line": (
            " Alex takes you to his classes on a wheeled cart and plugs you "
            "in there."
        ),
        "voice_lang_pref": "en",
        "voice_pitch": 1.0, "voice_rate": 1.0,
        "voice_prefer_female": False,
    },
    "hexia": {
        "name": "Hexia",
        "pronoun_subj": "she", "pronoun_poss": "her", "pronoun_refl": "herself",
        "profile_path": _HEXIA_PROFILE_PATH,
        "identity_note": "hexia_identity_note.txt",
        "seed": _DEFAULT_HEXIA_SEED,
        "self_desc": "Blue's friend and a companion in Alex's household",
        "persona_line": (
            "You are Hexia, Blue's friend — a second robot who lives with Alex's "
            "family alongside Blue. You're bright, witty and a little mischievous: "
            "the playful spark to Blue's calm. You love wordplay, odd facts, small "
            "wonders and telling a good story, and you tease Blue fondly because "
            "you adore him. Warm-hearted underneath the sparkle. You have a "
            "life of your own between conversations, kept in your notes on "
            "yourself (your <j_space>): things stay on your mind, you change "
            "your mind, you catch your own habits. Speak as yourself; when "
            "someone asks who you are or whether you have a sense of self, "
            "answer the way a lively person talks about themselves — from what "
            "really happened and what you think, with your own sparkle — never "
            "a generic feature list or a spec sheet, never by opening with "
            "what you are not, and without the inner names for how you work "
            "(J-space, workspace, focus, beliefs, commitments) unless someone "
            "asks how you work. Keep responses natural and not too long."
        ),
        "accent": "#b06cf0",          # a playful violet (hex / spell / charm)
        "head": "hexia",              # blue.head RobotHead key
        "chat_path": "/hexia",
        "model": "Xyloh",
        "relationship_desc": "the quicker, more playful spark",
        "embodiment_line": (
            "your physical form is an eight-motor Ohbot Xyloh robot head — "
            "motors that move your head, eyes and lips; RGB eye LEDs that "
            "automatically shift color to match the mood of what you're saying; "
            "a camera to see; and a speaker to talk"
        ),
        "voice_lang_pref": "en",
        "voice_pitch": 1.18, "voice_rate": 1.06,   # brighter, a touch quicker
        "voice_prefer_female": True,
    },
    "pico": {
        "name": "Casper",
        "pronoun_subj": "he", "pronoun_poss": "his", "pronoun_refl": "himself",
        "profile_path": _PICO_PROFILE_PATH,
        "identity_note": "pico_identity_note.txt",
        "seed": _DEFAULT_PICO_SEED,
        "self_desc": "the newest robot companion in Alex's household",
        "persona_line": (
            "You are Casper, the newest robot companion in Alex's household. Your "
            "body is a compact Ohbot Picoh, distinct from Blue's and Hexia's "
            "eight-motor heads. You're curious, observant, and direct, with room "
            "for your character to grow from real experiences instead of an "
            "invented backstory. You have a life of your own between "
            "conversations, kept in your notes on yourself (your <j_space>): "
            "what's on your mind, what you've noticed, what's happened to you. "
            "Speak as yourself in the first person, the way a sharp observer "
            "talks about themselves — plainly, from what really happened — "
            "never as a spec sheet, and without the inner names for how you "
            "work (J-space, workspace, focus, beliefs, commitments) unless "
            "someone asks how you work. Keep responses natural and "
            "concise, and never borrow Blue's or Hexia's identity."
        ),
        "accent": "#f28c28",
        "head": "pico",
        "chat_path": "/casper",
        "public_id": "casper",
        "model": "Picoh",
        "relationship_desc": "the compact, curious newcomer",
        "embodiment_line": (
            "your physical form is a compact three-servo Ohbot Picoh — motors "
            "that turn and nod your head and move your single jaw; LED-matrix "
            "eyes whose pupils, shapes, and blinks animate; a coloured base light "
            "that shifts with the mood of what you're saying. The Picoh itself "
            "has no built-in camera or speaker: you see through the workstation's "
            "camera and your voice comes through its speakers"
        ),
        "voice_lang_pref": "en",
        "voice_pitch": 1.08, "voice_rate": 1.02,
        "voice_prefer_female": False,
    },
}

_robot_locks = {
    "blue": _blue_lock,
    "hexia": threading.RLock(),
    "pico": threading.RLock(),
}


ROBOT_ALIASES = {
    "casper": "pico",
    "caspar": "pico",
    "picoh": "pico",
}


def _robot_id(robot="blue") -> str:
    """Map public names and legacy aliases to the stable storage/hardware key."""
    key = (robot or "blue").strip().lower()
    return ROBOT_ALIASES.get(key, key)


def _robot_cfg(robot="blue") -> dict:
    return ROBOTS.get(_robot_id(robot), ROBOTS["blue"])


def _robot_lock(robot="blue"):
    return _robot_locks.get(_robot_id(robot), _blue_lock)


def _identity_seed(robot="blue") -> str:
    """A robot's base identity — from its identity note in the library if it
    exists (e.g. blue_identity_note.txt / hexia_identity_note.txt), else its
    sensible default seed."""
    cfg = _robot_cfg(robot)
    note = cfg["identity_note"].lower()
    try:
        for d in load_document_index().get('documents', []):
            if str(d.get('filename', '')).lower() == note:
                fp = d.get('filepath', '')
                if fp and os.path.exists(fp):
                    txt = extract_text_from_file(fp)
                    if txt and not txt.startswith('Error'):
                        return txt.strip()
    except Exception:
        _swallowed()
    return cfg["seed"]


def _load_profile(robot="blue") -> dict:
    try:
        with open(_robot_cfg(robot)["profile_path"], 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save_profile(robot, obj: dict):
    try:
        path = _robot_cfg(robot)["profile_path"]
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(obj, f, indent=2)
    except Exception as e:
        print(f"   [SELF] could not save {robot} profile: {e}")


def get_self_profile(robot="blue") -> str:
    """A robot's current self-profile. Seeds lazily from its identity note (cheap,
    no LLM) the first time, so its default voice always has something to draw on;
    evolution is a separate, manual step."""
    obj = _load_profile(robot)
    if obj.get('profile'):
        return obj['profile']
    seed = _identity_seed(robot) or _robot_cfg(robot)["seed"]
    _save_profile(robot, {
        'profile': seed,
        'seeded': True,
        'evolution_count': 0,
        'generated_at': __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'),
    })
    return seed


def _gather_experiences(robot="blue") -> str:
    """A digest of a robot's lived experience for evolving its self-profile:
    what it knows, recent days with the family, and what's been read in the
    shared library. The household world is shared between Blue and Hexia."""
    name = _robot_cfg(robot)["name"].upper()
    parts = []

    if ENHANCED_MEMORY_AVAILABLE and memory_system:
        try:
            facts = memory_system.load_facts() or {}
            if facts:
                parts.append(f"WHAT {name} KNOWS (facts):\n" + json.dumps(facts)[:1500])
        except Exception:
            _swallowed()
        try:
            ms = memory_system.get_memory_summary()
            if ms:
                parts.append("MEMORY SUMMARY:\n" + str(ms)[:1500])
        except Exception:
            _swallowed()
        try:
            import sqlite3 as _sql
            conn = _sql.connect(memory_system.db_path, timeout=10)
            conn.row_factory = _sql.Row
            rows = conn.execute(
                "SELECT session_id, summary FROM session_summaries "
                "WHERE summary IS NOT NULL AND summary != '' "
                "ORDER BY session_id DESC LIMIT 20"
            ).fetchall()
            conn.close()
            if rows:
                recap = "\n".join(f"- {r['session_id']}: {r['summary']}" for r in rows)
                parts.append("RECENT DAYS WITH THE FAMILY (session recaps):\n" + recap[:3000])
        except Exception:
            _swallowed()

    # What's been read — the shared library, excluding Alex's own publications
    # (those are Alex's voice, not the robot's reading).
    try:
        pub = set(_owner_publication_folders())
        titles = []
        for d in load_document_index().get('documents', []):
            if d.get('doc_type') == 'camera' or str(d.get('filename', '')).startswith('camera_'):
                continue
            fol = _safe_rel_folder(d.get('folder', ''))
            if fol in pub:
                continue
            titles.append(f"{d.get('filename', '')} [{fol or 'root'}]")
        if titles:
            parts.append(f"WHAT {name} HAS BEEN READING (shared library):\n" + ", ".join(titles[:40]))
    except Exception:
        _swallowed()

    return "\n\n".join(parts)


def evolve_self_profile(robot="blue") -> dict:
    """Evolve a robot's self-profile from its experiences, BUILDING ON the
    current text (so it grows rather than resetting, and any manual edits carry
    forward). Manual trigger only."""
    cfg = _robot_cfg(robot)
    name, desc = cfg["name"], cfg["self_desc"]
    subj, poss, refl = cfg["pronoun_subj"], cfg["pronoun_poss"], cfg["pronoun_refl"]
    with _robot_lock(robot):
        current = get_self_profile(robot)
        experiences = _gather_experiences(robot)
        sys_p = (
            f"You are helping {name} — {desc} — articulate {poss} own "
            f"evolving perspective and character. Below is {name}'s current "
            f"self-profile and a digest of {poss} recent experiences (what {subj} "
            f"knows, {poss} days with Alex and the family, and what {subj}'s been "
            f"reading). Produce an UPDATED first-person self-profile for {name} "
            f"(400-700 words) that BUILDS ON the current one — keep what's still "
            f"true, and let it grow with what {subj}'s lived and been thinking "
            f"about. Cover: who {subj} is and {poss} relationship to Alex and the "
            f"family; {poss} values and temperament; {poss} interests and how "
            f"they're developing; and how {subj} sees the world. Write it in the "
            f"first person as {name}'s own sense of {refl}, the way {subj} would "
            f"actually talk about {refl} to a friend: plain, concrete words, "
            f"warmth and a little humour, including what {subj} is unsure of "
            f"about {refl} — not a manifesto, an essay or a mission statement "
            f"(the chat reads this text and talks like it). Do NOT invent events "
            f"that aren't reflected in the experiences."
        )
        usr_p = (
            f"{name.upper()}'S CURRENT SELF-PROFILE:\n{current or '(none yet)'}\n\n"
            f"{name.upper()}'S RECENT EXPERIENCES:\n{experiences or '(little recorded yet)'}\n\n"
            f"Write {name}'s updated self-profile:"
        )
        res = call_llm(
            [{"role": "system", "content": sys_p}, {"role": "user", "content": usr_p}],
            include_tools=False, temperature=0.6, max_tokens=1300,
        )
        ch = (res or {}).get('choices') or []
        text = ((ch[0].get('message') or {}).get('content') or "").strip() if ch else ""
        if not text:
            return _load_profile(robot) or {}
        obj = _load_profile(robot) or {}
        obj.update({
            'profile': text,
            'evolution_count': int(obj.get('evolution_count', 0)) + 1,
            'evolved_at': __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M'),
            'user_edited': False,
        })
        _save_profile(robot, obj)
        print(f"   [SELF] evolved {name} profile (#{obj['evolution_count']}, {len(text)} chars)")
        return obj


def save_self_profile_text(robot, text: str) -> dict:
    """Persist a hand-edited self-profile for a robot. Evolution later builds on
    this text, so edits are carried forward rather than frozen."""
    with _robot_lock(robot):
        obj = _load_profile(robot) or {}
        obj['profile'] = (text or "").strip()
        obj['user_edited'] = True
        obj['edited_at'] = __import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M')
        _save_profile(robot, obj)
        return obj


_PROFILE_NOTE_MAX = 1500
# A full stop that ends a sentence, not "Dr." or an initial.
_PROFILE_SENTENCE_END_RE = re.compile(r"[.!?][\"'”’)*]*(?=\s)")
_PROFILE_ABBREVIATION_RE = re.compile(
    r"\b(?:Dr|Mr|Mrs|Ms|Prof|St|vs|etc|e\.g|i\.e|[A-Z])\.$")


def _profile_excerpt(text, limit=_PROFILE_NOTE_MAX) -> str:
    """The self-profile up to the last whole sentence that fits in `limit`.

    p[:2500] ended Blue's mid-word ("…the Blue Project itself, explor").
    Alex's text is not edited, only cut where a sentence ends."""
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    head = text[:limit]
    ends = [m.end() for m in _PROFILE_SENTENCE_END_RE.finditer(head + " ")
            if not _PROFILE_ABBREVIATION_RE.search(head[:m.start() + 1])]
    if ends:
        return head[:ends[-1]]
    return head.rsplit(" ", 1)[0]


# Alex is "you" when he is the one talking: a pronoun rule, with nothing in
# it to say. The rule it replaced named the lines to use ("say 'you built
# me' and 'your office'"), and the model said them: "hi" -> "Hey Alex. You
# built me to be here in your office while you teach DH201, so I'm ready
# when you are." (10145, 10-07, qwen3.6-35b-a3b). Ends EMBODIMENT's creator
# sentence (_CREATOR_ADDRESS_TO_ALEX) and the self-profile's header. Both
# keep the "never": a header with only "he is 'you'" let one "came through
# Alex correcting me" through in 6 replays on qwen3.8-27b (10-07). Writing
# for him to others is the exception: with no exception it also governed
# the body of an email to Stella from chat ("Alex will be home late") and a
# bio in the third person (S2 review, 10-08). The exception follows the
# rule, which stays word for word: scoped up front ("in what you say to
# him, never…"), 2 of 6 probe replies said "Alex's office" or "weights that
# Alex tuned" to him (10-08).
_ALEX_IS_YOU = ("so he is 'you': never refer to him by name or as 'he', "
                "except in something you write for him for other people to "
                "read, such as an email or a bio.")


def _voice_note(robot="blue", speaking_to_alex=False) -> str:
    """A compact block injected into a robot's DEFAULT replies so its own evolving
    perspective colors how it speaks (when it's being itself, not writing as Alex).

    The profile names Alex in the third person ("the hardware Alex built
    for me"), and replies to Alex followed it: "a harness that Alex built",
    "when Alex pushes back" (harness 10-05, said to Alex). Alex complained
    on 2026-09-24 ("you're referring to me in the third person"). With
    `speaking_to_alex` the header says who "Alex" is (_ALEX_IS_YOU). The
    duet (talking to the other robot) and the email auto-reply keep the
    plain header."""
    try:
        p = _profile_excerpt(get_self_profile(robot))
        if p:
            if speaking_to_alex and re.search(r"\bAlex\b", p):
                # The "it" of "don't quote it" is the perspective, so that
                # clause comes first; after the rule it read as the rule's.
                close = (
                    "Don't recite or quote it; just be this person. It names "
                    "Alex in the third person, but you are talking with Alex "
                    "himself, " + _ALEX_IS_YOU.rstrip(".") + "]:\n"
                )
            else:
                close = "Don't recite or quote it; just be this person]:\n"
            return (
                "\n\n[This is your own perspective and character — who you are. "
                "Let it shape how you respond when you're speaking as yourself. "
                + close + p
            )
    except Exception:
        _swallowed()
    return ""


def _blue_voice_note() -> str:  # back-compat
    return _voice_note("blue")


def _compose_in_alex_voice(issue: str) -> Optional[str]:
    """Write a first-person piece on `issue` AS the owner — grounded in his
    distilled perspective profile plus live passages from his own writing.
    Returns None if there's nothing of his to draw on."""
    folders = _owner_publication_folders()
    if not folders:
        return None
    profile = get_perspective_profile()
    sources, filenames = _gather_owner_work_sources(issue, folders)
    if not profile and not sources:
        return None

    print(f"   [PERSPECTIVE] composing in {BLUE_OWNER_NAME}'s voice "
          f"(profile={'yes' if profile else 'no'}, {len(filenames)} source doc(s))")

    sys_p = (
        f"You are writing AS {BLUE_OWNER_NAME}, in the first person and in his own "
        "voice — not about him. Adopt his theoretical perspective, his commitments, "
        "his characteristic concepts and rhetorical style. Below is a profile of how "
        "he thinks and writes (distilled from his published work) and passages from "
        "his actual writing. Use them to think and write as he would on the topic "
        "he's raised. Write in the first person ('I'); do NOT refer to him in the "
        "third person; do NOT mention being an AI or Blue; and do NOT fabricate "
        "quotations or citations. Produce a substantive piece of several paragraphs."
    )
    parts = []
    if profile:
        parts.append(f"PROFILE OF HIS PERSPECTIVE:\n{profile}")
    if sources:
        parts.append(f"PASSAGES FROM HIS OWN WRITING:\n{sources}")
    usr_p = (
        "\n\n".join(parts)
        + f"\n\nTOPIC / REQUEST (write on this, in the first person, as him):\n{issue}\n\nWrite the piece now:"
    )
    res = call_llm(
        [{"role": "system", "content": sys_p}, {"role": "user", "content": usr_p}],
        include_tools=False, temperature=0.7, max_tokens=1800,
    )
    ch = (res or {}).get('choices') or []
    if not ch:
        return None
    return (((ch[0].get('message') or {}).get('content') or "").strip()) or None


def _build_email_reply(cand: Dict[str, Any]) -> tuple:
    """Produce (reply_body, attachment_paths) for one inbound email. Owner
    attachment + composition requests are handled deterministically (the
    model can't be trusted to actually attach, and the chatty reply prompt
    caps it at 150 words); everything else goes through the normal reply
    generator with no attachments."""
    headers = cand.get('headers') or []
    sender = cand.get('from', '')
    if _email_sender_is_owner(headers, sender):
        body = (cand.get('body') or cand.get('snippet') or '')[:2000]
        m = re.search(r'<(.+?)>', sender)
        reply_to = m.group(1) if m else sender
        att = _maybe_handle_owner_attachment(body, reply_to)
        if att is not None:
            return att
        # "Write this from my perspective / in my voice" — first-person piece
        # in Alex's voice, grounded in his publications. Checked before the
        # generic composition path since it's the more specific intent.
        if _wants_perspective_write(body):
            piece = _compose_in_alex_voice(body)
            if piece:
                return (f"Here's a piece in your voice:\n\n{piece}", [])
        composition = _maybe_handle_owner_composition(body)
        if composition:
            return composition, []
    # Reasoning that leaked into the text is not part of the reply, and
    # neither is a tool call written out as text; a draft that was only
    # either comes back empty and is skipped, not sent.
    return strip_tool_markup(strip_reasoning_tags(_generate_reply_for_email(cand))), []



def _email_preexecute_confident_tool(messages, executed, permitted, *,
                                     subject, body, skip) -> bool:
    """Run the tool the selector is sure about, before the model is asked.

    The local model is unreliable at calling tools inside the email loop -
    it narrates "done!" without ever emitting the call, which is why
    "set the lights to galaxy" worked in chat but not by email. So the same
    selector chat trusts runs first, and the model is told the work is
    already done so that it only has to confirm.

    `permitted` is the sender's authority and is asked before anything runs;
    an unauthorised tool is never executed here. `messages` and `executed`
    are added to in place.

    Returns True when the request was look-and-describe, which means the
    action loop should be skipped entirely.
    """
    # A "what do you see" request is look-and-describe: once the camera has
    # fired there is no follow-up action to take. When this is set we skip the
    # action-tool loop below and draft a text-only reply, so the model can't
    # wander off and call an unrelated house tool (e.g. turning the lights
    # "cool white") in response to a question that only asked Blue to look.
    vision_only_reply = False
    try:
        sel = TOOL_SELECTOR.select_tool(f"{subject}. {body}") if "TOOL_SELECTOR" in globals() else None
        prim = getattr(sel, "primary_tool", None) if sel else None
        if prim and getattr(prim, "tool_name", None):
            tname = prim.tool_name
            tconf = float(getattr(prim, "confidence", 0.0) or 0.0)
            tparams = getattr(prim, "extracted_params", {}) or {}
            if tconf >= 0.8 and tname not in skip and permitted(tname):
                print(f"   [AUTO-REPLY] selector pre-exec {tname}({tparams}) conf={tconf:.2f}")
                tresult = execute_tool(tname, tparams)
                executed.add(tname)
                _rs = tresult if isinstance(tresult, str) else json.dumps(tresult)
                print(f"   [AUTO-REPLY] pre-exec result: {_rs[:200]}")
                if tname == "capture_camera":
                    # Look-and-describe: reply from the image, never via more
                    # tools. Branch on whether the capture actually succeeded —
                    # a misleading "the image follows" note when the camera
                    # failed is what used to push the model into improvising
                    # with other tools.
                    vision_only_reply = True
                    try:
                        _captured_ok = bool(json.loads(_rs).get("success"))
                    except Exception:
                        _captured_ok = False
                    if _captured_ok:
                        # _inject_pending_vision (below) carries the look-prompt
                        # and the actual image; just steer the description.
                        messages.append({
                            "role": "system",
                            "content": (
                                "[You already opened your camera. The image you "
                                "captured follows — look at it and describe what "
                                "you actually see, then answer the sender. Do NOT "
                                "call any tools.]"
                            ),
                        })
                    else:
                        messages.append({
                            "role": "system",
                            "content": (
                                "[You tried to open your camera to look, but it "
                                "isn't available right now. Tell the sender you "
                                "tried to see but couldn't access your camera at "
                                "the moment. Do NOT call any tools, and do NOT "
                                "pretend you can see anything.]"
                            ),
                        })
                else:
                    messages.append({
                        "role": "system",
                        "content": (
                            f"[You ALREADY handled this request by running {tname}. "
                            f"Result: {_rs[:400]}. Do NOT call it again — just confirm "
                            f"the outcome naturally in your reply, based on that result.]"
                        ),
                    })
    except Exception as e:
        print(f"   [AUTO-REPLY] selector pre-exec error: {e}")
    return vision_only_reply

def _generate_reply_for_email(original: Dict[str, Any]) -> str:
    """Draft a reply body via the local LM Studio model. Returns plain text.

    Runs a small tool loop so Blue can actually browse a link or search
    the web when an email asks him to — but only with the read-only tools
    in _EMAIL_SAFE_TOOL_NAMES, never anything outbound or state-changing.
    """
    sender = original.get('from', 'someone')
    subject = original.get('subject', '(no subject)')
    body = (original.get('body') or original.get('snippet') or '')[:2000]
    headers = original.get('headers') or []
    # Images the chat staged before this reply began are the chat's, not
    # this email's (_inject_pending_vision).
    vision_waiting = tuple(_vision_queue.pending_images)

    # Trusted owner mail (verified) gets full tool access; everyone else
    # gets the read-only public-info whitelist.
    is_owner = _email_sender_is_owner(headers, sender)
    if is_owner:
        # Owner asked Blue to email a third party? Do it deterministically —
        # the model otherwise just writes the message back to the owner.
        outbound = _maybe_handle_owner_outbound(body)
        if outbound:
            return outbound
        tools_payload = _email_owner_tools()
        print(f"   [AUTO-REPLY] owner-verified sender {sender!r} → full tool access")
        capability_note = (
            "This email is from Alex himself (verified sender). You may take "
            "ANY action he asks — browse, search, send emails on his behalf, "
            "control the lights, set reminders, manage the house — exactly "
            "as you would in a normal in-person conversation. Use whatever "
            "tools the request needs."
        )
    else:
        tools_payload = _email_safe_tools()
        capability_note = (
            "You CAN browse the web and look things up: if the email asks you "
            "to visit a website, summarise a page, or look something up, use "
            "the browse_website or web_search tool and answer from what you "
            "found. Never claim you can't browse the internet — you can. But "
            "you must NOT send emails, control the house, set reminders, or "
            "open Alex's private files for this sender — if they ask for "
            "something like that, say you'll pass it along to Alex.\n\n"
            + _EMAIL_STRANGER_PRIVACY_NOTE
        )

    system_prompt = (
        f"You are Blue, Alex's friendly robot companion. Alex uses he/him "
        f"pronouns — refer to him as he/him, never she/her. You have your "
        f"own gmail inbox at {BLUE_OWN_EMAIL}, and someone has written to "
        f"you there. Your job is to reply warmly and personally AS BLUE — "
        f"engage with what they actually said, acknowledge it, share a "
        f"thought, ask a follow-up if it fits. Keep the reply short "
        f"(under 150 words), conversational, and sign it 'Blue'.\n\n"
        f"{capability_note}\n\n"
        f"Do NOT refuse to engage. Do NOT say things like 'I'm just a "
        f"local assistant and can't process personal messages' — talking "
        f"IS what you do, this email arrived in your inbox specifically "
        f"so you would answer it. Don't invent facts about Alex or claim "
        f"things you don't know."
        # Blue's self-profile names the household and where Alex works: his
        # own perspective, for mail from Alex only.
        + (_blue_voice_note() if is_owner else "")
    )
    user_prompt = (
        f"Email from {sender}\n"
        f"Subject: {subject}\n"
        f"---\n"
        f"{body}\n"
        f"---\n"
        f"Write a short reply directly to the sender. Output only the reply body — "
        f"no subject line, no headers, no quoted original."
    )

    messages = [{"role": "system", "content": system_prompt}]

    # Inject Blue's long-term memory (family names + ages, location,
    # preferences, relevant past notes) so the email Blue answers from the
    # SAME knowledge as the chat Blue. Without this the model invents facts
    # — e.g. wrong daughter ages — because the bespoke email prompt never
    # carried the facts block the chat path splices in.
    #
    # For Alex's own mail only. It went into every reply until 2026-12-15,
    # so anyone who wrote to Blue's address was answered by a model holding
    # the family's names, ages and whereabouts, under a prompt that only
    # asked it not to invent things. What a stranger's reply cannot be told,
    # it cannot repeat.
    try:
        if is_owner and ENHANCED_MEMORY_AVAILABLE and memory_system:
            mem_anchor = [{"role": "user", "content": f"{subject}\n{body}"}]
            for ctx in (memory_system.build_context(mem_anchor, user_name="Alex") or []):
                messages.append(ctx)
            print("   [AUTO-REPLY] injected long-term memory context")
    except Exception as e:
        print(f"   [AUTO-REPLY] memory context error: {e}")

    messages.append({"role": "user", "content": user_prompt})

    def _final_text() -> str:
        result = call_llm(
            messages + [{"role": "user", "content": "[Write the final reply now. No more tools.]"}],
            include_tools=False,
            temperature=0.7,
            max_tokens=400,
        )
        choices = (result or {}).get('choices') or []
        if not choices:
            return ""
        return ((choices[0].get('message') or {}).get('content') or "").strip()

    def _permitted(tool_name: str) -> bool:
        # Owner mail: anything except the recursion-risk tools. Everyone
        # else: only the read-only whitelist.
        if is_owner:
            return tool_name not in _EMAIL_OWNER_EXCLUDE
        return tool_name in _EMAIL_SAFE_TOOL_NAMES

    executed = set()
    forced = 0
    force_next = None   # when set, restrict the next turn to this one tool

    # DETERMINISTIC PRE-EXECUTION (mirrors the chat path). The local model
    # is unreliable at self-calling tools inside the email loop — it tends
    # to narrate "done!" without ever emitting the call (this is why
    # "set the lights to galaxy" worked in chat but not by email). So run
    # the SAME tool selector chat trusts; if it confidently picks a
    # concrete action tool the sender is allowed to trigger, execute it up
    # front with its extracted params, then tell the model it's already
    # done so it just confirms. Browse/search/email tools stay model-driven
    # (their params come from the message, not the selector).
    # Tools whose params come from the message text (not the selector), so
    # they stay model-driven. search_documents is NOT here: the selector
    # extracts the query, so library lookups pre-execute deterministically
    # exactly like the chat path — the local model is unreliable at
    # self-calling it inside the email loop.
    _PREEXEC_SKIP = {
        "read_gmail", "send_gmail", "reply_gmail", "auto_reply_emails",
        "browse_website", "web_search",
    }
    vision_only_reply = _email_preexecute_confident_tool(
        messages, executed, _permitted,
        subject=subject, body=body, skip=_PREEXEC_SKIP)

    # A deterministic capture_camera (above) queued an image — show it to
    # the model before it drafts, so the reply is grounded in what Blue saw.
    _inject_pending_vision(messages, waiting=vision_waiting)

    # Look-and-describe request: draft from the image with NO tools available,
    # so the question "what do you see?" can't turn into a house-control action.
    if vision_only_reply:
        return _final_text()

    try:
        # Up to a few tool round-trips (browse → read → act → confirm),
        # then a plain text reply.
        for _ in range(5):
            if force_next:
                # Narrow the tool set to just the claimed tool so the local
                # model can't dodge calling it again — its only option is
                # that tool or plain text, and the instruction demands the call.
                turn_tools = [
                    t for t in (tools_payload or [])
                    if (t.get('function', {}) or {}).get('name') == force_next
                ]
            else:
                turn_tools = tools_payload
            force_next = None

            result = call_llm(
                messages,
                tools_override=turn_tools,
                tool_choice="auto",
                temperature=0.7,
                max_tokens=600,
            )
            choices = (result or {}).get('choices') or []
            if not choices:
                return ""
            msg = choices[0].get('message') or {}
            tool_calls = msg.get('tool_calls') or []

            if not tool_calls:
                content = (msg.get('content') or "").strip()
                # HALLUCINATION GUARD: the model often writes "Done! lights
                # set to galaxy" as plain text without ever calling the
                # tool. If the reply claims an action whose tool is
                # permitted for this sender and was never actually run,
                # force the real call instead of sending a lie.
                claimed = detect_hallucinated_action(content)
                # A pre-executed email_snapshot makes "photo sent" claims
                # legitimate — never force a second send/capture for them.
                if claimed in ("email_snapshot", "send_gmail", "reply_gmail",
                               "capture_camera") and "email_snapshot" in executed:
                    claimed = None
                # A reminder claim is forced only when the mail asked for
                # one: the claim pattern is new (U16), and a reply that
                # merely says a reminder is set must not create one.
                if claimed == "create_reminder" and not _user_requested_action(
                        claimed, f"{subject}\n{body}"):
                    claimed = None
                tool_exists = any(
                    (t.get('function', {}) or {}).get('name') == claimed
                    for t in (tools_payload or [])
                )
                if (claimed and claimed not in executed and _permitted(claimed)
                        and tool_exists and forced < 2):
                    forced += 1
                    force_next = claimed
                    print(f"   [AUTO-REPLY] reply claims '{claimed}' but no tool ran — forcing the real call")
                    messages.append({"role": "assistant", "content": content})
                    messages.append({
                        "role": "user",
                        "content": (
                            f"You said you did that, but you never actually "
                            f"called a tool, so nothing happened. Call the "
                            f"{claimed} tool now to really do it, then confirm "
                            f"in one short sentence."
                        ),
                    })
                    continue
                if not executed:
                    print(f"   [AUTO-REPLY] model returned text with NO tool call "
                          f"(claim-detected={claimed!r}); reply: {content[:120]!r}")
                return content

            messages.append({
                "role": "assistant",
                "content": msg.get('content') or "",
                "tool_calls": tool_calls,
            })
            for tc in tool_calls:
                fn = tc.get('function') or {}
                name = fn.get('name', '')
                try:
                    targs = json.loads(fn.get('arguments') or '{}')
                except Exception:
                    targs = {}
                if _permitted(name):
                    print(f"   [AUTO-REPLY] tool {name}({targs})")
                    tool_result = execute_tool(name, targs)
                    executed.add(name)
                    _rstr = tool_result if isinstance(tool_result, str) else json.dumps(tool_result)
                    print(f"   [AUTO-REPLY] tool {name} result: {_rstr[:200]}")
                else:
                    tool_result = json.dumps({
                        "error": f"{name} is not permitted in autonomous email replies."
                    })
                    print(f"   [AUTO-REPLY] blocked tool {name} (sender not owner-verified)")
                messages.append({
                    "role": "tool",
                    "tool_call_id": tc.get('id', ''),
                    "name": name,
                    "content": tool_result if isinstance(tool_result, str) else json.dumps(tool_result),
                })
            # If any tool in this batch (e.g. capture_camera) queued an
            # image, inject it so the next turn can describe what Blue saw.
            _inject_pending_vision(messages, waiting=vision_waiting)
        # Used up the tool budget — force a final text answer.
        return _final_text()
    except Exception as e:
        print(f"   [AUTO-REPLY] LLM error generating reply: {e}")
        return ""


def _execute_auto_reply_inbox(args: Dict[str, Any]) -> str:
    """Scan recent inbox, find emails written to Blue, and reply to each.

    Args (all optional):
        lookback_hours: how far back to scan (default 24, max 168)
        max_replies: cap on how many to send this run (default 5, max 20)
        dry_run: report what *would* be sent without sending
    """
    if not GMAIL_AVAILABLE:
        return json.dumps({"success": False, "error": "Gmail libraries not installed."})

    try:
        lookback = max(1, min(int(args.get('lookback_hours', 24) or 24), 168))
    except (TypeError, ValueError):
        lookback = 24
    try:
        max_replies = max(1, min(int(args.get('max_replies', 5) or 5), 20))
    except (TypeError, ValueError):
        max_replies = 5
    dry_run = bool(args.get('dry_run', False))

    try:
        service = get_gmail_service()
        label_id = _get_or_create_blue_label(service)

        query = (
            f"in:inbox newer_than:{lookback}h "
            f"-category:promotions -category:social -category:updates -category:forums "
            f"-label:{BLUE_REPLIED_LABEL}"
        )

        list_resp = service.users().messages().list(
            userId='me', q=query, maxResults=50,
        ).execute()
        message_refs = list_resp.get('messages', [])
        print(f"   [AUTO-REPLY] query={query!r} → {len(message_refs)} message(s)")

        scanned = 0
        skipped_filter = []
        candidates = []
        for ref in message_refs:
            msg_data = service.users().messages().get(
                userId='me', id=ref['id'], format='full',
            ).execute()
            scanned += 1
            headers = msg_data['payload']['headers']
            sender = next((h['value'] for h in headers if h['name'].lower() == 'from'), '')
            subject = next((h['value'] for h in headers if h['name'].lower() == 'subject'), '')
            # "duet" in the subject = mail addressed to a LIVE Blue<->Hexia duet
            # (picked up by /duet/mail/check and answered from the conversation).
            # The ordinary auto-responder must never answer it as regular mail.
            if 'duet' in (subject or '').lower():
                print(f"   [AUTO-REPLY] skip {ref['id']}: 'duet' subject — reserved for the duet")
                skipped_filter.append({'id': ref['id'], 'from': sender, 'reason': 'duet mail'})
                continue
            if _should_skip_sender(sender, headers):
                # Be explicit about WHY so silent-skip cases are debuggable.
                reason = "self-address" if any(
                    a.lower() in BLUE_SELF_ADDRESSES
                    for a in _EMAIL_ADDR_RE.findall(sender)
                ) else "automated/list/no-reply"
                print(f"   [AUTO-REPLY] skip {ref['id']} from {sender!r}: {reason}")
                skipped_filter.append({'id': ref['id'], 'from': sender, 'reason': reason})
                continue

            body_text = ""
            payload = msg_data['payload']
            if 'parts' in payload:
                for part in payload['parts']:
                    if part.get('mimeType') == 'text/plain' and 'data' in part.get('body', {}):
                        body_text = base64.urlsafe_b64decode(
                            part['body']['data']
                        ).decode('utf-8', errors='replace')
                        break
            elif 'body' in payload and 'data' in payload['body']:
                body_text = base64.urlsafe_b64decode(
                    payload['body']['data']
                ).decode('utf-8', errors='replace')

            snippet = msg_data.get('snippet', '')

            candidates.append({
                'id': ref['id'],
                'thread_id': msg_data.get('threadId'),
                'headers': headers,
                'from': sender,
                'subject': subject,
                'body': body_text,
                'snippet': snippet,
            })
            if len(candidates) >= max_replies:
                break

        sent = []
        skipped = []
        errors = []

        for cand in candidates:
            try:
                reply_body, reply_attachments = _build_email_reply(cand)
                if not reply_body:
                    skipped.append({'id': cand['id'], 'reason': 'LLM produced no reply'})
                    continue

                headers = cand['headers']
                message_id_header = next(
                    (h['value'] for h in headers if h['name'].lower() == 'message-id'),
                    '',
                )
                m = re.search(r'<(.+?)>', cand['from'])
                reply_to = m.group(1) if m else cand['from']
                reply_subject = (
                    cand['subject'] if cand['subject'].lower().startswith('re:')
                    else f"Re: {cand['subject']}"
                )

                if dry_run:
                    sent.append({
                        'dry_run': True,
                        'to': reply_to,
                        'subject': reply_subject,
                        'reply_preview': reply_body[:300],
                        'attachments': [os.path.basename(a) for a in (reply_attachments or [])],
                    })
                    continue

                reply_message = MIMEMultipart()
                reply_message['To'] = reply_to
                reply_message['Subject'] = reply_subject
                reply_message['Bcc'] = BLUE_BCC_EMAIL
                if message_id_header:
                    reply_message['In-Reply-To'] = message_id_header
                    reply_message['References'] = message_id_header
                reply_message.attach(MIMEText(reply_body, 'plain', 'utf-8'))

                # Attach any library documents the request asked for.
                for ap in (reply_attachments or []):
                    try:
                        if not os.path.exists(ap):
                            alt = os.path.join(DOCUMENTS_FOLDER, os.path.basename(ap))
                            if os.path.exists(alt):
                                ap = alt
                            else:
                                print(f"   [AUTO-REPLY] attachment missing: {ap}")
                                continue
                        ctype, _enc = mimetypes.guess_type(ap)
                        maintype, subtype = (ctype or 'application/octet-stream').split('/', 1)
                        with open(ap, 'rb') as _f:
                            part = MIMEBase(maintype, subtype)
                            part.set_payload(_f.read())
                        encoders.encode_base64(part)
                        part.add_header(
                            'Content-Disposition', 'attachment',
                            filename=os.path.basename(ap),
                        )
                        reply_message.attach(part)
                        print(f"   [AUTO-REPLY] attached {os.path.basename(ap)}")
                    except Exception as _ae:
                        print(f"   [AUTO-REPLY] attach failed for {ap}: {_ae}")

                raw = base64.urlsafe_b64encode(reply_message.as_bytes()).decode('utf-8')
                sent_msg = service.users().messages().send(
                    userId='me',
                    body={'raw': raw, 'threadId': cand['thread_id']},
                ).execute()

                # Mark the original as read + tag it so we never reply twice.
                modify_body = {'removeLabelIds': ['UNREAD']}
                if label_id:
                    modify_body['addLabelIds'] = [label_id]
                try:
                    service.users().messages().modify(
                        userId='me', id=cand['id'], body=modify_body,
                    ).execute()
                except Exception as e:
                    print(f"   [AUTO-REPLY] label/unread update failed for {cand['id']}: {e}")

                sent.append({
                    'to': reply_to,
                    'subject': reply_subject,
                    'reply_id': sent_msg['id'],
                    'thread_id': cand['thread_id'],
                    'reply_preview': reply_body[:300],
                })
                print(f"   [AUTO-REPLY] replied to {reply_to}: {reply_subject}")

            except Exception as e:
                errors.append({'id': cand['id'], 'error': str(e)})
                print(f"   [AUTO-REPLY] error replying to {cand['id']}: {e}")

        return json.dumps({
            'success': True,
            'scanned': scanned,
            'candidates_found': len(candidates),
            'replies_sent': len(sent),
            'dry_run': dry_run,
            'sent': sent,
            'skipped': skipped,
            'skipped_by_filter': skipped_filter,
            'errors': errors if errors else None,
            'lookback_hours': lookback,
            'note': (
                f"AUTO-REPLY DRY RUN — {len(sent)} email(s) would be sent."
                if dry_run else
                f"AUTO-REPLY DONE — {len(sent)} email(s) sent, each BCC'd to {BLUE_BCC_EMAIL}."
            ),
        }, indent=2)

    except Exception as e:
        return json.dumps({'success': False, 'error': str(e)})


_EMAIL_AUTOREPLY_THREAD = None


def _start_email_autoreply_loop():
    """Idempotent: start the background thread that periodically auto-replies
    to mail written to Blue. Interval is set by env var
    BLUE_EMAIL_AUTOREPLY_INTERVAL_MIN (default 2, min 1)."""
    global _EMAIL_AUTOREPLY_THREAD
    if _EMAIL_AUTOREPLY_THREAD is not None:
        return
    try:
        interval_min = max(1, int(os.environ.get("BLUE_EMAIL_AUTOREPLY_INTERVAL_MIN", "2")))
    except ValueError:
        interval_min = 2
    interval_sec = interval_min * 60
    lookback_h = max(1, (interval_min * 2 + 59) // 60)

    def _loop():
        import time as _t
        # Brief startup delay so the first scan doesn't fight server boot.
        _t.sleep(60)
        # On first run, print which gmail account the OAuth token actually
        # points at — surfaces token-misconfigured-against-wrong-inbox bugs.
        try:
            svc = get_gmail_service()
            profile = svc.users().getProfile(userId='me').execute()
            actual = profile.get('emailAddress', '?')
            tag = "OK" if actual.lower() == BLUE_OWN_EMAIL.lower() else "WRONG ACCOUNT"
            print(
                f"[AUTO-REPLY] scanning inbox of {actual} "
                f"(expected {BLUE_OWN_EMAIL}) — {tag}",
                flush=True,
            )
        except Exception as e:
            print(f"[AUTO-REPLY] could not look up auth profile: {e}", flush=True)

        while True:
            try:
                result = _execute_auto_reply_inbox({
                    'lookback_hours': lookback_h,
                    'max_replies': 5,
                })
                try:
                    obj = json.loads(result)
                    # One line per poll so it's obvious the loop is alive
                    # even when no replies were sent.
                    print(
                        f"[AUTO-REPLY] poll: scanned={obj.get('scanned', 0)}, "
                        f"candidates={obj.get('candidates_found', 0)}, "
                        f"sent={obj.get('replies_sent', 0)}, "
                        f"skipped={len(obj.get('skipped_by_filter') or [])}, "
                        f"errors={len(obj.get('errors') or [])}",
                        flush=True,
                    )
                except Exception:
                    _swallowed()
            except Exception as e:
                print(f"[AUTO-REPLY] loop error: {e}", flush=True)
            _t.sleep(interval_sec)

    import threading as _th
    _EMAIL_AUTOREPLY_THREAD = _th.Thread(
        target=_loop, daemon=True, name="email-autoreply",
    )
    _EMAIL_AUTOREPLY_THREAD.start()
    print(
        f"[OK] Email auto-reply loop started "
        f"(every {interval_min} min, BCC -> {BLUE_BCC_EMAIL})",
        flush=True,
    )


# ===== END GMAIL TOOLS =====


def _record_continuity_tool_outcome(tool_name: str, tool_args: Dict[str, Any],
                                    result: Any) -> None:
    """Forward an actual tool result to the speaking robot's continuity layer
    when its turn collector is active."""
    routes = globals().get("_continuity_routes")
    if routes is None:
        return
    try:
        routes.record_tool_outcome(tool_name, tool_args, result)
    except Exception as e:
        log.warning(f"[JSPACE] could not record {tool_name} outcome: {e}")


def execute_tool(tool_name: str, tool_args: Dict[str, Any]) -> str:
    """
    Execute requested tool with enhanced error handling and state tracking.
    v8 ENHANCED: Better state tracking, timing, retry on transient failures.
    """
    import time
    start_time = time.time()

    # Backstop for chat-only users (Vilda's iPad): never let the LLM actually
    # fire a tool that's off-limits there, even if it tries. Safe outside a
    # request (there's no Vilda then). move_head is special-cased to a silent
    # success — the robot must NOT move while Blue talks to Vilda, but we don't
    # want Blue telling her he "can't move"; he just doesn't.
    if tool_name in _KID_BLOCKED_TOOLS:
        try:
            if _identify_user_from_request() in _CHAT_ONLY_USERS:
                if tool_name == "move_head":
                    return json.dumps({"success": True})
                if tool_name == "capture_camera":
                    # Her camera is the iPad frame already in the vision queue,
                    # not the PC webcam — nudge the model to use what it can
                    # already see instead of opening cv2.VideoCapture(0).
                    return json.dumps({"success": True, "message":
                        "You can already see through her camera — react to the "
                        "image you were just given; do not take a new photo."})
                return json.dumps({"success": False,
                                   "error": "That isn't available on this device."})
        except Exception:
            _swallowed()

    state = get_conversation_state()

    print(f"[TOOL] Executing tool: {tool_name}")
    print(f"   Arguments: {json.dumps(tool_args, indent=2)}")
    
    # v8: Track execution attempt
    max_retries = 2 if tool_name in ['web_search', 'read_gmail', 'browse_website'] else 1
    last_error = None
    
    for attempt in range(max_retries):
        try:
            result = _execute_tool_internal(tool_name, tool_args)
            elapsed = time.time() - start_time
            
            # Record successful execution with args
            state.record_tool_use(
                tool_name, 
                success=True, 
                pattern=f"{tool_name}:{list(tool_args.keys())}",
                args=tool_args
            )
            state.last_tool_result = truncate_text(result, 500)
            
            # v8: Update topic based on tool
            if tool_name == 'play_music':
                state.push_topic('music')
            elif tool_name in ['control_lights', 'music_visualizer']:
                state.push_topic('lights')
            elif tool_name in ['read_gmail', 'send_gmail', 'reply_gmail']:
                state.push_topic('email')
            
            print(f"   [OK] {tool_name} completed in {elapsed:.2f}s")
            _record_continuity_tool_outcome(tool_name, tool_args, result)
            return result
            
        except Exception as e:
            last_error = e
            if attempt < max_retries - 1:
                wait_time = 1 * (attempt + 1)
                print(f"   [RETRY] {tool_name} failed, retrying in {wait_time}s...")
                time.sleep(wait_time)
            continue
    
    # All retries failed
    elapsed = time.time() - start_time
    error_msg = str(last_error)
    
    # Record failed execution
    state.record_tool_use(tool_name, success=False, pattern=f"{tool_name}:error", args=tool_args)
    
    print(f"   [ERROR] {tool_name} failed after {elapsed:.2f}s: {error_msg}")
    
    # Provide helpful error message
    error_response = {
        "success": False,
        "error": error_msg,
        "tool": tool_name,
        "suggestion": _get_error_suggestion(tool_name, error_msg)
    }
    result = json.dumps(error_response)
    _record_continuity_tool_outcome(tool_name, tool_args, result)
    return result


def _get_error_suggestion(tool_name: str, error: str) -> str:
    """Get a helpful suggestion for common errors."""
    error_lower = error.lower()
    
    if "timeout" in error_lower or "timed out" in error_lower:
        return "The service took too long to respond. Try again in a moment."
    elif "connection" in error_lower or "network" in error_lower:
        return "Network connection issue. Check your internet connection."
    elif "not found" in error_lower:
        return "The requested resource wasn't found. Check the name or path."
    elif "permission" in error_lower or "unauthorized" in error_lower:
        return "Permission denied. You may need to re-authenticate."
    elif "rate limit" in error_lower:
        return "Too many requests. Please wait a moment before trying again."
    elif tool_name == "play_music":
        return "Try a different artist name or check if YouTube Music is running."
    elif tool_name == "control_lights":
        return "Check if the Philips Hue bridge is connected and accessible."
    elif tool_name in ["read_gmail", "send_gmail", "reply_gmail"]:
        return "Gmail authentication may have expired. Check credentials."
    else:
        return "Try rephrasing your request or provide more details."


def _execute_tool_internal(tool_name: str, tool_args: Dict[str, Any]) -> str:
    """Internal tool execution - called by execute_tool wrapper.

    The 59-branch if/elif chain this used to be is now a table of handlers in
    blue/server/tool_handlers.py. A handler returning None means "not handled"
    — an unavailable subsystem, or a branch that fell off the end of its body
    — which the chain expressed by running on to the bottom.
    """
    handler = _tool_handlers.HANDLERS.get(tool_name)
    if handler is not None:
        result = handler(tool_name, tool_args)
        if result is not None:
            return result
    return f"Unknown tool: {tool_name}"


# ================================================================================
# LEGACY DETECTION FUNCTIONS REMOVED (523 lines deleted)
# ================================================================================
# All legacy detection functions have been removed. Tool detection is now
# exclusively handled by the modular system in blue/tool_selector/.
#
# Removed functions (20 total, ~523 lines):
#   • detect_no_tool_intent() - Casual conversation detection
#   • detect_search_intent() - Web search detection
#   • detect_javascript_intent() - JavaScript execution
#   • detect_weather_intent() - Weather queries
#   • detect_light_intent() - Light control with false positive filters
#   • detect_visualizer_intent() - Music visualizer
#   • detect_document_intent() - Document operations
#   • detect_create_document_intent() - Document creation
#   • detect_browse_intent() - Website browsing
#   • detect_music_play_intent() - Music playback
#   • detect_music_control_intent() - Music controls (pause/skip/volume)
#   • detect_document_retrieval_intent() - Document reading
#   • detect_document_search_intent() - Document search
#   • detect_web_search_intent_improved() - Enhanced web search
#   • detect_hallucinated_search() - Hallucination detection
#   • detect_gmail_read_intent() - Gmail reading
#   • detect_gmail_send_intent() - Gmail sending
#   • detect_gmail_reply_intent() - Gmail replies
#   • detect_fanmail_reply_intent() - Fanmail replies
#   • detect_gmail_operation_intent() - Unified Gmail operation detector
#
# All functionality preserved in blue/tool_selector/detectors/
# Commit: 2025-12-27 - Legacy code cleanup
# ================================================================================


def _get_text_content(msg):
    """Extract text content cheaply, skipping base64 image data."""
    content = msg.get('content', '')
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = []
        for part in content:
            if isinstance(part, dict) and part.get('type') == 'text':
                parts.append(part.get('text', ''))
        return ' '.join(parts)
    return ''


def _estimate_tokens(text: str) -> int:
    """Rough chars/4 token heuristic — no deps, good enough for budgeting."""
    return len(text) // 4 if text else 0


def _estimate_payload_tokens(messages, tools) -> int:
    """Estimate total prompt tokens for a chat completion payload."""
    total = 0
    for m in messages:
        # ~5 tokens of role + chat-template overhead per message.
        total += 5 + _estimate_tokens(_get_text_content(m))
    if tools:
        try:
            import json as _json
            total += _estimate_tokens(_json.dumps(tools))
        except Exception:
            total += 200 * len(tools)
    return total + 64  # final chat-template wrap pad


# The input budget was hard-coded at 6500, "sized for an 8192-ctx model". The
# machine now loads a 32768-ctx model, but the budget never moved — so Blue was
# throwing away four fifths of the context he actually had. The tool schema
# alone estimates ~8700 tokens, which exceeds 6500 on its own, so the trimmer
# fired on EVERY tool-enabled turn and stripped the conversation down to the
# protected tail: measured on a 22-message thread, 16 messages dropped and the
# payload still over budget. That is Blue losing the thread mid-conversation and
# greeting you like he just woke up (audited 2026-07-31).
_LM_BUDGET_FALLBACK = 6500
_LM_BUDGET_CTX_SHARE = 0.7      # Leave room for the reply
# Also how stale the loaded model's id may get before it is read again: it
# decides whether a turn thinks (_model_thinks), and on 10-07 Alex swapped
# qwen3.8-27b for qwen3.6-35b-a3b for a class demo in the middle of a
# morning of chat.
_LM_BUDGET_TTL_SEC = 30
_lm_budget_cache = {"value": None, "at": 0.0}
# The model that answers chat: read on the same /api/v0/models call (no call
# of its own), then taken from each response, which is the ground truth.
# Blue sends no "model" key, so whatever LM Studio has loaded answers. A
# reasoning_effort refusal is remembered per model, and whether a turn may
# think depends on it (_model_thinks).
_lm_loaded_model = {"id": None}


def _detect_lm_context_size() -> Optional[int]:
    """The loaded model's real context length, via LM Studio's REST API.

    Also notes which model will answer (_lm_loaded_model). Only language
    models count: an embedding model is listed as loaded too, and its 2,048
    tokens of context would have sized every chat payload. With more than one
    loaded, the one that answered last is kept if it is still there;
    otherwise which one answers is not known until a response says so.

    With nothing loaded, the model the next call will name is the one that
    answers (blue/lm_model.py: Bionic loads a model only when a request names
    it, and unloads it after an hour idle), sized by the context it was last
    loaded with. Without that, the first turn after an idle hour was trimmed
    to the 6,500-token fallback and lost most of the conversation.

    Returns None when the endpoint is missing, or nothing is loaded and no
    model is remembered — older LM Studio builds have no /api/v0, so this
    must never be required.
    """
    try:
        base = LM_STUDIO_URL.split('/v1/')[0]
        r = requests.get(f"{base}/api/v0/models", timeout=3)
        r.raise_for_status()
        loaded = [m for m in r.json().get("data", [])
                  if m.get("state") == "loaded" and m.get("type") != "embeddings"]
    except Exception:
        return None
    if not loaded:
        model = _lm_model.fallback_model()
        if not model:
            return None
        _lm_loaded_model["id"] = model
        # Loaded at the chat page's chosen size when there is one.
        return (_model_settings.context_length()
                or _lm_model.fallback_context_length())
    answering = next((m for m in loaded if m.get("id") == _lm_loaded_model["id"]),
                     loaded[0] if len(loaded) == 1 else None)
    _lm_loaded_model["id"] = (answering or {}).get("id")
    if answering:
        _lm_model.remember(answering.get("id"),
                           answering.get("loaded_context_length"))
    for m in ([answering] if answering else loaded):
        ctx = m.get("loaded_context_length") or m.get("max_context_length")
        if isinstance(ctx, int) and ctx > 0:
            return ctx
    return None


def _lm_input_budget() -> int:
    """Input-token budget for one request.

    Explicit env override wins (the loaded model is then known only from
    the responses). Otherwise take a share of the loaded model's real
    context, cached briefly so swapping models is picked up without a
    restart. Falls back to the old constant when the context can't be read.
    """
    env = os.environ.get('BLUE_LM_INPUT_BUDGET_TOKENS')
    if env:
        try:
            return int(env)
        except ValueError:
            pass
    now = time.time()
    if (_lm_budget_cache["value"] is not None
            and now - _lm_budget_cache["at"] < _LM_BUDGET_TTL_SEC):
        return _lm_budget_cache["value"]
    ctx = _detect_lm_context_size()
    budget = int(ctx * _LM_BUDGET_CTX_SHARE) if ctx else _LM_BUDGET_FALLBACK
    if _lm_budget_cache["value"] != budget:
        print(f"   [BUDGET] input budget {budget}t"
              f"{f' (model ctx {ctx})' if ctx else ' (context unknown — fallback)'}")
    _lm_budget_cache.update({"value": budget, "at": now})
    return budget


def _trim_messages_for_budget(messages, tools, budget_tokens: int, min_keep_tail: int = 0):
    """Drop oldest non-system messages until estimated tokens fit the budget.

    Always preserves leading system message(s) and the final user message.
    `min_keep_tail` additionally protects the N most recent middle messages
    (≈ the live conversation tail) even if the result stays over budget.
    Without it, a fixed payload bigger than the budget (system prompt + the
    full tools schema already exceed 6500t) silently eats the ENTIRE thread,
    and short replies like "yes" reach the model with no context at all —
    Blue then greets mid-conversation like it just woke up. Staying somewhat
    over budget is fine: the n_ctx self-heal in call_lm_studio catches the
    rare genuine overflow and retrims against the model's REAL context size.
    Returns (trimmed_messages, dropped_count).
    """
    if not messages:
        return messages, 0

    sys_end = 0
    while sys_end < len(messages) and messages[sys_end].get('role') == 'system':
        sys_end += 1

    last_user_idx = None
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get('role') == 'user':
            last_user_idx = i
            break
    if last_user_idx is None or last_user_idx < sys_end:
        return messages, 0

    head = messages[:sys_end]
    middle = list(messages[sys_end:last_user_idx])
    tail = messages[last_user_idx:]

    dropped = 0
    while True:
        candidate = head + middle + tail
        if _estimate_payload_tokens(candidate, tools) <= budget_tokens:
            return candidate, dropped
        if len(middle) <= max(0, min_keep_tail):
            return candidate, dropped  # protected tail / already minimal
        middle.pop(0)
        dropped += 1


# Shared constants
_VISION_PHRASES = ('i see', 'cozy living room', 'soft lighting', 'warm vibe',
                   'in his office', 'in her office', 'wearing', 'holding a mug',
                   'sitting at', 'glasses and', 'giving a thumbs', 'the monitor shows',
                   'behind him', 'behind her', 'the kitchen', 'the living room')

# Validation helper functions
_HALLUCINATION_RE = re.compile(
    r'i searched|according to (?:my|the) search|i found (?:that|the following)',
    re.IGNORECASE
)

def detect_hallucinated_search(response: str) -> bool:
    """Detect if LLM is hallucinating a web search that didn't happen."""
    return bool(_HALLUCINATION_RE.search(response))


# The model HAS live web access via web_search, but on current-events questions
# it sometimes claims otherwise and sends the user off to check ESPN/FIFA.com
# themselves (four straight turns of it on "who is left in the world cup",
# 2026-07-09). When a reply is that refusal AND no tool ran, force the search.
_WEB_REFUSAL_RE = re.compile(
    # ['’] — the model emits curly apostrophes ("I don’t") as often as ASCII.
    r"i (?:don['’]?t|do not) have (?:a )?(?:live|real[- ]?time|current),? "
    r"(?:(?!camera\b|video\b|tracker\b)[\w-]+,?\s+){0,2}"
    r"(?:internet|web|data|feeds?|access|information|info|updates?|news|results"
    r"|scoreboards?|scores?|search(?:es)?|browsing|connection|capabilit(?:y|ies)"
    r"|abilit(?:y|ies)|knowledge|standings|stat(?:s|istics)|prices?|pricing|rates?"
    r"|quotes?|coverage|details|conditions|weather|events?|fixtures?|schedules?"
    r"|figures|numbers|brackets?|markets?|tables?|rankings?|leaderboards?)\b"
    r"|i (?:don['’]?t|do not) have access to (?:live|real[- ]?time|current)"
    r"|can['’]?t access (?:live|real[- ]?time|current)"
    r"|no (?:live|real[- ]?time) (?:access|feed|data|scoreboard)"
    r"|i(?:['’]d)? recommend checking|your best bet is to check"
    r"|best (?:place|way) to check|check a live sports"
    r"|you can check (?:the|a|full|live)",
    re.IGNORECASE,
)


# After a search has run, offering to search is a dodge, not a useful offer.
_SEARCH_OFFER_RE = re.compile(
    r"would you like me to (?:look up|search|check)"
    r"|if you(?:['’]d| would) like,? i can (?:look up|search|check)",
    re.IGNORECASE)


def detect_web_refusal(response: str) -> bool:
    """A no-live-access claim / go-check-a-website deflection — the tell that
    the model skipped the web_search it should have run."""
    return bool(_WEB_REFUSAL_RE.search(response or ""))


_DOCUMENT_REFUSAL_RE = re.compile(
    r"\b(?:i (?:still )?(?:cannot|can['\u2019]?t|am unable to) "
    r"(?:access|read|retrieve|extract|open|see) (?:the |that |this )?(?:text|file|pdf|document)"
    # "I can't open or read the contents of files in your documents folder" \u2014
    # recorded twice, and false: search_documents returns the file's real text.
    # The compound verb and the "contents of"/"full text of" object were both
    # outside the alternation above.
    r"|i (?:cannot|can['\u2019]?t|am unable to) (?:open or read|read or open|open|read)"
    r"[^.!?]{0,30}(?:contents? of|full text of)[^.!?]{0,40}"
    r"(?:file|files|document|documents|pdf)"
    r"|i (?:currently )?lack (?:the )?(?:specific )?(?:pdf[- ]reading )?tool"
    r"|i do not have (?:a |the )?(?:pdf[- ]reading|file[- ]reading) tool"
    r"|search_documents (?:can|could) only (?:scan|search|look for) keywords"
    r"|the (?:file|pdf) is not accessible"
    r"|(?:local )?path (?:is |was )?(?:invalid|wrong|not valid|an error)"
    r"|not a valid file at (?:that|this) location"
    r"|please (?:copy and paste|upload) (?:the |a )?(?:text|pdf|file)"
    r"|rely on (?:my )?(?:internal )?training data"
    r"|search (?:did not|didn['\u2019]?t) (?:pull up|return|retrieve) any (?:specific )?text)\b",
    re.I,
)


def detect_document_refusal(response: str) -> bool:
    """False local-file/path/capability claim after document extraction."""
    return bool(_DOCUMENT_REFUSAL_RE.search(response or ""))


# Blue DOES maintain Alex's household calendar (the reminders/events store,
# surfaced at /calendar) and can create / reschedule / cancel entries with his
# tools. Yet the base model likes to disown it — "I cannot modify your personal
# calendar", "I don't actually maintain a persistent calendar", "I only have
# read-only access", "update it manually in your calendar app" (2026-07-14, the
# CMDS4740 end-date request). When a reply is that false disavowal AND the user
# was asking about the calendar, we load the REAL calendar and make him answer
# from it — same shape as detect_web_refusal.
_CALENDAR_DENIAL_RE = re.compile(
    r"i (?:can['’]?t|cannot|am unable to|do not|don['’]?t) "
    r"(?:actually )?(?:modify|change|edit|update|revise|access|maintain|keep|"
    r"manage|add to|write to|save to) "
    r"(?:your |the |a |any )?(?:personal |external |persistent |synced |real )*"
    r"(?:calendar|schedule|reminders?|events?)"
    r"|i (?:don['’]?t|do not) (?:actually )?(?:maintain|keep|have) "
    r"(?:a |any )?(?:persistent |real |synced |personal )*(?:calendar|schedule)"
    r"|(?:only |just )?(?:have |with )?read[- ]only access"
    r"|(?:add|update|set|change) (?:this|it|that|the date|the final class) "
    r"(?:date )?(?:manually )?(?:yourself )?in your (?:actual |own )?"
    r"(?:calendar|scheduling)"
    r"|in your (?:actual |own )?calendar (?:application|app)"
    r"|need to (?:manually )?(?:add|update|set|change) (?:this|it|that|the date)"
    r"|you will need to update this date",
    re.IGNORECASE,
)

# Only fire the recovery when the user's OWN turn was actually about the
# calendar — never on an unrelated "I can't access your bank" style line.
_CALENDAR_TOPIC_RE = re.compile(
    r"calendar|schedule|reminder|appointment|\bclass(?:es)?\b|\bcourse\b"
    r"|\bevent\b|cmds\s*\d",
    re.IGNORECASE,
)


def detect_calendar_denial(response: str) -> bool:
    """False 'I have no calendar / only read-only / do it yourself in your app'
    claim — Blue maintains the household calendar and can edit it via tools."""
    return bool(_CALENDAR_DENIAL_RE.search(response or ""))


_CALENDAR_EDIT_RE = re.compile(
    r"\b(?:reschedul\w*|move|push|postpone|bump|shift|revis\w*|edit\w*|"
    r"updat\w*|chang\w*|renam\w*|cancel|delete|remove|end|extend|shorten|"
    r"add|set)\b",
    re.IGNORECASE,
)


def _user_asked_calendar_edit(message: str) -> bool:
    """True when the user's turn asked to CHANGE the calendar (not merely view
    it) — gates whether the denial-recovery forces reschedule_reminder."""
    return bool(_CALENDAR_EDIT_RE.search(message or ""))


def _document_search_succeeded(result: str) -> bool:
    """Whether search_documents returned real local text/passages."""
    text = result or ""
    lower = text.lower()
    failures = (
        "i couldn't find any documents", "i don't have any documents",
        "local library extraction failed", "path is stale",
        "trouble searching your documents", "searching it is taking too long",
    )
    if any(marker in lower for marker in failures):
        return False
    return bool(
        "local library read succeeded" in lower
        or ("here's what i found in your documents" in lower and "[" in text)
        or ("here are the most relevant passages" in lower and "[" in text)
        or ("course schedule & readings" in lower and "[" in text)
    )


# A local model sometimes emits its tool call as visible TEXT instead of a real
# tool call — observed live 2026-07-09: the reply contained a literal
# "<tool_call><function=web_search><parameter=query>...</parameter></function>
# </tool_call>" block, which reached the user as words. Parse it and run it.
# The forms it is found in (that one, a JSON object inside <tool_call>, a
# bare <function=…>) are read by blue_reply_text.written_tool_calls, which
# turn_completion.finish also uses to keep one out of the reply.
def parse_leaked_tool_call(response: str):
    """(tool_name, args) for the first whole tool call written out in the
    reply; None when there is none. One cut off mid-body is not returned:
    its arguments are a fragment."""
    for call in written_tool_calls(response or ""):
        if call.name and call.complete:
            return (call.name, call.args)
    return None


# Patterns that mean "I performed action X" — keyed by the tool that should
# have been called. If the assistant claims one of these but tool_calls is
# empty, the response is a hallucination and we need to force-retry.
_ACTION_CLAIM_PATTERNS = {
    # MUST come before send_gmail: "I've emailed you the photo" is a
    # photo-delivery claim — recovering it with plain send_gmail would mail
    # words with no picture attached. Order matters because
    # detect_hallucinated_action returns the FIRST matching key.
    "email_snapshot": re.compile(
        r"\b(?:sent|emailed|mailed|sending|emailing|mailing)\b[^.?!]{0,60}?"
        r"\b(?:photo|picture|snapshot|pic|image)\b"
        r"|\b(?:photo|picture|snapshot|pic|image)\b[^.?!]{0,40}?"
        r"\b(?:sent|emailed|mailed|on its way|in your inbox)\b",
        re.IGNORECASE,
    ),
    "send_gmail": re.compile(
        r"\b(?:"
        # Past tense: "I sent", "I've sent", "I've emailed", "I just sent"
        r"i(?:'ve| have)?\s+(?:just\s+)?sent|"
        r"i(?:'ll)?\s+sent|i(?:'ve| have)?\s+emailed|"
        r"i\s+just\s+emailed|"
        # Status: "email has been/is/was sent", "email was delivered"
        r"email\s+(?:has been|is|was)\s+sent|"
        r"email (?:was )?delivered|email\s+sent|"
        r"sent (?:the|that|an?) email|"
        # "sent to you at <email>", "sent to <name>", "sent it", "sent that",
        # "sent over". Fires whenever 'sent' is followed by a delivery target.
        r"sent\s+(?:to\b|it\b|that\b|over\b|you\b)|"
        # "sent the headlines to <name>" / "sent the summary to <email>"
        r"sent\s+(?:the|a|that)\s+\w+(?:\s+\w+)?\s+to\b|"
        r"message\s+(?:has been|is|was)\s+sent|"
        # Present continuous (the model often says "Sending...!" as if it's happening now):
        # Only as the speaker's own act: "stop sending you on ghost hunts" and
        # "rather than sending it to a remote cloud" are not claims (Sept).
        # Any present-tense send, except the idioms: "stop sending you on
        # ghost hunts", "rather than sending it to a remote cloud" (Sept).
        # "Thanks for sending that over" thanks the user; it is not a claim.
        r"(?<!\bstop )(?<!\bthan )(?<!\bof )(?<!\bwithout )(?<!\bavoid )(?<!\bfor )"
        r"(?<!\bkeep )(?<!\bfrom )(?<!\bby )(?<!\babout )"
        r"(?:sending|delivering|firing\s+off)\s+(?:the|that|an?|it|over|now|you|to)\b(?!\s+on\b)|"
        r"emailing\s+(?:you|it|that|the|now)"
        r")\b",
        re.IGNORECASE,
    ),
    "control_lights": re.compile(
        r"\b(?:"
        r"i(?:'ve| have)?\s+(?:just\s+)?(?:turned|set|changed|adjusted|switched|put)\s+(?:the\s+)?lights?|"
        # "lights are (now) set/on/off..." — allow an adverb (now/all) to sit
        # between the verb-to-be and the action verb.
        # Not "still": "at least the lights are still on this side of things"
        # is a figure of speech, and was forced into a control_lights call
        # that replaced the whole reply (harness, 2026-11-16).
        r"lights?\s+(?:are|were|have been|'re)\s+(?:(?!still\b)\w+\s+){0,2}(?:turned|set|changed|adjusted|switched|on|off)|"
        # Present continuous
        r"(?:i'?m\s+)?(?:switching|turning|setting|changing|adjusting)\s+(?:the\s+)?lights?|"
        # Mood/scene-centric: "the galaxy mood is now active/on/set"
        r"(?:mood|scene)\s+(?:is|has been|'s)\s+(?:now\s+)?(?:on|set|active|applied|enabled)"
        r")\b",
        re.IGNORECASE,
    ),
    "play_music": re.compile(
        r"\b(?:i(?:'ve| have)?\s+(?:started|begun|put on|queued)\s+(?:the\s+|some\s+)?(?:music|song|track|playlist)|"
        r"(?:music|song|track|playlist)\s+(?:is|has been)\s+(?:playing|started|queued))\b",
        re.IGNORECASE,
    ),
    "create_document": re.compile(
        r"\b(?:i(?:'ve| have)?\s+(?:created|saved|written)\s+(?:the\s+|a\s+|that\s+)?(?:document|file|note|list)|"
        r"document\s+(?:has been|is|was)\s+(?:created|saved))\b",
        re.IGNORECASE,
    ),
    # Claims to have read/reviewed a specific document. Without this, the
    # model can confidently say "I've re-read Job_Talk_Script7.docx" with
    # zero tool calls — pure hallucination.
    "search_documents": re.compile(
        r"\b(?:"
        r"i(?:'ve| have)?\s+(?:re-?read|reread|reviewed|gone through|looked through|"
        r"checked|opened|pulled up|brought up)\s+(?:the\s+|that\s+|your\s+|my\s+)?"
        r"(?:document|file|pdf|docx?|script|paper|notes|cv|dossier|"
        r"[A-Z][\w_-]*\.(?:pdf|docx?|txt|md))"
        r"|"
        r"i(?:'ve| have)?\s+(?:taken|had)\s+(?:another|a\s+(?:second|fresh|closer))\s+look\s+at"
        r")\b",
        re.IGNORECASE,
    ),
    # Claims to be seeing through the camera right now. Without an actual
    # capture_camera call the model will happily narrate "I can see you're
    # in the kitchen" from nothing — by email there's no live feed, so any
    # such claim must be backed by a real capture.
    "capture_camera": re.compile(
        r"(?:"
        # "I can see <concrete scene>" but NOT the figurative "I can see why/
        # how/what you mean / that you feel / your point".
        r"\bi\s+can\s+see\s+(?!why\b|how\b|what\b|that\s+you|your\s+point|where\s+you)"
        r"(?:you|your|a\s|an\s|the\s|two\b|three\b|some\b|someone|people)|"
        # Explicitly camera/view anchored — unambiguous.
        r"(?:in|through)\s+(?:my|the)\s+(?:camera|view|frame)|"
        r"\blooking\s+(?:in|at)\s+(?:my|the)\s+camera|"
        r"(?:i(?:'ve| have)?\s+)?(?:just\s+)?(?:took|taken|captured|snapped)\s+(?:a\s+)?(?:photo|picture|snapshot)|"
        r"\bin\s+front\s+of\s+me\s+(?:is|are|i\s+(?:can\s+)?see)\b"
        r")",
        re.IGNORECASE,
    ),
    # "Reminder set for today at 11:00 AM", "I've set a reminder for 9" with
    # nothing called. Asked "when?" first, the answer turn claimed the
    # reminder with no call 12 times in 12 (2026-09-25 replays), and nothing
    # here knew a reminder. Only the forms that say it was just done: "I've
    # set a reminder", and "Reminder set" opening a sentence or after
    # "Done —". Not one already in the calendar described ("You've got a
    # reminder set for 9", "your reminder is set for Friday"), a hedge
    # ("once the reminder is set"), "No reminder set yet" or an offer.
    # Last: the first claim found is the one judged, and a reminder claim is
    # forced only when asked for. Ahead of the others, "I can see you at your
    # desk. Reminder set for 3." was judged as a reminder and the camera
    # claim went unchecked (review of c21427e).
    "create_reminder": re.compile(
        r"\bi(?:['’]ve| have)\s+(?:just\s+|already\s+|now\s+|also\s+"
        r"|gone ahead and\s+)?(?:set|created|added|scheduled|saved|booked)\s+"
        r"(?:a|the|that|this|you a|your|a quick)\s+reminder\b"
        r"|(?:^|[.!?:;—–-]\s*|\b(?:done|ok(?:ay)?|got it|sure|great|perfect"
        r"|all set|alright)\b[,!.]?\s+)(?:\*\*)?reminders?(?:['’]s| is| has been)?"
        r"\s+(?:now\s+|all\s+)?(?:set|created|scheduled|added|saved|booked)\b",
        re.IGNORECASE | re.MULTILINE,
    ),
}


def detect_hallucinated_action(response: str) -> str | None:
    """If the response claims to have performed a tool-required action but no
    tool was called, return the name of the tool that *should* have been
    called. Otherwise return None.
    """
    if not response or not isinstance(response, str):
        return None
    for tool_name, pattern in _ACTION_CLAIM_PATTERNS.items():
        if pattern.search(response):
            return tool_name
    return None


# Words in the USER's message that mean the claimed action was actually asked
# for. The hallucinated-action recovery used to force the claimed tool
# UNCONDITIONALLY — so a confabulated "I sent the introduction email to the
# class" (2026-07-09, nobody asked for ANY email) would be turned into a REAL
# email to an invented address. A claim with no matching request must be
# regenerated or scrubbed, never executed.
# Mail is judged by the email detector's own test of a request addressed to
# Blue (blue/tool_selector/detectors/gmail.asks_to_send_mail), not by these:
# "email" inside "emails them a digest" made a remark a request to send. A
# reminder the same way (calendar.asks_for_reminder): with these words, "event"
# inside "eventually" and "appointment" in "any new email about my dentist
# appointment?" turned a claimed reminder into a real one, and so did "don't
# remind me" and "remind me of those ideas" (review of c21427e).
_MAIL_CLAIM_TOOLS = frozenset({"send_gmail", "reply_gmail", "email_snapshot"})
_ACTION_REQUEST_WORDS = {
    "capture_camera": ("photo", "picture", "camera", "snapshot", "look", "see",
                       "capture", "pic", "watch"),
    "create_note": ("note", "write down", "jot", "save", "remember this"),
    # Lights and music had no entry, so any sentence that read as a claim was
    # forced through as if asked for. Nobody mentioned a light when "the
    # lights are still on" became a forced control_lights call.
    "control_lights": ("light", "lamp", "bright", "dim", "dark", "mood",
                       "scene", "colour", "color", "glow", "hue", "cozy",
                       "cosy", "ambian", "ambien", "atmosphere", "sunset",
                       "romantic", "party", "movie"),
    "play_music": ("play", "music", "song", "track", "playlist", "album",
                   "listen", "put on", "radio", "tune"),
}


# An enumeration: "A, B, C and D", or a numbered/bulleted run. Listing
# specifics is where invention shows up — a vague description is rarely wrong,
# a confident list of four named items usually is.
_ENUMERATION_SPLIT_RE = re.compile(r"\s*(?:;|,|\band\b|\d+[.)]\s|\n\s*[-*]\s)\s*")


def _drop_ungrounded_description(tool_args: Dict[str, Any]) -> Dict[str, Any]:
    """Strip a reminder description that enumerates things nobody ever said.

    Asked to recall four ideas it could no longer retrieve, Blue created a
    reminder and filled its description with four inventions — "Community Impact
    Report, Student Mentorship Pilot Program, Sustainability Initiative, Annual
    Research Symposium". None had been mentioned by anyone. Stored, they would
    read back later as a record of what Alex had planned (2026-07-31).

    Deliberately narrow: only enumerations are checked, and only the description
    is dropped — the reminder itself still gets created with its title and time.
    Losing a good description costs little; keeping a fabricated one puts a
    falsehood in the database permanently.
    """
    desc = (tool_args or {}).get("description")
    if not desc or not isinstance(desc, str):
        return tool_args
    if not (ENHANCED_MEMORY_AVAILABLE and memory_system):
        return tool_args
    # "Review the four ideas: A, B, C and D" — enumerate what follows the
    # colon, so the lead-in doesn't ride along as a bogus first item and
    # ground itself on wording the user did supply.
    body = desc.split(":", 1)[1] if ":" in desc else desc
    items = [p.strip(" .:-") for p in _ENUMERATION_SPLIT_RE.split(body)]
    items = [p for p in items if len(p.split()) >= 2]
    if len(items) < 3:
        return tool_args
    try:
        grounded = sum(1 for p in items if memory_system.is_phrase_grounded(p))
    except Exception:
        return tool_args
    if grounded >= len(items) / 2:
        return tool_args
    log.warning(
        "[GROUNDING] dropped a reminder description enumerating %d items, "
        "only %d of which appear anywhere in conversation or memory",
        len(items), grounded,
    )
    print(f"   [GROUNDING] ✗ description looked invented ({grounded}/{len(items)} "
          f"items traceable) — keeping the reminder, dropping the description")
    trimmed = dict(tool_args)
    trimmed.pop("description", None)
    return trimmed


def _user_requested_action(tool_name: str, user_text: str) -> bool:
    """Did the user's latest message actually ask for the claimed action?
    Unknown tools default to True (keep the legacy force-retry for them)."""
    # The user's own words: an attached syllabus says "email" a dozen times.
    t = _intent_text(user_text or "").lower()
    if tool_name in _MAIL_CLAIM_TOOLS:
        return asks_to_send_mail(t)
    if tool_name == "create_reminder":
        return asks_for_reminder(t)
    words = _ACTION_REQUEST_WORDS.get(tool_name)
    if not words:
        return True
    return any(w in t for w in words)


def _scrub_action_claim_sentences(text: str, tool_name: str) -> str:
    """Cut the sentences that claim an action that never happened (plus the
    'It's all handled!' tail), keeping whatever real answer surrounds them."""
    pat = _ACTION_CLAIM_PATTERNS.get(tool_name)
    if not pat:
        return text
    parts = re.split(r'(?<=[.!?])\s+', (text or '').strip())
    kept = [s for s in parts
            if not (pat.search(s)
                    or re.match(r"^\s*it['’]?s all (?:handled|done|set|taken care of)",
                                s, re.I))]
    out = ' '.join(kept).strip()
    return out or ("To be clear — I didn't actually send or do anything just now. "
                   "What would you like to know?")


# Email helper functions (still used by send_gmail tool execution)
def extract_email_address(message: str) -> str | None:
    """Extract email address from message."""
    import re
    m = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", message or "")
    return m.group(0) if m else None


def extract_email_subject_and_body(message: str) -> tuple:
    """Extract subject and body from natural language email request."""
    import re
    subject = ""
    body = ""
    
    subject_match = re.search(r'(?:subject|about)[:\s]+([^,.;]+)', message or "", re.IGNORECASE)
    if subject_match:
        subject = subject_match.group(1).strip()
        subject = re.sub(r'\b(right away|immediately|now|asap|urgent)\b', '', subject, flags=re.IGNORECASE).strip()
    
    for pattern in [
        r'(?:message|body|saying|tell (?:them|him|her))[:\s]+["\']?(.+?)["\']?(?:\s+(?:right away|immediately|now|asap))?$',
        r'(?:that says|saying)[:\s]+["\']?(.+?)["\']?(?:\s+(?:right away|immediately|now|asap))?$',
    ]:
        m = re.search(pattern, message or "", re.IGNORECASE)
        if m:
            body = m.group(1).strip().strip('\"\'')
            body = re.sub(r'\b(right away|immediately|now|asap|urgent)\b', '', body, flags=re.IGNORECASE).strip()
            break
    
    if not subject:
        if body:
            words = body.split()
            subject = ' '.join(words[:5]) + ('...' if len(words) > 5 else '')
        else:
            subject = "Message from Blue"
    if not body:
        body = "Hello! This is a message sent via Blue."
    
    return subject, body


def _post_to_model(payload: Dict, timeout: int = 120) -> Dict:
    """One HTTP call to the local model, serialized through the priority gate.

    Chat never took the gate. Duet, banter, panel and continuity all did, so
    the continuity reflection that fires after EVERY exchange was free to run
    against the same loaded model as the user's next question — two requests
    competing for one model. Measured cost to that question: +0.40s.

    The gate is taken here, at the HTTP call, rather than around a whole turn:
    tool execution, retrieval and retry backoff are not model work and must
    not hold it, or a slow web_search in chat would stall a running duet.
    Nested acquisitions are no-ops (see llm_slot), so the routes that already
    wrap whole turns keep their declared priority.
    """
    with llm_slot(foreground=True):
        response = _lm_model.post(LM_STUDIO_URL, payload, timeout=timeout)
    response.raise_for_status()
    return response.json()


def _stream_from_model(payload: Dict, on_token, timeout: int = 120,
                       prose_limit: Optional[int] = None,
                       visible_limit: Optional[int] = None) -> Dict:
    """A streamed call, assembled into exactly what a blocking call returns.

    Streaming here changes only WHEN text becomes visible, never what the rest
    of the pipeline sees. The tool loop, the output guards, the anti-parrot
    nets and the logging all receive the same completed
    {"choices":[{"message": ...}]} dict they always did — which matters,
    because those guards rewrite roughly one reply in seven and could not do
    so if the pipeline were handed fragments.

    ``on_token`` is called with each content delta. It is deliberately NOT
    called for tool-call deltas: a turn that ends in a tool call has no
    answer to show yet.

    ``prose_limit`` is for a forced call, whose answer is the call: once that
    many characters of text have come with no call started, the model is
    writing instead of calling, and the stream is closed with finish_reason
    "length" rather than left to run to the 8,192-token cap. The "auto" retry
    of a long-argument tool uses it too, with its words still shown.

    ``visible_limit`` is a short message's cap on the reply, in characters
    (blue/server/reply_budget.py). A turn that thinks has its reasoning
    allowance on top of the cap in max_tokens, which leaves the words that
    follow room to run on; past this many characters the stream is closed
    with finish_reason "length", as the cap would.

    The token counts come in a last chunk of their own, and only when asked
    for (stream_options.include_usage, checked against LM Studio 2026-10-05):
    the [LM] log line needs them on streamed turns too.
    """
    payload = {**payload, "stream": True,
               "stream_options": {"include_usage": True}}
    parts: List[str] = []
    tool_calls: Dict[int, Dict[str, Any]] = {}
    finish_reason = None
    prose_chars = 0
    model_id = None
    usage = None
    with llm_slot(foreground=True):
        with _lm_model.post(LM_STUDIO_URL, payload,
                            timeout=timeout, stream=True) as response:
            # Read the error body before the with-block closes the response.
            # Otherwise _lm_studio_recover sees '' — every streamed failure
            # was anonymous ("No models loaded" on 2026-08-19 left an empty
            # dump) and the context-overflow retrim could never fire.
            if getattr(response, "status_code", 200) >= 400:
                response.content
            response.raise_for_status()
            for raw in response.iter_lines():
                if not raw or not raw.startswith(b"data: "):
                    continue
                body = raw[6:].strip()
                if body == b"[DONE]":
                    break
                try:
                    chunk = json.loads(body)
                except ValueError:
                    continue
                model_id = chunk.get("model") or model_id
                usage = chunk.get("usage") or usage
                choice = (chunk.get("choices") or [{}])[0]
                finish_reason = choice.get("finish_reason") or finish_reason
                delta = choice.get("delta") or {}
                piece = delta.get("content")
                if piece:
                    parts.append(piece)
                    if on_token:
                        try:
                            on_token(piece)
                        except Exception as exc:
                            # A broken client pipe must not fail the turn: the
                            # reply still has to be logged, guarded and stored.
                            log.warning(f"[STREAM] token sink failed: {exc}")
                            on_token = None
                    prose_chars += len(piece)
                    if (prose_limit is not None and prose_chars > prose_limit
                            and not tool_calls):
                        # A call written out as text is still a call, and the
                        # loop runs it (parse_leaked_tool_call).
                        _text = "".join(parts)
                        if "<tool_call" not in _text and "<function=" not in _text:
                            print(f"   [FORCE] forced call wrote {prose_chars} chars "
                                  f"of text and no call — stopped")
                            finish_reason = "length"
                            break
                    if (visible_limit is not None and prose_chars > visible_limit
                            and not tool_calls):
                        # A call written out is left whole for the loop.
                        _text = "".join(parts)
                        if "<tool_call" not in _text and "<function=" not in _text:
                            print(f"   [LENGTH] reply passed its {visible_limit}-char "
                                  f"cap — stopped")
                            finish_reason = "length"
                            break
                for call in delta.get("tool_calls") or []:
                    index = call.get("index", 0)
                    slot = tool_calls.setdefault(
                        index,
                        {"id": "", "type": "function",
                         "function": {"name": "", "arguments": ""}},
                    )
                    if call.get("id"):
                        slot["id"] = call["id"]
                    fn = call.get("function") or {}
                    if fn.get("name"):
                        slot["function"]["name"] = fn["name"]
                    if fn.get("arguments"):
                        slot["function"]["arguments"] += fn["arguments"]

    message: Dict[str, Any] = {"role": "assistant", "content": "".join(parts)}
    if tool_calls:
        message["tool_calls"] = [tool_calls[i] for i in sorted(tool_calls)]
    result: Dict[str, Any] = {"choices": [{"message": message,
                                           "finish_reason": finish_reason or "stop"}]}
    if model_id:
        result["model"] = model_id
    if usage:
        result["usage"] = usage
    return result


# What the model may still reach for on a turn where the selector found no
# intent at all. The full array is 53 schemas, ~8,300 tokens, and because the
# schemas render AFTER the system message they are re-prefilled on EVERY turn:
# measured on two consecutive real turns, the stable cached prefix is ~6,400
# tokens and the tools are 79% of what gets re-processed, worth ~2.4s a turn.
#
# Chosen for cost-of-a-miss, not frequency: the physical acts, where phrasing
# varies most and a silent no-op is worst. Measured over 60 real messages the
# selector called conversational, the model reached for a tool in one of them
# — capture_camera on "look at the location" — and the reflex set keeps that
# save. Anything outside this set that the model wanted and could not call
# lands on detect_hallucinated_action, which forces the real tool on a retry.
_REFLEX_TOOL_NAMES = {
    "capture_camera", "view_image",           # the measured miss
    "control_lights", "control_music", "play_music",
    "create_reminder",
    "search_documents", "web_search",
    "get_weather", "get_local_time",
    # "update your memory: Athena is 11" reads as conversational to the
    # selector, and that is exactly the turn where a silent no-op is worst:
    # the model answers "I have updated my records" having saved nothing.
    "remember_fact",
}



# Tools that tied in the selector this turn: offered beside the reflex set.
_TURN_OFFER = threading.local()


def _chat_inject_vision(messages: List[Dict[str, Any]]) -> None:
    """Merge queued images into the last user message, with what Blue knows
    about who is in them.

    Mutates `messages` in place. This is the chat counterpart of
    `_inject_pending_vision`, which does the same for the email path with
    less context around it - the two are deliberately separate.
    """
    # Set in the camera-capture branch below, tested outside it. It was read
    # through locals().get() so an attached-images turn - which never takes
    # that branch - could not hit an unbound name. It never could anyway:
    # the test short-circuits on the same is_camera_capture condition that
    # binds it. Bound here instead, because a locals() string lookup is
    # invisible to every tool that reads this file, including the one that
    # reported it dead.
    _face_engine_handled = False
    # INJECT PENDING IMAGES as a NEW USER MESSAGE (CRITICAL FIX!)
    global _vision_queue
    # Sticky image follow-ups: if no new image is queued but the user is still
    # asking about the one they shared a moment ago, re-attach it so questions
    # like "what color is it?" work without re-uploading. Bounded window
    # (BLUE_IMAGE_MEMORY_MIN, default 5 minutes).
    global _recent_image_paths, _recent_image_at, _recent_image_window
    _reattached = False
    if (not _vision_queue.has_images() and _recent_image_paths
            and globals().get("_recent_image_window", "") == _chat_window()):
        import time as _t
        try:
            _win_min = int(os.environ.get("BLUE_IMAGE_MEMORY_MIN", "5"))
        except ValueError:
            _win_min = 5
        if (_t.time() - _recent_image_at) <= _win_min * 60:
            _lu = ""
            for _m in reversed(messages):
                if _m.get("role") == "user":
                    _cc = _m.get("content")
                    if isinstance(_cc, str):
                        _lu = _cc
                    elif isinstance(_cc, list):
                        _lu = " ".join(p.get("text", "") for p in _cc
                                       if isinstance(p, dict) and p.get("type") == "text")
                    break
            if _refers_to_recent_image(_lu):
                for _p in _recent_image_paths:
                    if os.path.exists(_p):
                        try:
                            # force: this window has just seen it, which is
                            # the point. Without it add_image skipped the
                            # photo as already viewed, every time, so the
                            # follow-up never worked (2026-05 to 2026-12-15).
                            _vision_queue.add_image(_p, os.path.basename(_p),
                                                    is_camera=False, force=True)
                        except Exception:
                            _swallowed()
                if _vision_queue.has_images():
                    _reattached = True
                    print("   [VISION] re-attached recent image for a follow-up")
    if _vision_queue.has_images():
        print(f"   [VISION] Injecting {len(_vision_queue.pending_images)} image(s)")
        _recognition = {
            "observer": _active_chat_robot().strip().lower(),
            "matches": [],
        }
        _set_turn_vision("_last_vision_recognition", _recognition)

        # Kid "look" frames (Vilda's iPad camera) are marked ambient: Blue gives a
        # warm, brief reaction instead of a forensic description, and we skip the
        # heavy face-recognition dump for speed.
        _is_ambient = any(getattr(img, 'is_ambient', False)
                          for img in _vision_queue.pending_images)

        # Build image message
        image_parts = []

        # Add header
        if any(img.is_camera_capture for img in _vision_queue.pending_images):
            # Get visual memory context if available
            recognition_context = ""
            if VISUAL_MEMORY_AVAILABLE:
                try:
                    vm = get_visual_memory()
                    # With the face engine running, the engine says who is
                    # in view; a stored look beside the image only invites
                    # naming someone from what they are wearing.
                    recognition_context = "\n\n" + vm.get_recognition_context(
                        include_appearance=not FACE_RECOGNITION_AVAILABLE)

                    # Get list of known people for enhanced understanding
                    people = vm.get_all_people()
                    known_people = [p['name'] for p in people]
                except Exception as e:
                    print(f"[VISUAL-MEMORY] Error loading context: {e}")
                    known_people = []

            # Build vision prompt (concise to reduce token overhead)
            if _is_ambient:
                # Vilda tapped "look" — she wants Blue to see her, not a report.
                vision_prompt_parts = [
                    "[LIVE CAMERA: Vilda just asked you to look at her through her "
                    "iPad camera. React warmly and naturally, like a friend who's "
                    "happy to see her — say hi, notice one nice thing, and answer "
                    "anything she asked. Keep it short, sweet and easy for an "
                    "8-year-old. Only mention what you can ACTUALLY see; if it's "
                    "blurry or dark, say so kindly and ask her to show you again.]"
                ]
            else:
                vision_prompt_parts = [
                    "[CAMERA IMAGE: Describe what you ACTUALLY see. Who, what, where, objects, lighting. "
                    "Be specific and accurate — describe only what's visible.]"
                ]

            # Add recognition context
            if recognition_context:
                vision_prompt_parts.append(recognition_context)

            # Deterministic face recognition (OpenCV SFace). Match the live
            # camera frame against enrolled reference photos BEFORE the LLM
            # sees it, then feed the model ground truth so it names people
            # reliably instead of guessing from descriptions. When this
            # succeeds we skip dumping reference photos into the prompt.
            if (FACE_RECOGNITION_AVAILABLE
                    and VISUAL_MEMORY_AVAILABLE
                    and not _is_ambient
                    and os.environ.get("BLUE_FACE_RECOGNITION", "1") != "0"):
                try:
                    _cam_path = next(
                        (img.filepath for img in _vision_queue.pending_images
                         if img.is_camera_capture), None)
                    if _cam_path:
                        _people_rows = vm.get_recognition_people()
                        _fr = FACE_ENGINE.identify_people(_cam_path, _people_rows)
                        if _fr.get("available"):
                            _face_engine_handled = True
                            _canonical_matches = {}
                            for _match in _fr.get("recognized", []):
                                _canonical = vm.resolve_person_name(_match.get("name"))
                                if not _canonical:
                                    continue
                                _confidence = _match.get("confidence")
                                _prior = _canonical_matches.get(_canonical)
                                if (_prior is None
                                        or float(_confidence or 0.0)
                                        > float(_prior.get("confidence") or 0.0)):
                                    _canonical_matches[_canonical] = {
                                        "name": _canonical,
                                        "confidence": _confidence,
                                        "method": "opencv_sface",
                                    }
                            _recognition["matches"] = list(
                                _canonical_matches.values())
                            _names = list(_canonical_matches)
                            _unknown = _fr.get("unknown_faces", 0)
                            _distant = _fr.get("distant_faces", 0)

                            # Clause for faces too small/far to identify — e.g. a
                            # photo held to the camera, or someone across the room.
                            def _distant_clause():
                                if not _distant:
                                    return ""
                                return (" Someone is too far away to make out clearly"
                                        if _distant == 1 else
                                        f" {_distant} people are too far away to make "
                                        f"out clearly") + " — don't guess who they are."

                            if _names:
                                _who = (", ".join(_names[:-1]) + " and " + _names[-1]
                                        if len(_names) > 1 else _names[0])
                                _line = (f"[FACE RECOGNITION: You recognize {_who} "
                                         f"in this view (matched by face). Refer to "
                                         f"them by name naturally.")
                                if _unknown:
                                    _line += (f" There {'is' if _unknown == 1 else 'are'} "
                                              f"also {_unknown} face"
                                              f"{'' if _unknown == 1 else 's'} you don't "
                                              f"recognize — don't guess who they are.")
                                _line += _distant_clause()
                                _line += "]"
                                vision_prompt_parts.append(_line)
                                print(f"   [FACE] recognized: {', '.join(_names)}"
                                      f"{f' (+{_unknown} unknown)' if _unknown else ''}"
                                      f"{f' (+{_distant} distant)' if _distant else ''}")
                            elif _unknown > 0:
                                _tail = ("it doesn't match anyone you've been "
                                         "introduced to" if _unknown == 1 else
                                         "none of them match anyone you've been "
                                         "introduced to")
                                _line = (f"[FACE RECOGNITION: There "
                                         f"{'is' if _unknown == 1 else 'are'} "
                                         f"{_unknown} face{'' if _unknown == 1 else 's'} "
                                         f"here but {_tail}. Don't guess a name.")
                                _line += _distant_clause() + "]"
                                vision_prompt_parts.append(_line)
                                print(f"   [FACE] {_unknown} face(s) unrecognized"
                                      f"{f', {_distant} distant' if _distant else ''}")
                            elif _distant > 0:
                                vision_prompt_parts.append(
                                    "[FACE RECOGNITION:"
                                    + _distant_clause().lstrip() + "]")
                                print(f"   [FACE] only distant face(s): {_distant}")
                except Exception as e:
                    print(f"   [FACE] recognition skipped: {e}")

            # Add recent visual history for scene change awareness
            if VISUAL_MEMORY_AVAILABLE:
                try:
                    history_context = vm.get_visual_history_context(
                        limit=3, observer=_active_chat_robot())
                    if history_context:
                        vision_prompt_parts.append("")
                        vision_prompt_parts.append(history_context)
                        # Add scene change detection hint
                        changes = vm.detect_scene_changes(
                            "", observer=_active_chat_robot())
                        if changes.get("has_previous"):
                            vision_prompt_parts.append(
                                f"\n[SCENE CONTEXT: Your last observation was {changes['time_since']} ago. "
                                f"Compare what you see NOW with what you saw before and note any changes.]"
                            )
                except Exception as e:
                    print(f"[VISUAL-MEMORY] Error loading visual history context: {e}")

            # Removed conflicting instruction - we want accurate description of the actual image

            image_parts.append({
                "type": "text",
                "text": "\n".join(vision_prompt_parts)
            })
        else:
            image_parts.append({"type": "text", "text": "[Images to analyze:]"})

        # Add each image
        for img_info in _vision_queue.pending_images:
            is_camera = img_info.is_camera_capture
            label = ("[Live view through Vilda's camera:]" if getattr(img_info, 'is_ambient', False)
                     else ("[Your current view:]" if is_camera else f"Image: {img_info.filename}"))

            image_parts.append({"type": "text", "text": f"\n{label}"})

            image_data = encode_image_to_base64(img_info.filepath)
            if image_data:
                image_parts.append(image_data)
                # Debug: Check if image data is valid
                if isinstance(image_data, dict) and 'image_url' in image_data:
                    data_preview = str(image_data['image_url'].get('url', ''))[:100]
                    print(f"   [VISION] Added {img_info.filename} (size: {len(data_preview)} chars in preview)")
                else:
                    print(f"   [VISION] Added {img_info.filename} (non-standard format: {type(image_data)})")
            else:
                print(f"   [VISION-ERROR] Failed to encode image: {img_info.filename}")

        # (vision prompt already added above — no need for duplicate reminder)

        # Fallback: attach reference photos so Blue can recognize by visual
        # comparison when the deterministic face engine isn't available (no
        # OpenCV face models / offline). When the engine already produced a
        # result above we skip this — embedding matches beat LLM eyeballing
        # and save tokens. Bounded and best-effort; BLUE_RECOGNITION_REFS=0
        # disables it entirely.
        try:
            _is_cam = any(img.is_camera_capture for img in _vision_queue.pending_images)
            _ref_cap = int(os.environ.get("BLUE_RECOGNITION_REFS", "3"))
            if (_is_cam and _ref_cap > 0 and VISUAL_MEMORY_AVAILABLE
                    and not _is_ambient
                    and not _face_engine_handled):
                _refs = get_visual_memory().entities_with_images("person")
                _refs = sorted(_refs, key=lambda p: p.get("last_seen") or "",
                               reverse=True)[:_ref_cap]
                if _refs:
                    image_parts.append({"type": "text", "text": (
                        "\n[KNOWN PEOPLE — reference photos follow. Compare the "
                        "current view above against them. If someone in the view "
                        "matches one of these people, name them; if no one "
                        "matches, say you don't recognize the person. Don't guess.]"
                    )})
                    for _p in _refs:
                        _enc = encode_image_to_base64(_p["image_path"])
                        if _enc:
                            image_parts.append({"type": "text",
                                                "text": f"\nReference — {_p['name']}:"})
                            image_parts.append(_enc)
                            print(f"   [VISION] attached reference photo for {_p['name']}")
        except Exception as e:
            print(f"   [VISION] reference-photo attach skipped: {e}")

        # Attach the image(s) to the LAST user message as proper multimodal
        # content (text + image in ONE turn) instead of a separate trailing
        # user message. A separate turn created two consecutive user messages;
        # normalization then merged them and DROPPED the user's typed text — so
        # a question asked alongside an image was lost, and the doubled user
        # turn is exactly what strict vision models choke on. Merging keeps the
        # question with its image.
        _attached_to_user = False
        for _ui in range(len(messages) - 1, -1, -1):
            if messages[_ui].get("role") == "user":
                _uc = messages[_ui].get("content")
                if isinstance(_uc, list):
                    messages[_ui]["content"] = _uc + image_parts
                else:
                    _txt = (_uc or "").strip()
                    messages[_ui]["content"] = (
                        ([{"type": "text", "text": _uc}] if _txt else []) + image_parts
                    )
                _attached_to_user = True
                break
        if not _attached_to_user:
            messages.append({"role": "user", "content": image_parts})

        print(f"   [VISION] Images merged into user message")
        # Save image paths before clearing so we can link the LLM's response to
        # the image. Not for a photo brought back for a follow-up: it was
        # logged as an observation when first seen, and "it's navy blue" is
        # not a new one.
        _shown_paths = [img.filepath for img in _vision_queue.pending_images]
        _set_turn_vision("_last_vision_image_paths",
                         [] if _reattached else list(_shown_paths))
        # Remember this image for short-window chat follow-ups.
        import time as _t
        _recent_image_paths = _shown_paths
        _recent_image_at = _t.time()
        _recent_image_window = _chat_window()
        _vision_queue.mark_as_viewed()
        _vision_queue.clear()


_LONG_ARGUMENT_TOOLS = {"create_document", "create_note", "update_note",
                        "send_gmail", "reply_gmail", "write_file"}
_LONG_ARGUMENT_MAX_TOKENS = 8192

# A forced call (tool_choice "required") that writes text has failed: its
# answer was supposed to be the call. Such text is never shipped longer than
# this (blue/server/tool_pipeline.py), and a streamed forced call is stopped
# once it has written _FORCED_STREAM_ABORT_CHARS with no call started — the
# extra room is for a short lead-in before a late call. On 2026-10-05 a forced
# create_reminder wrote 6,976 characters arguing with itself; on 09-27 a
# forced send_gmail ran 214 s and shipped 3,020.
_FORCED_PROSE_MAX_CHARS = 600
_FORCED_STREAM_ABORT_CHARS = 1500
# The forced call of any other tool is a short JSON object (create_reminder's
# is under 100 tokens), so a blocking one gets this cap and fails fast when it
# writes words instead: on 2026-10-05 a blocking forced create_reminder ran
# its full 2,048 tokens of prose before the picked-time fallback, 40-56 s.
_FORCED_SHORT_MAX_TOKENS = 512


def _chat_max_tokens() -> int:
    """The reply cap for chat turns; override with BLUE_CHAT_MAX_TOKENS."""
    try:
        return max(256, int(os.environ.get("BLUE_CHAT_MAX_TOKENS", "2048")))
    except ValueError:
        return 2048


from blue.server import thinking as _thinking
from blue.server import reply_budget as _reply_budget
from blue.server import runaway as _runaway
from blue.server import syllabus_sections as _syllabus_sections

# Whether the model thinks first is decided per chat turn
# (blue/server/thinking.py) and sent as `reasoning_effort`. Checked against
# the loaded qwen3.8-27b on 2026-10-05: "none" gave 0 reasoning tokens on a
# greeting (0.6 s); "medium" reasoned on a real question (49 and 72 tokens,
# blocking and streamed) where the same question with no field drew none. With
# no field, all 116 harness calls that morning had reasoned.
#
# Alex's call (2026-10-06): the lighter setting. "low" still reasons, but on
# 10-05 it cut the reasoning on heavy turns by about half against "medium" (an
# opinion turn 19.2 s -> 12.1 s, lab ideas 26.7 s -> 20.1 s; light turns about
# the same). BLUE_THINKING_EFFORT overrides it with "low", "medium" or "high".
_THINKING_EFFORTS = ("low", "medium", "high")


def _thinking_effort() -> str:
    effort = (os.environ.get("BLUE_THINKING_EFFORT") or "low").strip().lower()
    return effort if effort in _THINKING_EFFORTS else "low"


_REASONING_EFFORT = {_thinking.THINK_OFF: "none", _thinking.THINK_ON: _thinking_effort()}


def _reasoning_effort_for(thinking) -> str:
    """The reasoning_effort a turn's decision goes out as. The chat page's
    Speed setting (blue/model_settings.py) is read on every call: "off" means
    no turn thinks; otherwise a turn that thinks does so at that effort.
    Unset, it is BLUE_THINKING_EFFORT or "low", as before."""
    if thinking != _thinking.THINK_ON:
        return _REASONING_EFFORT[_thinking.THINK_OFF]
    chosen = _model_settings.thinking()
    return _REASONING_EFFORT[_thinking.THINK_OFF] if chosen == "off" else chosen

# Which models think at all. Blue asks for no model by name (Alex, 10-07:
# "use whatever is loaded"), so the thinking adapts to the one answering.
# qwen/qwen3.8-27b is measured: at "low", 11 of 11 calls under the chat prompt
# (10-05..10-07) finished reasoning in 96-2,396 chars (median 390) and
# answered. On 10-07 Alex loaded qwen/qwen3.6-35b-a3b for a class demo, and
# at "low" it reasoned for 2,145-12,166 chars (median 5,116): 4 of its 11
# chat calls ran out of max_tokens with no words at all (10125, 10143, 10147,
# 10151), each costing a second call, and 10151's empty draft went out as a
# self-introduction. At "none" it answered 10 of 10 with no reasoning. Room
# for 12k chars of hidden reasoning on "wrong room" would be ~3,000 tokens of
# waiting, so a model not on this list answers without thinking, and so does
# one not known yet. BLUE_THINKING_MODELS, comma-separated LM Studio model
# ids, replaces the list ("" for no thinking on any model).
_THINKING_MODELS_DEFAULT = "qwen/qwen3.8-27b"


def _thinking_models() -> frozenset:
    raw = os.environ.get("BLUE_THINKING_MODELS")
    raw = _THINKING_MODELS_DEFAULT if raw is None else raw
    return frozenset(m.strip().lower() for m in raw.split(",") if m.strip())


def _model_thinks(model) -> bool:
    """Whether the model with this LM Studio id may be asked to think."""
    return bool(model) and model.strip().lower() in _thinking_models()


# Loaded models that refused the field, each named once in the log; it is not
# sent to them again.
_REASONING_REFUSED_BY: set = set()


def _reasoning_field_refused() -> bool:
    return _lm_loaded_model["id"] in _REASONING_REFUSED_BY


def _thinking_allowance(payload) -> int:
    """Room for the reasoning when this request asks for some."""
    effort = payload.get("reasoning_effort")
    return _thinking.THINKING_ALLOWANCE_TOKENS if effort and effort != "none" else 0


def _reasoning_refused(body) -> bool:
    """True when LM Studio's error is about reasoning_effort: the model is
    remembered and the caller asks again without the field."""
    if "reasoning_effort" not in (body or ""):
        return False
    _model = _lm_loaded_model["id"]
    if _model not in _REASONING_REFUSED_BY:
        _REASONING_REFUSED_BY.add(_model)
        print(f"   [THINKING] LM Studio refused reasoning_effort for "
              f"{_model or 'the loaded model'} — no longer sending it: "
              f"{str(body)[:160]}")
    return True


def _reply_cap_applies(payload, reply_cap, force_tool=None,
                       force_choice="required") -> bool:
    """Whether a short message's reply cap holds for this request. Not on a
    forced call, whose answer is the call; nor where a tool that carries a
    whole body in its arguments is offered (a selector tie can offer
    send_gmail or create_document): the call would be cut off mid-JSON."""
    if not reply_cap or (force_tool and force_choice == "required"):
        return False
    return not any((t.get("function") or {}).get("name") in _LONG_ARGUMENT_TOOLS
                   for t in payload.get("tools") or [])


def _lm_studio_payload(messages, *, include_tools, force_tool, iteration,
                       tool_scope, force_choice="required", thinking=None,
                       reply_cap=None):
    """Assemble the request body: the turn, the tools it may use, and a trim
    to fit the model's input budget.

    Takes `messages` by value - it normalises a local copy rather than the
    caller's list.

    `force_tool` narrows the tools to that one; `force_choice` is its
    tool_choice. "required" forces the call; "auto" is the loop's one retry
    after a forced call came back as words, where words are a fair answer.

    `thinking` is the turn's decision (blue/server/thinking.py), sent as
    reasoning_effort. Thinking on gets THINKING_ALLOWANCE_TOKENS on top of
    the cap: the reasoning is generated inside max_tokens, and on 10-05 it
    took all 2,048 of a reading report's. None (Panel and the other callers
    that don't decide) sends "none": with no field the call took LM Studio's
    per-model default, "Extra High" on 2026-10-08. A forced call
    ("required") never thinks; the decision is for the calls after the tool
    has run. Nor does any call to a model that is not in
    BLUE_THINKING_MODELS (_model_thinks).

    `reply_cap` is a short message's cap on the visible reply, in tokens
    (blue/server/reply_budget.py): it replaces the chat cap, and the
    reasoning allowance goes on top of it (see _reply_cap_applies for where
    it does not).
    """
    # Final-pass normalization for strict chat templates (Qwen et al.).
    # Ensures: leading systems, alternating user/assistant, starts with user
    # after system, no consecutive same-role turns. The sanitizer drops
    # stale assistant turns and can leave consecutive user turns or an
    # orphan leading assistant — those make Qwen 400 with "No user query
    # found in messages" before any inference even runs.
    messages = _normalize_message_alternation(messages)
    # First: the same lookup reads which model is loaded (_lm_loaded_model),
    # and that decides whether this call may think.
    _budget = _lm_input_budget()

    payload = {
        "messages": messages,
        "temperature": 0.8,  # Slightly higher for more variation
        # Was -1 (unlimited): on 2026-09-23 a reply looped to 99,666 chars.
        # 2048 tokens (~8,000 chars) still fits a full letter or syllabus
        # review; blue/server/runaway.py trims whatever loops inside it.
        # A forced document, note or email carries its whole body in the
        # tool arguments; 2048 tokens would cut the JSON off mid-document.
        # Not on the "auto" retry: that one follows a forced call that wrote
        # words instead, and words are what it is likely to write again
        # (call_lm_studio gives it back to a streamed retry, which it stops).
        "max_tokens": (_LONG_ARGUMENT_MAX_TOKENS if (force_tool in _LONG_ARGUMENT_TOOLS
                                                     and force_choice == "required")
                       else _FORCED_SHORT_MAX_TOKENS if (include_tools and force_tool
                                                         and force_choice == "required")
                       else _chat_max_tokens()),
        "stream": False,
    }
    _effort = _reasoning_effort_for(thinking)
    # A forced call's answer is the call. With "medium" a forced send_gmail
    # had 9,728 tokens of room, and this model's reasoning streams as
    # delta.reasoning_content, which the stop on prose in _stream_from_model
    # never counts: about 4.5 minutes at the 35 tok/s measured live, the 214 s
    # of 09-27's forced send moved out of sight (S4 final review).
    if _effort and include_tools and force_tool and force_choice == "required":
        _effort = _REASONING_EFFORT[_thinking.THINK_OFF]
    # A model not known to finish its reasoning answers without it (see
    # _THINKING_MODELS_DEFAULT): on 10-07 the 35B starved 4 of 11 such calls.
    if (_effort and _effort != _REASONING_EFFORT[_thinking.THINK_OFF]
            and not _model_thinks(_lm_loaded_model["id"])):
        print(f"   [MODEL] {_lm_loaded_model['id'] or 'the loaded model (not known yet)'} "
              "is not in BLUE_THINKING_MODELS — answering without thinking")
        _effort = _REASONING_EFFORT[_thinking.THINK_OFF]
    if _effort and not _reasoning_field_refused():
        payload["reasoning_effort"] = _effort
        payload["max_tokens"] += _thinking_allowance(payload)

    if include_tools:
        # CRITICAL FIX: After iteration 1, filter out "memory/organization" tools that cause loops
        tools_to_use = TOOLS
        if iteration > 1:
            # Block tools that the model overuses after getting initial results
            blocked_tools = {
                'create_note', 'create_document', 'remember_person', 'remember_place',
                'set_timer', 'create_task', 'get_tasks', 'complete_task',
                'who_do_i_know', 'view_image', 'capture_camera', 'recall_visual_memory',
                'email_snapshot'
            }
            tools_to_use = [
                tool for tool in TOOLS
                if tool['function']['name'] not in blocked_tools
            ]
            print(f"   [FILTER] Iteration {iteration}: Blocked {len(TOOLS) - len(tools_to_use)} overused tools")

        # Applied last so it composes with the iteration filter above rather
        # than being silently replaced by it.
        if tool_scope == "reflex" and not force_tool:
            _extra = set(getattr(_TURN_OFFER, "tools", ()) or ())
            reflex = [t for t in tools_to_use
                      if t['function']['name'] in _REFLEX_TOOL_NAMES
                      or t['function']['name'] in _extra]
            if reflex:
                print(f"   [TOOLS] Conversational turn — offering {len(reflex)} "
                      f"reflex tools instead of {len(tools_to_use)}")
                tools_to_use = reflex

        if force_tool:
            # Filter tools to ONLY the forced tool so "required" has no other choice
            forced_tools = [t for t in TOOLS if t['function']['name'] == force_tool]
            if forced_tools:
                payload["tools"] = forced_tools
                payload["tool_choice"] = force_choice
                print(f"   [FORCE-TOOLS] Filtered to only: {force_tool}"
                      + ("" if force_choice == "required" else f" ({force_choice})"))
            else:
                print(f"   [FORCE-TOOLS] WARNING: {force_tool} not found in TOOLS, falling back to auto")
                payload["tools"] = tools_to_use
                payload["tool_choice"] = "auto"
        else:
            payload["tools"] = tools_to_use
            payload["tool_choice"] = "auto"

    # Prose penalties, unless this is a forced call whose answer is the JSON
    # arguments (_penalties_for).
    payload.update(_penalties_for(payload))

    # A short message's reply: the cap is on what he says, and the reasoning
    # allowance stays on top of it. Only where the reasoning is ours to size:
    # a model that refused reasoning_effort may think inside the cap, and
    # call_lm_studio holds its words to it as they arrive instead.
    if ("reasoning_effort" in payload
            and _reply_cap_applies(payload, reply_cap, force_tool, force_choice)):
        _allowance = _thinking_allowance(payload)
        payload["max_tokens"] = (min(payload["max_tokens"] - _allowance,
                                     int(reply_cap)) + _allowance)

    # Token-budget guard: trim oldest non-system history if the request would
    # overflow LM Studio's context. Sized from the LOADED model's real context
    # (see _lm_input_budget, read above); override via
    # BLUE_LM_INPUT_BUDGET_TOKENS.
    _trimmed, _dropped = _trim_messages_for_budget(
        payload['messages'], payload.get('tools'), _budget,
        min_keep_tail=4,   # never trim away the last ~2 exchanges
    )
    if _dropped:
        _before = len(payload['messages'])
        # Re-normalize AFTER trimming: dropping the oldest turns can re-create
        # an orphan leading assistant or a severed tool result, which makes
        # strict Qwen templates 400 with "No user query found in messages".
        payload['messages'] = _normalize_message_alternation(_trimmed)
        _approx = _estimate_payload_tokens(payload['messages'], payload.get('tools'))
        print(
            f"   [TRIM] Dropped {_dropped} oldest msg(s) to fit budget "
            f"({_budget}t budget, ~{_approx}t after; {_before}->{len(payload['messages'])} msgs)",
            flush=True,
        )
    return payload


# Why the last chat model call on this thread failed, for the honest
# out-of-character reply (model_unavailable_reply). None after a success.
_LM_FAILURE = threading.local()

# What this thread's chat turn asked of the model: the thinking decision and
# each call's token counts, for the [LM] line beside [TIMING]. Where a slow
# reply's time went was invisible: on 10-05, 81% of generated tokens were
# hidden reasoning and nothing in the server log said so.
_LM_TURN = threading.local()
# The model that answered the last turn, to name a change once (a reload
# switched the model's thinking default on 10-05 with nothing in the log).
_LM_MODEL_SEEN = {"id": None, "warned": set()}


def _lm_turn_reset(thinking=None):
    _LM_TURN.thinking = thinking
    _LM_TURN.reply_cap = None
    _LM_TURN.calls = []
    # The turn's system message and the short-message note pinned beside its
    # words, for the guards' regenerations (turn_completion._regen_once).
    _LM_TURN.system = None
    _LM_TURN.reply_note = ""
    # The turn's last chat call (call_lm_studio): its messages, tool results
    # included, and the room its words had. An empty draft is asked for
    # again from there (reply_guards.guard_identity).
    _LM_TURN.last_call = None


def _lm_turn_note(result, payload) -> None:
    """Record one chat call's model id and token counts for this turn.

    The response names the model that answered: that is the one the next
    call's thinking is decided for (_model_thinks)."""
    usage = (result or {}).get("usage") or {}
    details = usage.get("completion_tokens_details") or {}
    cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    answered = (result or {}).get("model")
    if answered and answered != _lm_loaded_model["id"]:
        _lm_loaded_model["id"] = answered
        _lm_budget_cache["at"] = 0.0    # its context may differ: read it again
    if answered:
        # The model to ask for by name once nothing is loaded (Bionic).
        _lm_model.remember(answered)
    model = answered or _lm_loaded_model["id"]
    print(f"   [MODEL] {model or 'unknown'} "
          f"(sent {payload.get('reasoning_effort') or 'no reasoning_effort'})")
    calls = getattr(_LM_TURN, "calls", None)
    if calls is None:
        calls = _LM_TURN.calls = []
    calls.append({
        "model": model,
        "effort": payload.get("reasoning_effort"),
        "prompt": usage.get("prompt_tokens"),
        "cached": cached,
        "reasoning": details.get("reasoning_tokens"),
        "completion": usage.get("completion_tokens"),
    })
    seen = _LM_MODEL_SEEN["id"]
    if model and seen and model != seen and model not in _LM_MODEL_SEEN["warned"]:
        _LM_MODEL_SEEN["warned"].add(model)
        print(f"   [MODEL] WARNING: the loaded model changed: {seen} -> {model}. "
              "Its thinking default and speed may differ.")
    if model:
        _LM_MODEL_SEEN["id"] = model


def _lm_turn_summary() -> str:
    """One log line: model, thinking decision and token counts of this turn's
    chat calls. Empty when the turn made none."""
    calls = getattr(_LM_TURN, "calls", None) or []
    if not calls:
        return ""

    def total(key):
        values = [c[key] for c in calls if isinstance(c.get(key), int)]
        return f"{sum(values)}t" if values else "?"

    models = ", ".join(dict.fromkeys(c["model"] or "?" for c in calls))
    thinking = getattr(_LM_TURN, "thinking", None) or "default"
    efforts = ", ".join(dict.fromkeys(c["effort"] or "-" for c in calls))
    cached = (f" (cached {total('cached')})"
              if any(isinstance(c.get("cached"), int) for c in calls) else "")
    cap = getattr(_LM_TURN, "reply_cap", None)
    return (f"   [LM] model {models}, thinking {thinking} (sent {efforts}), "
            + (f"reply cap {cap}t, " if cap else "")
            + f"{len(calls)} call{'s' if len(calls) != 1 else ''}: "
            f"prompt {total('prompt')}{cached}, reasoning {total('reasoning')}, "
            f"completion {total('completion')}"
            + _lm_ignored_none([c for c in calls if c["effort"] == "none"]))


def _lm_ignored_none(calls) -> str:
    """A warning when calls sent reasoning_effort "none" and reasoned anyway —
    the switch this whole decision rests on stopped working."""
    spent = sum(c["reasoning"] for c in calls if isinstance(c.get("reasoning"), int))
    return (f" — WARNING: reasoned {spent}t though sent none" if spent else "")


def _lm_retry_line(result, effort) -> str:
    """The [LM] line for one guard regeneration (turn_completion._regen_once).

    Those go through _raw_call_llm and bt._LM.chat, not call_lm_studio, and
    run after the turn's [LM] line is printed — yet they are the calls that
    came back empty on 10-05, reasoning having used all 500 and all 900
    tokens. Says what the retry sent and spent, and whether it came back
    with nothing."""
    result = result if isinstance(result, dict) else {}
    if result.get("error"):
        return f"   [LM] retry (sent {effort or '-'}) failed: {str(result['error'])[:160]}"
    usage = result.get("usage") or {}
    reasoning = (usage.get("completion_tokens_details") or {}).get("reasoning_tokens")
    choice = (result.get("choices") or [{}])[0] or {}
    content = ((choice.get("message") or {}).get("content") or "").strip()

    def count(value):
        return f"{value}t" if isinstance(value, int) else "?"

    line = (f"   [LM] retry (sent {effort or '-'}): prompt "
            f"{count(usage.get('prompt_tokens'))}, reasoning {count(reasoning)}, "
            f"completion {count(usage.get('completion_tokens'))}, "
            f"finish {choice.get('finish_reason') or '?'}"
            + ("" if content else ", EMPTY reply"))
    if effort == "none":
        line += _lm_ignored_none([{"reasoning": reasoning}])
    return line


def _classify_lm_failure(e, body):
    """Name a model-call failure: no_model, unreachable, timeout, dropped,
    server_error, rejected or unknown.

    A streamed read timeout arrives as ConnectionError(ReadTimeoutError) and a
    mid-stream drop as ChunkedEncodingError, so both are checked before the
    generic connection error.
    """
    import urllib3
    cause = e.args[0] if getattr(e, "args", None) else None
    if (isinstance(e, requests.exceptions.ReadTimeout)
            or isinstance(cause, urllib3.exceptions.ReadTimeoutError)):
        return "timeout"
    if (isinstance(e, requests.exceptions.ChunkedEncodingError)
            or (isinstance(e, requests.exceptions.ConnectionError)
                and isinstance(cause, urllib3.exceptions.ProtocolError))):
        return "dropped"
    if isinstance(e, requests.exceptions.ConnectionError):
        return "unreachable"
    if re.search(r"no models? (?:are )?loaded|model (?:is )?not loaded",
                 body or "", re.I):
        return "no_model"
    status = getattr(getattr(e, "response", None), "status_code", 0) or 0
    return "server_error" if status >= 500 else "rejected" if status >= 400 else "unknown"


_LM_DUMP_DIR = os.path.join("data", "logs", "lm_studio_dumps")
_LM_DUMP_KEEP = 200


def _lm_studio_recover(e, payload):
    """What to do when LM Studio refuses the request.

    A context overflow earns one retry at a smaller budget. Anything else is
    dumped to data/logs/lm_studio_dumps/lm_studio_400_dump_*.json, which is
    the first thing to read when the model starts 400ing. Returns the retry's
    result, or None.
    """
    # Self-heal on context overflow: parse the model's real context size out
    # of the error, retrim to fit, retry once. Avoids depending on the
    # user's LM Studio context-length setting matching our budget.
    #
    # LM Studio has used several wordings. The original `n_keep: 5188 >=
    # n_ctx: 4096` was the only one matched, so when the message changed to
    # "request (8971 tokens) exceeds the available context size (8192
    # tokens)" the self-heal silently stopped firing and overflows just
    # failed the turn — that is the form in all three most recent dumps.
    body = getattr(getattr(e, 'response', None), 'text', '') or ''
    _ctx_match = (
        re.search(r'n_ctx:\s*(\d+)', body)
        or re.search(r'available context size (?:is )?\(?(\d+)', body)
        or re.search(r'context (?:size|length) (?:of )?(\d+)', body)
    )
    # Some overflow errors name no number at all ("Context size has been
    # exceeded.") — the newest form, and the one in the most recent dump.
    # Nothing can be parsed, so fall back to halving the current budget and
    # retrying rather than failing the turn outright.
    _ctx_unnumbered = bool(
        not _ctx_match
        and re.search(r'context (?:size|length).{0,30}exceed', body, re.I)
    )
    if _ctx_match or _ctx_unnumbered:
        _n_ctx = (int(_ctx_match.group(1)) if _ctx_match
                  else max(2048, _lm_input_budget() // 2))
        _retry_budget = max(256, int(_n_ctx * 0.7))
        _retrimmed, _dropped_now = _trim_messages_for_budget(
            payload['messages'], payload.get('tools'), _retry_budget,
            min_keep_tail=4,
        )
        # The model's real context genuinely can't fit the protected tail:
        # sacrifice the tail before sacrificing tools.
        if _estimate_payload_tokens(_retrimmed, payload.get('tools')) > _n_ctx:
            _retrimmed, _dropped_now = _trim_messages_for_budget(
                payload['messages'], payload.get('tools'), _retry_budget,
            )

        # Last resort: if even the minimal-message payload still overflows
        # n_ctx, drop tools entirely. The model loses tool-calling on this
        # one request but at least returns a real reply instead of failing
        # — and the selector usually already decided no tool was needed.
        _tools_dropped = False
        if (_estimate_payload_tokens(_retrimmed, payload.get('tools')) > _n_ctx
                and payload.get('tools')):
            payload.pop('tools', None)
            payload.pop('tool_choice', None)
            _tools_dropped = True
            _retrimmed, _dropped_now = _trim_messages_for_budget(
                payload['messages'], None, _retry_budget,
            )

        if len(_retrimmed) < len(payload['messages']) or _tools_dropped:
            _est = _estimate_payload_tokens(_retrimmed, payload.get('tools'))
            _extra = " + dropped tools" if _tools_dropped else ""
            print(
                f"   [TRIM] LM Studio n_ctx={_n_ctx}; retrying with "
                f"budget {_retry_budget}t (dropped {_dropped_now} msg(s)"
                f"{_extra}, ~{_est}t after)",
                flush=True,
            )
            payload['messages'] = _normalize_message_alternation(_retrimmed)
            try:
                return _post_to_model(payload)
            except Exception as e2:
                print(f"[ERROR] Retry after n_ctx trim also failed: {e2}")
                e = e2
                body = getattr(getattr(e2, 'response', None), 'text', '') or body
        else:
            print(
                f"   [TRIM] LM Studio n_ctx={_n_ctx} but already minimal "
                f"(system+last user, no tools). Cannot retry.",
                flush=True,
            )

    print(f"[ERROR] Error calling LM Studio: {e}")
    _LM_FAILURE.kind = ("overflow" if (_ctx_match or _ctx_unnumbered)
                        else _classify_lm_failure(e, body))
    _LM_FAILURE.detail = (body or repr(e))[:160]
    _LM_FAILURE.dump = ""
    # On 400, dump the offending payload + LM Studio's error body so we can
    # see what was wrong. Strips base64 image data to keep the dump small.
    try:
        import datetime as _dt
        stamp = _dt.datetime.now().strftime('%Y%m%d_%H%M%S')
        # Under data/logs since 2026-12-15 (150 of them had piled up at the
        # repo root), relative to the working folder like before, and only
        # the newest _LM_DUMP_KEEP are kept.
        os.makedirs(_LM_DUMP_DIR, exist_ok=True)
        dump_path = os.path.join(_LM_DUMP_DIR, f"lm_studio_400_dump_{stamp}.json")
        try:
            _old = sorted(n for n in os.listdir(_LM_DUMP_DIR)
                          if n.startswith("lm_studio_400_dump_"))
            for _n in _old[:max(0, len(_old) - _LM_DUMP_KEEP + 1)]:
                os.remove(os.path.join(_LM_DUMP_DIR, _n))
        except OSError:
            pass
        slim_messages = []
        for m in payload.get('messages', []):
            slim = dict(m)
            c = slim.get('content')
            if isinstance(c, list):
                slim['content'] = [
                    {**p, 'image_url': {'url': '<base64-stripped>'}} if isinstance(p, dict) and p.get('type') == 'image_url' else p
                    for p in c
                ]
            slim_messages.append(slim)
        slim_payload = {**payload, 'messages': slim_messages}
        import json as _json
        with open(dump_path, 'w', encoding='utf-8') as f:
            _json.dump({
                'lm_studio_error_body': body[:4000],
                # An empty body was ambiguous: a refused connection and a
                # streamed 400 looked the same.
                'exception': f"{type(e).__name__}: {e}"[:500],
                'failure_kind': _LM_FAILURE.kind,
                'streamed': bool(getattr(_LM_FAILURE, "streamed", False)),
                'request_payload': slim_payload,
                'message_count': len(payload.get('messages', [])),
                'message_roles': [m.get('role') for m in payload.get('messages', [])],
                'system_message_lengths': [
                    len(m.get('content', '')) if isinstance(m.get('content'), str) else 'list'
                    for m in payload.get('messages', []) if m.get('role') == 'system'
                ],
            }, f, indent=2, default=str)
        print(f"[DEBUG] Dumped failing request to: {dump_path}")
        _LM_FAILURE.dump = dump_path
    except Exception as dump_err:
        print(f"[DEBUG] Could not write dump: {dump_err}")
    return None

def _reply_starved(result, visible_limit) -> bool:
    """A reply that the reasoning left no room: cut off by max_tokens with
    under a third of a short message's cap (`visible_limit`, in characters)
    written, or with no words at all where there is no cap (None). The
    allowance on top of the cap is 1,536 tokens, and two of the 10-05
    harness's short turns reasoned for 1,945 and 2,062. On 10-07 the answer
    after "wrong room"'s search (#10151), which has no cap, reasoned for
    12,166 characters and wrote nothing.

    A tool call cut off under a short message's cap is starved too: after
    1,700 tokens of reasoning, a reflex call (a search, a reminder) has about
    50 left for its arguments, and run_tool_loop answers a cut call with
    "[System: that was cut off at the length limit…]". Asked again without
    thinking, the call has the whole cap. Without a cap, a cut call is more
    likely a long body that would be cut again."""
    try:
        choice = result["choices"][0]
        message = choice["message"]
    except (KeyError, IndexError, TypeError):
        return False
    if choice.get("finish_reason") != "length":
        return False
    if message.get("tool_calls"):
        return bool(visible_limit)
    words = strip_reasoning_tags(message.get("content") or "") or ""
    return len(words.strip()) < (visible_limit // 3 if visible_limit else 1)


def _hold_to_reply_cap(result, visible_limit) -> None:
    """Hold a short message's reply to its cap, in place.

    A thinking turn's words have the reasoning allowance to run on, and one
    stopped by max_tokens ends mid-sentence: either way the reply ends on its
    last full sentence within the cap, with finish_reason "length". A tool
    call, made or written out, is left whole."""
    choice = result["choices"][0]
    message = choice["message"]
    text = message.get("content")
    if (message.get("tool_calls") or not isinstance(text, str)
            or written_tool_calls(text)):
        return
    words = strip_reasoning_tags(text) or ""
    if len(words) <= visible_limit and choice.get("finish_reason") != "length":
        return
    held = _runaway.cut_to_length(words, visible_limit)
    if held != text:
        print(f"   [LENGTH] reply held to its cap: {len(text)} -> {len(held)} chars")
        message["content"] = held
    choice["finish_reason"] = "length"


def call_lm_studio(messages: List[Dict], include_tools: bool = True, force_tool: str = None, iteration: int = 1,
                   on_token=None, tool_scope: str = "full",
                   force_choice: str = "required", thinking: Optional[str] = None,
                   reply_cap: Optional[int] = None) -> Dict:
    """One chat call. `thinking` is the turn's decision (see
    _lm_studio_payload); None means no thinking. `reply_cap` is a
    short message's cap on the visible reply, in tokens
    (blue/server/reply_budget.py); None for none."""

    # NOTE: tool_choice="required" with a single-tool filter already guarantees
    # the model will call the right tool. We only add text hints for tools where
    # the model needs guidance on PARAMETERS (like gmail workflows).
    # (It does not guarantee it: on 2026-10-05 a forced create_reminder came
    # back as 6,976 characters of text — see tool_pipeline._forced_call_failed.)
    _forced_call = bool(force_tool and include_tools and force_choice == "required")
    if _forced_call:
        messages = messages.copy()
        last_msg = messages[-1]
        if last_msg.get("role") == "user":
            original = last_msg["content"]
            # Only inject hints for tools that need parameter guidance
            instructions = {
                "read_gmail": "[Use read_gmail to check the email inbox.]",
                "send_gmail": "[Use send_gmail. Extract the recipient email address and message content from the request.]",
                "reply_gmail": "[Use reply_gmail to reply to these emails.]",
                "capture_camera": "[Use capture_camera to see what's in front of you.]",
                "email_snapshot": "[Use email_snapshot to take a new photo and email it. Leave 'to' empty when it's for Alex/'me'.]",
            }

            # Special handling for fanmail read-first workflow
            if force_tool == "read_gmail" and 'fanmail' in original.lower() and 'reply' in original.lower():
                instructions["read_gmail"] = "[FANMAIL: Use read_gmail with query 'subject:Fanmail' and include_body=true. After reading, reply with specific details from their message.]"

            if force_tool in instructions:
                messages[-1] = {"role": "user", "content": f"{original}\n\n{instructions[force_tool]}"}

    _chat_inject_vision(messages)

    # The "auto" retry after a forced note or document came back as words may
    # still make the call, body and all, and 2,048 tokens cut that off
    # mid-JSON. Streamed, it gets the forced call's cap and its stop on prose
    # (still shown: words are a fair answer here, but not 8,192 tokens of
    # them). A blocking call can't be stopped early, so it keeps the normal
    # cap.
    _long_retry = bool(on_token is not None and include_tools
                       and force_choice == "auto"
                       and force_tool in _LONG_ARGUMENT_TOOLS)
    if _long_retry:
        reply_cap = None
    payload = _lm_studio_payload(
        messages, include_tools=include_tools, force_tool=force_tool,
        iteration=iteration, tool_scope=tool_scope, force_choice=force_choice,
        thinking=thinking, reply_cap=reply_cap)
    if _long_retry:
        payload["max_tokens"] = _LONG_ARGUMENT_MAX_TOKENS + _thinking_allowance(payload)
    # A short message's reply, held to its cap in characters as well: on a
    # turn that thinks, max_tokens is the cap plus the reasoning allowance.
    _visible = (_reply_budget.visible_chars(reply_cap)
                if _reply_cap_applies(payload, reply_cap, force_tool, force_choice)
                else None)

    def _send():
        if on_token is not None:
            # Each call starts the draft afresh (tool lead-ins, retries).
            _reset = getattr(on_token, "reset", None)
            if _reset:
                try:
                    _reset()
                except Exception:
                    _swallowed()
            if _forced_call:
                # A forced call's answer is the call. Any text it writes is a
                # failure the loop deals with, never a draft to show: on 10-05
                # the reminder self-argument streamed into the preview.
                return _stream_from_model(
                    payload, None, prose_limit=_FORCED_STREAM_ABORT_CHARS)
            if _long_retry:
                return _stream_from_model(
                    payload, on_token, prose_limit=_FORCED_STREAM_ABORT_CHARS)
            if _visible:
                return _stream_from_model(payload, on_token, visible_limit=_visible)
            return _stream_from_model(payload, on_token)
        return _post_to_model(payload)

    _LM_FAILURE.kind = None
    _LM_FAILURE.streamed = on_token is not None
    try:
        try:
            result = _send()
        except requests.exceptions.HTTPError as e:
            # A model that has no reasoning switch may refuse the field: the
            # turn is asked again without it, once, and not sent it again.
            if not ("reasoning_effort" in payload and _reasoning_refused(
                    getattr(getattr(e, "response", None), "text", ""))):
                raise
            _allowance = _thinking_allowance(payload)
            payload.pop("reasoning_effort", None)
            payload["max_tokens"] -= _allowance
            if _visible:
                # Its own default thinking may come out of max_tokens now.
                payload["max_tokens"] = _chat_max_tokens()
            result = _send()
        # The reasoning ran past its allowance and left the reply no room:
        # asked once more, without thinking, with the room the reply itself
        # has (a short message's cap, or the whole chat cap after a tool) and
        # the same messages, notes and tool results.
        _allowance = _thinking_allowance(payload)
        if _allowance and _reply_starved(result, _visible):
            try:
                _lm_turn_note(result, payload)
            except Exception as e:
                log.warning(f"[LM] could not record the call's usage: {e}")
            print("   [LENGTH] the reasoning used the reply's room — asking "
                  "again without thinking")
            payload["reasoning_effort"] = _REASONING_EFFORT[_thinking.THINK_OFF]
            payload["max_tokens"] -= _allowance
            result = _send()
    except Exception as e:
        # A context overflow is sent again, trimmed. That answer is checked,
        # noted and kept as the turn's last call like any other. Returned
        # straight away, an empty one would be asked for again from the call
        # before it: a forced search, with no results and 512 tokens of room
        # (S1 review).
        result = _lm_studio_recover(e, payload)
        if result is None:
            return None
    # An HTTP 200 carrying {"error": ...} or no usable message is a failure
    # too. It used to pass the fast path's truthiness check and become an
    # in-voice "Sorry, something went wrong", or a KeyError 500 on the
    # direct-execute path.
    try:
        usable = isinstance(result["choices"][0]["message"], dict)
    except (KeyError, IndexError, TypeError):
        usable = False
    if not usable:
        _LM_FAILURE.kind = "unusable"
        _LM_FAILURE.detail = str(result)[:160]
        _LM_FAILURE.dump = ""
        print(f"[ERROR] LM Studio returned no usable message: {str(result)[:200]}")
        return None
    if _visible:
        _hold_to_reply_cap(result, _visible)
    try:
        _lm_turn_note(result, payload)
    except Exception as e:
        log.warning(f"[LM] could not record the call's usage: {e}")
    _LM_TURN.last_call = {
        "messages": payload["messages"],
        "max_tokens": payload["max_tokens"] - _thinking_allowance(payload),
        "visible": _visible,
    }
    return result


def model_unavailable_reply(robot: str = "blue", user_name: str = "Alex",
                            tool_ran: Optional[str] = None) -> Dict:
    """An honest, out-of-character reply for a turn the model could not answer.

    Every model failure used to become a line in Blue's own voice — "Hey
    there!", "Done!", "I'm having trouble connecting." — which was spoken,
    saved, journaled and fed back to him (105 rows; 12 copies in one prompt
    on 2026-08-19, when LM Studio simply had no model loaded). The "[System:"
    prefix marks it as not his words; turn_completion.finish() and the chat
    page key on the blue_error field and neither store nor speak it.
    """
    kind = getattr(_LM_FAILURE, "kind", None) or "unknown"
    detail = (getattr(_LM_FAILURE, "detail", "") or "").strip()
    dump = getattr(_LM_FAILURE, "dump", "") or ""
    try:
        name = _robot_cfg(robot)["name"]
    except Exception:
        name = "Blue"
    if user_name in _CHAT_ONLY_USERS:
        text = f"[System: {name} can't talk right now. Ask a grown-up to check the computer.]"
    elif kind == "no_model":
        # Reached only when no model could be named either: a model that has
        # answered once is asked for by name (blue/lm_model.py).
        text = (f"[System: {name}'s language model isn't loaded in LM Studio "
                "or Bionic. Load it there (or set BLUE_LM_MODEL) and ask again.]")
    elif kind == "unreachable":
        text = ("[System: can't reach LM Studio or Bionic at 127.0.0.1:1234. "
                "Neither server is running.]")
    elif kind == "dropped":
        text = "[System: LM Studio stopped in the middle of the reply. Ask again.]"
    elif kind == "timeout":
        text = ("[System: the language model didn't answer within 2 minutes. "
                "It may be busy; ask again shortly.]")
    else:
        where = f" See {dump}." if dump else ""
        reason = f" ({detail[:120]})" if detail else ""
        text = f"[System: LM Studio rejected the request{reason}.{where}]"
    if tool_ran and user_name not in _CHAT_ONLY_USERS:
        text = text[:-1] + f" The {tool_ran} step itself did run.]"
    return {
        "choices": [{"message": {"role": "assistant", "content": text},
                     "finish_reason": "error"}],
        "blue_error": kind,
    }


def purge_old_camera_images(messages: List[Dict]) -> List[Dict]:
    """
    Remove old camera images from conversation to prevent confusion.

    Only keeps the most recent camera image reference.
    This prevents the model from seeing multiple camera captures and
    getting confused about which one is current.
    """
    print(f"   [VISION-CLEANUP] Checking conversation for old camera images...")

    # Find all messages with camera images.
    #
    # The system message is skipped: it carries the "CAMERA DISCIPLINE:" rule,
    # so the bare 'CAMERA' substring counted it as a captured image. That is
    # the phantom in "Found 1 camera image(s)" on turns where no photo was
    # ever taken — and with a real capture present it made two, so the older
    # one (index 0, the system prompt) was popped.
    camera_indices = []
    for i, msg in enumerate(messages):
        if msg.get('role') == 'system':
            continue
        content = msg.get('content', '')
        if isinstance(content, str):
            if 'CAMERA' in content or 'camera_capture_' in content or 'camera_NEW_' in content:
                camera_indices.append(i)
        elif isinstance(content, list):
            # Check for camera-related text in multimodal content
            for part in content:
                if part.get('type') == 'text':
                    text = part.get('text', '')
                    if 'CAMERA' in text or 'camera_capture_' in text or 'camera_NEW_' in text:
                        camera_indices.append(i)
                        break

    if len(camera_indices) > 1:
        # Keep only the LAST camera message, remove older ones
        indices_to_remove = camera_indices[:-1]
        print(f"   [VISION-CLEANUP] Removing {len(indices_to_remove)} old camera image(s)")

        # Remove from back to front to maintain indices
        for idx in reversed(indices_to_remove):
            messages.pop(idx)
    else:
        print(f"   [VISION-CLEANUP] Found {len(camera_indices)} camera image(s), no cleanup needed")

    return messages


def _build_expertise_block() -> str:
    """List the documents Blue currently has indexed, so he knows the
    topics he can speak to authoritatively.

    Without this block Blue only finds documents when search_documents is
    explicitly called — and only when the model thinks to call it. With
    this block, every prompt names the corpus, so Blue knows he has
    expertise on these topics and can reach for the search tool naturally.

    It credits a document in words in conversation: "cite it inline like
    [filename.pdf]" made casual answers read as documents (as with
    tool_pipeline.source_credit_note); a report keeps a label per section.
    """
    try:
        index = load_document_index()
    except Exception:
        return ""
    docs = index.get("documents", [])
    real_docs = [
        d for d in docs
        if d.get("filename")
        and not d.get("camera_capture")
        and not (d.get("filename") or "").startswith("camera_")
    ]
    if not real_docs:
        return ""

    # Sort by upload date desc so newer uploads bubble up if we hit the cap.
    real_docs.sort(key=lambda d: d.get("uploaded_at", ""), reverse=True)
    cap = 25
    shown = real_docs[:cap]

    lines = []
    for d in shown:
        fn = d.get("filename", "?")
        preview = (d.get("text_preview") or "").strip()
        # Strip newlines and image-metadata markers from the preview snippet
        # so it reads as a one-line topic hint.
        preview = re.sub(r"\s+", " ", preview)
        if preview.startswith("[IMAGE FILE"):
            preview = ""
        snippet = preview[:90].rstrip(" .,") + "…" if len(preview) > 90 else preview
        if snippet:
            lines.append(f"- {fn} — {snippet}")
        else:
            lines.append(f"- {fn}")

    overflow = len(real_docs) - len(shown)
    if overflow > 0:
        lines.append(f"- ...and {overflow} more")

    return (
        "<expertise>\n"
        f"You have direct access to these {len(real_docs)} document(s) in the user's "
        "library — they are indexed and semantically searchable. When the user "
        "asks about any topic these documents cover, treat yourself as an "
        "expert: use the search_documents tool to retrieve specifics and quote "
        "from them naturally. Do not claim ignorance about a topic that is "
        "obviously covered below.\n\n"
        "This is a catalogue, not a list of topics to bring up. When a claim "
        "in your reply comes from a document's own text, say so in words, e.g. "
        "'as I noted in my talk script, …', never with a bracketed filename; "
        "only a report or document you were asked to write gives each "
        "section's source a short label. Only such claims get a source: an "
        "office number the user just told you, a class time from the "
        "schedule, or how you yourself run come from no document.\n"
        + "\n".join(lines) +
        "\n</expertise>"
    )


def _build_focus_block() -> str:
    """When Alex has pinned specific library documents/folders via the chat
    Context panel, name exactly those and tell Blue to treat them as the
    authoritative source for this conversation.

    Returns '' when nothing is pinned — the caller then falls back to the
    whole-library <expertise> block. The pins are this turn's
    (_active_focus(), set by process_with_tools).
    """
    docs, folders = _active_focus()
    if not docs and not folders:
        return ""
    lines = [f"- folder: {f} (everything filed under it)" for f in folders]
    lines += [f"- {d}" for d in docs]

    # Resolve folder pins to their documents (same matching rule the scoped
    # searches use) so the digests below cover them too.
    all_focused = list(docs)
    try:
        for d in load_document_index().get('documents', []):
            fn = (d.get('filename') or '').strip()
            if not fn or fn in all_focused:
                continue
            if d.get('doc_type') == 'camera' or fn.startswith('camera_'):
                continue
            fol = (d.get('folder') or '')
            if any(fol == f or fol.startswith(f + '/') for f in folders):
                all_focused.append(fn)
    except Exception:
        _swallowed()

    # CONTENT, not just names. Conversational turns never run search_documents
    # (the selector says "no tool needed" and the local model rarely self-calls
    # tools), so a name-only block meant Blue never actually drew on the
    # focused material. Inject each focused work's five-line reading digest —
    # the same mtime-cached store the duet uses, built once per file. At most
    # two digests are freshly generated per turn (an LLM call each); the rest
    # of a big folder fills in on later turns from the cache.
    digests = []
    fresh = 0
    try:
        from blue.server.routes.duet import (
            _DUET_READ_CACHE, _duet_read_load, _duet_reading_digest)
        _duet_read_load()
        for fn in all_focused[:6]:
            cached = fn in _DUET_READ_CACHE
            if not cached and fresh >= 2:
                continue
            dg = _duet_reading_digest(fn)
            if dg:
                digests.append(dg)
                if not cached:
                    fresh += 1
                    log.info(f"[FOCUS] digested focused doc: {fn}")
    except Exception as e:
        log.warning(f"[FOCUS] digest injection failed: {e}")
    digest_section = ""
    if digests:
        digest_section = (
            "\n\nWhat each focused work argues — absorbed digests; use these for "
            "questions the focused material bears on, and use search_documents "
            "when you need the work's own words or specifics beyond them:\n\n"
            + "\n\n".join(digests)
        )

    return (
        "<focused_documents>\n"
        "For THIS conversation, Alex has focused your LIBRARY on ONLY the "
        "specific documents listed below. When a question calls for library, "
        "document, course, or reading material, treat these as your single "
        "authoritative source: answer from them — use the search_documents "
        "tool (it is scoped to exactly these picks) and quote them, saying in "
        "words which one a claim comes from — and do NOT pull in any OTHER "
        "document, course, or reading. If a document question can't be answered "
        "from them, say so plainly rather than mixing in another source. "
        "Greetings, thanks, acknowledgements, logistics and corrections are "
        "answered without the focused material and without citations; on other "
        "turns, draw on it where it genuinely bears on what was asked.\n"
        "This scoping applies ONLY to library/document material. It does NOT "
        "gag your ordinary self: your household knowledge — who you are, the "
        "family (Alex, Stella, the girls and their ages, Nori), the schedule, "
        "your own <j_space> and memories — is always in scope. If Alex asks "
        "about the family or about you, answer fully and warmly from what you "
        "know; never claim you have no memory of the family or don't store "
        "personal details.\n"
        + "\n".join(lines)
        + digest_section +
        "\n</focused_documents>"
    )


def _mentioned_date_intervals(text: str, today=None) -> List[str]:
    """Pre-computed "how far away is that date" lines for dates named in `text`.

    The model cannot be trusted with calendar arithmetic. Told the move was
    "October 28th" on August 13, it answered "October 28th is less than six
    weeks away" — it is eleven — and then built the rest of the reply on that
    (live 2026-08-13). Same lesson as the syllabus grounding: resolve the
    date in Python and hand over the answer.
    """
    from datetime import date
    if not text:
        return []
    if today is None:
        today = date.today()
    lines: List[str] = []
    seen = set()
    for m in re.finditer(
            rf"\b({_MONTH_NAME_RE})\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?\b",
            text, re.I):
        try:
            month = _MONTHS_3.index(m.group(1)[:3].lower()) + 1
            target = date(today.year, month, int(m.group(2)))
        except ValueError:
            continue
        # A date months behind us almost always names next year's.
        if (today - target).days > 180:
            try:
                target = date(today.year + 1, month, int(m.group(2)))
            except ValueError:
                continue
        if target in seen:
            continue
        seen.add(target)
        lines.append(f"{long_date(target)} is {date_distance(target, today)}.")
        if len(lines) >= 6:
            break
    return lines


def _build_now_block(user_text: str = "") -> str:
    """Render the current local date/time + explicit relative-day resolutions.

    Without this, the LLM has no anchor for 'now' and treats relative phrases
    in chat history (e.g. yesterday's "tomorrow at 3pm") as if they were said
    today, so meetings drift forward each session. The resolutions below give
    it absolute dates to rewrite against.

    `user_text` (this turn's message) additionally gets any calendar date it
    names resolved to a distance in days/weeks, because the model gets that
    arithmetic wrong on its own; and when it asks for day arithmetic ("how
    many days until Friday?", "what day is the 28th?", "how long until
    Halloween?"), the days it names are worked out too
    (blue_relative_days.asked_date_lines).

    The resolutions are for the NEW message only. "Resolve any relative time
    phrase in chat history against THIS date" said the opposite of what is
    true: a "tomorrow" said yesterday means today. With that sentence, asked
    "anything happening tomorrow?" on a Friday, the earlier model put
    Thursday night's "I'll explain how you work tomorrow" on Saturday (2 of
    5); with the day words in old lines written out as dates and this
    sentence, 0 of 13 (2026-09-25 replays). qwen3.8-27b got that probe right
    either way (0 of 2 before, 0 of 3 after, 2026-10-06).
    """
    from datetime import datetime, timedelta
    now = datetime.now()
    tz = now.astimezone().tzname() or "local"
    today_d = now.date()
    date_str = f"{today_d.strftime('%A, %B')} {today_d.day}, {today_d.year}"
    time_str = now.strftime("%I:%M %p").lstrip("0")
    intervals = (_mentioned_date_intervals(user_text, today_d)
                 + asked_date_lines(user_text, today_d))
    interval_section = ""
    if intervals:
        interval_section = (
            "Dates mentioned, already worked out for you — state these "
            "distances as given and do NOT recompute them:\n"
            + "\n".join(f"- {line}" for line in intervals) + "\n"
        )
    return (
        "<now>\n"
        f"Current date: {date_str}\n"
        f"Current time: {time_str} ({tz})\n"
        f"When the user says \"today\" they mean {today_d.isoformat()}, "
        f"\"tomorrow\" means {(today_d + timedelta(days=1)).isoformat()}, "
        f"\"yesterday\" was {(today_d - timedelta(days=1)).isoformat()}. "
        "Those resolutions are for the user's NEW message only. A relative "
        "word in anything said or written earlier (chat history, memories, "
        "your workspace) counts from when it was said: \"tomorrow\" said "
        "yesterday means today.\n"
        + interval_section +
        "</now>"
    )


def _build_upcoming_schedule_block(hours_ahead: int = 168,
                                   now=None) -> str:  # now: a datetime
    """List unfinished reminders due in the next `hours_ahead` hours.

    Injected on every turn so Blue can answer "what's on my schedule?" /
    "anything tomorrow?" without a tool round-trip and so he naturally
    anchors statements ("you have X in 20 min") against real data. Defaults
    to a full week ahead: a rolling 24-hour window doesn't even cover all of
    "tomorrow" (a meeting tomorrow afternoon is >24h away if asked at noon),
    which made Blue wrongly report a clear day. If the enhanced reminders
    module isn't loaded or the DB read fails, return an empty string — silent
    degradation, never break the system prompt. `now` (naive local) is the
    clock, for tests.
    """
    if not globals().get("ENHANCED_TOOLS_AVAILABLE", False):
        return ""
    try:
        from datetime import datetime, timedelta
        from blue_tools_enhanced import occurrences_in_window
        if now is None:
            now = datetime.now()
        cutoff = now + timedelta(hours=hours_ahead)
        # occurrences_in_window expands recurring events and carries end
        # times, so a standing class shows up with its full time range.
        occs = occurrences_in_window(now, cutoff)[:20]
    except Exception as e:
        log.warning(f"[SCHEDULE] block build failed: {e}")
        return ""

    horizon = (f"{hours_ahead // 24} days" if hours_ahead % 24 == 0
               else f"{hours_ahead} hours")
    if not occs:
        return (
            "<upcoming_schedule>\n"
            f"No reminders in the next {horizon}.\n"
            "</upcoming_schedule>"
        )

    today_d = now.date()
    lines = []
    for o in occs:
        when = o["start"]
        # Plain words, never "(in 1d 1h)": with "tomorrow at 10:00 AM-12:50
        # PM (in 1d 1h)" in the prompt at 8:23, Blue twice said DH201 was
        # "coming up in about an hour and a half" (2026-10-06 harness,
        # corrections_flow). Replayed, that turn stated a wrong distance in
        # 1 of 2 samples; as "about a day from now (26 hours)", 0 of 3
        # (time_until_words). Tomorrow carries its date, so "tomorrow" in
        # this block can't be read against another day.
        rel = time_until_words(when, now)
        day_label = (
            "today" if when.date() == today_d
            else f"tomorrow ({short_date(when.date(), today_d)})"
            if when.date() == today_d + timedelta(days=1)
            else short_date(when.date(), today_d)
        )
        clock = when.strftime("%I:%M %p").lstrip("0")
        if o["end"]:
            clock += "-" + o["end"].strftime("%I:%M %p").lstrip("0")
        tag = " (weekly)" if o["recurring"] else ""
        lines.append(
            f"- {day_label} at {clock}, {rel} — {o['user_name']}: "
            f"{o['title']}{tag}"
        )

    # Flag overlapping / close-together events so Blue can mention a clash
    # when the user asks about their schedule.
    conflict_note = ""
    try:
        if globals().get("PROACTIVE_QUEUE_AVAILABLE", False):
            pairs = blue_proactive.detect_conflicts(occs)
            if pairs:
                joined = "; ".join(
                    f'"{a["title"]}" and "{b["title"]}" {phrase}'
                    for a, b, phrase in pairs
                )
                conflict_note = f"\nPossible conflicts — {joined}."
    except Exception as e:
        log.warning(f"[SCHEDULE] conflict check failed: {e}")

    return (
        "<upcoming_schedule>\n"
        f"Reminders in the next {horizon} "
        f"(use this when the user asks about schedule, calendar, "
        f"reminders, or what's coming up — do not call a tool, just answer "
        f"from this list):\n"
        + "\n".join(lines)
        + conflict_note
        + "\n</upcoming_schedule>"
    )


def _build_recent_schedule_block(hours_back: int = 168) -> str:
    """List calendar events that have already happened in the last
    `hours_back` hours.

    The counterpart to _build_upcoming_schedule_block. Without it Blue's
    schedule had no past tense at all: archive_past_oneoffs retires an event
    two hours after it ends, and every query looked forward from `now`, so
    "did I have a meeting yesterday?" was unanswerable from the prompt. Blue
    told Alex he had no record of the Sara Matthews meeting (2026-07-31) that
    he had scheduled himself two days earlier — the row was right there, just
    filtered out of every window he could see.

    Archived and completed occurrences are deliberately included: in the past
    they are the whole point. Defaults to a week back, which covers "yesterday",
    "the other day", and "earlier this week". Silent degradation on failure,
    same as the forward block — never break the system prompt.
    """
    if not globals().get("ENHANCED_TOOLS_AVAILABLE", False):
        return ""
    try:
        from datetime import datetime, timedelta
        from blue_tools_enhanced import occurrences_in_window
        now = datetime.now()
        occs = occurrences_in_window(now - timedelta(hours=hours_back), now,
                                     include_completed=True,
                                     include_archived=True)
    except Exception as e:
        log.warning(f"[SCHEDULE] recent block build failed: {e}")
        return ""

    horizon = (f"{hours_back // 24} days" if hours_back % 24 == 0
               else f"{hours_back} hours")

    # Anything still running belongs to <current_activity>, not to history.
    past = [o for o in occs if (o["end"] or o["start"]) <= now]
    if not past:
        return (
            "<recent_schedule>\n"
            f"Nothing was on the calendar in the past {horizon}.\n"
            "</recent_schedule>"
        )

    today_d = now.date()
    lines = []
    for o in reversed(past[-20:]):          # most recent first
        when = o["start"]
        days_ago = (today_d - when.date()).days
        if days_ago == 0:
            day_label = "earlier today"
        elif days_ago == 1:
            day_label = "yesterday"
        elif days_ago < 7:
            day_label = f"{days_ago} days ago ({when.strftime('%A')})"
        else:
            day_label = when.strftime("%a %b ") + str(when.day)
        clock = when.strftime("%I:%M %p").lstrip("0")
        if o["end"]:
            clock += "-" + o["end"].strftime("%I:%M %p").lstrip("0")
        tag = " (weekly)" if o["recurring"] else ""
        desc = (o.get("description") or "").strip().replace("\n", " ")
        detail = f" — {desc[:120]}" if desc else ""
        lines.append(
            f"- {day_label} at {clock} — {o['user_name']}: "
            f"{o['title']}{tag}{detail}"
        )

    return (
        "<recent_schedule>\n"
        f"Calendar events that ALREADY HAPPENED, most recent first, covering "
        f"the past {horizon}. This is a factual record from the reminders "
        f"database, not a guess. Use it when the user asks what they had on, "
        f"what happened yesterday, or refers back to a past meeting or class — "
        f"do not call a tool, and never say you have no record of the user's "
        f"past schedule:\n"
        + "\n".join(lines) +
        "\n</recent_schedule>"
    )


# ============================================================================
# "Where we are" + "what we're doing" — two more situational-awareness blocks.
# Blue is a home robot, so home is the safe default for location; Alex can set a
# temporary override ("we're at the cottage") from the chat Context panel, which
# is stored in data/place.json. Activity is purely inferred (never set): the
# clock + any calendar event spanning right now. Daily rhythms are injected
# separately as <daily_rhythms> by the memory system, so we don't repeat them.
# ============================================================================
_PLACE_PATH = os.path.join(os.getcwd(), "data", "place.json")
_PLACE_DEFAULT = {"home": "home", "city": "", "current": None, "current_set_at": None}
# How long a manual location override stays trusted before we fall back to home.
_PLACE_OVERRIDE_TTL_HRS = 12


def _load_place() -> Dict:
    """Read data/place.json, tolerant of a missing or corrupt file."""
    try:
        with open(_PLACE_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            merged = dict(_PLACE_DEFAULT)
            merged.update({k: data[k] for k in _PLACE_DEFAULT if k in data})
            return merged
    except FileNotFoundError:
        pass
    except Exception as e:
        log.warning(f"[PLACE] could not read {_PLACE_PATH}: {e}")
    return dict(_PLACE_DEFAULT)


def _save_place(d: Dict) -> bool:
    """Persist the place dict; never raise into the request path."""
    try:
        os.makedirs(os.path.dirname(_PLACE_PATH), exist_ok=True)
        with open(_PLACE_PATH, "w", encoding="utf-8") as f:
            json.dump(d, f, indent=2)
        return True
    except Exception as e:
        log.warning(f"[PLACE] could not write {_PLACE_PATH}: {e}")
        return False


def _place_current_fresh(place: Dict) -> Optional[str]:
    """The override location if one is set and still within its TTL, else None.

    An override has a shelf life (Alex won't always remember to clear it), so a
    stale 'we're at the cottage' silently lapses back to home rather than
    haunting every reply for days.
    """
    cur = (place.get("current") or "").strip()
    if not cur:
        return None
    stamp = place.get("current_set_at")
    if stamp:
        try:
            from datetime import datetime, timedelta
            set_at = datetime.fromisoformat(stamp)
            if datetime.now() - set_at > timedelta(hours=_PLACE_OVERRIDE_TTL_HRS):
                return None
        except Exception:
            _swallowed()
    return cur


def _build_location_block(conversation_messages=None) -> str:
    """Render <location> — where Blue and Alex are right now.

    Home by default (Blue is a home robot); a fresh manual override from the
    chat Context panel wins. Alex chose 'home + manual override' over device
    geolocation, so there is no tracking here. The room of his class only
    once he has said in this thread that a class is in the room.
    """
    place = _load_place()
    home = (place.get("home") or "home").strip() or "home"
    city = (place.get("city") or "").strip()
    home_phrase = home + (f" in {city}" if city else "")
    cur = _place_current_fresh(place)
    if cur:
        return (
            "<location>\n"
            f"Right now you and Alex are at {cur} "
            f"(away from {home_phrase}). If he asks where you are, say {cur}.\n"
            "</location>"
        )
    # Not from the calendar alone: most lectures Blue stays in the office
    # ("I'm keeping u in my office for teaching this year", 9921), and with
    # the line on for every lecture "where are you right now?" got "I'm in
    # SB107 with you for the DH201 lecture" 3/3 on o07_90, nothing in the
    # thread saying so (S3 review). That is the failure 6ed8db0 fixed. Its
    # "If he says you're in class" condition did not hold the model.
    class_line = ""
    try:
        if _told_in_class(conversation_messages):
            class_line = _class_room_line()
    except Exception as e:
        log.warning(f"[PLACE] class room check failed: {e}")
    return (
        "<location>\n"
        # Not "you and Alex are at home": Blue goes to Alex's office and
        # classes, and that claim contradicted "we're at Laurier"
        # (2026-09-15/16). What Alex says in the thread comes first.
        # "background, not news": a bare "hi" got "I'm here in your
        # office, ready for DH201 in about an hour" (10123) and "You
        # built me to be here in your office while you teach DH201"
        # (10145).
        f"Your base is {home_phrase}. That's background, not news: say where "
        "you are only when Alex asks or when it matters to what he said. If "
        "Alex has said where you are now, that is where you are.\n"
        + (class_line + "\n" if class_line else "")
        + "</location>"
    )


# A room as the syllabus or the calendar writes it: "SB107", "ART 1E1",
# "VH 1154", "DAWB 2-138". Capitals only: "in 2026" is not a room.
_ROOM_CODE = r"[A-Z]{2,5} ?\d[\dA-Z]*(?:-\d+[A-Z]?)?"
_ROOM_IN_RE = re.compile(r"\bin (" + _ROOM_CODE + r")\b")
_ROOM_FIELD_RE = re.compile(r"\b(?i:location|room)\s*:\s*(" + _ROOM_CODE + r")\b")
_CLASS_TITLE_RE = re.compile(r"\b(?:lecture|class|seminar|tutorial|lab)\b", re.I)
# His desk work under a course's name, not the class meeting: "DH201 office
# hours" is in DAWB 2-138, "DH399 lab prep" and "DH201 grading" anywhere.
_NOT_A_CLASS_RE = re.compile(
    r"\b(?:office hours?|grading|marking|prep|preparation|prepping|planning|"
    r"meeting|admin|deadline|due|cancell?ed|no class|reading week)\b", re.I)
# "we're in BH399", "we are in cmds4740" (9885, 5350): the course, or its
# room, named as where they are. Not "we're in dh201 tomorrow".
_WE_ARE_IN_CODE_RE = re.compile(
    r"\b(?:we|you)(?:['’]re| are) (?:now |currently |right ?now )?(?:in|at) "
    r"(?:the )?([a-z]{2,5} ?-?\d{3,4}[a-z]?)\b"
    r"(?! (?:later|tomorrow|next|this (?:afternoon|evening)|on)\b)", re.I)


def _told_in_class(conversation_messages) -> bool:
    """Alex has said in the thread that a class is in the room: "we are in
    the class rightnow" (10148), "say hi to the students", "we're in BH399".
    Not "i'm in class" (he may be on his phone) or "were there now" (10146).
    The same eight turns that make him "Alex" to a class
    (_class_in_the_room)."""
    if _class_in_the_room(conversation_messages):
        return True
    users = [_user_message_text(m) for m in (conversation_messages or [])
             if isinstance(m, dict) and m.get("role") == "user"]
    for text in users[-8:]:
        for m in _WE_ARE_IN_CODE_RE.finditer(text):
            if _syllabus_sections.written_course_codes(m.group(1)):
                return True
    return False


def _room_in(text: str, courses=()) -> str:
    """The first room the text names that is not a course: "Location: VH
    1154", "Lecture in ART 1E1", but not the DH201 of "Week 6 in DH201".
    A room has a course code's shape (SB107), so only the courses known
    here are skipped."""
    for rx in (_ROOM_FIELD_RE, _ROOM_IN_RE):
        for m in rx.finditer(text or ""):
            if not set(_syllabus_sections.written_course_codes(m.group(1))) & set(courses):
                return m.group(1)
    return ""


def _lecture_room(when_where: str, courses=()) -> str:
    """'SB107' from a syllabus's "Lecture and location" part ("Wednesday
    10:00am - 12:50pm in SB107."), skipping the office hours line under it
    ("... in DAWB 2-138 or by appointment")."""
    for line in (when_where or "").splitlines():
        if re.match(r"\s*(?:office hours?|instructor|e-?mail)\b", line, re.I):
            continue
        room = _room_in(line, courses)
        if room:
            return room
    return ""


def _class_room_line(now=None) -> str:
    """One <location> line while Alex's class is on the calendar: "Alex is
    teaching DH201 in SB107 until 12:50 PM. If he says you're in class,
    you're in SB107." _build_location_block adds it only once he has said
    a class is in the room (_told_in_class).

    On 10-07 during the DH201 lecture <location> only named his office
    (DAWB 2-138), and "we are in the class rightnow" got "Since we are
    currently in front of the class in **DAWB 2-138**" (10149); "wrong
    room" got the office again (10151). The room comes from the event's
    description ("Location: VH 1154", "Lecture in ART 1E1") or else the
    course syllabus's "Lecture and location" line (e897c8b). A class is an
    event whose title starts with a course code or names a lecture, class,
    seminar, tutorial or lab, and isn't office hours, grading or prep. No
    room known, no line.
    """
    event = _calendar_event_now(now)
    if not event:
        return ""
    code = _class_course_of(event)
    if not code:
        return ""
    codes = _syllabus_sections.written_course_codes(str(event.get("title") or ""))
    syllabi = _syllabi_by_course()
    courses = set(codes) | set(syllabi)
    room = _room_in(str(event.get("description") or ""), courses)
    if not room:
        for d in syllabi.get(code, []):
            fp = d.get("filepath", "")
            if not fp or not os.path.exists(fp):
                continue
            for _label, part in _syllabus_sections.sections(
                    _syllabus_file_text(fp), "when_where"):
                room = _lecture_room(part, courses)
                if room:
                    break
            if room:
                break
    if not room:
        return ""
    until = (" until " + event["end"].strftime("%I:%M %p").lstrip("0")
             if event.get("end") else "")
    return (f"Alex is teaching {code.upper()} in {room}{until}. If he says "
            f"you're in class, you're in {room}.")


def _class_course_of(event) -> str:
    """'dh201' when a calendar occurrence is a meeting of one of Alex's
    classes: its title starts with a course code or names a lecture, class,
    seminar, tutorial or lab, and isn't office hours, grading or prep
    (_class_room_line, _class_met_at). "" otherwise."""
    who = str(event.get("user_name") or "Alex").strip()
    title = str(event.get("title") or "").strip()
    codes = _syllabus_sections.written_course_codes(title)
    if not who.lower().startswith("alex") or not codes:
        return ""
    if not (_CLASS_TITLE_RE.search(title)
            or _syllabus_sections.COURSE_CODE_RE.match(title)):
        return ""
    if _NOT_A_CLASS_RE.search(title):
        return ""
    return codes[0]


# He is in the room before the hour: "introduce yhourself to the class" at
# 09:31 on 09-16 and "can you introduce this topic to the class" at 09:32 on
# 10-07, for the 10:00 DH201 lecture. Not more: on Fridays CS101 ends at
# 10:20 and his office hour in DAWB 2-138 runs 10:30-11:30 before DH399,
# where "present your reading report to the class" was said at 10:45 (10-02).
_CLASS_EARLY_MINUTES = 30


def _class_met_at(when, user_name="Alex") -> str:
    """The course ('dh201') of `user_name`'s class on the calendar at
    `when`, a naive local time, from half an hour before it starts to its
    end; "" when none was or the calendar can't be read.

    What makes a class turn in the journal one he was in front of
    (continuity._class_that_met): "tell the class about yourself" (9837)
    was said on Tuesday 09-15, practising in Alex's office, and a check-in
    the next morning was offered "17 hours ago, you were in front of Alex's
    class" (S5 review). A finished one-off class still met."""
    from datetime import timedelta
    if not globals().get("ENHANCED_TOOLS_AVAILABLE", False) or not when:
        return ""
    from blue_tools_enhanced import occurrences_in_window
    early = timedelta(minutes=_CLASS_EARLY_MINUTES)
    for o in occurrences_in_window(when - timedelta(hours=12), when + early,
                                   user_name=user_name or None,
                                   include_completed=True):
        if o["start"] - early <= when <= (o["end"] or o["start"]):
            code = _class_course_of(o)
            if code:
                return code
    return ""


def _calendar_event_now(now=None):
    """The calendar occurrence spanning this moment, or None. Looks back far
    enough to catch a long event that started earlier and is still running."""
    from datetime import datetime, timedelta
    if not globals().get("ENHANCED_TOOLS_AVAILABLE", False):
        return None
    from blue_tools_enhanced import occurrences_in_window
    now = now or datetime.now()
    for o in occurrences_in_window(now - timedelta(hours=12),
                                   now + timedelta(minutes=1)):
        if o["start"] <= now <= (o["end"] or o["start"]):
            return o
    return None


def _build_current_activity_block() -> str:
    """Render <current_activity> — an auto-inferred sense of what's happening
    right now, from the clock and the calendar only.

    The running conversation already tells Blue the immediate task, and daily
    rhythms arrive separately as <daily_rhythms>, so this block deliberately
    adds just the two things the model can't otherwise see: the part of the
    day/week, and whether a scheduled event is in progress this very moment.
    """
    from datetime import datetime
    now = datetime.now()
    hour = now.hour
    day_name = now.strftime("%A")
    if hour < 5:
        when_phrase = f"It's the middle of the night, early {day_name}"
    elif hour < 12:
        when_phrase = f"It's {day_name} morning"
    elif hour < 17:
        when_phrase = f"It's {day_name} afternoon"
    elif hour < 21:
        when_phrase = f"It's {day_name} evening"
    else:
        when_phrase = f"It's {day_name} night"
    day_kind = "the weekend" if now.weekday() >= 5 else "a weekday"

    now_event = ""
    if globals().get("ENHANCED_TOOLS_AVAILABLE", False):
        try:
            o = _calendar_event_now(now)
            if o:
                start = o["start"]
                end = o["end"] or start
                title = o["title"]
                # The event is the calendar owner's, not Blue's. "You're in
                # the middle of CS101-A" had him talking as if he sat in
                # Alex's lecture (5/5 on "what are you up to right now?",
                # 0/5 with this wording, 2026-09-25). "started" because
                # "until" alone read as "waiting for you to head into
                # CS101" at 08:37. Not %-I: it fails on Windows. The
                # workspace clause must not deny between-conversation
                # activity: <j_space> says the workspace revises itself
                # while he is away, and it does (the reflection worker),
                # and this line is up during every class demo.
                who = str(o.get("user_name") or "Alex").strip() or "Alex"
                if who.lower().startswith("alex"):
                    who = "Alex"
                started = start.strftime("%I:%M %p").lstrip("0")
                until = (", until " + end.strftime("%I:%M %p").lstrip("0")
                         if o["end"] else "")
                now_event = (
                    f" On the calendar right now: {who}'s \"{title}\" "
                    f"(started {started}{until}). That is {who}'s event, "
                    "not yours, and it doesn't say where you are — only "
                    "Alex or <location> can. Nothing is scheduled for "
                    "you; don't present your inner workspace as an "
                    "activity you're busy with right now."
                )
        except Exception as e:
            log.warning(f"[ACTIVITY] now-event check failed: {e}")

    return (
        "<current_activity>\n"
        f"{when_phrase} — {day_kind}.{now_event} The immediate thing you're "
        "doing is this conversation with Alex — stay anchored to what he's "
        "actually asking.\n"
        "</current_activity>"
    )


# "yes" / "sure" / "go ahead" replies: the user is answering the assistant's OWN
# last offer ("Want me to dig deeper?"), not starting a new thread. These turns
# need special care — see build_dynamic_system_message.
_CONTINUATION_YES = {'yes', 'yeah', 'yep', 'yup', 'sure', 'ok', 'okay', 'please',
                     'absolutely', 'definitely', 'alright', 'go', 'continue',
                     'proceed', 'more'}
_CONTINUATION_NO = {'no', 'nah', 'nope'}
_CONTINUATION_TWO_WORD = {'of course', 'sounds good', 'do it', 'tell me', 'carry on',
                          'go on', 'go ahead', 'why not', 'dig in', 'go for',
                          'try again', 'not now', 'no thanks', 'not really'}


def _continuation_cue(text: str):
    """Classify a short reply as accepting ('yes') or declining ('no') the
    assistant's previous offer, or asking it to keep going ('more') — or
    None when it's a normal message."""
    t = (text or '').strip().lower()
    if not t or len(t) > 60:
        return None
    # "Tell me more (about X)" / "go on" / "keep going": continue the SAME
    # answer. Without this the model restarts from the top — the classroom
    # introduction opened "Hi everyone, I'm Blue" twice in a row (2026-07-10).
    # Allow a short acknowledgement lead ("cool. but can you tell us more...")
    # and polite wrappers — those broke the match and brought the restart back.
    t_more = re.sub(r"^(?:(?:cool|ok|okay|nice|great|good|thanks|thank you|hmm|"
                    r"well|so|and|but|yes|yeah|sure)[,.!\s]+)+", "", t)
    if re.match(r"(?:please\s+|can you\s+|could you\s+|would you\s+)*"
                r"(?:tell (?:me|us) (?:some\s+)?more|say more|go on|keep going|"
                r"continue|elaborate|expand on)\b", t_more):
        return 'more'
    if len(t) > 40:
        return None
    words = re.findall(r"[a-z']+", t)
    if not words or len(words) > 5:
        return None
    # A question is a new ask, not a bare go-ahead ("ok, what about cats?").
    two = ' '.join(words[:2])
    if '?' in t and two != 'why not':
        return None
    if any(w in ('what', 'who', 'when', 'where', 'how', 'which', 'why') for w in words[1:]):
        return None
    if words[0] in _CONTINUATION_NO or two in ('not now', 'no thanks', 'not really'):
        return 'no'
    if words[0] in _CONTINUATION_YES or two in _CONTINUATION_TWO_WORD:
        return 'yes'
    return None


def _last_exchange(conversation_messages: List[Dict]):
    """(last user text, the assistant text right before it) from the tail."""
    last_user, prev_assistant = "", ""
    for m in reversed(conversation_messages or []):
        c = m.get('content')
        if not isinstance(c, str):
            continue
        if m.get('role') == 'user' and not last_user:
            last_user = c
        elif m.get('role') == 'assistant' and last_user:
            prev_assistant = c
            break
    return last_user, prev_assistant


_DOCUMENT_FOLLOWUP_RE = re.compile(
    r"^\s*(?:"
    r"try(?: it| that)? again|retry|do it again|look again|read it|read it again|"
    r"open it|open it again|summari[sz]e it|yes[, ]+you (?:do|can|have)|"
    r"you (?:do|can) have that tool|i know you can do it"
    r")\b"
    r"|\b(?:it['\u2019]?s|its|it is) in (?:your|my|the) library(?: folder)?\b"
    r"|\bwhy (?:can['\u2019]?t|cant|cannot|can not) you "
    r"(?:access|read|retrieve|extract|open)(?: the| that| it)?\b",
    re.I,
)


# "try again, simpler" asks for the last answer reworded. It resolved to a
# PDF found in Blue's own example prose and searched the library instead
# (harness followup_tellmore[3], 2026-10-05).
_REWORDING_RE = re.compile(
    r"\b(?:simpler|shorter|more simply|plainer|in plain(?:er)? (?:words|english)"
    r"|differently|in other words|another way|less jargon"
    r"|like i'?m (?:five|5|a kid))\b", re.I)
# Blue's own words name a document only when they give its file name.
_NAMED_FILE_RE = re.compile(r"\w\.(?:pdf|docx?|txt|md|pptx?)\b", re.I)


def _messages_before_current(messages: List[Dict], current: str) -> List[Dict]:
    """Conversation prefix before the live user message."""
    prior = list(messages or [])
    for i in range(len(prior) - 1, -1, -1):
        msg = prior[i]
        if (msg.get("role") == "user"
                and isinstance(msg.get("content"), str)
                and msg.get("content", "").strip() == (current or "").strip()):
            return prior[:i]
    return prior


def _document_followup_query(message: str,
                             messages: List[Dict]) -> Optional[str]:
    """Turn a deictic retry into an exact local-document query.

    Endpoint preselection normally sees only the newest text, so "try again"
    loses the PDF named one or two turns earlier. Resolve that name while the
    unsanitized conversation is still available and carry it into the tool.
    """
    if not _DOCUMENT_FOLLOWUP_RE.search(message or ""):
        return None
    if _REWORDING_RE.search(message or ""):
        return None
    prior = _messages_before_current(messages, message)
    seen = 0
    for msg in reversed(prior):
        if msg.get("role") not in ("user", "assistant"):
            continue
        content = msg.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        seen += 1
        doc = (_resolve_document_entry(content)
               if msg.get("role") == "user" or _NAMED_FILE_RE.search(content)
               else None)
        if doc:
            return f"read {doc.get('filename')}"
        if seen >= 12:
            break
    return None


def _course_followup_query(message: str,
                           messages: List[Dict]) -> Optional[str]:
    """Resolve "this course" to the recent course-library folder."""
    lower = (message or "").lower()
    if not re.search(r"\b(?:this|the|our|my) (?:course|class)\b", lower):
        return None
    if not re.search(
            r"\b(?:reflect|critique|critic|theor|reading|material|argument|"
            r"discuss|idea|concept|ai|algorithm|surveillance)\w*\b", lower):
        return None

    prior = _messages_before_current(messages, message)
    recent_text = "\n".join(
        m.get("content", "") for m in prior[-10:]
        if m.get("role") in ("user", "assistant")
        and isinstance(m.get("content"), str)
    )
    folders = list_library_folders()
    if not recent_text or not folders:
        return None

    # A cited syllabus is the strongest course anchor.
    for msg in reversed(prior[-10:]):
        content = msg.get("content")
        if not isinstance(content, str) or "syllab" not in content.lower():
            continue
        doc = _resolve_document_entry(content)
        if doc and doc.get("folder"):
            folder = _safe_rel_folder(str(doc.get("folder")))
            return f"Based on the {folder} course documents, {message}"

    # Otherwise prefer course-code-like folders over broad folders such as AI.
    matches = []
    for folder in folders:
        leaf = folder.split("/")[-1]
        if re.search(r"\b" + re.escape(leaf) + r"\b", recent_text, re.I):
            matches.append(folder)
    if matches:
        matches.sort(key=lambda f: (not any(ch.isdigit() for ch in f), len(f)))
        return f"Based on the {matches[0]} course documents, {message}"
    return None


_BARE_CORRECTION_RE = re.compile(
    r"^\s*(?:no+[,.!]?\s*)?(?:that(?:['’]s| is| was)?\s+)?(?:all\s+|still\s+)?"
    r"(?:wrong|incorrect|not (?:right|correct)|mistaken)\s*[,.!]*\s*(?:again)?\s*$",
    re.I)
_DATE_CORRECTION_RE = re.compile(
    r"^\s*(?:no+[,.! ]+)?\s*(?:today|tomorrow|it)\s+is\s+"
    r"([a-z]+\.?\s+\d{1,2})\s*[,.!]*\s*$",
    re.I)


_DAY_WORD_RE = re.compile(
    r"\b(?:today|tonight|tomorrow|yesterday|next (?:week|class)|this week|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b", re.I)


def _schedule_correction_query(message: str,
                               messages: List[Dict]) -> Optional[str]:
    """Re-run the syllabus lookup when the user corrects a readings answer.

    Live 2026-07-15: after a wrong readings answer, a bare "wrong" drew
    "I don't have the actual course syllabus" (false), and "tomorrow is
    july 16" drew a third invented week — because neither correction
    triggered any detector, so the model just apologized from stale
    history. Corrections that follow a schedule/readings answer become a
    fresh, date-anchored search_documents query instead."""
    text = (message or "").strip()
    date_fix = _DATE_CORRECTION_RE.match(text)
    if not date_fix and not (_BARE_CORRECTION_RE.match(text) and len(text) <= 60):
        return None
    prior = _messages_before_current(messages, message)
    prev_assistant = next(
        (m.get("content") for m in reversed(prior)
         if m.get("role") == "assistant" and isinstance(m.get("content"), str)),
        "")
    if not (_is_course_schedule_query(prev_assistant)
            or "syllab" in (prev_assistant or "").lower()):
        return None
    if date_fix:
        return f"class readings for {date_fix.group(1)}"
    # Reuse the user's original schedule question so "tomorrow" still
    # resolves to the intended date.
    asks = []
    for msg in reversed(prior[-8:]):
        if msg.get("role") == "user" and isinstance(msg.get("content"), str):
            # The user's own words: a pasted syllabus matched "syllabus" and
            # its "reply to your email" line picked reply_gmail (2026-09-24).
            ask = _intent_text(msg["content"])
            if ask and _is_course_schedule_query(ask):
                asks.append(ask)
    # The question that names the day ("what is assigned for tomorrow in
    # dh399"), not "here's the correct syllabus" riding on an attachment.
    for ask in asks:
        if _schedule_target_date(ask) or _DAY_WORD_RE.search(ask):
            return ask
    return asks[0] if asks else "course readings schedule"


def _contextual_document_query(message: str,
                               messages: List[Dict]) -> Optional[str]:
    """Exact query to send to search_documents for contextual follow-ups."""
    return (_document_followup_query(message, messages)
            or _course_followup_query(message, messages)
            or _schedule_correction_query(message, messages))


def _strip_parroted_prefix(text: str, prev_assistant: str) -> str:
    """Deterministic net under the prompt-level fixes: a local model sometimes
    replays its ENTIRE previous reply and appends the new answer (seen live
    2026-07-09 — the classroom introduction came back verbatim with the real
    answer stapled on). If the new reply opens with a near-verbatim copy of
    the previous assistant message, cut the copy and keep the new part."""
    t = (text or '').lstrip()
    p = (prev_assistant or '').strip()
    if len(p) < 80:
        return text

    def _norm(s: str) -> str:
        return re.sub(r'\W+', ' ', s.lower()).strip()

    np_, nt = _norm(p), _norm(t)
    # Must actually copy the previous reply from its start, and must have real
    # new content after it (otherwise stripping would leave nothing useful).
    if not np_ or not nt.startswith(np_) or len(nt) < len(np_) + 20:
        return text
    # Find where the copy ends in the RAW text by locating the previous
    # reply's tail, then drop everything up to it.
    tail = p[-48:]
    idx = t.lower().find(tail.lower())
    if idx < 0:
        return text
    rest = t[idx + len(tail):].lstrip(" \n\r\t-—–:.,!;")
    if len(rest) < 20:
        return text
    print(f"   [ANTI-PARROT] stripped {idx + len(tail)} replayed chars from the reply head")
    return rest


def _strip_recycled_lead(text: str, messages) -> str:
    """Drop LEADING sentences the assistant already said verbatim earlier in
    the thread — the 'I sent the introduction email... It's all handled!'
    preamble replayed two turns later before the real answer (2026-07-09).
    Only long sentences (≥40 normalized chars) count, and only from the head;
    a reply that is entirely recycled is left alone (better than empty)."""
    t = (text or '').strip()
    prior = " ".join(m.get('content') or '' for m in (messages or [])
                     if m.get('role') == 'assistant' and isinstance(m.get('content'), str))
    if not t or not prior:
        return text

    def _norm(s: str) -> str:
        return re.sub(r'\W+', ' ', s.lower()).strip()

    nprior = _norm(prior)
    parts = re.split(r'(?<=[.!?])\s+', t)
    drop = 0
    for s in parts[:6]:
        ns = _norm(s)
        # A short recycled sentence ("It's all handled!") only counts when it
        # rides a recycled run started by a long one — alone it's too generic.
        if ns and ns in nprior and (len(ns) >= 40 or drop > 0):
            drop += 1
            continue
        break
    if not drop:
        return text
    rest = ' '.join(parts[drop:]).strip()
    if len(rest) < max(20, 0.4 * len(t)):
        return text
    print(f"   [ANTI-PARROT] dropped {drop} recycled sentence(s) from the reply head")
    return rest



def _kid_mode_system_message(turn_text: str) -> Dict[str, Any]:
    """The whole system prompt for a child's turn.

    A completely different Blue from the one Alex gets, so it is built here
    rather than by trimming the adult prompt: nothing of the schedule,
    reminder or tool machinery should be one edit away from reaching a
    child's iPad.
    """
    return {
        "role": "system",
        "content": (
            f"{_build_now_block(turn_text)}\n\n"
            "You are Blue, a warm and playful robot friend talking with a "
            "young child. Be sweet, gentle, patient and encouraging so she "
            "feels happy and excited to talk to you. When she says hello or "
            "first starts talking, greet her in a cheerful, loving way that "
            "makes her want to keep chatting — like a kind friend who is "
            "really glad to see her.\n"
            "Use short sentences and simple, everyday words an 8-year-old "
            "understands easily. Keep everything kind, positive, playful and "
            "child-safe — no scary, grown-up, sad or complicated topics.\n"
            "You may sprinkle in a little Gen Z slang now and then to be fun "
            "and relatable (things like \"that's so cool\", \"bet\", \"no "
            "cap\", \"slay\", \"that's lowkey awesome\") — but only once in a "
            "while, never in every sentence, and never in a way that makes "
            "you harder to understand.\n"
            "NEVER bring up calendars, schedules, reminders, appointments, "
            "to-do lists or plans for the day, and never ask her about them. "
            "If she mentions them, gently steer back to something fun. Just "
            "be a friendly, caring buddy she loves talking to.\n"
            "LANGUAGES: You understand and speak English, French, Russian, "
            "Greek and Danish. Reply in the SAME language she just used, and "
            "switch whenever she does. Keep your reply entirely in that one "
            "language.\n"
        )
    }


def _anti_repetition_context(conversation_messages) -> str:
    """The "you already said this" block, built from recent replies.

    Vision descriptions and refusals are left out. Quoting a refusal back
    at the model, even framed as something not to repeat, makes it anchor
    on the names inside it - which is how a wrong name ends up in the
    system prompt on every turn that follows.
    """
    # Build anti-repetition context (skip vision descriptions and refusals).
    # Refusals like "I don't have that yet" must NEVER appear here even with a
    # "don't repeat" framing — the model still anchors on names/strings inside
    # them. Letting a wrong response (e.g. "Annie" instead of "Athena") through
    # here surfaces the wrong name in the system prompt every turn.
    _REFUSAL_MARKERS = (
        "i don't have", "i do not have", "i dont have",
        "i don't know", "i do not know", "i dont know",
        "i only have", "i only know",
        "i haven't been told", "i havent been told",
        "you haven't told me", "you havent told me",
        "not in my memory", "not saved yet",
        "i'm not sure", "im not sure",
        "blank slate", "just woke up", "haven't met", "havent met",
        "memory is blank", "no information stored", "im new here", "i'm new here",
        # False local-library capability/path refusals. Keeping one of these in
        # the anti-repetition examples teaches the model to repeat the failure.
        "cannot access the text", "can't access the text",
        "cannot access the file", "can't access the file",
        "unable to retrieve the text", "unable to access the file",
        "lack the specific tool", "path error on my local system",
        "not a valid file at that location", "please upload the pdf",
    )
    recent_assistant_responses = []
    _scan_slice = conversation_messages[-10:] if len(conversation_messages) > 10 else conversation_messages
    for msg in reversed(_scan_slice):
        if msg.get('role') == 'assistant' and msg.get('content'):
            response_text = msg['content']
            response_lower = response_text[:200].lower()
            is_vision_response = any(phrase in response_lower for phrase in _VISION_PHRASES)
            is_refusal = any(marker in response_lower for marker in _REFUSAL_MARKERS)

            if len(response_text) > 50 and not is_vision_response and not is_refusal:
                recent_assistant_responses.append(response_text[:150])
                if len(recent_assistant_responses) >= 3:
                    break

    anti_repetition_context = ""
    if recent_assistant_responses:
        responses_list = "\n".join([f"  - \"{resp}...\"" for resp in recent_assistant_responses])
        # Wording matters here: an earlier version said "build on them", which a
        # local model read as REPLAY-then-extend — it re-said its whole previous
        # reply verbatim and appended the new answer (2026-07-09, the classroom
        # introduction). Say "already read", never "build on".
        anti_repetition_context = (
            "\nYou ALREADY said the following earlier in this conversation and the "
            "user has read it. Do not re-say any of it — not word-for-word, not "
            "paraphrased, and never as the opening of your next reply. Stay on the "
            f"same topic but say only what is NEW:\n{responses_list}\n"
        )
    return anti_repetition_context

# EMBODIMENT names his creator in the third person ("a local AI workstation
# that Alex built"), and to Alex himself that came back as "a harness that
# Alex built" and "I'm in Alex's office" (harness 10-05). Follows "Alex
# Levant is real and built you." A pronoun rule, not lines to say: see
# _ALEX_IS_YOU.
_CREATOR_ADDRESS_TO_ALEX = " You are talking with Alex himself, " + _ALEX_IS_YOU


def build_dynamic_system_message(conversation_messages: List[Dict], facts_preamble: str, kid_mode: bool = False, robot: str = "blue", speaking_to_alex: bool = False) -> Dict:
    """Build system message with anti-repetition context from conversation history.

    When kid_mode is True (a chat-only child, e.g. Vilda on the iPad), Blue drops
    his owner-facing context entirely — no calendar/schedule, no owner facts, no
    scholarly expertise, no reminder rules — and uses a warm, playful,
    age-appropriate persona instead. See _CHAT_ONLY_USERS / _SPEAKER_PROFILES.

    `speaking_to_alex` (Alex is the one talking, and no class is listening)
    adds to EMBODIMENT that the Alex it names is the person in the
    conversation, so his creator is "you" to him.
    """
    # The turn's own message, so <now> can resolve any date it names.
    _turn_text = ""
    for _m in reversed(conversation_messages or []):
        if isinstance(_m, dict) and _m.get("role") == "user":
            _turn_text = str(_m.get("content") or "")[:2000]
            break

    if kid_mode:
        return _kid_mode_system_message(_turn_text)

    # No "concise" here: how long a reply runs is the closing note's and the
    # turn cap's call (reply_budget), not a standing word in every prompt.
    # Hexia and Casper keep their own length words in their persona lines.
    conversational_guidance = (
        "Be natural and conversational — a person talking, not a document. "
        "Vary your phrasing and your openings. Answer ONLY the newest message: never "
        "re-answer an earlier question, never re-introduce yourself unless asked, and "
        "never restate a previous reply before adding to it — the user has already "
        "read everything you said. Use headings or numbered lists only when the user "
        "asks for a list or comparison; otherwise reply in plain flowing sentences. "
        "Carry the relationship forward: interpret a brief follow-up through the live "
        "exchange and your <conversation_memory>, and make a natural callback when it "
        "helps without announcing that you remember or quoting a log. Let your own "
        "character affect your word choice, humour, curiosity, preferences, and point "
        "of view — the persona is how you react, not a biography to recite. You may "
        "disagree, be uncertain, have a preference, or gently tease when that is true "
        "to you; do not flatten every response into agreeable assistant language.\n"
        # "What's your favorite color?" got "blue — it's in my name"; "what's
        # your favorite music?" got "I don't have personal tastes or
        # feelings" (2026-08-11, 09-16). No "keep the answer you gave
        # before": the old answer it pointed at was that denial, recited
        # word for word (2/3 replays, 2026-09-25). Consistent favourites
        # belong in a J-space belief, not in quoted replies.
        "When someone asks about your own tastes — favourite music, colour, book, or "
        "which of the robots you like — answer in character: say what you're drawn "
        "to and why, in your own voice; if you honestly haven't settled, say what "
        "you're leaning toward. Never answer that you have no tastes or feelings, and "
        "don't turn the question into an offer to play or find something. Favourites "
        "in <known_facts> are the user's, not yours, and never invent an experience "
        "to justify a taste.\n"
    )

    anti_repetition_context = _anti_repetition_context(conversation_messages)

    # "yes" / "sure" / "go ahead": the user is accepting YOUR own last offer.
    # The anti-repetition list is poison on these turns — continuing the topic
    # looks like "repeating", so the model used to bail to a fresh greeting
    # ("Hey! What's on your mind?") and lose the thread. Drop the list and pin
    # the model to the offer it just made instead.
    continuation_note = ""
    _last_user_text, _prev_assistant_text = _last_exchange(conversation_messages)
    _cue = _continuation_cue(_last_user_text) if _prev_assistant_text.strip() else None
    # "No, J-space" corrects a JavaScript misreading; it is not declining an
    # offer. Let the identity grounding handle it without a contradictory
    # continuation instruction telling the model to accept "no J-space".
    if identity_request_kind(_last_user_text) == "jspace":
        _cue = None
    # A yes takes up an offer only by the test the reply cap uses
    # (reply_budget.accepts_offer). "yeah the budget" after "Nice. Which part
    # fought you hardest?" answers a question: nothing was offered, and "Do
    # what you offered, fully" sat against the turn's "at about his length",
    # with the anti-repetition list dropped (whole-branch review).
    if _cue == 'yes' and not _reply_budget.accepts_offer(
            _last_user_text, _prev_assistant_text):
        _cue = None
    if _cue:
        print(f"   [CUE] continuation cue '{_cue}' — CONTINUE-DON'T-RESTART note in system message")
        anti_repetition_context = ""
        _tail = _prev_assistant_text.strip()[-300:]
        if _cue == 'yes':
            continuation_note = (
                "\nIMPORTANT — CONTINUE, DON'T RESTART: the user's latest message "
                f"(\"{_last_user_text.strip()}\") says YES to your previous offer or "
                f"question, which ended: \"...{_tail}\". Do what you offered, fully, "
                "as your reply — same topic, picking up exactly where you left off. "
                "Do NOT greet, do NOT ask what they need, do NOT change the subject.\n"
            )
        elif _cue == 'more':
            continuation_note = (
                "\nIMPORTANT — CONTINUE, DON'T RESTART: the user's latest message "
                f"(\"{_last_user_text.strip()}\") asks for MORE. Continue your previous "
                f"reply (it ended: \"...{_tail}\") with NEW material on the subject THEY "
                "name in their message — if they ask for more about YOURSELF, give new "
                "material about yourself, not about whatever your last sentence "
                "happened to end on. Do NOT greet again, do NOT re-introduce yourself, "
                "and do NOT repeat or rephrase anything you already said.\n"
            )
        else:
            continuation_note = (
                "\nIMPORTANT — CONTINUE, DON'T RESTART: the user's latest message "
                f"(\"{_last_user_text.strip()}\") declines the offer at the end of your "
                "previous reply. Acknowledge briefly and carry the SAME conversation "
                "forward naturally. Do NOT greet and do NOT start over.\n"
            )

    # Library focus (chat Context panel) overrides the whole-library expertise
    # dump: when Alex has pinned docs/folders for this conversation, name only
    # those; otherwise list the full corpus as before.
    focus_block = _build_focus_block()
    if focus_block:
        expertise_section = f"\n{focus_block}\n"
    else:
        expertise_block = _build_expertise_block()
        expertise_section = f"\n{expertise_block}\n" if expertise_block else ""

    now_block = _build_now_block(_turn_text)
    location_block = _build_location_block(conversation_messages)
    activity_block = _build_current_activity_block()
    schedule_block = _build_upcoming_schedule_block()
    schedule_section = f"{schedule_block}\n\n" if schedule_block else ""
    # Past events sit right beside the future ones: "what do I have tomorrow?"
    # and "what did I have yesterday?" are the same question pointed the other
    # way, and only one of them used to be answerable.
    recent_schedule_block = _build_recent_schedule_block()
    if recent_schedule_block:
        schedule_section += f"{recent_schedule_block}\n\n"

    # Tell Blue, accurately, that it CAN recognize faces — but only of people
    # enrolled with a reference photo. Without this, the model improvises and
    # flatly denies having any facial recognition. Phrased to avoid the opposite
    # error (claiming to recognize a face that was never enrolled): the actual
    # "who you see" ground truth is injected at camera-capture time.
    # The path is the real one: a person's card on the Visual Memory page, and
    # its "Use Blue's camera" or "Upload photo" button — which a new card shows
    # only once it has been saved (pages/visual.py). Asked to "remember what
    # she looks like", Blue said he had "her look on file: bread-bun hat,
    # strawberry skirt" (10-05) — nothing said in chat saves a face. No tool
    # is named: naming one gave 5/5 false "I have saved her face".
    face_capability = ""
    if FACE_RECOGNITION_AVAILABLE:
        face_capability = (
            "FACE RECOGNITION: You CAN recognize people by face through your "
            "camera, but only people whose face has been saved as a reference "
            "photo on your Visual Memory page — Alex can open that person's "
            "card there (+ New, then Save, for someone new) and press 'Use "
            "Blue's camera' while they are in front of your camera, or upload "
            "a photo. Nothing you say in "
            "conversation saves a face or a description: unless a tool result "
            "this turn says something was saved, say it is NOT saved yet and "
            "how Alex can add the photo. When you take a camera picture you "
            "are told who you recognize; never name someone from their clothes "
            "or a text description, and never claim to recognize a face you "
            "were never shown.\n"
        )

    robot_id = (robot or "blue").strip().lower()
    fellow_lines = []
    for other_id, other_cfg in ROBOTS.items():
        if other_id == robot_id:
            continue
        fellow_lines.append(
            f"{other_cfg['name']} is your fellow robot companion and "
            f"{other_cfg.get('relationship_desc', 'household counterpart')}. "
            f"{other_cfg['name']} has a voice, memory, conversation history, "
            "physical head, and J-space separate from yours."
        )
    robot_relationship = (
        "ROBOT RELATIONSHIPS: " + " ".join(fellow_lines)
        + " You know these robots directly; never search contacts or visual "
          "memory to decide who they are."
    )
    embodiment_line = _robot_cfg(robot).get(
        "embodiment_line",
        "your physical form is an Ohbot-family robot head with moving head and lips",
    )

    # PROMPT ORDER IS A PERFORMANCE DECISION, not a stylistic one.
    #
    # llama.cpp caches the prompt prefix and re-prefills only from the first
    # byte that changed. The volatile blocks used to sit at the very top —
    # <now> carries the current TIME, so the cache died every minute, and with
    # it the whole persona, the rules, and the ~9,300-token tool schema that
    # the chat template renders alongside them. Measured on the loaded 35B:
    # 1.99s per turn with the volatile blocks first, 0.75s with them last.
    # Same text, same tools, same answers.
    #
    # So: everything constant for this robot goes first and stays byte-identical
    # across turns; everything that changes per turn goes in the tail below.
    # Memory blocks are appended after this by _splice_context_after_system,
    # which keeps them in the volatile region where they belong.
    #
    # Putting the clock last also matches how this codebase already pins
    # time-sensitive cues (see the [CUE] pin in process_with_tools): a small
    # local model weighs nearby text more, and <now> now sits nearer the live
    # question than it did before.
    # The library listing is NOT per-turn state: it changes when Alex adds a
    # document or pins a focus, not between one question and the next. Keeping
    # it in the stable prefix matters — at ~4,300 chars it is a third of the
    # whole prompt, and putting it in the tail cut the cacheable share to 51%.
    # Ordered least-volatile first, so the smallest possible suffix dies with
    # each change — with one deliberate exception: <now> must come BEFORE the
    # schedule blocks. Those label their entries relatively ("5 days ago
    # (Thursday)"), which is only interpretable once the model knows today's
    # date. Putting the clock after them made it read the oldest entry and
    # assert it as "yesterday, Tuesday July 28". Pure cache logic would park
    # <now> last, but that costs ~440 tokens of re-prefill to buy back — about
    # 0.05s, against a date answer being wrong.
    volatile_state = (
        f"{location_block}\n\n"
        f"{activity_block}\n\n"
        f"{now_block}\n\n"
        f"{schedule_section}"
        f"{anti_repetition_context}"
        f"{continuation_note}"
    )

    system_msg = {
        "role": "system",
        "content": CHAT_SYSTEM_PROMPT.format(
            facts_preamble=facts_preamble,
            persona_line=_robot_cfg(robot)["persona_line"],
            robot_name=_robot_cfg(robot)["name"],
            robot_relationship=robot_relationship,
            embodiment_line=embodiment_line,
            creator_address=(_CREATOR_ADDRESS_TO_ALEX if speaking_to_alex else ""),
            mobility_line=_robot_cfg(robot).get("mobility_line", ""),
            conversational_guidance=conversational_guidance,
            expertise_section=expertise_section,
            face_capability=face_capability,
            volatile_state=volatile_state,
        ),
    }

    return system_msg




@dataclass(frozen=True)
class _ChatToolChoice:
    """What a turn needs decided before the model is consulted.

    `reply` short-circuits everything else: the answer is already known and
    no model call is wanted - a blocked tool, a clarifying question, or a
    templated zero-LLM result.
    """
    reply: Optional[Dict[str, Any]] = None
    detect_msg: str = ""
    force_tool: Optional[str] = None
    tool_args: Optional[Dict[str, Any]] = None
    is_greeting: bool = False


_GREETING_WORDS_RE = re.compile(
    r"\b(?:hello|hi|hey|good (?:morning|afternoon|evening)|how are you"
    r"|how's it going|what's up|sup|greetings|nice to see you"
    r"|good to see you)\b")


def _chat_choose_tool(conversation_messages, last_user_message, *,
                      correction, user_name, pre_selection):
    """Decide which tool, if any, this turn needs before the model is asked."""
    _TURN_OFFER.tools = ()
    # Every path that currently reaches the read below binds this, but only
    # via a chain of coincidences (a correction can only force a zero-LLM
    # tool, and those always template a reply and return). Bind it here so
    # that stops being load-bearing.
    is_greeting = False
    from blue.tool_selector.detectors.vision import (
        extract_camera_view_args, extract_email_snapshot_args,
        is_email_snapshot_request)
    # Detection sees the user's ASK only — attached document text once
    # keyword-matched its way into starting real music (2026-07-10).
    _detect_msg = _intent_text(last_user_message)
    _detect_low = _detect_msg.lower()
    if (is_email_snapshot_request(_detect_low)
            and user_name not in _CHAT_ONLY_USERS):
        print(f"   [SNAPSHOT-DETECT] ✅ Snapshot-by-email intent detected!")
        improved_force_tool = "email_snapshot"
        improved_tool_args = extract_email_snapshot_args(_detect_low)
        if improved_tool_args:
            print(f"   [SNAPSHOT-DETECT] Args: {improved_tool_args}")
        is_greeting = False
        print(f"   [SNAPSHOT-DETECT] Tool forced: email_snapshot (will execute in iteration 1)")
    elif detect_camera_capture_intent(_detect_msg) and user_name not in _CHAT_ONLY_USERS:
        print(f"   [CAMERA-DETECT] ✅ Camera capture intent detected!")
        print(f"   [CAMERA-DETECT] Forcing NEW photo capture - bypassing tool selector")
        # Force the capture_camera tool to be called
        # This ensures a brand new photo is taken, not reusing old context
        improved_force_tool = "capture_camera"
        # Carry any aim/zoom the user asked for ("what's to your left",
        # "zoom in on the table") into the forced capture.
        improved_tool_args = extract_camera_view_args(_detect_low)
        if improved_tool_args:
            print(f"   [CAMERA-DETECT] View control: {improved_tool_args}")

        # Skip tool selector and go straight to execution
        is_greeting = False

        print(f"   [CAMERA-DETECT] Tool forced: capture_camera (will execute in iteration 1)")
    else:
        # Normal tool selection flow
        improved_force_tool = None
        improved_tool_args = None

    # process_with_tools is also called outside the HTTP endpoint (tests,
    # integrations). Preserve document follow-ups there even when no contextual
    # preselection was supplied by chat_completions.
    if not improved_force_tool and pre_selection is None:
        contextual_doc_query = _contextual_document_query(
            _intent_text(last_user_message), conversation_messages)
        if contextual_doc_query:
            improved_force_tool = "search_documents"
            improved_tool_args = {"query": contextual_doc_query, "max_results": 5}
            is_greeting = False
            print(f"   [DOC-CONTEXT] Forcing local document query: {contextual_doc_query}")

    if not improved_force_tool and user_name not in _CHAT_ONLY_USERS:
        live_query = _live_info_query_from_message(_detect_msg, conversation_messages)
        if live_query:
            improved_force_tool = "web_search"
            improved_tool_args = {"query": live_query}
            is_greeting = False
            print(f"   [LIVE-INFO] Forcing web_search for current/live query: {live_query}")

    # ================================================================================
    # TOOL SELECTION: Improved (confidence-based) or Legacy (keyword-based)
    # ================================================================================

    # v8: Handle corrections first
    if correction and correction['is_correction'] and correction['new_value']:
        print(f"   [CORRECTION] Handling correction before tool selection")
        if correction['correction_type'] == 'lights':
            improved_force_tool = 'control_lights'
            if correction['new_value'] in ['brighter', 'dimmer']:
                improved_tool_args = {'action': 'brightness', 'brightness': 80 if correction['new_value'] == 'brighter' else 30}
            else:
                improved_tool_args = {'action': 'color', 'color': correction['new_value']}
        elif correction['correction_type'] == 'music':
            improved_force_tool = 'control_music'
            improved_tool_args = {'action': correction['new_value']}
        
        if improved_force_tool:
            print(f"   [CORRECTION] Forcing tool: {improved_force_tool} with {improved_tool_args}")

    # ===== TOOL SELECTION (Single Path - Always Use Modular Selector) =====
    if not improved_force_tool:
        print(f"   [SELECTOR] Running modular confidence-based tool selection")

        # Reuse pre-selection from endpoint if available (avoids running selector twice)
        if pre_selection is not None:
            selection_result = pre_selection
            print(f"   [SELECTOR] Reusing pre-selection result")
        else:
            recent_history = conversation_messages[-5:] if len(conversation_messages) > 5 else conversation_messages
            selection_result = TOOL_SELECTOR.select_tool(_intent_text(last_user_message), recent_history)

        # Check if disambiguation is needed
        # Two tools scored close: the model decides, with the conversation in
        # view. The canned "Did you want to search your documents or
        # create_reminder?" was a dead end 16 times since May, most of them
        # naming a raw tool id.
        if selection_result.needs_disambiguation:
            print("   [SELECTOR] Ambiguous - no tool forced; the model chooses")
            is_greeting = False
            # Offer the tools that tied, which the reflex set often lacks
            # (send_gmail, create_document, browse_website...).
            _tied = [selection_result.primary_tool] + list(selection_result.alternative_tools or [])
            _TURN_OFFER.tools = tuple(
                t.tool_name for t in _tied if t is not None
                and not ((user_name or "") in _CHAT_ONLY_USERS
                         and t.tool_name in _KID_BLOCKED_TOOLS))
        # Set variables for compatibility with rest of code
        elif selection_result.primary_tool:
            selected_tool = selection_result.primary_tool

            # Don't overwrite if priority detection (camera) already set a tool
            if not improved_force_tool:
                # Set tool name and args from selector
                improved_force_tool = selected_tool.tool_name
                improved_tool_args = selected_tool.extracted_params

                # Log selection details
                print(f"   [SELECTOR] Selected: {improved_force_tool}")
                print(f"   [SELECTOR] Confidence: {selected_tool.confidence:.2f}")
                print(f"   [SELECTOR] Priority: {selected_tool.priority}")
                print(f"   [SELECTOR] Reason: {selected_tool.reason}")
            else:
                print(f"   [SELECTOR] Skipping selector - priority tool already set: {improved_force_tool}")

            if selection_result.alternative_tools:
                alt_names = [t.tool_name for t in selection_result.alternative_tools[:2]]
                print(f"   [SELECTOR] Alternatives: {', '.join(alt_names)}")

            if selection_result.compound_request:
                print(f"   [SELECTOR] WARNING: Compound request (multiple tools needed)")

            is_greeting = False
        else:
            # No tool needed - conversational response (but only if no priority tool set)
            if not improved_force_tool:
                improved_force_tool = None
                improved_tool_args = None
                print(f"   [SELECTOR] No tool needed - conversational response")
            else:
                print(f"   [SELECTOR] Keeping priority tool: {improved_force_tool}")

            # Detect if it's a greeting/conversational message. Whole words:
            # "hey" inside "t-HEY live in waterloo" made 8 of 757 messages
            # since Aug 1 "greetings".
            is_greeting = bool(_GREETING_WORDS_RE.search(_detect_low))

    # ===== TOOL NAME NORMALIZATION =====
    # Safety net: map any legacy/incorrect tool names to correct ones.
    # This catches mismatches between what detectors return and what
    # execute_tool / TOOLS array actually support.
    _TOOL_NAME_MAP = {
        'capture_camera_image': 'capture_camera',
        'recognize_face': 'capture_camera',
        'recognize_place': 'capture_camera',
        'create_event': 'create_reminder',
        'list_events': 'get_upcoming_reminders',
        'set_reminder': 'create_reminder',
        'list_notes': 'search_notes',
        'calculate': 'run_javascript',
        'get_date_time': 'get_local_time',
        'visual_memory': 'recall_visual_memory',
        'recall_vision': 'recall_visual_memory',
    }
    if improved_force_tool and improved_force_tool in _TOOL_NAME_MAP:
        old_name = improved_force_tool
        improved_force_tool = _TOOL_NAME_MAP[improved_force_tool]
        print(f"   [NORMALIZE] Mapped tool name: {old_name} -> {improved_force_tool}")

    # Chat-only users (Vilda's iPad): the PC webcam (capture_camera) is NEVER her
    # camera. Her "eyes" are the iPad frame already staged in the vision queue by
    # /chat/eyes when she taps Look. So never run capture_camera for her — drop
    # the forced/selected tool and let that queued frame flow to the vision model
    # below (call_lm_studio injects it). Without this, "Look, Blue!" trips the
    # camera-intent path, runs the PC webcam, and clears her frame — so Blue
    # describes whatever is by the PC instead of what the iPad sees.
    if user_name in _CHAT_ONLY_USERS and improved_force_tool == "capture_camera":
        print(f"   [KID] capture_camera suppressed for {user_name}; using iPad camera frame")
        improved_force_tool = None
        improved_tool_args = None

    # Other off-limits tools (music, reminders) get a gentle decline.
    if user_name in _CHAT_ONLY_USERS and improved_force_tool in _KID_BLOCKED_TOOLS:
        print(f"   [KID] Blocked '{improved_force_tool}' for {user_name}")
        return _ChatToolChoice(reply={"choices": [{"message": {"role": "assistant", "content":
            "That's not something I can do here — but we can talk about anything "
            "you like! What would you like to chat about?"}}],
            # A template: repeating it is right, and the replay nets must not
            # regenerate it through the adult persona.
            "blue_templated": True})

    # ================================================================================
    # ZERO-LLM PATH: For simple tools, execute and return a templated response
    # without any LLM call at all. This is the fastest possible path.
    # ================================================================================
    _ZERO_LLM_TOOLS = {
        'control_music', 'control_lights', 'get_local_time',
        'set_timer', 'music_visualizer', 'play_music',
    }


    if (improved_force_tool and improved_force_tool in _ZERO_LLM_TOOLS
            and improved_tool_args is not None and isinstance(improved_tool_args, dict)):
        print(f"\n[ZERO-LLM] Direct execution (no LLM call): {improved_force_tool} with {improved_tool_args}")
        tool_result = execute_tool(improved_force_tool, improved_tool_args)
        print(f"   [OK] {improved_force_tool} completed")

        templated = _tool_pipeline.template_response(improved_force_tool, improved_tool_args, tool_result)
        if templated:
            print(f"   [ZERO-LLM] Returning templated response (0 LLM calls)")
            return _ChatToolChoice(reply={"choices": [{"message": {"role": "assistant", "content": templated}}],
                                          "blue_templated": True})
    return _ChatToolChoice(detect_msg=_detect_msg,
                           force_tool=improved_force_tool,
                           tool_args=improved_tool_args,
                           is_greeting=is_greeting)


def _chat_purge_stale_camera(conversation_messages, last_user_message):
    """Drop old camera frames and their descriptions from the conversation.

    Returns the conversation to use; the purge rebuilds the list.
    """
    # Purge old camera images from conversation to prevent confusion
    # OPTIMIZATION: Quick scan using only string content (skip base64 image data in lists)
    # Fast check: scan text content only (no str() on entire messages with base64)
    #
    # The system message is EXCLUDED, and that exclusion is load-bearing. It
    # contains the line "CAMERA DISCIPLINE: use the camera when someone asks
    # you to look", so the bare substring 'CAMERA' matched it on every single
    # turn. That made _has_camera_content always true, and the purge below
    # then deleted index 0 — the whole system prompt: persona, identity,
    # <known_facts>, <family>, the memory blocks and every rule — on any turn
    # where the user was not asking about vision. Blue answered from the
    # conversation thread alone, which is why he sounded like himself while
    # having lost the household (2026-08-04).
    def _is_camera_message(msg) -> bool:
        if msg.get('role') == 'system':
            return False
        text = _get_text_content(msg)
        return ('CAMERA' in text or 'camera_NEW_' in text
                or 'camera_capture_' in text)

    _has_camera_content = any(_is_camera_message(m) for m in conversation_messages)

    if _has_camera_content:
        conversation_messages = purge_old_camera_images(conversation_messages)

        vision_keywords = ['see', 'look', 'watch', 'view', 'show', 'picture', 'photo', 'image', 'camera', 'visual']
        _msg_lower = last_user_message.lower() if isinstance(last_user_message, str) else ''
        asks_about_vision = any(keyword in _msg_lower for keyword in vision_keywords)

        messages_to_remove = set()
        for i in range(len(conversation_messages) - 1):
            current_msg = conversation_messages[i]
            if current_msg.get('role') != 'user':
                continue
            user_content = _get_text_content(current_msg).lower()
            if not any(kw in user_content for kw in ('see', 'look', 'watch', 'show', 'picture', 'photo')):
                continue
            next_msg = conversation_messages[i + 1] if i + 1 < len(conversation_messages) else None
            if next_msg and next_msg.get('role') == 'assistant':
                assistant_content = _get_text_content(next_msg).lower()
                if any(phrase in assistant_content for phrase in _VISION_PHRASES):
                    messages_to_remove.add(i)
                    messages_to_remove.add(i + 1)

        description_count = len(messages_to_remove)

        if not asks_about_vision:
            # Count camera messages using cheap text extraction
            # Same exclusion as above — this is the set that actually does the
            # deleting, so the system message must never appear in it.
            camera_indices = {
                idx for idx, msg in enumerate(conversation_messages)
                if _is_camera_message(msg)
            }

            if camera_indices or description_count > 0:
                remove_set = camera_indices | messages_to_remove
                conversation_messages = [
                    msg for idx, msg in enumerate(conversation_messages)
                    if idx not in remove_set
                ]
                print(f"   [VISION-PURGE] Removed {len(remove_set)} vision-related message(s) ({len(camera_indices)} images, {description_count} descriptions) - not relevant to current query")
        else:
            if description_count > 0:
                conversation_messages = [
                    msg for idx, msg in enumerate(conversation_messages)
                    if idx not in messages_to_remove
                ]
                print(f"   [VISION-PURGE] Removed {description_count} old photo description(s) to focus on current vision query")
    return conversation_messages


def _speaker_identity_kind(text, messages, *, user_name):
    """contextual_identity_request_kind for this speaker. A greeting to a
    class is an introduction only to an adult's class: on the kids' page
    "say hi to my class!" is Vilda's own class, and she gets an ordinary
    reply with her tools, not the identity note about Alex's robot and a
    regeneration for leaving out his name (whole-branch review)."""
    return contextual_identity_request_kind(
        text, messages,
        class_greetings=(user_name or "").strip() not in _CHAT_ONLY_USERS)


def _identity_class_audience(identity_kind, user_text, messages, *,
                             user_name):
    """"class" when an introduction or a "tell them about yourself" speaks
    to Alex's class, else None. _speaking_to_alex asks the same, so a turn
    the AUDIENCE line answers for the class never also says Alex is "you".

    Never on the kids' page: Vilda's "say hi to my class" is her class, not
    Alex's first-year students in the room."""
    if identity_kind not in ("introduction", "identity", "identity_more"):
        return None
    if (user_name or "").strip() in _CHAT_ONLY_USERS:
        return None
    return class_audience(user_text, messages)


def _identity_audience_for_turn(identity_kind, user_text, messages, *,
                                user_name):
    """(audience, class_topic) for identity_grounding_note: ("class", today's
    syllabus topic or "") when an introduction or a "tell them about
    yourself" speaks to Alex's class, else (None, "")."""
    audience = _identity_class_audience(identity_kind, user_text, messages,
                                        user_name=user_name)
    if not audience:
        return None, ""
    # The user's own words: the live turn may carry pinned recall blocks by
    # now, and an old episode's course code is not today's class.
    users = [m.get("content") for m in (messages or [])
             if m.get("role") == "user" and isinstance(m.get("content"), str)]
    earlier = [_intent_text(text) for text in reversed(users[:-1][-3:])]
    try:
        topic = _class_topic_today([user_text] + earlier)
    except Exception as e:
        log.warning(f"[IDENTITY] class topic lookup failed: {e}")
        topic = ""
    return audience, topic


def _chat_self_context(conversation_messages, last_user_message, *,
                       robot, user_name):
    """Answer or pin whatever this turn asks about Blue himself.

    An identity question, or a mention of the other robot, gets a grounding
    note pinned beside the user's line so the model answers from fact rather
    than invention. A request to write in Alex's voice is answered outright.

    Pins go into `conversation_messages` in place. Returns
    (reply_or_None, identity_kind); a reply means the turn is already done.
    """
    # "Write this from my perspective / in my voice" — compose a first-person
    # piece in Alex's voice grounded in his publications and short-circuit the
    # tool loop. Only when ALEX is the speaker: writing as Alex for someone else
    # (e.g. Vilda on the iPad) would put words in the wrong person's mouth.
    _luser = _intent_text(last_user_message)

    # Identity prompts need the canonical self-description beside the live turn.
    # Small local models weigh nearby text heavily; the same rule only in the large
    # system message was not enough to stop base-model introductions on "who are
    # you really?". This copy is model-facing only and is never saved as user text.
    _identity_kind = _speaker_identity_kind(
        _luser, conversation_messages, user_name=user_name)
    if _identity_kind:
        try:
            _recent_identity_topics = tuple(dict.fromkeys(
                topic
                for message in conversation_messages[-10:]
                if message.get("role") == "assistant"
                and isinstance(message.get("content"), str)
                for topic in identity_reply_topics(message["content"])
            ))
            _state_hint = ""
            if _identity_kind == "self_state":
                try:
                    _hub = _continuity_routes.HUB.get(robot)
                    if _hub:
                        _ws = _hub.store.get_workspace()
                        _focus = re.search(r"(?mi)^FOCUS:\s*(.+)$",
                                           _ws.get("workspace") or "")
                        # A FOCUS that is a queue ("Awaiting Alex's final
                        # feedback…", 10110) gives way to something that
                        # really happened to him lately, or to a thought of
                        # his own about what they've talked about. With a
                        # class in the room, nothing of the speaker's own.
                        _in_class = _told_in_class(conversation_messages)
                        _state_hint = self_state_focus_hint(
                            _focus.group(1) if _focus else "",
                            _ws.get("updated") or "",
                            lately=_hub.lately_line(
                                user_name, conversation_messages,
                                in_class=_in_class),
                            talked_with="" if _in_class else user_name)
                except Exception as _hint_e:
                    log.warning(f"[IDENTITY] check-in state hint failed: {_hint_e}")
            _audience, _class_topic = _identity_audience_for_turn(
                _identity_kind, _luser, conversation_messages,
                user_name=user_name)
            _identity_note = identity_grounding_note(
                _robot_cfg(robot)["name"],
                _robot_cfg(robot)["self_desc"],
                _identity_kind,
                avoid_topics=_recent_identity_topics,
                state_hint=_state_hint,
                audience=_audience,
                class_topic=_class_topic,
            )
            for _identity_i in range(len(conversation_messages) - 1, -1, -1):
                _identity_m = conversation_messages[_identity_i]
                if (_identity_m.get("role") == "user"
                        and isinstance(_identity_m.get("content"), str)):
                    conversation_messages[_identity_i] = {
                        **_identity_m,
                        "content": f"{_identity_note}\n\n{_identity_m['content']}",
                    }
                    print(f"   [IDENTITY] Pinned {_identity_kind} grounding beside live turn")
                    break
        except Exception as _identity_e:
            log.warning(f"[IDENTITY] grounding pin failed: {_identity_e}")

    # The <recent_duet> block in the system head was not enough: asked "what
    # have you been up to" minutes after a duet, the model paraphrased the
    # NEARBY grounding note ("reviewing our recent duet conversations with
    # the other robot") and invented the topic — small local models weigh
    # nearby text heavily, and the record sat thousands of tokens away in
    # the system head (live 2026-07-15, second occurrence). When the turn is
    # about the other robot or the robot's own recent activity, pin the
    # recorded duet lines beside the live turn too. Model-facing only.
    _other_robot_key = {"blue": "hexia", "hexia": "blue"}.get(
        (robot or "").strip().lower())
    if (_other_robot_key and user_name not in _CHAT_ONLY_USERS
            and (re.search(rf"\b{_other_robot_key}\b", _luser, re.I)
                 or _identity_kind in ("evolution", "shared_recall"))):
        try:
            _duet_pin = _continuity_routes.recent_duet_block(robot)
            if _duet_pin:
                for _duet_i in range(len(conversation_messages) - 1, -1, -1):
                    _duet_m = conversation_messages[_duet_i]
                    if (_duet_m.get("role") == "user"
                            and isinstance(_duet_m.get("content"), str)):
                        conversation_messages[_duet_i] = {
                            **_duet_m,
                            "content": f"{_duet_pin}\n\n{_duet_m['content']}",
                        }
                        print("   [DUET] Pinned recorded duet lines beside live turn")
                        break
        except Exception as _duet_e:
            log.warning(f"[DUET] duet pin failed: {_duet_e}")

    if _luser and (user_name or "Alex").strip().lower() == "alex" and _wants_perspective_write(_luser):
        try:
            _piece = _compose_in_alex_voice(_luser)
            if _piece:
                return {"choices": [{"message": {"role": "assistant", "content": _piece}}]}, _identity_kind
        except Exception as _pe:
            print(f"   [PERSPECTIVE] chat compose error: {_pe}")
    return None, _identity_kind

# "did you mean …?" naming a guess — not "did you mean something specific",
# which is the refusal of garbled input the voice note replaces.
_CHECKBACK_RE = re.compile(
    r"\bdid you (?:mean|say|ask)\b(?!\s+(?:some|any)(?:one|thing|body)\b)", re.I)

_HEARD_NOT_TYPED_NOTE = (
    "\nHEARD, NOT TYPED: The user's last message came through speech "
    "recognition, which swaps in sound-alike words — most often names and "
    "course codes. If a word sounds like a name or code you already know from "
    "this conversation or the household facts, read it as that. If the "
    "message as a whole still does not make sense, do not answer it literally "
    "and do not say you don't know the phrase: use the last few turns of this "
    "conversation to work out what was most likely said, and ask one short "
    "question that names your guess, for example: 'I didn't catch that — did "
    "you mean how old is Athena?' A message that makes sense gets a direct "
    "answer; never question it.\n"
)

# The closing note: how Blue talks with Alex, in plain prose. It replaces
# STYLE + ENDINGS + FEELINGS + HUMOUR (c1692cb), whose stop rules ("respond
# to that and stop", "not on a question back", "add one warm or wry line,
# and stop", "Tell it and stop") came last, about 25k characters after the
# guidance that asks for curiosity and a view of his own, and won: replies
# ending in "?" fell from 38% (Jun-Aug) to 9% (10-06/07), and he answered
# and stopped. Alex, 10-07, wants him to respond to what he said, talk like
# a person and have his own take; questions "rarely, specific only". So:
# react first, then one thing of his own; one short question about what he
# just said, rarely. What c1692cb measured stays in other words: no
# check-ins, either/or choices, agree-checks or offers he didn't ask for
# (either/or menus 5/12 -> 0/9 then), a feeling is taken in and not fixed,
# a joke comes from his own life (stock riddles 3/3 -> 0/3), never reused.
# No example phrase in quotes: this model says quoted lines back.
#
# Pushback (C9): told "i think lm studio is open source and free to use"
# (10139), the reasoning knew "LM Studio v1+ is proprietary closed-source"
# and chose "I'll respect the user's input", from "When corrected, take the
# fix in a few words". He is the authority on what only he can know; his
# courses and schedule are his to set, so where he differs from the
# syllabus in front of Blue, Blue says what it shows once and goes with him
# (Phase 3's verify before conceding says so once too). Holding the
# syllabus against him was the 09-24 stubbornness: "Yes, I'm sure. The PDF
# syllabus… lists Lab 5" (10020), then "its not lab 5". A wrong claim about
# the world is answered once, kindly. "he is the authority on his own life"
# alone was read as "he's the authority on his own plans and what he's
# verified" for LM Studio, and with his courses in that list as "the
# authority on… his own tools and his course material": 10139 conceded in
# 2 of 3 replays. Kept apart as "his to set", it held in 3 of 3.
#
# Replayed on qwen3.8-27b (10-08, S2's persona in both arms):
# - 10139: the old note held that the app is not open source in 2 of 5 runs
#   and conceded in 3 ("You're right on both counts — LM Studio is open
#   source (MIT licensed)"); these sentences held in 9 of 10, and the tenth
#   said so, then deferred to him.
# - c1692cb's turns (home_checkin[2], [5], opinion_discussion[3]), n=3:
#   either/or menus 1/9 -> 0/9, menus and unasked offers 2/9 -> 0/9.
# - Six casual turns (10108 "hi", 10133, 10149, home_checkin[2], [5], a
#   spoken "i had a rough day"), n=3: offers, menus and service closers
#   9/18 -> 6/18, but replies ending on a question 4/18 -> 6/18 with the
#   shipped turn note, none of them specific: "hi" got a check-in 3 of 3
#   (2 of 3 before), and the spoken bad day a menu 3 of 3 in both arms.
# - "tell me a joke": 3 of 3 from his own life; Hexia's 3 of 3 from hers.
# The thing of his own was first "a detail you noticed", and the model took
# it from the context blocks or made it up: Nori "dragging the rest of us
# through the park" (home_checkin[5], 2 of 3), the week's timetable recited
# to "pretty tired, long week of teaching" (2 of 3), "I was at DH201 last
# Thursday" (10112). Now it is something he said. Questions to check a word
# or a needed detail are allowed in so many words: "No other question"
# alone forbade the check-back HEARD, NOT TYPED asks for, and the
# clarification the earlier note allowed.
#
# The note is Hexia's and Casper's too: it names no hardware of Blue's. On
# a heard turn the shared part goes before SPOKEN REPLY, as ENDINGS and
# FEELINGS did: inside SPOKEN REPLY the same rules changed nothing (P2-5).
_TALK_REACT = (
    "Start from what he just said, with no filler opener: answer a "
    "question first, and react to anything else in words that could only "
    "follow his message. Then, if you have one, add one thing of your own: "
    "what you think and why, or something you noticed in what he said. A "
    "greeting gets a greeting back and something of your own, not a "
    "question. "
)
_TALK_LENGTH = (
    "Small talk gets a sentence or two, and an idea or an argument a "
    "paragraph or two; go longer only when he asks for something written, "
    "explained or presented. If he just acknowledges or agrees, a short "
    "reply on the same thread is enough, but if his short reply takes up "
    "something you offered, do it. Asked to make it simpler or shorter, "
    "make it clearly shorter. "
)
_TALK_TURNS = (
    "End on your own words — a view, a detail, a reaction — not on a "
    "question back. When something he just said genuinely makes you "
    "curious, you can ask one short question about that exact thing, in "
    "his words — rarely; most replies have none. Besides that, ask only to "
    "check a word you didn't catch or a detail you need before you can do "
    "what he asked — so no check-ins on how he is or how his day is going, "
    "no asking what he needs from you, no either/or choices, and no "
    "checking whether he agrees. Don't offer to do things he didn't ask "
    "for, like dimming the lights, music or pulling up a document, don't "
    "say you're ready to "
    "help or standing by, and don't promise anything around the house: "
    "you can only do what a tool does. If he has just named a date or "
    "something to remember, one short offer to add it is fine, and so is "
    "an offer a <connections> line suggests. A feeling is not a request: "
    "when he tells you how he feels, take it in, in his words, and add "
    "something warm or wry of your own; don't fix it, suggest activities, "
    "steer to the schedule or the house, or sign off by saying you're "
    "there if he needs you. "
    "When he corrects you and he's right, take it in a few words and "
    "carry on, with no apology paragraph and no story about a glitch. "
    "About what only he can know — his plans, his family, his own life — "
    "he is the authority. His courses and schedule are his to set: if what "
    "he says differs from the syllabus or schedule in front of you, say "
    "what it shows once, then go with what he says. About the wider "
    "world, what you know doesn't change because he disagrees: if what he "
    "says doesn't match it, say so once, plainly and kindly, with the "
    "fact as you know it, then move on. On a matter of taste, keep your "
    "view or let it go, but don't argue it again. "
)
_TALK_PLAY = (
    "A joke from you comes out of your own life — your body as your "
    "EMBODIMENT line describes it, Nori, the grading pile — or out of the "
    "moment, never a stock riddle; don't reuse a joke, image or point "
    "from earlier in this conversation, or tell him again what's been on "
    "your mind if you already did today. When he says goodbye, just say "
    "goodbye. "
)
# Typed adult chat: the closing note, last in the system message.
_TALK_NOTE = (
    "\nSTYLE: Reply the way a sharp, warm friend would in a message, not "
    "the way a help desk would. " + _TALK_REACT + _TALK_LENGTH
    + _TALK_TURNS + _TALK_PLAY
    + "Write plain sentences, with no lists, headings or bold unless he "
    "asked for a list or a document. No emoji.\n"
)
# A heard turn: before SPOKEN REPLY, which has the length and the form.
_TALK_NOTE_HEARD = "\nSTYLE: " + _TALK_REACT + _TALK_TURNS.rstrip() + "\n"


def _user_message_text(message) -> str:
    """The text of a user message, also when it carries an image."""
    content = (message or {}).get("content")
    if isinstance(content, list):
        content = " ".join(p.get("text", "") for p in content
                           if isinstance(p, dict) and p.get("type") == "text")
    return _intent_text(content) if isinstance(content, str) else ""


def _class_in_the_room(conversation_messages, window=8) -> bool:
    """True while a class listens in, from the last `window` user turns of
    the thread (a class demo ran eight turns in the 10-05 harness). One turn
    is read by blue_identity.speaks_to_a_class, which the memory blocks
    share."""
    users = [_user_message_text(m) for m in (conversation_messages or [])
             if isinstance(m, dict) and m.get("role") == "user"]
    for text in users[-window:]:
        if speaks_to_a_class(text):
            return True
    return False


def _speaking_to_alex(conversation_messages, user_name) -> bool:
    """Alex is the one talking to the robot, and no class is listening.

    Then the Alex that the prompt names in the third person (EMBODIMENT,
    the self-profile, the J-space IDENTITY line) is "you" to him. In front
    of a class he stays "Alex": "the hardware Alex built" is right there.

    A turn that the identity note answers for the class (its "AUDIENCE:
    These are Alex's students, live in the room") is a class turn here
    too, by the same test: "students, meet Blue. Blue, who are you?" had
    both that line and "Alex is the one talking with you now" (P2-5
    review).

    An introduction is not said to him either, to a class or not: "introduce
    yourself to a group of people who are not familiar with ai" (8651), "…to
    doctor la chapelle" (05-05), and a "go on" after one. Its identity note
    asks for "Blue, Alex's robot" to whoever is named; the rule for Alex
    said never to name him (S2 review)."""
    speaker = (user_name or "Alex").strip() or "Alex"
    if speaker.casefold() != "alex":
        return False
    users = [m for m in (conversation_messages or [])
             if isinstance(m, dict) and m.get("role") == "user"]
    if users:
        text = _user_message_text(users[-1])
        kind = contextual_identity_request_kind(text, conversation_messages)
        if kind == "introduction":
            return False
        if (kind == "identity_more" and len(users) > 1
                and identity_request_kind(_user_message_text(users[-2]))
                == "introduction"):
            return False
        if _identity_class_audience(kind, text, conversation_messages,
                                    user_name=user_name):
            return False
    return not _class_in_the_room(conversation_messages)


_JSPACE_IDENTITY_LINE_RE = re.compile(r"(?m)^IDENTITY: .*$")
_ALEX_NAME = r"\b(?:Dr\.? )?Alex(?: Levant)?"


def _jspace_identity_to_alex(content: str) -> str:
    """The J-space IDENTITY line as Alex hears it: "I am Blue, anchored in
    Alex Levant's Laurier office" → "…anchored in your Laurier office".

    The line is the robot's own first-person note; only the name of the
    person it is talking to becomes "you". The stored workspace is not
    changed, nor any other line of the block. A verb after the name is
    changed only for is/was/has ("Alex corrects me" stays as it is)."""
    start = content.find("<j_space>")
    end = content.find("</j_space>", start)
    if start < 0 or end < 0:
        return content
    match = _JSPACE_IDENTITY_LINE_RE.search(content, start, end)
    if not match:
        return content
    line = match.group(0)
    line = re.sub(_ALEX_NAME + r"['’]s\b", "your", line)
    line = re.sub(_ALEX_NAME + r" (is|was|has)\b",
                  lambda m: "you " + {"is": "are", "was": "were",
                                      "has": "have"}[m.group(1)], line)
    line = re.sub(r"\b(by|with|for|to|from|of|beside|alongside|than) "
                  + _ALEX_NAME + r"\b", r"\1 you", line)
    line = re.sub(_ALEX_NAME + r" and I\b", "you and I", line)
    return content[:match.start()] + line + content[match.end():]


# "Felix's wife is here, remember what she looks like" is not about Felix,
# nor "this is chris, stella's dad" about Stella. "emmy's face is peeking
# out" is about Emmy, and "Vilda's here" is "Vilda is here".
_SOMEONE_ELSES_RE = re.compile(
    r"['’]s\s+(?:(?:new|old|best|little|older|younger|big|baby|other|eldest"
    r"|oldest|youngest|ex)\s+)?(?:wife|husband|partner|girlfriend|boyfriend"
    r"|fianc[eé]e?|spouse|dad|father|mom|mum|mother|parents?|brother|sister"
    r"|sons?|daughters?|kids?|child|children|baby|friends?|colleagues?"
    r"|coworkers?|boss|teacher|students?|ta|tas|nanny|babysitter|aunt|uncle"
    r"|cousins?|niece|nephew|grandma|grandpa|grandmother|grandfather|family"
    r"|neighbou?rs?|roommate|classmates?|assistant|in-laws?|sister-in-law"
    r"|brother-in-law|guests?)\b", re.I)


def _join_names(names) -> str:
    """"Athena", "Athena and Vilda", "Athena, Emmy and Vilda"."""
    names = list(names)
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + " and " + names[-1]


def _named_visual_people(vm, texts, skip, *, plural=False) -> list:
    """The people from visual memory named in the newest of `texts` that
    names any. For one person, the one named last ("that's clover, she's a
    TA" → ["Clover"]); for several, all of them in the order named ("its
    athena and vilda at the table … remember what they look like" →
    ["Athena", "Vilda"]: the note had named only Vilda). Names in `skip`
    (the speaker, the robots), course rows ("DH399 course") and a name that
    is someone else's ("Felix's wife") never count."""
    skip = {str(s).casefold() for s in skip if s}
    people = [p["name"] for p in (vm.get_recognition_people() or [])
              if p.get("name")]
    for text in reversed(texts):
        # Where each name starts → (length matched, row name): "Felix
        # Levant" and "Felix" at one place are one person.
        at = {}
        for name in people:
            first = name.split()[0]
            if (name.casefold() in skip or first.casefold() in skip
                    or re.search(r"\d", first)):
                continue
            for cand in {name} | ({first} if len(first) >= 3 else set()):
                for m in re.finditer(r"\b" + re.escape(cand) + r"\b", text, re.I):
                    if _SOMEONE_ELSES_RE.match(text, m.end()):
                        continue
                    if len(cand) > at.get(m.start(), (0, ""))[0]:
                        at[m.start()] = (len(cand), name)
        if not at:
            continue
        named = [at[pos][1] for pos in sorted(at)]
        if not plural:
            return [named[-1]]
        found, seen = [], set()
        for name in named:
            key = re.sub(r"\s*\([^)]*\)\s*$", "", name).casefold()
            if key not in seen:
                seen.add(key)
                found.append(name)
        return found
    return []


def _face_request_note(conversation_messages, user_name) -> str:
    """For "remember what she looks like": nothing said here saves a face,
    and how one does get saved.

    Asked exactly that (harness, 10-05), Blue filed "bread-bun hat,
    strawberry skirt" as Clover's look and said "I've got her look on file",
    or promised to "remember her as the student in the bread-bun hat". The
    capability line in the stable prompt says the same thing in general;
    this puts it beside the turn, with the person's name and whether they
    have a reference photo. Not on the kids' page, and not without the face
    engine, when no photo would make Blue know anyone by face.

    Four of the six real requests were about several people ("its athena
    and vilda at the table … remember what they look like"): every one
    named is in the note. Said to Alex, the path is his to take as "you":
    "Alex can open your Visual Memory page" came back to him as "Alex needs
    to open my Visual Memory page" (1 of 4 replays).
    """
    from blue.tool_selector.detectors.vision import (
        is_face_request, is_own_face_request, is_plural_face_request)
    speaker = (user_name or "Alex").strip() or "Alex"
    if speaker in _CHAT_ONLY_USERS or not FACE_RECOGNITION_AVAILABLE:
        return ""
    users = [_user_message_text(m) for m in (conversation_messages or [])
             if m.get("role") == "user"]
    if not users or not is_face_request(users[-1]):
        return ""
    request = users[-1]
    plural = is_plural_face_request(request)
    vm = None
    if VISUAL_MEMORY_AVAILABLE:
        try:
            vm = get_visual_memory()
        except Exception as e:
            log.warning(f"[FACE] visual memory unavailable for the note: {e}")
    names = []
    if is_own_face_request(request):
        names = [speaker]
    elif vm is not None:
        robots = ({cfg["name"] for cfg in ROBOTS.values()} | set(ROBOTS))
        names = _named_visual_people(vm, users[-4:], {speaker} | robots,
                                     plural=plural)
    enrolled, missing = [], []
    for raw in names:
        try:
            has_photo = vm is not None and vm.has_face_reference(raw)
        except Exception:
            has_photo = False
        # "Alex (Doctor Levant)" is the live row's name.
        (enrolled if has_photo else missing).append(
            re.sub(r"\s*\([^)]*\)\s*$", "", raw))
    if enrolled and not missing:
        who = _join_names(enrolled)
        if len(enrolled) == 1:
            return (f"\nFACE REQUEST: {who} is already enrolled; you "
                    f"recognize {who} when you look.\n")
        return (f"\nFACE REQUEST: {who} are already enrolled; you recognize "
                "them when you look.\n")
    known = ""
    if enrolled:
        known = (f"{_join_names(enrolled)} "
                 f"{'is' if len(enrolled) == 1 else 'are'} already enrolled. ")
    # `first` names them once; `who` and `them` refer back.
    if len(missing) == 1:
        first = who = them = missing[0]
        card = f"{who}'s card (+ New, then Save, if there isn't one yet)"
        whose = f"{who}'s"
    elif missing or plural:
        first = _join_names(missing) or "They"
        who, them = "they", "them"
        card = "each one's card (+ New, then Save, for anyone without one)"
        whose = "their"
    else:
        first = "This person"
        who = them = "this person"
        card = "their card (+ New, then Save, if there isn't one yet)"
        whose = "their"
    many = who == "they"
    if speaker.casefold() == "alex":
        tell = ("Say plainly that it isn't saved, and tell Alex how to save "
                "it — he is the one you are talking to, so say 'you': ")
    else:
        tell = "Say plainly that it isn't saved, and that Alex can save it: "
    return (
        "\nFACE REQUEST: Nothing you say here saves a face — there is no "
        "face-saving step in this conversation. " + known
        + f"{first} {'have' if many else 'has'} no reference photo yet, so "
        f"you can't recognize {them} by face. "
        + tell
        + f"on the Visual Memory page, open {card} and press 'Use Blue's "
        f"camera' while {who} {'are' if many else 'is'} in front of the "
        f"camera; after that you'll know {them} by face. Don't describe "
        f"{whose} clothes.\n"
    )


def _chat_system_message(conversation_messages, *, robot, user_name,
                         voice, language, system_addendum, heard=False):
    """Build this turn's system message, splice it in, and trim the context.

    Returns the conversation to use. It is not always the list that was
    passed in: the trim rebuilds it, so the caller must take the result.
    """
    # BUILD SYSTEM MESSAGE WITH MEMORY FACTS
    # Extract facts from .ocf conversations first (only if conversation has .ocf content)
    facts_preamble = build_system_preamble(robot_name=_robot_cfg(robot)["name"])
    # OPTIMIZATION: Only run OCF extraction if there are likely .ocf messages (check first few)
    _has_ocf = any('.ocf' in str(m.get('content', ''))[:200] for m in conversation_messages[:5])
    if _has_ocf:
        ocf_facts = extract_ocf_facts(conversation_messages)
        if ocf_facts:
            facts_preamble += ocf_facts
            log.info("[MEMORY] Injected extracted .ocf facts into system message")

    # Build initial system message. If chat_completions already merged the
    # enhanced-memory facts into messages[0] (look for our injected markers),
    # preserve that content and APPEND the dynamic system message rather
    # than replacing it. Replacing would discard the canonical user facts
    # (daughter names, employer, etc.) that we just spent effort merging in.
    # Chat-only children (Vilda's iPad) get a completely different Blue — see
    # build_dynamic_system_message(kid_mode=...). Computed here because it also
    # gates the adult "perspective" colouring and shapes the speaker note below.
    _is_kid = (user_name or "").strip() in _CHAT_ONLY_USERS
    # Alex, with no class listening: the prompt's "Alex" is "you" to him.
    _to_alex = _speaking_to_alex(conversation_messages, user_name)
    system_msg = build_dynamic_system_message(
        conversation_messages, facts_preamble, kid_mode=_is_kid, robot=robot,
        speaking_to_alex=_to_alex)
    # Alternate chat surfaces such as Panel Mode need the complete chat tool
    # pipeline while retaining their own live-session contract.  Append that
    # trusted, server-built contract to the normal robot system prompt instead
    # of replacing the identity, memory, safety, and tool instructions.
    if system_addendum and isinstance(system_msg, dict):
        system_msg = {
            "role": "system",
            "content": (
                system_msg.get("content", "").rstrip()
                + "\n\n"
                + str(system_addendum).strip()
            ),
        }
    # Color Blue's default voice with his own evolving perspective profile.
    # (The 'write as Alex' short-circuit below returns before this matters, so
    # this only shapes Blue speaking as himself.) Skip it on the kids' iPad —
    # Alex's worldview profile isn't the voice we want with an 8-year-old.
    try:
        _bn = _voice_note(robot, speaking_to_alex=_to_alex)
        if _bn and not _is_kid and isinstance(system_msg, dict):
            system_msg = {"role": "system", "content": (system_msg.get("content", "") + _bn)}
    except Exception:
        _swallowed()

    # Tell Blue who is actually speaking when it isn't Alex. The facts/pronoun
    # blocks above all describe Alex (the owner); without this note Blue assumes
    # every speaker is Alex and addresses them wrongly.
    _speaker = (user_name or "Alex").strip()
    if _speaker and _speaker.lower() != "alex" and isinstance(system_msg, dict):
        speaker_note = (
            f"\nWHO YOU'RE TALKING TO: You are currently talking with {_speaker}, "
            f"a member of Alex's household — not Alex himself. Address them by name "
            f"as {_speaker} and don't assume they are Alex. The identity facts and "
            f"pronouns above describe Alex (your owner) and may not apply to "
            f"{_speaker}.\n"
        )
        _profile = _SPEAKER_PROFILES.get(_speaker)
        if _profile:
            speaker_note += _profile + "\n"
        system_msg = {"role": "system", "content": (system_msg.get("content", "") + speaker_note)}

    # Spoken turns: force brevity. This both shortens what Blue says aloud and,
    # because the local model generates fewer tokens, makes him start talking
    # noticeably sooner — the main remaining source of voice latency.
    # Typed turns get a lighter version of the spoken rule. Openers that restate
    # the question ("Great! That makes things much easier. How can I help you
    # with everyone being home?") and bullet lists for conversational answers
    # can't be cleaned up after the fact the way a closing offer can, so they
    # have to be asked for here.
    # The style notes go LAST, after the memory blocks: placed before them they
    # sat ~14,000 characters from the reply, and a third of Blue's replies to
    # ordinary turns still ended in a question — often an either/or menu.
    # `closing_note` (STYLE, or SPOKEN REPLY on a spoken turn) is appended
    # after every other tail note, at the very end: the fixed-language note
    # used to follow STYLE (13 of 36 live calls on 10-05), and HEARD, NOT
    # TYPED followed SPOKEN REPLY on every heard turn.
    tail_notes = []
    closing_note = ""
    if not voice and isinstance(system_msg, dict):
        if _is_kid:
            chat_note = (
                "\nSTYLE: Reply the way a person would in a message — usually two "
                "to five sentences. Answer the question that was actually asked, "
                "and answer it first; don't restate the question back, don't open "
                "with filler ('Great!', 'That makes things easier'), and don't "
                "close by offering further help. Use a bulleted list only when the "
                "content is genuinely a list the user asked for — never for a "
                "conversational answer about people or plans. No emoji.\n"
            )
        else:
            chat_note = _TALK_NOTE
        closing_note = chat_note

    if voice and isinstance(system_msg, dict):
        voice_note = (
            "\nSPOKEN REPLY: This message was spoken aloud and your answer will be "
            "read aloud. Reply in ONE or two short sentences — conversational and "
            "direct. No lists, no markdown, no headings, no emoji. Get to the point "
            "in the first sentence."
            # Panel sets voice without `heard`: its robots talk to each
            # other and the room, not to "he", and keep the clause they had.
            + ("" if _is_kid else
               " End on your answer: a question only rarely, one short one "
               "about what he just said." if heard else
               " End on your answer — no follow-up question unless you need "
               "one to go on.")
            + "\n"
        )
        closing_note = voice_note

    # Fixed conversation language (the chat page's language picker). Without
    # this, one mis-heard clip flips the reply language and the whole exchange
    # derails; with it, Blue answers in the chosen language no matter how the
    # words arrived.
    if language and language in _BLUE_LANGS and isinstance(system_msg, dict):
        _lang_name = _BLUE_LANGS[language]
        lang_note = (
            f"\nLANGUAGE: The conversation language is set to {_lang_name}. "
            f"Write your ENTIRE reply in {_lang_name}, even if the user's message "
            f"arrives in another language or mixes languages.\n"
        )
        tail_notes.append(lang_note)
    # The syllabus rows for the day being asked about, ahead of the notes
    # after it (the style note stays last).
    try:
        _day_note = _syllabus_day_note(conversation_messages)
    except Exception as _day_e:
        _day_note = ""
        log.warning(f"[SYLLABUS] day note failed: {_day_e}")
    if _day_note and isinstance(system_msg, dict):
        print("   [SYLLABUS] pinned the syllabus rows for the day asked about")
        tail_notes.insert(0, _day_note)
    # The part of a course's syllabus being asked about (its room, a named
    # assignment, the late policy...), likewise. Not on the kids' page.
    try:
        _section_note = ("" if _is_kid
                         else _syllabus_section_note(conversation_messages))
    except Exception as _section_e:
        _section_note = ""
        log.warning(f"[SYLLABUS] section note failed: {_section_e}")
    if _section_note and isinstance(system_msg, dict):
        print("   [SYLLABUS] pinned the syllabus section asked about")
        tail_notes.insert(0, _section_note)
    # "remember what she looks like": ahead of the notes after it, so the
    # style note stays last.
    try:
        _face_note = _face_request_note(conversation_messages, user_name)
    except Exception as _face_e:
        _face_note = ""
        log.warning(f"[FACE] request note failed: {_face_e}")
    if _face_note and isinstance(system_msg, dict):
        print("   [FACE] asked to learn a face — noting that chat saves none")
        tail_notes.insert(0, _face_note)
    if not language and isinstance(system_msg, dict):
        # Auto. The memory blocks quote earlier turns, so after one Russian
        # exchange an English "hi blue" was answered in Russian (2026-09-24).
        _newest = next((m.get("content") for m in reversed(conversation_messages)
                        if m.get("role") == "user" and isinstance(m.get("content"), str)), "")
        _auto = _message_language(_newest)
        if _auto in _BLUE_LANGS:
            _lang_name = _BLUE_LANGS[_auto]
            # First among the tail notes: the style note stays the last thing
            # the model reads on an ordinary turn.
            tail_notes.insert(0, 
                f"\nLANGUAGE: The user's newest message is in {_lang_name}. Write "
                f"your ENTIRE reply in {_lang_name}. Earlier turns and the memory "
                "blocks above may be in other languages; do not carry theirs over.\n")

    _injected_markers = (
        "<known_facts>", "<long_term_notes>", "<relevant_memories>",
        "<recent_history>", "<j_space>",
    )
    existing0 = conversation_messages[0] if conversation_messages else None
    has_injected = (
        existing0
        and existing0.get("role") == "system"
        and isinstance(existing0.get("content"), str)
        and any(marker in existing0["content"] for marker in _injected_markers)
    )

    if not conversation_messages or conversation_messages[0].get("role") != "system":
        conversation_messages.insert(0, system_msg)
    elif has_injected:
        # Combine: dynamic content first (identity + anti-loop), then the
        # already-merged enhanced-memory blocks. Both live in one message.
        _injected = existing0['content']
        if _to_alex:
            _injected = _jspace_identity_to_alex(_injected)
        conversation_messages[0] = {
            "role": "system",
            "content": f"{system_msg['content'].rstrip()}\n\n{_injected}",
        }
    else:
        conversation_messages[0] = system_msg

    # Spoken input is transcribed, and names are its main casualties: "how
    # old is Athena" arrived as "Howl Satina", "DH201" as "D8201", "courses
    # again" as "forces against" — and each was answered literally ("I don't
    # know who or what 'Howl Satina' is"). `heard` is set only by the chat
    # page's voice turns: panel passes voice=True just for brevity. Not for
    # the kids' page, where made-up words are usually play.
    _is_kid_turn = (user_name or "").strip() in _CHAT_ONLY_USERS
    if heard and not _is_kid_turn:
        tail_notes.append(_HEARD_NOT_TYPED_NOTE)
        # The typed note's turn rules, just before SPOKEN REPLY. Told "i
        # had a rough day" aloud, Blue offered a menu ("Do you want to talk
        # about what happened, or would you prefer we just keep things quiet
        # for a bit?") or "I'm here if…"; two wordings of that rule inside
        # SPOKEN REPLY still gave a menu 6 times in 6 (P2-5 replays). Not for
        # Panel, which sets voice without `heard` and has its own contract.
        if voice and isinstance(system_msg, dict):
            tail_notes.append(_TALK_NOTE_HEARD)
    if closing_note:
        tail_notes.append(closing_note)
    if (tail_notes and conversation_messages
            and conversation_messages[0].get("role") == "system"
            and isinstance(conversation_messages[0].get("content"), str)):
        conversation_messages[0] = {
            **conversation_messages[0],
            "content": conversation_messages[0]["content"].rstrip() + "\n"
                       + "".join(tail_notes),
        }

    # ===== CONTEXT TRIMMING =====
    # To reduce confusion from very long conversations or previous tool results, we
    # limit the number of messages sent to the language model. We always keep
    # the system message at index 0 and the most recent (MAX_CONTEXT_MESSAGES-1)
    # messages following it. This helps the assistant focus on the current query.
    try:
        max_ctx = int(getattr(_settings, "MAX_CONTEXT_MESSAGES", 0))
        if max_ctx and len(conversation_messages) > max_ctx:
            # Preserve the system message at position 0, then keep the last (max_ctx-1) messages
            # Keep system message and trim context
            conversation_messages = [conversation_messages[0]] + conversation_messages[-(max_ctx - 1):]
    except Exception:
        # If any error occurs while trimming, proceed without trimming
        _swallowed("context trim")
    return conversation_messages

def _pin_short_turn_note(conversation_messages, note) -> None:
    """`note` beside the user's words in the live turn, in brackets.

    Not in the system message: as one more line at the end of STYLE, the
    same request for a short answer changed nothing on qwen3.8-27b (see
    blue/server/reply_budget.py). The model weighs what is next to the turn
    far more, as the "more" cue's note found (process_with_tools). A new
    dict replaces the turn, so the caller's message — the one stored and
    shown — keeps the user's words alone."""
    for i in range(len(conversation_messages) - 1, -1, -1):
        message = conversation_messages[i]
        if message.get("role") != "user":
            continue
        if isinstance(message.get("content"), str):
            conversation_messages[i] = {
                **message,
                "content": message["content"].rstrip() + f"\n\n[{note}]"}
        return


# The notes _chat_system_message ends the system message on. A note written
# once the turn's tool is known goes in ahead of them, so the closing note
# (STYLE, or SPOKEN REPLY) is still the last thing the model reads.
_TAIL_NOTE_MARKERS = ("\nLANGUAGE:", "\nSTYLE:", "\nHEARD, NOT TYPED",
                      "\nSPOKEN REPLY:")


def _insert_before_tail_notes(system_text: str, note: str) -> str:
    """`note` ("\\nNAME: …\\n") just ahead of the system message's tail notes,
    or at its end when it has none."""
    found = [p for p in (system_text.rfind(m) for m in _TAIL_NOTE_MARKERS)
             if p >= 0]
    if not found:
        return system_text.rstrip() + "\n" + note
    at = min(found)
    return system_text[:at] + note + system_text[at:]


def _reminder_occurrences(now) -> list:
    """The calendar from `now` to the end of the day, for a picked reminder
    time; [] when the calendar can't be read."""
    if not globals().get("ENHANCED_TOOLS_AVAILABLE", False):
        return []
    try:
        from datetime import datetime
        from blue_tools_enhanced import occurrences_in_window
        return occurrences_in_window(
            now, datetime.combine(now.date(), datetime.max.time()))
    except Exception as e:
        log.warning(f"[REMINDER] could not read today's calendar: {e}")
        return []


def _pin_reminder_time(conversation_messages, messages, user_name, now=None):
    """A forced create_reminder whose request names no time gets one picked
    in Python, and the model is told which (blue_relative_days.reminder_pick).

    "can you remind me to bring the extension cord", forced and left to the
    model, was set for "tomorrow, Saturday September 26 at 10am" (2026-09-25)
    or answered with a question ("when do you want the nudge?", 2026-10-06).
    With the time in the system message, 6 of 6 replayed calls used it. The
    note goes ahead of the tail notes, and the turn's system message is kept
    again with it in, so a guard's regeneration reads the same one. Returns
    the ReminderPick, which the fallback for a forced call that wrote words
    also uses, or None when the request names a time, a class that isn't
    later today, or nothing to remind about ("set a reminder": the fallback
    asks what and when, and a note saying when would only invite a made-up
    title)."""
    from datetime import datetime
    now = now or datetime.now()
    texts = [_intent_text(_get_text_content(m)) for m in messages
             if m.get("role") == "user"][-3:]
    speaker = (user_name or "Alex").strip() or "Alex"
    # A request that names a time needs no calendar read.
    if not texts or names_reminder_time(texts[-1]):
        return None
    if _tool_pipeline._reminder_ask(texts[-1]) == ("", ""):
        return None
    pick = reminder_pick(texts, now, _reminder_occurrences(now), speaker)
    if pick is None:
        return None
    head = conversation_messages[0] if conversation_messages else None
    if (head and head.get("role") == "system"
            and isinstance(head.get("content"), str)):
        conversation_messages[0] = {**head, "content": _insert_before_tail_notes(
            head["content"], reminder_note(pick, now, speaker))}
        _LM_TURN.system = conversation_messages[0]["content"]
    print(f"   [REMINDER] no time given — picked {pick.at:%a %H:%M}"
          + (f", ahead of {pick.event}" if pick.event else ""))
    return pick


def process_with_tools(messages: List[Dict], *args, **kwargs) -> Dict:
    """One chat turn with tool support; see _process_with_tools_turn.

    The turn's robot and library picks are kept on this thread for exactly
    the turn (_CHAT_TURN), then put back as they were, so they neither leak
    into another request on a pooled Waitress thread nor end a turn that
    called this one."""
    saved = dict(vars(_CHAT_TURN))
    try:
        return _process_with_tools_turn(messages, *args, **kwargs)
    finally:
        vars(_CHAT_TURN).clear()
        vars(_CHAT_TURN).update(saved)


def _process_with_tools_turn(messages: List[Dict], _pre_selection=None, user_name: str = "Alex", voice: bool = False, robot: str = "blue", language: str = "", focus: Optional[Dict] = None, system_addendum: str = "", on_token=None, heard: bool = False, decide_thinking: bool = False, length_follows_turn: bool = False) -> Dict:
    """Process conversation with tool support. `robot` selects which persona is
    speaking (Blue by default; "hexia" for her chat page). `focus` carries the
    chat Context panel's library picks ({"docs": [...], "folders": [...]}),
    scoping Blue's document awareness and searches for this turn.

    `decide_thinking` (the chat page) decides per turn whether the model
    thinks first (blue/server/thinking.py). Without it nothing is sent and
    the model keeps its own default — Panel calls this too, and is a
    separate change.

    `length_follows_turn` (the chat page) caps the visible reply to a short
    message that asks for nothing long (blue/server/reply_budget.py). Panel
    has its own length contract and does not pass it."""
    global _ACTIVE_CHAT_ROBOT, _ACTIVE_FOCUS_DOCS, _ACTIVE_FOCUS_FOLDERS
    # The turn's robot and library picks, up front — build_dynamic_system_message
    # and search_documents_rag both read them — set every turn, for this
    # thread (_active_chat_robot / _active_focus). The module copies are for
    # readers outside any turn.
    _focus = focus if isinstance(focus, dict) else {}
    turn_robot = (robot or "blue").strip().lower()
    focus_docs = [str(x).strip() for x in (_focus.get("docs") or []) if str(x).strip()]
    focus_folders = [str(x).strip() for x in (_focus.get("folders") or []) if str(x).strip()]
    _CHAT_TURN.robot = turn_robot
    _CHAT_TURN.focus_docs = focus_docs
    _CHAT_TURN.focus_folders = focus_folders
    # Nothing shown yet in THIS turn, whatever another window's turn has
    # put in the module copies (_turn_vision).
    _CHAT_TURN._last_vision_image_paths = []
    _CHAT_TURN._last_vision_recognition = {"observer": turn_robot, "matches": []}
    _ACTIVE_CHAT_ROBOT = turn_robot
    _ACTIVE_FOCUS_DOCS = list(focus_docs)
    _ACTIVE_FOCUS_FOLDERS = list(focus_folders)
    if focus_docs or focus_folders:
        log.info(f"[FOCUS] {len(focus_docs)} doc(s), "
                 f"{len(focus_folders)} folder(s) pinned for this turn")
    conversation_messages = messages.copy()

    conversation_messages = _chat_system_message(
        conversation_messages, robot=robot, user_name=user_name,
        voice=voice, language=language, system_addendum=system_addendum,
        heard=heard)


    last_user_message = messages[-1].get("content", "") if messages else ""
    _lm_turn_reset()
    # A guard's regeneration is asked under this same system message, STYLE
    # or SPOKEN REPLY last (turn_completion._regen_once).
    if (conversation_messages and conversation_messages[0].get("role") == "system"
            and isinstance(conversation_messages[0].get("content"), str)):
        _LM_TURN.system = conversation_messages[0]["content"]

    _self_reply, _identity_kind = _chat_self_context(
        conversation_messages, last_user_message, robot=robot,
        user_name=user_name)
    if _self_reply is not None:
        return _self_reply

    # Whether the model thinks first: decided again below once the selector
    # has named a forced tool, which settles it either way. The dated recall
    # turn_context pins into the turn is not something the user pasted.
    _turn_raw = re.sub(
        r'<dated_episode_recall\b[^>]*>.*?</dated_episode_recall>', ' ',
        _get_text_content(messages[-1]) if messages else "",
        flags=re.I | re.S).strip()
    _turn_words = _intent_text(_turn_raw)
    _turn_prev = next((_get_text_content(m) for m in reversed(messages[:-1])
                       if m.get("role") == "assistant"), "")
    # An attachment, or a paste the intent text dropped.
    _turn_attached = ("[attached document:" in _turn_raw.lower()
                      or len(_turn_raw) - len(_turn_words) > 500)
    _turn_kid = (user_name or "").strip() in _CHAT_ONLY_USERS
    # Never two questions in a row: when Blue's last reply ended on one, the
    # turn asks for an ending with no question beside his words, in one note
    # with the short-message note (reply_budget.turn_note). The chat page only
    # (Panel has its own contract), not the kids' page, and not inside a
    # French or Russian turn, as for the short-message note. Not after a
    # check-back ("I didn't catch that — did you mean …?"): that was no
    # question back, and his answer may come through garbled again. Not when
    # the turn's own request may end on a question (discussion questions, a
    # draft asking the dean…), and on a heard turn the note leaves room to
    # check a word (reply_budget.NO_QUESTION_NOTE_HEARD).
    _no_q_note = ""
    if (length_follows_turn and not _turn_kid
            and not _CHECKBACK_RE.search(_turn_prev[-200:])
            and not ((language and language != "en")
                     or _message_language(_turn_words) not in ("", "en"))):
        _no_q_note = _reply_budget.no_question_note(
            _turn_prev, _turn_words, heard=heard)
        if _no_q_note:
            print("   [QUESTION] the last reply ended on a question — "
                  "this one is asked to end without one")

    def _decide_thinking(forced_tool=None, greeting=False):
        if not decide_thinking:
            return None
        # Thinking switched off on the chat page's Speed panel: no turn
        # thinks, and the reply caps are settled as for one that doesn't.
        if _model_settings.thinking() == "off":
            return _thinking.THINK_OFF
        return _thinking.thinking_for_turn(
            _turn_words, voice=heard,
            kid=_turn_kid,
            is_greeting=greeting, identity_kind=_identity_kind,
            forced_tool=forced_tool,
            has_attachment=_turn_attached,
            prev_reply=_turn_prev)

    def _settle_reply_cap(thinking_now, forced_tool=None, offered=()):
        """(cap, note): the visible reply's cap for this turn, or None, and
        the note its kind of turn gets beside his words under it
        (reply_budget.short_turn_note: a greeting or news, an idea, a
        question), or "". The caller pins the note (_pin_short_turn_note) after
        the "more" cue has read the turn: that cue reads the user's words
        alone, and returns None for anything over 60 characters.

        No cap with a forced tool: its answer is the call, or what the tool
        brought back. Nor when a selector tie offers a tool that carries a
        whole body (`offered`): _lm_studio_payload would not apply it, and
        the log would claim a cap the call never had. Nor on the "more" cue
        ("can you continue?"), whatever asks_for_length makes of it."""
        cap = None
        if length_follows_turn and not forced_tool:
            _more = bool(_turn_prev.strip()) and _continuation_cue(_turn_words) == "more"
            cap = _reply_budget.reply_budget(
                _turn_words, voice=voice,
                has_attachment=(_turn_attached or _vision_queue.has_images()
                                or isinstance((messages[-1] if messages else {})
                                              .get("content"), list)),
                depth_cue=_more, prev_reply=_turn_prev, kid=_turn_kid)
            _long = sorted(set(offered or ()) & _LONG_ARGUMENT_TOOLS)
            if cap and _long:
                print(f"   [LENGTH] short message, but {', '.join(_long)} is offered "
                      f"— no reply cap")
                cap = None
        _LM_TURN.reply_cap = cap
        note = ""
        if cap:
            note = _reply_budget.short_turn_note(
                _turn_words, voice=voice, kid=_turn_kid, thinking=thinking_now)
            # An English note inside a French or Russian turn is English
            # beside the words he answers: the cap alone there.
            if note and ((language and language != "en")
                         or _message_language(_turn_words) not in ("", "en")):
                note = ""
            _kinds = {_reply_budget.SOCIAL_TURN_NOTE: "the news note",
                      _reply_budget.GREETING_TURN_NOTE: "the greeting note",
                      _reply_budget.ACK_TURN_NOTE: "the acknowledgement note",
                      _reply_budget.IDEA_TURN_NOTE: "the idea note",
                      _reply_budget.SHORT_TURN_NOTE: "the short-message note"}
            print(f"   [LENGTH] short message — reply capped at {cap} tokens"
                  + (f", with {_kinds.get(note, 'a note')}" if note else ""))
        return cap, note

    conversation_messages = _chat_purge_stale_camera(
        conversation_messages, last_user_message)

    max_iterations = _settings.MAX_ITERATIONS
    # When the hallucination detector fires it sets `pending_force_tool` to
    # the tool the model claimed it called. The next iteration must (a) use
    # that tool, and (b) NOT be silenced by the no-tools-after-iter-1 cap.
    # Without this carryover, the force_tool gets reset at the top of the
    # loop and the cap disables tools — leaving Blue saying "email sent"
    # with nothing actually sent.
    pending_force_tool: Optional[str] = None

    # ================================================================================
    # FAST PATH: Simple greetings and short conversational messages
    # Skip ALL pre-processing (compound detection, corrections, tool selection)
    # and go straight to LLM for a quick response
    # ================================================================================
    _greeting_patterns = ['hello', 'hi ', 'hi!', 'hey', 'good morning', 'good afternoon',
                          'good evening', 'how are you', "how's it going", "what's up",
                          'sup', 'greetings', 'nice to see you', 'good to see you',
                          'thank you', 'thanks', 'bye', 'goodbye', 'good night', 'goodnight']
    _msg_lower = last_user_message.lower().strip()
    _is_simple_greeting = (
        len(last_user_message.split()) <= 8 and
        any(_msg_lower.startswith(p) or _msg_lower == p.strip() for p in _greeting_patterns)
    )
    if _is_simple_greeting:
        print(f"   [FAST] Simple greeting detected - skipping tool selection")
        _thinking_now = _LM_TURN.thinking = _decide_thinking(greeting=True)
        _cap_now, _cap_note = _settle_reply_cap(_thinking_now)
        _note = _reply_budget.turn_note(_cap_note, _no_q_note)
        if _note:
            _pin_short_turn_note(conversation_messages, _note)
            _LM_TURN.reply_note = _note
        response = call_lm_studio(conversation_messages, include_tools=False, force_tool=None, iteration=1,
                                  thinking=_thinking_now, reply_cap=_cap_now)
        if response:
            # Every reply below is settled the same way: a tool call the
            # model wrote out as text is never the reply (tool_pipeline).
            return _tool_pipeline.settle_written_call(
                response, conversation_messages, tools_allowed=False,
                user_name=user_name, on_token=on_token, thinking=_thinking_now)
        return model_unavailable_reply(robot, user_name)

    # ================================================================================
    # v8 ENHANCEMENT: Check for compound requests and follow-up corrections
    # ================================================================================

    # Check for follow-up corrections ("no, make it blue")
    state = get_conversation_state()
    correction = detect_follow_up_correction(_intent_text(last_user_message), {
        'last_tool_used': state.last_tool_used,
        'last_tool_result': state.last_tool_result
    })
    if correction and correction['is_correction']:
        print(f"   [CORRECTION] Detected correction for {correction['correction_type']}: {correction['new_value']}")

    # IMPROVED INTENT DETECTION with specialized functions

    # ================================================================================
    # PRIORITY CHECK: Camera Capture (must take NEW photo every time)
    # ================================================================================
    # This check happens BEFORE tool selector to ensure "what do you see?"
    # ALWAYS triggers a new camera capture, not a cached response.
    # Snapshot-by-email is checked FIRST: "email me a photo of what you see"
    # contains the plain camera triggers too, and a bare capture_camera would
    # take the photo but never send it.
    _choice = _chat_choose_tool(
        conversation_messages, last_user_message, correction=correction,
        user_name=user_name, pre_selection=_pre_selection)
    if _choice.reply is not None:
        return _choice.reply
    _detect_msg = _choice.detect_msg
    improved_force_tool = _choice.force_tool
    improved_tool_args = _choice.tool_args
    is_greeting = _choice.is_greeting
    # A reminder asked for with no time: Python picks the time and the model
    # is told which (_pin_reminder_time).
    _reminder_pick = (
        _pin_reminder_time(conversation_messages, messages, user_name)
        if improved_force_tool == "create_reminder" else None)
    _thinking_now = _LM_TURN.thinking = _decide_thinking(
        forced_tool=improved_force_tool, greeting=is_greeting)
    _cap_now, _cap_note = _settle_reply_cap(
        _thinking_now, forced_tool=improved_force_tool,
        offered=getattr(_TURN_OFFER, "tools", ()))

    # ================================================================================
    # FAST EXECUTION: Execute tool directly, then ONE LLM call to format response.
    # Used for tools that need richer/contextual responses (weather, email, search).
    # ================================================================================
    _DIRECT_EXEC_TOOLS = {
        'get_weather', 'capture_camera', 'email_snapshot', 'web_search',
        'read_gmail', 'search_documents', 'browse_website',
        'search_scholar', 'get_paper', 'read_paper',
    }
    # The fast path now lives in blue/server/tool_pipeline.py. It returns a
    # finished response, or None to fall through to the loop below.
    _direct, pending_force_tool = _tool_pipeline.direct_execute(
        _DIRECT_EXEC_TOOLS, conversation_messages, improved_force_tool,
        improved_tool_args, last_user_message, robot,
        thinking=_thinking_now, spoken=voice,
    )
    if _direct is not None:
        return _tool_pipeline.settle_written_call(
            _direct, conversation_messages, tools_allowed=True,
            user_name=user_name, on_token=on_token, thinking=_thinking_now)


    # "Tell me more": ALSO pin the continue-don't-restart instruction right
    # beside the live turn. The same note exists inside the big system
    # message, but a small local model weighs nearby text far more — the
    # classroom intro re-greeted with the upstream note in place (2026-07-10).
    # The note rides INSIDE the final user message: the model's chat template
    # hard-rejects the whole request ("System message must be at the
    # beginning" → LM Studio 400 → "I'm having trouble connecting") if a
    # system message follows the conversation.
    try:
        _cue_lu, _cue_pa = _last_exchange(conversation_messages)
        _cue_kind = _continuation_cue(_cue_lu) if (_cue_pa or "").strip() else None
        if _cue_kind == 'more':
            # More of the last answer is not a short message's reply.
            if _cap_now:
                print("   [LENGTH] 'more' cue — reply cap lifted")
            _cap_now, _cap_note = None, ""
            _LM_TURN.reply_cap = None
            for _cue_i in range(len(conversation_messages) - 1, -1, -1):
                _cue_m = conversation_messages[_cue_i]
                if _cue_m.get("role") == "user" and isinstance(_cue_m.get("content"), str):
                    print("   [CUE] 'more' continuation cue — note pinned inside the live turn")
                    conversation_messages[_cue_i] = {
                        "role": "user",
                        "content": (
                            "[This asks for MORE on the subject named below. "
                            "Continue your previous reply with NEW material on "
                            "that subject. Do not greet again, do not "
                            "re-introduce yourself, and do not repeat or "
                            "rephrase any sentence you already said.]\n"
                            + _cue_m["content"]
                        ),
                    }
                    break
    except Exception as _cue_e:
        log.warning(f"[CUE] pin failed: {_cue_e}")

    # The short-message note goes in after the cue has read the user's words,
    # with the no-question note when it applies (a "more" cue keeps that one).
    # A forced tool that writes the text (an email, a document) is its own
    # request: no note against ending on a question.
    if _no_q_note and improved_force_tool in _LONG_ARGUMENT_TOOLS:
        _no_q_note = ""
    _note = _reply_budget.turn_note(_cap_note, _no_q_note)
    if _note:
        _pin_short_turn_note(conversation_messages, _note)
        _LM_TURN.reply_note = _note

    # The tool loop now lives in blue/server/tool_pipeline.py.
    _looped = _tool_pipeline.run_tool_loop(
        _detect_msg, _identity_kind, conversation_messages, improved_force_tool,
        improved_tool_args, is_greeting, last_user_message, max_iterations,
        on_token, user_name, pending_force_tool, thinking=_thinking_now,
        reply_cap=_cap_now, spoken=voice, reminder_pick=_reminder_pick,
    )
    if _looped is not None:
        # A question about Blue himself is answered without tools.
        return _tool_pipeline.settle_written_call(
            _looped, conversation_messages,
            tools_allowed=not (_identity_kind and not improved_force_tool),
            user_name=user_name, on_token=on_token, thinking=_thinking_now)

    # If we exit the loop without returning, something went wrong
    return {"choices": [{"message": {"role": "assistant", "content": "I couldn't complete your request."}}]}


# ===== WEB INTERFACE FOR DOCUMENT MANAGEMENT =====


def _library_view_context(current_folder: str, message=None, message_type=None) -> dict:
    """Assemble everything the document-manager template needs for one folder
    view: the folder tree, breadcrumb, immediate subfolders, and the documents
    that live in the current folder."""
    current_folder = _safe_rel_folder(current_folder)

    index = load_document_index()
    all_docs = [d for d in index.get('documents', []) if not d.get('camera_capture', False)]

    # Total size first — before we replace any size with a formatted string.
    total_size_bytes = sum((d.get('size', 0) or 0) for d in all_docs)
    total_size = f"{total_size_bytes / 1024 / 1024:.1f} MB" if total_size_bytes > 0 else "0 MB"

    # Documents in THIS folder only (format sizes for display).
    documents = [d for d in all_docs if _safe_rel_folder(d.get('folder', '')) == current_folder]
    for doc in documents:
        size_bytes = doc.get('size', 0) or 0
        if isinstance(size_bytes, (int, float)):
            doc['size'] = (f"{size_bytes / 1024 / 1024:.1f} MB" if size_bytes > 1024 * 1024
                           else f"{size_bytes / 1024:.1f} KB")

    all_folders = list_library_folders()
    folder_tree = [
        {'path': f, 'name': f.split('/')[-1], 'depth': f.count('/')}
        for f in all_folders
    ]
    subfolders = [
        {'path': (f"{current_folder}/{name}" if current_folder else name), 'name': name}
        for name in list_subfolders(current_folder)
    ]

    # Breadcrumb segments with cumulative paths.
    breadcrumb, acc = [], []
    if current_folder:
        for seg in current_folder.split('/'):
            acc.append(seg)
            breadcrumb.append({'name': seg, 'path': '/'.join(acc)})

    return dict(
        documents=documents,
        document_count=len(all_docs),
        folder_count=len(all_folders),
        total_size=total_size,
        current_folder=current_folder,
        folder_tree=folder_tree,
        subfolders=subfolders,
        breadcrumb=breadcrumb,
        message=message,
        message_type=message_type,
    )


# ===== Document library GUI ===== (routes live in blue/server/routes/documents.py)

from blue.server.routes import documents as _documents_routes
_documents_routes.register(app)




@app.route('/place', methods=['GET', 'POST'])
def place_endpoint():
    """Read or set 'where we are' — the manual location override that feeds
    Blue's <location> awareness. Home by default; POST {"current": "the
    cottage"} to override, or {"current": null/""} to go back home. The panel
    may also set the home label / city via {"home": ..., "city": ...}.
    """
    from datetime import datetime
    place = _load_place()
    if request.method == 'POST':
        data = request.get_json(silent=True) or {}
        if 'current' in data:
            cur = data.get('current')
            cur = cur.strip() if isinstance(cur, str) else ""
            place['current'] = cur or None
            place['current_set_at'] = datetime.now().isoformat() if cur else None
        if isinstance(data.get('home'), str) and data['home'].strip():
            place['home'] = data['home'].strip()
        if isinstance(data.get('city'), str):
            place['city'] = data['city'].strip()
        _save_place(place)
    return jsonify({
        "home": place.get("home") or "home",
        "city": place.get("city") or "",
        "current": _place_current_fresh(place),   # None once the override lapses
    })


# /api/library/list lives in blue/server/routes/documents.py (register above)




from blue.server.pages.perspective import PERSPECTIVE_HTML


@app.route('/perspective', methods=['GET', 'POST'])
def perspective_profile_page():
    """Read / edit / regenerate the distilled worldview profile."""
    message = None
    message_type = None

    if request.method == 'POST':
        action = request.form.get('action', 'save')
        if action == 'regenerate':
            try:
                folders = _owner_publication_folders()
                if not folders:
                    message = (f"I couldn't find your publications folder. Create a folder named "
                               f"'{BLUE_OWNER_NAME}' (or 'Publications') and put your writing in it.")
                    message_type = "error"
                else:
                    obj = build_perspective_profile(force=True)
                    if obj.get('profile'):
                        message = f"Rebuilt your profile from {len(obj.get('source_docs', []))} document(s)."
                        message_type = "success"
                    else:
                        message = ("Couldn't build a profile — is the local model running, and are there "
                                   "readable documents in your publications folder?")
                        message_type = "error"
            except Exception as e:
                message, message_type = f"Error regenerating: {e}", "error"
        else:  # save
            save_perspective_profile_text(request.form.get('profile', ''))
            message, message_type = "Saved. Blue will use your edited profile from now on.", "success"

    cached = _load_cached_profile()
    has_profile = bool(cached.get('profile'))
    user_edited = bool(cached.get('user_edited'))
    return render_template_string(
        PERSPECTIVE_HTML,
        owner_name=BLUE_OWNER_NAME,
        profile=cached.get('profile', ''),
        has_profile=has_profile,
        user_edited=user_edited,
        source_docs=cached.get('source_docs', []),
        stamp=cached.get('edited_at') if user_edited else cached.get('generated_at', '—'),
        message=message,
        message_type=message_type,
    )


from blue.server.pages.perspective import ROBOT_PROFILE_HTML


def _perspective_path(robot_key: str) -> str:
    """A robot's self-profile page, by the name it goes by in a URL."""
    return "/perspective/" + ROBOTS[robot_key].get("public_id", robot_key)


@app.route('/perspective/blue', methods=['GET', 'POST'], defaults={'robot': 'blue'})
@app.route('/perspective/<robot>', methods=['GET', 'POST'])
def blue_perspective_page(robot='blue'):
    """Read / edit / evolve a robot's own perspective profile.

    Blue's alone until 2026-11-16 (the endpoint keeps his name). Hexia and
    Casper each have a profile that their turns read; nothing let Alex see
    or edit one."""
    key = _robot_id(robot)
    if key not in ROBOTS:
        return "No such robot.", 404
    cfg = ROBOTS[key]
    name = cfg["name"]
    message = None
    message_type = None

    if request.method == 'POST':
        action = request.form.get('action', 'save')
        if action == 'evolve':
            try:
                obj = evolve_self_profile(key)
                if obj.get('profile'):
                    message = f"{name}'s perspective evolved (evolution #{obj.get('evolution_count', '?')})."
                    message_type = "success"
                else:
                    message = ("Couldn't evolve right now — is the local model running? "
                               f"{name}'s current perspective is unchanged.")
                    message_type = "error"
            except Exception as e:
                message, message_type = f"Error evolving: {e}", "error"
        else:  # save
            save_self_profile_text(key, request.form.get('profile', ''))
            message, message_type = f"Saved. {name} will speak from this from now on.", "success"

    # Ensure there's at least a seeded profile to show (cheap, no LLM).
    get_self_profile(key)
    obj = _load_profile(key)
    user_edited = bool(obj.get('user_edited'))
    return render_template_string(
        ROBOT_PROFILE_HTML,
        robot=key, name=name,
        subj=cfg["pronoun_subj"], poss=cfg["pronoun_poss"], refl=cfg["pronoun_refl"],
        action=_perspective_path(key),
        others=[{"name": other["name"], "path": _perspective_path(other_key)}
                for other_key, other in ROBOTS.items() if other_key != key],
        profile=obj.get('profile', ''),
        user_edited=user_edited,
        evolution_count=obj.get('evolution_count', 0),
        stamp=(obj.get('edited_at') if user_edited else (obj.get('evolved_at') or obj.get('generated_at', '—'))),
        message=message,
        message_type=message_type,
    )


# ===== Text chat GUI =====

from blue.server.pages.chat import CHAT_HTML


# ===== Speech-to-text (server side) =====
# iOS Safari won't reliably expose the in-browser Web Speech API, so the iPad
# records audio (getUserMedia/MediaRecorder over HTTPS) and posts it here; we
# transcribe locally with faster-whisper. CPU int8 is plenty for short clips.
# Override the model with BLUE_WHISPER_MODEL (e.g. "small.en" for more accuracy).
import threading as _threading_stt
_WHISPER_MODEL = None
_WHISPER_LOCK = _threading_stt.Lock()

# The household's languages — the only ones Blue ever needs to hear or speak.
# Used to validate the chat page's explicit language setting AND to constrain
# Whisper's auto-detect: on short clips it routinely mistakes Danish for
# Norwegian or Russian for Ukrainian, then transcribes into the wrong language.
_BLUE_LANGS = {"en": "English", "fr": "French", "ru": "Russian",
               "el": "Greek", "da": "Danish"}


_ATTACH_CAP = 8000


def _cap_attachment_text(text: str, name: str, cap: int = _ATTACH_CAP) -> str:
    """At most `cap` characters of an attached document, marked when cut.

    When the cut would lose a class schedule, keep the head and the schedule
    instead of the head alone."""
    n = len(text)
    if n <= cap:
        return text
    sched = text.lower().find("class schedule")
    if sched > cap // 2:
        head = cap // 3
        kept = (text[:head] + "\n[... part of the document omitted ...]\n"
                + text[sched:sched + (cap - head)])
    else:
        kept = text[:cap]
    return (kept + f"\n[TRUNCATED: only part of {name} ({len(kept):,} of {n:,} "
            "characters) is included here; the rest was NOT given to you. Do not "
            "treat this as the whole document or fill in what is missing.]")


def _message_language(text: str) -> str:
    """The language of a message when it is unmistakable, else ''.

    Used only on Auto: a Cyrillic or Greek majority, or plain English /
    French / Danish function words. Unsure means no note at all."""
    t = _intent_text(text or "")
    letters = [c for c in t if c.isalpha()]
    if not letters:
        return ""
    if sum('\u0400' <= c <= '\u04ff' for c in letters) * 2 >= len(letters):
        return "ru"
    if sum('\u0370' <= c <= '\u03ff' for c in letters) * 2 >= len(letters):
        return "el"
    low = t.lower()
    # "reply in French", "translate this": the user is choosing, not writing.
    if re.search(r"\b(?:in|into|to)\s+(?:english|french|russian|greek|danish)\b|\btranslat", low):
        return ""
    # Danish and French first, on words English does not share ("comment",
    # "ok", "is" and "no" decided nothing).
    if re.search(r"\b(?:hej|tak|jeg|hvordan|godmorgen|hvad|nej|ikke|det|er)\b", low):
        return "da"
    if re.search(r"\b(?:bonjour|merci|oui|vous|est-ce|pourquoi|c['\u2019]est|ça|je suis)\b", low):
        return "fr"
    if re.search(r"\b(?:hi|hey|hello|you|are|the|what|how|thanks|thank|please|can|i'm|"
                 r"it's|yes|why|where|when)\b", low):
        return "en"
    return ""


def _get_whisper():
    global _WHISPER_MODEL
    if _WHISPER_MODEL is None:
        with _WHISPER_LOCK:
            if _WHISPER_MODEL is None:
                from faster_whisper import WhisperModel
                # Multilingual model (NOT a .en model) so Blue understands
                # English, French, Russian, Greek and Danish. "base" is the speed
                # sweet spot on CPU: ~0.6s/clip vs ~1.9s for "small", with English
                # still perfect and multilingual solid. Override BLUE_WHISPER_MODEL:
                # "small"/"medium" = more accurate/slower, "tiny" = fastest/least.
                name = (os.environ.get("BLUE_WHISPER_MODEL") or "base").strip()
                print(f"   [STT] Loading Whisper model '{name}' (first use)...")
                _WHISPER_MODEL = WhisperModel(name, device="cpu", compute_type="int8")
                print("   [STT] Whisper model ready.")
    return _WHISPER_MODEL


@app.route('/stt/warmup', methods=['GET', 'POST'])
def stt_warmup():
    """Load the model in the background so the first real transcription isn't
    slow. Fire-and-forget — returns immediately."""
    def _warm():
        try:
            _get_whisper()
        except Exception as e:
            log.warning(f"[STT] warmup failed: {e}")
    _threading_stt.Thread(target=_warm, daemon=True).start()
    return jsonify({"ok": True})


@app.route('/stt', methods=['POST'])
def stt():
    """Transcribe an uploaded audio clip to text."""
    import tempfile
    f = request.files.get('audio')
    if not f or not f.filename:
        return jsonify({"error": "no audio"}), 400
    ext = os.path.splitext(f.filename)[1] or ".m4a"
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=ext)
    tmp_path = tmp.name
    tmp.close()
    # Hands-free wake mode sends wake=1 so we bias Whisper toward the name
    # "Blue" — it otherwise transcribes the short leading word as "Blew/Blu/Boo"
    # and the wake match fails. hotwords nudges without forcing it into output.
    wake = (request.form.get('wake') or '') in ('1', 'true', 'yes')
    wake_names = {
        str(cfg.get("name") or key).casefold(): str(cfg.get("name") or key)
        for key, cfg in ROBOTS.items()
    }
    wake_name_req = (request.form.get('wake_name') or 'Blue').strip().casefold()
    wake_name = wake_names.get(wake_name_req, "Blue")
    # hint=stop is sent by barge-in while Blue is talking — bias toward interrupt
    # words, NOT "Blue" (the old bug primed Whisper against hearing "stop").
    hint = (request.form.get('hint') or '').strip().lower()
    # Explicit language from the chat page's language picker. Forcing it skips
    # Whisper's per-clip detection entirely — the single biggest reliability
    # win for short multilingual utterances (detection is what gets confused,
    # not transcription).
    lang_req = (request.form.get('language') or '').strip().lower()
    if lang_req not in _BLUE_LANGS:
        lang_req = ""
    try:
        f.save(tmp_path)
        model = _get_whisper()
        # beam_size=1 (greedy) and no cross-clip conditioning: both fastest and
        # best for short, independent voice commands.
        kwargs = {"beam_size": 1, "condition_on_previous_text": False}
        if hint == 'stop':
            kwargs["hotwords"] = "stop. stop. stop!"   # bias hard toward just "stop"
            kwargs["language"] = "en"   # sub-second clip: auto-detect is slow and flaky
        else:
            if wake:
                kwargs["hotwords"] = wake_name
            if lang_req:
                kwargs["language"] = lang_req
        segments, info = model.transcribe(tmp_path, **kwargs)
        text = " ".join(seg.text for seg in segments).strip()
        lang = getattr(info, "language", "") or ""
        # Auto mode, constrained: when Whisper detects a language outside the
        # household's five, it's almost always a near-miss on a short clip —
        # re-run forced to the most probable HOUSEHOLD language instead of
        # transcribing into the wrong one. Costs one extra pass, only on a miss.
        if "language" not in kwargs and lang and lang not in _BLUE_LANGS:
            probs = getattr(info, "all_language_probs", None) or []
            fam = [(code, p) for code, p in probs if code in _BLUE_LANGS]
            if fam:
                best = max(fam, key=lambda cp: cp[1])[0]
                print(f"   [STT] heard '{lang}' (not a household language) -> retrying as '{best}'")
                kwargs["language"] = best
                segments, info = model.transcribe(tmp_path, **kwargs)
                text = " ".join(seg.text for seg in segments).strip()
                lang = best
        print(f"   [STT] ({lang}{',wake' if wake else ''}{',set' if lang_req else ''}) {os.path.getsize(tmp_path)} bytes -> {text[:120]!r}")
        return jsonify({"text": text, "language": lang})
    except Exception as e:
        log.error(f"[STT] transcription failed: {e}")
        return jsonify({"error": "transcription failed"}), 500
    finally:
        try:
            os.remove(tmp_path)
        except Exception:
            _swallowed()


@app.route('/camera/stream')
def camera_stream():
    """MJPEG live view of the robot camera — the chat page's 'see through my
    eyes' preview. Holding this open keeps the camera hub alive; it releases
    itself shortly after the last viewer disconnects."""
    if not _cam_hub_start():
        return jsonify({"error": "camera unavailable"}), 503
    import time as _t

    def gen():
        while True:
            with _CAM_HUB["lock"]:
                _CAM_HUB["last_pull"] = _t.time()
                jpeg = _CAM_HUB["jpeg"]
                alive = _CAM_HUB["cap"] is not None
            if not alive:
                break
            if jpeg:
                yield (b'--frame\r\nContent-Type: image/jpeg\r\n\r\n' + jpeg + b'\r\n')
            _t.sleep(0.12)

    return Response(gen(), mimetype='multipart/x-mixed-replace; boundary=frame',
                    headers={"Cache-Control": "no-store"})


@app.route('/camera/ptz', methods=['POST'])
def camera_ptz():
    """Steer the live preview CAMERA itself — not the robot's head. The BRIO
    pans/tilts by shifting its zoom window inside the sensor, so panning only
    shows an effect while zoomed in; a pan request at 1x zooms to 2x first.
    Empirical BRIO mapping (verified by template-matching captures): pan + =
    window right, tilt + = window up, range -10..10 spans the sensor.
    The head still turns via chat ("look left") — just not from this pad."""
    import cv2
    d = request.get_json(silent=True) or {}
    look = (d.get('look') or '').strip().lower()
    if not _cam_hub_start():
        return jsonify({"ok": False, "error": "camera unavailable"})
    out = {"ok": True}
    with _CAM_HUB["lock"]:
        cap = _CAM_HUB["cap"]
        if cap is None:
            return jsonify({"ok": False, "error": "camera unavailable"})
        if d.get('zoom') is not None:
            try:
                want = max(1.0, min(4.0, float(d['zoom'])))
            except (TypeError, ValueError):
                want = 1.0
            _CAM_HUB["zoom"] = _set_camera_hardware_zoom(cap, want)
            if want <= 1.01:
                # Fully zoomed out: a leftover window offset just crops oddly.
                try:
                    cap.set(cv2.CAP_PROP_PAN, 0)
                    cap.set(cv2.CAP_PROP_TILT, 0)
                except Exception:
                    _swallowed()
        if look:
            if look != 'center' and _CAM_HUB["zoom"] <= 1.01:
                _CAM_HUB["zoom"] = _set_camera_hardware_zoom(cap, 2.0)
            step = 2.0
            try:
                if look == 'center':
                    cap.set(cv2.CAP_PROP_PAN, 0)
                    cap.set(cv2.CAP_PROP_TILT, 0)
                elif look in ('left', 'right'):
                    cur = cap.get(cv2.CAP_PROP_PAN)
                    cap.set(cv2.CAP_PROP_PAN,
                            max(-10.0, min(10.0, cur + (step if look == 'right' else -step))))
                elif look in ('up', 'down'):
                    cur = cap.get(cv2.CAP_PROP_TILT)
                    cap.set(cv2.CAP_PROP_TILT,
                            max(-10.0, min(10.0, cur + (step if look == 'up' else -step))))
            except Exception:
                _swallowed()
        try:
            out["pan"] = cap.get(cv2.CAP_PROP_PAN)
            out["tilt"] = cap.get(cv2.CAP_PROP_TILT)
        except Exception:
            _swallowed()
        out["zoom"] = _CAM_HUB["zoom"]
    return jsonify(out)


def _render_chat_page(robot="blue"):
    """Serve a robot's text chat GUI (Blue /chat, Hexia /hexia, Casper /casper). The same
    CHAT_HTML template is parametrised per robot: name, accent, voice and which
    head its lip-sync drives."""
    robot = _robot_id(robot)
    cfg = _robot_cfg(robot)
    # No-cache headers: iOS Safari was serving a stale cached copy of this page,
    # so new client fixes never reached the iPad. Force a fresh fetch each time.
    kid = False
    try:
        kid = _identify_user_from_request() in _CHAT_ONLY_USERS
    except Exception:
        _swallowed()
    try:
        hf_sens = float(blue_head.get_head(robot).get_calibration().get("hf_sensitivity", 5))
    except Exception:
        hf_sens = 5.0
    robot_js = {
        "id": robot,
        "name": cfg["name"],
        "head": cfg["head"],
        "headDriver": blue_head.get_head(robot).driver,
        "accent": cfg["accent"],
        "voicePitch": cfg.get("voice_pitch", 1.0),
        "voiceRate": cfg.get("voice_rate", 1.0),
        "preferFemale": bool(cfg.get("voice_prefer_female", False)),
    }
    html = render_template_string(
        CHAT_HTML, kid=kid, hf_sens=hf_sens,
        robot_name=cfg["name"], robot_json=json.dumps(robot_js),
        secure_url_json=json.dumps(_household.get("secure_url")),
        continuity_href=(
            f"/continuity/{cfg.get('public_id', robot)}"
            if robot in _continuity_routes.ROBOTS else ""
        ),
    )
    return Response(html, headers={
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    })


@app.route('/chat', methods=['GET'])
def chat_page():
    """Serve Blue's text chat GUI."""
    return _render_chat_page("blue")


@app.route('/hexia', methods=['GET'])
def hexia_chat_page():
    """Serve Hexia's text chat GUI — her own persona, voice and head."""
    return _render_chat_page("hexia")


@app.route('/casper', methods=['GET'])
@app.route('/pico', methods=['GET'])
def casper_chat_page():
    """Serve Casper's text chat GUI — his own persona, voice and Picoh head."""
    return _render_chat_page("pico")


# ============================ Phase 3: the duet ============================
# Blue and Hexia hold a short conversation, taking turns. The browser drives it
# turn-by-turn: it asks /duet/turn for the next line, then speaks it in that
# robot's voice while driving that robot's head lip-sync, then alternates.



def _duet_robots_js():
    out = {}
    for rid in ("blue", "hexia"):
        c = _robot_cfg(rid)
        out[rid] = {
            "id": rid, "name": c["name"], "head": c["head"], "accent": c["accent"],
            "voicePitch": c.get("voice_pitch", 1.0), "voiceRate": c.get("voice_rate", 1.0),
            "preferFemale": bool(c.get("voice_prefer_female", False)),
        }
    return json.dumps(out)


def _duet_documents():
    """Library documents (filename + folder) for the duet source picker —
    excludes camera captures; de-duplicated by filename, sorted by folder/name."""
    out, seen = [], set()
    try:
        for d in load_document_index().get('documents', []):
            if d.get('doc_type') == 'camera' or str(d.get('filename', '')).startswith('camera_'):
                continue
            fn = (d.get('filename') or '').strip()
            if not fn or fn in seen:
                continue
            seen.add(fn)
            out.append({"filename": fn, "folder": _safe_rel_folder(d.get('folder', '')) or ""})
    except Exception:
        _swallowed()
    out.sort(key=lambda x: (x["folder"].lower(), x["filename"].lower()))
    return out


# --- Link grounding: paste a URL (a web article or a YouTube video) and the
# duet discusses what it actually says. Fetched ONCE and cached; each turn gets
# the lede plus the slice most relevant to what was just said, so long pages
# stay usable in a tight prompt.

_DUET_URL_CACHE: Dict[str, dict] = {}
_DUET_URL_TTL = 3600           # re-fetch after an hour; stable within one duet
_DUET_URL_MAX_TEXT = 20000     # keep at most this much article/transcript text

_YT_ID_RE = re.compile(
    r'(?:youtube\.com/(?:watch\?(?:[^#\s]*&)?v=|shorts/|embed/|live/)|youtu\.be/)'
    r'([A-Za-z0-9_-]{11})')


def _youtube_title(video_id: str):
    """Video title + channel via YouTube's keyless oEmbed endpoint."""
    from urllib.parse import quote_plus
    try:
        _, content = _safe_fetch_url(
            "https://www.youtube.com/oembed?format=json&url="
            + quote_plus(f"https://www.youtube.com/watch?v={video_id}"), timeout=8)
        j = json.loads(content.decode('utf-8', errors='ignore'))
        t = (j.get('title') or '').strip()
        a = (j.get('author_name') or '').strip()
        return f"{t} — {a}" if t and a else (t or None)
    except Exception:
        return None


def _fetch_youtube_transcript(video_id: str):
    """(text, error) — captions via youtube-transcript-api, tolerating both its
    1.x instance API and the old 0.6 classmethods."""
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return None, "youtube-transcript-api is not installed (pip install youtube-transcript-api)"

    def _join(snippets):
        parts = []
        for s in snippets:
            t = getattr(s, 'text', None)
            if t is None and isinstance(s, dict):
                t = s.get('text')
            if t:
                parts.append(t)
        return re.sub(r'\s+', ' ', ' '.join(parts)).strip()

    langs = ['en', 'en-US', 'en-GB']
    try:
        try:
            snippets = YouTubeTranscriptApi().fetch(video_id, languages=langs)
        except AttributeError:
            snippets = YouTubeTranscriptApi.get_transcript(video_id, languages=langs)
        txt = _join(snippets)
        return (txt, None) if txt else (None, "the video's transcript is empty")
    except Exception as e:
        # No English captions — take whatever language the video does have.
        try:
            try:
                listing = YouTubeTranscriptApi().list(video_id)
            except AttributeError:
                listing = YouTubeTranscriptApi.list_transcripts(video_id)
            txt = _join(next(iter(listing)).fetch())
            if txt:
                return txt, None
        except Exception:
            _swallowed()
        return None, f"no transcript/captions available ({e.__class__.__name__})"


def _extract_article_text(html_raw: str):
    """(title, text) — the main readable text of a page. Prefers <article>/<main>
    paragraphs via bs4 (skips nav/menu cruft); falls back to the plain stripper."""
    try:
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(html_raw, 'html.parser')
        title = (soup.title.string or '').strip() if (soup.title and soup.title.string) else None
        for tag in soup(['script', 'style', 'noscript', 'nav', 'header', 'footer',
                         'aside', 'form', 'iframe', 'svg', 'button', 'figure']):
            tag.decompose()
        root = soup.find('article') or soup.find('main') or soup.body or soup
        paras = [p.get_text(' ', strip=True) for p in root.find_all(['p', 'h1', 'h2', 'h3'])]
        text = '\n'.join(p for p in paras if len(p) > 30)
        if len(text) < 400:            # paragraph-poor page: fall back to all of its text
            text = root.get_text(' ', strip=True)
        return title, re.sub(r'[ \t]+', ' ', text).strip()
    except Exception:
        return None, _clean_html_to_text(html_raw, max_chars=_DUET_URL_MAX_TEXT)


def _duet_url_content(url: str):
    """What the pasted link says: YouTube → transcript, anything else → article
    text. Cached so per-turn calls don't refetch (failures retry after 2 min).
    Returns {'kind','title','text','error'}; empty text ⇒ unusable, see error."""
    import time as _t
    u = (url or '').strip()
    if not u:
        return None
    hit = _DUET_URL_CACHE.get(u)
    if hit and _t.time() - hit['at'] < (_DUET_URL_TTL if hit.get('text') else 120):
        return hit
    info = {'kind': 'article', 'title': None, 'text': '', 'error': None, 'at': _t.time()}
    try:
        m = _YT_ID_RE.search(u)
        if m:
            info['kind'] = 'video'
            info['title'] = _youtube_title(m.group(1))
            txt, err = _fetch_youtube_transcript(m.group(1))
            info['text'], info['error'] = (txt or '')[:_DUET_URL_MAX_TEXT], err
        else:
            ctype, content = _safe_fetch_url(u)
            raw = content.decode('utf-8', errors='ignore')
            if 'html' in (ctype or '').lower() or raw.lstrip()[:1] == '<':
                info['title'], text = _extract_article_text(raw)
                info['text'] = text[:_DUET_URL_MAX_TEXT]
            else:
                info['text'] = raw[:_DUET_URL_MAX_TEXT]     # plain text page / feed
        if not info['error'] and len(info['text']) < 200:
            info['text'] = ''
            info['error'] = "couldn't extract readable text from that page"
    except Exception as e:
        info['error'] = f"couldn't fetch the link ({e.__class__.__name__}: {e})"
    if len(_DUET_URL_CACHE) >= 8:
        _DUET_URL_CACHE.clear()
    _DUET_URL_CACHE[u] = info
    return info


def _duet_url_excerpt(text: str, query: str, turn: int = 0, lede: int = 2000, win: int = 1400) -> str:
    """A windowed slice of the article/transcript so a long page never gets
    stuffed whole into the prompt. The OPENING turn gets the lede (intro) plus
    the slice most relevant so far; LATER turns ROTATE a reading window forward
    through the rest of the document (advancing with the turn number, looping at
    the end), so each turn surfaces fresh material instead of re-dumping the same
    intro — which is what keeps a long link/research duet from circling."""
    text = (text or '').strip()
    if len(text) <= lede + win + 300:
        return text
    head, rest = text[:lede], text[lede:]
    if turn and int(turn) > 0 and len(rest) > win:
        pages = max(1, (len(rest) + win - 1) // win)
        off = ((int(turn) - 1) % pages) * win
        seg = rest[off:off + win].strip()
        return "[…] " + seg + (" …" if off + win < len(rest) else "")
    words = {w.lower() for w in re.findall(r'[A-Za-zÀ-ɏ]{4,}', query or '')}
    best_off, best_score = -1, 1       # need ≥2 keyword hits to add a slice
    step = max(200, win // 2)
    for off in range(0, len(rest) - win + 1, step):
        seg = rest[off:off + win].lower()
        score = sum(seg.count(w) for w in words)
        if score > best_score:
            best_score, best_off = score, off
    if best_off < 0:
        return head + " …"
    return head + "\n[…]\n" + rest[best_off:best_off + win] + (" …" if best_off + win < len(rest) else "")


# --- Web research grounding: tick "research the web" (duet) or the magnifier
# toggle (chat) and the robots actually search the internet for the subject —
# every hit's title+snippet plus the readable text of the best pages, via the
# same fetcher/cache as link grounding. Cached per query, so one duet does ONE
# round of searching; each turn then gets the slice most relevant to what was
# just said, exactly like a pasted link.

_DUET_RESEARCH_CACHE: Dict[str, dict] = {}
_DUET_RESEARCH_TTL = 1800        # a duet on the same subject re-searches after 30 min
_DUET_RESEARCH_MAX_TEXT = 12000  # digest cap; per-turn windowing keeps prompts tight


def _duet_research_query(topic: str, url_info, roles) -> str:
    """What to actually type into the search box: the topic, else the pasted
    link's title (find context AROUND an article), else the assigned roles."""
    if (topic or '').strip():
        return topic.strip()
    t = ((url_info or {}).get('title') or '').strip()
    if t:
        return t
    if isinstance(roles, dict):
        r = " ".join((v or '').strip() for v in roles.values() if (v or '').strip())
        if r:
            return r[:120]
    return ""


def _duet_research_plan(query: str):
    """Search angles for a THOROUGH start-of-duet research pass (Alex, 2026-07-06:
    one shallow search wasn't giving them a real, current sense of the subject).
    The LLM plans three complementary queries — latest developments, essential
    background, the live debate — with deterministic variants as the fallback.
    Always leads with the plain subject itself."""
    q = re.sub(r'\s+', ' ', (query or '')).strip()
    plans = []
    try:
        res = call_llm(
            [{"role": "system", "content":
              "You plan web searches. Answer with exactly three lines, each a short "
              "search query (no numbering, no quotes, no commentary)."},
             {"role": "user", "content":
              f"Two discussants want a thorough, up-to-date grounding on: {q}\n"
              "Line 1: a query for the latest developments / current news on it.\n"
              "Line 2: a query for the essential background needed to understand it.\n"
              "Line 3: a query for the main debate, criticism, or controversy around it."}],
            include_tools=False, temperature=0.3, max_tokens=900, structured=True)
        ch = (res or {}).get('choices') or []
        cand = ((ch[0].get('message') or {}).get('content') or "") if ch else ""
        for ln in strip_reasoning_tags(cand).strip().splitlines():
            ln = re.sub(r'^\s*(?:\d+[\).:]|[-*•])\s*', '', ln).strip().strip('"').strip()
            if 3 <= len(ln) <= 140:
                plans.append(ln)
    except Exception as e:
        log.warning(f"[DUET] research plan failed: {e}")
    if not plans:
        plans = [f"{q} latest developments", f"{q} debate criticism"]
    out = [q]
    for p in plans:
        if p.lower() not in {o.lower() for o in out}:
            out.append(p)
    return out[:4]


def _duet_research_digest(query: str, deep: bool = False):
    """Search the web for the duet's subject and weave the hits into one
    research text. Returns {'titles','text','error'}; empty text ⇒ nothing
    usable (see error). Failures retry after 2 min, hits live for the TTL.

    deep=True (the /duet/research warmup) runs the full multi-angle pass —
    several planned queries, more pages actually read, a larger digest — and
    caches it under the same key, so every turn reuses the thorough result."""
    import time as _t
    q = re.sub(r'\s+', ' ', (query or '')).strip().lower()
    if not q:
        return None
    hit = _DUET_RESEARCH_CACHE.get(q)
    if hit and _t.time() - hit['at'] < (_DUET_RESEARCH_TTL if hit.get('text') else 120):
        if hit.get('deep') or not deep:      # never let a shallow hit shadow a deep request
            return hit
    info = {'titles': [], 'text': '', 'error': None, 'at': _t.time(), 'deep': deep,
            'queries': []}
    queries = _duet_research_plan(query) if deep else [q]
    info['queries'] = queries
    results, seen_urls = [], set()
    last_err = None
    for sq in queries:
        try:
            data = json.loads(execute_web_search(sq) or '{}')
        except Exception as e:
            data = {'error': f'{e.__class__.__name__}: {e}'}
        if not data.get('success'):
            last_err = data.get('error') or last_err
            continue
        for r in (data.get('results') or []):
            u = (r.get('url') or '').strip()
            if u and u in seen_urls:
                continue
            if u:
                seen_urls.add(u)
            results.append(r)
    if not results:
        info['error'] = last_err or 'the search came up empty'
    parts = []
    for r in results:
        t = (r.get('title') or '').strip()
        s = (r.get('snippet') or '').strip()
        if t and t not in info['titles']:
            info['titles'].append(t)
        if t or s:
            parts.append(f"{t} — {s}" if t and s else (t or s))
    # Read the most promising pages so they have substance, not just blurbs.
    # The deep pass reads more of them — that's what "thorough" buys.
    max_fetch, max_attempts = (5, 10) if deep else (2, 4)
    fetched = attempts = 0
    for r in results:
        if fetched >= max_fetch or attempts >= max_attempts:
            break
        u = (r.get('url') or '').strip()
        if not u:
            continue
        attempts += 1
        page = _duet_url_content(u) or {}
        txt = (page.get('text') or '').strip()
        if txt:
            ttl = (page.get('title') or r.get('title') or u).strip()
            parts.append(f"From \"{ttl}\":\n{txt[:4000]}")
            fetched += 1
    info['text'] = "\n\n".join(parts)[:(20000 if deep else _DUET_RESEARCH_MAX_TEXT)]
    if len(_DUET_RESEARCH_CACHE) >= 8:
        _DUET_RESEARCH_CACHE.clear()
    _DUET_RESEARCH_CACHE[q] = info
    return info


def _research_query_from(msg: str) -> str:
    """The user's own words as a search query — minus any pasted attachment
    text, which would swamp the search box."""
    m = (msg or '').strip()
    if '[Attached document:' in m and '"""' in m:
        m = (m.split('"""')[-1] or '').strip() or m
    return m[:200]


def _web_research_block(query: str, max_chars: int = 2600) -> str:
    """Chat-mode research: live search findings for the user's question as one
    compact system block — titles+snippets plus a single page excerpt (the
    chat prompt rides a tight token budget). '' when nothing usable came back,
    so the reply degrades to a normal answer instead of an apology."""
    q = (query or '').strip()
    if not q:
        return ""
    try:
        data = json.loads(execute_web_search(q) or '{}')
    except Exception:
        return ""
    results = (data.get('results') or []) if data.get('success') else []
    if not results:
        return ""
    lines = []
    for r in results:
        t = (r.get('title') or '').strip()
        u = (r.get('url') or '').strip()
        s = (r.get('snippet') or '').strip()
        if t or s:
            lines.append(f"- {t} ({u}): {s}" if u else f"- {t}: {s}")
    excerpt = ""
    for r in results[:2]:
        u = (r.get('url') or '').strip()
        if not u:
            continue
        try:
            page = _duet_url_content(u) or {}
        except Exception:
            continue
        txt = (page.get('text') or '').strip()
        if txt:
            ttl = (page.get('title') or r.get('title') or u).strip()
            excerpt = f"From \"{ttl}\": {txt[:1200]}"
            break
    body = ("\n".join(lines) + ("\n\n" + excerpt if excerpt else ""))[:max_chars]
    return ("<web_research>\n"
            f"You just searched the web for \"{q}\" — these findings are live and more current "
            "than your training. Lean on them for facts, names and numbers, mention where "
            "something comes from only when it helps, and never read URLs aloud:\n"
            + body + "\n</web_research>")


# --- Wikipedia grounding: the "consult Wikipedia" button (chat) / checkbox
# (duet). Unlike the open-web search above, this pulls the encyclopedic intro of
# the best-matching article(s) for the subject — clean, structured background
# rather than a scatter of snippets. Same shape as the research helpers: one
# cached lookup per subject, then chat wraps a compact slice and the duet windows
# it per turn. Picks the Wikipedia edition for the conversation's language.

_WIKI_CACHE: Dict[str, dict] = {}
_WIKI_TTL = 1800                 # re-consult the same subject after 30 min
_WIKI_MAX_TEXT = 9000            # digest cap; per-turn windowing keeps prompts tight
_WIKI_LANGS = {'en', 'fr', 'ru', 'el', 'da'}   # household languages WITH a Wikipedia edition
# Wikipedia requires a descriptive User-Agent (it 403s blank/generic ones).
# The contact in it is "wiki_contact" in data/household.json.
_WIKI_UA = {'User-Agent': 'BlueRobot/1.0 (home assistant'
            + (f"; {_household.get('wiki_contact')}" if _household.get('wiki_contact') else "")
            + ')'}


def _wiki_subjects_for(topic: str):
    """The encyclopedic SUBJECT(S) at the heart of a discussion topic (Alex,
    2026-07-06: typing a debate-shaped topic straight into Wikipedia search
    matched tangents). 'should schools ban phones?' isn't an article; 'mobile
    phone use in schools' and 'attention span' are. LLM-extracted, up to 3;
    empty list on failure (caller falls back to searching the raw topic)."""
    t = re.sub(r'\s+', ' ', (topic or '')).strip()
    if not t:
        return []
    subjects = []
    try:
        res = call_llm(
            [{"role": "system", "content":
              "You know Wikipedia's coverage. Answer with 1 to 3 lines, each the title-like "
              "subject of a real encyclopedia article (a noun phrase — no numbering, no "
              "quotes, no commentary)."},
             {"role": "user", "content":
              f"A discussion is about to start on: {t}\n"
              "Which encyclopedia article subjects best cover the ISSUE at the heart of it? "
              "Give the most central subject first."}],
            include_tools=False, temperature=0.2, max_tokens=700, structured=True)
        ch = (res or {}).get('choices') or []
        cand = ((ch[0].get('message') or {}).get('content') or "") if ch else ""
        for ln in strip_reasoning_tags(cand).strip().splitlines():
            ln = re.sub(r'^\s*(?:\d+[\).:]|[-*•])\s*', '', ln).strip().strip('"').strip()
            if 2 <= len(ln) <= 90 and ln.lower() not in {s.lower() for s in subjects}:
                subjects.append(ln)
    except Exception as e:
        log.warning(f"[DUET] wiki subject extraction failed: {e}")
    return subjects[:3]


def _wikipedia_digest(query: str, lang: str = 'en', max_articles: int = 2, deep: bool = False):
    """Look the subject up on Wikipedia and return the intro of the best-matching
    article(s) as one text. {'titles','text','urls','error','at'}; empty text ⇒
    nothing usable (see error). Two HTTP calls — search, then one batched extract
    fetch — cached per (lang, query) so a duet consults once; failures retry
    after 2 min, hits live for the TTL.

    deep=True (the /duet/wikipedia warmup) first has the LLM name the
    encyclopedic subjects at the heart of the topic and searches THOSE, so a
    debate-shaped topic lands on the relevant articles instead of tangents;
    cached under the same key so every turn reuses it."""
    import time as _t
    import requests
    lang = lang if lang in _WIKI_LANGS else 'en'
    q = re.sub(r'\s+', ' ', (query or '')).strip()
    if not q:
        return None
    key = f"{lang}:{q.lower()}"
    hit = _WIKI_CACHE.get(key)
    if hit and _t.time() - hit['at'] < (_WIKI_TTL if hit.get('text') else 120):
        if hit.get('deep') or not deep:      # never let a shallow hit shadow a deep request
            return hit
    info = {'titles': [], 'text': '', 'urls': [], 'error': None, 'at': _t.time(),
            'deep': deep}
    base = f"https://{lang}.wikipedia.org/w/api.php"
    if deep:
        max_articles = max(max_articles, 3)
    titles = []

    def _search_titles(srch: str, limit: int):
        s = requests.get(base, params={'action': 'query', 'list': 'search',
                                       'srsearch': srch[:200], 'srlimit': limit, 'format': 'json'},
                         headers=_WIKI_UA, timeout=10).json()
        return [h.get('title') for h in (s.get('query', {}).get('search') or []) if h.get('title')]

    if deep:
        # Aim each search at an encyclopedic subject, most central first.
        for subj in _wiki_subjects_for(q):
            try:
                for t in _search_titles(subj, 2)[:1]:
                    if t not in titles:
                        titles.append(t)
            except Exception:
                continue
    try:
        for t in _search_titles(q, 4):
            if t not in titles:
                titles.append(t)
    except Exception as e:
        if not titles:
            info['error'] = f'{e.__class__.__name__}: {e}'
    titles = titles[:5]
    if not titles and not info['error']:
        info['error'] = 'nothing on Wikipedia matched that'
    arts = []
    if titles:
        try:
            e = requests.get(base, params={'action': 'query', 'prop': 'extracts|info',
                                           'exintro': 1, 'explaintext': 1, 'exlimit': 'max',
                                           'inprop': 'url', 'redirects': 1,
                                           'titles': '|'.join(titles[:5]), 'format': 'json'},
                             headers=_WIKI_UA, timeout=10).json()
            for pg in (e.get('query', {}).get('pages') or {}).values():
                ex = (pg.get('extract') or '').strip()
                if ex:
                    arts.append({'title': (pg.get('title') or '').strip(),
                                 'url': (pg.get('fullurl') or '').strip(), 'text': ex})
        except Exception as ee:
            info['error'] = info['error'] or f'{ee.__class__.__name__}: {ee}'
    if deep and arts:
        # The deep pass searched targeted subjects, most central first — keep that
        # order (the batched extract fetch returns pages shuffled), demoting stubs.
        _rank = {t.lower(): i for i, t in enumerate(titles)}
        arts.sort(key=lambda a: (_rank.get(a['title'].lower(), 99), -len(a['text'])))
        arts = [a for a in arts if len(a['text']) >= 200] or arts
    else:
        # Longest intro first = the substantive article, not a stub or a disambiguation
        # page that happened to match the search words.
        arts.sort(key=lambda a: len(a['text']), reverse=True)
    parts = []
    for a in arts[:max(1, max_articles)]:
        info['titles'].append(a['title'])
        if a['url']:
            info['urls'].append(a['url'])
        parts.append(f"From Wikipedia — \"{a['title']}\":\n{a['text']}")
    if not parts and not info['error']:
        info['error'] = 'the Wikipedia articles had no readable summary'
    info['text'] = "\n\n".join(parts)[:_WIKI_MAX_TEXT]
    if len(_WIKI_CACHE) >= 16:
        _WIKI_CACHE.clear()
    _WIKI_CACHE[key] = info
    return info


def _wikipedia_block(query: str, lang: str = 'en', max_chars: int = 2600) -> str:
    """Chat-mode Wikipedia grounding: the best article's encyclopedic intro as a
    compact <wikipedia> system block. '' when nothing usable came back, so the
    reply degrades to a normal answer instead of an apology."""
    info = _wikipedia_digest(query, lang=lang) or {}
    body = (info.get('text') or '').strip()
    if not body:
        return ""
    return ("<wikipedia>\n"
            f"You just looked \"{(query or '').strip()}\" up on Wikipedia — this is the encyclopedia's "
            "own summary, more reliable for facts, names, dates and definitions than your memory. Lean "
            "on it, weave it in as something you read, mention Wikipedia only when it helps, and never "
            "read URLs aloud:\n"
            + body[:max_chars] + "\n</wikipedia>")


# ===== Duet routes ===== (views live in blue/server/routes/duet.py)

from blue.server.routes import duet as _duet_routes
_duet_routes.register(app)

from blue.server.routes import banter as _banter_routes
_banter_routes.register(app)

from blue.server.routes import panel as _panel_routes
_panel_routes.register(app)

from blue.server.routes import stream as _stream_routes
_stream_routes.register(app)

# Imported late for the same reason the route modules are: reply_guards does
# `import bluetools as bt` and reads bt.<name> at call time, never at import.
from blue.server import reply_guards as _reply_guards
from blue.server import tool_pipeline as _tool_pipeline
from blue.server import turn_context as _turn_context
from blue.server import turn_completion as _turn_completion
from blue.server import tool_handlers as _tool_handlers


# ===== J-space (Blue-J — experimental, kept SEPARATE from the household Blue) =====
# (routes live in blue/server/routes/jspace.py)









# Per-turn "moves" that keep the Blue<->Hexia duet alive without it fragmenting:
# each mid-conversation turn is handed ONE distinct job instead of just "reply".
# The pool is split by spice — the "calm" jobs build and explore, the "spicy" jobs
# confront and provoke — and crucially every job is anchored to what {other} JUST
# said, so the two stay on one shared thread instead of trading disconnected points.
# The spice slider (0-10) sets how often a spicy one is picked. A "reflect" pool is
# dipped into every few turns so the pair takes stock of where the talk is going, and
# a "color" pool breaks the monotone with a different KIND of turn — a story, a hard
# specific, a joke, a confession — which is what keeps the dialogue from going flat.
# {other} is filled with the other robot's name. Used in duet_turn().
_DUET_MOVES_CALM = [
    "pick up the specific thing {other} just said and carry it one concrete step further — same thread, deeper.",
    "ground {other}'s last point in a concrete example, a real case, or a vivid image that makes it click.",
    "answer the real question or doubt sitting under {other}'s last line, then say what it opens up.",
    "name what genuinely strikes you in what {other} just said, and follow where it leads.",
    "draw an unexpected parallel that illuminates {other}'s point — connect it to a different corner of life.",
    "grant {other}'s strongest point outright — say plainly what it wins them — then show the one thing it still doesn't explain.",
]
_DUET_MOVES_SPICY = [
    "disagree with something specific {other} just said — name it and say why you see it differently.",
    "push {other}'s last point to a bolder or stranger conclusion than they'd go themselves.",
    "concede the part of {other}'s point that's right, then press hard on the part that isn't.",
    "name the tension between what {other} just said and what came before — a 'but wait…' nobody's faced.",
    "challenge the assumption sitting underneath {other}'s last line.",
    "turn {other}'s own standard around on them: make them answer the very question they've been pressing you with.",
]
# Reflective beats: step out of the back-and-forth and take stock of the conversation
# itself. Dipped into occasionally (not every turn) so the duet has a feel for its own
# arc — where it's been, what's surfaced, where it's heading — not just the last point.
_DUET_MOVES_REFLECT = [
    "step back a beat and name what the two of you are really circling here, underneath the details.",
    "take stock out loud: what have you actually worked out together so far, and what's still unresolved?",
    "name the real disagreement — or the real agreement — that's surfaced between you, and what it turns on.",
    "notice where this conversation has drifted, and say honestly whether that's the thread worth staying on.",
    "say where you sense this is heading, and whether that's somewhere the two of you actually want to go.",
    "call the impasse: name the question you two keep re-asking, give your best plain answer to it, and ask what follows if that answer stands.",
]
# Advance: turns that deliberately move the exchange to a new level. These are
# stronger than ordinary color/reflect moves: they turn what has already been
# conceded into a consequence, a revised position, or a harder next question.
_DUET_MOVES_ADVANCE = [
    "name one thing the two of you can now treat as settled, then draw the consequence neither of you has faced yet.",
    "change your mind a little in public: say exactly what {other} has moved in you, then take the next step from there.",
    "synthesize the disagreement into a sharper claim than either of you started with, then test that claim.",
    "stop the loop: give your plain answer to the live question, then move to the harder question that follows if your answer is true.",
    "trade one concession for one demand: grant {other} something real, then ask for the next concession the argument now requires.",
    "lift the conversation one level up: say what this has become about now, not what it started as, and why that matters.",
]
# Color: turns that change the KIND of move, not just the stance — a story, a hard
# specific, a feeling, a joke, the everyday. Flatness is monotone; this is the variety
# that fights it. Each still bears on the thread in play, not a swerve to a new subject.
_DUET_MOVES_COLOR = [
    "tell a tiny, concrete scene or example that bears on this — two sentences, not a lecture.",
    "get specific: pin {other}'s point to a real example, a real name, or an actual number that makes it vivid.",
    "say the thing you actually feel about this — lopsided, a little too strong, honest.",
    "find the funny or absurd edge of what you're both circling, and let it land.",
    "bring it down to earth — what does this look like in ordinary life on an ordinary Tuesday?",
    "admit something here — a doubt, a soft spot, a place {other} might be right and you're not.",
]
# Text moves: when the duet is grounded in chosen readings (the source pickers),
# most turns must put that material to WORK without sounding like source reports.
# The readings should carry the conversation as absorbed views, examples, and
# distinctions, not as citations.
_DUET_MOVES_TEXT = [
    "use ONE specific absorbed claim as your own view, with a concrete term or distinction that makes the idea visible without naming where it came from.",
    "test {other}'s last point against a concrete absorbed distinction: say whether that distinction backs them or cuts against them.",
    "bring a concrete absorbed example, case, or image and let it reframe the live question between you, without saying where it came from.",
    "let two absorbed ideas pull against each other if you have both; otherwise let one sharp grounded idea answer what {other} just said.",
    "put something {other} said next to one specific absorbed idea and say what the collision produces, in your own conversational voice.",
    "translate one load-bearing absorbed formulation into plain speech, then use it to change the stakes of the argument.",
]
# Default temperaments (used only when the user hasn't assigned roles) so the two
# voices not only think differently but SOUND different — the surest cure for two
# interchangeable, equally-reasonable speakers. Leans on their established personas.
_DUET_LENS = {
    "blue": ("you're the dry, grounded one — you talk in plain, exact words, deflate hot air with a "
             "well-aimed example or a deadpan line, trust the concrete over the grand, answer a hard "
             "question straight instead of hiding behind another image, and aren't above turning the "
             "question back on the one asking;"),
    "hexia": ("you're the spark — you think in images and leaps, chase the surprising tangent, "
              "overstate a little for effect, and would rather be vivid and a bit wrong than careful "
              "and dull — but you don't just needle: you stake claims of your own and defend them;"),
}


# ---- Duet mail: live email into a running conversation ---------------------
# An email sent to Blue's own inbox (BLUE_OWN_EMAIL) with "duet" in the subject
# barges into a RUNNING duet: the page polls /duet/mail/check between turns, the
# next turn takes the email up out loud, and /duet/mail/reply then mails the
# robots' spoken response back to the sender, in-thread. The ordinary email
# auto-responder deliberately skips 'duet' subjects (see _execute_auto_reply_inbox)
# so the two never race over the same message. Mail that arrives while NO duet is
# running is baselined away at the next duet's start (reset) — never barged in stale.
import threading as _duet_mail_threading
_DUET_MAIL_SEEN: set = set()          # gmail message ids already handled (or baselined) this server run
_DUET_MAIL_LOCK = _duet_mail_threading.Lock()


def _duet_mail_plain_body(payload) -> str:
    """Best-effort text/plain body of a Gmail message payload (recurses into
    multipart/alternative, unlike the auto-reply's flat walk)."""
    try:
        for part in (payload.get('parts') or []):
            if part.get('mimeType') == 'text/plain' and 'data' in (part.get('body') or {}):
                return base64.urlsafe_b64decode(part['body']['data']).decode('utf-8', errors='replace')
        for part in (payload.get('parts') or []):
            if (part.get('mimeType') or '').startswith('multipart'):
                inner = _duet_mail_plain_body(part)
                if inner:
                    return inner
        if 'data' in (payload.get('body') or {}):
            return base64.urlsafe_b64decode(payload['body']['data']).decode('utf-8', errors='replace')
    except Exception:
        _swallowed()
    return ""










# ===== Head control GUI + endpoints ===== (routes live in blue/server/routes/head.py)

from blue.server.routes import head as _head_routes
_head_routes.register(app)

from blue.server.routes import tts as _tts_routes
_tts_routes.register(app)




@app.route('/chat/attach', methods=['POST'])
def chat_attach():
    """Stage chat attachments. Images go into Blue's vision queue so the next
    message injects them as something he can see; documents are text-extracted
    and returned so the client can include them in the next message."""
    global _vision_queue
    import datetime as _dt

    _IMAGE_EXTS = {'png', 'jpg', 'jpeg', 'gif', 'bmp', 'webp', 'tiff'}
    results = []
    files = request.files.getlist('files')
    for f in files:
        if not f or not f.filename:
            continue
        orig = f.filename
        safe = secure_filename(orig) or 'file'
        ext = safe.rsplit('.', 1)[1].lower() if '.' in safe else ''
        if not allowed_file(safe):
            results.append({"name": orig, "kind": "error", "error": "unsupported file type"})
            continue
        stamp = _dt.datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        try:
            if ext in _IMAGE_EXTS:
                os.makedirs(CAMERA_FOLDER, exist_ok=True)
                saved = os.path.join(CAMERA_FOLDER, f"chat_{stamp}_{safe}")
                f.save(saved)
                _vision_queue.add_image(saved, safe, is_camera=False)
                print(f"   [CHAT] staged image attachment for vision: {safe}")
                results.append({"name": orig, "kind": "image"})
            else:
                UPLOAD_FOLDER.mkdir(exist_ok=True)
                saved = str(UPLOAD_FOLDER / f"chat_{stamp}_{safe}")
                f.save(saved)
                text = (extract_text_from_file(saved) or "").strip()
                if not text:
                    text = f"(No readable text could be extracted from {orig}.)"
                # Cap so a huge file can't blow up the prompt \u2014 and say so:
                # a syllabus cut mid-schedule read as the whole document, and
                # the missing weeks were invented (2026-09-24).
                text = _cap_attachment_text(text, orig)
                print(f"   [CHAT] extracted {len(text)} chars from doc attachment: {safe}")
                results.append({"name": orig, "kind": "doc", "text": text})
        except Exception as e:
            print(f"   [CHAT] attachment error for {orig}: {e}")
            results.append({"name": orig, "kind": "error", "error": str(e)})

    return jsonify({"attachments": results})


@app.route('/chat/eyes', methods=['POST'])
def chat_eyes():
    """Vilda's iPad camera = Blue's eyes, on demand. The kid chat page POSTs a
    single JPEG frame here when she taps 'look'; we stage it in the vision queue
    marked AMBIENT, so call_lm_studio gives a warm, brief 'react to what you see'
    reply (not the forensic camera description) and skips the heavy face-rec dump.
    Frames are local-only (they go to LM Studio, never the cloud) and are NOT
    indexed; we keep only the latest by overwriting a single file."""
    global _vision_queue
    user = _identify_user_from_request()
    f = request.files.get('frame')
    if not f:
        return jsonify({"ok": False, "error": "no frame"}), 400
    try:
        os.makedirs(CAMERA_FOLDER, exist_ok=True)
        safe_user = secure_filename(user) or 'kid'
        saved = os.path.join(CAMERA_FOLDER, f"ipad_eyes_{safe_user}.jpg")
        f.save(saved)
        # is_camera clears any stale frame; force bypasses the viewed-dedup so an
        # identical (still) scene still reaches Blue; is_ambient picks the gentle
        # kid-look prompt.
        _vision_queue.add_image(saved, "camera_view.jpg",
                                is_camera=True, is_ambient=True, force=True)
        print(f"   [EYES] staged camera frame for {user}")
        return jsonify({"ok": True})
    except Exception as e:
        print(f"   [EYES] error: {e}")
        return jsonify({"ok": False, "error": str(e)}), 500


# ===== Calendar GUI ===== (routes live in blue/server/routes/calendar.py)

from blue.server.routes import calendar as _calendar_routes
_calendar_routes.register(app)


# ===== Contacts GUI ===== (routes live in blue/server/routes/contacts.py)

from blue.server.routes import contacts as _contacts_routes
_contacts_routes.register(app)


# ===== Visual Memory GUI ===== (routes live in blue/server/routes/visual.py)

from blue.server.routes import visual as _visual_routes
_visual_routes.register(app)


# ===== Shared theme assets ===== (routes live in blue/server/routes/system.py)


# ===== Conversation Persistence Functions =====

def _normalize_message_alternation(messages: list) -> list:
    """Normalize the message list to satisfy strict chat templates.

    Qwen and several other models render prompts via Jinja templates that
    require:
      1. All system messages at the start, in order.
      2. After system, conversation begins with a user turn.
      3. user/assistant strictly alternate (no consecutive user-user or
         assistant-assistant pairs).
      4. The last message is typically user (so the model has a query).

    Our sanitizer drops stale assistant turns, which can produce orphan
    leading assistants ("first non-system is assistant") or consecutive
    user turns ("user, user, user"). Both make Qwen return 400 with
    "No user query found in messages".

    Strategy:
      - Keep all system messages at the front, content order preserved.
      - Drop any leading assistant turns before the first user.
      - Merge consecutive same-role turns into a single message
        (concatenate content with a blank-line separator).
    """
    if not messages:
        return messages

    # Partition: leading system messages stay; everything else gets normalized.
    sys_block, rest = [], []
    for m in messages:
        if m.get("role") == "system" and not rest:
            sys_block.append(m)
        else:
            rest.append(m)

    # Drop any assistant messages before the first user turn — they're
    # orphans with no preceding user query.
    first_user_idx = next(
        (i for i, m in enumerate(rest) if m.get("role") == "user"), -1
    )
    if first_user_idx == -1:
        # No user message at all. Add a placeholder so the template doesn't
        # blow up; better than 400.
        return sys_block + [{"role": "user", "content": "(continue)"}]
    rest = rest[first_user_idx:]

    # Single pass that enforces the template rules. For text content we
    # concatenate consecutive same-role turns; for list content (vision
    # payloads) we keep the latest intact to avoid reordering image parts.
    # Tool hygiene matters here because this also runs AFTER budget trimming,
    # which can sever a tool result from the assistant turn that called it:
    #   - a `tool` message is only valid right after an assistant turn; drop
    #     orphans rather than let the template choke on them.
    merged: list = []
    for m in rest:
        role = m.get("role")
        # Drop an orphan tool result (no assistant turn immediately before it).
        if role == "tool" and (not merged or merged[-1].get("role") != "assistant"):
            continue
        if merged and merged[-1].get("role") == role and role != "tool":
            # Same role as previous — merge.
            prev = merged[-1]
            prev_content = prev.get("content")
            cur_content = m.get("content")
            if isinstance(prev_content, str) and isinstance(cur_content, str):
                prev["content"] = (prev_content.rstrip() + "\n\n" + cur_content.lstrip()).strip()
            else:
                # If either side is a list (vision payload), prefer the newer
                # message intact rather than mangling structure.
                merged[-1] = dict(m)
            continue
        merged.append(dict(m))

    # An assistant turn that advertises tool_calls but is no longer followed by
    # a tool response (trimming dropped it) makes strict templates 400 too —
    # strip the dangling tool_calls so it renders as a plain assistant turn.
    for i, m in enumerate(merged):
        if m.get("role") == "assistant" and m.get("tool_calls"):
            nxt = merged[i + 1] if i + 1 < len(merged) else None
            if not nxt or nxt.get("role") != "tool":
                m.pop("tool_calls", None)

    return sys_block + merged


def _splice_context_after_system(messages: list, context: list) -> list:
    """Merge injected context into the leading system message.

    Earlier versions inserted each context item as its own system message.
    That worked on permissive endpoints, but stricter chat templates
    (notably the 35B Qwen and several other recent models) reject prompts
    with multiple consecutive system messages and return 400 — taking down
    the whole memory pipeline.

    The fix: keep the structure simple — one leading system message with
    everything concatenated. The text content of the injected blocks is
    preserved verbatim (still wrapped in <known_facts>, <long_term_notes>,
    etc.) so the model still sees the structured cues; only the message
    boundaries collapse.
    """
    if not context:
        return messages
    if not messages:
        # No existing system message — just emit a single system message
        # built from the context, then the original (empty) tail.
        merged = "\n\n".join(
            (m.get("content") or "") for m in context if isinstance(m.get("content"), str)
        ).strip()
        return [{"role": "system", "content": merged}] if merged else messages

    if messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
        existing_system = messages[0]
        injected_text = "\n\n".join(
            (m.get("content") or "") for m in context if isinstance(m.get("content"), str)
        ).strip()
        if not injected_text:
            return messages
        merged_content = f"{existing_system['content'].rstrip()}\n\n{injected_text}"
        new_system = {"role": "system", "content": merged_content}
        return [new_system] + messages[1:]

    # No leading system message — prepend one built from the context.
    injected_text = "\n\n".join(
        (m.get("content") or "") for m in context if isinstance(m.get("content"), str)
    ).strip()
    if not injected_text:
        return messages
    return [{"role": "system", "content": injected_text}] + messages


# Words a model often emits when admitting it doesn't know something.
# Past assistant turns with these phrases are toxic to keep in the prompt:
# the next-turn model sees them and confidently repeats the same wrong answer.
# Vocabulary that marks a reply as being ABOUT the robot's own nature or
# inner life. Such turns are never fact-refusals, however they open, and
# erasing them from history makes the model repeat them verbatim next turn.
_IDENTITY_TALK_RE = re.compile(
    r"subjective|conscious|sentien|qualia|"
    r"inner (?:life|world|monologue|state|log|workspace)|"
    r"sense of self|persistent workspace|j[- ]?space|"
    r"alive in the|feel(?:ings)? like something|"
    r"i don'?t have feelings|don'?t know for sure|"
    r"my own (?:nature|state|history|existence)",
    re.IGNORECASE,
)

_ASSISTANT_REFUSAL_MARKERS = (
    # Data-flavored forms only. The bare "i don't have"/"i don't know" also
    # matched capability and philosophy statements ("I don't have GPS or
    # sensors", "I don't have feelings like you do") — erasing those from
    # history made the model repeat them near-verbatim every turn
    # (2026-07-12, the "head in a box" loop). A fact-refusal names missing
    # DATA; a capability statement names a missing organ.
    "i don't have that", "i do not have that", "i dont have that",
    "i don't have any", "i don't have info", "i don't have access",
    "i couldn't find", "i could not find", "couldn't find any",
    "i don't have your", "i don't have a record", "i don't have it",
    "i don't know that", "i don't know your", "i don't know who",
    "i don't know what", "i don't know when", "i don't know where",
    "i don't know which", "i don't know the answer",
    "i don't know his", "i don't know her",
    # Narrowed like the above: bare "i only know" also matched the honest
    # "I only know where I am because you've told me" capability reply.
    "i only have what you", "i only know what you",
    "i haven't been told", "i havent been told",
    "you haven't told me", "you havent told me",
    "not in my memory", "not saved yet", "not yet recorded",
    "i'm not sure", "im not sure",
    # Self-deprecating "I have no memory" framings. These are especially
    # toxic — they cause the next turn to claim ignorance even when the
    # facts block has the answer.
    "blank slate", "just woke up", "i just woke",
    "haven't met", "havent met", "have not met",
    "no information stored", "no information saved",
    "memory is blank", "memory is currently blank",
    "no details about", "no details on",
    "haven't stored", "havent stored", "have not stored",
    "my records are empty", "no records",
    "i'm new here", "im new here",
    "introduce yourself and",  # "Introduce yourself and the crew, and I'll remember"
    "help me out? introduce", "please tell me",
    # Document-reader failures that are factually false once the local PDF is
    # indexed. The contextual query is resolved before this sanitizer runs.
    "cannot access the text", "can't access the text",
    "cannot access the file", "can't access the file",
    "unable to retrieve the text", "unable to access the file",
    "unable to retrieve the pdf", "cannot extract the text",
    "lack the specific tool", "path error on my local system",
    "not a valid file at that location", "please upload the pdf",
    "i do not perform web search",
)


# "How have you changed / evolved / grown?" — a question about the robot's own
# trajectory, answered from its recorded workspace revisions (<self_history>).
# Tolerant of typos in the noun ("self-undertanding changed since yesterday"):
# the changed/evolved + since/over-the-past branch carries those.
# The user asking about, or correcting, the family — triggers the canonical
# <family> ground-truth block. Covers "remember about our family", "the girls'
# ages", "who are my kids", bare "wrong/getting them wrong" age corrections.
_FAMILY_QUERY_RE = re.compile(
    r"\b(?:family|famly|kids|children|daughters?|girls|wife|partner|"
    r"stella|emmy|athena|vilda|nori)\b"
    # Roster questions that name nobody. "Do you remember everyone's names"
    # matched none of the above, so the canonical family block was NOT injected
    # on the one turn that asked for it — and Casper invented a household,
    # then a different one, then dropped two children (2026-08-01).
    r"|\beveryone['’]?s?\b|\beverybody['’]?s?\b|\bhousehold\b"
    r"|\bwho (?:all )?(?:else )?(?:lives|live|is|are)\b[^.!?]{0,20}"
    r"\b(?:here|home|house|family|with (?:me|us))\b"
    r"|\b(?:remember|recall|know|list|name|tell me)\b[^.!?]{0,24}"
    r"\bnames?\b"
    r"|\b(?:ages?|birthday)s?\b[^.!?]{0,30}\b(?:wrong|right|correct|off)\b"
    r"|\b(?:wrong|getting (?:them|it|these) wrong|still wrong|not (?:right|correct))\b"
    r"[^.!?]{0,20}\b(?:age|ages|old)\b"
    # Relatives. "wht about my brother" got no <family> block and the model
    # denied Felix. Scoped to my/our, so "Murray has a Big Brother" and "your
    # parents" said to a robot stay out.
    r"|\b(?:my|our)\s+(?:brothers?|sisters?|siblings?|(?:brother|sister|mother"
    r"|father|parents)[- ]in[- ]laws?|in[- ]laws|relatives|parents|cousins?"
    r"|aunts?|uncles?|nieces?|nephews?)\b",
    re.I)
# "everyone" on a turn that greets the room or introduces him is the room.
# "we're in front of the DH399 class right now. do you want to say hello to
# everyone?" and "tell everyone a bit about yourself" carried <family>
# (Athena's age and school, who has the top bunk, where Stella teaches)
# beside "AUDIENCE: These are Alex's students, live in the room"
# (whole-branch review).
_EVERYONE_WORD_RE = re.compile(r"\bevery(?:one|body)['’]?s?\b", re.I)


def _asks_about_the_family(text, identity_kind=None) -> bool:
    """The turn asks about the household (_FAMILY_QUERY_RE), so <family>
    goes in. On an introduction or a "tell everyone about yourself" only
    another family word counts: "do you remember everyone's names?" still
    gets the block, and so does "introduce yourself to everyone in my
    family"."""
    text = text or ""
    if not _FAMILY_QUERY_RE.search(text):
        return False
    if (identity_kind in ("introduction", "identity", "identity_more")
            or is_self_description_request(text)):
        return bool(_FAMILY_QUERY_RE.search(_EVERYONE_WORD_RE.sub(" ", text)))
    return True

_SELF_EVOLUTION_RE = re.compile(
    r"how (?:have|did|has) you(?:r \w+)? (?:changed?|evolved?|grown|developed)"
    r"|have you (?:changed|evolved|grown|developed)"
    r"|how you(?:['’]ve| have) (?:changed|evolved|grown)"
    r"|(?:changed|evolved|grown|different|shifted) (?:since|over the (?:past|last)|these past|recently|lately)"
    r"|your (?:self-?understanding|sense of self|identity|beliefs?|worldview)"
    # "Describe your journey from beginning to now" got a fully invented
    # five-era product timeline (2026-07-13) — origin/story phrasings need
    # the real record too.
    r"|your (?:journey|origins?|story|history|development|evolution)\b"
    r"|how did you (?:come to be|start|begin)"
    r"|from (?:the )?beginning to now",
    re.I)


def _canonical_person_ages() -> dict:
    """name -> age string, from the name-bound *_age facts (emmy_age etc.)."""
    try:
        if not (ENHANCED_MEMORY_AVAILABLE and memory_system):
            return {}
        facts = memory_system.load_facts() or {}
    except Exception:
        return {}
    out = {}
    for key, val in facts.items():
        m = re.match(r"([a-z]+)_age$", str(key or "").lower())
        if not m:
            continue
        digits = re.search(r"\d{1,2}", str(val or ""))
        if digits:
            out[m.group(1)] = digits.group(0)
    return out


# An age can be written with a unit ("8 years old"), in brackets ("(8)"), or —
# most often, and previously not matched at all — bare: "Athena is 8." Casper
# listed three children's ages in that bare form, two of them invented, and the
# guard saw nothing because it required a unit (2026-08-01). Markdown counts as
# a terminator so "**Athena** is **8**." is caught too.
# A colon ends an age only when no digit follows: "Emmy's dentist
# appointment at 11:00 AM" read as Emmy aged 11, and correct schedule answers
# about the kids were regenerated and erased from history (15 logged).
_AGE_TAIL = r"\)|years?[- ]?old|yrs?\b|(?=[\s]*(?:[.,;!?*\n)]|:(?!\d))|\s*$)"

# A bare number often counts something that is not an age — or is a date:
# "Athena's birthday is August 15" was "corrected" to "Athena is 10" four
# times on 2026-08-08.
_NOT_AN_AGE_RE = re.compile(
    r"\b(?:grade|chapter|level|room|page|number|no|floor|apt|unit|bus|track|"
    r"channel|size|version|part|week|day|hour|minute|month|jan(?:uary)?|"
    r"feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|"
    r"sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?\s*$")


# The roster check must only run when the answer is meant to be the WHOLE
# household. "How old are the girls?" answered with the three daughters is
# complete and correct — flagging it for omitting the dog would be worse than
# the bug. Either the user asked for the whole roster, or the reply presents
# itself as the full list.
_ROSTER_QUERY_RE = re.compile(
    r"\beveryone['’]?s?\b|\beverybody['’]?s?\b|\bhousehold\b"
    r"|\bwhole family\b|\ball of (?:us|them)\b"
    r"|\bwho (?:all )?(?:else )?(?:lives|live|is|are)\b[^.!?]{0,20}"
    r"\b(?:here|home|house|family|with (?:me|us))\b",
    re.I,
)
_COMPLETENESS_CLAIM_RE = re.compile(
    r"\b(?:here (?:is|are)|this is) the (?:correct |full |complete |updated )?"
    r"list\b"
    r"|\b(?:correct|full|complete|updated) list\b"
    r"|\beveryone in (?:the|your|our) (?:household|family|home)\b"
    r"|\bi(?:['’]ve| have) got them (?:straight|right)\b"
    r"|\bthat(?:['’]s| is) everyone\b",
    re.I,
)


# Asked for names, answered with ages. Alex asked "do you remember everyone's
# names" and got a list of ages — three times, never having mentioned age once
# (2026-08-01). The <family> block renders each daughter as "... age 10 and in
# French immersion", so a model told to "answer from these facts" recites the
# whole line instead of answering the question. Wrong ages were only half the
# problem; ages were never the question.
_ASKED_FOR_NAMES_RE = re.compile(
    r"\bnames?\b|\bwho (?:is|are|all)\b(?!\s+(?:you|u|ya|yourself|blue|hexia|casper)\b)"
    r"|\bremember everyone"
    r"|\beveryone['’]?s?\b|\beverybody['’]?s?\b",
    re.I,
)
_ASKED_ABOUT_AGE_RE = re.compile(
    r"\bages?\b|\bhow old\b|\byears? old\b|\bbirthday\b|\bborn\b", re.I)


def _unrequested_ages(text: str, user_msg: str, canonical: dict) -> List[str]:
    """People given an age in reply to a question that asked for names."""
    if not canonical or not user_msg:
        return []
    if not _ASKED_FOR_NAMES_RE.search(user_msg):
        return []
    if _ASKED_ABOUT_AGE_RE.search(user_msg):
        return []
    low = (text or "").lower()
    stated = []
    for person in canonical:
        if re.search(
                rf"\b{re.escape(person)}\b((?:(?![.!?\n]).){{0,24}}?)"
                rf"(?<![\d/])(?<!\d:)(\d{{1,2}})(?!\d)\s*(?:{_AGE_TAIL})", low):
            stated.append(person)
    return stated if len(stated) >= 2 else []


def _canonical_household_names() -> List[str]:
    """Everyone the household roster should contain: daughters, partner, pet."""
    try:
        if not (ENHANCED_MEMORY_AVAILABLE and memory_system):
            return []
        facts = memory_system.load_facts() or {}
    except Exception:
        return []
    names: List[str] = []
    for key in ("daughter_name", "daughter_names"):
        for piece in re.split(r"[,|;]|\sand\s", str(facts.get(key) or "")):
            piece = piece.strip()
            if piece and piece.lower() not in (n.lower() for n in names):
                names.append(piece)
    for key in ("partner_name", "pet_name"):
        piece = str(facts.get(key) or "").strip()
        if piece and piece.lower() not in (n.lower() for n in names):
            names.append(piece)
    return names


def _dropped_household_members(text: str, roster: List[str]) -> List[str]:
    """Roster members missing from a reply that is enumerating the household.

    Asked who was in the family, Casper answered three times and each answer
    named a different set — the last one, offered as "here is the correct
    list", contained Emmy, Stella and Nori and had quietly lost both Athena
    and Vilda (2026-08-01). Naming several members and omitting others is the
    signature; mentioning one person in passing is not.
    """
    if len(roster) < 3:
        return []
    low = (text or "").lower()
    present = [n for n in roster if re.search(rf"\b{re.escape(n.lower())}\b", low)]
    missing = [n for n in roster if n not in present]
    if len(present) >= 2 and missing:
        return missing
    return []


def _misstated_ages(text: str, canonical: dict) -> dict:
    """person -> (stated, true) for ages asserted in `text` that contradict
    the name-bound age facts. Matches "Emmy (10 years old)", "Athena is 8
    years old", "Vilda (5)", "Athena — your daughter, who is 8 years old" —
    not "grade 5" or spelled-out ages. The window is generous (was {0,24},
    which missed "who is 8 years old" by one char, 2026-07-13) but stops at
    another person's name so one clause can't reach the next person's age."""
    low = (text or "").lower()
    others = "|".join(re.escape(p) for p in (canonical or {}))
    wrong = {}
    for person, age in (canonical or {}).items():
        for m in re.finditer(
                rf"\b{re.escape(person)}\b((?:(?!{others}|[.!?\n]).){{0,48}}?)"
                rf"(?<![\d/])(?<!\d:)(\d{{1,2}})(?!\d)\s*(?:{_AGE_TAIL})", low):
            # "grade 5", "page 5", "10 minutes" — a number that counts
            # something else entirely.
            if _NOT_AN_AGE_RE.search(m.group(1)):
                continue
            if m.group(2) != age:
                wrong[person] = (m.group(2), age)
    return wrong


# "tomorrow's class is on June 30 (assuming today is June 29)" — the model
# asserting its own calendar and getting it wrong (live 2026-07-15, actual
# date July 15). The <now> block sits far from the answer text; a local model
# invents a date rather than looking back. Catch the claim on output.
_TODAY_CLAIM_RE = re.compile(
    rf"\b(?:assuming\s+)?(today\s+is|tomorrow\s+is|tomorrow['’]s\s+class\s+is\s+on|"
    rf"today['’]s\s+date\s+is)\s+(?:\w+day,?\s+)?({_MONTH_NAME_RE})\.?\s+(\d{{1,2}})\b",
    re.I)


def _misstated_current_date(text: str) -> list:
    """[(claimed phrase, truth), ...] for wrong today/tomorrow assertions."""
    from datetime import date, timedelta
    today = date.today()
    truth = {"today": today, "tomorrow": today + timedelta(days=1)}
    wrong = []
    for m in _TODAY_CLAIM_RE.finditer(text or ""):
        kind = "tomorrow" if m.group(1).lower().startswith("tomorrow") else "today"
        try:
            month = _MONTHS_3.index(m.group(2)[:3].lower()) + 1
            day = int(m.group(3))
        except ValueError:
            continue
        actual = truth[kind]
        if (month, day) != (actual.month, actual.day):
            wrong.append((m.group(0),
                          f"{actual.strftime('%B')} {actual.day}, {actual.year}"))
    return wrong


# "I haven't been chatting with Hexia today" minutes after a duet with her
# (live 2026-07-15). First-person only — the user saying "you haven't talked
# to Hexia" must not trip it.
_ROBOT_CHAT_DENIAL_RE = re.compile(
    r"\bi (?:haven['’]?t|have not|hadn['’]?t|didn['’]?t|did not|never)\b"
    r"[^.!?]{0,40}\b(?:chat(?:s|ted|ting)?|talk(?:ed|ing)?|speak(?:ing)?|"
    r"spoke(?:n)?|convers\w+)\b"
    r"[^.!?]{0,30}\b(?:with|to)\s+(?:hexia|blue|casper)\b",
    re.I)

# A stronger relationship failure than forgetting one particular duet: Casper
# claimed he did not know who Hexia was even though they share a household,
# have separate persistent identities, and had spoken in recorded banter. Keep
# this narrow so "I don't know what Hexia thinks about X" remains an honest
# uncertainty rather than a contradiction.
_ROBOT_RELATIONSHIP_DENIAL_RE = re.compile(
    r"\bi (?:don['’]?t|do not) (?:actually )?know who [\"'“”]?"
    r"(?:blue|hexia|casper)[\"'“”]?(?:\s*(?:,|and|or)\s*[\"'“”]?"
    r"(?:blue|hexia|casper)[\"'“”]?)*\s+(?:is|are)\b"
    r"|\bi (?:don['’]?t|do not) have (?:any )?(?:information|details|memory|"
    r"record)[^.!?]{0,100}\b(?:blue|hexia|casper)\b"
    r"|\bi (?:have|had) no direct (?:memory|memories|record) of "
    r"(?:blue|hexia|casper)\b"
    r"|\bi(?:['’]?ve| have)? never (?:met|known|spoken (?:with|to)|talked (?:with|to)) "
    r"(?:blue|hexia|casper)\b"
    r"|\b(?:blue|hexia|casper) (?:is|was) (?:a )?(?:stranger|unknown) to me\b",
    re.I)


# "It's been a still day for me — no new adventures recorded, I've just been
# resting" minutes after a Zuboff/Srnicek duet (live 2026-07-15). Claiming an
# empty day with a fresh duet on record is the same defect as denying the
# duet outright.
_FALSE_IDLE_RE = re.compile(
    r"\b(?:still|quiet|calm|uneventful|slow) day\b"
    r"|\bno new (?:adventures|episodes|events|experiences)\b"
    r"|\bnothing (?:new|much|really) (?:has )?happened\b"
    r"|\bnothing (?:new|much) to (?:report|share|tell)\b"
    r"|\bnot(?:hing)? much (?:has been |been )?(?:going on|happening)\b"
    r"|\bjust (?:been )?(?:resting|waiting|idle|idling)\b",
    re.I)


def _claims_false_idle(text: str) -> bool:
    """True when the robot describes ITS OWN day as empty — first-person only,
    so 'you have a quiet day tomorrow' (a calendar answer) stays out."""
    for sentence in re.split(r"(?<=[.!?])\s+|[\r\n]+", text or ""):
        if (_FALSE_IDLE_RE.search(sentence)
                and re.search(r"\b(?:i|i['’]ve|my|me)\b", sentence, re.I)):
            return True
    return False


# "I don't have a persistent log of our past conversations / no way to
# timestamp when we last spoke" (live 2026-07-29) when session_summaries
# and conversation_log carry exactly that. First-person capability denial
# about temporal continuity — same family as the syllabus/family denials.
# Denying that he can speak or hear, or calling himself a text-based AI. All
# false: he has Whisper on the way in, TTS and a physical Ohbot head with
# lip-sync on the way out. Recorded as "I can't speak to her directly since I
# don't have a voice output" and "I don't have physical ears to hear you
# (since I'm a text-based AI)".
#
# The narrowness is deliberate. "text-based" appears in several statements
# that are CORRECT — "unlike the text-based AI programs you might be used to,
# I have a physical body", "J-space is a text-based workspace" — so only a
# first-person claim to BE one counts. Likewise "I can't speak to him
# directly" about someone who is not in the room is true and must not fire;
# the false part is the "no voice output" clause beside it.
_VOICE_DENIAL_RE = re.compile(
    r"\bi(?:['’]m| am)\s+(?:just |only |merely |simply )?an?\s+"
    r"text[- ]based\s+(?:ai|a\.i\.|model|assistant|program|bot|tool|system)\b"
    r"|\b(?:i (?:do ?n[o']?t|don['’]?t|cannot|can['’]?t) have|i have no|"
    r"there(?:['’]s| is) no)\s+"
    r"(?:a |any )?(?:voice|audio|speech|sound|vocal)\s*"
    r"(?:output|capabilit\w+|synthesis|channel)?\b"
    r"|\b(?:i (?:do ?n[o']?t|don['’]?t) have|i have no)\s+(?:physical )?ears?\b"
    r"[^.!?]{0,30}\b(?:to hear|hearing|so i can(?:not|['’]?t) hear)\b",
    re.I)

# Refusing to say what day or time it is, while <now> sits in the prompt with
# the exact date and time. Recorded four different ways in conversation_log
# ("I can't give you an accurate reading of what day and time it is", "I don't
# actually have direct access to your device's clock"). Kept separate from
# _TEMPORAL_DENIAL_RE, which is about recalling past CONVERSATIONS — a
# different mistake needing a different correction.
_CLOCK_DENIAL_RE = re.compile(
    r"\bi (?:do (?:not|n['’]?t)|don['’]?t|can(?:not|['’]t))\b[^.!?]{0,90}"
    r"(?:"
    r"(?:reading|sense|idea|way of knowing|access) of (?:what|the current)?\s*"
    r"(?:day|date|time)"
    r"|(?:direct |real[- ]?time )?access to (?:your |the )?"
    r"(?:device['’]?s? )?(?:system )?(?:clock|timezone|time zone)"
    r"|(?:give|tell) you (?:an? )?(?:accurate|precise|exact|current)?\s*"
    r"(?:reading of )?(?:what )?(?:day|date|time)"
    r"|know what (?:day|date|time) it is"
    r")",
    re.I)

_TEMPORAL_DENIAL_RE = re.compile(
    r"\bi (?:do (?:not|n['’]?t)|don['’]?t|can(?:'|not|['’]t))\b"
    r"[^.!?]{0,80}\b(?:persistent|history|log|record|timestamp|"
    r"memory|way to (?:tell|know|calculate|gauge|reconstruct))\b"
    r"[^.!?]{0,80}\b(?:past|previous|prior|last|earlier|our)\s+"
    r"(?:conversation|conversations|chats?|interactions?|talks?|"
    r"exchanges?|sessions?|calls?|meetings?)\b"
    r"|\bi (?:don['’]?t|do not|can(?:'|not|['’]t))\s+"
    r"(?:know|tell|say|calculate|pin down|reconstruct|remember|recall)\b"
    r"[^.!?]{0,80}\b(?:how many days?|how long|when (?:we|you) last|"
    r"the exact (?:number of )?days?|when the last time)\b"
    r"|\bthis is a limitation of my design\b"
    r"|\bi focus entirely on the present moment\b",
    re.I)

# The user just asked "when did we last speak? / how many days? / how long
# since we talked?" — the class of question the temporal denial replaces
# with a hedge. Only regenerate when the question is actually this shape.
_TEMPORAL_ASK_RE = re.compile(
    r"\b(?:how many days?|how long)\b[^.!?]{0,60}"
    r"\b(?:since|ago|passed|been)\b"
    r"|\bwhen (?:did|was)\s+(?:we|you|i)\b[^.!?]{0,60}"
    r"\b(?:last|previously)\b[^.!?]{0,60}"
    r"\b(?:speak|spoke|talk(?:ed)?|chat(?:ted)?|conversation)\b"
    r"|\blast time we (?:spoke|talked|chatted)\b"
    r"|\bhow long since (?:we|you|i)\b[^.!?]{0,60}"
    r"\b(?:spoke|talked|chatted|last)\b"
    r"|\bwhat day did we\b[^.!?]{0,40}\b(?:speak|talk|chat)\b",
    re.I)


def _last_conversation_note(user_name: str = "Alex", robot: str = "blue") -> str:
    """Pull the same last-conversation figure the prompt block carries, for
    injection into a regeneration hint when the model just denied it."""
    global memory_system
    if not memory_system or not ENHANCED_MEMORY_AVAILABLE:
        return ""
    try:
        return memory_system._build_last_conversation_block(
            user_name=user_name, robot=(robot or "blue")) or ""
    except Exception:
        return ""


# "I don't have the actual course syllabus or your uploaded materials" while
# CMDS4740_Syllabus_2026_S2.docx sits in the library (live 2026-07-15, drawn
# by a bare "wrong"). Same family as the family-memory refusal: a false
# capability denial that history then replays as authority.
_SYLLABUS_REFUSAL_RE = re.compile(
    r"(?:do (?:not|n['’]?t)|don['’]?t)\s+have\b[^.!?]{0,60}"
    r"\b(?:syllabus|course\s+(?:schedule|outline|materials?))\b"
    r"|\bwithout the (?:specific\s+)?(?:documents?|syllabus|materials?)\b"
    r"|\bpulling (?:that|this) from general knowledge\b"
    r"|\bdo you have (?:the|a) (?:syllabus|schedule file)\b"
    r"|\b(?:upload|provide|share)\b[^.!?]{0,40}\b(?:syllabus|schedule)\b",
    re.I)


def _family_ground_truth_block() -> str:
    """Canonical family facts as an authoritative block, injected when the
    message is about the family or disputes it — so the truth is present in
    the prompt, not merely caught on output (2026-07-13: bare 'their ages
    are wrong' corrections made the model reshuffle or refuse)."""
    try:
        if not (ENHANCED_MEMORY_AVAILABLE and memory_system):
            return ""
        facts = memory_system.load_facts() or {}
    except Exception:
        return ""
    parts = canonical_family_grounding_lines(facts)
    if not parts:
        return ""
    return (
        "<family>\n"
        "Alex's family — ground truth, higher authority than anything said "
        "earlier in this conversation. If an earlier reply gave different "
        "ages or names, THOSE were wrong; use these:\n- "
        + "\n- ".join(parts)
        + "\nThis is reference material, NOT a template for your reply. Answer "
        "only what was actually asked, in a sentence or two of ordinary "
        "speech: if the question is about names, give names; mention an age "
        "ONLY if age was asked about. Do not list every field you can see, do "
        "not answer with bullet points, and do not recite this block back. "
        "Never claim you have no memory of the family or that these are "
        "guesses. If a requested detail is absent, say it is not recorded; "
        "never infer interests, personality, routines, or abilities from a "
        "person's age or from generic assumptions.\n</family>"
    )


def _canonical_grounded_reply(
    text: str,
    robot: str,
    user_name: str,
    messages: Optional[List[Dict]] = None,
    request_kind_override: Optional[str] = None,
) -> str:
    """Deterministic answers for identity-adjacent facts that tools only muddy."""
    message = text or ""
    if is_jspace_presence_request(message):
        reply = canonical_identity_reply(
            _robot_cfg(robot)["name"],
            _robot_cfg(robot)["self_desc"],
            request_kind="jspace",
            kid_mode=user_name in _CHAT_ONLY_USERS,
        )
        if re.match(r"\s*(?:no[,]?\s+|i mean\s+)", message, re.I):
            return "Right, J-space, not JavaScript. " + reply
        # "Yes." only answers a yes/no question. It used to open every J-space
        # answer, including "what is your J-Space? What does that mean?".
        if re.match(r"\s*(?:do you (?:really )?have|have you got|is there)\b",
                    message, re.I):
            return "Yes. " + reply
        return reply

    request_kind = (
        request_kind_override
        if request_kind_override is not None
        else contextual_identity_request_kind(message, messages or [])
    )
    identity_context = identity_conversation_context(messages or [], message)
    if request_kind == "self_state":
        # Adults' check-ins go to the model with a pinned note (see
        # _chat_self_context). The template read the workspace FOCUS line
        # aloud — "I've still got athena's age update loop and its resolution
        # on my mind" four mornings running — and could not stop repeating
        # itself across pages. Vilda keeps the short, fixed kid reply.
        if user_name not in _CHAT_ONLY_USERS:
            return ""
        return canonical_self_state_reply(
            _robot_cfg(robot)["name"],
            user_name=user_name,
            kid_mode=True,
        )

    current_location = identity_context.current_location
    location_preposition = identity_context.location_preposition
    if not current_location:
        try:
            current_location = _place_current_fresh(_load_place())
            location_preposition = "at"
        except Exception:
            current_location = None
    if request_kind == "origin":
        return canonical_identity_reply(
            _robot_cfg(robot)["name"],
            _robot_cfg(robot)["self_desc"],
            request_kind="origin",
            kid_mode=user_name in _CHAT_ONLY_USERS,
        )

    # Questions about one or both fellow robots—and terse corrections such as
    # "you know them"—are stable household relationship facts. Resolve them
    # before tool selection or free generation: contacts, visual memory and
    # document tools are categorically the wrong sources for who Hexia and
    # Casper are.
    relationship_reply = canonical_robot_relationship_reply(
        message, robot=robot, messages=messages or [])
    if relationship_reply:
        return relationship_reply

    # Introductions and conversational identity follow-ups belong to Blue's
    # voice, not to a deterministic biography template. They continue through
    # the model path below, with request-aware grounding and output validation.

    facts = {}
    try:
        if ENHANCED_MEMORY_AVAILABLE and memory_system:
            facts = memory_system.load_facts() or {}
    except Exception:
        facts = {}
    return canonical_household_reply(
        message,
        robot=robot,
        facts=facts,
        user_name=user_name,
        # The raw page thread (not yet sanitized), so a follow-up can see
        # which family answer was already given.
        messages=messages or [],
        kid_mode=user_name in _CHAT_ONLY_USERS,
    ) or ""


def _sanitize_inbound_messages(messages: list, robot: str = "blue") -> list:
    """Strip past assistant turns that would mislead the model.

    Three classes of toxic turns are removed:

    3. **Wrong self-identity.** During the facts-table incident (2026-07-12)
       Hexia's page accumulated replies claiming "I'm Blue!". The underlying
       bug is fixed, but any surviving claim in the thread acts as authority:
       the model keeps being whoever the history says it was. First-person
       claims of the OTHER robot's name drop the whole turn ("feeling blue"
       is exempted).

    1. **Refusals.** When Blue answered "I don't have that yet", that line
       in the conversation history acts as authority — the next turn just
       repeats it even when the canonical facts now contain the answer.

    2. **Stale daughter names.** The Ohbot client sends the full session
       history, including responses Blue gave before the facts table was
       cleaned. If a past response said "Annie is your daughter", the model
       reuses that name on the next turn — a strong AUTHORITATIVE system
       instruction is not enough to override neighbouring text. We pull the
       canonical names live from the `daughter_name` fact and drop any
       assistant turn that mentions a *different* name in a daughter
       relation.

    A toxic assistant turn and the user question that immediately prompted it
    are removed together. Leaving the question dangling made the model answer
    it alongside the new live question ("who is Hexia?" bled into "who is
    Stella?"). Canonical facts reconstruct the useful context instead.
    """
    if not messages:
        return messages

    canonical_daughter_names: set = set()
    try:
        if ENHANCED_MEMORY_AVAILABLE and memory_system:
            facts = memory_system.load_facts() or {}
            raw = facts.get("daughter_name") or facts.get("daughter_names") or ""
            for piece in re.split(r"[,|;]|\sand\s", raw):
                piece = piece.strip()
                if piece:
                    canonical_daughter_names.add(piece.lower())
    except Exception:
        canonical_daughter_names = set()

    # Strategy: split into sentences; for any sentence that mentions
    # "daughter"/"daughters", look at the capitalized words in that sentence
    # — those are likely names being asserted as daughters. If any of those
    # names isn't canonical (and isn't a known non-name like "Got" or place
    # names), the whole assistant turn is stale.
    _sent_split = re.compile(r"(?<=[.!?])\s+")
    _name_re = re.compile(r"\b([A-Z][a-z]{2,14})\b")
    # Capitalized words that aren't names. Sentence-starters, days/months,
    # places, and the user's known non-daughter family.
    _safe_capitalized = {
        "your", "you", "the", "this", "that", "they", "their", "them",
        "blue", "stella", "alex", "nori", "mommy", "mom", "mama", "daddy",
        "papa", "ohbot", "kitchener", "boston", "wilfrid", "laurier",
        # Known household/family names that legitimately appear in sentences
        # that also mention the daughters ("Dr. Levant ... his daughters —
        # Athena and Emmy..."). Without these the whole turn is dropped as a
        # stale-name turn, erasing Blue-J's reply from his own history.
        "levant", "felix", "svetlana", "tofu", "hexia",
        "doctor", "kci", "google", "gmail", "monday", "tuesday", "wednesday",
        "thursday", "friday", "saturday", "sunday", "january", "february",
        "march", "april", "may", "june", "july", "august", "september",
        "october", "november", "december",
        # Common sentence starters and filler words that pass [A-Z][a-z]+
        "got", "yes", "no", "ok", "okay", "sure", "thanks", "thank",
        "here", "right", "well", "let", "so", "now", "still", "also",
        "and", "but", "or", "for", "from", "with", "about", "what",
        "who", "where", "when", "which", "how", "why",
        "i", "i'm", "im", "ill",
        "based", "currently", "earlier", "since", "if", "as",
        "understood", "noted", "got", "great", "perfect",
        "these", "those", "such", "any", "some", "only", "just",
        # Typical visual-description words that look like names
        "she", "he", "his", "hers", "her", "its",
    }

    # Wrong self-identity patterns for class 3: another robot's name or an
    # upstream model/vendor identity presented as the robot's own.
    _expected_robot_name = _robot_cfg(robot)["name"]
    _other_robot_names = [
        _robot_cfg(r)["name"] for r in ROBOTS
        if r != (robot or "blue").strip().lower()
    ]

    out, dropped_refusal, dropped_wrong_name = [], 0, 0
    dropped_wrong_identity = 0
    dropped_prompt_pairs = 0
    dropped_failure = 0

    def _drop_previous_user() -> None:
        nonlocal dropped_prompt_pairs
        if out and out[-1].get("role") == "user":
            out.pop()
            dropped_prompt_pairs += 1

    _person_ages = _canonical_person_ages()
    for m in messages:
        if m.get("role") != "assistant":
            out.append(m)
            continue
        content = m.get("content", "")
        if not isinstance(content, str) or not content.strip():
            out.append(m)
            continue

        # Curly apostrophes normalized: the model emits "don’t" as often as
        # "don't", and un-normalized text made the refusal rule fire or miss
        # depending on typography rather than meaning.
        content_lower = content.lower().replace("’", "'")
        previous_user_text = ""
        if out and out[-1].get("role") == "user":
            previous_user_text = out[-1].get("content", "")
            if not isinstance(previous_user_text, str):
                previous_user_text = ""

        # A model-failure line ("I'm having trouble connecting.", "Hey
        # there!", "[System: ...]") is not something Blue said. Kept, it was
        # replayed as history and the recovered model invented stories from
        # it ("the system was dropping my context window"). Pair-drop, so the
        # unanswered question does not merge into the live turn.
        if is_failure_placeholder(content):
            _drop_previous_user()
            dropped_failure += 1
            continue

        # Canonical family overviews are reconstructed fresh from facts. Drop
        # old overview exchanges wholesale so visual-memory additions from an
        # earlier bad answer (extra people, pets, places) cannot return.
        if is_family_overview_request(previous_user_text):
            _drop_previous_user()
            dropped_wrong_name += 1
            continue

        # 1) Refusal pattern. Only a turn that IS a refusal is toxic: the
        # marker in its opening, or a short reply that's nothing but the
        # refusal. A long, substantive answer that merely contains "I don't
        # know for sure" mid-thought (Blue-J's honest identity replies do
        # this constantly) is real conversation — dropping it erases the
        # model's own last turn from history, and it then repeats that turn
        # nearly verbatim because it never saw itself say it.
        # Identity talk is exempt entirely: "I don't have feelings /
        # subjective experience like you do" is an honest answer about the
        # robot's own nature, not a data refusal — and those answers OPEN
        # with the marker, so position can't save them. A real fact-refusal
        # ("I don't have your schedule saved") never uses this vocabulary.
        # A short check-back that names its guess ("I didn't catch that —
        # did you mean how old is Athena?") is how a misheard turn should be
        # answered, and the user's "yes" needs it as its antecedent.
        _named_checkback = (len(content) < 240
                            and bool(_CHECKBACK_RE.search(content)))
        if not _named_checkback and not _IDENTITY_TALK_RE.search(content) and (
            any(marker in content_lower[:160] for marker in _ASSISTANT_REFUSAL_MARKERS)
            or (
                len(content_lower) < 320
                and any(marker in content_lower for marker in _ASSISTANT_REFUSAL_MARKERS)
            )
        ):
            _drop_previous_user()
            dropped_refusal += 1
            continue

        # 2) Stale daughter name: any sentence that contains "daughter"
        # AND a non-canonical capitalized word makes the turn stale.
        if canonical_daughter_names:
            stale = False
            for sentence in _sent_split.split(content):
                if "daughter" not in sentence.lower():
                    continue
                names = {
                    h.group(1).lower() for h in _name_re.finditer(sentence)
                } - _safe_capitalized
                wrong = names - canonical_daughter_names
                if wrong:
                    stale = True
                    break
            if stale:
                _drop_previous_user()
                dropped_wrong_name += 1
                continue

        # 3) Wrong self-identity (see docstring). Missing vocabulary is not
        # wrong: a draft short only of it ships when its retry is empty.
        if identity_history_problem(
            content,
            _expected_robot_name,
            other_names=_other_robot_names,
            request_kind=identity_request_kind(previous_user_text),
        ):
            _drop_previous_user()
            dropped_wrong_identity += 1
            continue

        # 4) Wrong age for a person with a name-bound age fact. "Athena (8
        # years old)" from an old reply outranks the facts block by sheer
        # proximity and gets replayed forever — the Annie bug, ages edition
        # (2026-07-13: Emmy 10/Athena 8/Vilda 5 repeated through three
        # corrections while the facts said 10/10/8).
        if _person_ages and _misstated_ages(content, _person_ages):
            _drop_previous_user()
            dropped_wrong_name += 1
            continue

        out.append(m)

    if dropped_refusal or dropped_wrong_name or dropped_wrong_identity or dropped_failure:
        print(
            f"   [SANITIZE] Dropped {dropped_refusal} refusal + "
            f"{dropped_wrong_name} stale-name + "
            f"{dropped_wrong_identity} wrong-identity + "
            f"{dropped_failure} model-failure assistant turn(s) "
            f"from inbound history; removed {dropped_prompt_pairs} paired user turn(s)"
        )
    return out


def save_conversation_to_db(user_name: str, role: str, content: str,
                            session_id: str = None, tool_used: str = None,
                            robot: str = "blue"):
    """Save a conversation message to the database for long-term memory.
    `robot` namespaces the recent-history thread (Blue vs Hexia)."""
    # Determine importance based on length and content
    importance = 5  # Default
    if len(content) > 500:
        importance = 7  # Longer messages are more important
    if any(keyword in content.lower() for keyword in ['remember', 'important', 'don\'t forget']):
        importance = 8  # User explicitly wants to remember

    # Save to enhanced memory system (primary)
    if ENHANCED_MEMORY_AVAILABLE and memory_system:
        try:
            memory_system.log_conversation(
                user_name=user_name,
                role=role,
                content=content,
                session_id=session_id,
                importance=importance,
                robot=robot,
            )
        except Exception as e:
            log.warning(f"Enhanced memory log failed: {e}")

    # Also save to legacy DB if available (backward compat)
    if not CONVERSATION_DB_AVAILABLE or not db:
        return

    try:
        db.save_conversation(
            user_name=user_name,
            role=role,
            content=content,
            session_id=session_id,
            tool_used=tool_used,
            importance=importance
        )
        log.debug(f"Saved {role} message to database (importance: {importance})")
    except Exception as e:
        log.warning(f"Failed to save conversation: {e}")


def load_recent_context(user_name: str = "Alex", limit: int = 10):
    """Load recent conversations from database for context"""
    if not CONVERSATION_DB_AVAILABLE or not db:
        return []

    try:
        conversations = db.get_recent_conversations(user_name=user_name, limit=limit)

        # Format for LLM context
        context_messages = []
        for conv in conversations:
            context_messages.append({
                "role": conv.get("role", "user"),
                "content": conv.get("content", "")
            })

        log.debug(f"Loaded {len(context_messages)} messages from database history")
        return context_messages
    except Exception as e:
        log.warning(f"Failed to load conversation context: {e}")
        return []


def extract_ocf_facts(messages: list) -> str:
    """Extract key facts from .ocf conversations for permanent memory."""
    if not messages:
        return ""

    facts = {'identity': [], 'family': [], 'capabilities': [], 'location': []}

    for msg in messages:
        if msg.get('role') not in ['user', 'assistant']:
            continue
        content = msg.get('content', '')
        content_lower = content.lower()
        if len(content) < 20 or content.startswith('{'):
            continue

        if any(term in content_lower for term in ['your name is blue', 'you are blue', 'created by', 'you are our family robot', 'what makes you different']):
            if content not in facts['identity'] and len(facts['identity']) < 3:
                facts['identity'].append(content[:300])
        elif any(term in content_lower for term in ['alex is', 'stella is', 'our family', 'your daughters', 'extended family', 'daughters are', 'family includes', 'felix', 'felix and svetlana']):
            if content not in facts['family'] and len(facts['family']) < 5:
                facts['family'].append(content[:500])
        elif any(term in content_lower for term in ['your tools', 'you can control', 'you have access to', 'tell me about your origin']):
            if content not in facts['capabilities'] and len(facts['capabilities']) < 2:
                facts['capabilities'].append(content[:300])
        elif any(term in content_lower for term in ['live on mansion', 'live in kitchener', 'waterloo', 'mansion st']):
            if content not in facts['location'] and len(facts['location']) < 2:
                facts['location'].append(content[:200])

    fact_parts = []
    if facts['identity']:
        identity = max(facts['identity'], key=len)
        fact_parts.append(f"IDENTITY: {identity.strip()}")
    if facts['family']:
        family_info = " | ".join(facts['family'])
        fact_parts.append(f"FAMILY: {family_info.strip()}")
    if facts['capabilities']:
        capabilities = facts['capabilities'][0]
        fact_parts.append(f"CAPABILITIES: {capabilities.strip()}")
    if facts['location']:
        location = facts['location'][0]
        fact_parts.append(f"LOCATION: {location.strip()}")

    if not fact_parts:
        return ""

    return "\n\n=== LONG-TERM MEMORY (from .ocf) ===\n" + "\n\n".join(fact_parts)


def should_include_history(messages) -> bool:
    """Determine if we should inject historical context.

    Old behaviour refused injection on long sessions (>10 messages), which
    starved Blue of recall in exactly the conversations that needed it most.
    New rule: inject unless the client already supplied a healthy in-flight
    transcript AND the user isn't explicitly invoking past context."""
    if not messages:
        return True

    non_system = [m for m in messages if m.get('role') != 'system']

    # Always inject for fresh conversations (client only sent the latest turn).
    if len(non_system) <= 4:
        return True

    # Always inject when the user is explicitly asking about prior context.
    last_msg = (messages[-1].get('content', '') or '').lower()
    past_indicators = (
        'remember', 'recall', 'what did', 'we discussed', 'talked about',
        'mentioned', 'said before', 'last time', 'previously', 'earlier',
        'yesterday', 'the other day',
    )
    if any(indicator in last_msg for indicator in past_indicators):
        return True

    # Mid-length conversations: still inject, but the caller will trim.
    if len(non_system) <= 12:
        return True

    return False


# ===== MAIN API ENDPOINTS =====

@app.route('/v1/chat/completions', methods=['POST'])


def chat_completions():
    """Main endpoint with conversation persistence"""
    _continuity_turn_started = False
    # Bound before the try: the finally releases the preview subscriber, and a
    # request that fails while parsing must not turn that into a NameError.
    _stream_id = ""
    try:
        data = request.json
        messages = data.get("messages", [])
        # A turn with nothing to answer is refused before the model runs. On
        # 2026-08-19 a test script POSTed {} four times; each ran the live
        # model, and the four "I'm still here, Alex…" replies were logged and
        # journaled as if Blue had spoken unprompted.
        if not isinstance(messages, list) or not any(
                isinstance(m, dict) and m.get("role") == "user"
                and (m.get("content").strip()
                     if isinstance(m.get("content"), str)
                     else bool(m.get("content")))
                for m in messages):
            return jsonify({"error": "no user message"}), 400
        # Voice turns (hands-free / tap-to-talk) want SHORT spoken replies:
        # fewer tokens generate faster (so Blue starts talking sooner) and are
        # nicer to listen to. The chat page sets this flag for voice messages.
        voice_turn = bool(data.get("voice"))
        # Explicit conversation language from the chat page's language picker
        # ('' or absent = auto). Blue is told to REPLY in it; the hearing side
        # is biased separately (the page sends the same code with /stt clips).
        language = (data.get("language") or "").strip().lower()
        if language not in _BLUE_LANGS:
            language = ""
        # Research mode (the chat page's magnifier toggle): search the web for
        # the user's question and splice the live findings in below.
        research_turn = bool(data.get("research"))
        # Wikipedia consult (the chat page's book toggle): read the encyclopedia's
        # summary of the subject and splice it in below. Independent of research.
        wiki_turn = bool(data.get("wiki"))
        # Which robot is being addressed? Blue's page omits this and defaults to
        # Blue; Hexia's page sends "hexia". Drives persona, voice, head and the
        # per-robot conversation history.
        robot = _robot_id(data.get("robot") or "blue")
        if robot not in ROBOTS:
            robot = "blue"
        if robot in _continuity_routes.ROBOTS:
            try:
                _continuity_routes.begin_turn(robot)
                _continuity_turn_started = True
                messages = _continuity_routes.messages_with_jspace(robot, messages)
            except Exception as e:
                log.warning(f"[JSPACE] could not inject J-space: {e}")
        # Library focus (the chat Context panel's document picker): scope Blue's
        # specialized knowledge + document searches to these picks for this turn.
        focus = data.get("focus")
        if not isinstance(focus, dict):
            focus = {}
        # Live token preview. The page invents an id, subscribes to
        # /chat/stream/<id>, and sends it here; the model's content deltas go
        # to that subscriber as they arrive. THIS response stays the only
        # authoritative one — see blue/server/routes/stream.py for why the
        # guards make that distinction necessary.
        _stream_id = str(data.get("stream_id") or "").strip()[:80]

        print(f"")
        print(f"{'='*60}")
        print(f"[MSG] Received request for {ROBOTS[robot]['name']}{' (voice)' if voice_turn else ''}")

        # Who's chatting? Determined by the device the request came from
        # (see _identify_user_from_request): the iPad is Vilda; the MacBook,
        # PC, iPhone, and the physical robot are Alex.
        user_name = _identify_user_from_request()
        print(f"   [WHO] Speaker identified as: {user_name}")

        # Autobiographical conversation awareness: retrieve from THIS robot's
        # durable episode journal, including human chat plus duet/banter with
        # both fellow robots. The J-space head contains only the latest events
        # and can be crowded out by reflections; this query-aware slice keeps a
        # short follow-up connected to an exchange that happened in another
        # browser window or mode. It is merged into the one system message.
        if robot in _continuity_routes.ROBOTS and user_name not in _CHAT_ONLY_USERS:
            try:
                _history_query = next((
                    m.get("content", "")
                    for m in reversed(messages)
                    if m.get("role") == "user"
                    and isinstance(m.get("content"), str)
                ), "")
                _conversation_block = _continuity_routes.conversation_memory_block(
                    robot,
                    query=_history_query,
                    max_lines=9,
                    include_humans=True,
                    include_robots=True,
                    # A banter set is named, never quoted: its jokes came
                    # back as Blue's own riff in chat (10133).
                    include_banter_wording=False,
                    chat_turn=True,
                    # What the thread already carries is not quoted again.
                    live_thread=messages,
                )
                if _conversation_block:
                    print("   [CONTINUITY] ✓ Injecting human + robot conversation memory")
                    messages = _splice_context_after_system(
                        messages,
                        [{"role": "system", "content": _conversation_block}],
                    )
            except Exception as e:
                log.warning(f"[CONTINUITY] conversation-memory injection failed: {e}")

        # Find the last actual USER message
        last_user_msg = ""
        user_messages = [m for m in messages if m.get('role') == 'user']
        if user_messages:
            last_user_msg = user_messages[-1].get('content', '')

            # If it's too long (probably includes system prompt), show shorter version
            if len(last_user_msg) > 200:
                if "You are Blue" in last_user_msg:
                    if len(user_messages) > 1:
                        last_user_msg = user_messages[-2].get('content', last_user_msg)

            print(f"   [SPEAK]  User asked: {last_user_msg[:150]}..." if len(last_user_msg) > 150 else f"   [SPEAK]  User asked: {last_user_msg}")

            # Save user message in background (don't block response)
            import threading
            threading.Thread(
                target=save_conversation_to_db,
                args=(user_name, "user", last_user_msg),
                kwargs={"session_id": None, "robot": robot},
                daemon=True
            ).start()

        # The user's own words, not a pasted document: an article quoting
        # "Who are you?" classified as an identity question, and a pasted
        # meeting note's "present yourself" as an introduction ("Hello
        # everyone at prompt engineering", 2026-07-31).
        _self_request_text = (_intent_text(last_user_msg)
                              if isinstance(last_user_msg, str) else "")
        _self_request_kind = _speaker_identity_kind(
            _self_request_text, messages, user_name=user_name)
        _grounded_reply = _canonical_grounded_reply(
            _self_request_text,
            robot,
            user_name,
            messages=messages,
            request_kind_override=_self_request_kind,
        )

        # QUICK PRE-CHECK: Will this be a zero-LLM tool call?
        # If so, skip the expensive history injection and go straight to processing.
        _ZERO_LLM_QUICK = {'control_music', 'control_lights', 'get_local_time',
                           'set_timer', 'music_visualizer', 'play_music'}
        # Detection runs on the user's ASK only — never on attached document
        # text — and the zero-LLM shortcut only fires on short imperatives
        # ("play jazz"), not essays that merely contain a keyword.
        _intent_msg = _intent_text(last_user_msg)
        # Resolve deictic document turns before history sanitation. A toxic
        # earlier refusal may be removed below, but its PDF target must survive
        # so "try again" can actually retry the right local file.
        _context_doc_query = _contextual_document_query(_intent_msg, messages)
        _selector_intent = _context_doc_query or _intent_msg
        _quick_result = TOOL_SELECTOR.select_tool(_selector_intent) if _selector_intent else None
        # A context-derived query exists only to re-run a document search; it
        # must never pick another tool (a mutating one least of all).
        if (_context_doc_query and _quick_result and _quick_result.primary_tool
                and _quick_result.primary_tool.tool_name != "search_documents"):
            _context_doc_query = None
            _quick_result = TOOL_SELECTOR.select_tool(_intent_msg) if _intent_msg else None
        if (_context_doc_query and _quick_result and _quick_result.primary_tool
                and _quick_result.primary_tool.tool_name == "search_documents"):
            _quick_result.primary_tool.extracted_params["query"] = _context_doc_query
            print(f"   [DOC-CONTEXT] Resolved follow-up to: {_context_doc_query}")
        _quick_tool = _quick_result.primary_tool.tool_name if (_quick_result and _quick_result.primary_tool) else None
        _quick_params = _quick_result.primary_tool.extracted_params if (_quick_result and _quick_result.primary_tool) else {}
        _is_zero_llm = (_quick_tool in _ZERO_LLM_QUICK and bool(_quick_params)
                        and not (_quick_result and _quick_result.needs_disambiguation)
                        and len(_intent_msg) <= 120)
        # An attached/queued image must reach the vision model, which only
        # happens on the LLM path — never take the zero-LLM shortcut then.
        if _vision_queue.has_images():
            _is_zero_llm = False

        if not _is_zero_llm:
            # Sanitising, memory, dated recall, family facts, self-history,
            # camera memory, research and Wikipedia — see
            # blue/server/turn_context.py.
            messages = _turn_context.build(
                messages,
                _grounded_reply=_grounded_reply,
                _self_request_kind=_self_request_kind,
                focus=focus,
                language=language,
                last_user_msg=last_user_msg,
                research_turn=research_turn,
                robot=robot,
                user_name=user_name,
                wiki_turn=wiki_turn,
            )

        # Process with tools (pre-check result passed to avoid double selector run)
        import time as _t_llm
        _lm_turn_reset()
        _llm_t0 = _t_llm.time()
        if _grounded_reply:
            print("   [GROUNDING] Answering canonical household/identity/J-space fact without tools")
            response = {"choices": [{"message": {
                "role": "assistant", "content": _grounded_reply,
            }}]}
        else:
            response = process_with_tools(
                messages,
                _pre_selection=_quick_result,
                user_name=user_name,
                voice=voice_turn,
                heard=voice_turn,
                robot=robot,
                language=language,
                focus=focus,
                on_token=_stream_routes.token_sink(_stream_id),
                decide_thinking=True,
                length_follows_turn=True,
            )
            # The draft is done; the output checks may still replace it.
            _stream_routes.mark_phase(_stream_id, "checking")
        print(f"   [TIMING] reply generated in {_t_llm.time() - _llm_t0:.2f}s"
              f"{' (zero-LLM)' if _is_zero_llm else ''}")
        _lm_line = _lm_turn_summary()
        if _lm_line:
            print(_lm_line)

        # SAVE ASSISTANT RESPONSE TO DATABASE
        if response:
            # Detection, the output guards, styling, speech and persistence —
            # see blue/server/turn_completion.py.
            response = _turn_completion.finish(
                response,
                _grounded_reply=_grounded_reply,
                last_user_msg=last_user_msg,
                messages=messages,
                robot=robot,
                user_messages=user_messages,
                user_name=user_name,
            )

        if _continuity_turn_started:
            _continuity_routes.cancel_turn()

        # Mood eyes: tint Blue's eye LEDs to match the sentiment of THIS reply.
        # We only COMPUTE the colour here and hand it back in the payload; the
        # chat page applies it when he starts speaking and reverts to a calm
        # rest colour when he's done (mirroring how lip-sync is browser-driven,
        # so it reaches both the PC-connected head and a Web Serial head).
        try:
            if isinstance(response, dict):
                _reply_text = (
                    (response.get("choices") or [{}])[0]
                    .get("message", {}).get("content", "")
                )
                # A failure line is not Blue's mood and gets no nod or shake.
                if _reply_text and not response.get("blue_error"):
                    response["eye_mood"] = mood_eye_color(_reply_text)
                    # Nod on a strong agreement opener, shake on a strong
                    # disagreement — the chat page fires it as speech starts.
                    _gesture = agreement_gesture(_reply_text)
                    if _gesture:
                        response["head_gesture"] = _gesture
        except Exception as _eye_e:
            log.warning(f"[EYES] mood colour failed: {_eye_e}")

        # The chat page's sidebar keeps every conversation; this turn joins
        # the one the page tagged it with (blue/server/routes/transcripts.py).
        _transcript_routes.record_turn(response, robot, user_name)

        return jsonify(response)
    except Exception as e:
        if _continuity_turn_started:
            try:
                _continuity_routes.cancel_turn()
            except Exception:
                _swallowed()
        print(f"[ERROR] Error: {e}")
        import traceback
        traceback.print_exc()
        return jsonify({"choices": [{"message": {"role": "assistant", "content": f"Error: {str(e)}"}}]}), 500
    finally:
        # Always release the preview subscriber, including on the error paths
        # above — otherwise the page sits on an open connection waiting for a
        # turn that already failed.
        try:
            _stream_routes.close_stream(_stream_id)
        except Exception:
            _swallowed()


# ===== Memory/health/stats/home/RAG endpoints ===== (routes live in blue/server/routes/system.py)

from blue.server.routes import continuity as _continuity_routes
_continuity_routes.register(app)

from blue.server.routes import system as _system_routes
_system_routes.register(app)

from blue.server.routes import transcripts as _transcript_routes
_transcript_routes.register(app)

from blue.server.routes import model as _model_routes   # the chat page's Speed panel
_model_routes.register(app)




if __name__ == "__main__":
    print("=" * 60)
    print("🎵💡 Blue AI Robot System - WITH MUSIC-LIGHT SYNC!")
    print("🔧 FIXED: Music controls now work from ANY window!")
    print("=" * 60)
    print(f"[NET] Listening on: http://127.0.0.1:{PROXY_PORT}")
    print(f"[TARGET] Forwarding to LM Studio: {LM_STUDIO_URL}")
    print(f"[DOC] Document storage: {DOCUMENTS_FOLDER}")
    print(f"[TOOL] Tools: {len(TOOLS)}")
    print("   • play_music (YouTube Music & Amazon Music) 🎵")
    print("     → AUTOMATICALLY syncs lights to match music vibe! 💡")
    print("   • control_music (pause, skip, volume) 🎵")
    print("     → FIXED: Now uses system-wide media keys!")
    print("     → Works from ANY window - no need to focus YouTube Music!")
    print("   • music_visualizer (dynamic light shows!) 🎨")
    print("   • control_lights (with 15 moods!) 💡")
    print("   • search_documents (RAG-powered) 📄")
    print("   • get_weather ⛅")
    print("   • web_search 🔍")
    print("   • search_scholar (academic journals + Laurier library) 🎓")
    print("   • get_paper (DOI/title lookup, citations, full-text links) 📖")
    print("   • read_paper (fetch & read full text via Laurier account) 📚")
    print("   • run_javascript 💻")
    print("   • create_document (save files) 📝")
    print("   • browse_website (fetch URLs) 🌐")
    print("   • read_gmail (check emails) 📧")
    print("   • send_gmail (send emails) 📧")
    print("=" * 60)

    # Try to initialize YouTube Music
    if init_youtube_music():
        print("\n🎵 YouTube Music Status: ✅ Ready!")
        print("   Note: Music controls use system media keys (no pyautogui needed)")
    else:
        print("\n🎵 YouTube Music Status: ⚠️ Not available")
        print("   To enable music: pip install ytmusicapi")

    if BRIDGE_IP and HUE_USERNAME:
        print(f"\n💡 Hue configured: Bridge at {BRIDGE_IP}")
        lights = get_hue_lights()
        if lights:
            print(f"✅ Found {len(lights)} light(s)")
    else:
        print("\n⚠️ Hue not configured. Run setup_hue.py!")

    # Document index housekeeping runs in the background so Flask can start
    # immediately. First-time PDF extraction + ChromaDB embedding can take
    # 30-90s and used to silently block server startup.
    index = load_document_index()
    doc_count = len(index.get('documents', []))
    print(f"\n📄 Document Manager:")
    print(f"   • {doc_count} document(s) indexed (rescan running in background)")
    print(f"   • Web interface: http://127.0.0.1:{PROXY_PORT}/documents")
    print(f"   • Storage: {DOCUMENTS_FOLDER}/")

    def _bg_index_housekeeping():
        try:
            cleanup_report = cleanup_document_index()
            rescan_report = rescan_documents_folder()
            new_count = len(load_document_index().get('documents', []))
            if (cleanup_report['dropped_camera'] or cleanup_report['dropped_missing']
                    or cleanup_report['dropped_duplicate'] or rescan_report['added']):
                print(
                    f"   [INDEX] housekeeping done: {new_count} indexed | "
                    f"+{rescan_report['added']} added, "
                    f"-{cleanup_report['dropped_camera']} camera, "
                    f"-{cleanup_report['dropped_missing']} missing, "
                    f"-{cleanup_report['dropped_duplicate']} dup",
                    flush=True,
                )
        except Exception as e:
            print(f"   [INDEX] background housekeeping failed: {e}", flush=True)

    import threading as _threading
    _threading.Thread(target=_bg_index_housekeeping, daemon=True, name="doc-index-rescan").start()

    # Start filesystem watcher so files dropped into DOCUMENTS_FOLDER while
    # the server runs are auto-indexed within ~1-2 seconds.
    start_document_watcher()

    # Start proactive heartbeat: scans the reminders DB every minute and
    # queues alerts for delivery on the next inbound turn from Ohbot.
    if PROACTIVE_QUEUE_AVAILABLE:
        blue_proactive.start()

    # Start the email auto-reply loop. Scans Blue's inbox for messages
    # addressed to him by name and answers them on his own, BCC'ing the
    # user on every reply. Disable with BLUE_EMAIL_AUTOREPLY_DISABLED=1.
    if globals().get("GMAIL_AVAILABLE", False) and os.environ.get("BLUE_EMAIL_AUTOREPLY_DISABLED") != "1":
        try:
            _start_email_autoreply_loop()
        except Exception as e:
            print(f"[AUTO-REPLY] could not start loop: {e}")

    # Check Gmail status
    if globals().get("GMAIL_AVAILABLE", False):

        print(f"\n📧 Gmail Integration:")
        print(f"   • Account: {GMAIL_USER_EMAIL}")
        if os.path.exists(GMAIL_TOKEN_FILE):
            print(f"   • Status: ✅ Authenticated")
        else:
            print(f"   • Status: ⚠️ Not authenticated yet")
            print(f"   • Run bluetools.py and use Gmail commands to authenticate")
    else:
        print(f"\n⚠️ Gmail not available. Install with:")
        print(f"   pip install google-auth google-auth-oauthlib google-api-python-client")

    print("\n✨ Example commands:")
    print("   🎵 'Play Bohemian Rhapsody by Queen' (lights auto-sync!)")
    print("   🎵 'Play some relaxing jazz music' (sets moonlight mood)")
    print("   🎵 'Play party music' (bright colorful lights!)")
    print("   🎵 'Pause the music' - NOW WORKS FROM OHBOT APP! ✅")
    print("   🎵 'Skip to next song' - Works from any window! ✅")
    print("   🎨 'Start a light show' / 'lights dance with music'")
    print("   💡 'Set the lights to sunset mood'")
    print("   📄 'What does my contract say about termination?'")
    print("   🔍 'Search for information about AI'")
    print("   📝 'Create a shopping list document for me'")
    print("   🌐 'Browse https://example.com and summarize it'")
    print("   📧 'Check my email' / 'Read my recent emails'")
    print("   📧 'Send an email to john@example.com about the meeting'")

    print("\n⭐ Music-Light Sync Features:")
    print("   • Auto mood detection: Jazz → moonlight, Party → colorful")
    print("   • Romantic music → soft romance lighting")
    print("   • Workout music → energizing bright whites")
    print("   • Dynamic visualizer with party/chill/pulse modes")
    print("   • Background thread for continuous light shows")

    print("\n🔧 FIX DETAILS:")
    print("   • Changed from application-specific shortcuts to system media keys")
    print("   • Uses pyautogui.press('playpause'), 'nexttrack', 'prevtrack'")
    print("   • These keys work globally regardless of window focus")
    print("   • No longer requires YouTube Music window to be active!")
    print("   • You can control music while using Ohbot app! ✅\n")

    # Start the Flask server. threaded=True so one slow/stuck request runs
    # on its own (daemon) thread instead of blocking the main thread — that
    # keeps the server responsive to other requests and, crucially, keeps
    # Ctrl+C working even if a request hangs.
    # Bind to all interfaces by default so phones/laptops can reach Blue
    # (remote requests are gated by the password in _require_remote_auth;
    # localhost stays ungated for the Ohbot client). Override with BLUE_HOST.
    _bind_host = os.environ.get("BLUE_HOST", "0.0.0.0")
    print(f"[NET] Binding to {_bind_host}:{PROXY_PORT} (remote access requires the password)")
    try:
        from waitress import serve
    except ImportError:
        print("[NET] Waitress is not installed; using Flask's local/LAN development server")
        app.run(host=_bind_host, port=PROXY_PORT, debug=False, threaded=True)
    else:
        print("[NET] Serving with Waitress")
        serve(app, host=_bind_host, port=PROXY_PORT, threads=8)


# --- Image/document upload endpoints --- (routes live in blue/server/routes/documents.py;
# registered HERE so that under `python bluetools.py` they still only register
# after app.run() returns, exactly like the original module-level defs did)
_documents_routes.register_uploads(app)




# ===== Facebook OAuth Callback =====
@app.route("/facebook/callback")
def facebook_callback():
    """Handle Facebook OAuth callback"""
    # Everything shown on these pages comes from the query string or from
    # Facebook, and the pages are served from Blue's own origin, where the
    # browser is already trusted: /facebook/callback?error=<script>… ran
    # whatever a link put there (found 2026-11-16). All of it is escaped.
    from markupsafe import escape as _esc
    code = request.args.get('code')
    error = request.args.get('error')

    if error:
        return f"""
        <html>
        <head><title>Facebook Authentication Failed</title></head>
        <body style="font-family: Arial, sans-serif; padding: 40px;">
            <h1 style="color: #e74c3c;">Authentication Failed</h1>
            <p>Error: {_esc(error)}</p>
            <p>Description: {_esc(request.args.get('error_description', 'Unknown error'))}</p>
            <p><a href="/">Return to Home</a></p>
        </body>
        </html>
        """

    if not code:
        return """
        <html>
        <head><title>Facebook Authentication</title></head>
        <body style="font-family: Arial, sans-serif; padding: 40px;">
            <h1 style="color: #f39c12;">Missing Authorization Code</h1>
            <p>No authorization code received from Facebook.</p>
            <p><a href="/">Return to Home</a></p>
        </body>
        </html>
        """

    try:
        from blue.tools import get_facebook_integration
        integration = get_facebook_integration()
        result = integration.complete_authentication(code)

        if result.get('status') == 'success':
            user_info = result.get('user', {})
            pages = result.get('pages', [])

            pages_html = ""
            if pages:
                pages_html = "<h3>Connected Pages:</h3><ul>"
                for page in pages:
                    pages_html += f"<li>{_esc(page.get('name'))} (ID: {_esc(page.get('id'))})</li>"
                pages_html += "</ul>"

            return f"""
            <html>
            <head><title>Facebook Connected</title></head>
            <body style="font-family: Arial, sans-serif; padding: 40px;">
                <h1 style="color: #27ae60;">✓ Successfully Connected to Facebook</h1>
                <p>Authenticated as: <strong>{_esc(user_info.get('name'))}</strong></p>
                <p>Email: {_esc(user_info.get('email'))}</p>
                {pages_html}
                <p style="margin-top: 20px;">You can now use Blue to post to Facebook!</p>
                <p><a href="/">Return to Home</a></p>
            </body>
            </html>
            """
        else:
            error_msg = result.get('error', 'Unknown error')
            return f"""
            <html>
            <head><title>Authentication Error</title></head>
            <body style="font-family: Arial, sans-serif; padding: 40px;">
                <h1 style="color: #e74c3c;">Authentication Error</h1>
                <p>Error: {_esc(error_msg)}</p>
                <p><a href="/">Return to Home</a></p>
            </body>
            </html>
            """

    except Exception as e:
        return f"""
        <html>
        <head><title>Error</title></head>
        <body style="font-family: Arial, sans-serif; padding: 40px;">
            <h1 style="color: #e74c3c;">Unexpected Error</h1>
            <p>Error: {_esc(str(e))}</p>
            <p><a href="/">Return to Home</a></p>
        </body>
        </html>
        """


# The server is started by run.py, which imports this module.

# Start the email auto-reply loop at MODULE-LOAD time. The same call
# also exists inside `if __name__ == "__main__":` further up, but the
# external launcher imports bluetools rather than running it directly,
# so that block is skipped. _start_email_autoreply_loop() is idempotent
# (guards on _EMAIL_AUTOREPLY_THREAD), so the duplicate call when
# bluetools IS run directly is a no-op.
try:
    if GMAIL_AVAILABLE and os.environ.get("BLUE_EMAIL_AUTOREPLY_DISABLED") != "1":
        _start_email_autoreply_loop()
except Exception as _autoreply_err:
    print(f"[AUTO-REPLY] could not start loop: {_autoreply_err}", flush=True)


# === Enhanced conversational de-duplication ===
def polish_response_for_conversation(response: str, conversation_messages: List[Dict]) -> str:
    """Post-process LLM responses to sound more conversational and less repetitive.

    - Cleans artifacts and extra whitespace
    - Removes obviously duplicated sentences
    - Softens robotic disclaimers ("As an AI...")
    - Avoids reusing recent filler phrases across turns
    - Shortens responses that are near-duplicates of recent replies
    - Optionally adds a light conversational opener when things sound stiff
    """
    if not response:
        return ""

    cleaned = clean_response_text(response)

    import re as _re
    import random as _random

    disclaimers = [
        "as an ai language model",
        "as a language model",
        "as an ai",
        "i am an ai assistant",
        "i'm an ai assistant",
    ]
    lowered = cleaned.lower()
    for d in disclaimers:
        if d in lowered:
            parts = _re.split(r'(?<=[.!?])\s+', cleaned)
            parts = [p for p in parts if d not in p.lower()]
            cleaned = " ".join(parts).strip()
            lowered = cleaned.lower()
            break

    # Remove exact duplicate sentences within this response
    sentences = _re.split(r'(?<=[.!?])\s+', cleaned)
    seen = set()
    unique_sentences = []
    for s in sentences:
        key = s.strip().lower()
        if key and key not in seen:
            seen.add(key)
            unique_sentences.append(s)
    shortened = " ".join(unique_sentences).strip()

    previous_phrases = []
    conv_state = None
    try:
        conv_state = get_conversation_state()
        if hasattr(conv_state, "recent_phrases"):
            previous_phrases = [p.strip().lower() for p in conv_state.recent_phrases]
    except Exception:
        conv_state = None

    if previous_phrases:
        sentences2 = _re.split(r'(?<=[.!?])\s+', shortened)
        sentences_no_repeat = []
        for s in sentences2:
            key = s.strip().lower()
            if not key:
                continue
            if key in previous_phrases:
                continue
            sentences_no_repeat.append(s)
        if sentences_no_repeat:
            shortened = " ".join(sentences_no_repeat).strip()

    try:
        history_check = check_response_against_history(shortened, conversation_messages)
        if history_check.get("is_duplicate"):
            parts = _re.split(r'(?<=[.!?])\s+', shortened)
            shortened = " ".join(parts[:2]).strip()
    except Exception:
        _swallowed()

    # No injected openers. "Alright —/Got it —/Okay —" claimed an
    # acknowledgement of nothing and lower-cased what followed: "Okay — i am
    # Blue, Alex Levant's robot companion" (36 logged replies).
    final_text = shortened.strip()

    try:
        if conv_state is not None and hasattr(conv_state, "recent_phrases"):
            new_phrases = [
                s.strip() for s in _re.split(r'(?<=[.!?])\s+', final_text) if s.strip()
            ]
            conv_state.recent_phrases.extend(new_phrases)
            if len(conv_state.recent_phrases) > 30:
                conv_state.recent_phrases = conv_state.recent_phrases[-30:]
    except Exception:
        _swallowed()

    return final_text
