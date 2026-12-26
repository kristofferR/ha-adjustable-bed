"""Thrive Sleep 1.1.2 (com.richmat.thrivesleep), the three current products.

Use the frozen GATT, commands and notification vectors, the 2026-12-03 D2
correction and 2026-12-05 addendum. The Richmat guide and Thrive Sleep
literal tests cover bed audio, outside the original report's scope.

GATT properties, delivery on write completion, Nordic query replies in menu
order, saved alarms, switch values, link loss and travel are synthetic.
Head refreshes move the N5 sample one unit per tick. Its index and status
are raw diagnostics, with no claim about physical axes or measured angles.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, set_value

from . import Notify, Recipe, Route

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    _NORDIC: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "0000fee9-0000-1000-8000-00805f9b34fb": "d44bc439-abfd-45a2-b575-925416129600",
    "0000fee9-0000-1000-8000-00805f9b34bb": "d44bc439-abfd-45a2-b575-925416129622",
    "0000ffe0-0000-1000-8000-00805f9b34fb": "0000ffe2-0000-1000-8000-00805f9b34fb",
    "0000fff0-0000-1000-8000-00805f9b34fb": "0000fff2-0000-1000-8000-00805f9b34fb",
    "0000e0ff-3c17-d293-8e48-14fe2e4da212": "00000002-3c17-d293-8e48-14fe2e4da212",
}
_COMMON = "24 25 26 27 3f 40 31 45 46 66 69 2b 2e 75"
_PILLOW_AND_PRESETS = "41 42 58 59 64 65 2c 2f"
_MASSAGE = "4c 4e 5e 5f 63 61"
_KEYS = {
    "cool_flow": f"{_COMMON} {_PILLOW_AND_PRESETS} 8a 8b 8c a1 a2 a6 a7 a8",
    "level5": (
        f"{_COMMON} {_PILLOW_AND_PRESETS} {_MASSAGE} 71 72 50 38 39 3a 2d 30 86 89 d2 d3 d4 d5 d6 d7 d8"
    ),
    "eco_comfort": f"{_COMMON} {_MASSAGE} 48 87 86 89 d4 d5 d8",
}
_MOTORS = bytes.fromhex("24 25 26 27 3f 40 41 42 71 72")
_WAKE = bytes.fromhex("45 46 58 59 2e 2f 30")
_ECO_THERAPY = {
    "6e20090404010000a0",
    "6e200b04010100ff8c143e",
    "6e200b04010100ffdc78f2",
    "6e200b04010100ffffff9c",
    "6e20090904010000a5",
    "6e200a090401000201a9",
    "6e200a090401000202aa",
    "6e200a090401000203ab",
}
_CALENDAR = bytes.fromhex("6e200d080301")
_SET_CLOCK, _QUERY_NAME, _READY = 4, 5, 6


def _frame(body: bytes) -> bytes:
    return body + bytes((sum(body) & 255,))


class ThriveSleep:
    loss_deadline_ms = 200
    loss_write_count = 1

    def __init__(self, product: str, service: str, rx: str, *, drop: bool) -> None:
        self.product = product
        self.keys = bytes.fromhex(_KEYS[product])
        self.tx = _WRITERS[service]
        self.rx = rx
        self.raw = service == _NORDIC
        self.startup = (
            ("00", "01", "01", "01")
            if self.raw
            else ("6e02010071", "6e08010178", "6e0a000179", "6e15010185")
        )
        self.subscribed = False
        self.stage = 0
        self.last_ms = 0
        self.active: int | None = None
        self.ticks = 0
        self.angle = 44
        self.alarms = {1: bytes.fromhex("0100060f4601")}
        self.snore = True
        self.music = False
        self.drop = drop
        self.dropped = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.stage != _READY:
                raise ValueError("Incomplete Thrive Sleep startup")
            if self.active is not None:
                raise ValueError("Missing Thrive Sleep STOP before next command")
        elif action == "disconnect":
            self.dropped = self.drop and self.active == 0x24 and self.ticks == 1
            self.subscribed = False
            self.stage = 0
            self.active = None
        elif action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == self.tx and self.subscribed:
            if self.stage and now_ms - self.last_ms < (1000 if self.stage == 1 else 100):
                raise ValueError("Early Thrive Sleep queue tick")
            self._write(data, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("Unexpected Thrive Sleep GATT operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.stage < len(self.startup):
            if data.hex() != self.startup[self.stage]:
                raise ValueError("Wrong Thrive Sleep startup order")
            if self.stage == 1:
                if self.dropped:
                    # The D2 split before the legacy parser's three-byte decision.
                    notify(self.rx, bytes.fromhex("6e09"))
                    notify(self.rx, bytes.fromhex("010078"))
                else:
                    notify(self.rx, bytes.fromhex("6e09010078"))
            elif self.stage == 2:
                notify(self.rx, bytes.fromhex("6e0e00037f"))
            elif self.stage == 3 and self.product == "level5":
                notify(self.rx, bytes.fromhex("6e90b120cf" if self.music else "6e90b000ae"))
            self.stage += 1
            return
        if self.stage == _READY and self.raw and len(data) == 1:
            self._key(data[0], notify)
            return
        if self.stage == _READY and len(data) == 10 and data[:3] == b"\x6e\x0c\xff":
            if (
                self.active is not None
                or data[5:7] != b"\x6e\x0d"
                or data[:5] != _frame(data[:4])
                or data[5:] != _frame(data[5:9])
            ):
                raise ValueError("Invalid Thrive Sleep RGB pair")
            return
        if len(data) < 5 or data[0] != 0x6E or data != _frame(data[:-1]):
            raise ValueError("Invalid Thrive Sleep frame")
        if self.stage == _QUERY_NAME:
            if data.hex() != "6e2008060300009f":
                raise ValueError("Expected Level 5 name query")
            # On the replacement link the bed returns an empty name.
            notify(
                self.rx,
                bytes.fromhex("6e200806030200a1" if self.dropped else "6e200d060302004245442d31cf"),
            )
            self.stage = _READY
        elif self.stage == _SET_CLOCK or data.startswith(_CALENDAR):
            if self.active is not None or len(data) != 13 or not data.startswith(_CALENDAR):
                raise ValueError("Expected Thrive Sleep calendar")
            year, month, day, hour, minute, second = data[6:-1]
            datetime(1970 + year, month, day, hour, minute, second)
            if self.stage == _SET_CLOCK:
                self.stage = _QUERY_NAME if self.product == "level5" else _READY
        elif not self.raw and len(data) == 5 and data[1] == 1:
            if data[2] != 0:
                raise ValueError("Unexpected Thrive Sleep side")
            self._key(data[3], notify)
        elif self.active is not None:
            raise ValueError("Setting before Thrive Sleep STOP")
        elif len(data) == 5 and data[1] == 0x0B:
            if not 1 <= int.from_bytes(data[2:4], "big") <= 900 and data[2:4] != b"\xff\xff":
                raise ValueError("Invalid Thrive Sleep light timer")
        else:
            self._record(data, notify)

    def _key(self, key: int, notify: Notify) -> None:
        if key == 0x6E:
            self.active = None
            return
        if self.active is not None and key != self.active:
            raise ValueError("Key changed before Thrive Sleep STOP")
        if key not in self.keys:
            raise ValueError(f"Unavailable {self.product} key {key:02x}")
        if key in _MOTORS:
            if self.active is None:
                self.active = key
                self.ticks = 0
            self.ticks += 1
            if key in (0x24, 0x25):
                self.angle = min(90, max(0, self.angle + (1 if key == 0x24 else -1)))
                if self.ticks == 1 or self.ticks % 5 == 0:
                    notify(self.rx, _frame(bytes((0x6E, 0x90, 0x39, self.angle))))
        elif key in (0x4C, 0x4E):  # The app lets go of these two with STOP.
            self.active = key
        elif key == 0xD8 and self.product == "level5":
            self.music = not self.music
            notify(
                self.rx, bytes.fromhex("6e20090903020001a6" if self.music else "6e20090903020000a5")
            )

    def _record(self, data: bytes, notify: Notify) -> None:
        if data[1] != 0x20 or data[2] != len(data):
            raise ValueError("Invalid Thrive Sleep record")
        if self.product == "eco_comfort" and data.hex() in _ECO_THERAPY:
            return
        if data.hex() == "6e2008050100009c":
            for alarm in self.alarms.values():
                notify(self.rx, _frame(bytes.fromhex("6e200d050102") + alarm))
        elif data[3:6] == b"\x05\x01\x01" and len(data) == 13:
            slot, reserved, hour, minute, mode, _ = data[6:-1]
            if (
                slot not in range(1, 8)
                or reserved
                or hour >= 24
                or minute >= 60
                or mode not in _WAKE
                or mode not in self.keys
            ):
                raise ValueError("Invalid Thrive Sleep alarm")
            self.alarms[slot] = data[6:-1]
            notify(self.rx, _frame(bytes.fromhex("6e200d050103") + data[6:-1]))
        elif data[3:6] == b"\x05\x02\x01" and len(data) == 8 and 1 <= data[6] <= 7:
            self.alarms.pop(data[6], None)
        elif (
            self.product == "level5"
            and not self.dropped
            and data.hex()
            in (
                "6e2008060100009d",
                "6e200906010100009f",
                "6e20090601010001a0",
            )
        ):
            if data[5] == 1:
                self.snore = bool(data[7])
            notify(self.rx, _frame(bytes.fromhex("6e200906010200") + bytes((self.snore,))))
        else:
            raise ValueError(f"Unexpected {self.product} record {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.product == "eco_comfort"
            and not declared
            and (name, error, detail)
            == ("preset_tv", "ValueError", "This Thrive Sleep product does not offer that action")
        ):
            return "Eco Comfort has no TV preset"
        if self.dropped and declared and self.product == "level5":
            if (name, error, detail) == (
                "fault:link_loss",
                "ConnectionError",
                "Thrive Sleep physical session has ended or its product/side changed",
            ):
                return "The physical link dropped after the first head refresh"
            if self.stage == _READY and (name, error, detail) == (
                "reconnected:snore",
                "ValueError",
                "Level 5 anti-snore requires a returned sleep device name",
            ):
                return "The new Level 5 connection returned an empty name"
        return None


def build(route: Route) -> Recipe | None:
    product = route.variant or "cool_flow"
    if route.bed_type != "thrivesleep" or product not in _KEYS:
        return None
    services = route.layout.get("services", {})
    recognized = services.keys() & _WRITERS.keys()
    if len(recognized) != 1:
        return None
    service = recognized.pop()
    chars = services[service]
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "write-without-response", "notify"))
    tx = _WRITERS[service]
    rx = next((c for c in chars if "notify" in props.get(c, default)), None)
    if tx not in chars or "write" not in props.get(tx, default) or rx is None:
        return None

    drop = route.receiver_options.get("drop_during_hold", False)
    if drop and product != "level5":
        return None
    bed = ThriveSleep(product, service, rx, drop=drop)
    extra: dict[str, Description] = {}
    if drop:
        alarm = {"reference_time": "local_start", "record_identity": None}
        extra = {
            "light:five_minutes": method("light_timer", 300),
            "light:red": method("light_rgb", {"tuple": [255, 0, 0]}),
            "alarm:once": method(
                "configure_alarm",
                {
                    "alarm": {
                        **alarm,
                        "enabled": True,
                        "weekdays": [],
                        "hour": 0,
                        "minute": 0,
                        "slot": 7,
                        "wake_action": "anti_snore",
                    }
                },
            ),
            "alarm:disabled": method(
                "configure_alarm",
                {
                    "alarm": {
                        **alarm,
                        "enabled": False,
                        "weekdays": list(range(7)),
                        "hour": 23,
                        "minute": 59,
                        "slot": 2,
                        "wake_action": "zero_g",
                    }
                },
            ),
            "fault:link_loss": method("move_head_up"),
            "reconnected:alarms": method("query_alarms"),
            "reconnected:snore": set_value("switch", "thrivesleep_anti_snore", True),
            "reconnected:down": method("move_head_down"),
        }
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        renew=(1200, 800),
        lease_control="head_up",
        extra=extra,
        observe_after_notify=("observations",),
        loss_after_ms=150 if drop else None,
    )
