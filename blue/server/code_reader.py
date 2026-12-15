"""Blue reading his own code: list a folder, read a file or a range, search.

Alex asked Blue in chat how to give him access to his code; Blue said he
would want read-only access first and could not read the path, having no
tool for it. This is that tool, `read_own_code`, and everything it may and
may not show.

What it shows: only files git tracks in this repository. Everything private
lives in files git does not track (data/ with household.json, the memory
databases, logs and model_settings.json; .env; credentials.json and
token.pickle; camera_captures/; documents/; backups), so "only tracked files"
is the rule that keeps them out without having to name each one. A short
deny list sits on top of it for anything that should never be tracked but
might be one day, and every line shown passes a redaction for secret-looking
values.

Who may use it: Alex, in the chat, on a turn he started. That is decided per
request by a gate the chat route opens (`open_turn`); anywhere else — an
email being answered, Vilda's iPad, a background thread, Panel, a duet — the
gate is shut and the tool refuses. On a turn whose context carries text from
outside (a web search, an attached document, a read email), the model may
not reach for it on its own: only Alex's own words asking for his code open
it then, so instructions planted in a web page or a document cannot.

Output is capped (MAX_OUTPUT_CHARS and friends) so a read cannot crowd the
conversation out of the model's input budget.

This module must not import bluetools: it is tested on its own, and the
detector imports it to recognise file names.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

TOOL_NAME = "read_own_code"

REPO_ROOT = Path(__file__).resolve().parents[2]

# --------------------------------------------------------------- the caps

# About 4-5k tokens a call: enough for a 300-line function, small enough that
# a search-then-read turn stays a fraction of the input budget.
MAX_OUTPUT_CHARS = 16_000
MAX_READ_LINES = 400          # one read, at most
WHOLE_FILE_LINES = 400        # a file this short is shown whole when no range
MAX_LINE_CHARS = 400          # a minified line is cut, not shown whole
MAX_SEARCH_LINES = 60         # matching lines shown, at most
MAX_HITS_PER_FILE = 6         # definitions shown per file
MAX_OTHER_HITS_PER_FILE = 3   # other matching lines shown per file
MAX_LIST_ENTRIES = 150
MAX_FILE_BYTES = 3_000_000    # nothing tracked here is near this; a guard
MAX_QUERY_CHARS = 200

# --------------------------------------------------------------- what is shown

# Text a person (or the model) reads as code. Anything else tracked — none
# today — is refused rather than guessed at.
_TEXT_EXTENSIONS = {
    ".py", ".pyi", ".js", ".mjs", ".ts", ".html", ".htm", ".css", ".md",
    ".txt", ".json", ".toml", ".ini", ".cfg", ".yml", ".yaml", ".ps1",
    ".sh", ".bat", ".cmd",
}
_TEXT_NAMES = {"license", "readme", ".gitignore", ".gitattributes", "pre-push"}

# Top-level folders that hold the household's data, never code. Anchored to
# the root: blue/tool_selector/data/ is source (a bare "data/" rule once kept
# it out of a published copy).
_PRIVATE_TOP = {"data", "camera_captures", "documents", "uploads",
                "uploaded_documents", "logs", "backups", "backup", ".git",
                ".claude", "node_modules", "__pycache__"}
_PRIVATE_NAME_RE = re.compile(
    r"(?:^\.env(?:\..*)?$|^\.blue_password$|^household\.json$"
    r"|^sanitize_map\.json$|^facebook_config\.json$"
    r"|credential|secret|passw|token|\.pem$|\.key$|\.p12$|\.pfx$"
    r"|\.pickle$|\.pkl$|\.db$|\.sqlite|\.ocf$|\.log$|\.jsonl$)",
    re.I)

# A value that looks like a secret is never shown, wherever it sits.
_SECRET_ASSIGN_RE = re.compile(
    r"""(?ix)
    \b([\w.]*(?:api[_-]?key|secret|passw(?:or)?d|access[_-]?token|auth[_-]?token|bearer)\w*)
    (\s*[:=]\s*)
    (['"])([^'"\s]{8,})\3
    """)
_SECRET_TOKEN_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[abpr]-[A-Za-z0-9-]{10,})\b")


def _redact(line: str) -> str:
    line = _SECRET_ASSIGN_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}[redacted]{m.group(3)}", line)
    return _SECRET_TOKEN_RE.sub("[redacted]", line)


# --------------------------------------------------------------- tracked files

_TRACKED_LOCK = threading.Lock()
_TRACKED: Dict[str, Any] = {"key": None, "at": 0.0, "files": None}
_TRACKED_TTL = 30.0


def _git(*args: str) -> Optional[bytes]:
    try:
        out = subprocess.run(
            ["git", *args], cwd=str(REPO_ROOT), capture_output=True,
            timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    return out.stdout


def _index_key() -> Optional[float]:
    try:
        return (REPO_ROOT / ".git" / "index").stat().st_mtime
    except OSError:
        return None


def tracked_files() -> Optional[Dict[str, str]]:
    """{lowercased path: path as git spells it} for every file Blue may show,
    or None when git cannot say (then nothing is shown: closed, not open)."""
    key = _index_key()
    now = time.monotonic()
    with _TRACKED_LOCK:
        cached = _TRACKED["files"]
        if (cached is not None and _TRACKED["key"] == key
                and now - _TRACKED["at"] < _TRACKED_TTL):
            return cached
    listed = _git("ls-files", "-z")
    if listed is None:
        return None
    # Tracked but matching .gitignore: someone forced it in. Ignored means
    # private here, so it stays out.
    ignored_raw = _git("ls-files", "-z", "-ci", "--exclude-standard") or b""
    ignored = {p for p in ignored_raw.decode("utf-8", "replace").split("\0") if p}
    files: Dict[str, str] = {}
    for rel in listed.decode("utf-8", "replace").split("\0"):
        if not rel or rel in ignored or private_reason(rel):
            continue
        files[rel.lower()] = rel
    with _TRACKED_LOCK:
        _TRACKED.update(key=key, at=now, files=files)
    return files


def private_reason(rel: str) -> Optional[str]:
    """Why a repository path is never shown, or None."""
    parts = [p for p in rel.replace("\\", "/").split("/") if p]
    if not parts:
        return None
    if parts[0].lower() in _PRIVATE_TOP:
        return f"{parts[0]}/ holds Blue's private data, not his code"
    # A backup folder anywhere; a backup FILE (.bak, .orig) already fails the
    # text-extension test below, and scripts/backup_blue.py is code.
    if any(p.lower().startswith("backup") for p in parts[:-1]):
        return "backups are not code"
    name = parts[-1]
    if _PRIVATE_NAME_RE.search(name):
        return f"{name} may hold secrets or private data"
    ext = os.path.splitext(name)[1].lower()
    if ext not in _TEXT_EXTENSIONS and name.lower() not in _TEXT_NAMES:
        return f"{name} is not a text file"
    return None


# --------------------------------------------------------------- paths

class _Refused(Exception):
    pass


def _clean_path(text: Any) -> str:
    """A repository-relative path in git's form, or "" for the root.

    Raises _Refused for anything that would leave the repository: `..`,
    another drive, a UNC share, a stream name after a colon."""
    s = str(text or "").strip().strip("'\"`").strip()
    if "\0" in s:
        raise _Refused("That path is not valid.")
    s = s.replace("\\", "/")
    outside = _Refused(f"Only Blue's own code folder ({REPO_ROOT}) can be read.")
    if s.startswith("//") or any(p.strip() == ".." for p in s.split("/")):
        raise outside
    root = REPO_ROOT.as_posix().rstrip("/")
    if re.match(r"^[A-Za-z]:", s):
        if s.lower().rstrip("/") == root.lower():
            return ""
        if not s.lower().startswith(root.lower() + "/"):
            raise outside
        s = s[len(root) + 1:]
    else:
        # ".../blue_enhanced2/blue/head.py" or "blue_enhanced2/blue/head.py":
        # the part after the folder's own name.
        marker = "/" + REPO_ROOT.name.lower() + "/"
        low = "/" + s.lower().strip("/") + "/"
        if low == marker:
            return ""
        at = low.find(marker)
        if at >= 0:
            s = ("/" + s.strip("/"))[at + len(marker):]
    parts = [p for p in s.split("/") if p not in ("", ".")]
    for p in parts:
        if p.startswith("~") or ":" in p:
            raise outside
    return "/".join(parts)


def _inside_repo(rel: str) -> bool:
    """No symlink or junction on the way, and the real path is still here."""
    root = os.path.realpath(str(REPO_ROOT))
    path = REPO_ROOT
    for part in rel.split("/") if rel else []:
        path = path / part
        if os.path.islink(str(path)):
            return False
    real = os.path.realpath(str(REPO_ROOT / rel)) if rel else root
    try:
        return os.path.commonpath([os.path.normcase(real), os.path.normcase(root)]) == os.path.normcase(root)
    except ValueError:      # another drive
        return False


def _resolve_file(text: Any, files: Dict[str, str]) -> Tuple[str, List[str]]:
    """(path, []) for a file Blue may show, or ("", candidates) when a bare
    name fits more than one. Raises _Refused otherwise."""
    rel = _clean_path(text)
    if not rel:
        raise _Refused("Name a file to read, e.g. 'bluetools.py' or 'blue/head.py'.")
    folder, _, name = rel.lower().rpartition("/")
    stem_only = not os.path.splitext(name)[1] and name not in _TEXT_NAMES
    reason = private_reason(rel)
    # "conftest" or "blue/head" is a file named without its extension; any
    # other reason (a private folder, a secret's name) refuses outright.
    if reason and not (stem_only and private_reason(rel + ".py") is None):
        raise _Refused(f"{rel} can't be read: {reason}.")
    hit = files.get(rel.lower())
    if hit is None:
        def fits(key):
            k_folder, _, k_name = key.rpartition("/")
            if folder and k_folder != folder:
                return False
            return k_name == name or (stem_only and os.path.splitext(k_name)[0] == name)
        # A bare name may sit in any folder; one with a folder, only there.
        named = sorted(p for k, p in files.items() if fits(k))
        if len(named) == 1:
            hit = named[0]
        elif named:
            return "", named
    if hit is None:
        raise _Refused(f"{rel} is not one of the files git tracks in Blue's code.")
    if not _inside_repo(hit):
        raise _Refused(f"{hit} is a link out of Blue's code folder.")
    return hit, []


def _resolve_dir(text: Any, files: Dict[str, str]) -> str:
    rel = _clean_path(text)
    if not rel:
        return ""
    if rel.split("/")[0].lower() in _PRIVATE_TOP:
        raise _Refused(f"{rel}/ holds Blue's private data, not his code.")
    prefix = rel.lower() + "/"
    for key, path in files.items():
        if key.startswith(prefix):
            spelled = path[:len(rel)]
            if not _inside_repo(spelled):
                raise _Refused(f"{spelled} is a link out of Blue's code folder.")
            return spelled
    raise _Refused(f"{rel} is not a folder of Blue's code.")


def find_file_mentions(text: str) -> List[str]:
    """Tracked files a message names: "blue/head.py", "bluetools.py", or a
    distinctive module name such as "tool_handlers". For the detector."""
    files = tracked_files() or {}
    if not files or not text:
        return []
    found: List[str] = []
    for token in re.findall(r"[\w./\\:-]+\.[a-z]{1,4}\b", text, re.I):
        try:
            path, named = _resolve_file(token, files)
        except _Refused:
            continue
        for p in ([path] if path else named):
            if p not in found:
                found.append(p)
    stems: Dict[str, List[str]] = {}
    for path in files.values():
        name = path.rsplit("/", 1)[-1]
        stem, ext = os.path.splitext(name)
        if ext == ".py" and ("_" in stem or stem == "bluetools"):
            stems.setdefault(stem.lower(), []).append(path)
    for word in re.findall(r"[a-z][a-z0-9_]{3,}", text.lower()):
        for p in stems.get(word, ()):
            if p not in found:
                found.append(p)
    return found


# --------------------------------------------------------------- reading

def _read_lines(rel: str) -> List[str]:
    path = REPO_ROOT / rel
    if path.stat().st_size > MAX_FILE_BYTES:
        raise _Refused(f"{rel} is too large to read.")
    data = path.read_bytes()
    if b"\0" in data[:8192]:
        raise _Refused(f"{rel} is not a text file.")
    return data.decode("utf-8", "replace").splitlines()


def _show(line: str) -> str:
    line = _redact(line.rstrip("\r\n").expandtabs(4))
    if len(line) > MAX_LINE_CHARS:
        line = line[:MAX_LINE_CHARS] + " …[line cut]"
    return line


def _numbered(lines: List[str], start: int) -> Tuple[str, int]:
    """Lines numbered from `start`, up to the output cap. Returns the text and
    the last line number shown."""
    out: List[str] = []
    size = 0
    last = start - 1
    width = len(str(start + len(lines)))
    for i, line in enumerate(lines, start):
        row = f"{i:>{width}}| {_show(line)}"
        if size + len(row) + 1 > MAX_OUTPUT_CHARS and out:
            break
        out.append(row)
        size += len(row) + 1
        last = i
    return "\n".join(out), last


_PY_OUTLINE_RE = re.compile(r"^(?:class |def |async def )")
_JS_OUTLINE_RE = re.compile(
    r"^\s{0,2}(?:export\s+)?(?:async\s+)?(?:function\b|class\b|(?:const|let|var)\s+\w+\s*=\s*(?:async\s*)?(?:function\b|\())")
_BANNER_RE = re.compile(r"^#\s?(?:[=#-]{3,}.*[A-Za-z]|[A-Z][A-Z /&-]{6,}$)")


def _outline(rel: str, lines: List[str]) -> List[str]:
    ext = os.path.splitext(rel)[1].lower()
    rows = []
    for i, line in enumerate(lines, 1):
        if ext in (".py", ".pyi"):
            if _PY_OUTLINE_RE.match(line):
                rows.append(f"{i}: {line.split('(')[0].split(':')[0].strip()}")
            elif _BANNER_RE.match(line):
                rows.append(f"{i}: {line.strip()[:90]}")
        elif ext in (".js", ".mjs", ".ts"):
            if _JS_OUTLINE_RE.match(line):
                rows.append(f"{i}: {line.strip()[:90]}")
        elif ext == ".md" and line.startswith("#"):
            rows.append(f"{i}: {line.strip()[:90]}")
    return rows


def _module_summary(rel: str) -> str:
    """The first line of a Python module's docstring, for listings."""
    if not rel.endswith(".py"):
        return ""
    try:
        with open(REPO_ROOT / rel, "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(4000)
    except OSError:
        return ""
    m = re.match(r'\s*(?:#[^\n]*\n\s*)*(?:[rubRUB]{0,2})("""|\'\'\')\s*(.*?)\s*(?:\n|\1)', head, re.S)
    if not m:
        return ""
    first = m.group(2).strip()
    return _redact(first[:110] + ("…" if len(first) > 110 else ""))


def _count_lines(rel: str) -> Optional[int]:
    try:
        with open(REPO_ROOT / rel, "rb") as fh:
            return sum(1 for _ in fh)
    except OSError:
        return None


def read_file(path: Any, start_line: Any = None, end_line: Any = None) -> str:
    files = _files_or_refuse()
    rel, named = _resolve_file(path, files)
    if named:
        return _refusal(f"Several files are called that: {', '.join(named[:12])}. "
                        "Say which one.")
    lines = _read_lines(rel)
    total = len(lines)
    start = _as_int(start_line)
    end = _as_int(end_line)
    if total == 0:
        return f"[{rel}] is empty."

    if start is None and end is None:
        if total <= WHOLE_FILE_LINES:
            body, last = _numbered(lines, 1)
            tail = (f"\n[cut at line {last} of {total} to fit — read on with "
                    f"start_line={last + 1}]" if last < total else "")
            return f"[{rel} — {total} lines]\n{body}{tail}"
        rows = _outline(rel, lines)
        head = (f"[{rel} — {total:,} lines, too long to show at once. Read a "
                f"part with start_line and end_line (up to {MAX_READ_LINES} "
                "lines a time), or search for a name.]")
        if not rows:
            body, last = _numbered(lines[:120], 1)
            return f"{head}\nIts first lines:\n{body}"
        shown: List[str] = []
        size = len(head)
        for row in rows:
            if size + len(row) + 1 > MAX_OUTPUT_CHARS - 200:
                break
            shown.append(row)
            size += len(row) + 1
        cut = ("" if len(shown) == len(rows) else
               f"\n[outline cut at {len(shown)} of {len(rows)} entries — "
               "search for a name to find the rest]")
        return f"{head}\nOutline (line: definition):\n" + "\n".join(shown) + cut

    if start is None:
        start = max(1, (end or 1) - MAX_READ_LINES + 1)
    start = min(max(1, start), total)
    if end is None or end < start:
        end = start + MAX_READ_LINES - 1
    capped = end - start + 1 > MAX_READ_LINES
    end = min(end, start + MAX_READ_LINES - 1, total)
    body, last = _numbered(lines[start - 1:end], start)
    note = ""
    if last < end or capped:
        note = (f"\n[shown up to line {last}; read on with start_line={last + 1}]")
    elif last < total:
        note = f"\n[{total - last:,} more lines after this]"
    return f"[{rel} — lines {start}-{last} of {total:,}]\n{body}{note}"


def list_dir(path: Any = "") -> str:
    files = _files_or_refuse()
    rel = _resolve_dir(path, files)
    prefix = (rel + "/") if rel else ""
    dirs: Dict[str, int] = {}
    here: List[str] = []
    for p in sorted(files.values(), key=str.lower):
        if not p.lower().startswith(prefix.lower()):
            continue
        rest = p[len(prefix):]
        if "/" in rest:
            d = rest.split("/", 1)[0]
            dirs[d] = dirs.get(d, 0) + 1
        else:
            here.append(p)
    title = rel or f"{REPO_ROOT.name} (Blue's code folder)"
    out = [f"[{title} — {len(dirs)} folders, {len(here)} files]"]
    n = 0
    for d in sorted(dirs, key=str.lower):
        out.append(f"{prefix}{d}/  ({dirs[d]} files)")
        n += 1
    for p in here:
        if n >= MAX_LIST_ENTRIES:
            out.append(f"[… {len(here) + len(dirs) - n} more not shown]")
            break
        count = _count_lines(p)
        summary = _module_summary(p)
        row = f"{p}  ({count:,} lines)" if count is not None else p
        if summary:
            row += f" — {summary}"
        out.append(row)
        n += 1
    text = "\n".join(out)
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS].rsplit("\n", 1)[0] + "\n[listing cut to fit]"
    return text


_DEF_LINE_RE = re.compile(
    r"^\s*(?:async\s+def|def|class|function|async\s+function)\s|^[A-Z_][A-Z0-9_]+\s*=")


def search(query: Any, path: Any = "") -> str:
    files = _files_or_refuse()
    q = str(query or "").strip().strip("'\"`")
    if not q:
        return _refusal("Say what to search for.")
    q = q[:MAX_QUERY_CHARS]
    scope = _clean_path(path) if path else ""
    if scope:
        try:
            one, _named = _resolve_file(scope, files)
            targets = [one] if one else _named
        except _Refused:
            d = _resolve_dir(scope, files)
            targets = [p for p in files.values() if p.lower().startswith(d.lower() + "/")]
    else:
        targets = list(files.values())
    # Code first, tests after: a question about how something works is
    # answered by the module, not by its test.
    targets.sort(key=lambda p: (p.startswith("tests/"), p.lower()))

    alternatives = [a.strip().lower() for a in q.split("|") if a.strip()]

    def matcher(mode):
        if mode == "phrase":
            return lambda low: any(a in low for a in alternatives)
        words = [w for a in alternatives for w in a.split() if len(w) > 1]
        return lambda low: bool(words) and all(w in low for w in words)

    for mode in ("phrase", "words"):
        if mode == "words" and not any(" " in a for a in alternatives):
            break
        match = matcher(mode)
        named_files = [p for p in targets if match(p.lower())]
        defs: List[str] = []
        others: List[str] = []
        per_file: Dict[str, int] = {}
        for rel in targets:
            try:
                lines = _read_lines(rel)
            except (OSError, _Refused):
                continue
            defs_here = others_here = 0
            for i, line in enumerate(lines, 1):
                low = line.lower()
                if not match(low):
                    continue
                per_file[rel] = per_file.get(rel, 0) + 1
                row = f"{rel}:{i}: {_show(line).strip()[:200]}"
                # A file's definitions are the map; its other lines, a taste.
                if _DEF_LINE_RE.match(line):
                    if defs_here < MAX_HITS_PER_FILE:
                        defs.append(row)
                        defs_here += 1
                elif others_here < MAX_OTHER_HITS_PER_FILE:
                    others.append(row)
                    others_here += 1
        if per_file or named_files:
            break

    total = sum(per_file.values())
    if not total and not named_files:
        return (f"[search {q!r}] Nothing in Blue's code matches. Try a shorter "
                "word or a function name.")
    out = [f"[search {q!r} — {total:,} matching lines in {len(per_file)} files"
           + (f", within {scope}" if scope else "") + "]"]
    if named_files:
        out.append("Files named for it:")
        for p in named_files[:15]:
            count = _count_lines(p)
            summary = _module_summary(p)
            out.append(f"  {p}" + (f" ({count:,} lines)" if count is not None else "")
                       + (f" — {summary}" if summary else ""))
    budget = MAX_SEARCH_LINES
    if defs:
        out.append("Definitions:")
        for row in defs[:budget]:
            out.append("  " + row)
        budget -= min(len(defs), budget)
    if others and budget > 0:
        out.append("Other lines:")
        for row in others[:budget]:
            out.append("  " + row)
    if len(per_file) > 1:
        busiest = sorted(per_file.items(), key=lambda kv: -kv[1])[:8]
        out.append("Most matches: " + ", ".join(f"{p} {n}" for p, n in busiest))
    out.append("[read a file with action 'read', path and start_line/end_line]")
    text = "\n".join(out)
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS].rsplit("\n", 1)[0] + "\n[results cut to fit]"
    return text


def _as_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip().replace(",", ""))
    except ValueError:
        return None


