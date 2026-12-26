"""Richmat 4.2.0 (also shipped as DOCK 86) and Garvee 1.0.2 are separate app menus.

Richmat's corrected STOP, catalog dispatch, runtime motor/preset and massage
tables, packed builders and notification vectors cover 6BRM and 7IRM.
DOCK 86's report adds A5RN, whose lock the bed reports, and AERM, whose combined
motor has no Down button.
Garvee's December correction covers ordinary CNRN, its probes and the 6e90
parser. Its dynamic clock and alarm writes are HA observations only.
The GATT properties, timing of replies, settings, target feedback and link
failure are synthetic. HJ only checks the existing compatibility transcript.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from scripts.wire_calls import method, press, set_value, steps

from . import Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF, Link, endpoint

BED_TYPES = ("richmat_app", "richmat_app_sleep")

# Verified separately in CNRN's P1/P2 rows and Richmat's startup and
# descriptor tables. Repeated Nordic operands are disambiguated by order.
_EXIT = bytes.fromhex("6e02010071")
_CHECKS = tuple(
    bytes.fromhex(s)
    for s in (
        "6e08010178",
        "6e0a000179",
        "6e1a000088",
        "5e1a000179",
        "6e01000170",
        "6e2100008f",
        "6e22000090",
        "6e9ac000c8",
        "6e9a000008",
    )
)
_VERSION_ONE = tuple(
    bytes.fromhex(s)
    for s in (
        "6e9a100018",
        "6e9a300139",
        "6e9a30023a",
        "6e9a30033b",
        "6e9a30043c",
        "6e9aa000a8",
        "6e9ab000b8",
    )
)
_ZONE = bytes.fromhex("6e200c080201")
_CALENDAR = bytes.fromhex("6e200d080301")
_GARVEE_ADD = bytes.fromhex("6e200d0501010200072d4683a1")
_GARVEE_DELETE = bytes.fromhex("6e200805020102a0")

# Held and tap operands respectively. 7IRM is sampled with the v1 list.
_MENUS = {
    "6BRM": (bytes.fromhex("24 25 26 27 29 2a"), b""),
    "7IRM": (
        bytes.fromhex("24 25 26 27 41 42 3f 40"),
        bytes.fromhex(
            "31 3c 4c 4e 48 5e 5f 63 61 46 69 45 66 58 64 2e 2b 2f 2c 30 2d b2 b3 f4 f5 62"
        ),
    ),
    "A5RN": (
        bytes.fromhex("24 25 26 27 3f 40 41 42 71 72"),
        bytes.fromhex("2b 2e 31 3c 45 46 48 4c 4e 50 5e 5f 61 63 66 69 84 d4 d5 d6 d8"),
    ),
    "AERM": (
        bytes.fromhex("24 25 26 27 29 3f 40"),
        bytes.fromhex("2b 2c 2e 2f 31 3c 45 46 58 5e 5f 61 63 64 66 69 91 92"),
    ),
    "garvee_cnrn": (
        bytes.fromhex("24 25 26 27"),
        bytes.fromhex("31 3c 4c 4e 48 5e 5f 63 61 45 66 46 69 58 64 59 65 2e 2b 2f 2c"),
    ),
}


def _checked(data: bytes) -> bool:
    return data[0] == 0x6E and sum(data[:-1]) & 255 == data[-1]


class RichmatApp:
    """A single selected handset with a fresh discovery sequence on every link."""

    loss_deadline_ms = 200

    def __init__(self, link: Link, product: str, *, switch_version: bool) -> None:
        self.link = link
        self.product = product
        self.garvee = product == "garvee_cnrn"
        self.switch_version = switch_version
        self.subscribed = False
        self.lost = False
        self.v1 = False
        self.last_ms = -100
        self.startup: list[bytes] = []
        self.active: tuple[int, int] | None = None
        self.zone: tuple[int, int] | None = None
        self.calendar: datetime | None = None
        self.alarm: bytes | None = None
        self.angles = [10, 20, 5, 68]
        self.massage = 0x1C
        self.locked = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost = self.active is not None
            self.subscribed = False
            self.active = self.zone = None
            self.startup.clear()
            self.last_ms = -100
        elif action == "subscribe" and uuid == self.link.rx and not self.subscribed:
            self.subscribed = True
            self.v1 = self.product == "7IRM" or self.switch_version and self.lost
            self.startup = [_EXIT]
            if self.garvee or self.product == "A5RN":
                # Products with an alarm list set the clock first.
                self.startup.extend((_ZONE, _CALENDAR))
            self.startup.extend(_CHECKS)
            if self.v1:
                self.startup.extend(_VERSION_ONE)
        elif action == "before":
            if self.startup or self.active or self.zone is not None:
                raise ValueError(
                    f"Incomplete product queries {[q.hex() for q in self.startup]}, "
                    f"release {self.active} or clock pair {self.zone}"
                )
        elif action == "write" and uuid == self.link.tx and self.subscribed:
            if now_ms - self.last_ms < 100:
                raise ValueError("Missing Richmat app writer interval")
            self._write(data, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("Unexpected Richmat app GATT operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        raw = self.link.name == "n1"
        if self.startup:
            probe = self.startup[0]
            if probe in (_ZONE, _CALENDAR):
                if not data.startswith(probe):
                    raise ValueError("Out-of-order Garvee clock")
                self._clock(data)
            elif data != (probe[3:4] if raw else probe):
                raise ValueError(f"Expected product query {probe.hex()}, got {data.hex()}")
            else:
                self._reply(probe, notify)
            self.startup.pop(0)
        elif self.zone is not None:
            self._clock(data)
        elif raw and len(data) == 1:
            self._key(0, data[0], notify)
        elif not raw and len(data) == 5 and data[1] == 1 and _checked(data):
            self._key(data[2], data[3], notify)
        elif self.active:
            raise ValueError("Settings before movement STOP")
        elif data.startswith(_ZONE):
            self._clock(data)
        elif self.garvee and not self.v1 and data in (_GARVEE_ADD, _GARVEE_DELETE):
            self.alarm = data if data == _GARVEE_ADD else None
            notify(self.link.rx, bytes.fromhex("6e07010177" if self.alarm else "6e07010278"))
        elif self.product == "7IRM" and len(data) == 5 and data[1] == 0x88 and _checked(data):
            self._packed(data[2], data[3], notify)
        else:
            raise ValueError("Invalid Richmat app encoding or checksum")

    def _clock(self, data: bytes) -> None:
        if self.zone is None:
            if len(data) != 12 or not data.startswith(_ZONE) or not _checked(data):
                raise ValueError("Invalid app clock zone")
            self.zone = int.from_bytes(data[6:10]), int.from_bytes(data[10:11], signed=True)
        else:
            if len(data) != 13 or not data.startswith(_CALENDAR) or not _checked(data):
                raise ValueError("Expected local calendar immediately after zone")
            year, month, day, hour, minute, second = data[6:12]
            local = datetime(1970 + year, month, day, hour, minute, second)
            epoch, offset = self.zone
            # Richmat truncates fractional zone hours, but retains local minutes.
            if (
                not self.garvee
                and int((local.replace(tzinfo=UTC).timestamp() - epoch) / 3600) != offset
            ):
                raise ValueError("Richmat calendar and time zone disagree")
            self.calendar = local
            self.zone = None

    def _reply(self, probe: bytes, notify: Notify) -> None:
        reply = None
        if probe == _CHECKS[0] and not self.lost:
            reply = "6e09010078"
        elif probe == _CHECKS[1]:
            reply = "6e0e00037f"
        elif probe == _CHECKS[2] and self.garvee:
            reply = "6e1a000189"
        elif probe == _CHECKS[7] and self.garvee:
            reply = "6e90c101c0"
        elif self.v1 and self.garvee:
            reply = {
                _CHECKS[-1]: "6e900001b7",
                _VERSION_ONE[0]: "6e901200c8",
                _VERSION_ONE[2]: "6e90362a16",
                _VERSION_ONE[5]: "6e90a29cf4",
            }.get(probe)
        elif self.v1:
            if probe == _CHECKS[-1]:
                reply = "6e90000100"
            elif probe == _VERSION_ONE[0]:
                reply = "6e90120000"
            elif probe in _VERSION_ONE[1:5]:
                motor = probe[3] - 1
                reply = f"6e90{0x31 + motor * 4:02x}{self.angles[motor]:02x}00"
            elif probe == _VERSION_ONE[5]:
                reply = f"6e90a2{0x80 | self.massage:02x}00"
        if reply:
            notify(self.link.rx, bytes.fromhex(reply))

    def _packed(self, kind: int, value: int, notify: Notify) -> None:
        if kind == 0xA0 and value < 64:
            self.massage = value
            notify(self.link.rx, bytes((0x6E, 0x90, 0xA2, 0x80 | value, 0)))
        elif kind in (0x30, 0x34, 0x38) and value <= {0x30: 70, 0x34: 45, 0x38: 25}[kind]:
            self.angles[(kind - 0x30) // 4] = value
            notify(self.link.rx, bytes((0x6E, 0x90, kind, value, 0)))
        else:
            raise ValueError("Unavailable 7IRM target or massage level")

    def _key(self, side: int, opcode: int, notify: Notify) -> None:
        if side > (2 if self.product == "7IRM" else 0):
            raise ValueError("Side absent from app menu")
        if opcode == 0x6E:
            if self.active and self.active[0] != side:
                raise ValueError("STOP on the wrong side")
            self.active = None
            return
        held, taps = _MENUS[self.product]
        if self.garvee and self.v1:
            held, taps = b"", b"\x31\x3c"
        if self.active and self.active != (side, opcode):
            raise ValueError("Direction changed without STOP")
        if opcode in held or opcode == ALL_OFF:
            self.active = side, opcode
        elif opcode not in taps:
            raise ValueError(f"Key {opcode:02x} absent from the {self.product} menu")
        elif opcode == 0x84:
            self.locked = not self.locked
            notify(self.link.rx, bytes.fromhex("6e23018416" if self.locked else "6e23008415"))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.product == "6BRM" and not declared and error == "ValueError":
            if (
                name in {"preset_flat", "memory_recall_1"}
                and detail == "Motor or preset is unavailable for this product"
            ):
                return "6BRM offers only head, foot and combined movement"
            if name == "memory_program_1" and detail == "This product has no such memory slot":
                return "6BRM has no memory slots"
        if self.product == "AERM" and (name, detail) == (
            "cover:richmat_app_headAndFoot_close", "This bed model does not offer that control",
        ):
            return "AERM's combined motor has no Down button"
        if self.garvee and self.lost and self.v1 and declared:
            if (name, error, detail) == (
                "fault:link_loss",
                "ConnectionError",
                "Richmat app BLE session changed",
            ):
                return "The original link dropped between movement ticks"
            if (name, error, detail) == (
                "v1:head",
                "ValueError",
                "Motor or preset is unavailable for this product",
            ):
                return "The CNRN v1 movement menu is empty"
            if (name, error, detail) == (
                "v1:alarm",
                "ServiceValidationError",
                "The Garvee receiver did not report alarm support on this connection.",
            ):
                return "The new connection did not acknowledge the clock query"
        return None


class HJCompatibility:
    """Check only the three writes already frozen for the HJ compatibility case."""

    def __init__(self, link: Link) -> None:
        self.link = link
        self.sequence = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.link.rx and not self.sequence:
            self.sequence = 1
        elif action == "before" and self.sequence >= 3:
            pass
        elif action == "write" and uuid == self.link.tx and 1 <= self.sequence <= 3:
            n = len(data) - 14
            header = bytes((0, self.sequence, 1, 0, n + 7, 0, 0, 17, 3, 67, 85, 68, n, 0))
            if data[:14] != header:
                raise ValueError("Invalid HJ envelope")
            body = json.loads(data[14:])
            value = body["val"]
            command = "s_part" if self.sequence == 2 else "s_time"
            expected = {"id": self.sequence, "cmd": command, "val": value}
            if data[14:] != json.dumps(expected, separators=(",", ":")).encode():
                raise ValueError("Unexpected HJ sequence or command")
            if command == "s_part":
                if value != 12:
                    raise ValueError("Unexpected HJ startup partition")
            elif list(value) != ["ts", "utc"] or not all(type(v) is int for v in value.values()):
                raise ValueError("Invalid HJ clock")
            self.sequence += 1
        else:
            raise ValueError("Unexpected HJ GATT operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    link = endpoint(route)
    if not link or "write" not in route.layout["properties"][link.tx]:
        return None
    if route.bed_type == "richmat_app_sleep":
        return (
            Recipe(HJCompatibility(link), blocked_hold=True)
            if route.variant == "hj" and link.name == "w5"
            else None
        )
    product = route.variant
    if (
        route.bed_type != "richmat_app"
        or product is None
        or (product, link.name)
        not in {("garvee_cnrn", "n1"), ("garvee_cnrn", "w1"), ("6BRM", "w1"), ("7IRM", "w4"), ("A5RN", "w1"), ("AERM", "w1")}
    ):
        return None
    v1 = product == "7IRM"
    if v1 != (route.receiver_options.get("version") == 1):
        return None
    switch = (
        product == "garvee_cnrn"
        and link.name == "w1"
        and route.receiver_options.get("version_after_loss") == 1
    )
    extra = {}
    setup = None
    control = "richmat_app_cb18d1"
    if v1:
        control = "richmat_app_cb1551"
        setup = set_value("select", "richmat_app_side", "right")
        extra["target:back"] = set_value("number", "richmat_app_motor_0", 30)
        extra["massage:pair"] = steps(
            set_value("number", "richmat_app_massage_1", 3),
            set_value("number", "richmat_app_massage_0", 1),
        )
        extra["both:save"] = steps(
            set_value("select", "richmat_app_side", "both"), method("program_memory", 5)
        )
    elif product in ("6BRM", "A5RN", "AERM"):
        control = "richmat_app_cb1d51" if product == "6BRM" else "richmat_app_cb18d1"
        if product == "A5RN":
            # The plan presses each button once, so this unlocks again.
            extra = {"lock:again": press("richmat_app_caf751")}
    else:
        extra["gesture:early"] = method("hold_control", control, 99)
        extra["gesture:first_tick"] = method("hold_control", control, 100)
        if switch:
            extra.update(
                {
                    "fault:link_loss": method("move_back_up"),
                    "v1:alarm": method("async_prepare_alarm_capability"),
                    "v1:head": method("move_back_up"),
                    "v1:flat": method("preset_flat"),
                }
            )
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        RichmatApp(link, product, switch_version=switch),
        # Include all seven v1 probes in the same connection phase.
        startup=({"wait_ms": 720},) if v1 or switch else (),
        lease_control=control,
        lease_setup=setup,
        renew=(1200, 800),
        loss_after_ms=150 if switch else None,
        extra=extra,
    )
