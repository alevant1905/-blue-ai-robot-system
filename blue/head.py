"""Direct hardware control of an Ohbot head — replaces the Ohbot app.

This module drives one OR MORE Ohbot-family heads over USB serial via the
official `ohbot` and `picoh` Python libraries. Each robot head has its own
serial connection, calibration file, lip state and idle loop. Blue is the
default head; Hexia is an Ohbot/Xyloh and Casper is a three-motor Picoh.

Why a class (it used to be module globals):
  The `ohbot` library is a per-import singleton — importing `ohbot.ohbot`
  auto-connects to the FIRST board it finds and keeps one global serial port.
  To run two heads we load an INDEPENDENT copy of that module per instance
  (`_load_private_ohbot`), each pinned to a specific board, so their globals
  (ser/port/connected) don't collide. The Ohbot desktop app must NOT be running
  or it will hold the serial port and our connect will fail.

Board identity is pinned by USB serial number (COM numbers drift across
reboots) in `data/heads.json`, so each physical board keeps its robot role.
A board that isn't present/assigned degrades to logged no-ops, so the rest of
each robot's persona/chat keeps running with no hardware.

Back-compat: the original module-level API (`head.look(...)`, `head.init()`,
`head._DEFAULT_CENTER`, …) is preserved as thin aliases onto the default Blue
instance, so every existing `blue_head.*` call site keeps working unchanged.
"""

from blue.logs import swallowed as _swallowed
from blue import gestures as _gestures
import importlib.util
import json
import os
import random
import sys
import threading
import time

# Motor channel numbers (Ohbot board). Hardcoded so this module doesn't depend
# on whichever name the installed `ohbot` package exposes for them.
HEADNOD = 0
HEADTURN = 1
EYETURN = 2
LIDBLINK = 3
TOPLIP = 4
BOTTOMLIP = 5
EYETILT = 6
HEADROLL = 7   # head tilt left/right (rotation), separate from HeadTurn

ALL_MOTORS = (HEADNOD, HEADTURN, EYETURN, LIDBLINK, TOPLIP, BOTTOMLIP, EYETILT, HEADROLL)
MOTOR_NAMES = {
    HEADNOD: "HeadNod",
    HEADTURN: "HeadTurn",
    EYETURN: "EyeTurn",
    LIDBLINK: "LidBlink",
    TOPLIP: "TopLip",
    BOTTOMLIP: "BottomLip",
    EYETILT: "EyeTilt",
    HEADROLL: "HeadRoll",
}

_MIN_POS = 0.0
_MAX_POS = 10.0
_DEFAULT_CENTER = 5.0

# Defaults: 5 for everything; LIDBLINK rests at 8 (eyelids relaxed-open looks
# better on most Ohbot units than a hard 5). Calibration GUI overrides these.
_DEFAULT_CENTERS = {m: _DEFAULT_CENTER for m in ALL_MOTORS}
_DEFAULT_CENTERS[LIDBLINK] = 8.0

# The primary robot — the one that auto-claims a lone board for back-compat.
_PRIMARY = "blue"

# Registry of which physical board belongs to which robot, pinned by USB serial
# number so COM-port renumbering doesn't swap the heads. {role: {serial_number, port_hint}}
_REGISTRY_PATH = os.path.join(os.getcwd(), "data", "heads.json")


def _log(msg: str) -> None:
    print(f"[HEAD] {msg}")


def _clip(v, lo, hi):
    if v < lo:
        return lo
    if v > hi:
        return hi
    return v


# ---- ohbot library + serial discovery --------------------------------------

_OHBOT_LIB = False
_OHBOT_PY = None  # filesystem path to ohbot/ohbot.py, for loading private copies
try:
    _sub = importlib.util.find_spec("ohbot.ohbot")  # imports blank pkg __init__ only
    if _sub is not None and _sub.origin:
        _OHBOT_PY = _sub.origin
        _OHBOT_LIB = True
except Exception:
    _OHBOT_LIB = False

_PICOH_LIB = False
_PICOH_PY = None  # filesystem path to picoh/picoh.py, also loaded privately
try:
    _sub = importlib.util.find_spec("picoh.picoh")
    if _sub is not None and _sub.origin:
        _PICOH_PY = _sub.origin
        _PICOH_LIB = True
except Exception:
    _PICOH_LIB = False

try:
    import serial as _serial
    import serial.tools.list_ports as _list_ports_mod
except Exception:
    _serial = None
    _list_ports_mod = None


def _list_boards():
    """All serial ports with their identifying metadata (does not open them)."""
    out = []
    if _list_ports_mod is None:
        return out
    try:
        for p in _list_ports_mod.comports():
            out.append({
                "device": p.device,
                "serial_number": getattr(p, "serial_number", None),
                "vid": getattr(p, "vid", None),
                "pid": getattr(p, "pid", None),
                "description": getattr(p, "description", None),
            })
    except Exception as e:
        _log(f"list ports error: {e!r}")
    return out


def _serial_for_port(device):
    for b in _list_boards():
        if b["device"] == device:
            return b.get("serial_number")
    return None


def _probe_ohbot(device):
    """Send the Ohbot 'v' handshake to a port; return the version ("v1"/"v2") if
    it answers like an Ohbot-compatible board, else None. Opens and CLOSES the
    port — never holds it (so it's safe to probe boards we're not using)."""
    if _serial is None or not device:
        return None
    try:
        s = _serial.Serial(device, 19200)
        s.timeout = 0.5
        s.write_timeout = 0.5
        s.flushInput()
        s.write("v\n".encode("latin-1"))
        line = s.readline()
        s.close()
        if "v1".encode("latin-1") in line:
            return "v1"
        if "v2".encode("latin-1") in line:
            return "v2"
    except Exception:
        return None
    return None