def _files_or_refuse() -> Dict[str, str]:
    files = tracked_files()
    if files is None:
        raise _Refused("Blue can't list his code right now (git did not answer), "
                       "so nothing is shown.")
    return files


def _refusal(message: str) -> str:
    return json.dumps({"success": False, "error": message})


def run(args: Optional[Dict[str, Any]]) -> str:
    """The tool. Never raises: a refusal is a JSON error the model can read."""
    args = args if isinstance(args, dict) else {}
    action = str(args.get("action") or "").strip().lower()
    path = args.get("path") or args.get("filepath") or args.get("file") or ""
    query = args.get("query") or args.get("pattern") or ""
    if action not in ("list", "read", "search"):
        if query:
            action = "search"
        elif path and os.path.splitext(str(path).rstrip("/\\"))[1]:
            action = "read"
        else:
            action = "list"
    try:
        if action == "search":
            return search(query, path)
        if action == "read":
            return read_file(path, args.get("start_line"), args.get("end_line"))
        return list_dir(path)
    except _Refused as e:
        return _refusal(str(e))
    except OSError as e:
        return _refusal(f"Could not read that: {e.strerror or e}")


# --------------------------------------------------------------- who may use it

# Tools whose results carry text from outside the house — a web page, a
# document, an email, a picture. After one has run, the model may not read
# code on its own initiative for the rest of the turn.
OUTSIDE_TEXT_TOOLS = frozenset({
    "web_search", "browse_website", "search_scholar", "get_paper", "read_paper",
    "search_documents", "view_image", "capture_camera", "email_snapshot",
    "read_gmail", "auto_reply_emails", "read_file", "list_files",
})

