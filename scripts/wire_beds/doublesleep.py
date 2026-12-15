"""com.okin.doublesleep 1.2.24 (109), accepted repair 2, command and notification catalogs.

P1 and P2 use binary bed keys. P3 only exercises the existing JSON compatibility
route. No driver reports motor positions. Identity, settings, timer values, revision
and read denial, immediate replies and link loss are synthetic. The legacy
history request is deliberately silent, leaving its quiet timer observable.
"""

from __future__ import annotations

import json
from datetime import datetime

from scripts.wire_calls import Description, method, press, set_value, steps

from . import FiniteProbe, Notify, ReadDenied, Recipe, Route

_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_REVISION = "00002a28-0000-1000-8000-00805f9b34fb"

# P1 holds both arrows and presets. P2 taps a preset or save key just once.
_P1_HELD = {
    bytes.fromhex("0502" + key + "00")
    for key in (
        "00000001",
        "00000002",
        "00000004",
        "00000008",
        "00000040",
        "00000080",
        "00000010",
        "00000020",
        "40000000",
        "80000000",
        "00010000",
        "00040000",
        "00008000",
        "00002000",
        "00004000",
        "00001000",
        "08000000",
    )
}
_P2_HELD = {
    bytes.fromhex("aa0000010104") + (1 << motor).to_bytes(4, "little") for motor in range(10)
}
_P2_TAPS = {bytes.fromhex("aa0000010301") + bytes([key]) for key in (1, 2, 3, 4, 5, 6, 9)} | {
    bytes.fromhex("aa0000010501") + bytes([key]) for key in range(0x21, 0x27)
}
_P1_MASSAGE = {
    bytes.fromhex(key)
    for key in (
        "05020000010000",
        "05020000020000",
        "05020000080000",
        "05020080000000",
        "05020000040000",
        "05021000000000",
        "05020400000000",
    )
}
_REGULAR = bytes.fromhex("2a000002810103")
_SONIC = bytes.fromhex("2a0000068100")


