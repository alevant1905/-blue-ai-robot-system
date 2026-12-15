"""Where Blue's console output and swallowed errors end up.

Everything Blue reports about a turn goes through print(): [MEMORY], [TRIM],
[SANITIZE], [LM] and the rest. Those lines lived only in the console window
and were gone when it closed, so after a restart the first question about any
bug ("what did the log say?") had no answer. install_console_log() copies the
console into data/logs/blue.log, timestamped and rotated by size.

About a hundred places catch an exception and carry on with `pass`. Often
that is right (a best-effort cleanup, an optional extra), but it also hid
real failures. swallowed() records the exception being handled, with its
traceback, in data/logs/swallowed.log - once a minute per place, so a loop
cannot flood it - and changes nothing else about what the code does.

Nothing is written until run.py calls install_console_log(): importing Blue
in a test or a script leaves the log folder alone.
"""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import threading
import time
import traceback
from typing import Dict, Optional

LOG_DIR = os.path.join("data", "logs")
CONSOLE_LOG = "blue.log"
SWALLOWED_LOG = "swallowed.log"
MAX_BYTES = 5 * 1024 * 1024
BACKUPS = 10                 # blue.log + 10 older = at most ~55 MB
SWALLOW_REPEAT_SECONDS = 60

_lock = threading.Lock()
_installed: Dict[str, object] = {}
_last_logged: Dict[str, float] = {}
_counts: Dict[str, int] = {}


def _rotating(path: str, fmt: str) -> logging.Handler:
    handler = logging.handlers.RotatingFileHandler(
        path, maxBytes=MAX_BYTES, backupCount=BACKUPS, encoding="utf-8",
        delay=True)
    handler.setFormatter(logging.Formatter(fmt, "%Y-%m-%d %H:%M:%S"))
    return handler


class _Tee:
    """A console stream that also hands each complete line to a logger.

    The console gets every write as before, first. Lines are collected per
    thread, because print() writes the text and the newline separately and
    eight Waitress threads print at once.
    """

    def __init__(self, stream, logger: logging.Logger, level: int):
        self._stream = stream
        self._logger = logger
        self._level = level
        self._partial = threading.local()

    def write(self, text):
        written = self._stream.write(text)
        try:
            pending = getattr(self._partial, "text", "") + str(text)
            *lines, rest = pending.split("\n")
            self._partial.text = rest
            for line in lines:
                if line.strip():
                    self._logger.log(self._level, line.rstrip("\r"))
        except Exception:
            # The log must never be the reason a print fails.
            self._partial.text = ""
        return written

    def flush(self):
        return self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


def install_console_log(log_dir: Optional[str] = None) -> str:
    """Copy stdout and stderr into a rotating blue.log, and switch on the
    swallowed-error log. Returns the console log's path. Idempotent."""
    with _lock:
        if "console" in _installed:
            return str(_installed["console"])
        folder = log_dir or LOG_DIR
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, CONSOLE_LOG)

        console = logging.getLogger("blue.console")
        console.propagate = False
        console.setLevel(logging.INFO)
        console.addHandler(_rotating(path, "%(asctime)s %(message)s"))
        sys.stdout = _Tee(sys.stdout, console, logging.INFO)
        sys.stderr = _Tee(sys.stderr, console, logging.WARNING)

        swallowed_log = logging.getLogger("blue.swallowed")
        swallowed_log.propagate = False
        swallowed_log.setLevel(logging.INFO)
        swallowed_log.addHandler(_rotating(os.path.join(folder, SWALLOWED_LOG),
                                           "%(asctime)s %(message)s"))
        _installed["console"] = path
        _installed["swallowed"] = swallowed_log
        _installed["dir"] = folder
        return path


EVENT_MAX_BYTES = 20 * 1024 * 1024


def record_event(stream: str, fields: Dict[str, object]) -> None:
    """Append one JSON line to data/logs/<stream>.jsonl, once the logs are on.

    For counting things over weeks (which reply guards fire, for one), where
    a line in blue.log would be lost among everything else. Past 20 MB the
    file is moved to <stream>.jsonl.1 and a new one started. Never raises.
    """
    try:
        import json
        folder = _installed.get("dir")
        if not folder or not stream.replace("_", "").isalnum():
            return
        path = os.path.join(str(folder), f"{stream}.jsonl")
        line = json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **fields},
                          ensure_ascii=False, default=str)
        with _lock:
            if os.path.exists(path) and os.path.getsize(path) > EVENT_MAX_BYTES:
                os.replace(path, path + ".1")
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
    except Exception:
        return


def enable_crash_log(log_dir: Optional[str] = None) -> str:
    """Send faulthandler's dump of every thread's stack to crash.log.

    A fault inside a C extension kills the process with no Python traceback.
    faulthandler (switched on in bluetools) prints the stacks to the console
    on the way down, where they were lost with the window; here they stay.
    """
    import faulthandler
    with _lock:
        if "crash" in _installed:
            return str(_installed["crash_path"])
        folder = log_dir or LOG_DIR
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "crash.log")
        # Kept open for the life of the process: faulthandler writes to the
        # file descriptor directly when the process is already dying.
        handle = open(path, "a", encoding="utf-8")
        handle.write(f"\n=== Blue started {time.strftime('%Y-%m-%d %H:%M:%S')} "
                     f"(pid {os.getpid()}) ===\n")
        handle.flush()
        faulthandler.enable(file=handle, all_threads=True)
        _installed["crash"] = handle
        _installed["crash_path"] = path
        return path


def swallowed(note: str = "", _depth: int = 1) -> None:
    """Record the exception being handled, then let the caller carry on.

    Call it where `pass` used to be in an `except` block. Does nothing
    outside one, and never raises. `_depth` is for a wrapper that calls it
    on its caller's behalf (see swallowed_if_loaded).
    """
    try:
        kind, value, tb = sys.exc_info()
        if kind is None:
            return
        frame = sys._getframe(_depth)
        site = f"{os.path.basename(frame.f_code.co_filename)}:{frame.f_lineno}"
        now = time.monotonic()
        with _lock:
            _counts[site] = _counts.get(site, 0) + 1
            last = _last_logged.get(site)
            if last is not None and now - last < SWALLOW_REPEAT_SECONDS:
                return
            if len(_last_logged) > 5000:
                _last_logged.clear()
            _last_logged[site] = now
            logger = _installed.get("swallowed")
        if logger is None:
            return
        where = f"{frame.f_code.co_name} ({site})"
        detail = "".join(traceback.format_exception(kind, value, tb)).rstrip()
        logger.info("%s in %s%s\n%s", kind.__name__, where,
                    f" - {note}" if note else "", detail)
    except Exception:
        return


def swallowed_counts() -> Dict[str, int]:
    """How often each place has swallowed an error since start-up."""
    with _lock:
        return dict(_counts)
