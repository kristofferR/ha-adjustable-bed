"""MH receiver subsets from nine frozen Android reports and their parser tables.

Revive Control 1.0.26, Idealbed 2.4.2, Best Mattress 1.1.1, Blvd Home 1.0.1,
HARMONY 1.0.0, MLILY Supreme 1.3.1, Nisco 1.1.1 (including A001),
Posh+ Lavish 2.8.4 (corrected audit and Dec 3 corrections) and Thomas Cole
Sleep 1.0.1 (Dec 5 Q1-Q11 and remote tab bindings). For the latter two
partial reports use only the established routes in docs/beds/richmat.md.
The separate receiver replays only the historical compatibility transcript.

Names, properties, initial state, response timing, travel, memory contents
and link loss are synthetic. A moving slider advances one unit per 100 ms,
sampled on delivered refreshes every 200 ms and on END. No hardware claim.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from scripts.wire_calls import Description, method, set_value

from . import FiniteProbe, Notify, Recipe, Route

_AUTO = ("revive", "idealbed", "best_mattress", "blvd_home", "harmony")
_CATALOG = ("mlily_supreme", "nisco")
BED_TYPES = (
    "doctor_sleep",
    "fafacasa",
    "posh_lavish",
    "rmbed",
    "rm_smart_bed",
    *(f"richmat_{app}" for app in (*_AUTO, *_CATALOG, "thomas", "sleep_receiver")),
)
_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_FEE9 = "0000fee9-0000-1000-8000-00805f9b34fb"
_W1 = "d44bc439-abfd-45a2-b575-925416129600"
_R1 = "d44bc439-abfd-45a2-b575-925416129601"
_G6_SERVICE = "2320567c-05cf-6eb4-c341-772851827e1b"
_G6 = "26f66991-68ee-c2be-444d-b95c3f2dc38a"


class _Unselected:
    """STAR is absent from all five name catalogs. No GATT role can be opened."""

    refusal = {
        "error": "ValueError",
        "detail": "The app has no model for this Bluetooth name; choose the model explicitly",
    }

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action != "before":
            raise ValueError("unselected model reached GATT")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "connect"
            and error == self.refusal["error"]
            and detail == self.refusal["detail"]
        ):
            return "No model matches the raw STAR prefix and no picker choice was made"
        if (
            name in ("head_stop", "back_stop", "legs_stop", "feet_stop", "stop_all")
            and error == "ConnectionError"
            and detail == "Richmat MH write role is not resolved"
        ):
            return "Without a model there is no write endpoint for release"
        return None


class _Compatibility:
    """Keep the three pre-existing exchanges, including the split Thomas input."""

    _ATTRIBUTES = bytes.fromhex(
        "fa2a28127b2253444d6f6465223a322c2253444d6f6465536574223a322c224c49223a312c225249223a307d"
    )

    def __init__(self, selected: bool) -> None:
        self.selected = selected
        self.requests = (
            (
                "fa025e01",
                "fa0330a512",
                "fa059614010301",
                "fa057414010302",
                "fa050714010101",
                "fa055914010100",
                "fa055214010201",
                "fa050c14010200",
            )
            if selected
            else ("fa0330a512", "fa025e01")
        )
        self.stage = -1

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if uuid != _G6:
            raise ValueError("wrong compatibility endpoint")
        if self.stage == -1 and action == "subscribe":
            if not self.selected:
                notify(uuid, self._ATTRIBUTES)
        elif (
            action != "write"
            or not 0 <= self.stage < len(self.requests)
            or data.hex() != self.requests[self.stage]
        ):
            raise ValueError("unexpected compatibility exchange")
        elif self.selected and self.stage == 0:
            notify(uuid, self._ATTRIBUTES[:40])
            notify(uuid, self._ATTRIBUTES[40:])
        self.stage += 1
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.selected:
            return None
        if name == "head_up" and not declared and error == "unsupported" and not detail:
            return "The separate receiver has no head motor"
        if (
            declared
            and error == "ValueError"
            and detail == "Select the physical sleep receiver before changing its settings"
            and name
            in {
                "select:ruf_richmat_sleep_mode=single",
                "select:ruf_richmat_sleep_mode=double",
                "switch:ruf_richmat_sleep_left_intervention=on",
                "switch:ruf_richmat_sleep_left_intervention=off",
                "switch:ruf_richmat_sleep_right_intervention=on",
                "switch:ruf_richmat_sleep_right_intervention=off",
            }
        ):
            return "The physical receiver has not been selected"
        return None


# Additional KEEP and ONCE bindings on the selected pages, after XML renames.
# The common arrows are 24..27 except for Thomas ZQRM (head only) and Waist.
_7I = ("3f 40 41 42", "2b 2c 2d 2e 2f 30 31 3c 45 46 48 58 5e 5f 61 62 63 64 66 b2 b3 f4 f5")
_3I = ("", "2b 2c 2d 2e 2f 30 31 45 62 66 b2 b3 f4 f5")
_AERM = ("3f 40", "23 2b 2c 2e 2f 31 3c 45 46 58 5e 5f 61 63 64 66 69 91 92")
_A7RM = ("", "2b 2e 31")
_BFRM = ("29 2a", "31 45 46 58 59 64 65 66 69")
_CFRM = ("3f 40 41 42 71 72", "2b 2e 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69 84")
_GARM = ("3f 40 41 42 71 72", "2b 2e 31 3c 48 4c 4e 5e 5f 61 63 84")
_T3RM = ("", "2b 2c 2e 2f 31 45 46 58 5d 64 66 69")
_UFRM = ("29 2a", "2b 2c 2e 2f 31 3c 45 48 4c 4e 58 59 5e 5f 61 63 64 65 66")
_4I = ("29", "2b 2c 2d 2e 2f 30 31 3c 45 46 48 58 5e 5f 61 62 63 64 66 69")
_KEYS = {
    "revive": {
        "vjrm": _A7RM,
        "vorm": ("3f 40 41 42", "2b 2c 2e 2f 31 3c 45 48 4c 4e 58 5f 61 63 64 66"),
        "7irm": _7I,
    },
    "idealbed": {
        "3i": _3I,
        "7i": _7I,
        "p6rm": ("3f 40 41 42", "2b 2e 31 3c 46 48 4c 4e 5e 69"),
    },
    "best_mattress": {
        "bfrm": _BFRM,
        "vsrm": ("3f 40", "2b 2e 31 3c 45 46 48 4c 4e 58 5e 5f 61 63 64 66 69 75"),
    },
    "blvd_home": {
        "bfrm": _BFRM,
        "eorm": ("3f 40", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69"),
    },
    "harmony": {
        "t3rm": _T3RM,
        "utrm": ("29 2a", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69"),
    },
    "mlily_supreme": {
        "garm": _GARM,
        "garm_mattress": _GARM,
        "cfrm": (_CFRM[0], _CFRM[1] + " c0"),
        "aerm": _AERM,
        "3i": ("", "2b 2c 2d 2e 2f 30 31 45 66 b2 b3 f4 f5"),
        "t2rm": ("3f 40", "31"),
    },
    "nisco": {
        "garm": (_GARM[0], _GARM[1] + " d4 d5 d6 d8"),
        "cfrm": _CFRM,
        "aerm": _AERM,
        "6brm": ("29 2a", ""),
        "cerm": ("29 2a", "2b 2c 2e 2f 31 45 46 58 64 66"),
        "t5rm": ("", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 5f 64 66 69"),
    },
    "posh_lavish": {
        "a7rm": _A7RM,
        "a7rm_split": _A7RM,
        "t3rm": _T3RM,
        "ufrm": _UFRM,
        "ufrm_fh": _UFRM,
        "u5rm": ("3f 40 41 42", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 5e 5f 61 63 64 66 69"),
        "vcrm": ("3f 40", "2b 2c 2e 2f 31 3c 45 48 4c 4e 58 59 5f 61 63 64 65 66"),
        "vfrm": ("3f 40 41 42", "2b 2e 31 45 48 4c 4e 58 5f 61 62 63 64 66"),
    },
    "thomas": {
        "2i": _A7RM,
        "3i": ("", "2b 2c 2e 2f 31 45 62 66"),
        "4i": _4I,
        "4i_2": _4I,
        "6brm": ("29 2a", ""),
        "6crm": ("29 2a", "31"),
        "7irm": _7I,
        "a5rn": (_CFRM[0], _CFRM[1] + " 50 d4 d5 d6"),
        "a7rn": ("3f 40 41 42", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 5f 61 63 64 66 69"),
        "acrn": ("", "31 45 62 66 bc"),
        "b1rn": ("", "31 45 46 62 66 69"),
        "bfrn": ("3f 40", "2b 2e 31 45 46 48 4c 4e 50 58 5e 5f 61 63 64 66 69"),
        "burn": ("", "2b 2c 2e 2f 31 45 46 48 4c 4e 50 58 5e 5f 61 63 64 66 69"),
        "c5rn": ("41 42 56 57", "2b 2c 2d 2e 2f 30"),
        "cfrm": _CFRM,
        "e6rm": ("3f 40 41 42 71 72 73 74", "2b 2c 2e 2f 31 45 46 66 69"),
        "earm": ("", "2b 2c 2e 2f 31 3c 45 46 48 4c 4e 58 5e 5f 61 63 64 66 69 f1"),
        "garm": (_GARM[0], _GARM[1] + " d4 d5 d6"),
        "hsrm": (
            "",
            "2b 2c 2d 2e 2f 30 31 3c 45 46 48 4c 4e 58 5e 5f 61 63 64 66 69 9c 9d 9e 9f a1 a2",
        ),
        "hxrm": ("3f 40", "31 3c 46 48 4c 4e 5e 5f 61 63 69 d4 d5 d6 d7"),
        "l7rm": ("", "2b 2e 31 3c 45 48 4c 4e 5e 62 66 bc"),
        "p2rm": ("29 2a 43 44 5b 5c", "2b 2c 2e 2f 3c 45 46 66 69 75"),
        "uyrm": ("29 2a", "2b 2e 31 3c 45 46 48 4c 4e 5e 5f 61 63 66 69"),
        "uzrm": ("29 2a", "2b 2c 2d 2e 2f 30 31 45 48 4c 4e 58 59 5f 61 62 63 64 65 66"),
        "waist": ("", ""),
        "y5rm": ("", "2b 2c 2e 2f 31"),
        "zqrm": ("", "2d 30 31 3c 48 4c 4e 5e 5f 61 63 84 b2 b3"),
    },
}

_VERSION = "6e9a000008"
_TYPED = (
    "6e9a100018",
    "6e9a300139",
    "6e9a30023a",
    "6e9a30033b",
    "6e9a30043c",
    "6e9aa000a8",
    "6e9ab000b8",
)
_THOMAS_V2 = (
    _VERSION,
    "6e9a100018",
    "6e9a300139",
    "6e9aa000a8",
    "6e08010178",
    "6e2008010300009a",
    "6e2008010500009c",
    "6e20080b020000a3",
    "6e20080201000099",
)
_COLOR_PAGE = ("a5rn", "bfrn", "burn", "hxrm")
_CALENDAR_LIST = "6e2008050100009c"
_MEMORY = {0x2B: 0x2E, 0x2C: 0x2F, 0x2D: 0x30, 0xB3: 0xB2, 0xF5: 0xF4}
# Slider IDs in the typed maps. Thomas 4i_2 uses the one-based Mode1/Mode2
# codes in the older format. 2i, 3i and 4i have a separate VER2 record.
_TYPED_LIMITS: dict[tuple[str, str, int], dict[int, int]] = {
    ("revive", "7irm", 1): {0: 70, 1: 45, 3: 25},
    ("idealbed", "7i", 1): {0: 70, 1: 45, 3: 25},
    ("nisco", "cerm", 1): {0: 58, 1: 42},
    ("thomas", "4i_2", 1): {1: 35, 2: 30},
    ("thomas", "2i", 2): {1: 180, 2: 180},
    ("thomas", "3i", 2): {1: 180, 2: 180},
    ("thomas", "4i", 2): {1: 35, 2: 30},
    ("thomas", "7irm", 2): {0: 70, 1: 45, 3: 25},
    # Startup queries alone do not establish angle feedback.
    ("posh_lavish", "a7rm", 1): {},
    ("mlily_supreme", "3i", 1): {},
    ("thomas", "waist", 1): {},
}


def _sum(body: bytes) -> bytes:
    return body + bytes((sum(body) & 255,))


def _status(field: int, value: int) -> bytes:
    return _sum(bytes((0x6E, 0x90, field, value)))


def _record(group: int, prop: int, payload: bytes) -> bytes:
    return _sum(bytes((0x6E, 0x20, 7 + len(payload), group, prop, 2)) + payload)


def _startup(app: str, version: int, *, clock: bool) -> tuple[str, ...]:
    if version == 2:
        return _THOMAS_V2
    tasks = (_VERSION, "6e02010071", "6e08010178")
    if clock:
        tasks += ("clock", "seconds")
    tasks += ("6e0a000179",)
    if app not in _CATALOG:
        tasks += ("6e1a000088",)
    tasks += ("5e1a000179", "5e1b00017a", "6e2100008f")
    if app in _AUTO or app == "thomas":
        tasks += ("6e22000090",)
    tasks += _TYPED if version == 1 else ("6e9ac000c8",)
    if app == "thomas":
        tasks += ("6e15010185",)
    return tasks


class MH:
    """A single subscribed target. Memory and travel survive a dropped link."""

    loss_deadline_ms = 127

    def __init__(
        self, app: str, model: str, mode: int, options: Mapping[str, Any], *, w1: bool
    ) -> None:
        self.app, self.model, self.mode = app, model, mode
        self.options = options
        self.tx, self.rx = (_W1, _R1) if w1 else (_TX, _RX)
        self.version = options.get("version", 0)
        self.extended = self.version == 2 and model in ("2i", "3i", "4i")
        self.indexed = app == "revive" and model == "7irm"
        self.led = bool(options.get("led"))
        self.init = _startup(
            app,
            self.version,
            clock=app in ("revive", "idealbed")
            and self.version == 1
            and bool(options.get("alarm")),
        )
        self.stage = -1
        self.pending = ""
        self.low = 0
        self.sample_ms = self.last_ms = 0
        self.pressed: int | None = None
        self.pillow_side: int | None = None
        self.fixed = app in _CATALOG and model in ("aerm", "6brm")
        keep, taps = _KEYS[app][model]
        common = {"waist": "", "zqrm": "24 25 "}.get(model, "24 25 26 27 ")
        self.keep = bytes.fromhex(common + keep)
        self.keys = self.keep + bytes.fromhex(taps)
        if app == "mlily_supreme" and model == "3i" and self.version == 1:
            # The typed M3 save widget actually sends the M4 save byte.
            self.keys = self.keys.replace(b"\x2d", b"")
        self.limits = _TYPED_LIMITS.get((app, model, self.version), {})
        initial = options.get("angles", [0] * len(self.limits))
        self.angles = dict(zip(self.limits, initial, strict=True))
        if any(not 0 <= self.angles[axis] <= limit for axis, limit in self.limits.items()):
            raise ValueError("initial MH angle outside the selected slider range")
        self.memory: dict[int, dict[int, int]] = {}
        self.zones = {1: 0, 2: 0}
        self.record: bytes | None = None
        self.detecting = False
        self.locked = False

    @property
    def countdown(self) -> bool:
        # VORM has no alarm map. On the VER1 catalog pages LED replaces the
        # earlier alarm flag. Thomas CFRM has no legacy alarm control.
        return (
            bool(self.options.get("alarm"))
            and self.model not in ("aerm", "6brm", "t2rm", "cerm", "vorm")
            and not (self.app == "thomas" and self.model == "cfrm")
            and not (self.version == 1 and self.led)
        )

    @property
    def loss_probe(self) -> bool:
        return (self.app == "nisco" and self.model == "cerm") or (
            self.app == "thomas"
            and self.model in _COLOR_PAGE
            and bool(self.options.get("led_on_reconnect"))
        )

    def _angle(self, axis: int, notify: Notify) -> None:
        # The 4i_2 foot slider's "02" code cannot match a two-bit legacy reply.
        if self.model == "4i_2" and axis == 2:
            return
        value = self.angles[axis]
        frame = (
            _record(1, 3, bytes((axis, 0, value)))
            if self.extended
            else _status(0x30 | (axis << 2), value)
        )
        notify(self.rx, frame)

    def _setup(self, data: bytes, notify: Notify) -> None:
        frame = data.hex()
        expected = self.init[self.stage]
        if expected in ("clock", "seconds"):
            self._clock(data)
        elif frame != expected:
            raise ValueError(f"expected {expected} at {self.app} startup, got {frame}")
        self.stage += 1
        if frame == _VERSION and self.version:
            # The version marker ends in ff, even on Thomas VER2.
            notify(self.rx, bytes((0x6E, 0x90, 0, self.version, 0xFF)))
        elif frame == "6e08010178" and self.options.get("alarm"):
            notify(self.rx, bytes.fromhex("6e09010179" if self.indexed else "6e09010078"))
        elif frame == "6e0a000179" and self.led:
            notify(self.rx, bytes.fromhex("6e0e00037f"))
        elif frame == "6e1a000088" and self.options.get("aroma"):
            notify(self.rx, bytes.fromhex("6e1a000189"))
        elif frame == "6e9ac000c8" and self.options.get("detection"):
            notify(self.rx, bytes.fromhex("6e90c101c0"))
        elif frame == "5e1a000179" and self.options.get("mattress") == "normal":
            for side in (1, 2):
                notify(
                    self.rx,
                    _sum(
                        bytes.fromhex("5e1a0001010202010302040105000600070108")
                        + bytes((side,))
                        + bytes.fromhex("09020b0102071e")
                    ),
                )
        elif frame == "5e1b00017a" and self.options.get("mattress") == "waist":
            table = (
                bytes.fromhex("5e1b0001") + bytes(26)
                if self.app == "thomas"
                else bytes.fromhex("5e1b00010102020103020403050106020703080109020a030b010302071e")
            )
            notify(self.rx, _sum(table))
        elif data[:3] == b"\x6e\x9a\x30" and not self.extended:
            axis = data[3] - 1
            if axis in self.angles:
                self._angle(axis, notify)
        elif frame == "6e2008010300009a" and self.extended:
            notify(self.rx, _record(1, 3, bytes((1, 0, self.angles[1], 2, 0, self.angles[2]))))
        elif frame == "6e9aa000a8" and self.model in ("7irm", "7i", "4i_2"):
            notify(self.rx, _status(0xA0, self.zones[2] << 3 | self.zones[1]))
        elif frame == "6e20080201000099" and self.model == "4i":
            notify(self.rx, _record(2, 1, bytes((1, self.zones[1], 2, self.zones[2]))))

    def _travel(self, code: int, now: int, notify: Notify) -> None:
        if not self.angles:
            return
        axes = tuple(self.angles)
        if code in (0x24, 0x25):
            moving = axes[:1]
        elif code in (0x26, 0x27):
            moving = axes[1:2]
        elif code in (0x29, 0x2A):
            moving = axes[:2]
        elif code in (0x41, 0x42):
            moving = axes[2:]  # The typed 7i/7irm pillow is Motor4.
        else:
            return
        delta = (now - self.sample_ms) // 100
        self.sample_ms += delta * 100
        if code in (0x25, 0x27, 0x2A, 0x42):
            delta = -delta
        for axis in moving:
            updated = min(self.limits[axis], max(0, self.angles[axis] + delta))
            if self.angles[axis] != updated:
                self.angles[axis] = updated
                self._angle(axis, notify)

    def _release(self, now: int, notify: Notify) -> None:
        code, self.pressed = self.pressed, None
        if code is None or not self.angles:
            return
        if code in self.keep:
            self._travel(code, now, notify)
        elif code in _MEMORY:
            self.memory[_MEMORY[code]] = self.angles.copy()
        elif code in self.memory or code == 0x31:
            self.angles = self.memory.get(code, dict.fromkeys(self.angles, 0)).copy()
            for axis in self.angles:
                self._angle(axis, notify)
            if not self.extended:
                notify(self.rx, _status(0x40, code))

    def _key(self, mode: int, code: int, now: int, notify: Notify) -> None:
        # On these legacy pages the left/right or mode picker changes subsequent
        # buttons locally. A running gesture still owns its original mode.
        if self.pressed is None and self.model in ("a7rn", "acrn", "burn", "l7rm", "b1rn"):
            if mode > (2 if self.model == "b1rn" else 1):
                raise ValueError("unavailable Thomas side")
            self.mode = mode
        if mode != (0 if code == 0xC0 else self.mode):
            raise ValueError("wrong MH transmit mode")
        if code == 0x6E:
            self._release(now, notify)
            return
        if self.pressed is not None:
            if (
                code != self.pressed
                or code not in self.keep
                or now - self.last_ms != (150 if self.fixed else 100)
            ):
                raise ValueError("MH key or cadence changed before release")
            if now - self.sample_ms >= 200:
                self._travel(code, now, notify)
        elif code not in self.keys and not (
            code == 0x75
            and self.led
            and self.app == "thomas"
            and self.model in (*_COLOR_PAGE, "garm")
        ):
            raise ValueError(f"unbound {self.app} {self.model} key {code:02x}")
        elif code == 0x84 and self.model != "zqrm":
            if self.app != "nisco":
                return
            self.locked = not self.locked
            notify(self.rx, _sum(bytes((0x6E, 0x23, int(not self.locked), 0x84))))
            return
        elif code == 0xC0:
            return  # MLILY's light lock is a direct, mode-zero write.
        else:
            self.sample_ms = now
        self.pressed = code
        self.last_ms = now

    def _clock(self, data: bytes) -> None:
        if (
            len(data) == 5
            and data[:2] == b"\x6e\x13"
            and not self.pending
            and data[2] < 24
            and data[3] < 60
        ):
            self.pending = "seconds"
        elif (
            len(data) == 5
            and data[:2] == b"\x6e\x14"
            and self.pending == "seconds"
            and data[2] < 60
            and data[3] == 0xFF
        ):
            self.pending = ""
        else:
            raise ValueError("bad MH clock pair")

    def _countdown(self, data: bytes, notify: Notify) -> None:
        _, kind, value, code, _ = data
        slot = 3 if self.indexed else 0
        if kind == 5 and code == slot and not self.pending:
            self.low = value
            self.pending = "countdown"
        elif kind == 6 and self.pending == "countdown":
            minutes = value << 8 | self.low
            if (minutes == 0 and code != 0) or (
                minutes and (minutes > 1440 or code != (0x30 if slot else 0x2E))
            ):
                raise ValueError("bad MH alarm duration or wake action")
            self.pending = ""
            # Only these parsers establish the exact save and cancel acknowledgments.
            if self.app in ("revive", "idealbed", "nisco"):
                notify(self.rx, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        else:
            raise ValueError("bad MH countdown order or slot")

    def _calendar(self, data: bytes, notify: Notify) -> None:
        if data.hex() == _CALENDAR_LIST and self.pending in ("", "list"):
            self.pending = ""
            if self.record:
                notify(self.rx, _record(5, 1, self.record))
        elif data[3:6] == b"\x08\x02\x01" and len(data) == 12 and not self.pending:
            self.pending = "date"
        elif data[3:6] == b"\x08\x03\x01" and len(data) == 13 and self.pending == "date":
            _, month, day, hour, minute, second = data[6:-1]
            if not (
                1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60 and second < 60
            ):
                raise ValueError("invalid Thomas local date/time")
            self.pending = ""
        elif data[3:6] == b"\x05\x01\x01" and len(data) == 13 and not self.pending:
            slot, bed, hour, minute, preset, week = data[6:-1]
            if not (
                1 <= slot <= 7
                and bed == 0
                and hour < 24
                and minute < 60
                and preset == 0x45
                and week & 1
            ):
                raise ValueError("invalid Thomas calendar record")
            self.record = data[6:-1]
            self.pending = "list"
        elif (
            data[3:6] == b"\x05\x02\x01"
            and len(data) == 8
            and self.record
            and self.record[0] == data[6]
            and not self.pending
        ):
            self.record = None
            self.pending = "list"
        else:
            raise ValueError("bad Thomas calendar order or slot")

    def _extended(self, data: bytes, notify: Notify) -> None:
        if len(data) != data[2]:
            raise ValueError("bad Thomas record length")
        if self.model == "b1rn":
            self._calendar(data, notify)
        elif self.extended and len(data) == 10 and data[3:6] == b"\x01\x03\x01":
            axis, sign, value = data[6:-1]
            if sign or axis not in self.limits or value > self.limits[axis]:
                raise ValueError("invalid Thomas motor target")
            self.angles[axis] = value
            self._angle(axis, notify)
        elif self.model == "4i" and len(data) == 9 and data[3:6] == b"\x02\x01\x01":
            zone, value = data[6:-1]
            if zone not in self.zones or value > 7:
                raise ValueError("invalid Thomas massage target")
            self.zones[zone] = value
            notify(self.rx, _record(2, 1, bytes((1, self.zones[1], 2, self.zones[2]))))
        else:
            raise ValueError("unexpected Thomas record")

    def _typed(self, field: int, value: int, notify: Notify) -> None:
        if field == 0xC2 and self.options.get("detection"):
            if value != (0x20 if self.detecting else 0x10):
                raise ValueError("detection start/stop out of order")
            self.detecting = not self.detecting
        elif (
            field in (0x14, 0x18, 0x1C)
            and not value
            and (self.model == "7irm" or (self.app, self.model) == ("mlily_supreme", "3i"))
            and self.version
        ):
            pass  # The mode selector is independent of the key's transmit byte.
        elif field == 0xA0 and self.model in ("4i_2", "7i", "7irm") and value < 64:
            self.zones.update({1: value & 7, 2: value >> 3})
        elif field in (0x30, 0x34, 0x38, 0x3C) and not self.extended:
            axis = (field >> 2) & 3
            if axis not in self.limits or value > self.limits[axis]:
                raise ValueError("invalid MH motor target")
            self.angles[axis] = value
            self._angle(axis, notify)
            return
        else:
            raise ValueError("unexpected MH typed control")
        notify(self.rx, _status(field, value))

    def _mattress(self, data: bytes, notify: Notify) -> None:
        _, side, key, value = data[:4]
        if self.options.get("mattress") == "normal" and side in (1, 2):
            ranges = {
                1: (1, 3),
                2: (0, 3),
                3: (1, 4),
                4: (0, 3),
                5: (0, 4),
                6: (0, 2),
                7: (1, 3),
                9: (1, 3),
            }
            if key == 11 and len(data) == 10 and value in (1, 2):
                intensity, hour, minute, now_hour, now_minute = data[4:-1]
                if (
                    1 <= intensity <= 3
                    and max(hour, now_hour) < 24
                    and max(minute, now_minute) < 60
                ):
                    notify(self.rx, _sum(data[:7]))
                    return
            if key == 11 and len(data) == 5 and value == 0x10:
                notify(self.rx, data)
                return
            if len(data) == 5 and key in ranges and ranges[key][0] <= value <= ranges[key][1]:
                if key == 6:
                    self.pillow_side = side if value else None
                notify(self.rx, data)
                return
        elif self.options.get("mattress") == "waist" and side == 3:
            if len(data) == 5 and (
                key == 1
                and value <= 9
                or 2 <= key <= 4
                and value <= 3
                or 5 <= key <= 10
                and 1 <= value <= 3
                or key == 11
                and value in (0x10, 0x11, 0x12)
            ):
                notify(self.rx, data)
                return
            if len(data) == 11 and key == 11 and value in (1, 2):
                target, intensity, hour, minute, now_hour, now_minute = data[4:-1]
                if (
                    1 <= target <= 3
                    and 1 <= intensity <= 3
                    and max(hour, now_hour) < 24
                    and max(minute, now_minute) < 60
                ):
                    notify(self.rx, _sum(data[:8]))  # No sender clock in the nine-byte status.
                    return
        raise ValueError("unexpected mattress side or setting")

    def _light(self, data: bytes) -> None:
        if not (self.led or (self.app, self.model) == ("best_mattress", "vsrm")):
            raise ValueError("no MH lighting page")
        if len(data) == 10 and data[:3] == b"\x6e\x0c\xff" and data[5:7] == b"\x6e\x0d":
            if data[:5] != _sum(data[:4]) or data[5:] != _sum(data[5:9]):
                raise ValueError("invalid RGB halves")
            return
        if len(data) == 5 and data[1] == 0x0B:
            value = int.from_bytes(data[2:4], "big")
            if self.app == "mlily_supreme":
                if data[2] == self.mode:  # Mode replaces the timer's high byte here.
                    return
            elif value == 65535 or (
                value in range(60, 901, 60)
                if self.app == "thomas" and self.model == "garm"
                else 1 <= value <= 300
            ):
                return
        raise ValueError("bad MH light control")

    def _control(self, data: bytes, now: int, notify: Notify) -> None:
        kind, a, b = data[1:4]
        if self.pressed is not None and data[:2] != b"\x6e\x01":
            raise ValueError("missing MH release")
        if self.pillow_side and data[:4] != bytes((0x5E, self.pillow_side, 6, 0)):
            raise ValueError("missing same-side mattress pillow stop")
        if (
            self.pending
            and kind
            != {
                "seconds": 0x14,
                "countdown": 6,
                "date": 0x20,
                "list": 0x20,
                "aroma2": 0x1C,
                "aroma3": 0x1D,
            }[self.pending]
        ):
            raise ValueError(f"missing MH {self.pending}")
        if data[0] == 0x5E:
            self._mattress(data, notify)
        elif data[0] != 0x6E:
            raise ValueError("unexpected MH header")
        elif kind == 0x20 and self.app == "thomas":
            self._extended(data, notify)
        elif kind in (0x0B, 0x0C):
            self._light(data)
        elif len(data) != 5:
            raise ValueError("unexpected MH length")
        elif kind == 1:
            self._key(a, b, now, notify)
        elif kind == 0x88:
            self._typed(a, b, notify)
        elif kind in (5, 6) and self.countdown:
            self._countdown(data, notify)
        elif kind in (0x13, 0x14) and self.extended:
            self._clock(data)
        elif (
            kind == 0x13
            and a == self.mode
            and (self.app, self.model) in (("nisco", "garm"), ("nisco", "cfrm"), ("thomas", "garm"))
            and b in ((0, 0x45, 0x46) if self.model == "cfrm" else (0, 0x46))
        ):
            return  # Direct snore selection. No separate END.
        elif (
            self.model == "uyrm"
            and self.options.get("aroma")
            and not b
            and (kind, self.pending) in ((0x1B, ""), (0x1C, "aroma2"), (0x1D, "aroma3"))
            and 1 <= a <= (12 if kind == 0x1D else 60)
        ):
            self.pending = {0x1B: "aroma2", 0x1C: "aroma3", 0x1D: ""}[kind]
        else:
            raise ValueError(f"unexpected {self.app} {self.model} frame {data.hex()}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.stage, self.pending, self.pressed = -1, "", None
            self.pillow_side = None
            self.led = self.led or bool(self.options.get("led_on_reconnect"))
            self.detecting = False
        elif action == "before":
            if (
                self.stage != len(self.init)
                or self.pressed is not None
                or self.pillow_side
                or self.pending
            ):
                raise ValueError(
                    f"unfinished MH exchange ({self.model}, stage {self.stage}, "
                    f"key {self.pressed}, next {self.pending})"
                )
        elif action == "subscribe" and uuid == self.rx and self.stage == -1:
            self.stage = 0
        elif action != "write" or uuid != self.tx or self.stage < 0:
            raise ValueError("wrong or unsubscribed MH endpoint")
        elif len(data) < 5 or (data[:2] != b"\x6e\x0c" and _sum(data[:-1]) != data):
            raise ValueError("invalid MH length or checksum")
        elif self.stage < len(self.init):
            self._setup(data, notify)
        else:
            self._control(data, now_ms, notify)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            return None
        if self.app == "thomas" and self.model in _COLOR_PAGE and not self.options.get("led"):
            if (
                name == "lights_off"
                and error == "ServiceValidationError"
                and detail
                == ("This control is unavailable on the selected Thomas Cole Sleep layout.")
            ):
                return "No LED capability reply for the separate off button on this connection"
        if (
            name == "fault:link_loss"
            and self.loss_probe
            and error == "ConnectionError"
            and detail == "GATT link lost during write"
        ):
            return "The link dropped during the head command"
        return None


def _alarm(enabled: bool, *, slot: int = 1, side: str | None = None) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": 7 if enabled else 0,
                "minute": 30 if enabled else 0,
                "weekdays": list(range(7)) if side and enabled else [],
                "slot": slot,
                "wake_action": "memory_1" if not side and enabled and slot == 1 else "none",
                "mattress_side": side,
                "massage_intensity": 2,
                "record_identity": None,
                "reference_time": "local_start",
            }
        },
    )


def _recipe(bed: MH) -> Recipe:
    extra: dict[str, Description] = {}
    observe: dict[str, tuple[str, ...]] = {}
    loss_ms = None
    if bed.app != "thomas" and bed.countdown:
        slot = 3 if bed.indexed else 1
        extra["alarm:enable"] = _alarm(True, slot=slot)
        extra["alarm:disable"] = _alarm(False, slot=slot)
    if bed.options.get("mattress"):
        side = "right" if bed.options["mattress"] == "normal" else "both"
        extra["mattress:enable_alarm"] = _alarm(True, side=side)
        extra["mattress:disable_alarm"] = _alarm(False, side=side)
    if bed.model == "waist":
        tap = set_value("select", "richmat_mh_waist_mode", "left_relax")
        return Recipe(bed, extra=extra, finite=FiniteProbe(tap, 5, 3, cancel_only=True))
    if bed.model == "b1rn":
        observe = dict.fromkeys(
            ("thomas_bed_alarm_set", "thomas_bed_alarm_cancel"), ("calendar_alarms",)
        )
    if bed.options.get("aroma"):
        extra["aroma:timers"] = method("richmat_mh_aroma", 60, 30, 2)
    if bed.loss_probe:
        loss_ms = 3
        extra["fault:link_loss"] = method("move_head_up")
        extra["probe:after_reconnect"] = method("move_head_up")
    if bed.options.get("led_on_reconnect"):
        extra["probe:lights_off"] = method("lights_off")
    if bed.model in ("7i", "7irm", "cerm"):
        # The standard plan programs the slot before moving the sliders.
        extra["probe:recall_saved"] = method("preset_memory", 2)
    control = None
    if bed.app in (*_CATALOG, "posh_lavish"):
        control = "mh_25" if bed.angles else "mh_24"
    return Recipe(
        bed,
        extra=extra,
        observe_after=observe,
        lease_control=control,
        lease_up=not bed.angles,
        renew=(1200, 800),
        loss_after_ms=loss_ms,
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type == "doctor_sleep":
        from . import _doctor_sleep

        return _doctor_sleep.build(route)
    if route.bed_type == "fafacasa":
        from . import _fafacasa

        return _fafacasa.build(route)
    if route.bed_type in ("rmbed", "rm_smart_bed"):
        from . import _rmbed

        return _rmbed.build(route)
    if route.bed_type not in BED_TYPES:
        return None
    app = route.bed_type.removeprefix("richmat_")
    services = route.layout.get("services", {})
    props = route.layout.get("properties")
    if app == "sleep_receiver" or route.variant == "sleep":
        selected = app == "sleep_receiver" and route.variant == "thomas"
        if not selected and not (app in _CATALOG and route.variant == "sleep"):
            return None
        if (
            services != {_G6_SERVICE: [_G6]}
            or props
            or route.receiver_options
            or selected != bool(route.entry_data.get("address"))
        ):
            return None
        return Recipe(_Compatibility(selected), blocked_hold=True)

    w1 = _N1 not in services
    if w1:
        if (
            app != "idealbed"
            or route.variant != "model_7i"
            or services != {_FEE9: [_W1, _R1]}
            or props != {_W1: ["write"], _R1: ["notify"]}
        ):
            return None
    elif services.get(_N1) != [_TX, _RX] or (
        props
        and not (
            app == "idealbed"
            and route.variant == "model_3i"
            and props
            in (
                {"*": ["read", "write", "notify", "indicate"]},
                {"*": ["read", "write-without-response", "notify", "indicate"]},
            )
        )
    ):
        return None

    selection = route.entry_data.get("capabilities", {}).get("richmat_mh", {})
    if app in _AUTO and route.variant in (None, "auto") and not selection:
        name = route.entry_data.get("ble_device_name", "")
        if name == "STAR252201123456" and not route.receiver_options:
            return Recipe(_Unselected())
        model = name[:4].lower()
    elif route.variant and route.variant.startswith("model_"):
        model = route.variant[6:]
    else:
        return None
    if model not in _KEYS[app]:
        return None
    version = route.receiver_options.get("version", 0)
    limits = _TYPED_LIMITS.get((app, model, version))
    if (version and limits is None) or ("angles" in route.receiver_options and not limits):
        return None
    mode = selection.get("transmit_mode", 0)
    allowed = {"a7rm_split": (2,), "burn": (1,)}.get(
        model, (0, 2) if app in _CATALOG and model == "cfrm" else (0,)
    )
    if (
        selection.get("app", app) != app
        or selection.get("model", model) != model
        or mode not in allowed
        or selection.get("group_type")
        != ("GROUP_SYNC" if app == "mlily_supreme" and model == "3i" else None)
    ):
        return None
    return _recipe(MH(app, model, mode, route.receiver_options, w1=w1))
