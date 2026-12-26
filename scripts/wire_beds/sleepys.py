"""MFRM Sleepy's Elite 1.1.5 (14), com.okin.bedding.sleepy.

Use repair-005's canonical v2 packets (the frozen routes TSV), completion-002
caller ordering as corrected by value-callers-002, palette-domain-001 and the
comparison-repair-001 exclusions. The setup probe is not a periodic keepalive.
Alarm builders have no ordinary caller. Status fields remain uninterpreted.

The three historical receivers follow docs/beds/sleepys.md and the independent
literals in test_sleepys.py and sleepys_box25_star_vectors.py. For generic
BOX15 and BOX24 the historical tests disagree with the guide's packet tables;
preserve their tested packets separately from app selectors of the same name.

Identity, travel, preset destinations, report triggers and timing, changes to
status fields, countdown, optional read failure and link loss are synthetic.
Initial status examples come from the frozen parser matrix. Only the two
BOX25 dialects advertise position feedback. No physical delivery is implied.
"""

from __future__ import annotations

import csv
from functools import cache
from pathlib import Path

from scripts.wire_calls import cover, method, press, set_value, steps, stop

from . import FiniteProbe, Notify, ReadDenied, Recipe, Route

BED_TYPES = ("sleepys_box15", "sleepys_box24", "sleepys_box25", "sleepys_elite_app")

_NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_BOX15 = "0000ffe5-0000-1000-8000-00805f9b34fb"
_FFE9 = "0000ffe9-0000-1000-8000-00805f9b34fb"
_BOX24 = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_1625 = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"
_WAKE = bytes.fromhex("5a0b00a5")
_STAR_INTERRUPT = bytes.fromhex("5a010310301fa5")
_BOX25_INTERRUPT = bytes.fromhex("03f0070000")
# How the app ends a section on its way to a number, on a star box too.
_STAR_RESET = bytes.fromhex("5af003070000a5")
_BOX15_KEYS = {0, 1, 2, 4, 8, 0x40, 0x80, 0x1000, 0x08000000}
_BOX24_KEYS = {0, 1, 2, 4, 8, 0x1000, 0x08000000}
_1525 = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_UART = (_NUS, _TX, _NUS, _RX)
_ENDPOINTS = {
    **dict.fromkeys(
        ("none", "BOX24", "BOX1221", "BOX2422", "BOX2442", "BOX25", "BOX25_STAR"), _UART
    ),
    "BOX15": (
        _BOX15,
        _FFE9,
        "0000ffe0-0000-1000-8000-00805f9b34fb",
        "0000ffe4-0000-1000-8000-00805f9b34fb",
    ),
    "BOX1220": (
        "00001000-0000-1000-8000-00805f9b34fb",
        "00001001-0000-1000-8000-00805f9b34fb",
        "00001000-0000-1000-8000-00805f9b34fb",
        "00001002-0000-1000-8000-00805f9b34fb",
    ),
    "BOX3633": (_BOX24, _1525, _BOX24, _1625),
}
_MOTORS = {
    f"{motor}{direction}": (i, step)
    for i, motor in enumerate(("head", "foot", "lumbar", "neckTilt"))
    for direction, step in (("Up", 1), ("Down", -1))
}
_PRESETS = {
    "flatPosition": (0, 0, 0),
    "zeroGravity": (30, 24, 10),
    "tv": (60, 12, 20),
    "anti": (12, 0, 0),
    "lounge": (45, 20, 8),
    "m1": (24, 16, 6),
    "m2": (36, 20, 12),
}
_COLORS = ("white", "red", "orange", "yellow", "green", "blue", "purple")
_INACTIVE = {
    **dict.fromkeys(
        (f"massage_all_{level}" for level in range(8)),
        "Sleepy's massage intensity requires active massage",
    ),
    **dict.fromkeys(
        (f"massage_timer_{minutes}" for minutes in (10, 20, 30)),
        "Sleepy's massage timer requires active massage",
    ),
    **dict.fromkeys(
        (f"select:sleepys_app_light_color={color}" for color in _COLORS),
        "Sleepy's light palette requires enabled under-bed lighting",
    ),
    **dict.fromkeys(
        ("number:light_level=0", "number:light_level=6"),
        "Sleepy's light slider requires enabled under-bed lighting",
    ),
}


