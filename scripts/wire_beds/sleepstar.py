"""SleepSpa 1.3.7 (37) SLEEPSTAR bed controls through the CB37 tunnel.

Use the focused bed guide and the literal frames in tests/test_sleepstar.py.
The old session preamble and retry are opaque except for clocks and bed
queries. Only motor and alarm status get replies. Travel, preset coordinates,
immediate delivery, persistence and link loss are synthetic.
"""

from datetime import datetime

from scripts.wire_calls import Description, cover, method

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_TUNNEL = bytes.fromhex("aa00000902")
_REPORT = bytes.fromhex("2a00000902")  # The box answers in an envelope of its own.
_PAGE = bytes.fromhex("2a000005810901ffff00002225124b")
_MOTORS = bytes.fromhex("aa00000902045ad000a5")
_LIGHT = bytes.fromhex("aa00000902045ab000a5")
_ALARMS = bytes.fromhex("aa00000902045ac000a5")
_STOP = bytes.fromhex("aa00000902075a010310300fa5")
_START = (
    _PAGE,
    None,  # Local CB37 clock.
    None,  # Same instant in the StarCode clock.
    bytes.fromhex("2a0000088100"),
    _MOTORS,
    _LIGHT,
    bytes.fromhex("2a0000078100"),
    bytes.fromhex("2a000009810101"),
    bytes.fromhex("aa0000090308000200000001b81b"),
    _ALARMS,
)
# Position array order is head, feet, lumbar, auxiliary 1 and auxiliary 2.
_DIRECTIONS = {0: (0,), 2: (1,), 4: (2,), 8: (3,), 10: (4,), 12: (0, 1)}
_POSES: dict[int, tuple[int, ...]] = {
    0x10: (0, 0, 0, 0, 0),
    0x11: (40, 5, 10, 15, 20),
    0x13: (25, 30, 5, 10, 15),
    0x16: (12, 0, 0, 0, 0),
    0x17: (45, 10, 10, 5, 15),
    0x1A: (20, 25, 30, 35, 40),
    0x1B: (10, 15, 20, 25, 30),
}
_SAVE = {0x90: 0x13, 0x91: 0x17, 0x92: 0x11, 0x94: 0x1A, 0x95: 0x1B}
_EXTENDED = {
    0: range(1, 7),
    1: range(1, 8),
    8: range(5),
    9: (5, 9, 13),
    10: range(1, 6),
    11: range(4),
    15: range(7),
    16: range(7),
    17: range(7),
}
_AUDIO_RELEASE = {
    0x4012,
    0x4013,
    0x4016,
    0x4017,
    0x4018,
    0x4019,
    0x401A,
    0x4020,
    0x4021,
    0x4022,
    0x4023,
    0x5003,
}
_NO_RELEASE = {
    0x3070,
    0x3073,
    0x3074,
    0x4031,
    0x4032,
    0x4033,
    0x4034,
    0x4035,
    0x403A,
    0x403B,
    0x403C,
}
# The StarCode clock holds the low byte of the year minus 4000.
_STAR_YEAR = 4000 - 2048


def _clock(fields: bytes, base: int = 2000) -> None:
    year, month, day, weekday, hour, minute, second = fields
    if datetime(base + year, month, day, hour, minute, second).isoweekday() != weekday:
        raise ValueError("Invalid SLEEPSTAR local weekday")


