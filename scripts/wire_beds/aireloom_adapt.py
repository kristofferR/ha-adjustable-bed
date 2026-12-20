"""Aireloom Adapt / React 2.4.5. Synthetic pressures and one two-part movement."""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

SERIAL = "aa40ed00-65c2-11e4-9de0-0002a5d5c51b"
CLOCK = "0ccd9540-86c0-11e4-9f08-0002a5d5c51b"
PROFILE = "96dcd8c0-5a8a-11e4-b07a-0002a5d5c51b"
STATUS = "83e26b60-5a8d-11e4-8a2e-0002a5d5c51b"
HISTORY = "b6bab720-5f80-11e4-94d6-0002a5d5c51b"
SOFTWARE = "00002a28-0000-1000-8000-00805f9b34fb"
RECORD = bytes.fromhex("0101020000000000" + "8a" * 12)
SIDES = {
    "1": ("both",),
    "2": ("left",),
    "3": ("right",),
    "4": ("left", "right", "both"),
    "5": ("left",),
}


class Mattress:
    def __init__(self, layout: str) -> None:
        self.layout = layout
        self.subscribed: set[str] = set()
        self.status = bytes.fromhex("00040e31777800050f327679") + bytes(8)
        self.targets = bytes.fromhex("ff010000" + "fa001628507f" * 2)
        self.readings = {
            "00002a00-0000-1000-8000-00805f9b34fb": b"Test",
            "00002a27-0000-1000-8000-00805f9b34fb": b"Example",
            "00002a26-0000-1000-8000-00805f9b34fb": bytes([1, 2, 3]),
            SOFTWARE: bytes([1, 1, 65]),
            "def0d9a0-90ee-11e4-8e4a-0002a5d5c51b": bytes.fromhex("04030201"),
            CLOCK: bytes.fromhex("0f0f0a04030201"),
            SERIAL: b"\0",
            HISTORY: b"",
        }
        self.history = (RECORD,) * 3

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            self.subscribed.add(uuid)
        if action == "read":
            if uuid == STATUS:
                return self.status
            if uuid == PROFILE:
                return self.targets
            return self.readings[uuid]
        if action != "write":
            return b""
        if uuid not in self.subscribed:
            raise ValueError("Write before subscription")
        if (
            uuid == CLOCK
            and len(data) == 7
            and data[:2] == b"\x0f\x0f"
            and data[2] == sum(data[3:]) % 256
        ):
            self.readings[uuid] = data
            notify(uuid, data)
        elif (
            uuid == SERIAL
            and data[:2] == bytes([255, len(data) - 4])
            and int.from_bytes(data[2:4], "little") == sum(data[4:])
        ):
            if data[4:] == b"\x07":
                notify(uuid, bytes.fromhex("ff0a00000701fe03020102030405"))
            elif data[4:] == b"\x02":
                self.history = (bytes(20),)
                notify(uuid, bytes.fromhex("ff0200000201"))
            elif data[4:] in (b"\x01", b"\x01\0", b"\x01\1"):
                notify(uuid, bytes.fromhex("ff0200000101"))
            elif data[4] == 4 and len(data) == 8 and data[5] in (1, 2):
                notify(uuid, bytes.fromhex("ff0200000401"))
            else:
                raise ValueError("Unknown serial operation")
        elif uuid == HISTORY and data == b"\xff\0":
            for frame in self.history:
                notify(uuid, frame)
        elif (
            uuid == PROFILE
            and len(data) == 28
            and data[0] == 15
            and data[1] in (15, 191 if self.layout == "1" else 175)
        ):
            if sum(data[4:]) != int.from_bytes(data[2:4], "little"):
                raise ValueError("Invalid profile sum")
            values = tuple(
                int.from_bytes(data[i : i + 2], "big", signed=True) for i in range(4, 28, 2)
            )
            if set(values) - {-10, -6, -3, 0, 10, 30, 70, 127}:
                raise ValueError("Unknown firmness")
            notify(uuid, bytes.fromhex("fff00000"))
            self.targets = bytes.fromhex("ff010000") + bytes(
                x & 255 if x else old for x, old in zip(values, self.targets[4:], strict=True)
            )
            self.status = bytes((140 if x == 127 else max(0, x)) for x in values) + bytes(8)
            notify(uuid, self.targets)
            notify(STATUS, self.status)
        else:
            raise ValueError("Unknown mattress frame")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name
            in (
                {
                    f"{axis}_{direction}"
                    for axis in ("head", "back", "legs", "feet")
                    for direction in ("up", "down", "stop")
                }
                | {"preset_flat", "memory_recall_1", "memory_program_1"}
            )
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
            and error == "ServiceValidationError"
        ):
            return "No adjustable base or memories on this mattress."
        return None


def build(route: Route) -> Recipe | None:
    key = str(route.entry_data.get("product_type"))
    if route.bed_type != "aireloom_adapt" or key not in SIDES:
        return None
    extra = {
        "info": method("configuration"),
        "summary:correct": method("download", correct=True),
        "summary:archive": {"service": "aireloom_adapt.archive", "data": {}},
    }
    for side in SIDES[key]:
        extra["profile:" + side] = method("apply_profile", side, "saved", "00112345", 75.8, 180)
        extra["session:" + side] = method("stop_session", side)
    extra["aireloom:quality"] = {"service": "aireloom_adapt.quality", "data": {"seconds": 600}}
    return Recipe(Mattress(key), extra=extra, blocked_hold=True)