@cache
def _app_keys(selector: str) -> dict[str, bytes]:
    # Read the report projection, never the integration's generated route table.
    # The reported dynamic examples include builder-only inputs such as palette 37.
    path = Path(__file__).resolve().parents[2] / "tests/fixtures/sleepys_elite_routes_v2.tsv"
    with path.open(encoding="utf-8", newline="") as table:
        return {
            row["builder"]: bytes.fromhex(row["wire_hex"])
            for row in csv.DictReader(table, delimiter="\t")
            if row["selector"] == selector
            and row["disposition"] != "EXCLUDED"
            and not row["builder"].startswith(("changeLight", "changeMassage", "changePosition"))
        }


class WriteOnly:
    """Generic BOX15 and BOX24 only. Every motor or preset requires release."""

    def __init__(self, writer: str) -> None:
        self.writer = writer
        self.active: bytes | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.active is not None:
                raise ValueError("Sleepy's command ended without STOP")
            return b""
        if action == "disconnect":
            self.active = None
            return b""
        if action != "write" or uuid != self.writer:
            raise ValueError("wrong generic Sleepy's endpoint")
        if uuid == _FFE9:
            if (
                len(data) != 9
                or data[:3] != b"\xe6\xfe\x16"
                or sum(data) % 256 != 255
                or int.from_bytes(data[3:8], "little") not in _BOX15_KEYS
            ):
                raise ValueError("invalid historical BOX15 frame")
            stop = not any(data[3:8])
        else:
            if (
                len(data) != 7
                or data[:2] != b"\x05\x02"
                or data[-1]
                or int.from_bytes(data[2:6], "big") not in _BOX24_KEYS
            ):
                raise ValueError("invalid historical BOX24 frame")
            stop = not any(data[2:6])
        if not stop and self.active not in (None, data):
            raise ValueError("Sleepy's key changed before STOP")
        self.active = None if stop else data
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


