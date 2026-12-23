"""花花卡莎 1.0: one synthetic control box per layout, from the clean-room report.

The box takes only the layout's keys, listed in ``tests/fixtures/fafacasa_layouts.json.gz``,
at the app's rhythm (120 ms refresh, one END per press) and only after its five questions.
It reads no position, motor, massage or light state from the bed, so there is none here.
Which accessories it has, their first state and the immediate replies are synthetic.
"""

from __future__ import annotations

import gzip
import json
from functools import cache
from pathlib import Path

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_LAYOUTS = Path(__file__).parents[2] / "tests/fixtures/fafacasa_layouts.json.gz"
_UART = tuple(f"6e40000{n}-b5a3-f393-e0a9-e50e24dcca9e" for n in (1, 2, 3))
_FEE9 = (
    "0000fee9-0000-1000-8000-00805f9b34fb",
    "d44bc439-abfd-45a2-b575-925416129600",
    "d44bc439-abfd-45a2-b575-925416129601",
)
_QUESTIONS = ("6e02010071", "6e08010178", "6e0a000179", "6e1a000088", "5e1a000179")
_ALARMS = {"uzrm": ("reading", 0x58)}
# Each layout sampled, and what its bed answers.
_ANSWERS = {
    # A box can report a light its remote has no page for.
    "uzrm": "alarm air", "virm": "light", "uyrm": "aroma", "p2rm": "light", "6brm": "light",
    "tzrm": "light",
}
_END = 0x6E


@cache
def _frozen() -> dict[str, list[str]]:
    return json.loads(gzip.decompress(_LAYOUTS.read_bytes()))


def _sum(body: bytes) -> bytes:
    return body + bytes([sum(body) & 255])


