"""HEKA 4.0.9 (409). Synthetic travel, sleep samples and firmware on the app's GATT paths."""

from __future__ import annotations

from functools import reduce
from operator import xor

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_calls import Description, method, set_value, steps

_SERVICE = "0000ffe0-0000-1000-8000-00805f9b34fb"
_IO = "0000ffe1-0000-1000-8000-00805f9b34fb"
_BASES = ("l3", "l5", "l7")
_HOME = (
    "al",
    "ar",
    "am",
    "as",
    "asl",
    "asr",
    "ac",
    "al_secondary",
    "ar_secondary",
    "am_secondary",
    "as_secondary",
)
_BOUND = ("ai", "ail", "air", "ais", "atl", "atr", "ats")
_FIXED = {
    bytes.fromhex("ffffffff05" + suffix)
    for suffix in ("00000000d700", "00000008d6c6", "0005006a472e", "0000a00a2f07", "0000a10a2e97")
}
_LEVELS = {
    bytes.fromhex("ffffffff05000000" + key)
    for key in (
        "4f96f4",
        "50d73c",
        "5116fc",
        "5256fd",
        "53973d",
        "54d6ff",
        "55173f",
        "56573e",
        "58d6fa",
        "59173a",
        "5a573b",
    )
}


def _xor(data: bytes) -> bytes:
    return data + bytes([reduce(xor, data)])


class Heka:
    def __init__(self, model: str) -> None:
        self.model = model
        self.ready = False
        self.position = [5, 15, 10, 0]
        self.target = self.position.copy()
        self.memory = self.position.copy()
        self.status = 1
        self.work = [0, 0]
        self.waist = 2
        self.clock = bytes.fromhex("1a0c0f0a0405")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.ready = False
        elif action == "subscribe" and uuid == _IO and not self.ready:
            self.ready = True
        elif action == "before":
            pass
        elif action == "write" and uuid == _IO and self.ready:
            if self.model in _BASES:
                self.electric(data, notify)
            elif data.startswith(b"\xea\xea"):
                self.flash(data, notify)
            elif self.model in _HOME or data[:3].hex() in ("8e5a45", "a5a50d"):
                self.mattress(data, notify)
            else:
                raise ValueError("ordinary write to a bound-only mattress")
        else:
            raise ValueError("unexpected HEKA GATT operation")
        return b""

    def electric(self, data: bytes, notify: Notify) -> None:
        if data in _LEVELS and self.model != "l3":
            return
        if data in _FIXED:
            if data[7] == 0xA0:
                self.memory = self.position.copy()
            elif data[7] == 0xA1:
                self.target = self.memory.copy()
            elif data[8] == 0:
                self.target = self.position.copy()
            else:
                self.target = [0, 15 if data[8] == 106 else 0, 0, 0]
            return
        if (
            len(data) != 20
            or data[:6] != bytes.fromhex("ffffffff0100")
            or data[7] != 20
            or sum(data[:18]) != int.from_bytes(data[-2:], "little")
        ):
            raise ValueError("invalid electric frame")
        if data[6] == 0x16 and data[8] == 100 and 1 <= data[9] <= 4:
            self.target[data[9] - 1] = data[10]
        elif data[6] == 0x1C and data[8] == 5 and self.model != "l3":
            notify(_IO, data)
        elif data[6:9] == b"\x17\x14\xa0":
            for i, target in enumerate(self.target):
                self.position[i] += max(-10, min(10, target - self.position[i]))
            axes = (3, 1, 2, 0) if self.model == "l5" else (0, 1, 2, 3)
            angles = bytes(self.position[i] for i in axes)
            flags = bytes(53 if self.position[i] == self.target[i] else 0 for i in axes)
            notify(_IO, bytes.fromhex("ffffffff0100181400") + angles + flags + bytes(3))
        else:
            raise ValueError("unsupported electric key")

    def mattress(self, data: bytes, notify: Notify) -> None:
        head = data[:3]
        if len(data) != (11 if data[:4].hex() == "8e5a5001" else 9) or sum(
            data[:-2]
        ) != int.from_bytes(data[-2:], "big"):
            raise ValueError("invalid mattress frame")
        op = head.hex()
        value = data[3]
        response = b"\x01"
        if op == "8e5a45":
            self.status = value or self.status
            response = bytes([self.status])
        elif op == "a5a50d":
            response = bytes([48, 7, 5])
        elif op == "8e5a4c":
            side = data[5] if value else data[4]
            if value:
                self.work[side] = data[4]
            response = bytes([self.work[side]])
        elif op == "8e5a57":
            if value:
                self.waist = data[4]
            response = bytes([self.waist])
        elif op == "8e5a54":
            response = data[4:7]
        elif op == "8e5a58":
            response = bytes([value, *range(1, 16)])
        elif op == "8e5a62":
            response = b"\0\0\0\1"
        elif op == "8e5a50":
            response = bytes([5, 1, 2, 3, 4])
        elif op == "8e5a51":
            response = bytes([value]) + bytes(range(12))
        elif op == "0e2001":
            notify(_IO, head + response)
            notify(_IO, bytes.fromhex("0e201001"))
            return
        elif op == "0e2002":
            notify(_IO, bytes.fromhex("0e20a001"))
            notify(_IO, bytes.fromhex("0e2005010000000000"))
            if value != 4:
                notify(_IO, bytes.fromhex("0e200701"))
            return
        elif op in ("0e20a0", "0e2005", "0e2007", "0e20a3", "0e2010", "8e5a27"):
            return
        elif op in ("8e5a61", "8e5a49", "8e5a4a", "8e5a55", "1e100a"):
            response = bytes([value])
        elif op not in ("a5a517", "8e5a20", "8e5a53"):
            raise ValueError("unexpected mattress command")
        notify(_IO, head + response)

    def flash(self, data: bytes, notify: Notify) -> None:
        if reduce(xor, data):
            raise ValueError("bad XOR")
        match data[2]:
            case 1:
                notify(_IO, _xor(data[:3] + self.clock))
            case 2 if len(data) == 10:
                self.clock = data[3:9]
                notify(_IO, bytes.fromhex("eaea020103"))
            case 3:
                notify(_IO, _xor(bytes.fromhex("eaea030000060000002000")))
            case 4 if data[3:5] == bytes(2):
                notify(_IO, _xor(bytes.fromhex("eaea0400a01040901a") + bytes([255]) * 10))
            case 5:
                return
            case 6:
                notify(_IO, data)
                if data[3]:
                    notify(_IO, bytes.fromhex("eaea0602010203040c04"))
            case _:
                raise ValueError("unexpected clock or report command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        absent = {
            f"{axis}_{op}"
            for axis in ("back", "legs", "head", "feet")
            for op in ("up", "down", "stop")
        }
        if self.model not in _BASES:
            absent |= {"stop_all", "preset_flat"}
            if (
                name in ("memory_recall_1", "memory_program_1")
                and detail == "Contract Test Bed does not support Memory position."
            ):
                return "The mattress has no base memory."
        if name in absent and detail == "Contract Test Bed does not support Movement.":
            return "The base uses absolute targets. The mattress has no directional keys."
        if (
            name == "massage_off"
            and self.model == "l3"
            and detail == "Contract Test Bed does not support Massage."
        ):
            return "L3 has no massage."
        return None