def _load_registry():
    try:
        with open(_REGISTRY_PATH, "r", encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return {}


def _save_registry(reg):
    try:
        os.makedirs(os.path.dirname(_REGISTRY_PATH), exist_ok=True)
        with open(_REGISTRY_PATH, "w", encoding="utf-8") as f:
            json.dump(reg, f, indent=2)
    except Exception as e:
        _log(f"registry save error: {e!r}")


def assign_board(role, serial_number, port_hint="", driver=""):
    """Pin a physical board (by USB serial number) to a robot role. Persists.

    `driver` is kept with the assignment because an Ohbot/Xyloh and a Picoh both
    answer the same ``v2`` serial handshake but require different motor maps.
    """
    role = str(role or "").strip().lower()
    if role in ("casper", "caspar", "picoh"):
        role = "pico"
    driver = str(driver or ("picoh" if role == "pico" else "ohbot")).strip().lower()
    if driver not in ("ohbot", "picoh"):
        driver = "ohbot"
    reg = _load_registry()
    # A physical board cannot safely drive two roles. Reassignment transfers it.
    for old_role, info in list(reg.items()):
        if old_role != role and (info or {}).get("serial_number") == serial_number:
            reg.pop(old_role, None)
    reg[role] = {
        "serial_number": serial_number,
        "port_hint": port_hint,
        "driver": driver,
    }
    _save_registry(reg)
    return reg


def _load_private_ohbot(tag, target_port):
    """Load an INDEPENDENT copy of ohbot.ohbot whose module globals (ser, port,
    connected) are private to this instance, connected to `target_port`.

    The real module auto-connects at import by scanning all comports and
    grabbing the first board. We temporarily restrict comports() to just
    `target_port` while the copy loads, so its auto-init grabs exactly our board
    and never touches the other head. Returns the module, or None on failure."""
    if os.environ.get("BLUE_HEADS_DISABLED") == "1":
        return None  # the test suite: never open a real board
    if not _OHBOT_LIB or not _OHBOT_PY or _list_ports_mod is None or not target_port:
        return None
    modname = f"ohbot_private_{tag}"
    try:
        spec = importlib.util.spec_from_file_location(modname, _OHBOT_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        real_comports = _list_ports_mod.comports
        try:
            _list_ports_mod.comports = (
                lambda only=target_port, _r=real_comports: [p for p in _r() if p.device == only]
            )
            spec.loader.exec_module(mod)  # runs top-level init() -> connects to target_port
        finally:
            _list_ports_mod.comports = real_comports
        return mod
    except Exception as e:
        _log(f"[{tag}] private ohbot load failed: {e!r}")
        sys.modules.pop(modname, None)
        return None


def _load_private_picoh(tag, target_port):
    """Load an isolated official Picoh module pinned to exactly one port.

    The upstream library auto-connects during import, just like ``ohbot``. Its
    handshake alone cannot distinguish Picoh from an eight-motor Ohbot, so the
    port restriction and persisted driver type are safety-critical.
    """
    if os.environ.get("BLUE_HEADS_DISABLED") == "1":
        return None  # the test suite: never open a real board
    if not _PICOH_LIB or not _PICOH_PY or _list_ports_mod is None or not target_port:
        return None
    modname = f"picoh_private_{tag}"
    try:
        spec = importlib.util.spec_from_file_location(modname, _PICOH_PY)
        mod = importlib.util.module_from_spec(spec)
        sys.modules[modname] = mod
        real_comports = _list_ports_mod.comports
        try:
            _list_ports_mod.comports = (
                lambda only=target_port, _r=real_comports:
                [p for p in _r() if p.device == only]
            )
            spec.loader.exec_module(mod)  # upstream module calls init() on import
        finally:
            _list_ports_mod.comports = real_comports
        return mod
    except Exception as e:
        _log(f"[{tag}] private picoh load failed: {e!r}")
        sys.modules.pop(modname, None)
        return None


# ---- Named actions / poses (shared constants) ------------------------------

# Offsets are amount from the calibrated rest; positions get clipped to 0-10.
_LOOK_OFFSETS = {
    "left":  (HEADTURN, +3.0),
    "right": (HEADTURN, -3.0),
    "up":    (HEADNOD,  +3.0),
    "down":  (HEADNOD,  -2.5),
}

# Each expression is { motor: offset_from_center }, applied with clipping.
_EXPRESSIONS = {
    "neutral":   {HEADTURN: 0, HEADNOD: 0, TOPLIP: 0, BOTTOMLIP: 0, LIDBLINK: 0, EYETURN: 0, EYETILT: 0},
    "happy":     {HEADNOD: +1.0, TOPLIP: +3.0, BOTTOMLIP: -3.0, LIDBLINK: 0},
    "sad":       {HEADNOD: -2.0, TOPLIP: -3.0, BOTTOMLIP: +3.0, LIDBLINK: -4.0},
    "surprised": {HEADNOD: +2.0, TOPLIP: 0, BOTTOMLIP: +4.0, LIDBLINK: +2.0},
    "curious":   {HEADTURN: +1.5, HEADNOD: +1.0, HEADROLL: +1.0, EYETURN: +1.0, LIDBLINK: 0},
    "wink":      {LIDBLINK: -8.0},  # both lids close briefly (we only have one)
}

# How far each lip travels at fully-open (offset from its calibrated centre).
# The top lip moves less than the jaw, like real speech. These are DEFAULTS:
# each head can override them in its calibration ("lip_top_range" /
# "lip_bottom_range") because mouths differ between units — travel that
# overshoots a mouth's physical arc stalls the servo against a stop and the
# lips look stuck. Turn a lip's travel down until it never reaches its stop.
_LIP_TOP_RANGE = 1.8
_LIP_BOTTOM_RANGE = 3.0
# The flap never commands the absolute 0/10 ends of the motor scale — on some
# units the last sliver of range presses the mechanism into its hard stop.
_LIP_SOFT_MIN = 0.25
_LIP_SOFT_MAX = 9.75

# Seconds the mouth must sit still, with no talking under way, before the lip
# servos are switched off (RobotHead._lips_rest_watch). Long enough for a
# slow park (speed 3) to arrive first.
_LIP_REST_RELAX_SEC = 2.0

# Servo speed (1-10) for the talking flap. Fast (10) by default; a head whose
# servo power can't sustain the flap current browns out and stalls mid-flap, so
# this is per-head — turning it down eases each move so peak current stays under
# that head's limit (the mouth just moves a little more gently, same range).
_LIP_FLAP_SPEED = 10.0

# Reply gestures (blue/gestures.py) a head will play in any 60 s, whatever
# the per-reply plans ask for: the backstop against bobbing constantly when
# replies come quickly, two pages are open, or a plan is sent twice.
_GESTURES_PER_MINUTE = 8
# Browser timers drift a little; a reply gesture this much early against the
# head's minimum gap still counts as on time.
_GESTURE_GAP_SLACK = 0.6

# Recipe table for idle motions. Blinks are listed twice because they're a
# natural high-frequency motion; the others get one slot each. Each non-blink
# entry is (motor, [possible offsets], speed, hold_min, hold_max). The offsets
# get scaled by the idle amplitude slider at execution time.
_IDLE_RECIPES = [
    ("blink", None),
    ("blink", None),
    ("nudge", (HEADNOD,  [-0.8, -0.5, 0.5, 0.8], 3, 0.6, 1.1)),
    ("nudge", (HEADTURN, [-1.0, -0.6, 0.6, 1.0], 3, 0.8, 1.4)),
    ("nudge", (HEADROLL, [-0.6, -0.4, 0.4, 0.6], 3, 0.8, 1.4)),
    ("nudge", (EYETURN, [+1.5, -1.5],            6, 0.4, 0.8)),
    ("nudge", (EYETILT, [+1.2, -1.2],            5, 0.4, 0.9)),
]


# ===========================================================================
# RobotHead — one Ohbot head (one serial board, one calibration, one face)
# ===========================================================================

class RobotHead:
    driver = "ohbot"
    # Switch the lip servos off whenever the mouth is at rest (_lips_rest_watch).
    relax_lips_at_rest = True
    supported_motors = ALL_MOTORS
    factory_centers = dict(_DEFAULT_CENTERS)
    supported_actions = (
        "nod_yes", "shake_no", "blink", "wink",
        "look_left", "look_right", "look_up", "look_down", "look_center",
        "happy", "sad", "surprised", "curious", "neutral",
    )
    color_target = "eyes"

    def __init__(self, name: str, calib_path: str):
        self.name = name
        self._calib_path = calib_path
        self._lock = threading.Lock()
        self._initialized = False
        self._available = False
        self._warned_missing = False
        self._ohbot = None
        self._port = ""

        # Lip-motor polarity varies between Ohbot units, so each lip has an
        # invert flag. With invert=False opening the mouth increases the motor
        # value; invert=True opening decreases it. The GUI exposes both.
        self._calibration = {
            "centers": dict(self.factory_centers),
            "auto_movement": True,
            "lip_invert_top": False,
            "lip_invert_bottom": False,
            # Per-head lip travel while talking (motor units from neutral).
            "lip_top_range": _LIP_TOP_RANGE,
            "lip_bottom_range": _LIP_BOTTOM_RANGE,
            # Per-head servo speed for the talking flap (1-10). Lower it for a
            # head whose servo power can't sustain a fast flap (it browns out).
            "lip_speed": _LIP_FLAP_SPEED,
            # Which lip(s) the talking flap drives: "both" | "top" | "bottom"
            # (jaw only). The lip NOT driven is detached (de-energized), so a mouth
            # whose top lip can't move without straining the servo can talk on the
            # jaw alone instead of buzzing against a mechanical stop. Default both.
            "lip_drive": "both",
            # Idle "thoughtful" movement, 0-10 each (user-tuneable from GUI).
            "idle_frequency": 7,   # how often a motion happens (0=quiet, 10=lively)
            "idle_amplitude": 5,   # how big each motion is (0=subtle, 10=expressive)
            # Hands-free wake-word sensitivity on the chat page (0=strict, 10=sensitive).
            "hf_sensitivity": 5,
            # The eye LEDs take their channels in G,R,B order, not R,G,B —
            # asking for red lit the eyes green and vice versa (observed on
            # Blue's head, 2026-07-12; blue channel unaffected). Swap R and G
            # on the way out. Per-head so a board with correctly-ordered LEDs
            # can turn it off in its calibration file.
            "eye_swap_rg": True,
            # Reply gestures (blue/gestures.py): how many one reply may play
            # (0 = none) and the least time between two of them, seconds.
            "gesture_max_per_reply": _gestures.DEFAULT_MAX_PER_REPLY,
            "gesture_min_gap": _gestures.DEFAULT_MIN_GAP,
        }

        self._busy_until = 0.0      # Unix time; idle loop skips if now < this.
        # Gesture player state. _gesture_until keeps the idle loop off the
        # head while a gesture plays; _gesture_held = motors a gesture has
        # moved off rest and still owns (the idle loop leaves them alone).
        self._gesture_token = 0
        self._gesture_until = 0.0
        self._gesture_held = set()
        self._gesture_thread = None
        self._reply_gesture_times = []   # when recent reply gestures started
        # Last commanded position per motor — read by current_pose().
        self._last_pos = {
            m: float(self.factory_centers.get(m, _DEFAULT_CENTER))
            for m in ALL_MOTORS
        }

        self._lip_active = False
        self._lip_thread = None
        self._lip_token = 0         # bumped on every new lip action; stale loops stop
        self._lip_moved_at = 0.0    # last time a lip servo was driven
        self._lip_rest_lock = threading.Lock()
        self._lip_rest_watching = False

        self._auto_thread = None
        self._auto_stop = False

    # ---- Calibration (per-motor rest position) -----------------------------

    def _load_calibration(self):
        """Read calibration JSON from disk if it exists; else keep defaults."""
        try:
            if os.path.exists(self._calib_path):
                with open(self._calib_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                saved_centers = data.get("centers") or {}
                for k, v in saved_centers.items():
                    try:
                        self._calibration["centers"][int(k)] = float(_clip(float(v), _MIN_POS, _MAX_POS))
                    except Exception:
                        _swallowed()
                if "auto_movement" in data:
                    self._calibration["auto_movement"] = bool(data["auto_movement"])
                for k in ("lip_invert_top", "lip_invert_bottom", "eye_swap_rg"):
                    if k in data:
                        self._calibration[k] = bool(data[k])
                for k in ("idle_frequency", "idle_amplitude", "hf_sensitivity"):
                    if k in data:
                        try:
                            self._calibration[k] = float(_clip(float(data[k]), 0, 10))
                        except Exception:
                            _swallowed()
                for k in ("lip_top_range", "lip_bottom_range"):
                    if k in data:
                        try:
                            self._calibration[k] = float(_clip(float(data[k]), 0.2, 5.0))
                        except Exception:
                            _swallowed()
                if "lip_speed" in data:
                    try:
                        self._calibration["lip_speed"] = float(_clip(float(data["lip_speed"]), 1.0, 10.0))
                    except Exception:
                        _swallowed()
                if "gesture_max_per_reply" in data:
                    try:
                        self._calibration["gesture_max_per_reply"] = int(_clip(
                            int(data["gesture_max_per_reply"]), 0, _gestures.MAX_PER_REPLY_LIMIT))
                    except Exception:
                        _swallowed()
                if "gesture_min_gap" in data:
                    try:
                        self._calibration["gesture_min_gap"] = float(_clip(
                            float(data["gesture_min_gap"]), *_gestures.MIN_GAP_RANGE))
                    except Exception:
                        _swallowed()
                md = str(data.get("lip_drive", "")).strip().lower()
                if md in ("both", "top", "bottom", "jaw"):
                    self._calibration["lip_drive"] = "bottom" if md == "jaw" else md
                if isinstance(data.get("custom_expressions"), dict):
                    cust = {}
                    for nm, pose in data["custom_expressions"].items():
                        if not isinstance(pose, dict):
                            continue
                        try:
                            cust[nm] = {int(k): float(v) for k, v in pose.items()}
                        except Exception:
                            continue
                    self._calibration["custom_expressions"] = cust
        except Exception as e:
            _log(f"[{self.name}] calibration load skipped: {e!r}")

    def _save_calibration(self):
        try:
            os.makedirs(os.path.dirname(self._calib_path), exist_ok=True)
            out = {
                "centers": {str(k): float(v) for k, v in self._calibration["centers"].items()},
                "auto_movement": bool(self._calibration["auto_movement"]),
                "lip_invert_top": bool(self._calibration.get("lip_invert_top", False)),
                "lip_invert_bottom": bool(self._calibration.get("lip_invert_bottom", False)),
                "eye_swap_rg": bool(self._calibration.get("eye_swap_rg", True)),
                "lip_top_range": float(self._calibration.get("lip_top_range", _LIP_TOP_RANGE)),
                "lip_bottom_range": float(self._calibration.get("lip_bottom_range", _LIP_BOTTOM_RANGE)),
                "lip_speed": float(self._calibration.get("lip_speed", _LIP_FLAP_SPEED)),
                "lip_drive": str(self._calibration.get("lip_drive", "both")),
                "idle_frequency": float(self._calibration.get("idle_frequency", 7)),
                "idle_amplitude": float(self._calibration.get("idle_amplitude", 5)),
                "hf_sensitivity": float(self._calibration.get("hf_sensitivity", 5)),
                "gesture_max_per_reply": int(self._calibration.get(
                    "gesture_max_per_reply", _gestures.DEFAULT_MAX_PER_REPLY)),
                "gesture_min_gap": float(self._calibration.get(
                    "gesture_min_gap", _gestures.DEFAULT_MIN_GAP)),
                "custom_expressions": {
                    nm: {str(k): float(v) for k, v in pose.items()}
                    for nm, pose in (self._calibration.get("custom_expressions") or {}).items()
                },
            }
            with open(self._calib_path, "w", encoding="utf-8") as f:
                json.dump(out, f, indent=2)
        except Exception as e:
            _log(f"[{self.name}] calibration save error: {e!r}")

    def center(self, motor: int) -> float:
        """Calibrated rest position for a motor (0-10)."""
        return float(self._calibration["centers"].get(
            int(motor), self.factory_centers.get(int(motor), _DEFAULT_CENTER)))

    def get_calibration(self):
        """Snapshot of the current calibration (centers + flags)."""
        return {
            "centers": {int(k): float(v) for k, v in self._calibration["centers"].items()},
            "motor_names": dict(MOTOR_NAMES),
            "auto_movement": bool(self._calibration["auto_movement"]),
            "lip_invert_top": bool(self._calibration.get("lip_invert_top", False)),
            "lip_invert_bottom": bool(self._calibration.get("lip_invert_bottom", False)),
            "eye_swap_rg": bool(self._calibration.get("eye_swap_rg", True)),
            "lip_top_range": float(self._calibration.get("lip_top_range", _LIP_TOP_RANGE)),
            "lip_bottom_range": float(self._calibration.get("lip_bottom_range", _LIP_BOTTOM_RANGE)),
            "lip_speed": float(self._calibration.get("lip_speed", _LIP_FLAP_SPEED)),
            "lip_drive": str(self._calibration.get("lip_drive", "both")),
            "idle_frequency": float(self._calibration.get("idle_frequency", 7)),
            "idle_amplitude": float(self._calibration.get("idle_amplitude", 5)),
            "hf_sensitivity": float(self._calibration.get("hf_sensitivity", 5)),
            "gesture_max_per_reply": int(self._calibration.get(
                "gesture_max_per_reply", _gestures.DEFAULT_MAX_PER_REPLY)),
            "gesture_min_gap": float(self._calibration.get(
                "gesture_min_gap", _gestures.DEFAULT_MIN_GAP)),
            # The gesture library as THIS head plays it (Casper's tilts
            # already turned into turn + eye glance), for the Web Serial
            # driver, which plays them itself.
            "gestures": self._gestures_for_this_head(),
            "available": self._available,
            "current_pose": self.current_pose(),
            "builtin_expressions": sorted(_EXPRESSIONS.keys()),
            "custom_expressions": dict(self._calibration.get("custom_expressions") or {}),
            "driver": self.driver,
            "supported_motors": list(self.supported_motors),
            "supported_actions": list(self.supported_actions),
            "color_target": self.color_target,
        }

    def set_idle_params(self, frequency=None, amplitude=None) -> bool:
        """Adjust the idle loop. Pass None to leave a value unchanged. Persists."""
        if frequency is not None:
            self._calibration["idle_frequency"] = float(_clip(float(frequency), 0, 10))
        if amplitude is not None:
            self._calibration["idle_amplitude"] = float(_clip(float(amplitude), 0, 10))
        self._save_calibration()
        return True

    def set_hf_sensitivity(self, value) -> bool:
        """Set the hands-free wake-word sensitivity (0-10). Persists."""
        if value is None:
            return False
        self._calibration["hf_sensitivity"] = float(_clip(float(value), 0, 10))
        self._save_calibration()
        return True

    def _idle_interval_range(self):
        """Map the 0-10 frequency slider to a (min, max) seconds-between-motions
        range. 0 = quiet (rare), 5 ≈ original, 10 = nearly constant. While
        SPEAKING (lip-flap active), tighten the range — people gesture more when
        talking; we want head/eye motion to come along with the jaw."""
        f = _clip(float(self._calibration.get("idle_frequency", 7)), 0, 10) / 10.0
        lo, hi = 0.8 + (1 - f) * 5.2, 2.5 + (1 - f) * 9.5
        if self._lip_active:
            lo = max(0.35, lo * 0.45)
            hi = max(1.2, hi * 0.45)
        return (lo, hi)

    def _idle_amp_mult(self):
        """Map the 0-10 amplitude slider to a motion-size multiplier.
        0 → 0.3x (barely there), 5 → 1.0x (original), 10 → 2.0x (expressive).
        Slightly subtler during speech so gestures support the talking."""
        a = _clip(float(self._calibration.get("idle_amplitude", 5)), 0, 10)
        base = 0.3 + (a / 5.0) * 0.7 if a <= 5 else 1.0 + ((a - 5) / 5.0) * 1.0
        return base * 0.7 if self._lip_active else base

    def set_lip_invert(self, top=None, bottom=None) -> bool:
        """Flip the polarity of the top or bottom lip motor. Persists.
        Pass None to leave a flag unchanged."""
        if top is not None:
            self._calibration["lip_invert_top"] = bool(top)
        if bottom is not None:
            self._calibration["lip_invert_bottom"] = bool(bottom)
        self._save_calibration()
        return True

    def set_lip_ranges(self, top=None, bottom=None) -> bool:
        """Set how far each lip travels from neutral while talking (motor
        units). Persists. Smaller = subtler mouth; turn a lip down if it
        reaches a mechanical stop and sticks. Pass None to leave one alone."""
        if top is not None:
            self._calibration["lip_top_range"] = float(_clip(float(top), 0.2, 5.0))
        if bottom is not None:
            self._calibration["lip_bottom_range"] = float(_clip(float(bottom), 0.2, 5.0))
        self._save_calibration()
        return True

    def set_lip_speed(self, speed) -> bool:
        """Set the servo speed (1-10) used for the talking flap. Persists. Turn
        this down for a head whose servo power can't sustain a fast flap — a
        gentler move draws less peak current and won't brown the servo out
        (the mouth just moves a touch more slowly, same travel)."""
        if speed is None:
            return False
        self._calibration["lip_speed"] = float(_clip(float(speed), 1.0, 10.0))
        self._save_calibration()
        return True

    def _excluded_lip_motors(self):
        """Lip motors the talking flap must NOT drive, per `lip_drive`. An excluded
        lip is detached (de-energized) instead of commanded, so a lip that can't
        move without straining its servo stays quiet rather than buzzing against a
        stop. "both" excludes nothing; "top" drives only the top (excludes the jaw);
        "bottom"/"jaw" drives only the jaw (excludes the top lip)."""
        drive = str(self._calibration.get("lip_drive", "both")).lower()
        if drive == "top":
            return (BOTTOMLIP,)
        if drive in ("bottom", "jaw"):
            return (TOPLIP,)
        return ()

    def _detach_motor(self, motor: int) -> None:
        """De-energize one servo so it holds no position and can't strain."""
        if not self._available or self._ohbot is None:
            return
        try:
            with self._lock:
                self._ohbot.detach(int(motor))
        except Exception as e:
            _log(f"[{self.name}] detach({motor}) error: {e!r}")

    def set_lip_drive(self, mode) -> bool:
        """Choose which lip(s) the talking flap drives: "both", "top", or
        "bottom"/"jaw". The non-driven lip is detached so it can't strain. Persists
        and applies immediately when connected (parks the driven lips at their
        neutrals, detaches the rest)."""
        mode = str(mode or "").strip().lower()
        if mode == "jaw":
            mode = "bottom"
        if mode not in ("both", "top", "bottom"):
            return False
        self._calibration["lip_drive"] = mode
        self._save_calibration()
        if self._available:
            excl = set(self._excluded_lip_motors())
            for m in (TOPLIP, BOTTOMLIP):
                if m in excl:
                    self._detach_motor(m)
                else:
                    self._move_internal(m, self.center(m), speed=4.0)
        return True

    def set_center(self, motor: int, pos: float) -> bool:
        """Save `pos` as motor's calibrated rest position. Persists to disk."""
        m = int(motor)
        if m not in self.supported_motors:
            return False
        self._calibration["centers"][m] = float(_clip(pos, _MIN_POS, _MAX_POS))
        self._save_calibration()
        return True

    # ---- Activity bookkeeping (for the idle loop) --------------------------

    def _mark_busy(self, seconds: float = 1.0):
        t = time.time() + max(0.05, float(seconds))
        if t > self._busy_until:
            self._busy_until = t

    # ---- Connection lifecycle ----------------------------------------------

    def is_available(self) -> bool:
        return self._available

    def _resolve_port(self, port_name: str = ""):
        """Decide which physical board this robot should connect to.
        Explicit arg > registry pin (by USB serial) > (primary only) auto-pick a
        lone unclaimed board. Returns a COM device string, or None."""
        if port_name:
            return port_name
        reg = _load_registry()
        sn = (reg.get(self.name) or {}).get("serial_number")
        boards = _list_boards()
        if sn:
            for b in boards:
                if b.get("serial_number") == sn:
                    return b["device"]
            return None  # assigned board not currently present
        if self.name != _PRIMARY:
            return None  # secondary robots must be explicitly assigned
        # Primary (Blue) back-compat: claim a lone board that isn't pinned elsewhere.
        claimed = {(v or {}).get("serial_number") for v in reg.values() if v}
        candidates = [b for b in boards if b.get("serial_number") not in claimed]
        if len(candidates) == 1:
            return candidates[0]["device"]
        for b in candidates:
            if _probe_ohbot(b["device"]):
                return b["device"]
        return None

    def init(self, port_name: str = "") -> bool:
        """Connect to this robot's Ohbot board (idempotent). Loads calibration
        on first call. A missing/unassigned board is a graceful no-op."""
        if self._initialized:
            return self._available
        self._load_calibration()
        if not _OHBOT_LIB:
            if not self._warned_missing:
                _log("ohbot library not installed (pip install ohbot). Head control disabled.")
                self._warned_missing = True
            self._initialized = True
            return False
        target = self._resolve_port(port_name)
        if not target:
            if not self._warned_missing:
                _log(f"[{self.name}] no board assigned/found — head disabled (no-op).")
                self._warned_missing = True
            self._initialized = True
            self._available = False
            return False
        try:
            oh = _load_private_ohbot(self.name, target)
            if oh is None:
                raise RuntimeError("could not load private ohbot module")
            self._ohbot = oh
            conn_attr = getattr(oh, "connected", True)
            connected_ok = bool(conn_attr() if callable(conn_attr) else conn_attr)
            if not connected_ok:
                raise RuntimeError(f"no board responded on {target}")
            with self._lock:
                oh.reset()
            self._available = True
            self._port = target
            _log(f"[{self.name}] Ohbot head connected on {target} and reset to neutral.")
        except Exception as e:
            _log(f"[{self.name}] could not connect ({e!r}). Is the Ohbot app closed?")
            self._available = False
        self._initialized = True
        # Park everything at the calibrated centres so first impressions match
        # the saved calibration (the board's own reset puts them at 5).
        if self._available:
            self._autopin(target)
            excl = set(self._excluded_lip_motors())
            for m in self.supported_motors:
                if m in excl:
                    self._detach_motor(m)   # leave a strain-prone lip de-energized
                else:
                    self._move_internal(m, self.center(m), speed=3.0)
        self._start_auto_thread()
        return self._available

    def _autopin(self, target):
        """First successful connect with no registry entry pins this robot to the
        board's USB serial number, so it stays this robot's board across reboots."""
        reg = _load_registry()
        if (reg.get(self.name) or {}).get("serial_number"):
            return
        sn = _serial_for_port(target)
        if sn:
            assign_board(self.name, sn, target, driver=self.driver)
            _log(f"[{self.name}] pinned to board serial {sn} ({target}).")

    def close(self) -> None:
        self._auto_stop = True
        if _OHBOT_LIB and self._available and self._ohbot is not None:
            try:
                with self._lock:
                    self._ohbot.reset()
                    self._ohbot.close()
                    # ohbot.close() only detaches motors — free the serial port
                    # too so a later reconnect can reopen it.
                    ser = getattr(self._ohbot, "ser", None)
                    if ser is not None:
                        try:
                            ser.close()
                        except Exception:
                            _swallowed()
            except Exception as e:
                _log(f"[{self.name}] close() error: {e!r}")
        self._initialized = False
        self._available = False

    def reset(self) -> bool:
        """Return motors to CALIBRATED rest positions and turn off the LEDs."""
        if not self.init():
            return False
        try:
            with self._lock:
                self._ohbot.reset()
            excl = set(self._excluded_lip_motors())
            for m in self.supported_motors:
                if m in excl:
                    self._detach_motor(m)
                else:
                    self._move_internal(m, self.center(m), speed=4.0)
            return True
        except Exception as e:
            _log(f"[{self.name}] reset() error: {e!r}")
            return False

    def reconnect(self) -> bool:
        """Force a clean disconnect and reconnect — useful after closing/reopening
        the Ohbot app, plugging in a board, or if the serial link went stale."""
        self.close()
        self._initialized = False
        self._available = False
        self._warned_missing = False
        return self.init()

    # ---- Low-level move ----------------------------------------------------

    def _force_reattach(self, motor: int) -> None:
        """Clear the ohbot lib's cached attach flag so the next move() re-sends the
        attach (a0X) command.

        The lib's attach() only emits a0X when its isAttached[m] flag is False, then
        caches True forever. But some boards (Hexia's) silently drop every servo's
        attachment mid-session — a reset/brownout twitch the open-loop link can't
        report back — and the lib never learns, so it keeps streaming m0X moves to a
        detached servo: bytes leave, the servo sits dead (often after moving briefly,
        e.g. the jaw quitting partway through a sentence). Re-attaching before EVERY
        move (what the Web Serial driver already does with a0X) makes the servo
        recover on the very next frame. Attach is idempotent and causes no motion, so
        this is a no-op for a board (Blue's) that never drops attachment."""
        oh = self._ohbot
        ia = getattr(oh, "isAttached", None) if oh is not None else None
        if ia is None:
            return
        try:
            ia[int(motor)] = False
        except Exception:
            _swallowed()

    def _move_internal(self, motor: int, pos: float, speed: float = 5.0) -> bool:
        """Write to a motor; assumes init() ran and we want the raw pos. Does not
        bump the busy timer (used by the idle loop too)."""
        if not self._available or int(motor) not in self.supported_motors:
            return False
        try:
            pos_c = _clip(pos, _MIN_POS, _MAX_POS)
            with self._lock:
                self._force_reattach(int(motor))   # survive a board that drops servos
                self._ohbot.move(int(motor), pos_c, _clip(speed, 1.0, 10.0))
            self._last_pos[int(motor)] = float(pos_c)
            if int(motor) in (TOPLIP, BOTTOMLIP):
                self._note_lip_move()
            return True
        except Exception as e:
            _log(f"[{self.name}] move({motor},{pos},{speed}) error: {e!r}")
            return False

    def _note_lip_move(self) -> None:
        """A lip servo was just driven: make sure the rest watch is running."""
        self._lip_moved_at = time.time()
        if not self.relax_lips_at_rest:
            return
        with self._lip_rest_lock:
            if self._lip_rest_watching:
                return
            self._lip_rest_watching = True
        threading.Thread(target=self._lips_rest_watch,
                         name=f"{self.name}-lip-rest", daemon=True).start()

    def _lips_rest_watch(self) -> None:
        """Switch the lip servos off once the mouth has been still for
        _LIP_REST_RELAX_SEC with no talking under way.

        A lip at rest stays powered, holding its position. Where that rest
        presses on a mechanical stop (Blue's top lip, calibrated to 3.5, under
        the mouth's centre stop), the servo strains against it for as long as
        it is powered: it shakes, draws enough current to make the other
        servos twitch, and on 2026-12-15 kept Blue moving "as if talking" for
        minutes after he went quiet. A restart didn't help, because startup
        parks the lips at rest too; only detaching the lips stopped it. With
        the servos off the mouth stays where it is, and the next lip move
        re-attaches them (_force_reattach), so holding them gains nothing.
        Waits on an Event rather than time.sleep."""
        pause = threading.Event()
        while True:
            still_for = time.time() - self._lip_moved_at
            if self._lip_active or still_for < _LIP_REST_RELAX_SEC:
                pause.wait(max(0.05, _LIP_REST_RELAX_SEC - still_for))
                continue
            settled_at = self._lip_moved_at
            for m in (TOPLIP, BOTTOMLIP):
                if m in self.supported_motors:
                    self._detach_motor(m)
            with self._lip_rest_lock:
                if self._lip_moved_at == settled_at:
                    self._lip_rest_watching = False
                    return
            # A lip moved while they were being switched off: watch again.

    def current_pose(self):
        """Snapshot of the last commanded position per motor."""
        return {int(k): float(v) for k, v in self._last_pos.items()}

    def _move(self, motor: int, pos: float, speed: float = 5.0) -> bool:
        """Explicit (user/LLM-initiated) move. Bumps the busy timer."""
        if not self.init():
            return False
        self._mark_busy(1.0)
        return self._move_internal(motor, pos, speed)

    def move_raw(self, motor: int, pos: float, speed: float = 5.0) -> bool:
        """Drive a motor directly to an absolute position 0-10 (GUI sliders)."""
        return self._move(motor, pos, speed)

    # ---- Named, higher-level actions (calibration-aware) -------------------

    def look(self, direction: str, speed: float = 4.0) -> bool:
        """Turn/tilt the head: left, right, up, down, center."""
        d = (direction or "").lower().strip()
        if d in ("center", "centre", "forward", "front", "straight", "ahead"):
            self._move(HEADTURN, self.center(HEADTURN), speed)
            self._move(HEADNOD, self.center(HEADNOD), speed)
            return True
        spec = _LOOK_OFFSETS.get(d)
        if not spec:
            return False
        motor, off = spec
        return self._move(motor, self.center(motor) + off, speed)

    def nod_yes(self, times: int = 2) -> bool:
        """Nod up-and-down. Returns to calibrated rest at the end."""
        if not self.init():
            return False
        times = int(_clip(times, 1, 5))
        c = self.center(HEADNOD)
        self._mark_busy(times * 0.75 + 0.5)
        for _ in range(times):
            self._move_internal(HEADNOD, c - 2.0, speed=7)
            time.sleep(0.35)
            self._move_internal(HEADNOD, c + 2.0, speed=7)
            time.sleep(0.35)
        self._move_internal(HEADNOD, c, speed=6)
        return True

    def shake_no(self, times: int = 2) -> bool:
        """Shake side-to-side. Returns to calibrated rest at the end."""
        if not self.init():
            return False
        times = int(_clip(times, 1, 5))
        c = self.center(HEADTURN)
        self._mark_busy(times * 0.75 + 0.5)
        for _ in range(times):
            self._move_internal(HEADTURN, c - 2.0, speed=7)
            time.sleep(0.35)
            self._move_internal(HEADTURN, c + 2.0, speed=7)
            time.sleep(0.35)
        self._move_internal(HEADTURN, c, speed=6)
        return True

    def blink(self, times: int = 1) -> bool:
        """Quick eyelid blink(s). Returns lids to calibrated rest."""
        if not self.init():
            return False
        times = int(_clip(times, 1, 5))
        c = self.center(LIDBLINK)
        self._mark_busy(times * 0.4 + 0.2)
        for _ in range(times):
            self._move_internal(LIDBLINK, 0.0, speed=10)
            time.sleep(0.10)
            self._move_internal(LIDBLINK, c, speed=10)
            time.sleep(0.18)
        return True

    def expression(self, mood: str, speed: float = 5.0) -> bool:
        """Apply a named facial pose (positions relative to calibrated centres)."""
        m = (mood or "").lower().strip()
        pose = _EXPRESSIONS.get(m)
        if pose is None:
            return False
        if not self.init():
            return False
        self._mark_busy(0.8)
        for motor, off in pose.items():
            if motor in self.supported_motors:
                self._move_internal(motor, self.center(motor) + off, speed)
        if m == "wink":
            time.sleep(0.25)
            self._move_internal(LIDBLINK, self.center(LIDBLINK), speed=10)
        return True

    # ---- Custom expressions (user-saved poses) -----------------------------

    def list_expressions(self):
        """All available expression names: built-in + custom (user-saved)."""
        return {
            "builtin": sorted(_EXPRESSIONS.keys()),
            "custom": sorted((self._calibration.get("custom_expressions") or {}).keys()),
        }

    def save_expression(self, name, positions=None) -> bool:
        """Save a named pose. If positions is None, captures whatever each motor
        was last commanded to. Names that collide with built-ins are rejected."""
        name = (name or "").strip()
        if not name or name.lower() in _EXPRESSIONS:
            return False
        pose_src = positions if positions else self.current_pose()
        pose = {}
        for k, v in pose_src.items():
            try:
                m = int(k)
                if m not in self.supported_motors:
                    continue
                pose[m] = float(_clip(float(v), _MIN_POS, _MAX_POS))
            except Exception:
                continue
        cust = dict(self._calibration.get("custom_expressions") or {})
        cust[name] = pose
        self._calibration["custom_expressions"] = cust
        self._save_calibration()
        return True

    def delete_expression(self, name) -> bool:
        cust = dict(self._calibration.get("custom_expressions") or {})
        if name in cust:
            del cust[name]
            self._calibration["custom_expressions"] = cust
            self._save_calibration()
            return True
        return False

    def apply_expression(self, name, speed: float = 5.0) -> bool:
        """Apply ANY named expression (built-in or custom). Custom poses are
        absolute positions; built-ins are relative to calibrated centres."""
        if not self.init():
            return False
        nm = (name or "").strip()
        if nm.lower() in _EXPRESSIONS:
            return self.expression(nm)
        cust = (self._calibration.get("custom_expressions") or {}).get(nm)
        if not cust:
            return False
        self._mark_busy(0.8)
        for motor, pos in cust.items():
            if int(motor) in self.supported_motors:
                self._move_internal(int(motor), float(pos), speed)
        return True

    def eye_color(self, r: int, g: int, b: int) -> bool:
        if not self.init():
            return False
        # The eye LEDs read channels in G,R,B order: red requests lit the
        # eyes green and vice versa. Swap on the way out (see eye_swap_rg).
        if self._calibration.get("eye_swap_rg", True):
            r, g = g, r
        try:
            with self._lock:
                self._ohbot.eyeColour(int(_clip(r, 0, 10)), int(_clip(g, 0, 10)), int(_clip(b, 0, 10)))
            return True
        except Exception as e:
            _log(f"[{self.name}] eyeColour error: {e!r}")
            return False

    def eye_expression(self, mood: str) -> bool:
        """Set a display-only eye expression when the model supports one."""
        return False

    def say(self, text: str, lip_sync: bool = True) -> bool:
        """Speak via the Ohbot board's SAPI + native lip-sync. Blocks until done."""
        text = (text or "").strip()
        if not text:
            return False
        if not self.init():
            return False
        self._mark_busy(60.0)  # generous; ohbot.say blocks until done
        try:
            with self._lock:
                self._ohbot.say(text, untilDone=True, lipSync=bool(lip_sync))
            return True
        except Exception as e:
            _log(f"[{self.name}] say error: {e!r}")
            return False
        finally:
            self._busy_until = time.time() + 0.3

    # ---- Gestures (blue/gestures.py) ----------------------------------------
    # A gesture is a few timed key poses (offsets from the calibrated rest),
    # then back to rest. It never moves the lips, so lip-sync runs on beside
    # it; the idle loop stands aside while one plays (_gesture_until) and
    # leaves the motors a gesture holds where the gesture put them.

    def set_gesture_params(self, max_per_reply=None, min_gap=None) -> bool:
        """Per-head reply-gesture settings. Persists. None leaves one alone."""
        if max_per_reply is not None:
            self._calibration["gesture_max_per_reply"] = int(_clip(
                int(float(max_per_reply)), 0, _gestures.MAX_PER_REPLY_LIMIT))
        if min_gap is not None:
            self._calibration["gesture_min_gap"] = float(_clip(
                float(min_gap), *_gestures.MIN_GAP_RANGE))
        self._save_calibration()
        return True

    def _gestures_for_this_head(self):
        out = []
        try:
            for g in _gestures.library():
                frames = _gestures.adapt_frames(g, self.supported_motors)
                if not frames:
                    continue
                item = _gestures.to_json(dict(g, frames=frames))
                out.append(item)
        except Exception as e:
            _log(f"[{self.name}] gesture library unreadable: {e!r}")
        return out

    def reply_gesture_plan(self, text: str):
        """The gestures to play while this robot speaks `text`, under this
        head's cap: [{"name", "at", "cue"}], "at" in seconds at voice rate 1.
        Needs no board — a head on another device's USB plays the plan too."""
        try:
            return _gestures.plan_reply_gestures(
                text,
                max_per_reply=self._calibration.get(
                    "gesture_max_per_reply", _gestures.DEFAULT_MAX_PER_REPLY),
                min_gap=self._calibration.get(
                    "gesture_min_gap", _gestures.DEFAULT_MIN_GAP))
        except Exception as e:
            _log(f"[{self.name}] gesture plan failed: {e!r}")
            return []

    def _reply_gesture_refusal(self, now: float):
        """Why a reply gesture may not play right now, or None."""
        if int(self._calibration.get("gesture_max_per_reply", 0)) <= 0:
            return "gestures are off for this head"
        gap = float(self._calibration.get("gesture_min_gap", _gestures.DEFAULT_MIN_GAP))
        recent = [t for t in self._reply_gesture_times if now - t < 60.0]
        self._reply_gesture_times = recent
        if recent and now - recent[-1] < gap - _GESTURE_GAP_SLACK:
            return "too soon after the last gesture"
        if len(recent) >= _GESTURES_PER_MINUTE:
            return "the per-minute cap is reached"
        return None

    def play_gesture(self, name=None, gesture=None, reply: bool = False) -> dict:
        """Play a gesture by name (from the library) or an inline one (the
        /head editor's Try button). Returns at once; the motion runs on a
        thread. `reply=True` is a gesture cued by speech: it must be enabled
        and is held to the head's cap. A new gesture takes over from one
        still playing.

        Returns {"ok", "played", "reason"}."""
        if gesture is not None:
            g, _notes = _gestures.normalize_gesture(gesture)
        else:
            g = _gestures.find(name)
        if g is None:
            return {"ok": False, "played": False, "reason": "unknown gesture"}
        if reply and not g.get("enabled", True):
            return {"ok": True, "played": False, "reason": "gesture is switched off"}
        if not self.init():
            return {"ok": False, "played": False, "reason": "head not connected"}
        frames = _gestures.adapt_frames(g, self.supported_motors)
        if not frames:
            return {"ok": False, "played": False, "reason": "this head has none of its motors"}
        now = time.time()
        if reply:
            refusal = self._reply_gesture_refusal(now)
            if refusal:
                return {"ok": True, "played": False, "reason": refusal}
            self._reply_gesture_times.append(now)
        self._gesture_token += 1
        token = self._gesture_token
        duration = float(g.get("duration", 1.5))
        self._gesture_until = now + duration + 0.3
        self._gesture_thread = threading.Thread(
            target=self._gesture_run,
            args=(token, frames, duration, float(g.get("size", 1.0)),
                  float(g.get("return_speed", 4.0))),
            name=f"{self.name}-gesture-{g['name']}", daemon=True)
        self._gesture_thread.start()
        return {"ok": True, "played": True, "reason": "", "name": g["name"]}

    def _gesture_run(self, token, frames, duration, size, return_speed):
        """Play the key poses on their times, hold, then put back at rest
        every motor a gesture still holds — including ones an earlier
        gesture this one took over from had moved."""
        played_until = 0.0
        try:
            for fr in frames:
                wait = float(fr["t"]) - played_until
                if wait > 0:
                    time.sleep(wait)
                played_until = max(played_until, float(fr["t"]))
                if self._gesture_token != token or not self._available:
                    return
                for motor, off in fr["pose"].items():
                    m = int(motor)
                    if m in (TOPLIP, BOTTOMLIP) or m not in self.supported_motors:
                        continue
                    self._gesture_held.add(m)
                    self._move_internal(m, self.center(m) + float(off) * size,
                                        speed=float(fr.get("speed", 5.0)))
            wait = duration - played_until
            if wait > 0:
                time.sleep(wait)
        except Exception as e:
            _log(f"[{self.name}] gesture error: {e!r}")
        finally:
            if self._gesture_token == token:
                for m in sorted(self._gesture_held):
                    self._move_internal(m, self.center(m), speed=return_speed)
                self._gesture_held.clear()
                self._gesture_until = time.time() + 0.15

    def gesture_active(self) -> bool:
        return time.time() < self._gesture_until

    # ---- Lip flap during browser-side speech -------------------------------

    def _set_mouth(self, openness: float) -> None:
        """Drive both lip motors to a mouth openness from 0.0 (closed, at
        calibrated rest) to 1.0 (fully open). Per-lip polarity flags decide which
        direction is "open" on this unit (flip a checkbox in the GUI if opposite);
        per-lip travel comes from calibration so the swing can be sized to this
        unit's mouth. Targets are soft-clamped away from the absolute 0/10 ends
        so the flap can never pin the mechanism against a hard stop."""
        openness = _clip(openness, 0.0, 1.0)
        top_sign = -1.0 if self._calibration.get("lip_invert_top") else +1.0
        bot_sign = -1.0 if self._calibration.get("lip_invert_bottom") else +1.0
        top_rng = float(self._calibration.get("lip_top_range", _LIP_TOP_RANGE))
        bot_rng = float(self._calibration.get("lip_bottom_range", _LIP_BOTTOM_RANGE))
        flap_spd = float(_clip(self._calibration.get("lip_speed", _LIP_FLAP_SPEED), 1.0, 10.0))
        # Drive only the lip(s) selected by lip_drive; an excluded lip is left
        # detached (see lip_start / init) so it can't strain against a stop.
        excl = set(self._excluded_lip_motors())
        if TOPLIP not in excl:
            self._move_internal(
                TOPLIP,
                _clip(self.center(TOPLIP) + top_sign * top_rng * openness, _LIP_SOFT_MIN, _LIP_SOFT_MAX),
                speed=flap_spd)
        if BOTTOMLIP not in excl:
            self._move_internal(
                BOTTOMLIP,
                _clip(self.center(BOTTOMLIP) + bot_sign * bot_rng * openness, _LIP_SOFT_MIN, _LIP_SOFT_MAX),
                speed=flap_spd)

    def _lip_loop(self, my_token):
        """Continuous open/shut flap (fallback when no timed sequence is given)."""
        try:
            while self._lip_active and self._available and self._lip_token == my_token:
                self._set_mouth(random.uniform(0.78, 1.0))   # open
                time.sleep(random.uniform(0.08, 0.13))
                if not self._lip_active or self._lip_token != my_token:
                    break
                self._set_mouth(0.0)                          # closed
                time.sleep(random.uniform(0.07, 0.12))
        finally:
            if self._lip_token == my_token:
                self._set_mouth(0.0)

    def _lip_seq_loop(self, my_token, frames):
        """Play a timed mouth schedule: each frame is (openness 0-1, hold seconds).
        The browser builds these from the reply text so the jaw moves during words
        and CLOSES during the gaps — far more lifelike than a constant flap.

        The frame durations are only an ESTIMATE of the TTS rhythm. If the actual
        voice outlasts them (different voice/engine/rate — this is what froze
        Hexia's mouth mid-sentence while she kept talking), keep a gentle flap going
        after the frames until the browser's onend posts the stop, so the mouth
        never shuts while the voice is still speaking. Capped so a missing onend
        can't flap forever."""
        try:
            for openness, hold in frames:
                if not self._lip_active or self._lip_token != my_token or not self._available:
                    break
                self._set_mouth(openness)
                time.sleep(hold)
            else:
                # Frames done, no stop yet → speech is running long. Flap on.
                tail_deadline = time.time() + 90.0
                while (self._lip_active and self._lip_token == my_token
                       and self._available and time.time() < tail_deadline):
                    self._set_mouth(random.uniform(0.6, 1.0))
                    time.sleep(random.uniform(0.09, 0.14))
                    if not self._lip_active or self._lip_token != my_token:
                        break
                    self._set_mouth(0.0)
                    time.sleep(random.uniform(0.07, 0.12))
        finally:
            if self._lip_token == my_token:
                self._set_mouth(0.0)
                self._lip_active = False

    def lip_start(self) -> bool:
        """Begin the continuous lip-flap (fallback path). Idempotent-ish."""
        if not self.init():
            return False
        for m in self._excluded_lip_motors():
            self._detach_motor(m)
        self._lip_token += 1
        my = self._lip_token
        self._lip_active = True
        self._mark_busy(120.0)
        self._lip_thread = threading.Thread(
            target=self._lip_loop, args=(my,), name=f"{self.name}-lip-flap", daemon=True)
        self._lip_thread.start()
        return True

    def lip_play_sequence(self, frames) -> bool:
        """Play a timed mouth schedule (list of [openness, hold_seconds]).
        Supersedes any current flap/sequence. The realistic path used in speech."""
        if not self.init() or not frames:
            return False
        for m in self._excluded_lip_motors():
            self._detach_motor(m)
        self._lip_token += 1
        my = self._lip_token
        self._lip_active = True
        total = sum(h for _, h in frames)
        self._mark_busy(min(120.0, total + 1.0))
        self._lip_thread = threading.Thread(
            target=self._lip_seq_loop, args=(my, frames), name=f"{self.name}-lip-seq", daemon=True)
        self._lip_thread.start()
        return True

    def lip_stop(self) -> bool:
        """Stop any lip motion and close the mouth.

        Waits (briefly) for the flap thread to notice before closing: it checks
        the token only between frames, so a frame already under way used to
        land AFTER this close and leave the mouth open once the voice had
        stopped (found by tests/test_head_driver.py, 2026-12-15)."""
        self._lip_active = False
        self._lip_token += 1            # invalidate any running loop
        running = self._lip_thread
        if (running is not None and running.is_alive()
                and running is not threading.current_thread()):
            running.join(timeout=0.5)
        self._set_mouth(0.0)
        self._busy_until = time.time() + 0.3
        return True

    def _lip_sweep_run(self, my_token):
        """Drive each lip through its FULL motor range, one lip at a time, then
        return both to the calibrated rest. Diagnostic for "the lips don't
        move": the talking flap only travels a small band around the calibrated
        rest, so a rest parked in a mechanical dead zone (e.g. the top lip
        pressed below its centre stop) makes speech look frozen even though
        commands flow. The sweep shows where each lip's live zone actually is —
        and a lip that stays still across the whole sweep has a loose servo
        arm/linkage, not a software problem.

        The top lip is NOT swept below 4: with the jaw closed it rests on the
        mouth's centre stop near mid-range (it can only dip below when the jaw
        is wide open), so commands below that just stall the servo against the
        stop — and a stall can ratchet a loose servo horn a spline tooth,
        re-creating the very jam this tool diagnoses."""
        waypoints = {
            TOPLIP:    (4.0, 6.0, 8.0, 10.0, 5.0),
            BOTTOMLIP: (2.0, 5.0, 7.5, 10.0, 5.0),
        }
        try:
            for motor in (TOPLIP, BOTTOMLIP):
                for pos in waypoints[motor]:
                    if self._lip_token != my_token or not self._available:
                        return
                    self._move_internal(motor, pos, speed=3.0)
                    time.sleep(0.55)
                self._move_internal(motor, self.center(motor), speed=4.0)
                time.sleep(0.4)
        finally:
            if self._lip_token == my_token:
                self._set_mouth(0.0)

    def lip_sweep(self) -> bool:
        """Start the full-range lip sweep in the background (~8 s). Supersedes
        any running flap/sequence; a new lip action cancels the sweep."""
        if not self.init():
            return False
        self._lip_token += 1
        my = self._lip_token
        self._lip_active = False
        self._mark_busy(16.0)
        threading.Thread(
            target=self._lip_sweep_run, args=(my,),
            name=f"{self.name}-lip-sweep", daemon=True).start()
        return True

    def lip_relax(self) -> bool:
        """De-energize ONLY the lip servos (detach motors 4 & 5). For working
        on the mouth mechanism: a jammed lip servo holds (and buzzes) against
        the blockage and will overheat if left straining — relaxed, the lips
        can be moved by hand to feel where the mechanism binds. They re-attach
        automatically on the next lip command (talking, lip test/sweep, lip
        slider) or on reset/init, which park the lips at their centres."""
        if not self.init():
            return False
        self._lip_active = False
        self._lip_token += 1            # stop any flap/sequence/sweep first
        try:
            with self._lock:
                self._ohbot.detach(TOPLIP)
                self._ohbot.detach(BOTTOMLIP)
            return True
        except Exception as e:
            _log(f"[{self.name}] lip_relax error: {e!r}")
            return False

    def lip_is_active(self) -> bool:
        return bool(self._lip_active)

    # ---- Thoughtful idle motion --------------------------------------------

    def auto_enabled(self) -> bool:
        return bool(self._calibration.get("auto_movement", True))

    def auto_enable(self, on: bool) -> bool:
        """Turn the thoughtful idle loop on/off. Persisted."""
        self._calibration["auto_movement"] = bool(on)
        self._save_calibration()
        return True

    def _idle_return(self, motor, speed):
        """Put an idle-moved motor back at rest — unless a gesture started
        meanwhile and now holds it, which would be snapped out of its pose."""
        if motor in self._gesture_held:
            return
        self._move_internal(motor, self.center(motor), speed=speed)

    def _nudge(self, motor, offset, speed, hold_min, hold_max):
        """Offset a motor from its calibrated rest, hold briefly, return to rest.
        The offset is scaled by the idle amplitude slider."""
        c = self.center(motor)
        self._move_internal(motor, c + offset * self._idle_amp_mult(), speed=speed)
        time.sleep(random.uniform(hold_min, hold_max))
        self._idle_return(motor, speed)

    def _do_idle_motion(self):
        """Pick one small, natural-looking motion (scaled by amplitude slider)."""
        kind, spec = random.choice(_IDLE_RECIPES)
        if kind == "blink":
            self._move_internal(LIDBLINK, 0.0, speed=10)
            time.sleep(0.10)
            self._idle_return(LIDBLINK, 10)
        else:
            motor, choices, speed, hold_min, hold_max = spec
            self._nudge(motor, random.choice(choices), speed, hold_min, hold_max)

    def _auto_loop(self):
        """Background thread: subtle motions to keep the head looking alive.
          * idle (no speech) — runs when auto_enabled() and not mid-explicit-move.
          * speaking — gestures along more often while the lip-flap is active
            (bypasses _busy_until, which the lip thread bumps 120s).
        BOTH honour the auto_movement toggle: turning idle motion OFF keeps the head
        still even while talking, so a lip test/calibration moves ONLY the lips (the
        head/eye gestures were otherwise mistaken for the lip "not working")."""
        time.sleep(random.uniform(3.0, 6.0))  # don't fire the instant the server starts
        while not self._auto_stop:
            lo, hi = self._idle_interval_range()
            time.sleep(random.uniform(lo, hi))
            try:
                if not self._available or not self.auto_enabled():
                    continue   # idle motion off -> head stays still, even while talking
                if self.gesture_active():
                    continue   # a gesture has the head; idle motion would blur it
                if self._lip_active:
                    self._do_idle_motion()  # talking: gesture along (interval already tightened)
                elif time.time() >= self._busy_until:
                    self._do_idle_motion()
            except Exception as e:
                _log(f"[{self.name}] idle motion error: {e!r}")
                time.sleep(2.0)

    def _start_auto_thread(self):
        if self._auto_thread is not None and self._auto_thread.is_alive():
            return
        self._auto_stop = False
        self._auto_thread = threading.Thread(
            target=self._auto_loop, name=f"{self.name}-head-idle", daemon=True)
        self._auto_thread.start()


class PicohHead(RobotHead):
    """Three-servo Ohbot Picoh exposed through the common head interface.

    Picoh uses servo channels 0/1/5 for head nod, head turn and jaw. Channels
    2/3/6 control its LED-matrix pupils and blink animation. It has no physical
    top lip or head-roll servo, and its RGB light is in the base rather than the
    eyes. Keeping those capabilities explicit prevents the eight-motor Ohbot
    tuning/demo paths from driving nonexistent Picoh mechanisms.
    """

    driver = "picoh"
    # Casper's jaw keeps holding at rest: nobody has yet checked whether it
    # hangs open with its servo off, as Blue's mouth does not.
    relax_lips_at_rest = False
    supported_motors = (HEADNOD, HEADTURN, EYETURN, LIDBLINK, BOTTOMLIP, EYETILT)
    factory_centers = {**_DEFAULT_CENTERS, LIDBLINK: 10.0}
    supported_actions = (
        "nod_yes", "shake_no", "blink", "wink",
        "look_left", "look_right", "look_up", "look_down", "look_center",
        "happy", "sad", "surprised", "curious", "neutral",
    )
    color_target = "base"
    _EYE_SHAPES = {
        "neutral": "Eyeball",
        "happy": "Heart",
        "sad": "Sad",
        "surprised": "Large",
        "curious": "Eyeball",
    }
    _MOOD_EYE_SHAPES = {
        "neutral": "Eyeball",
        "alert": "Angry",
        "sad": "Sad",
        "somber": "Sad",
        "affection": "Heart",
        "happy": "Heart",
        "cheerful": "Heart",
        "curious": "SmallBall",
        "positive": "Large",
        "surprised": "Large",
    }
    _IDLE_RECIPES = [
        ("blink", None),
        ("blink", None),
        ("nudge", (HEADNOD, [-0.7, -0.4, 0.4, 0.7], 3, 0.5, 1.0)),
        ("nudge", (HEADTURN, [-0.9, -0.5, 0.5, 0.9], 3, 0.7, 1.2)),
        ("nudge", (EYETURN, [-1.2, 1.2], 6, 0.35, 0.7)),
        ("nudge", (EYETILT, [-1.0, 1.0], 6, 0.35, 0.7)),
    ]

    def __init__(self, name: str, calib_path: str):
        super().__init__(name, calib_path)
        self._calibration["centers"][LIDBLINK] = 10.0
        self._last_pos[LIDBLINK] = 10.0
        self._calibration["lip_drive"] = "bottom"
        self._calibration["eye_swap_rg"] = False

    def init(self, port_name: str = "") -> bool:
        if self._initialized:
            return self._available
        self._load_calibration()
        # Picoh has one physical jaw; preserve that invariant even if an old
        # calibration file was copied from an eight-motor Ohbot.
        # Its matrix blink is likewise a 0..10 animation amount, not a servo
        # centre that should inherit or retain an Ohbot calibration value.
        self._calibration["centers"][LIDBLINK] = 10.0
        self._last_pos[LIDBLINK] = 10.0
        self._calibration["lip_drive"] = "bottom"
        if not _PICOH_LIB:
            if not self._warned_missing:
                _log("picoh library not installed (pip install picoh). Casper head control disabled.")
                self._warned_missing = True
            self._initialized = True
            return False
        target = self._resolve_port(port_name)
        if not target:
            if not self._warned_missing:
                _log(f"[{self.name}] no Picoh board assigned/found — head disabled (no-op).")
                self._warned_missing = True
            self._initialized = True
            self._available = False
            return False
        try:
            picoh = _load_private_picoh(self.name, target)
            if picoh is None:
                raise RuntimeError("could not load private picoh module")
            self._ohbot = picoh
            connected_ok = bool(getattr(picoh, "connected", False))
            if not connected_ok:
                raise RuntimeError(f"no Picoh responded on {target}")
            self._available = True
            self._port = target
            self._autopin(target)
            try:
                with self._lock:
                    picoh.setEyeShape("Eyeball")
                    picoh.baseColour(0, 0, 0)
            except Exception:
                _swallowed()
            for motor in self.supported_motors:
                self._move_internal(motor, self.center(motor), speed=3.0)
            _log(f"[{self.name}] Picoh connected on {target} and parked at neutral.")
        except Exception as e:
            _log(f"[{self.name}] could not connect Picoh ({e!r}). Is the Ohbot app closed?")
            self._available = False
        self._initialized = True
        self._start_auto_thread()
        return self._available

    def close(self) -> None:
        self._auto_stop = True
        if self._available and self._ohbot is not None:
            try:
                self.lip_stop()
                with self._lock:
                    self._ohbot.baseColour(0, 0, 0)
                    self._ohbot.close()
                    ser = getattr(self._ohbot, "ser", None)
                    if ser is not None:
                        try:
                            ser.close()
                        except Exception:
                            _swallowed()
            except Exception as e:
                _log(f"[{self.name}] Picoh close() error: {e!r}")
        self._initialized = False
        self._available = False
        self._ohbot = None
        self._port = ""

    def reset(self) -> bool:
        if not self.init():
            return False
        try:
            with self._lock:
                self._ohbot.baseColour(0, 0, 0)
                self._ohbot.setEyeShape("Eyeball")
            for motor in self.supported_motors:
                self._move_internal(motor, self.center(motor), speed=4.0)
            return True
        except Exception as e:
            _log(f"[{self.name}] Picoh reset() error: {e!r}")
            return False

    def set_lip_drive(self, mode) -> bool:
        mode = str(mode or "").strip().lower()
        if mode not in ("bottom", "jaw"):
            return False
        self._calibration["lip_drive"] = "bottom"
        self._save_calibration()
        if self._available:
            self._move_internal(BOTTOMLIP, self.center(BOTTOMLIP), speed=4.0)
        return True

    def _set_mouth(self, openness: float) -> None:
        openness = _clip(openness, 0.0, 1.0)
        sign = -1.0 if self._calibration.get("lip_invert_bottom") else +1.0
        travel = float(self._calibration.get("lip_bottom_range", _LIP_BOTTOM_RANGE))
        speed = float(_clip(
            self._calibration.get("lip_speed", _LIP_FLAP_SPEED), 1.0, 10.0))
        self._move_internal(
            BOTTOMLIP,
            _clip(self.center(BOTTOMLIP) + sign * travel * openness,
                  _LIP_SOFT_MIN, _LIP_SOFT_MAX),
            speed=speed,
        )

    def _lip_sweep_run(self, my_token):
        try:
            for pos in (5.0, 6.5, 8.0, 9.0, 5.0):
                if self._lip_token != my_token or not self._available:
                    return
                self._move_internal(BOTTOMLIP, pos, speed=3.0)
                time.sleep(0.55)
            self._move_internal(BOTTOMLIP, self.center(BOTTOMLIP), speed=4.0)
        finally:
            if self._lip_token == my_token:
                self._set_mouth(0.0)

    def lip_relax(self) -> bool:
        if not self.init():
            return False
        self._lip_active = False
        self._lip_token += 1
        self._detach_motor(BOTTOMLIP)
        return True

    def expression(self, mood: str, speed: float = 5.0) -> bool:
        name = (mood or "").lower().strip()
        if name not in self.supported_actions:
            return False
        if not self.init():
            return False
        self._mark_busy(0.8)
        if name == "wink":
            try:
                with self._lock:
                    self._ohbot.move(LIDBLINK, 0.0, 10, 1)
                time.sleep(0.25)
                with self._lock:
                    self._ohbot.move(LIDBLINK, self.center(LIDBLINK), 10, 1)
                return True
            except Exception as e:
                _log(f"[{self.name}] Picoh wink error: {e!r}")
                return False
        shape = self._EYE_SHAPES.get(name)
        if shape:
            try:
                with self._lock:
                    self._ohbot.setEyeShape(shape)
            except Exception as e:
                _log(f"[{self.name}] Picoh eye shape error: {e!r}")
        offsets = {
            "neutral": {HEADNOD: 0, HEADTURN: 0, EYETURN: 0, EYETILT: 0},
            "happy": {HEADNOD: 0.8},
            "sad": {HEADNOD: -1.3},
            "surprised": {HEADNOD: 1.0},
            "curious": {HEADNOD: 0.7, HEADTURN: 1.0, EYETURN: 0.8},
        }.get(name, {})
        for motor, offset in offsets.items():
            self._move_internal(motor, self.center(motor) + offset, speed)
        return True

    def apply_expression(self, name, speed: float = 5.0) -> bool:
        if (name or "").strip().lower() in _EXPRESSIONS:
            return self.expression(name, speed)
        return super().apply_expression(name, speed)

    def eye_color(self, r: int, g: int, b: int) -> bool:
        """Mood colour maps to Picoh's illuminated base (its eyes are a matrix)."""
        if not self.init():
            return False
        try:
            with self._lock:
                self._ohbot.baseColour(
                    int(_clip(r, 0, 10)),
                    int(_clip(g, 0, 10)),
                    int(_clip(b, 0, 10)),
                )
            return True
        except Exception as e:
            _log(f"[{self.name}] Picoh baseColour error: {e!r}")
            return False

    def eye_expression(self, mood: str) -> bool:
        """Change only Picoh's matrix eyes, leaving head pose and jaw untouched."""
        name = (mood or "neutral").lower().strip()
        shape = self._MOOD_EYE_SHAPES.get(name)
        if not shape or not self.init():
            return False
        try:
            with self._lock:
                self._ohbot.setEyeShape(shape)
            return True
        except Exception as e:
            _log(f"[{self.name}] Picoh mood eye-shape error: {e!r}")
            return False

    def _do_idle_motion(self):
        kind, spec = random.choice(self._IDLE_RECIPES)
        if kind == "blink":
            self._move_internal(LIDBLINK, 0.0, speed=10)
            time.sleep(0.10)
            self._idle_return(LIDBLINK, 10)
            return
        motor, choices, speed, hold_min, hold_max = spec
        self._nudge(motor, random.choice(choices), speed, hold_min, hold_max)


# ===========================================================================
# Instances + registry of robots
# ===========================================================================

_CALIB_PATH = os.path.join(os.getcwd(), "data", "head_calibration.json")
_CALIB_PATH_HEXIA = os.path.join(os.getcwd(), "data", "head_calibration_hexia.json")
_CALIB_PATH_PICO = os.path.join(os.getcwd(), "data", "head_calibration_pico.json")

blue = RobotHead("blue", _CALIB_PATH)
hexia = RobotHead("hexia", _CALIB_PATH_HEXIA)
pico = PicohHead("pico", _CALIB_PATH_PICO)

_ROBOTS = {"blue": blue, "hexia": hexia, "pico": pico}


def get_head(name) -> RobotHead:
    """Fetch a robot head by name (defaults to Blue for unknown names)."""
    key = (name or _PRIMARY).strip().lower()
    if key in ("casper", "caspar", "picoh"):
        key = "pico"
    return _ROBOTS.get(key, blue)


def all_heads():
    return dict(_ROBOTS)


def reply_gestures(head_name, text):
    """The gesture plan for a reply spoken by this head's robot (see
    RobotHead.reply_gesture_plan). Pages schedule it against the speech.
    Never raises: a reply goes out with or without its gestures."""
    try:
        plan = getattr(get_head(head_name), "reply_gesture_plan", None)
        return list(plan(text) or []) if callable(plan) else []
    except Exception as e:
        _log(f"gesture plan for {head_name} failed: {e!r}")
        return []


def close_all():
    for h in _ROBOTS.values():
        try:
            h.close()
        except Exception:
            _swallowed()


def detect_boards():
    """Snapshot for the setup UI: every serial board, whether it answers the
    Ohbot-family handshake, and which robot (if any) it's pinned to. Ports currently
    held open by a connected head are reported as compatible without re-probing
    (you can't reopen a held port)."""
    reg = _load_registry()
    role_by_serial = {}
    driver_by_serial = {}
    for role, info in reg.items():
        sn = (info or {}).get("serial_number")
        if sn:
            role_by_serial[sn] = role
            driver_by_serial[sn] = (
                (info or {}).get("driver")
                or ("picoh" if role == "pico" else "ohbot")
            )
    held = {}
    for role, h in _ROBOTS.items():
        if getattr(h, "_available", False) and getattr(h, "_port", ""):
            held[h._port] = role
    boards = []
    for b in _list_boards():
        dev = b["device"]
        sn = b.get("serial_number")
        held_role = held.get(dev)
        version = "v2" if held_role else _probe_ohbot(dev)
        assigned_role = role_by_serial.get(sn)
        assigned_driver = driver_by_serial.get(sn)
        # Older Picohs commonly enumerate as Arduino Micro; newer Ohbrain
        # controllers use RP2040. This is a hint only—the explicit role/driver
        # assignment remains authoritative because both answer "v2".
        likely_picoh = b.get("vid") in (0x2341, 0x2A03)
        boards.append({
            "device": dev,
            "serial_number": sn,
            "vid": b.get("vid"),
            "pid": b.get("pid"),
            "description": b.get("description"),
            "ohbot_compatible": bool(version),
            "protocol_version": version,
            "assigned_to": assigned_role,
            "driver": (
                getattr(_ROBOTS.get(held_role), "driver", None)
                if held_role else assigned_driver
            ),
            "suggested_driver": (
                assigned_driver or ("picoh" if likely_picoh else "ohbot")
            ),
            "compatible_drivers": (
                ["ohbot", "picoh"] if version == "v2"
                else (["ohbot"] if version else [])
            ),
            "held_by": held_role,
        })
    return {"boards": boards, "registry": reg}


# ---- Back-compat module-level API (delegates to the default Blue instance) --
# Every existing `blue_head.<fn>(...)` call site keeps working unchanged.
init = blue.init
close = blue.close
reset = blue.reset
reconnect = blue.reconnect
is_available = blue.is_available
look = blue.look
nod_yes = blue.nod_yes
shake_no = blue.shake_no
blink = blue.blink
expression = blue.expression
apply_expression = blue.apply_expression
save_expression = blue.save_expression
delete_expression = blue.delete_expression
list_expressions = blue.list_expressions
eye_color = blue.eye_color
say = blue.say
move_raw = blue.move_raw
set_center = blue.set_center
center = blue.center
get_calibration = blue.get_calibration
auto_enable = blue.auto_enable
auto_enabled = blue.auto_enabled
set_idle_params = blue.set_idle_params
set_hf_sensitivity = blue.set_hf_sensitivity
set_lip_invert = blue.set_lip_invert
set_lip_ranges = blue.set_lip_ranges
set_lip_drive = blue.set_lip_drive
lip_start = blue.lip_start
lip_stop = blue.lip_stop
lip_play_sequence = blue.lip_play_sequence
lip_is_active = blue.lip_is_active
lip_sweep = blue.lip_sweep
lip_relax = blue.lip_relax
current_pose = blue.current_pose
