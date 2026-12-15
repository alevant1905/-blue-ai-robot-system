"""Which model server answers Blue: LM Studio, Bionic or Basalt.

Alex, 2026-12-15: "i want to be able to decide what ai to use: bionic, lm
studio, or basalt and for blue to use the one i select or for blue to choose
the one that's running".

The choice is saved with the other model settings (blue/model_settings.py,
"server") and set from the chat page's Speed panel:

auto      whichever is running (pick()).
lmstudio  LM Studio, 127.0.0.1:1234 (BLUE_LMSTUDIO_URL moves it).
bionic    Bionic, LM Studio's agent app: the same API on the same address
          (BLUE_BIONIC_URL). It keeps no model loaded; lm_model.post names one.
basalt    Basalt, 127.0.0.1:8081 (BLUE_BASALT_URL). The OpenAI API under /v1,
          behind an API key (BLUE_BASALT_API_KEY, or the first line of
          BLUE_BASALT_KEY_FILE, by default ~/Projects/Basalt/basalt-api-key.txt)
          and with a model named on every request: Blue names the one Basalt
          has loaded ("use whatever is loaded", Alex 2026-10-07).

A server picked by hand is used even when it is down: Blue then says he can't
reach it, rather than answering from a model Alex didn't pick.

Every model call goes through lm_model.post, which sends it here first.

Probing costs time on Windows: a connection to a closed local port takes the
whole timeout to fail (1.5 s of 1.5 s, measured 2026-12-15), so auto keeps its
pick for PICK_TTL_SEC, re-checks in the background after that, and checks on
the spot only on the first call and when the picked server stops answering.

The API key is read here and sent only to Basalt. It is never logged and
never part of status().
"""

from __future__ import annotations

import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests

from . import model_settings

CHOICES = model_settings.SERVER_CHOICES          # ("auto", "lmstudio", "bionic", "basalt")
NAMES = ("lmstudio", "bionic", "basalt")
LABELS = {"auto": "Whichever is running", "lmstudio": "LM Studio",
          "bionic": "Bionic", "basalt": "Basalt"}
_DEFAULT_BASES = {"lmstudio": "http://127.0.0.1:1234",
                  "bionic": "http://127.0.0.1:1234",
                  "basalt": "http://127.0.0.1:8081"}
_URL_ENV = {"lmstudio": "BLUE_LMSTUDIO_URL", "bionic": "BLUE_BIONIC_URL",
            "basalt": "BLUE_BASALT_URL"}
# Auto prefers a server with a model loaded, then the one it used last, then
# this order: Basalt is the one Alex set up for Blue on 12-15.
_AUTO_ORDER = ("basalt", "lmstudio", "bionic")
# The process names that tell LM Studio and Bionic apart: they serve the same
# API on the same port.
_PROCESS_NAMES = {"bionic": ("bionic.exe", "bionic"),
                  "lmstudio": ("lm studio.exe", "lm studio", "lms.exe", "lms")}

PICK_TTL_SEC = 60
_PROBE_TIMEOUT = (0.6, 3.0)                      # (connect, read) seconds


@dataclass(frozen=True)
class Server:
    name: str                                    # "lmstudio" | "bionic" | "basalt"
    base: str                                    # http://127.0.0.1:1234

    @property
    def label(self) -> str:
        return LABELS[self.name]

    @property
    def kind(self) -> str:
        """"basalt", or "lmstudio" for LM Studio's API (LM Studio, Bionic)."""
        return "basalt" if self.name == "basalt" else "lmstudio"

    @property
    def address(self) -> str:
        return self.base.split("://", 1)[-1]


def _strip(url: str) -> str:
    """http://host:port from a server address or a /v1/... URL."""
    return (url or "").split("/v1/")[0].split("/api/")[0].rstrip("/")


def server(name: str) -> Server:
    """The server called `name`, at its configured address."""
    if name not in NAMES:
        raise ValueError(f"no model server called {name!r}")
    env = os.environ.get(_URL_ENV[name])
    if not env and name != "basalt":
        # LM_STUDIO_URL has always moved Blue's model server.
        env = os.environ.get("LM_STUDIO_URL")
    return Server(name, _strip(env) if env else _DEFAULT_BASES[name])


def choice() -> str:
    """What Alex picked: one of CHOICES."""
    return model_settings.server()


# --- Basalt's key and model ------------------------------------------------

_key_cache: Dict[str, Any] = {"path": None, "mtime": None, "key": None}


def _key_file() -> Path:
    env = os.environ.get("BLUE_BASALT_KEY_FILE")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Projects" / "Basalt" / "basalt-api-key.txt"