class DoubleSleep:
    """A single active bed key and notification-driven, per-receiver settings."""

    loss_deadline_ms = 300

    def __init__(self, driver: str, *, rgb: bool, sonic: bool, deny_revision: bool) -> None:
        self.driver = driver
        self.deny_revision = deny_revision
        self.subscribed = self.interrupted = self.clock_set = False
        self.held: bytes | None = None
        self.pending: bytes | None = None
        self.history = False
        self.privacy = 0
        self.alarm = bytes(6)  # day mask, preset, enabled, hour, minute, massage
        self.sequence = 0
        self.massage_on = False
        self.light = bytearray.fromhex("020101020304") if rgb else bytearray(6)
        # V163 and V164 exercise the catalog's unchecked regular length byte.
        self.regular = bytearray.fromhex("2a000002816303000000000000")
        self.has_sonic = sonic
        self.sonic = bytearray.fromhex(
            "2a000006810b0004080100050058025802" if sonic else "2a000006810b0000000100010058025802"
        )
        self.stop = bytes.fromhex("05020000000000" if driver == "p1" else "aa000001010400000000")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted = self.held is not None
            self.held = self.pending = None
            self.subscribed = self.history = False
        elif action == "before":
            if self.held or self.pending:
                raise ValueError("missing SleepEase release or readback")
            self.clock_set = False
        else:
            raise ValueError("unscoped SleepEase operation")
        return b""

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if (action, service, uuid) == ("subscribe", _UART, _RX) and not self.subscribed:
            self.subscribed = True
        elif (action, service, uuid) == ("read", _INFO, _REVISION) and self.subscribed:
            if self.deny_revision:
                raise ReadDenied("SleepEase revision unavailable")
            return b"1.2"
        elif (action, service, uuid) == ("write", _UART, _TX) and self.subscribed:
            if self.driver == "p3":
                self._json(data, notify)
            else:
                self._binary(data, notify)
        else:
            raise ValueError("unexpected SleepEase service, characteristic or operation")
        return b""

    def _binary(self, data: bytes, notify: Notify) -> None:
        if data == b"\x01\xb3\x01" and self.history:
            self.history = False
            return
        if self.pending and self.pending != data:
            raise ValueError("missing SleepEase readback")
        self.pending = None
        if data == self.stop:
            self.held = None
            return
        if self.held and (data != self.held or self.held in _P2_TAPS):
            raise ValueError("missing SleepEase release before another key")
        p1 = self.driver == "p1"
        if data in (_P1_HELD if p1 else _P2_HELD | _P2_TAPS):
            self.held = data
        elif data == b"\x01\xb1\x02" and not self.history:
            self.history = True
        elif data.startswith(b"\x07\x04" if p1 else bytes.fromhex("aa0000030108")):
            if p1:
                year, month, day, weekday, h, m, s = data[2:]
                year, month, weekday = year + 1900, month + 1, weekday + 1
            else:
                year, month, day, weekday, h, m, s, _ = data[6:]
                year += 2000
            if datetime(year, month, day, h, m, s).isoweekday() != weekday:
                raise ValueError("wrong SleepEase calibration weekday")
            self.clock_set = True
        elif data.startswith(b"\x07\x05" if p1 else bytes.fromhex("aa000003020801")):
            self._set_alarm(data[2:] if p1 else data[7:])
        elif data == (b"\x00\xc0" if p1 else bytes.fromhex("2a000003810101")):
            days, preset, enabled, hour, minute, massage = self.alarm
            report = (
                b"\xa5\x0c\x00\x00" + bytes((days, preset, hour, minute, 0, enabled, massage))
                if p1
                else bytes.fromhex("2a000003810801") + self.alarm + bytes(1)
            )
            notify(_RX, report)
        elif p1:
            self._p1(data, notify)
        else:
            self._p2(data, notify)

    def _set_alarm(self, data: bytes) -> None:
        p1 = self.driver == "p1"
        if data == bytes(8 if p1 else 7):
            self.alarm = bytes(6)
        else:
            if p1:
                massage, preset, hour, minute, pad, flag, enabled, days = data
                if flag != 1:
                    raise ValueError("wrong P1 alarm flag")
            else:
                days, preset, enabled, hour, minute, pad, massage = data
            if (
                not self.clock_set
                or enabled != 1
                or not days
                or preset not in (1, 9, 5, 6, 8)
                or hour > 23
                or minute > 59
                or pad
                or massage > 1
            ):
                raise ValueError("invalid SleepEase alarm")
            self.alarm = bytes((days, preset, enabled, hour, minute, massage))
        self.pending = b"\x00\xc0" if p1 else bytes.fromhex("2a000003810101")

    def _p1(self, data: bytes, notify: Notify) -> None:
        if data == b"\x00\xb0":
            # The short massage response (V159) bypasses the parameter branch.
            if self.massage_on:
                notify(_RX, bytes.fromhex("a50b0000580203f506"))
                return
            report = bytearray(19)
            report[:2] = b"\xa5\x0b"
            report[14:17] = bytes((self.privacy, 0, 3))
            notify(_RX, bytes(report))
        elif data in _P1_MASSAGE:
            if data == bytes.fromhex("05020000010000"):
                self.massage_on = not self.massage_on
            self.pending = b"\x00\xb0"
        elif data in (b"\x01\xb2\x00", b"\x01\xb2\x01"):
            self.privacy = data[-1]
        elif data.hex() not in ("050200", "05020002000000", "020b000001"):
            raise ValueError("unknown SleepEase P1 key")

    def _p2(self, data: bytes, notify: Notify) -> None:
        if data.hex() == "2a000005810900ffff00002225124b":
            # Page 2, one LE16 function. Function 7 selects sonic controls.
            report = bytearray.fromhex("2a000005810e0002010000000000000000000000")
            report[9] = 7 if self.has_sonic else 1
            report[12] = 2 if self.light[0] == 2 else 1
            notify(_RX, bytes(report))
        elif data.hex() == "2a0000078100":
            report = bytearray.fromhex("2a0000078109000002000000003203")
            report[11] = self.privacy
            notify(_RX, bytes(report))
        elif data.hex() in ("aa000007020100", "aa000007020101"):
            self.privacy = data[-1]
        elif data.hex() == "2a0000048100":
            notify(_RX, bytes.fromhex("2a0000048106") + self.light)
        elif data.startswith(bytes.fromhex("aa0000040106")):
            self.light[1] ^= 1
            if data[6:] != self.light:
                raise ValueError("SleepEase toggle lost the reported light settings")
        elif data == _REGULAR:
            notify(_RX, bytes(self.regular))
        elif data == _SONIC:
            notify(_RX, bytes(self.sonic))
        elif data.startswith(bytes.fromhex("aa0000020101")) and len(data) == 7:
            self._regular(data[6])
            self.pending = _REGULAR
        elif data.startswith(bytes.fromhex("aa000006")):
            self._sonic(data[4:])
        elif data.hex() == "2a0000088100":
            notify(_RX, bytes.fromhex("2a00000881020118"))
        elif data.hex() not in ("aa0000010200", "aa00000701080002010100000000"):
            raise ValueError("unknown SleepEase P2 key")

    def _regular(self, key: int) -> None:
        # Report each new level as the low nibble beside the shared mode.
        report = self.regular
        if key == 0x40:
            report[7:] = bytes.fromhex("355802065802")
        elif key == 0x41:
            report[7:] = bytes(6)
        elif 66 <= key <= 69:
            for offset in (7, 10):
                report[offset] = (key - 65) << 4 | (report[offset] & 15)
        elif 73 <= key <= 75:
            report[8:10] = report[11:13] = (600 * (key - 72) - 1).to_bytes(2, "little")
        elif key == 79:
            report[7] &= 0xF0
        elif 80 <= key <= 87:
            # 83 follows head level 1 here. A wrap from foot level 4 aliases this key.
            offset, level = divmod(key - 80, 4)
            index = 7 + 3 * offset
            report[index] = (report[index] & 0xF0 or 0x10) | (level * 3 or 1)
        else:
            raise ValueError("unknown SleepEase regular massage key")

    def _sonic(self, data: bytes) -> None:
        report = self.sonic
        if data.hex() in ("05020000", "05020001"):
            report[9] = data[-1]
            return
        if data.hex() in ("0c020000", "0c020001"):
            report[7:9] = b"\x04\x06" if data[-1] else bytes(2)
        elif (
            data[:3] == b"\x02\x03\x00"
            and len(data) == 5
            and data[3] in (1, 2)
            and data[4] in (0, 4, 6, 8)
        ):
            report[6 + data[3]] = data[4]
        elif data[:3] == b"\x03\x02\x00" and len(data) == 4 and 1 <= data[3] <= 6:
            report[11] = data[3]
        elif data[:4] == b"\x0b\x06\x00\x03" and len(data) == 8 and data[4:6] == data[6:]:
            timer = int.from_bytes(data[4:6], "little") + 1
            if timer not in (600, 1200, 1800):
                raise ValueError("invalid sonic massage timer")
            report[13:15] = report[15:17] = timer.to_bytes(2, "little")
        else:
            raise ValueError("unknown SleepEase sonic massage key")
        self.pending = _SONIC

    def _json(self, data: bytes, notify: Notify) -> None:
        # The existing P3 probes each fit one fragment. The two sequence
        # increments are shared by the compact JSON id and its outer header.
        message = json.loads(data[14:])
        command, value = message["cmd"], message["val"]
        self.sequence = (self.sequence + 2) & 255
        if command == "s_time":
            if not isinstance(value, dict) or set(value) != {"ts", "utc"}:
                raise ValueError("invalid SleepEase JSON time")
        elif (command, value) not in (
            ("q_realtime", {"time": 65535}),
            ("q_realtime", {"time": 1}),
            ("q_antiSnore", {}),
            ("q_sens", {}),
            ("q_part", {}),
            ("s_init", 0),
        ):
            raise ValueError("unexpected SleepEase compatibility query")
        payload = json.dumps(
            {"id": (self.sequence - 1) & 255, "cmd": command, "val": value}, separators=(",", ":")
        ).encode()
        kind = 2 if command.startswith("s_") else 0
        header = bytes(
            (kind, self.sequence, 1, 0, len(payload) + 7, 0, 0, 17, 3, 89, 68, 89, len(payload), 0)
        )
        if data != header + payload:
            raise ValueError("wrong SleepEase JSON sequence or framing")
        response = {"q_sens": {"L": [1], "R": [3]}, "q_part": 12, "s_init": {"ver": "1.0.2"}}.get(
            command
        )
        if response is not None:
            payload = json.dumps({"cmd": command, "val": response}, separators=(",", ":")).encode()
            notify(
                _RX,
                header[:4]
                + bytes([len(payload) + 7])
                + header[5:12]
                + bytes([len(payload), 0])
                + payload,
            )

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.interrupted
            and declared
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "SleepEase session ended")
        ):
            return "The simulated link failed between a delivered arrow and its next refresh."
        if error != "ValueError":
            return None
        if (
            declared
            and self.driver != "p3"
            and name == "child_lock:blocked"
            and detail == "SleepEase child lock blocks this action"
        ):
            return "Local child mode blocks arrows before any BLE write."
        if declared:
            return None
        if detail == "This bed cannot save that memory position" and (
            (self.driver == "p1" and name in ("memory_program_1", "memory_program_2"))
            or (self.driver == "p3" and name == "memory_program_1")
        ):
            return "Only P2 has save commands."
        if self.driver != "p3":
            return None
        key, _, action = name.partition("_")
        motor = key in ("head", "back", "legs", "feet")
        if (
            motor
            and action == "stop"
            and detail == "SleepEase action is unavailable for this driver"
        ):
            return "The existing P3 JSON route has no release key."
        if detail == "The selected SleepEase profile has no bed controls" and (
            (motor and action in ("up", "down"))
            or name
            in (
                "preset_flat",
                "preset_zero_g",
                "preset_anti_snore",
                "preset_tv",
                "preset_lounge",
                "memory_recall_1",
            )
        ):
            return "The existing P3 JSON route has no bed-control keys."
        return None