class Sleepys:
    """App sessions and the historical BOX25 receivers on Nordic UART."""

    loss_deadline_ms = 7

    def __init__(self, selector: str, *, app: bool) -> None:
        self.selector, self.app = selector, app
        _, self.tx, _, self.rx = _ENDPOINTS[selector]
        self.star = selector == "BOX25_STAR"
        self.reports_positions = selector in {"BOX25", "BOX25_STAR"}
        self.keys = _app_keys(selector).copy()
        if not app:
            # Only these common BOX25 literals also occur in the receiver guide.
            common = {
                *_MOTORS,
                *_PRESETS,
                "stop",
                "queryPosition",
                "massageOff",
                "underbedLighting",
                "turnonUnderbedLighting",
                "turnoffUnderbedLighting",
                "headStrengthAdd",
                "headStrengthReduce",
                "footStrengthAdd",
                "footStrengthReduce",
                "meanwhileStrengthAdd",
                "meanwhileStrengthReduce",
                "massageMode1",
                "massageMode2",
                "massageMode3",
            }
            self.keys = {name: value for name, value in self.keys.items() if name in common}
            self.keys.update(
                store1=bytes.fromhex("5a0103103094a5" if self.star else "05020801000000"),
                store2=bytes.fromhex("5a0103103095a5" if self.star else "05020804000000"),
                toggle=bytes.fromhex("5a010310305aa5" if self.star else "05020008000000"),
            )
        self.awake = self.subscribed = self.reconnected = False
        self.pressed: bytes | None = None
        self.repeats = 0
        self.last_tick = 0
        self.positions = [22, 34, 16]
        self.presets = dict(_PRESETS)
        self.level = 2
        self.color = 3
        self.until = 100_000
        self.intensity = 5

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.awake = self.subscribed = False
            self.pressed = None
            self.reconnected = True
        elif action == "before":
            self._end_one_shot()
        elif action == "write" and uuid == self.tx:
            if not self.awake and data == _WAKE:
                self.awake = True
            elif self.subscribed and data != _WAKE:
                self._command(data, now_ms, notify)
            else:
                raise ValueError("expected one Sleepy's wake before subscription")
        elif action == "subscribe" and uuid == self.rx and self.awake and not self.subscribed:
            self.subscribed = True
            if self.app:
                if self.selector == "BOX15":
                    notify(self.rx, bytes.fromhex("ed800009050607"))
                else:
                    notify(
                        self.rx,
                        bytes.fromhex(
                            "a50c000001060703" if self.reports_positions else "a50c000001050703"
                        ),
                    )
            self._status(now_ms, notify)
        elif action == "read" and self.app and self.subscribed and uuid in {_MAKER, _SOFTWARE}:
            if uuid == _SOFTWARE and self.reconnected:
                raise ReadDenied("Software revision unavailable after reconnect")
            return b"Sleepy's test" if uuid == _MAKER else b"1.0"
        else:
            raise ValueError("invalid Sleepy's session or characteristic")
        return b""

    def _status(self, now_ms: int, notify: Notify) -> None:
        if self.reports_positions:
            seconds = max(0, self.until - now_ms + 999) // 1000
            frame = bytearray(16)
            frame[:2] = b"\xa5\x0b"
            frame[4:6] = seconds.to_bytes(2, "big")
            if seconds:
                frame[6], frame[7], frame[15] = 4, self.intensity, 0x10
            frame[14] = self.level << 4 | self.color
        elif self.selector == "BOX15":
            frame = bytearray.fromhex("0000000000000005070000000000a300")
        else:
            frame = bytearray.fromhex("a50b0e000064020607")
        notify(self.rx, bytes(frame))

    def _positions(self, notify: Notify, *, moving: bool = False) -> None:
        frame = bytearray(20)
        frame[:2] = b"\xa5\x0d"
        frame[4], frame[6], frame[8] = self.positions
        frame[17] = int(moving)
        notify(self.rx, bytes(frame))

    def _end_one_shot(self) -> None:
        if self.pressed is None:
            return
        # A 36-screen target needs a STOP even though the target is sent once.
        if not self.app or self.repeats > 1 or self.pressed.startswith(b"\x03\xf0"):
            raise ValueError("Sleepy's key changed before STOP")
        self.pressed = None

    def _release(self, notify: Notify) -> None:
        pressed, self.pressed = self.pressed, None
        if pressed is None or not self.reports_positions:
            return
        if pressed in (self.keys[k] for k in _MOTORS):
            self._positions(notify)
        for name, target in self.presets.items():
            if pressed == self.keys[name]:
                if not self.app and self.repeats != 3:
                    raise ValueError("generic BOX25 recall needs three presses before commit")
                self.positions[:] = target
                self._positions(notify)

    def _command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.reports_positions and data in (
            (_STAR_INTERRUPT, _STAR_RESET) if self.star else (_BOX25_INTERRUPT,)
        ):
            # voiceStop, which the app sends to these two boxes for a spoken "stop". Preset
            # travel is synthetic and already over, so it only must follow a release.
            if self.pressed is not None:
                raise ValueError("Sleepy's key interrupted before STOP")
            return
        if data == self.keys["stop"]:
            self._release(notify)
            return
        if self.pressed not in (None, data):
            self._end_one_shot()
        if data == self.keys["queryPosition"] and self.reports_positions:
            self._positions(notify)
            if self.star:
                self._status(now_ms, notify)
            return
        if data == self.keys.get("queryMassage"):
            self._status(now_ms, notify)
            return
        if data not in self.keys.values():
            self._value(data, now_ms, notify)
            return
        if data in (self.keys.get("motionSensorOn"), self.keys.get("motionSensorOff")):
            return  # Five seconds of refresh end without a release.
        saving = not self.app and data in (self.keys["store1"], self.keys["store2"])
        if self.app or saving or data in (self.keys[k] for k in (*_MOTORS, *_PRESETS)):
            self.repeats = self.repeats + 1 if self.pressed is not None else 1
            self.pressed = data
        if saving:
            if self.repeats == 110:  # The full save has no trailing STOP.
                head, foot, lumbar = self.positions
                self.presets["m1" if data == self.keys["store1"] else "m2"] = head, foot, lumbar
                self.pressed = None
            return
        if not self.reports_positions:
            return
        for name, (axis, step) in _MOTORS.items():
            if data == self.keys[name]:
                if axis < 3:
                    if self.repeats == 1:
                        self.last_tick = now_ms - 100
                    ticks = (now_ms - self.last_tick) // 100
                    self.last_tick += ticks * 100
                    self.positions[axis] = min(100, max(0, self.positions[axis] + step * ticks))
                    if self.repeats % 5 == 1:
                        self._positions(notify, moving=True)
                return
        if self.repeats > 1 and self.pressed is not None:
            return
        self._feature(data, now_ms, notify)

    def _feature(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            data == self.keys["turnonUnderbedLighting"]
            or data == self.keys["underbedLighting"]
            and not self.color
        ):
            self.level, self.color = 2, 1
        elif data in (self.keys["turnoffUnderbedLighting"], self.keys["underbedLighting"]):
            self.level = self.color = 0
        elif data == self.keys["massageOff"]:
            self.until = 0
        elif data == self.keys.get("toggle"):
            self.until = 0 if self.until > now_ms else now_ms + 600_000
            return  # Model the new state on the next status request.
        elif data in (
            self.keys.get("massageOn"),
            self.keys["massageMode1"],
            self.keys["massageMode2"],
            self.keys["massageMode3"],
        ):
            self.until = now_ms + 600_000
        else:
            return
        self._status(now_ms, notify)

    def _value(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.star:
            if data[:1] != b"\x5a" or data[-1:] != b"\xa5" or len(data) < 3:
                raise ValueError("missing StarCode envelope")
            data = bytes((data[2], data[1])) + data[3:-1]
        if len(data) == 5 and data[:2] == b"\x03\xf0" and data[4] == 0:
            axis, target = data[2:4]
            if axis > 2 or target > 100 or self.selector == "BOX3633":
                raise ValueError("invalid Sleepy's position target")
            if self.reports_positions:
                self.positions[axis] = target
                self._positions(notify)
            else:
                self.pressed, self.repeats = data, 1
            return
        if not self.reports_positions or len(data) != 6 or data[:2] != b"\x04\xe0":
            raise ValueError("unexpected Sleepy's command")
        key, value, second, end = data[2:]
        if key == 2 and self.star and not self.app:
            return  # Hardware-reported generic RGB, absent from the app.
        if end or second != (value if key == 6 else 0):
            raise ValueError("invalid Sleepy's value slots")
        if key == 0 and value <= 6 and (value or self.app):
            if self.color:
                self.level = value
        elif key == 1 and self.app and 1 <= value <= 7:
            self.color = value
        elif key == 6 and value in (0, 2, 3, 4, 5, 6, 7, 8):
            self.intensity = value
        elif key == 7 and 1 <= value <= 3:
            self.until = now_ms + value * 600_000
        else:
            raise ValueError("invalid Sleepy's value domain")
        self._status(now_ms, notify)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.reconnected
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "GATT link lost during write")
        ):
            return (
                "The link drops three milliseconds into the first write. Reconnect before retrying."
            )
        if (
            self.app
            and self.selector == "BOX25_STAR"
            and declared
            and error == "ValueError"
            and _INACTIVE.get(name) == detail
        ):
            if name.startswith("massage_"):
                return (
                    "The massage-off report precedes this value. The active massage probe writes."
                )
            return "The light is off. The enabled slider and palette probes write."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    properties = route.layout.get("properties", {})

    def has(service: str, char: str, *roles: str) -> bool:
        offered = properties.get(char, properties.get("*", roles))
        return char in services.get(service, ()) and set(roles).issubset(offered)

    if route.bed_type in {"sleepys_box15", "sleepys_box24"} and route.variant in (None, "auto"):
        service, writer = (_BOX15, _FFE9) if route.bed_type == "sleepys_box15" else (_BOX24, _1525)
        if has(service, writer, "write"):
            extra = {}
            if route.bed_type == "sleepys_box15":
                extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
            return Recipe(
                WriteOnly(writer), finite=FiniteProbe(cover("back", "open"), 550, 260),
                extra=extra,
            )
        return None
    app = route.bed_type == "sleepys_elite_app"
    if app:
        selector = route.entry_data.get("sleepys_elite_selector")
    elif route.bed_type == "sleepys_box25" and route.variant in (
        None,
        "auto",
        "box25_legacy",
        "box25_star",
    ):
        selector = "BOX25_STAR" if route.variant == "box25_star" else "BOX25"
    else:
        return None
    if not isinstance(selector, str) or selector not in _ENDPOINTS:
        return None
    service, tx, notify_service, rx = _ENDPOINTS[selector]
    roles = ("write",) if selector == "BOX3633" else ("write", "write-without-response")
    if not has(service, tx, *roles) or not has(notify_service, rx, "notify"):
        return None
    bed = Sleepys(selector, app=app)
    extra = {}
    if app and bed.reports_positions:
        extra["probe:light_on"] = method("lights_on")
        extra["probe:brightness_zero"] = method("set_light_level", 0)
        for color in _COLORS:
            extra[f"probe:palette_{color}"] = set_value("select", "sleepys_app_light_color", color)
        extra["probe:slider_6"] = set_value("number", "light_level", 6)
        extra["probe:slider_off"] = set_value("number", "light_level", 0)
        extra["probe:massage_on"] = set_value("switch", "sleepys_app_massage", True)
        for level in range(1, 8):
            extra[f"probe:active_intensity_{level}"] = method("set_massage_intensity", "all", level)
        extra["probe:lights_and_massage"] = method("lights_on")
        extra["probe:timer_20"] = method("set_massage_timer", 20)
        extra["probe:timer_same"] = method("set_massage_timer", 20)
        extra["probe:timer_30"] = method("set_massage_timer", 30)
        extra["probe:timer_10"] = method("set_massage_timer", 10)
        # Zero strength disables subsequent intensity and timer edits.
        extra["probe:active_intensity_0"] = method("set_massage_intensity", "all", 0)
    elif app:
        # The regular Steady selection already has that mode cached at level 7.
        extra["probe:steady_from_off"] = set_value("select", "sleepys_app_massage_mode", "steady")
    if bed.reports_positions:
        extra["probe:lumbar_55"] = method("set_motor_position", "lumbar", 55)
        extra["probe:position_readback"] = method("read_positions")
    extra["fault:link_loss"] = (
        method("hold_control", "headDown", 1000) if app else method("read_positions")
    )
    extra["after_reconnect:refresh"] = (
        method("read_positions") if bed.reports_positions else method("hold_control", "headUp", 300)
    )
    if app and selector == "BOX15":
        extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
        save = press("sleepys_app_save_zero_gravity")
        extra["stop_during_save"] = stop(save, scheduled=True, after_s=1)
        extra["stop_after_save"] = steps(save, method("stop_all"))
    return Recipe(
        bed,
        startup=("async_read_device_info",) if app else (),
        lease_control="headUp" if app else None,
        pulse_lease=not app,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=3,
    )
