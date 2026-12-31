"""智能床垫专业版 1.3.3 (133), MED Bluetooth.

Synthetic initial readings and immediate notifications illustrate the inbound
JSON formats. One pressure step per selected cell is illustrative only.
"""

from __future__ import annotations

import json
import re

from scripts.wire_calls import method, press

from . import FiniteProbe, Notify, Recipe, Route, gatt_properties

SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
WRITE = "0000fff2-0000-1000-8000-00805f9b34fb"
NOTIFY = "0000fff1-0000-1000-8000-00805f9b34fb"
_ACTION = re.compile(rb"#(F[1-6]&|M[34]&1&|C[47]&[01]&|C[56]&[0-6]&)\r\n")
_BASE = {
    f"{axis}_{key}" for axis in ("head", "back", "legs", "feet") for key in ("up", "down", "stop")
}
_BASE.update({"preset_flat", "memory_recall_1", "memory_program_1"})


def _line(code: str, data: object) -> bytes:
    return json.dumps({"code": code, "data": data}, separators=(",", ":")).encode() + b"\r\n"


class Mattress:
    def __init__(self) -> None:
        self.air = list(range(10, 340, 10))
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if action == "disconnect":
            self.subscribed = False
            return b""
        if action == "subscribe" and uuid == NOTIFY and not self.subscribed:
            self.subscribed = True
            packet = _line(
                "D0",
                {
                    "pose": "1,0",
                    "weight": 72,
                    "height": 175,
                    "position": {"head": [1]},
                    "surface_pressure": [4, 9],
                    "air_pressure": self.air,
                },
            )
            notify(NOTIFY, packet[:96])
            notify(NOTIFY, packet[96:] + _line("A8", 0))
            notify(NOTIFY, _line("D2", [1, 2, 3]) + _line("D6", {"wrist": [9], "leg": [12]}))
            notify(NOTIFY, _line("A7", {"F1": "Flat"}))
            notify(NOTIFY, b"LOG")
            notify(NOTIFY, b"START")
            record = bytes((24, 12, 31, 1, 2, 3)) + bytes(404)
            notify(NOTIFY, b"M0" + bytes(6))
            notify(NOTIFY, record[:1])  # 0x18 is a year inside a history block.
            data = (record * 4)[1:]
            for offset in range(0, len(data), 180):
                notify(NOTIFY, data[offset : offset + 180])
            notify(NOTIFY, b"LOGE")
            notify(NOTIFY, b"ND")
            return b""
        if action != "write" or uuid != WRITE or not self.subscribed:
            raise ValueError("Unexpected mattress operation")
        if _ACTION.fullmatch(data):
            code = data[1:3].decode()
            if code.startswith("F"):
                notify(NOTIFY, _line(code, "Start") + _line(code, "End"))
            elif code.startswith("M"):
                notify(NOTIFY, _line(code, "on"))
        elif len(data) == 14 and data[:4] == b"#B1&" and data[-3:] == b"\x1e\r\n":
            mask = data[4:9]
            if not any(mask) or max(mask) > 127 or mask[-1] & 3:
                raise ValueError("Invalid cell mask")
            if data[9:11] not in (
                b"\x01\x0a",
                b"\x01\x1e",
                b"\x01\x64",
                b"\x02\x03",
                b"\x02\x05",
                b"\x02\x0a",
            ):
                raise ValueError("Invalid adjustment")
            bits = "".join(f"{x:07b}" for x in mask)
            for slot, bit in enumerate(bits[:33]):
                if bit == "1":
                    self.air[slot] += 1 if data[9] == 1 else -1
            notify(NOTIFY, _line("D1", self.air))
        else:
            raise ValueError("Unknown mattress command")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _BASE
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "The air mattress does not control a motorized base."
        return None


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type != "smart_mattress_pro"
        or not route.entry_data.get("ble_device_name")
        or not {WRITE, NOTIFY}.issubset(route.layout["services"].get(SERVICE, ()))
        or not {"write", "write-without-response"}.intersection(
            gatt_properties(route.layout, WRITE)
        )
        or not {"notify", "indicate"}.intersection(gatt_properties(route.layout, NOTIFY))
    ):
        return None
    extra = {
        f"cells:{direction}:{strength}": method("adjust_cells", cells, direction, strength)
        for direction, selections in (
            ("raise", [[1], [2], list(range(1, 34))]),
            ("lower", [[33], [1, 2, 15, 16, 29, 30, 31, 32, 33], [1, 1, 32]]),
        )
        for strength, cells in zip(("low", "medium", "high"), selections, strict=True)
    }
    return Recipe(
        Mattress(),
        connect=("async_on_connect",),
        extra=extra,
        finite=FiniteProbe(press("smart_mattress_left"), 5, 3, cancel_only=True),
    )