def build(route: Route) -> Recipe | None:
    options = route.receiver_options
    driver = options.get("driver", route.variant)
    model = route.entry_data.get("product_type")
    if (
        route.bed_type != "doublesleep"
        or driver not in ("p1", "p2", "p3")
        or route.variant not in (None, driver)
        or not (model == "3" or model == "10135" and driver == "p2")
    ):
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    roles = [
        (_UART, _TX, {"write" if driver == "p3" else "write-without-response"}),
        (_UART, _RX, {"notify", "indicate"}),
    ]
    if _REVISION in services.get(_INFO, ()):
        if _REVISION in services.get(_UART, ()) and not route.layout.get("service_scoped"):
            return None
        roles.append((_INFO, _REVISION, {"read"}))
    if any(
        char not in services.get(service, ())
        or not modes.intersection(props.get(char, props.get("*", modes)))
        for service, char, modes in roles
    ):
        return None
    rgb = options.get("rgb", False)
    sonic = options.get("sonic", False)
    if driver != "p2" and (rgb or sonic):
        return None
    bed = DoubleSleep(
        driver, rgb=rgb, sonic=sonic, deny_revision=options.get("deny_revision", False)
    )
    if driver == "p3":
        return Recipe(bed, blocked_hold=True)
    move = method("hold_control", "doublesleep_2", 1400)
    extra: dict[str, Description] = {
        "alarm:program": {
            "service": "doublesleep.request",
            # V098 and V102, Monday at 07:15 with vibration preset.
            "data": {
                "action": "alarm",
                "hour": 7,
                "minute": 15,
                "weekdays": ["mon"],
                "alarm_preset": "vibration",
                "alarm_massage": False,
            },
        },
        "privacy:refresh": steps(
            set_value("switch", "doublesleep_privacy", True),
            press("doublesleep_53"),
            set_value("switch", "doublesleep_privacy", False),
            press("doublesleep_53"),
        ),
        "child_lock:blocked": steps(set_value("switch", "doublesleep_child_lock", True), move),
        "child_lock:unblocked": steps(set_value("switch", "doublesleep_child_lock", False), move),
    }
    if driver == "p2":
        extra["light:readback"] = (
            press("doublesleep_54")
            if rgb
            else steps(press("doublesleep_58"), press("doublesleep_54"))
        )
        for preset in ("anti_snore", "lounge", "tv", "zero_g"):
            extra[f"save:{preset}"] = {
                "service": "doublesleep.request",
                "data": {"action": "save_preset", "preset": preset},
            }
    if loss := options.get("link_loss", False):
        extra.update(
            {
                "fault:link_loss": move,
                "after_reconnect:move": method("hold_control", "doublesleep_5", 400),
            }
        )
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        finite=FiniteProbe(move, 950, 650),
        extra=extra,
        loss_after_ms=100 if loss else None,
        first_command="button:doublesleep_54" if rgb else None,
    )