def build(route: Route) -> Recipe | None:
    model = route.variant
    if (
        route.bed_type != "heka"
        or not model
        or model not in (*_BASES, *_HOME, *_BOUND)
        or route.layout.get("services", {}).get(_SERVICE) != [_IO]
    ):
        return None
    extra: dict[str, Description] = {}
    if model in _BASES:
        finite = FiniteProbe(method("set_motor_position", "back", 60), 700, 650)
        if model != "l3":
            extra["massage:active"] = steps(
                method("set_massage_timer", 10),
                set_value("number", "heka_back", 3),
                set_value("number", "heka_legs", 2),
                set_value("number", "heka_frequency", 1),
                method("massage_off"),
            )
    else:
        finite = FiniteProbe(method("sync_clock"), 5, 3, cancel_only=True)
        for op in ("bind", "monitor", "read_report", "clear_report"):
            extra["sleep:" + op] = method(
                "operation", op, {"companion_ready": True, "calibrate_before_clear": True}
            )
        if model in _HOME:
            extra["scene:home"] = method(
                "operation",
                "scene",
                {
                    "scene": "home",
                    "left": [170, 65, 48],
                    "child": {"height": 170, "weight": 65, "birth_year": 2000, "gender": "female"},
                },
            )
            extra["setup:resume"] = method("operation", "resume", {})
            if model in ("al", "ar_secondary", "ac"):
                extra["setup:activate"] = method("operation", "activate", {"scene": "display"})
                extra["setup:calibrate"] = method("operation", "calibrate", {})
            if model == "al":
                extra["setup:study"] = method(
                    "operation", "study", {"study_side": 0, "confirm_adjustment": True}
                )
    return Recipe(Heka(model), finite=finite, extra=extra)
