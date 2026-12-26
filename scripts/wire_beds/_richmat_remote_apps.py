"""SleepMor 1.0.3 and 朗乐福 (Longlife) 2.0.5, five products on four services.

Buttons, gestures, page writes and replies come from the two accepted December
reports: their control tables, vectors and light, alarm and anti-snore pages.
The apps listen to no motor position, so this bed reports none. GATT properties,
reply timing, stored settings and link loss are synthetic.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from scripts.wire_calls import Description, method, set_value, steps

from . import Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF, Link, endpoint

_WHEEL = frozenset({0xFFFF, *range(60, 901, 60)})
_EIGHT_COLORS = frozenset(
    bytes.fromhex(color)
    for color in ["ffff00", "00ff00", "007fff", "0000ff", "8b00ff", "ffffff", "ff0000", "ffa500"]
)


@dataclass(frozen=True)
class Product:
    """One handset: keys that repeat, keys a STOP follows and keys sent alone."""

    held: bytes
    taps: bytes
    once: bytes
    alarms: bytes = b""
    sides: int = 1
    repeat: bool = False
    sleep_sensor: bool = False
    special_alarm: bool = False
    seconds: frozenset[int] = _WHEEL
    colors: frozenset[bytes] | None = None


_PRODUCTS = {
    ("longlife", "QKRN", "w1"): Product(
        held=bytes.fromhex("24 25 26 27 3f 40 41 42"),
        taps=bytes.fromhex("31 3c 48 4c 4e 5e 5f 61 63 86 d4 d5 d6 d7 d8"),
        once=bytes.fromhex("2b 2e 45 46 66 69 84"),
        alarms=bytes.fromhex("2e 45 46"),
        repeat=True,
        special_alarm=True,
    ),
    ("longlife", "BURM", "w4"): Product(
        held=bytes.fromhex("24 25 26 27 29 2a"),
        taps=bytes.fromhex("31 3c 48 4c 4e 5f 61 63"),
        once=bytes.fromhex("2b 2c 2e 2f 45 58 59 64 65 66"),
        alarms=bytes.fromhex("2e 2f 45 4c 4e 58 59"),
        sides=3,
    ),
    ("longlife", "RNRN", "w2"): Product(
        held=bytes.fromhex("24 25 26 27"),
        taps=bytes.fromhex(
            "31 3c 48 5e 5f 61 63 98 99 9a 9b 9c 9d 9e 9f c4 d2 d3 d4 d5 d7 d8 dc dd de df"
        ),
        once=bytes.fromhex("2b 2e 45 46 66 69 84"),
        seconds=frozenset({0xFFFF, 1800, 3600, 14400, 28800}),
        colors=_EIGHT_COLORS,
    ),
    ("sleepmor", "HNRN", "w1"): Product(
        held=bytes.fromhex("24 25 26 27 31"),
        taps=bytes.fromhex("3c"),
        once=bytes.fromhex("45 46 66 69 bc bd"),
        alarms=bytes.fromhex("45 46"),
        repeat=True,
        sleep_sensor=True,
    ),
    # Nordic takes the product's own bare keys. Its light has a motor's key, 36, by
    # mistake, so this bed only takes 36 as the motor.
    ("sleepmor", "MMRM", "n1"): Product(
        held=bytes.fromhex("35 36 37 38 39 41"),
        taps=bytes.fromhex("31 32 33 34 42 43 44 45 48 49 4a 4b 5f 61 63"),
        once=b"",
    ),
}

_ZONE = bytes.fromhex("6e200c080201")
_CALENDAR = bytes.fromhex("6e200d080301")
_NAME = bytes.fromhex("6e2008060300009f")
_CLOCK = bytes.fromhex("6e08010178")
_LIGHT = bytes.fromhex("6e0a000179")
_LIST = bytes.fromhex("6e2008050100009c")
_SNORE_SWITCH = bytes.fromhex("6e2008060100009d")
_SNORE_CONFIG = bytes.fromhex("6e20090605000000a2")


def _checked(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


class RemoteApp:
    """One selected product that insists on the gesture its button has."""

    # The next refresh and then the release both find the link gone, 100 ms apart.
    loss_deadline_ms = 300

    def __init__(self, link: Link, code: str, product: Product) -> None:
        self.link = link
        self.code = code
        self.product = product
        self.nordic = link.name == "n1"
        self.subscribed = False
        self.startup: list[bytes] = []
        self.last_ms: int | None = None
        # The key and side awaiting STOP.
        self.pressed: tuple[int, int] | None = None
        self.epoch: tuple[int, int] | None = None
        self.countdown: int | None = None
        self.alarms: dict[int, bytes] = {}
        self.snore = 1
        self.snore_config = (2, 20)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.pressed = self.epoch = self.countdown = self.last_ms = None
        elif action == "subscribe" and uuid == self.link.rx and not self.subscribed:
            self.subscribed = True
            self.startup = [b"\x00" if self.nordic else bytes.fromhex("6e02010071")]
            if self.product.alarms:
                self.startup += [_ZONE, _CALENDAR]
            if self.product.sleep_sensor:
                self.startup.append(_NAME)
            self.startup += [b"\x01", b"\x01"] if self.nordic else [_CLOCK, _LIGHT]
            if self.product.repeat:
                self.startup.append(_LIST)
        elif action == "before":
            if self.startup or self.pressed or self.epoch or self.countdown is not None:
                raise ValueError(
                    f"Unfinished setup {[probe.hex() for probe in self.startup]}, "
                    f"gesture {self.pressed} or frame pair"
                )
        elif action == "write" and uuid == self.link.tx and self.subscribed:
            if self.last_ms is not None and now_ms - self.last_ms < 100:
                raise ValueError("Frames are at least 100 ms apart")
            self._write(data, now_ms, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("Expected the selected write and notify characteristics")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.startup:
            expected = self.startup.pop(0)
            if data != expected and not (expected in (_ZONE, _CALENDAR) and data.startswith(expected)):
                raise ValueError(f"Expected {expected.hex()} at startup, got {data.hex()}")
            if self.nordic:
                if expected == b"\x01" and not self.startup:
                    notify(self.link.rx, bytes.fromhex("6e0e00037f"))
                return
            if expected == bytes.fromhex("6e02010071"):
                return
        if self.countdown is not None and data[:2] != b"\x6e\x06":
            raise ValueError("Expected the alarm key after its minutes")
        if self.epoch is not None and not data.startswith(_CALENDAR):
            raise ValueError("Expected the calendar after the time zone")
        if self.nordic and len(data) == 1:
            self._key(0, data[0], now_ms)
        elif data.startswith(b"\x6e\x0c\xff") and len(data) == 10:
            self._color(data)
        elif len(data) < 5 or data[0] != 0x6E or _checked(data[:-1]) != data:
            raise ValueError(f"Invalid frame or checksum {data.hex()}")
        elif len(data) == 5 and data[1] == 1:
            if self.nordic:
                raise ValueError("Nordic takes bare keys")
            self._key(data[2], data[3], now_ms)
        elif self.pressed:
            raise ValueError("Missing STOP")
        elif data[1] == 0x20:
            if len(data) != data[2]:
                raise ValueError("The length counts the whole frame")
            self._record(data, notify)
        else:
            self._short(data, notify)

    def _key(self, side: int, code: int, now_ms: int) -> None:
        if code == 0x75 and side == 0 and self.product.colors is None:
            # The light page's own off key, which carries no side.
            if self.pressed:
                raise ValueError("Missing STOP")
            return
        if side >= self.product.sides:
            raise ValueError("This product has no such side")
        if code == 0x6E:
            if self.pressed and self.pressed[1] != side:
                raise ValueError("STOP on the wrong side")
            self.pressed = None
            return
        if self.pressed:
            if self.pressed != (code, side) or code not in self.product.held:
                raise ValueError("Another key before STOP")
            if self.last_ms is None or now_ms - self.last_ms != 100:
                raise ValueError("A held key repeats every 100 ms")
        elif code in self.product.held or code in self.product.taps:
            self.pressed = code, side
        elif code not in self.product.once:
            if code != ALL_OFF:
                raise ValueError(f"{self.code} has no key {code:02x}")
            self.pressed = code, side

    def _color(self, data: bytes) -> None:
        if self.pressed:
            raise ValueError("Missing STOP")
        if data != _checked(data[:4]) + _checked(b"\x6e\x0d" + data[7:9]):
            raise ValueError("Invalid color pair")
        if self.product.colors and data[3:4] + data[7:9] not in self.product.colors:
            raise ValueError("The page offers eight fixed colors")

    def _short(self, data: bytes, notify: Notify) -> None:
        if data in (_CLOCK, _LIGHT):
            if data == _LIGHT or self.product.alarms:
                notify(self.link.rx, bytes.fromhex("6e0e00037f" if data == _LIGHT else "6e09010078"))
        elif data[1] == 0x0B and len(data) == 5:
            if int.from_bytes(data[2:4]) not in self.product.seconds:
                raise ValueError("The page offers no such on-time")
        elif self.product.alarms and not self.product.repeat and len(data) == 5 and data[1] in (5, 6):
            if data[1] == 5:
                if data[3]:
                    raise ValueError("The first alarm frame carries the low byte alone")
                self.countdown = data[2]
                return
            if self.countdown is None:
                raise ValueError("The alarm key needs its minutes first")
            minutes = self.countdown + (data[2] << 8)
            if data[3] not in (self.product.alarms if minutes else b"\x00") or minutes > 1440:
                raise ValueError("Not in this product's alarm list")
            self.countdown = None
            notify(self.link.rx, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        else:
            raise ValueError(f"{self.code} never sends {data.hex()}")

    def _record(self, data: bytes, notify: Notify) -> None:
        body = data[6:-1]
        if data.startswith(_ZONE) and self.product.alarms and len(data) == 12:
            self.epoch = int.from_bytes(body[:4]), int.from_bytes(body[4:], signed=True)
        elif data.startswith(_CALENDAR) and self.epoch and len(data) == 13:
            local = datetime(1970 + body[0], *body[1:], tzinfo=UTC)
            epoch, zone = self.epoch
            if int((local.timestamp() - epoch) / 3600) != zone:
                raise ValueError("The calendar disagrees with the time zone")
            self.epoch = None
        elif data == _NAME and self.product.sleep_sensor:
            notify(self.link.rx, bytes.fromhex("6e201306030200484a2d31323334353637380f"))
        elif self.product.repeat and data[3] == 5:
            self._alarm(data, body, notify)
        elif self.product.sleep_sensor and data[3] == 6:
            self._anti_snore(data, body, notify)
        else:
            raise ValueError(f"{self.code} never sends {data.hex()}")

    def _alarm(self, data: bytes, body: bytes, notify: Notify) -> None:
        if data == _LIST:
            for _slot, alarm in sorted(self.alarms.items()):
                notify(
                    self.link.rx,
                    _checked(bytes((0x6E, 0x20, 7 + len(alarm), 5, 1, 2)) + alarm),
                )
        elif data[4:6] == b"\x02\x01" and len(body) == 1 and 1 <= body[0] <= 7:
            self.alarms.pop(body[0], None)
        elif data[4:6] == b"\x01\x01" and len(body) >= 6:
            slot, kind, hour, minute, key, _days, *extra = body
            if not 1 <= slot <= 7 or kind or hour > 23 or minute > 59:
                raise ValueError("Invalid alarm")
            if key == 0xFF and self.product.special_alarm:
                position, vibration, light, sound = extra
                if max(position, vibration, light) > 1 or sound not in (1, 2, 3):
                    raise ValueError("Invalid special alarm")
            elif key not in self.product.alarms or extra:
                raise ValueError("Not in this product's alarm list")
            self.alarms[slot] = body
        else:
            raise ValueError("Invalid alarm request")

    def _anti_snore(self, data: bytes, body: bytes, notify: Notify) -> None:
        if data == _SNORE_SWITCH:
            notify(self.link.rx, _checked(bytes((0x6E, 0x20, 9, 6, 1, 2, 0, self.snore))))
        elif data == _SNORE_CONFIG:
            notify(self.link.rx, _checked(bytes((0x6E, 0x20, 10, 6, 5, 2, 0, *self.snore_config))))
        elif data[4:6] == b"\x01\x01" and body in (b"\x00\x00", b"\x00\x01"):
            self.snore = body[1]
        elif data[4:6] == b"\x05\x01" and len(body) == 3 and body[1] == 0:
            mode, _, value = body
            if value not in {1: range(1, 31), 2: range(5, 31, 5)}[mode]:
                raise ValueError("Outside the app's slider")
            self.snore_config = mode, value
        else:
            raise ValueError("Invalid anti-snore request")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared:
            return {
                "This bed model does not have that control.": f"{self.code} has no such button",
                "This bed has no such memory position": f"{self.code} has no memory position",
                "This memory position cannot be saved": f"{self.code} has no memory position",
            }.get(detail)
        one_shot = bool(self.product.alarms) and not self.product.repeat
        if one_shot and name in ("rmcontrol_query_alarms", "rmcontrol_delete_alarm_1"):
            return f"{self.code} has one countdown alarm and no list"
        return {
            ("rmcontrol_alarm_30", "An active alarm requires an action"): (
                "A countdown needs a key from the product's alarm list"
            ),
            (
                "rmcontrol_sync_alarm_time",
                "Alarm time synchronization requires an aware datetime",
            ): "The wall-time probe lacks the UTC offset of the time zone frame",
            (
                "light_color",
                "This product supports only the eight RGB colors listed in diagnostics",
            ): f"{self.code}'s light page has eight fixed colors",
            (
                "fault:link_loss",
                "The bed is not connected. Check that it is powered on and in range, then try again.",
            ): "The link dropped during the held key before the next refresh",
        }.get((name, detail))


def _alarm(enabled: bool, **fields: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "weekdays": [],
                "reference_time": "local_start",
                "record_identity": None,
                **fields,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    link = endpoint(route)
    if link is None or (product := _PRODUCTS.get((route.bed_type, route.variant or "", link.name))) is None:
        return None
    code = route.variant or ""
    extra: dict[str, Description] = {}
    setup = None
    if code == "QKRN":
        extra = {
            "alarm:once": _alarm(True, slot=2, hour=6, minute=5, wake_action="memory_1"),
            "alarm:special": _alarm(
                True, slot=3, hour=7, minute=35, weekdays=[0, 6], wake_action="wake_up",
                massage=True, sound="music_2",
            ),
            "alarm:light_only": _alarm(
                True, slot=4, hour=22, minute=0, weekdays=[2], wake_action="none", light=True
            ),
            "alarm:readback": method("refresh_alarms"),
            "alarm:delete": _alarm(False, slot=3, time_provided=False),
        }
    elif code == "BURM":
        setup = set_value("select", "richmat_remote_side", "right")
        extra = {
            "both:save": steps(
                set_value("select", "richmat_remote_side", "both"), method("program_memory", 1)
            ),
            "alarm:set": _alarm(True, hour=7, minute=35, wake_action="lounge"),
            "alarm:cancel": _alarm(False, time_provided=False),
            "light:rgb": method("set_light_color", {"tuple": [1, 2, 3]}),
        }
    elif code == "RNRN":
        extra = {
            "light:orange": method("set_light_color", {"tuple": [255, 165, 0]}),
            "light:4h": method("set_light_timer", "4 hours"),
        }
    elif code == "HNRN":
        extra = {
            "alarm:repeat": _alarm(
                True, slot=1, hour=7, minute=35, weekdays=[0, 1, 2, 3, 4], wake_action="anti_snore"
            ),
            "alarm:off": _alarm(
                False, slot=1, hour=7, minute=35, weekdays=[0, 1, 2, 3, 4], wake_action="anti_snore"
            ),
            "snore:count": method("rmcontrol_anti_snore_config", "count", 9),
            "snore:readback": method("rmcontrol_query_anti_snore"),
            "fault:link_loss": {**method("move_head_up"), "before": {"wait_ms": 100}},
        }
    return Recipe(
        RemoteApp(link, code, product),
        renew=(1200, 800),
        lease_control="richmat_remote_head_up",
        lease_setup=setup,
        loss_after_ms=160 if code == "HNRN" else None,
        extra=extra,
    )