def basalt_key() -> Optional[str]:
    """Basalt's API key, or None when there is none to send."""
    env = (os.environ.get("BLUE_BASALT_API_KEY") or "").strip()
    if env:
        return env
    path = _key_file()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    if _key_cache["path"] == str(path) and _key_cache["mtime"] == mtime:
        return _key_cache["key"]
    try:
        with open(path, encoding="utf-8") as fh:
            key = fh.readline().strip() or None
    except OSError:
        key = None
    _key_cache.update(path=str(path), mtime=mtime, key=key)
    return key


def auth_headers(srv: Server) -> Dict[str, str]:
    if srv.kind != "basalt":
        return {}
    key = basalt_key()
    return {"Authorization": f"Bearer {key}"} if key else {}


# --- probing ----------------------------------------------------------------

def _probe_basalt(srv: Server) -> Dict[str, Any]:
    """{"up", "model", "loaded", "context_length"} from Basalt's /health,
    which needs no key."""
    try:
        r = requests.get(f"{srv.base}/health", timeout=_PROBE_TIMEOUT)
        h = r.json() if r.status_code == 200 else None
    except (requests.RequestException, ValueError):
        h = None
    if not isinstance(h, dict) or ("loaded" not in h and h.get("service") != "basalt"):
        return {"up": False}
    ctx = h.get("max_context")
    return {"up": True, "model": h.get("model") or None,
            "loaded": bool(h.get("loaded")) and bool(h.get("model")),
            "context_length": ctx if isinstance(ctx, int) and ctx > 0 else None}


def _probe_lmstudio(srv: Server) -> Dict[str, Any]:
    """The same from LM Studio's API, which LM Studio and Bionic both serve."""
    try:
        r = requests.get(f"{srv.base}/api/v0/models", timeout=_PROBE_TIMEOUT)
        if r.status_code == 200:
            loaded = [m for m in r.json().get("data") or []
                      if m.get("state") == "loaded"
                      and m.get("type") not in ("embeddings", "embedding")]
            first = loaded[0] if loaded else {}
            ctx = first.get("loaded_context_length")
            return {"up": True, "model": first.get("id"), "loaded": bool(loaded),
                    "context_length": ctx if isinstance(ctx, int) else None}
    except (requests.RequestException, ValueError, AttributeError):
        pass
    try:   # an older LM Studio has no /api/v0
        r = requests.get(f"{srv.base}/v1/models", timeout=_PROBE_TIMEOUT)
        if r.status_code == 200:
            return {"up": True, "model": None, "loaded": None, "context_length": None}
    except requests.RequestException:
        pass
    return {"up": False}


def probe(srv: Server) -> Dict[str, Any]:
    return _probe_basalt(srv) if srv.kind == "basalt" else _probe_lmstudio(srv)


def _running_apps() -> Optional[set]:
    """Which of LM Studio and Bionic have a process running, or None when
    that can't be told."""
    try:
        import psutil
        names = {(p.info.get("name") or "").lower()
                 for p in psutil.process_iter(["name"])}
    except Exception:
        return None
    return {app for app, procs in _PROCESS_NAMES.items() if names & set(procs)}


def survey() -> Dict[str, Dict[str, Any]]:
    """Every server's probe, by name. LM Studio and Bionic on one address are
    probed once; the process list says which of them it is."""
    servers = {name: server(name) for name in NAMES}
    bases: Dict[str, Server] = {}
    for srv in servers.values():
        bases.setdefault(srv.base, srv)
    with ThreadPoolExecutor(max_workers=len(bases)) as pool:
        found = dict(zip(bases, pool.map(probe, bases.values())))
    out = {name: dict(found[srv.base]) for name, srv in servers.items()}
    shared = servers["lmstudio"].base == servers["bionic"].base
    if shared and out["lmstudio"].get("up"):
        apps = _running_apps()
        if apps:   # which app it is; with neither known, call it LM Studio
            for name in ("lmstudio", "bionic"):
                out[name]["up"] = name in apps
        else:
            out["bionic"]["up"] = False
    for name, srv in servers.items():
        out[name]["address"] = srv.address
    return out


def pick(found: Dict[str, Dict[str, Any]], last: Optional[str] = None) -> Optional[str]:
    """The server auto uses, from survey(): one with a model loaded, then
    one that answers; the one used last when it qualifies, else in
    _AUTO_ORDER. None when none answers."""
    up = [n for n in _AUTO_ORDER if (found.get(n) or {}).get("up")]
    if not up:
        return None
    pool = [n for n in up if (found[n]).get("loaded")] or up
    return last if last in pool else pool[0]


# --- the active server --------------------------------------------------------

_lock = threading.Lock()
_auto: Dict[str, Any] = {"name": None, "at": 0.0, "found": None, "refreshing": False}


def _repick() -> Optional[str]:
    found = survey()
    with _lock:
        name = pick(found, _auto["name"])
        if name and name != _auto["name"]:
            print(f"   [MODEL-SERVER] auto: using {LABELS[name]} "
                  f"({server(name).address})", flush=True)
        _auto.update(name=name or _auto["name"], at=time.time(), found=found,
                     refreshing=False)
        return _auto["name"]


