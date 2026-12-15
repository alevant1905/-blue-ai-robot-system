"""Files the web pages load: page scripts (js/) and fonts (fonts/).

Page scripts used to live inside Python strings, where a JavaScript `\\b`
silently became a backspace character (the 2026-12-15 duet bug). Here they
are plain .js files that an editor, a linter and node can all read as what
they are.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional, Union

STATIC_DIR = Path(__file__).resolve().parent

# A bare file name and nothing else: no folders, no "..", no drive letters.
_NAME_RE = {
    "js": re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}\.js$"),
    "fonts": re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}\.woff2$"),
}


def read_static_asset(kind: str, name: str,
                      binary: bool = False) -> Optional[Union[str, bytes]]:
    """The file's contents, or None if the name is not one of ours."""
    pattern = _NAME_RE.get(kind)
    if not pattern or not pattern.match(name or ""):
        return None
    path = STATIC_DIR / kind / name
    if not path.is_file():
        return None
    return path.read_bytes() if binary else path.read_text(encoding="utf-8")


_PAGE_SCRIPT_TAG = re.compile(r'<script src="/assets/js/([a-z0-9][a-z0-9_-]{0,63}\.js)"( defer)?></script>')


def with_scripts(html: str) -> str:
    """The page with its /assets/js scripts written back inline.

    For tests and previews that read a page's code as one text, the way it
    was before the scripts moved into files. A script that is missing stays
    a src tag. The browser never gets this; it loads the files.
    """
    def inline(match):
        body = read_static_asset("js", match.group(1))
        return match.group(0) if body is None else f"<script>{body}</script>"
    return _PAGE_SCRIPT_TAG.sub(inline, html or "")
