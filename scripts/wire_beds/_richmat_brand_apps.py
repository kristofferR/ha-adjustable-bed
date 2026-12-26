"""Nisco Base 1.1.2, Velocity Sleep 1.0.1, 普托米亚 1.0.2 and Position Beds 1.0.0.

Keys, gestures, page writes and replies come from the four accepted December
reports: their product matrices, command tables and vectors. Reply timing, the
speed of a motor, stored settings and link loss are synthetic.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from scripts.wire_calls import Description, method, set_value, steps

from . import Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF, Link, endpoint
from ._richmat_remote_apps import _alarm, _checked

BED_TYPES = ("nisco_base", "velocity_sleep", "perdormire", "position_beds")

_MASSAGE_ONCE = bytes.fromhex("4c 48 5e 5f 61 63")
_MINUTE_SLIDER = frozenset({0xFFFF, *range(60, 901, 60)})
_FIFTEEN_STEPS = frozenset(
    (300, 450, 600, 750, 900, 1080, 1260, 1440, 1620, 1800, 7200, 12600, 18000, 23400, 28800)
)
_STRIP_MINUTES = frozenset((5, 8, 10, 13, 15, 18, 21, 24, 27, 30, 120, 210, 300, 390, 480))
_STRIP_PATTERNS = frozenset(bytes.fromhex(x) for x in ("0103", "0105", "0102", "0202", "0203", "0201", "0204"))
_SHADES = frozenset(bytes.fromhex(x) for x in ("ff8c14", "ffdc78", "ffffff"))
_SPEAKER = bytes.fromhex("c4 d2 d3 d4 d5 d6 d7 d8")


@dataclass(frozen=True, kw_only=True)
class Product:
    """One product: keys that repeat, keys a STOP follows and keys sent alone."""

    held: bytes
    taps: bytes = b""
    once: bytes = b""
    alarms: bytes = b""
    repeat: bool = True
    sides: int = 1
    # These apps set the clock before they ask about the menus.
    clock_first: bool = False
    light: frozenset[int] | None = None
    strip: bool = False
    speaker: bool = False
    sounds: bool = False
    shades: bool = False
    model: bytes = b""
    # A motor's number in the travel report, by its Up and Down key.
    travel: dict[int, tuple[int, int]] = field(default_factory=dict)


_PRODUCTS = {
    # The one product with every page: strip, speaker, therapy, alarms and a model name.
    ("nisco_base", "NXCD450", "w1"): Product(
        held=bytes.fromhex("24 25 26 27 3f 40 41 42"),
        taps=b"\x4e",
        once=_MASSAGE_ONCE + bytes.fromhex("31 50 45 66 46 69 2e 2b 86 87 89 9e 85") + _SPEAKER,
        alarms=bytes.fromhex("45 46 2e"),
        strip=True, speaker=True, sounds=True, shades=True, model=b"NXCD450",
    ),
    ("nisco_base", "LUMBAR5", "w4"): Product(
        held=bytes.fromhex("24 25 26 27 3f 40 41 42 71 72"),
        taps=b"\x4e",
        once=bytes.fromhex("4c 48 47 5f 61 63 31 3c d8 6b c6 c7 76 46 45 58 59 f2"),
        model=b"lumbar5",
        travel={
            0x24: (1, 1), 0x25: (1, -1), 0x26: (2, 1), 0x27: (2, -1), 0x3F: (3, 1), 0x40: (3, -1),
            0x41: (4, 1), 0x42: (4, -1), 0x71: (5, 1), 0x72: (5, -1),
        },
    ),
    ("nisco_base", "BASEPLUS", "n1"): Product(
        held=bytes.fromhex("24 25 26 27 3f 40"),
        taps=bytes.fromhex("4e 8a 8b"),
        once=_MASSAGE_ONCE + _SPEAKER + bytes.fromhex(
            "31 45 66 46 69 58 64 59 65 2e 2b 2f 2c a1 a3 a4 a5 77 78 79"
        ),
        alarms=bytes.fromhex("46 45 58 59 2e 2f"),
        repeat=False, light=_FIFTEEN_STEPS, speaker=True,
    ),
    ("nisco_base", "BNLP500SH", "w2"): Product(
        held=bytes.fromhex("24 25 26 27 3f 40 41 42"),
        taps=b"\x4e",
        once=_MASSAGE_ONCE + bytes.fromhex("31 3c 45 66 46 69 58 64 59 65 2e 2b 2f 2c"),
        alarms=bytes.fromhex("46 45 58 59 2e 2f"),
        sides=2,
    ),
    ("velocity_sleep", "VIP3SH", "w1"): Product(
        held=bytes.fromhex("24 25 26 27 29 2a"),
        taps=bytes.fromhex("31 3c 4c 4e 48 5e 5f 61 63"),
        once=bytes.fromhex("58 64 59 65 45 66 2e 2b 2f 2c"),
        alarms=bytes.fromhex("58 59 45 2e 2f"),
        sides=2, clock_first=True, light=_MINUTE_SLIDER,
    ),
    ("perdormire", "ICARE_MASSAGE", "w5"): Product(
        held=bytes.fromhex("24 25 26 27 29 2a"),
        taps=bytes.fromhex("4c 4e"),
        once=bytes.fromhex("31 48 5e 5f 61 63 46 69 45 66 58 64 2e 2b 2f 2c 30 2d 76"),
        alarms=bytes.fromhex("46 45 58 2e 2f 30"),
    ),
    ("perdormire", "ICARE", "n1"): Product(
        held=bytes.fromhex("24 25 26 27"), once=bytes.fromhex("31 2e 2b 2f 2c")
    ),
    ("position_beds", "IQRM", "w1"): Product(
        held=bytes.fromhex("24 25 26 27 29 2a"),
        taps=b"\x31",
        once=bytes.fromhex("2e 2b 2f 2c 59 65 45 66"),
        alarms=b"\x59",
        repeat=False, clock_first=True, light=_MINUTE_SLIDER,
    ),
}

_EXIT = bytes.fromhex("6e02010071")
_CLOCK = bytes.fromhex("6e08010178")
_LIGHT = bytes.fromhex("6e0a000179")
_MUSIC = bytes.fromhex("6e15010185")
_ZONE = bytes.fromhex("6e200c080201")
_CALENDAR = bytes.fromhex("6e200d080301")
_TRAVEL = bytes.fromhex("6e20080102000099")
_LIST = bytes.fromhex("6e2008050100009c")
_REPLIES = {
    "clock": bytes.fromhex("6e09010078"),
    "light": bytes.fromhex("6e0e00037f"),
    "music": bytes.fromhex("6e16010186"),
}


def _reply(domain: int, command: int, operation: int, *body: int) -> bytes:
    return _checked(bytes((0x6E, 0x20, 7 + len(body), domain, command, operation, *body)))


class BrandApp:
    """One selected product that insists on its buttons' gestures and its pages' frames."""

    # The next refresh and then the release both find the link gone, 100 ms apart.
    loss_deadline_ms = 300

    def __init__(self, link: Link, code: str, product: Product) -> None:
        self.link = link
        self.code = code
        self.product = product
        self.nordic = link.name == "n1"
        self.subscribed = False
        # What the app still has to send, with the reply each frame gets.
        self.startup: list[tuple[bytes, bytes]] = []
        self.last_ms: int | None = None
        self.pressed: tuple[int, int] | None = None
        self.countdown: int | None = None
        self.alarms: dict[int, bytes] = {}
        self.bluetooth = False
        self.usb = False
        self.travel = dict.fromkeys(range(1, 6), 0)

    def _expected(self) -> list[tuple[bytes, bytes]]:
        product = self.product
        menus = [(_CLOCK, _REPLIES["clock"] if product.alarms else b"")]
        menus.append((_LIGHT, _REPLIES["light"] if product.light or product.strip else b""))
        clock = [(_CALENDAR, b"")] if product.alarms else []
        if product.clock_first:
            head = [(_ZONE, b""), *clock] if clock else []
            rest = [*head, *menus]
        else:
            menus.append((_MUSIC, _REPLIES["music"] if product.speaker else b""))
            rest = [*menus, *clock]
        if product.travel:
            rest.append((_TRAVEL, b""))
        if product.model:
            rest.append((_reply(8, 4, 1, *product.model), b""))
        if product.alarms and product.repeat:
            rest.append((_LIST, b""))
        return [(_EXIT, b""), *rest]

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.pressed = self.countdown = self.last_ms = None
        elif action == "subscribe" and uuid == self.link.rx and not self.subscribed:
            self.subscribed = True
            self.startup = self._expected()
        elif action == "before":
            if self.startup or self.pressed or self.countdown is not None:
                raise ValueError(
                    f"Unfinished setup {[probe.hex() for probe, _ in self.startup]} or gesture {self.pressed}"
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
            expected, reply = self.startup.pop(0)
            # The exit limit and the menu questions are bare keys on Nordic.
            wanted = expected[3:4] if self.nordic and len(expected) == 5 else expected
            timed = expected in (_ZONE, _CALENDAR) and data.startswith(expected)
            if data != wanted and not timed:
                raise ValueError(f"Expected {wanted.hex()} at startup, got {data.hex()}")
            if reply:
                notify(self.link.rx, reply)
            if expected in (_TRAVEL, _LIST) or timed:
                self._record(data, notify)
            return
        if self.countdown is not None and data[:2] != b"\x6e\x06":
            raise ValueError("Expected the alarm key after its minutes")
        if self.nordic and len(data) == 1:
            self._key(0, data[0], now_ms, notify)
        elif data.startswith(b"\x6e\x0c\xff") and len(data) == 10:
            if not self.product.light or data != _checked(data[:4]) + _checked(b"\x6e\x0d" + data[7:9]):
                raise ValueError("Invalid color pair")
        elif len(data) < 5 or data[0] != 0x6E or _checked(data[:-1]) != data:
            raise ValueError(f"Invalid frame or checksum {data.hex()}")
        elif len(data) == 5 and data[1] == 1:
            if self.nordic:
                raise ValueError("Nordic takes bare keys")
            self._key(data[2], data[3], now_ms, notify)
        elif self.pressed:
            raise ValueError("Missing STOP")
        elif data[1] == 0x20 and len(data) == data[2]:
            self._record(data, notify)
        else:
            self._short(data, notify)

    def _key(self, side: int, code: int, now_ms: int, notify: Notify) -> None:
        product = self.product
        if code == 0x75 and side == 0 and product.light:
            if self.pressed:
                raise ValueError("Missing STOP")
            return
        if side >= product.sides:
            raise ValueError("This product has no such side")
        if code == 0x6E:
            if self.pressed and self.pressed[1] != side:
                raise ValueError("STOP on the wrong side")
            if self.pressed and self.pressed[0] in product.travel:
                self._report_travel(notify, 3)
            self.pressed = None
            return
        if self.pressed:
            if self.pressed != (code, side) or code not in product.held:
                raise ValueError("Another key before STOP")
            if self.last_ms is None or now_ms - self.last_ms != 100:
                raise ValueError("A held key repeats every 100 ms")
        elif code in product.held or code in product.taps:
            self.pressed = code, side
        elif code not in product.once:
            if code != ALL_OFF:
                raise ValueError(f"{self.code} has no key {code:02x}")
            self.pressed = code, side
        if code in product.travel:
            motor, step = product.travel[code]
            self.travel[motor] = min(106, max(0, self.travel[motor] + 4 * step))
            self._report_travel(notify, 3)
        elif code == 0x31 and product.travel:
            self.travel = dict.fromkeys(self.travel, 0)
            self._report_travel(notify, 3)
        elif code == 0xD8 and product.speaker:
            self.bluetooth = not self.bluetooth
            notify(self.link.rx, _reply(9, 3, 3, 0, self.bluetooth))
        elif code == 0xC4 and product.speaker:
            if not self.bluetooth:
                raise ValueError("The app turns the speaker on before it switches to USB")
            self.usb = not self.usb
            notify(self.link.rx, _reply(9, 4, 3, 0, self.usb))

    def _report_travel(self, notify: Notify, operation: int) -> None:
        body = [byte for motor, at in self.travel.items() for byte in (motor, 0, at)]
        notify(self.link.rx, _reply(1, 2, operation, *body))

    def _short(self, data: bytes, notify: Notify) -> None:
        product = self.product
        if data[1] == 0x0B and len(data) == 5 and product.light:
            if int.from_bytes(data[2:4]) not in product.light:
                raise ValueError("The page offers no such on-time")
        elif product.alarms and not product.repeat and len(data) == 5 and data[1] in (5, 6):
            if data[1] == 5:
                if data[3]:
                    raise ValueError("The first alarm frame carries the low byte alone")
                self.countdown = data[2]
                return
            if self.countdown is None:
                raise ValueError("The alarm key needs its minutes first")
            minutes = self.countdown + (data[2] << 8)
            if data[3] not in (product.alarms if minutes else b"\x00") or minutes > 1440:
                raise ValueError("Not in this product's alarm list")
            self.countdown = None
            notify(self.link.rx, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        else:
            raise ValueError(f"{self.code} never sends {data.hex()}")

    def _record(self, data: bytes, notify: Notify) -> None:
        product, kind, body = self.product, tuple(data[3:6]), data[6:-1]
        if data.startswith(_ZONE) and product.clock_first and len(data) == 12:
            return
        if data.startswith(_CALENDAR) and product.alarms and len(data) == 13:
            datetime(1970 + body[0], *body[1:], tzinfo=UTC)
        elif data == _TRAVEL and product.travel:
            self._report_travel(notify, 2)
        elif product.repeat and product.alarms and data[3] == 5:
            self._alarm(data, body, notify)
        elif kind == (9, 4, 1) and product.sounds and body in (b"\0\0", b"\0\2\1", b"\0\2\2", b"\0\2\3"):
            return
        elif kind == (4, 1, 1) and len(body) == 4 and (product.strip or product.shades and body[1:] in _SHADES):
            notify(self.link.rx, _reply(4, 1, 3, *body))
        elif kind == (4, 4, 1) and (product.strip or product.shades and body == b"\0\0") and body in (b"\0\0", b"\0\1"):
            notify(self.link.rx, _reply(4, 4, 3, *body))
        elif kind == (4, 2, 1) and product.strip and len(body) == 3 and int.from_bytes(body[1:]) in _STRIP_MINUTES:
            # Read back as hours and minutes.
            notify(self.link.rx, _reply(4, 2, 3, 0, *divmod(int.from_bytes(body[1:]), 60)))
        elif not (product.strip and (kind == (4, 6, 1) and body == b"\0" or kind == (4, 5, 1) and body[1:] in _STRIP_PATTERNS)):
            raise ValueError(f"{self.code} never sends {data.hex()}")

    def _alarm(self, data: bytes, body: bytes, notify: Notify) -> None:
        if data == _LIST:
            for _slot, alarm in sorted(self.alarms.items()):
                notify(self.link.rx, _reply(5, 1, 2, *alarm))
        elif data[4:6] == b"\x02\x01" and len(body) == 1 and 1 <= body[0] <= 7:
            self.alarms.pop(body[0], None)
        elif data[4:6] == b"\x01\x01" and len(body) == 6:
            slot, kind, hour, minute, key, _days = body
            if not 1 <= slot <= 7 or kind or hour > 23 or minute > 59 or key not in self.product.alarms:
                raise ValueError("Not in this product's alarm list")
            self.alarms[slot] = body
        else:
            raise ValueError("Invalid alarm request")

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
                "fault:link_loss",
                "The bed is not connected. Check that it is powered on and in range, then try again.",
            ): "The link dropped during the held key before the next refresh",
        }.get((name, detail))


def build(route: Route) -> Recipe | None:
    link = endpoint(route)
    code = route.variant or ""
    if link is None or (product := _PRODUCTS.get((route.bed_type, code, link.name))) is None:
        return None
    extra: dict[str, Description] = {}
    setup = None
    if product.alarms:
        wake = {"nisco_base": "zero_g", "position_beds": "lounge"}.get(route.bed_type, "memory_1")
        if product.repeat:
            extra = {
                "alarm:weekly": _alarm(True, slot=2, hour=7, minute=35, weekdays=[0, 6], wake_action=wake),
                "alarm:off": _alarm(False, slot=2, hour=7, minute=35, weekdays=[0, 6], wake_action=wake),
                "alarm:readback": method("refresh_alarms"),
                "alarm:delete": _alarm(False, slot=2, time_provided=False),
            }
        else:
            extra = {
                "alarm:set": _alarm(True, hour=7, minute=35, wake_action=wake),
                "alarm:cancel": _alarm(False, time_provided=False),
            }
    if product.speaker:
        extra |= {
            "speaker:off": method("set_bluetooth_music", False),
            # Already off, so the key stays unsent.
            "speaker:still_off": method("set_bluetooth_music", False),
            "speaker:on": method("set_bluetooth_music", True),
            "speaker:next": method("speaker_key", 0xD3),
        }
    if product.travel:
        extra |= {"travel:read": method("read_positions"), "travel:raise": method("press", "KneeUp", duration_ms=800)}
    if product.strip:
        extra |= {"light:strip_color": method("set_light_color", {"tuple": [1, 2, 3]})}
    if product.sides > 1:
        setup = set_value("select", "richmat_remote_side", "right")
        extra |= {
            "left:save": steps(
                set_value("select", "richmat_remote_side", "left"), method("program_memory", 1)
            )
        }
    if code == "NXCD450":
        extra["fault:link_loss"] = {**method("move_head_up"), "before": {"wait_ms": 100}}
    return Recipe(
        BrandApp(link, code, product),
        renew=(1200, 800),
        lease_control="richmat_remote_back_up" if route.bed_type == "nisco_base" else "richmat_remote_head_up",
        lease_setup=setup,
        loss_after_ms=160 if code == "NXCD450" else None,
        extra=extra,
    )
