"""The household's own details, in one file that stays out of git.

Email addresses, which tailnet device belongs to whom, the secure address of
the chat page and the extra names the duet must not air used to be written
into the code in six places. A new iPad meant a code change (the pinned one
had dropped off the tailnet unnoticed), and every copy of the code carried
the addresses.

They live in data/household.json now (data/ is not tracked). Copy
household.example.json from the repo root to start one. Every key is
optional; a missing file or key gives the safe empty value: no address is
trusted as the owner's, no device is anyone's in particular.

Environment variables that already existed still win over the file:
BLUE_OWNER_EMAILS, BLUE_OWN_EMAIL, BLUE_REMINDER_EMAIL, BLUE_LAN_ACCESS.
BLUE_HOUSEHOLD_FILE points somewhere else (the tests use their own).
"""

from __future__ import annotations

import copy
import json
import os
import threading
from typing import Any, Dict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PATH = os.path.join(ROOT, "data", "household.json")

DEFAULTS: Dict[str, Any] = {
    # Blue's own mailbox (the Gmail account his token opens).
    "blue_email": "",
    # The addresses that get Blue's full tools by email. The first, sorted,
    # is where "email it to me" goes.
    "owner_emails": [],
    # Every email Blue sends is BCC'd here: the owner's audit copy.
    "bcc_email": "",
    # Reminder emails; empty means the BCC address.
    "reminder_email": "",
    # Tailscale address -> the person using that device (a chat-only user).
    "tailscale_ip_owner": {},
    # The HTTPS address the chat page sends a phone to for the microphone.
    "secure_url": "",
    # Whether devices on the home Wi-Fi may sign in (see _lan_access_allowed).
    "lan_access": True,
    # Names the duet must never put on air, on top of the built-in family list.
    "private_names": [],
    # Contact in the User-Agent sent to Wikipedia, which asks for one.
    "wiki_contact": "",
}

_lock = threading.Lock()
_cache: Dict[str, Any] = {"path": None, "mtime": None, "data": None, "problem": ""}


def path() -> str:
    return os.environ.get("BLUE_HOUSEHOLD_FILE") or DEFAULT_PATH


def load() -> Dict[str, Any]:
    """The settings, defaults filled in. Re-read when the file changes."""
    where = path()
    try:
        mtime = os.path.getmtime(where)
    except OSError:
        mtime = None
    with _lock:
        if _cache["path"] == where and _cache["mtime"] == mtime and _cache["data"]:
            return copy.deepcopy(_cache["data"])
        data = copy.deepcopy(DEFAULTS)
        problem = ""
        if mtime is None:
            problem = "missing"
        else:
            try:
                with open(where, encoding="utf-8") as handle:
                    found = json.load(handle)
                if not isinstance(found, dict):
                    raise ValueError("not a JSON object")
                for key, value in found.items():
                    if key in DEFAULTS and isinstance(value, type(DEFAULTS[key])):
                        data[key] = value
            except Exception as exc:
                problem = f"unreadable ({exc})"
        _cache.update(path=where, mtime=mtime, data=data, problem=problem)
        return copy.deepcopy(data)


def get(key: str) -> Any:
    return load()[key]


def status() -> str:
    """'' when the file was read, else what is wrong with it."""
    load()
    return _cache["problem"]


def _env_list(name: str):
    raw = os.environ.get(name)
    if raw is None:
        return None
    return [a.strip().lower() for a in raw.split(",") if a.strip()]


def owner_emails() -> set:
    """BLUE_OWNER_EMAILS replaces the file's list (it does not extend it)."""
    listed = _env_list("BLUE_OWNER_EMAILS")
    if listed is None:
        listed = [str(a).strip().lower() for a in get("owner_emails") if str(a).strip()]
    return set(listed)


def blue_email() -> str:
    return (os.environ.get("BLUE_OWN_EMAIL") or get("blue_email")).strip()


def bcc_email() -> str:
    return str(get("bcc_email")).strip()


def reminder_email() -> str:
    """BLUE_REMINDER_EMAIL='' switches reminder emails off."""
    if "BLUE_REMINDER_EMAIL" in os.environ:
        return os.environ["BLUE_REMINDER_EMAIL"].strip()
    return (str(get("reminder_email")).strip() or bcc_email())


def lan_access() -> bool:
    env = os.environ.get("BLUE_LAN_ACCESS")
    if env is not None:
        return env.strip().lower() not in ("0", "false", "no", "off")
    return bool(get("lan_access"))


def summary() -> str:
    """One line for the start-up report. Names nothing personal."""
    problem = status()
    if problem:
        return (f"   ⚠️  Household settings: data/household.json {problem}; "
                "nobody is trusted as the owner by email "
                "(copy household.example.json to start one)")
    data = load()
    return (f"   ✅ Household settings: {len(owner_emails())} owner address(es), "
            f"{len(data['tailscale_ip_owner'])} named device(s), "
            f"LAN sign-in {'on' if lan_access() else 'off'}")
