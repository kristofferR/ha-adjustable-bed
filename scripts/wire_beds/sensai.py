"""Synthetic TSC SensAI Mattress 1.9 (21) GATT peer.

The independent MI wire model already implements the same length, encryption
and trailer operations. The records, fragment boundaries, catalog and gates
here come from SensAI. Reply timing, levels and preset destinations are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import Description, climate, method, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route
from .stareep import _merge, _mi_items, _mi_report

WRITE = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
NOTIFY = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
SLOTS = bytes.fromhex("00061e1f010800600007057f")
# One row per catalog token: app arrays a..h. A fresh unmatched page starts on air.
MODELS = {
    "D21": "ag",
    "D22": "acg",
    "D23": "adg",
    "D24": "acdg",
    "D25": "g",
    "D26": "cg",
    "D27": "dg",
    "D28": "cdg",
    "D31": "ah",
    "D32": "ach",
    "D33": "adh",
    "D34": "acdh",
    "D35": "h",
    "D36": "ch",
    "D37": "dh",
    "D38": "cdh",
    "H121": "b",
    "H122": "b",
    "H123": "bc",
    "H123B": "bc",
    "H124": "b",
    "H125": "bcd",
    "H126": "bcde",
    "H127": "bce",
    "H127B": "c",
    "H128": "b",
    "M31S": "ab",
    "M32S": "ab",
    "M33S": "abc",
    "M34S": "abd",
    "M35S": "abcd",
    "M36S": "abcde",
    "M37S": "abce",
    "M38S": "abe",
    "M39S": "abde",
    "M61": "bf",
    "M61S": "abf",
    "M62": "bf",
    "M62S": "abf",
    "M63": "bcf",
    "M63S": "abc",
    "M64": "bcf",
    "M64S": "abd",
    "M65": "bdf",
    "M65S": "abcd",
    "M66": "bcdf",
    "M66S": "abcde",
    "M67S": "abce",
    "M68S": "abe",
    "M69S": "abdef",
    "MM": "",
    "other": "",
}


class Mattress:
    def __init__(self, route: Route) -> None:
        name = route.entry_data["ble_device_name"]
        self.pad = name.split("_")[0] == "MM"
        self.model = "MM" if self.pad else name.split("-")[0]
        self.flags = MODELS.get(self.model, "")
        self.sides = 1 if "a" in self.flags else 2
        self.knead = bool(set("gh") & set(self.flags))
        self.air = "b" in self.flags or not (self.flags or self.pad)
        self.alarm = not self.pad and not self.knead
        self.volume = route.receiver_options["volume"]
        self.motors = route.receiver_options["motors"]
        self.subscribed = False
        self.read_due = False
        self.ready = False
        self.levels = bytes((8, 9, 10, 11))
        self.presets = bytes((3, 5))
        self.slots = [SLOTS, SLOTS]
        self.gears = bytes.fromhex("00000000000000000000010000") * 2
        self.pad_state = bytearray.fromhex("0101191a1b1c010201000100")
        self.pad_timer = bytearray(20)
        self.intensity = b"\0\x01"
        self.sleep = bytes.fromhex("071e160f08001600")
        self.pressure = [25 + i * 5 for i in range(12)]
        self.warmth = dict.fromkeys((16, 32, 1, 2), bytes((30, 0, 0)))
        self.modes = [bytes(3), bytes(3)]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.pad
            and name
            in {f"climate:sensai_{side}_pad={n}" for side in ("left", "right") for n in (16, 45)}
            and error == "ServiceValidationError"
            and "Turn on this side" in detail
        ):
            return "The preceding power-off disables adjustment. The enabled sequence exercises both endpoints."
        return None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == NOTIFY:
            self.subscribed = True
        elif action == "disconnect":
            self.subscribed = self.read_due = self.ready = False
        elif action == "read" and uuid == WRITE and self.read_due:
            self.read_due = False
        elif action == "write" and uuid == WRITE and self.subscribed and not self.read_due:
            (item,) = _mi_items(data)
            self.read_due = True
            for group in self.replies(item):
                frame = _mi_report(*group)
                for offset in range(0, len(frame), 20):
                    notify(NOTIFY, frame[offset : offset + 20])
        elif action != "before":
            raise ValueError("Unexpected SensAI operation or missing post-write read")
        return b""

    def motor_status(self) -> bytes:
        return b"\x55" + self.presets + bytes(4) + self.levels + bytes(4)

    def volumes(self) -> bytes:
        words = b"".join(n.to_bytes(2, "big") for n in self.pressure)
        return bytes([self.volume]) + words.ljust(40 if self.volume == 139 else 24, b"\xff")

    def settings(self) -> list[list[bytes]]:
        groups = [[b"\x75" + self.intensity, b"\x58" + self.sleep]]
        if self.alarm:
            groups.append([bytes([106 + i]) + self.slots[i] for i in range(self.sides)])
        if "c" in self.flags:
            groups.append(
                [
                    bytes((129, 0, 0, self.motors >= 3, self.motors == 4)),
                    self.motor_status(),
                    b"\x8d\0",
                ]
            )
        if self.air:
            groups.append([self.volumes(), b"\x68" + self.modes[0], b"\x69" + self.modes[1]])
            if "e" in self.flags:
                groups.append([bytes.fromhex("7242120000410e0000")])
            groups.append(
                [
                    bytes([99 if self.volume == 98 else 140])
                    + bytes(range(60 if self.volume == 98 else 100))
                ]
            )
        if "d" in self.flags:
            groups.append(
                [
                    bytes.fromhex("6f0001000001"),
                    *(
                        bytes((102, zone)) + bytes(7) + setting
                        for zone, setting in self.warmth.items()
                    ),
                ]
            )
        if self.knead:
            groups.append([b"\x7e" + self.gears])
        if self.pad:
            groups.append([b"\xe7" + self.pad_state, b"\xe8" + self.pad_timer])
        return groups

    def replies(self, item: bytes) -> list[list[bytes]]:
        op, data = item[0], item[1:]
        ack = bytes((91, 0, op, 0))
        if item == b"\x34\0":
            self.ready = True
            return self.settings()
        if not self.ready:
            raise ValueError("Control before settings")
        if item == b"\x35\0":
            return [[b"\x141.9", b"\x15BT1"]]
        if (
            op == 18
            and len(data) == 4
            or item == b"\x67\xaa"
            or op == 116
            and len(data) == 2
            and data[0] in (1, 2, 170)
            and 1 <= data[1] <= 4
        ):
            return []
        if op == 117:
            self.intensity = _merge(self.intensity, data)
            return [[ack, b"\x75" + self.intensity]]
        if op == 88:
            self.sleep = _merge(self.sleep, data)
            return [[ack]]
        if op in (106, 107) and self.alarm and op - 106 < self.sides and len(data) == 12:
            self.slots[op - 106] = data
            return [[ack, item]]
        if "c" in self.flags:
            if op == 141:
                return [[item]]
            if op == 146:
                if data != bytes(4):
                    raise ValueError("Unexpected SensAI motor jog")
                return [[ack]]
            if op in (24, 83):
                if op == 24:
                    if data[-1] != 255 or max(n for n in data if n != 255) > 20:
                        raise ValueError("Unexpected motor slot or level")
                    self.levels = _merge(self.levels, data)
                else:
                    self.presets = _merge(self.presets, data)
                    levels = bytearray(self.levels)
                    for i, mode in enumerate(data):
                        if mode != 255:
                            levels[i * 2] = 0 if mode == 6 else mode
                            levels[3 if i and self.motors == 4 else 1] = 0 if mode == 6 else 4
                    self.levels = bytes(levels)
                return [[ack, self.motor_status()]]
        if op in (104, 105) and self.air:
            index = op - 104
            self.modes[index] = _merge(self.modes[index], data)
            return [[ack, bytes([op]) + self.modes[index]]]
        if op == self.volume and self.air:
            if op == 98:
                for index in range(12):
                    value = int.from_bytes(data[2 * index : 2 * index + 2], "big")
                    if value != 65535:
                        # Six-zone writes and reports use different word orders on each side.
                        word = index
                        if (self.sides == 1) == ("f" in self.flags):
                            side, slot = divmod(index, 6)
                            word = side * 6 + (0, 1, 4, 5, 2, 3)[slot]
                        self.pressure[word] = value
            else:
                mask = int.from_bytes(data[40:44], "big")
                for index in range(12):
                    if mask & (1 << index):
                        self.pressure[index] = int.from_bytes(data[44:], "big")
            return [[ack, self.volumes()]]
        if op == 102 and "d" in self.flags:
            self.warmth[data[0]] = data[8:]
            return [[ack, item]]
        if op == 126 and self.knead:
            self.gears = _merge(self.gears, data)
            return [[ack, b"\x7e" + self.gears]]
        if self.pad and op in (224, 225, 226, 227, 229):
            i = int(data[0] == 255) if op in (224, 229) else data[0]
            if op != 224 and not self.pad_state[i]:
                raise ValueError("Disabled pad adjustment")
            if op == 227:
                self.pad_timer[8 + i * 10 : 10 + i * 10] = data[-2:]
            else:
                pos = {224: i, 225: 3 + 2 * i, 226: 6 + i, 229: 10 + i}[op]
                self.pad_state[pos] = data[i] if op in (224, 229) else data[1]
            return [[b"\xe7" + self.pad_state, b"\xe8" + self.pad_timer]]
        raise ValueError(f"Unexpected command {item.hex()} for {self.model}")


def build(route: Route) -> Recipe:
    bed = Mattress(route)
    extra: dict[str, Description] = {}
    for side in ("left", "right")[: bed.sides]:
        extra[f"sleep:{side}"] = method(
            "sleep_window", side, {"local_time": [22, 15]}, {"local_time": [7, 30]}
        )
        if bed.alarm:
            for slot in (1, 2, 3):
                extra[f"alarm:{side}:{slot}"] = method(
                    "configure_alarm",
                    {
                        "alarm": {
                            "enabled": True,
                            "hour": 21,
                            "minute": 45,
                            "weekdays": [0, 6],
                            "slot": slot,
                            "mattress_side": side,
                            "reference_time": "local_start",
                            "record_identity": None,
                        }
                    },
                )
        if bed.pad:
            key = f"sensai_{side}_pad"
            extra[f"enabled:{side}"] = steps(
                climate(key, power=True), climate(key, temperature=16), climate(key, temperature=45)
            )
    if bed.air:
        extra["zones"] = method(
            "firmness", ["left_waist", "right_hip" if bed.sides == 2 else "left_hip"], 55
        )
    move = (
        set_value("number", "sensai_left_head", 10)
        if "c" in bed.flags
        else set_value("select", "sensai_left_intensity", "soft")
    )
    return Recipe(
        bed,
        connect=("async_on_connect",),
        finite=FiniteProbe(move, 5, 3, cancel_only=True),
        extra=extra,
    )