class SleepStar:
    loss_deadline_ms = 214

    def __init__(self) -> None:
        self.positions = [10, 30, 50, 70, 20]
        self.white_light = True  # It ignores colors until the app's color mode key.
        self.poses = dict(_POSES)
        self.alarms = [
            bytes.fromhex("ff040163630001160f0000"),
            bytes.fromhex("ff006303630003071e0000"),
        ]
        self.reported_wake = self.lost_motion = False
        self.start = -1
        self.local = b""
        self.held: bytes | None = None
        self.next_step = 0
        self.saving: int | None = None
        self.saved_frames = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_motion = self.held == bytes.fromhex("aa00000902075a0103103003a5")
            self.start = -1
            self.reported_wake = False
            self.held = self.saving = None
            self.saved_frames = 0
        elif action == "before":
            if self.held is not None:
                raise ValueError("SLEEPSTAR control ended without STOP")
            if self.saving is not None:
                raise ValueError("Incomplete SLEEPSTAR store")
            if 0 <= self.start < len(_START):
                raise ValueError("Incomplete CB37 startup")
        elif action == "subscribe" and uuid == _RX and self.start == -1:
            self.start = 0
        elif action != "write" or uuid != _TX or self.start < 0:
            raise ValueError("Expected a subscribed SLEEPSTAR UART link")
        elif self.start < len(_START):
            self._startup(data, notify)
        elif data == _PAGE:
            pass  # The session retry can run between the last pulse and STOP.
        elif self.held is not None and data not in (self.held, _STOP):
            raise ValueError("SLEEPSTAR key changed before STOP")
        elif data == _STOP:
            self.held = None
        elif data == _MOTORS:
            notify(_RX, self._report())
        elif data == _ALARMS:
            self._alarm_status(notify)
        elif data != _LIGHT:
            self._control(data, now_ms, notify)
        return b""

    def _startup(self, data: bytes, notify: Notify) -> None:
        if self.start == 1 and len(data) == 14 and data.startswith(bytes.fromhex("aa0000030108")):
            self.local = data[6:13]
            _clock(self.local)
        elif (
            self.start == 2
            and data[:9] == bytes.fromhex("aa000009020b5a1407")
            and data[10:] == self.local[1:] + b"\xa5"
        ):
            _clock(data[9:16], _STAR_YEAR)
        elif data != _START[self.start]:
            raise ValueError("Wrong CB37 startup frame")
        elif data == _MOTORS:
            notify(_RX, self._report())
        elif data == _ALARMS:
            self._alarm_status(notify)
        self.start += 1

    def _report(self) -> bytes:
        head, feet, lumbar, aux1, aux2 = self.positions
        inner = bytes((0xA5, 0x0D, 0, 0, head, aux2, feet, 40, lumbar, 60, aux1)) + bytes(7)
        return _REPORT + bytes((len(inner),)) + inner

    def _alarm_status(self, notify: Notify) -> None:
        self.reported_wake = self.alarms[1][-4:] == bytes.fromhex("071e0001")
        inner = b"\xa5\x0c\x16" + b"".join(self.alarms)
        notify(_RX, _REPORT + bytes((len(inner),)) + inner)

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            len(data) < 10
            or not data.startswith(_TUNNEL)
            or data[5] != len(data) - 6
            or data[6] != 0x5A
            or data[-1] != 0xA5
        ):
            raise ValueError("Invalid CB37 tunnel")
        inner = data[7:-1]
        if len(inner) == 9 and inner.startswith(b"\x14\x07"):
            _clock(inner[2:], _STAR_YEAR)
        elif len(inner) == 13 and inner[:2] in (b"\x15\x0b", b"\x16\x0b"):
            self._set_alarm(inner[0] - 0x15, inner[2:])
        elif inner == bytes.fromhex("f003070000"):
            pass  # Ends a running position. These recalls arrive at once.
        elif len(inner) == 5 and inner.startswith(b"\xf0\x03"):
            zone, target, tail = inner[2:]
            if zone >= 5 or target > 100 or tail:
                raise ValueError("Invalid SLEEPSTAR target")
            self.positions[zone] = target
            notify(_RX, self._report())
        elif len(inner) == 6 and inner.startswith(b"\xe0\x04"):
            key, value, second, tail = inner[2:]
            if value not in _EXTENDED.get(key, ()) or second != (value if key == 17 else 0) or tail:
                raise ValueError("Invalid SLEEPSTAR extended value")
            if key == 1 and self.white_light:
                raise ValueError("A color for a SLEEPSTAR light in white mode")
            self.held = data
        elif len(inner) == 5 and inner.startswith(b"\x01\x03\x10"):
            key = int.from_bytes(inner[3:])
            if key in _AUDIO_RELEASE:
                self.held = data
            elif key == 0x308A:
                self.white_light, self.held = False, data
            elif key in _NO_RELEASE:
                return
            elif inner[3] == 0x30:
                self._movement(data, inner[4], now_ms, notify)
            else:
                raise ValueError("Unknown SLEEPSTAR audio command")
        else:
            raise ValueError("Unknown SLEEPSTAR bed control")

    def _movement(self, data: bytes, key: int, now_ms: int, notify: Notify) -> None:
        if key in _SAVE or key == 0x96:
            if self.saving not in (None, key):
                raise ValueError("Changed SLEEPSTAR store key")
            self.saving = key
            self.saved_frames += 1
            if self.saved_frames == 55:
                if key == 0x96:
                    self.poses = dict(_POSES)
                else:
                    self.poses[_SAVE[key]] = tuple(self.positions)
                self.saving, self.saved_frames = None, 0
            return
        axes = _DIRECTIONS.get(key & ~1)
        if not axes and key not in self.poses:
            raise ValueError("Unknown SLEEPSTAR position key")
        if self.held is None:
            self.held = data
            self.next_step = now_ms + 100
        elif now_ms >= self.next_step:
            # Sample only on a delivered refresh, never on the final STOP.
            if axes:
                for axis in axes:
                    self.positions[axis] = max(
                        0, min(100, self.positions[axis] + (1 if key % 2 == 0 else -1))
                    )
            else:
                self.positions[:] = self.poses[key]
            self.next_step = now_ms + 400
            notify(_RX, self._report())

    def _set_alarm(self, index: int, fields: bytes) -> None:
        (
            repeat,
            position,
            light,
            sonic,
            sound,
            massage,
            duration,
            hour,
            minute,
            reserved,
            enabled,
        ) = fields
        if (
            repeat != 255
            or position not in {0, 4, 99}
            or light not in {0, 1, 99}
            or sonic not in {1, 2, 3, 99}
            or sound != 99
            or massage
            or duration not in {1, 2, 3}
            or hour >= 24
            or minute >= 60
            or reserved
            or enabled > 1
        ):
            raise ValueError("Invalid SLEEPSTAR alarm")
        if not enabled and fields[:-1] != self.alarms[index][:-1]:
            raise ValueError("Disabled a different SLEEPSTAR alarm")
        self.alarms[index] = fields

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_motion
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped during the feet-down pulse train."
        if (
            declared
            and self.reported_wake
            and name == "alarm:same_time"
            and error == "ServiceValidationError"
            and detail
            == "The sleep and wake-up alarms can't both be on at the same time. Choose a different time."
        ):
            return "The receiver reported an enabled wake-up alarm at 07:30 on this connection."
        return None


