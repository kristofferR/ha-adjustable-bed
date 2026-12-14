"""AR Connect 3.2.2 (118), com.pulpsoft.arcommand.

P1 uses MOVEMENT-MAP.json and the accepted full-contract CONTRACT.md and
APP-VECTORS.json. P2 uses that report's headboard section and literal
PARSER-VECTORS.json. The later FA01 sound list and routine audio settings
come from the AR Connect guide and test_ar_connect_runtime examples.
Identity, masks, travel, speed words, presets, initial state, notification
timing, stored IDs, faults and GATT properties are synthetic. Native
positions are counts, with no calibration.
"""

from __future__ import annotations

import json
from collections import deque
from datetime import datetime

from scripts.wire_calls import method, set_value

from . import FiniteProbe, Notify, Recipe, Route

_NATIVE = "-338a-1024-8a49-009c0215f78a"
_BASE = "-0000-1000-8000-00805f9b34fb"
_NAME = "00002a00" + _BASE
_COMMAND = "99fa0002" + _NATIVE
_ERROR = "99fa0003" + _NATIVE
_SPEED = "99fa0011" + _NATIVE
_MASK = "99fa0029" + _NATIVE
_TIMER = "99fa0051" + _NATIVE
_REFS = tuple(f"99fa002{n}" + _NATIVE for n in (8, 7, 6, 5, 4))
_BACK, _LEGS, _HEAD, _FEET, _ = _REFS
_STARTUP_SPEED = tuple(
    bytes.fromhex(f"00{op}80a300a300000000000000") for op in ("df", "de", "dc", "db")
)
_SAVE = {0x38: 0x0E, 0x3A: 0x0C, 0x45: 0x44}
_TOP = 1000  # Synthetic travel leaves room for both sampled holds.


def _movements() -> dict[int, dict[str, int]]:
    """Native one- and two-section outcomes, plus four-section initialize."""
    moves = {0: dict.fromkeys(_REFS[:4], 0), 1: dict.fromkeys(_REFS[:4], _TOP)}
    for axis, down in ((_BACK, 10), (_LEGS, 8), (_HEAD, 2), (_FEET, 4)):
        moves[down], moves[down + 1] = {axis: 0}, {axis: _TOP}
    # Each row is down/down, down/up, up/down, up/up in the named order.
    for first, second, codes in (
        (_FEET, _HEAD, (32, 35, 38, 41)),
        (_FEET, _LEGS, (33, 36, 39, 42)),
        (_FEET, _BACK, (34, 37, 40, 43)),
        (_HEAD, _LEGS, (44, 46, 48, 50)),
        (_HEAD, _BACK, (45, 47, 49, 51)),
        (_LEGS, _BACK, (52, 53, 54, 55)),
    ):
        for code, a, b in zip(codes, (0, 0, _TOP, _TOP), (0, _TOP, 0, _TOP), strict=True):
            moves[code] = {first: a, second: b}
    return moves


_MOVES = _movements()