def _refresh_in_background() -> None:
    with _lock:
        if _auto["refreshing"]:
            return
        _auto["refreshing"] = True

    def run():
        try:
            _repick()
        except Exception:
            with _lock:
                _auto["refreshing"] = False

    threading.Thread(target=run, name="model-server-pick", daemon=True).start()


def active() -> Server:
    """The server Blue's next model call goes to."""
    picked = choice()
    if picked != "auto":
        return server(picked)
    with _lock:
        name, age = _auto["name"], time.time() - _auto["at"]
    if name is None:
        name = _repick()
    elif age > PICK_TTL_SEC:
        _refresh_in_background()
    # Nothing answers: LM Studio's address, as before there was a choice.
    return server(name or "lmstudio")


def unreachable() -> Optional[Server]:
    """After a connection failure: in auto, look again at once and return the
    server to try instead, or None when there is none."""
    if choice() != "auto":
        return None
    with _lock:
        before = _auto["name"]
    after = _repick()
    with _lock:
        found = _auto["found"] or {}
    if after and after != before and (found.get(after) or {}).get("up"):
        return server(after)
    return None


def forget() -> None:
    """Drop auto's pick and Basalt's model name (a settings change; tests)."""
    with _lock:
        _auto.update(name=None, at=0.0, found=None, refreshing=False)
        _basalt_model_cache.update(base=None, model=None, at=0.0)


def route(url: str, srv: Server) -> str:
    """`url` sent to `srv` instead: the same /v1/... path at its address.
    Only Blue's own model server URLs are moved, never another host."""
    base = _strip(url)
    known = {s.base for s in (server(n) for n in NAMES)} | set(_DEFAULT_BASES.values())
    if base not in known or base == srv.base:
        return url
    return srv.base + url[len(base):]


def basalt_model(srv: Server) -> Optional[str]:
    """The model to name to Basalt: the one it has loaded, else the first it
    lists (Basalt loads it on request)."""
    info = _probe_basalt(srv)
    if info.get("model"):
        return info["model"]
    try:
        r = requests.get(f"{srv.base}/v1/models", headers=auth_headers(srv),
                         timeout=_PROBE_TIMEOUT)
        data = r.json().get("data") if r.status_code == 200 else None
        if data:
            return data[0].get("id")
    except (requests.RequestException, ValueError, AttributeError):
        pass
    return None


_basalt_model_cache: Dict[str, Any] = {"base": None, "model": None, "at": 0.0}
_BASALT_MODEL_TTL_SEC = 10


def basalt_model_cached(srv: Server) -> Optional[str]:
    """basalt_model(), read at most every few seconds: it is asked on every
    model call."""
    now = time.time()
    with _lock:
        c = dict(_basalt_model_cache)
    if c["base"] == srv.base and c["model"] and now - c["at"] < _BASALT_MODEL_TTL_SEC:
        return c["model"]
    model = basalt_model(srv)
    with _lock:
        _basalt_model_cache.update(base=srv.base, model=model, at=now)
    return model


def loaded(srv: Server) -> Optional[Dict[str, Any]]:
    """{"model", "context_length"} of what `srv` has loaded now, None when it
    can't be read. For Basalt; LM Studio's is read by bluetools'
    _detect_lm_context_size and lm_model.loaded_models."""
    info = probe(srv)
    if not info.get("up"):
        return None
    return {"model": info.get("model"), "context_length": info.get("context_length"),
            "loaded": bool(info.get("loaded"))}


def status() -> Dict[str, Any]:
    """For the Speed panel: the choice, the server in use, and what each one
    is doing. Never carries the key."""
    found = survey()
    picked = choice()
    if picked == "auto":
        with _lock:
            last = _auto["name"]
        name = pick(found, last)
        if name:
            with _lock:
                _auto.update(name=name, at=time.time(), found=found)
    else:
        name = picked
    servers: List[Dict[str, Any]] = []
    for n in NAMES:
        f = found.get(n) or {}
        entry = {"name": n, "label": LABELS[n], "address": f.get("address"),
                 "running": bool(f.get("up")), "model": f.get("model"),
                 "loaded": bool(f.get("loaded"))}
        if n == "basalt":
            entry["has_key"] = bool(basalt_key())
        servers.append(entry)
    return {"choice": picked, "choices": list(CHOICES),
            "labels": dict(LABELS), "using": name,
            "using_label": LABELS.get(name or "", None), "servers": servers}


def unreachable_text() -> str:
    """What Blue says when no model server answers."""
    if choice() == "auto":
        return ("can't reach LM Studio, Bionic or Basalt: none of them is "
                "running. Start one and ask again.")
    srv = active()
    return f"can't reach {srv.label} at {srv.address}. It isn't running."