class Fafacasa:
    def __init__(self, layout: str, tx: str, rx: str) -> None:
        keys, alarms = _frozen()[layout]
        self.tx, self.rx = tx, rx
        self.held = {int(key[:2], 16) for key in keys.split() if key.endswith("*")}
        self.taps = {int(key, 16) for key in keys.split() if not key.endswith("*")}
        self.answers = set(_ANSWERS[layout].split())
        self.wake, self.wake_code = _ALARMS.get(layout, (None, 0))
        assert self.wake is None or self.wake_code in bytes.fromhex(alarms)
        self.asked: int | None = None
        self.key: int | None = None
        self.last = 0
        self.low: int | None = None
        self.aroma = 0x1B
        # Left side: medium, warm for 4 hours, and no wake-up.
        self.air = {0: 1, 1: 2, 2: 1, 3: 2, 4: 3, 5: 0, 6: 0, 7: 1, 8: 1, 9: 2}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.asked = self.key = self.low = None
        elif action == "subscribe" and uuid == self.rx and self.asked is None:
            self.asked = 0
        elif action == "before":
            if self.asked != len(_QUESTIONS) or self.key is not None or self.low is not None:
                raise ValueError("incomplete exchange")
        elif action != "write" or uuid != self.tx or self.asked is None:
            raise ValueError(f"unexpected {action} on {uuid}")
        elif self.asked < len(_QUESTIONS):
            if data.hex() != _QUESTIONS[self.asked]:
                raise ValueError(f"expected question {self.asked}, got {data.hex()}")
            self.asked += 1
            self._answer(data.hex(), notify)
        elif any(_sum(data[i : i + 4]) != data[i : i + 5] for i in (0, 5)[: len(data) // 5]) and (
            data[0] != 0x5E or _sum(data[:-1]) != data
        ):
            raise ValueError(f"bad checksum {data.hex()}")
        elif data[0] == 0x5E:
            self._mattress(data, notify)
        elif data[:3] == b"\x6e\x01\x00" and len(data) == 5:
            self._press(data[3], now_ms)
        else:
            self._setting(data, notify)
        return b""

    def _answer(self, question: str, notify: Notify) -> None:
        air = bytes(v for pair in sorted(self.air.items()) for v in pair)
        for feature, asked, reply in (
            ("alarm", _QUESTIONS[1], bytes.fromhex("6e090100")),
            ("light", _QUESTIONS[2], bytes.fromhex("6e0e0003")),
            ("aroma", _QUESTIONS[3], bytes.fromhex("6e1a0001")),
            ("air", _QUESTIONS[4], bytes.fromhex("5e1a") + air + bytes.fromhex("0b01010000")),
        ):
            if feature in self.answers and question == asked:
                notify(self.rx, _sum(reply))

    def _press(self, code: int, now: int) -> None:
        if code == _END:
            self.key = None
        elif code not in self.held | self.taps:
            raise ValueError(f"key {code:02x} is not on this layout")
        elif self.key is not None and (
            self.key != code or code not in self.held or now - self.last not in (120, 127)
        ):
            raise ValueError(f"{now - self.last} ms after another press")
        else:
            self.key, self.last = code, now

    def _setting(self, data: bytes, notify: Notify) -> None:
        kind, a, b = data[1:4]
        if kind == 5 and b == 0 and "alarm" in self.answers and self.low is None:
            self.low = a
        elif kind == 6 and self.low is not None:
            minutes, self.low = a * 256 + self.low, None
            if minutes > 1440 or b != (self.wake_code if minutes else 0):
                raise ValueError("not an alarm of this capture")
            notify(self.rx, _sum(bytes((0x6E, 7, 1, 1 if minutes else 2))))
        elif kind == 0x0C and "light" in self.answers and len(data) == 10 and data[6] == 0x0D:
            pass
        elif kind == self.aroma and "aroma" in self.answers and 1 <= a <= (12 if kind == 0x1D else 60):
            self.aroma = 0x1B if kind == 0x1D else kind + 1
        else:
            raise ValueError(f"unexpected write {data.hex()}")

    def _mattress(self, data: bytes, notify: Notify) -> None:
        limits = {1: 3, 2: 3, 3: 4, 4: 3, 5: 4, 6: 2, 7: 3, 9: 3}
        if "air" not in self.answers or data[1] not in (1, 2):
            raise ValueError(f"no mattress for {data.hex()}")
        if len(data) == 10 and data[2] == 0x0B and data[3] in (1, 2) and data[4] in (1, 2, 3):
            notify(self.rx, _sum(data[:7]))
        elif len(data) == 5 and (data[3] <= limits.get(data[2], -1) or data[2:4] == b"\x0b\x10"):
            notify(self.rx, data)
        else:
            raise ValueError(f"unknown mattress frame {data.hex()}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "sync_clock"
            and not declared
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed has no clock to set."
        ):
            return "The app sends the bed no clock; its alarms count minutes"
        if (
            name == "memory_program_1"
            and not declared
            and 0x2B not in self.taps
            and error == "ServiceValidationError"
            and detail == "The bed no longer offers this option. Reload the bed, then try again."
        ):
            return "This layout has no memory key"
        return None


def _alarm(wake: str | None, *, enabled: bool, side: str | None = None) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled, "hour": 6, "minute": 45, "slot": 1, "slot_provided": False,
                "wake_action": wake if enabled and wake and not side else "none", "weekdays": [],
                "reference_time": "local_start", "record_identity": None,
                **({"mattress_side": side, "massage_intensity": 2} if side else {}),
            }
        },
    )


def build(route: Route) -> Recipe | None:
    name = str(route.entry_data.get("ble_device_name") or "")
    layout = (route.variant or name[:4]).removeprefix("model_").lower()
    # The bed picked by its name has the FEE9 service.
    service, tx, rx = _UART if route.variant else _FEE9
    if layout not in _ANSWERS or route.layout.get("services") != {service: [tx, rx]}:
        return None
    bed = Fafacasa(layout, tx, rx)
    extra: dict[str, Description] = {}
    if bed.wake is not None:
        extra |= {f"alarm:{n}": _alarm(bed.wake, enabled=on) for n, on in (("set", True), ("cancel", False))}
    if "air" in bed.answers:
        extra |= {
            f"mattress_alarm:{n}": _alarm(None, enabled=on, side="left")
            for n, on in (("set", True), ("cancel", False))
        }
    if "aroma" in bed.answers:
        extra["aroma"] = method("richmat_mh_aroma", 10, 5, 2)
    return Recipe(bed, extra=extra, renew=(1200, 800), lease_control="mh_24")