class NativeBed:
    """One selected physical address. Neither synchronized nor double adds a side byte."""

    def __init__(self, mask: bytes | None, *, timer: bool, layout: str, configure: bool) -> None:
        self.mask = mask
        bits = mask[0] if mask else 0
        self.feedback = tuple(axis for i, axis in enumerate(_REFS) if bits & (128 >> i))
        self.layout = layout
        self.positions = dict.fromkeys(_REFS, 0)
        self.targets: dict[str, int] = {}
        self.slow = False
        self.last_ms = 0
        self.memory = {
            0x0E: {_BACK: 100, _LEGS: 0},
            0x0F: {_BACK: 200, _LEGS: 200},
            0x0C: {_BACK: 300, _LEGS: 0},
            0x44: {_BACK: 0, _LEGS: 0},
        }
        self.startup: list[tuple[str, str]] = []
        if mask is not None:
            self.startup.append(("read", _MASK))
        if bits and timer:
            self.startup.append(("subscribe", _TIMER))
        self.startup.append(("read", _NAME))
        if bits:
            # Subscribe to all five even when the mask selects fewer for publication.
            for axis in (*_REFS, _ERROR):
                self.startup.extend((("subscribe", axis), ("read", axis)))
        self.pending = deque(self.startup)
        self.configuration = _STARTUP_SPEED if configure else ()
        self.speed = deque(self.configuration)

    def _reference(self, axis: str) -> bytes:
        position = self.positions[axis]
        delta = self.targets.get(axis, position) - position
        velocity = (5 if self.slow else 10) * ((delta > 0) - (delta < 0))
        return position.to_bytes(2, "little") + (velocity << 4).to_bytes(2, "little", signed=True)

    def _move(self, targets: dict[str, int], slow: bool, now_ms: int, notify: Notify) -> None:
        # Sample elapsed travel at each refresh and at release, including
        # transitions to a different pair during a feedback-driven preset.
        previous = {axis: self._reference(axis) for axis in self.feedback}
        travel = (now_ms - self.last_ms) // (8 if self.slow else 4)
        for axis, goal in self.targets.items():
            delta = goal - self.positions[axis]
            self.positions[axis] += max(-travel, min(travel, delta))
        self.targets, self.slow, self.last_ms = targets, slow, now_ms
        for axis, prior in previous.items():
            if (value := self._reference(axis)) != prior:
                notify(axis, value)

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if len(data) != 2 or data[1] not in (0, 0x40):
            raise ValueError("invalid native command length or slow flag")
        code, slow = data
        if data == b"\xfe\x00":
            # A tap released before the first 400 ms tick can send FE00 alone.
            # FF00 encodes an empty map and cannot substitute for this release.
            self._move({}, False, now_ms, notify)
        elif code in _MOVES or code in self.memory:
            targets = _MOVES[code] if code in _MOVES else self.memory[code]
            self._move(targets, bool(slow), now_ms, notify)
        elif self.targets:
            raise ValueError("missing FE00 before another control")
        elif not slow and code in _SAVE:
            self.memory[_SAVE[code]] = self.positions.copy()
        elif data != b"\x94\x00":
            raise ValueError(f"unknown native control {data.hex()}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self._move({}, False, now_ms, notify)
            self.pending = deque(self.startup)
            self.speed = deque(self.configuration)
            return b""
        initial = bool(self.pending)
        if initial:
            if (action, uuid) != self.pending[0]:
                raise ValueError("unexpected native discovery order")
            self.pending.popleft()
            if action == "subscribe":
                return b""
            if uuid == _MASK and self.mask is not None:
                return self.mask
            if uuid == _NAME:
                return b"AR bed"
        elif self.speed:
            if action != "write" or uuid != _SPEED or data != self.speed[0]:
                raise ValueError(
                    "expected native speed initialization in BACK, LEGS, FEET, BASE order"
                )
            self.speed.popleft()
            return b""
        if action == "write" and uuid == _COMMAND:
            self._control(data, now_ms, notify)
        elif self.targets:
            raise ValueError("missing FE00 before the next command")
        elif action == "read" and uuid in (_REFS if initial else self.feedback):
            return self._reference(uuid)
        elif action == "read" and uuid == _ERROR and self.feedback:
            return b"\x01\x00\x00"
        elif action != "before":
            raise ValueError("unexpected native operation or endpoint")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ServiceValidationError":
            return None
        if (
            not declared
            and name == "memory_program_2"
            and detail == "Contract Test Bed does not support saving this preset."
        ):
            return "The Zero gravity preset is recall-only in AR Connect."
        if self.layout == "back_legs":
            if (
                not declared
                and name in {"head_up", "head_down", "feet_up", "feet_down"}
                and detail == f"Contract Test Bed does not support {name.split('_')[0]}."
            ):
                return "The default selection has back and legs only."
            if (
                declared
                and name in {"sections:back_head_up", "sections:all_down"}
                and detail
                == "Choose available sections and a duration from 1 to 60000 milliseconds."
            ):
                return "This explicit section map includes a motor outside the selected layout."
        return None


def _char(token: str) -> str:
    return "0000" + token + _BASE


_FA01 = _char("fa01")
_FC01, _FC02, _FC03, _FC04, _FC05 = (_char(f"fc0{i}") for i in range(1, 6))
_FD01, _FD02 = _char("fd01"), _char("fd02")
_FE01, _FE02 = _char("fe01"), _char("fe02")
_FF01, _FF02 = _char("ff01"), _char("ff02")
_HEADBOARD_ROLES = {
    _char("00fa"): (_FA01,),
    _char("00fc"): (_FC01, _FC02, _FC03, _FC04, _FC05),
    _char("00fd"): (_FD01, _FD02),
    _char("00fe"): (_FE01, _FE02),
    _char("00ff"): (_FF01, _FF02),
}
_SUBSCRIBE = (_FA01, _FF01, _FF02, _FD01, _FE01, _FC03)
_READS = (_FA01, _FF01, _FF02, _FD01, _FE01, _FE02)
_HEADBOARD_START = (
    ("read", _FA01),
    ("read", _FC02),
    ("write", _FC01),
    ("read", _FC04),
    ("read", _FC05),
    *(("subscribe", key) for key in _SUBSCRIBE),
    *(("read", key) for key in _READS),
)
_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_MINUTES = (1, 2, 5, 10, 20, 30, 60, 120)
_SOUNDS = {"1": "rain.mp3", "2": "owl.mp3"}
_MOTORS = {
    f"{axis}_{action}"
    for axis in ("head", "back", "legs", "feet")
    for action in ("up", "down", "stop")
}
_ABSENT = {
    f"{axis}_{action}"
    for axis in ("lumbar", "neck", "pillow", "tilt", "hip", "bed_height")
    for action in ("up", "down", "stop")
} | {
    "preset_zero_g",
    "preset_anti_snore",
    "preset_tv",
    "lights_toggle",
    "massage_toggle",
    "massage_off",
}


def _json(value: object) -> bytes:
    return json.dumps(value, separators=(",", ":"), allow_nan=False).encode()


def _rgbw(row: object) -> bytes:
    if (
        not isinstance(row, dict)
        or tuple(row) != ("red", "green", "blue", "white")
        or not all(type(v) is int and 0 <= v <= 255 for v in row.values())
    ):
        raise ValueError("invalid RGBW color")
    return ",".join(map(str, row.values())).encode()


def _check_clock(row: dict[str, int]) -> None:
    if tuple(row) != ("seconds", "minutes", "hours", "date", "day", "month", "year") or not all(
        type(v) is int for v in row.values()
    ):
        raise ValueError("invalid clock fields")
    local = datetime(
        row["year"] + 1900,
        row["month"] + 1,
        row["date"],
        row["hours"],
        row["minutes"],
        row["seconds"],
    )
    if row["day"] != local.isoweekday() % 7:
        raise ValueError("inconsistent local weekday")


class Headboard:
    """P2 has no motor service or native pairing. FE02 is read, never subscribed."""

    loss_deadline_ms = 7

    def __init__(self, config: int, *, link_loss: bool) -> None:
        self.config = config
        self.link_loss = link_loss
        self.lost = False
        self.pending = deque(_HEADBOARD_START)
        self.status = "idle"
        red = {"red": 255, "green": 0, "blue": 0, "white": 0}
        self.values = {
            _FC02: _json({"config": config}),
            _FC04: b'{"timeout":30}',
            _FC05: b'{"timeout":60}',
            _FF01: b'{"livestat":false}',
            _FF02: b"1,2,3,4",
            _FE01: b'{"scenstat":false}',
            _FE02: _json(
                {"repeat": True, "delay": 2, "colors": {str(i): red for i in range(1, 6)}}
            ),
        }
        # The 223-byte FD01 parser example is the initial list, not a reply
        # to every request. Reuse the lowest free synthetic id from 12.
        self.routines: dict[int, dict[str, object]] = {
            12: {
                "enabled": True,
                "mode": "wake",
                "hour": 7,
                "minute": 30,
                "duration": 10,
                "track": None,
                "volume": 0,
                "recurrence": {day: day == "monday" for day in _DAYS},
            }
        }

    def _create(self, row: dict, notify: Notify) -> None:
        if (
            tuple(row)
            != ("enabled", "mode", "hour", "minute", "duration", "track", "volume", "recurrence")
            or type(row["enabled"]) is not bool
            or row["mode"] not in ("wake", "sleep")
            or type(row["hour"]) is not int
            or not 0 <= row["hour"] < 24
            or type(row["minute"]) is not int
            or not 0 <= row["minute"] < 60
            or type(row["duration"]) is not int
            or row["duration"] not in _MINUTES
            or type(row["volume"]) is not int
            or not 0 <= row["volume"] <= 100
            or (
                row["track"] is not None
                and (self.config == 1 or row["track"] not in _SOUNDS.values())
            )
            or not isinstance(row["recurrence"], dict)
            or tuple(row["recurrence"]) != _DAYS
            or any(type(v) is not bool for v in row["recurrence"].values())
        ):
            raise ValueError("invalid wake or sleep routine")
        identity = 12
        while identity in self.routines:
            identity += 1
        self.routines[identity] = row
        notify(_FD01, _json({"createid": identity}))

    def _write(self, uuid: str, data: bytes, notify: Notify) -> None:
        row = json.loads(data)
        if not isinstance(row, dict) or data != _json(row):
            raise ValueError("expected compact headboard JSON")
        if uuid == _FC01:
            _check_clock(row)
        elif uuid == _FD01:
            self._create(row, notify)
        elif uuid == _FD02:
            if (
                tuple(row) != ("id",)
                or type(row["id"]) is not int
                or row["id"] not in self.routines
            ):
                raise ValueError("unknown headboard routine")
            del self.routines[row["id"]]
            notify(_FD01, _json({"suppid": row["id"]}))
        elif self.config == 2:
            raise ValueError("sound-only headboard has no light controls")
        elif uuid in (_FF01, _FE01):
            if tuple(row) != ("state",) or type(row["state"]) is not bool:
                raise ValueError("invalid light state")
            mode = "live" if uuid == _FF01 else "scen"
            self.status = mode if row["state"] else "idle"
            self.values[uuid] = _json({mode + "stat": row["state"]})
            notify(uuid, self.values[uuid])
        elif uuid == _FF02:
            self.values[uuid] = _rgbw(row)
            notify(uuid, self.values[uuid])
        elif uuid == _FE02:
            if (
                tuple(row) != ("repeat", "delay", "colors")
                or type(row["repeat"]) is not bool
                or type(row["delay"]) is not int
                or row["delay"] not in _MINUTES
                or not isinstance(row["colors"], dict)
                or tuple(row["colors"]) != ("1", "2", "3", "4", "5")
            ):
                raise ValueError("expected five numbered mood colors")
            for color in row["colors"].values():
                _rgbw(color)
            self.values[uuid] = data
        else:
            raise ValueError("unexpected headboard write endpoint")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost = self.link_loss and not self.pending
            self.pending = deque(_HEADBOARD_START)
            return b""
        if self.pending:
            if (action, uuid) != self.pending[0]:
                raise ValueError("unexpected headboard discovery order")
            version_read = len(self.pending) == len(_HEADBOARD_START)
            self.pending.popleft()
            if action == "subscribe":
                return b""
            if uuid == _FA01 and (version_read or self.config == 1):
                return b'{"version":"1.0"}'
        if action == "before":
            # Preserve the input boundary for legacy unsupported probes.
            # FC03 samples current status without resetting the FD01 routine list.
            notify(_FC03, _json({"sysstat": self.status}))
        elif action == "write":
            self._write(uuid, data, notify)
        elif action == "read" and uuid in (_FD01, _FA01):
            body = _json(self.routines if uuid == _FD01 else _SOUNDS)
            # Match the initial parser splits. Bound subsequent fragments
            # below the simulated connection's 185-byte MTU as the list grows.
            split = min(180, len(body) // 2) if uuid == _FD01 else 9
            notify(uuid, body[:split])
            for start in range(split, len(body), 180):
                notify(uuid, body[start : start + 180])
            return _json({"length": len(body)})
        elif action == "read" and uuid in self.values:
            return self.values[uuid]
        else:
            raise ValueError("unexpected headboard operation or endpoint")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and name in _ABSENT and (error, detail) == ("unsupported", ""):
            return "This generic probe has no headboard control."
        if (
            declared
            and self.lost
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "GATT link lost during write")
        ):
            return "The injected disconnect interrupted the live light write."
        if error != "ServiceValidationError":
            return None
        if (
            not declared
            and name in _MOTORS | {"preset_flat", "memory_recall_1", "memory_program_1"}
            and detail == "Contract Test Bed does not support motor or memory control."
        ):
            return "Motor and preset probes apply to the native bed only."
        if (
            self.config == 2
            and not declared
            and name in {"lights_on", "lights_off", "read_light_state", "light_color_rgbw"}
            and detail == "Contract Test Bed does not support headboard lights."
        ):
            return "Configuration 2 is sound-only."
        if (
            self.config == 1
            and declared
            and name == "routine:volume"
            and detail == "Contract Test Bed does not support routine sound."
        ):
            return "Configuration 1 has no routine sound or volume setting."
        return None


def _headboard(config: int, link_loss: bool) -> Recipe:
    monday = {
        "routine": {
            "enabled": True,
            "mode": "wake",
            "hour": 7,
            "minute": 30,
            "duration": 10,
            "weekdays": ["monday"],
        }
    }
    # The shared alarm uses the editor default. Also exercise the original
    # Monday vector with explicit zero volume, refused on the light-only UI.
    extra = {"routine:volume": method("put_routine", monday, volume=0)}
    if config != 1:
        extra["routine:sound"] = method("put_routine", monday, track="rain.mp3", volume=30)
    extra["routine:readback"] = method("refresh_routines")
    if config != 2:
        for name, color in (
            ("red", [255, 0, 0, 0]),
            ("white", [0, 0, 0, 255]),
            ("mixed_half", [32, 32, 0, 64]),
        ):
            extra[f"live:{name}"] = method("set_light_color_rgbw", {"tuple": color})
        extra["live:readback"] = method("read_light_state")
    if link_loss:
        extra["fault:link_loss"] = method("lights_off")
        extra["fault:after_reconnect"] = method("lights_off")
    return Recipe(
        Headboard(config, link_loss=link_loss),
        observe_after={"sync_clock": ("config", "version", "timeouts")},
        # STOP/expiry end the probe while the shielded write is in flight.
        # Delivery completes at 7 ms unless the separate link-loss probe drops it.
        finite=FiniteProbe(
            method("sync_clock" if config == 2 else "lights_on"), 5, 3, cancel_only=True
        ),
        extra=extra,
        loss_after_ms=3 if link_loss else None,
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "ar_connect":
        return None
    services = route.layout.get("services", {})
    options = route.receiver_options
    link_loss = options.get("link_loss", False)
    if route.variant == "headboard":
        if any(
            not set(keys).issubset(services.get(svc, ())) for svc, keys in _HEADBOARD_ROLES.items()
        ):
            return None
        return _headboard(options["config"], link_loss)
    if route.variant != "native" or _COMMAND not in services.get("99fa0001" + _NATIVE, ()):
        return None
    layout = route.entry_data.get("product_type", "back_legs")
    if layout not in {"back_legs", "back_legs_head", "back_legs_feet", "back_legs_head_feet"}:
        return None
    mask = bytes.fromhex(options["mask"]) if "99fa0020" + _NATIVE in services else None
    timer = "99fa0050" + _NATIVE in services
    configure = "99fa0010" + _NATIVE in services
    extra = {
        "sections:back_up_legs_down": method("move_sections", {"back": True, "legs": False}, 1000),
        "silent:on": set_value("switch", "ar_connect_silent", True),
        **{
            f"silent:{name}": method("hold_control", name, 1000)
            for name in ("television", "zero_g", "reading", "favorite")
        },
    }
    if "head" in layout.split("_"):
        extra["silent:head_up"] = method("hold_control", "head_up", 1000)
    extra["silent:off"] = set_value("switch", "ar_connect_silent", False)
    if link_loss:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["fault:after_reconnect"] = method("hold_control", "back_down", 1000)
        extra["fault:readback"] = method("read_positions")
    return Recipe(
        NativeBed(mask, timer=timer, layout=layout, configure=configure),
        renew=(1200, 800),
        observe_after={"read_positions": ("model", "mask", "positions", "error_record")},
        extra=extra,
        loss_after_ms=600 if link_loss else None,
    )