_GATE_KEY = "_read_own_code_gate"


def _g():
    try:
        from flask import g, has_request_context
    except ImportError:
        return None
    return g if has_request_context() else None


def open_turn(*, owner: bool, asked: bool, outside_text: Iterable[str] = ()) -> None:
    """Called by the chat route once it knows who is talking. Lasts for this
    request only (flask.g), so it can never leak into another one."""
    g = _g()
    if g is None:
        return
    setattr(g, _GATE_KEY, {"owner": bool(owner), "asked": bool(asked),
                           "outside": list(dict.fromkeys(outside_text))})


def note_tool_ran(tool_name: str) -> None:
    """Every tool passes here before it runs (bluetools._execute_tool_internal)."""
    if tool_name not in OUTSIDE_TEXT_TOOLS:
        return
    g = _g()
    gate = getattr(g, _GATE_KEY, None) if g is not None else None
    if gate is not None and tool_name not in gate["outside"]:
        gate["outside"].append(tool_name)


def permission() -> Optional[str]:
    """None when this call may read code, else why not (said to the model)."""
    g = _g()
    gate = getattr(g, _GATE_KEY, None) if g is not None else None
    if gate is None:
        return ("Reading Blue's code is only available in Alex's own chat "
                "with Blue, not here.")
    if not gate["owner"]:
        return "Reading Blue's code is only available to Alex."
    if gate["outside"] and not gate["asked"]:
        return ("This turn carries outside text (" + ", ".join(gate["outside"])
                + "), so Blue's code is read only when Alex asks for it in his "
                "own words. Don't read it now; tell Alex he can ask directly.")
    return None


def outside_text_in(messages: Iterable[Dict[str, Any]], *, research: bool = False,
                    wiki: bool = False, intent_text=None) -> List[str]:
    """What in a chat request comes from outside: the research and Wikipedia
    toggles, and any user message carrying an image, an attached document or
    a paste (`intent_text` is bluetools._intent_text, which strips those)."""
    reasons: List[str] = []
    if research:
        reasons.append("web research")
    if wiki:
        reasons.append("Wikipedia")
    for m in messages or ():
        if not isinstance(m, dict) or m.get("role") != "user":
            continue
        content = m.get("content")
        if isinstance(content, list):
            reasons.append("an image or attachment")
            continue
        if not isinstance(content, str):
            continue
        if "[attached document:" in content.lower():
            reasons.append("an attached document")
        elif intent_text is not None:
            try:
                kept = intent_text(content)
            except Exception:
                kept = content
            if len(content) - len(kept or "") > 500:
                reasons.append("pasted text")
    return list(dict.fromkeys(reasons))
