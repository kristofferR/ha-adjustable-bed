"""Ergomotion 4.0, com.sfd.hump 3.7 (65), sealed report revision 006.

E-GATT, E-P1, E-P2, E-PARSER, E-ALARM and the corrected command gates
describe the wire. RGB starts off and its color, timer activation/expiry,
M10's wave step after a press and changed status returned at query completion
are synthetic. The report proves the status fields, but leaves query response
timing and which firmware sends them open. No position, alarm readback or
command receipt is simulated.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

BED_TYPES = ("ergomotion_4",)
QUERY = b"\x00\xb0"
P1_RELEASE = bytes.fromhex("e5fe160000000006")
DISMISS = bytes.fromhex("e180049a")

_TX = {
    "0000ffe9-0000-1000-8000-00805f9b34fb",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400021-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-38534c454550",
}
_SILENT_RX = "6e400003-b5a3-f393-e0a9-38534c454550"
_RX = {
    "0000ffe4-0000-1000-8000-00805f9b34fb",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400022-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400027-b5a3-f393-e0a9-e50e24dcca9e",
    _SILENT_RX,
}

# Held and single-press words from the admitted rows of the report's command
# table. The custom fixture selects CAT006's ordered feature keys.
_KEYS = {
    "H": (
        {1, 2, 4, 8, 16, 32, 64, 128, 0x2000, 0x4000, 0x8000, 0x08001000},
        {0x100, 0x400, 0x800, 0x1000, 0x20000, 0x80000, 0x100000, 0x200000, 0x400000, 0x08000000},
    ),
    "4194RGB": ({1, 2, 4, 8, 0x50, 0xA0, 0x10000}, {0x1000, 0x20000, 0x08000000}),
    "M10": (
        {1, 2, 4, 8, 0x4000, 0x8000, 0x10000, 0x08001000},
        {0x400, 0x800, 0x1000, 0x20000, 0x04000000, 0x08000000},
    ),
    "M14": (
        {1, 2, 4, 8, 0x2000, 0x4000},
        {0x200, 0x400, 0x800, 0x1000, 0x20000, 0x08000000},
    ),
    "M19": ({1, 2, 4, 8, 0x2000, 0x4000, 0x8000}, {0x1000, 0x20000, 0x08000000}),
    "M22": ({0x2000}, {0x100, 0x400, 0x800, 0x1000, 0x800000, 0x1000000, 0x2000000, 0x08000000}),
    "M30": ({1, 2}, set()),
    "custom": (
        {1, 2, 4, 8, 0x2000, 0x4000, 0x8000, 0x10000},
        {0x200, 0x400, 0x800, 0x1000, 0x20000, 0x02000000, 0x08000000},
    ),
}
_CUSTOM_MASSAGE = {
    bytes.fromhex(payload)
    for payload in (
        "07d004040000100000",
        "07d002060000090001",
        "07d002040000090002",
        "07d002040000090003",
        "07d002040000090004",
        "07d004060000090005",
        "07d004060000090006",
        "07d004060000090007",
        "07d004060000090008",
    )
}
_RGB_BUTTONS = {
    "4194RGB": ("c027", "c028", "c029"),
    "M19": ("c184", "c185", "c186"),
}
_GENERIC_MOVES = {
    "head_up",
    "head_down",
    "back_up",
    "back_down",
    "legs_up",
    "legs_down",
    "feet_up",
    "feet_down",
    "preset_flat",
}


class Ergomotion4:
    def __init__(
        self, product: str, tx: str, rx: tuple[str, ...], *, meditation: bool = False
    ) -> None:
        self.product = product
        self.tx = tx
        self.rx = rx
        self.meditation = meditation
        self.subscribed: list[str] = []
        self.boot_writes = 0
        self.held_key = 0
        self.light = False
        self.rgb = (16, 32, 48)
        self.timer_end = 0
        self.wave = 0
        self.last_report = b""
        self.clock: datetime | None = None
        self.alarms: dict[int, bytes] = {}
        self.name = b""
        self.massage_program: int | None = None
        self.meditating = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed.clear()
            self.boot_writes = self.held_key = 0
            self.last_report = b""
        elif action == "before":
            if self.held_key:
                raise ValueError("Ergomotion 4.0 command ended without release")
        elif action == "subscribe" and uuid in self.rx:
            self.subscribed.append(uuid)
        elif action == "write" and uuid == self.tx and tuple(self.subscribed) == self.rx:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Ergomotion 4.0 unexpected {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        legacy_init = self.product in {"H", "M30"}
        boot_count = 1 if legacy_init else 3
        booting = self.boot_writes < boot_count
        if booting:
            expected = P1_RELEASE if legacy_init else QUERY
            if data != expected:
                raise ValueError(f"Ergomotion 4.0 startup expected {expected.hex()}")
            self.boot_writes += 1
        if data == QUERY and self.product != "H":
            # P2 ends refresh and queries; the firmware's motor watchdog is unknown.
            self.held_key = 0
            self._report(now_ms, notify)
        elif len(data) == 6 and data[:2] == b"\x04\x02" and self.product != "H":
            self._key(int.from_bytes(data[2:], "big"), now_ms)
        elif data[:2] in {b"\xe5\xfe", b"\xe6\xfe"}:
            if self.product == "M30" and booting:
                return
            if (
                self.product != "H"
                or len(data) != (9 if data[0] == 0xE6 else 8)
                or data[2] != 0x16
                or sum(data) % 256 != 255
                or (data[0] == 0xE6 and data[7] > 2)
            ):
                raise ValueError(f"Invalid P1 frame on {self.product}: {data.hex()}")
            self._key(int.from_bytes(data[3:7], "little"), now_ms)
        elif self.product == "M22" and data in _CUSTOM_MASSAGE:
            self.massage_program = data[-1] or None
        elif data[:2] in {b"\x09\x0a", b"\x0a\x02"}:
            self._color(data)
        else:
            self._shared_write(data)

    def _key(self, key: int, now_ms: int) -> None:
        held, single = _KEYS[self.product]
        if key in held and self.held_key in (0, key):
            self.held_key = key
        elif key == 0 and self.product == "H":
            self.held_key = 0
        elif self.meditation and key == 0x48000000:
            self.meditating = True
        elif key in single:
            if self.meditation and key == 0x08000000:
                self.meditating = False
            if key == 0x20000:
                self.light = not self.light
            elif key == 0x04000000:
                self.wave = (self.wave + 1) % 4
            elif key == 0x200:
                remaining = max(0, self.timer_end - now_ms)
                next_slot = ((remaining + 599_999) // 600_000 + 1) % 4
                self.timer_end = now_ms + next_slot * 600_000
            elif key == 0x02000000:
                self.timer_end = 0
        else:
            raise ValueError(f"Ergomotion 4.0 key {key:#x} is unavailable on {self.product}")

    def _report(self, now_ms: int, notify: Notify) -> None:
        seconds = max(0, self.timer_end - now_ms + 999) // 1000
        if self.product == "M10":
            status = bytes.fromhex("a50b0d") + bytes((0, 0, self.wave)) + bytes(10)
        elif self.product == "custom":
            status = (
                b"\xa5\x0b\x0d"
                + seconds.to_bytes(2, "big")
                + bytes(7)
                + bytes((self.light, 0, 0, 0))
            )
        elif self.product in _RGB_BUTTONS:
            status = (
                bytes(3)
                + seconds.to_bytes(2, "big")
                + bytes(7)
                + bytes((self.light, 0, 0, *self.rgb, 0))
            )
        else:
            return
        if status != self.last_report:
            self.last_report = status
            for uuid in self.rx:
                if uuid != _SILENT_RX:
                    notify(uuid, status)
                    break

    def _color(self, data: bytes) -> None:
        if (
            self.light
            and self.product == "4194RGB"
            and len(data) == 13
            and (data[:9] == bytes.fromhex("0a02000000000101bb") and data[-1] == 0)
        ):
            self.rgb = (255 - data[9], 255 - data[10], 255 - data[11])
        elif (
            self.light
            and self.product == "M19"
            and len(data) == 11
            and (data[:7] == bytes.fromhex("090a0002000001") and data[-1] == 0)
        ):
            self.rgb = (data[7], data[8], data[9])
        else:
            raise ValueError(f"Ergomotion 4.0 RGB frame unavailable on {self.product}")

    def _shared_write(self, data: bytes) -> None:
        if data and sum(data) % 256 != 255:
            raise ValueError(f"Ergomotion 4.0 checksum mismatch: {data.hex()}")
        if len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            self.clock = datetime(1900 + year, month + 1, day, hour, minute, second)
        elif len(data) == 18 and data[:2] == b"\xef\x02":
            self.name = data[2:-1].rstrip(b"\0")
        elif len(data) == 16 and data[:3] in {b"\xed\x80\x02", b"\xed\x80\x03"}:
            self._alarm(data)
        elif data == DISMISS:
            # C381 sends this write four times. Its physical effects are unverified.
            return
        else:
            raise ValueError(f"Unexpected Ergomotion 4.0 frame {data.hex()}")

    def _alarm(self, data: bytes) -> None:
        table = data[2]
        empty = False
        for i in range(3, 15, 4):
            hour, minute, day_or_second, wake = data[i : i + 4]
            if not any(data[i : i + 4]):
                empty = True
                continue
            valid = 0x80 < day_or_second <= 0xFF if table == 3 else day_or_second < 60
            if empty or hour >= 24 or minute >= 60 or wake not in (0, 3) or not valid:
                raise ValueError(f"Invalid Ergomotion 4.0 alarm row {data[i : i + 4].hex()}")
        self.alarms[table] = data[3:15]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if error != "ValueError":
            return None
        if (
            not declared
            and name in _GENERIC_MOVES
            and detail == "Control is unavailable for the selected Ergomotion 4.0 product"
        ):
            return "This layout uses its named remote controls instead of a generic motor or flat action"
        if (
            not declared
            and self.product in {"M22", "M30"}
            and name == "lights_toggle"
            and detail == "The selected product has no light toggle"
        ):
            return "This fixed remote has no light toggle"
        if (
            not declared
            and self.product in {"H", "M10", "M14", "M22", "M30"}
            and name in {"lights_on", "lights_off"}
            and detail == "Wait for reported light state before changing power"
        ):
            return (
                "This fixed remote offers a light toggle without separate on and off actions"
                if self.product in {"H", "M10", "M14"}
                else "This fixed remote has no light control"
            )
        if (
            name == "light_color"
            and detail == "RGB requires a selected RGB product and reported light-on state"
            and declared == (self.product in _RGB_BUTTONS)
        ):
            return (
                "C383–C385 require light on; the preceding power-off was confirmed"
                if declared
                else "This selected layout has no RGB control"
            )
        if (
            declared
            and name.startswith("button:")
            and name[7:] in _RGB_BUTTONS.get(self.product, ())
            and detail == "This control requires reported light-on state"
        ):
            return "The brightness area stays hidden after confirmed power-off"
        return None


def build(route: Route) -> Recipe | None:
    product = route.entry_data.get("product_type", "H")
    if product not in _KEYS:
        return None
    if product == "custom" and not (
        tuple(route.entry_data.get("ergomotion4_model_keys", ())) == ("o1", "o2", "o3", "o4")
        and tuple(route.entry_data.get("ergomotion4_massage_keys", ())) == ("m1", "m2", "m5", "m6")
        and route.entry_data.get("has_light")
        and not route.entry_data.get("ergomotion4_rgb")
    ):
        return None
    chars = [char for service in route.layout.get("services", {}).values() for char in service]
    tx = next((char for char in reversed(chars) if char in _TX), None)
    rx = tuple(char for char in chars if char in _RX)
    if tx is None or not rx:
        return None
    meditation = product == "M14" and route.entry_data.get(
        "ble_device_name", ""
    ).upper().startswith("KSBT03CP")
    extra: dict[str, Description] = {
        f"alarm:{kind}": method(
            "configure_alarm",
            {
                "alarm": {
                    "enabled": True,
                    "hour": hour,
                    "minute": minute,
                    "weekdays": days,
                    "slot": slot,
                    "massage": True,
                    "reference_time": "local_start",
                    "record_identity": None,
                }
            },
        )
        for kind, hour, minute, days, slot in (
            ("weekly", 7, 30, [0, 6], 1),
            ("once", 7, 30, [], 2),
        )
    }
    extra["alarm:clear_once"] = method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": False,
                "weekdays": [],
                "slot": 2,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )
    if product in _RGB_BUTTONS:
        extra["rgb:power_on"] = method("lights_on")
        extra["rgb:set_color"] = method("set_light_color", {"tuple": [255, 128, 0]})
        for key in _RGB_BUTTONS[product]:
            extra[f"rgb:{key}"] = {"entity": "button", "key": key, "action": "press"}
    elif product == "custom":
        extra["light:on_after_off"] = method("lights_on")
    if product in {"H", "M19"}:
        extra["stop:after_recall"] = steps(
            press("c050" if product == "H" else "c175"), method("stop_all"),
        )
    loss_after_ms = None
    if product == "M19":
        extra["fault:link_loss"] = method("hold_control", "c179", 1000)
        extra["after_reconnect:light_color"] = method("set_light_color", {"tuple": [127, 200, 255]})
        loss_after_ms = 155
    return Recipe(
        Ergomotion4(product, tx, rx, meditation=meditation),
        extra=extra,
        renew=(1250, 750),
        loss_after_ms=loss_after_ms,
    )