def _alarm(slot: int, *, enabled: bool = True, **settings: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "slot": slot,
                "enabled": enabled,
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
                "time_provided": enabled,
                **settings,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write-without-response", "notify"))
    name = route.entry_data.get("ble_device_name", "SLEEPSTAR")
    if (
        route.bed_type != "sleepstar"
        or route.variant not in (None, "auto")
        or not isinstance(name, str)
        or not name.startswith("SLEEPSTAR")
        or _TX not in chars
        or _RX not in chars
        or "write-without-response" not in props.get(_TX, default)
        or "notify" not in props.get(_RX, default)
    ):
        return None
    return Recipe(
        SleepStar(),
        finite=FiniteProbe(cover("head", "open"), expire_ms=550, stop_ms=250),
        loss_after_ms=150,
        extra={
            "alarm:reported_off": _alarm(2, enabled=False),
            "alarm:sleep": _alarm(1, hour=22, minute=15),
            "alarm:wake": _alarm(
                2,
                hour=7,
                minute=30,
                wake_action="flat",
                light=True,
                massage=True,
                massage_intensity=2,
                duration=20,
            ),
            "fault:link_loss": cover("feet", "close"),
            "after_reconnect:head": cover("head", "close"),
            "after_reconnect:read": method("read_positions"),
            "alarm:same_time": _alarm(1, hour=7, minute=30),
            "alarm:wake_off": _alarm(2, enabled=False),
            "alarm:anti_snore": _alarm(
                1,
                hour=22,
                minute=15,
                wake_action="anti_snore",
                light_effect="turn_off",
                duration=30,
            ),
        },
    )
