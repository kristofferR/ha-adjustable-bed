"""Independent AI MATTRESS 3.6.4 receiver. State changes and timing are synthetic."""

from __future__ import annotations

from scripts.wire_calls import Description, climate, method, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route
from .stareep import _merge, _mi_items, _mi_report

WRITE = "8653000c-43e6-47b7-9cb0-5fc21d4ae340"
NOTIFY = "8653000b-43e6-47b7-9cb0-5fc21d4ae340"
SLOTS = bytes.fromhex("00071e7f0008000000090000")
PLAN = bytes.fromhex("161e07000220031f0321017f0000") + bytes([255]) * 28
MODELS = {
    "D21": "ci",
    "D22": "cei",
    "D23": "cfi",
    "D24": "cefi",
    "D25": "i",
    "D26": "ei",
    "D27": "fi",
    "D28": "efi",
    "D31": "cj",
    "D32": "cej",
    "D33": "cfj",
    "D34": "cefj",
    "D35": "j",
    "D36": "ej",
    "D37": "fj",
    "D38": "efj",
    "H121": "d",
    "H121B": "d",
    "H122": "d",
    "H122B": "d",
    "H123": "de",
    "H123B": "de",
    "H124": "df",
    "H124B": "df",
    "H125": "def",
    "H125B": "def",
    "H126": "defg",
    "H126B": "defg",
    "H127": "deg",
    "H128": "d",
    "L22": "7",
    "M31S": "cd",
    "M32S": "cd",
    "M33S": "cde",
    "M34S": "cdf",
    "M35S": "cdef",
    "M36S": "cdefg",
    "M37S": "cdeg",
    "M38S": "cdg",
    "M39S": "cdfg",
    "M61": "dh",
    "M61S": "cdh",
    "M62": "dh",
    "M62BS": "cdh",
    "M62S": "cdh",
    "M63": "deh",
    "M63S": "cdeh",
    "M64": "deh",
    "M64S": "cdfh",
    "M65": "dfh",
    "M65BS": "cdefh",
    "M65S": "cdefh",
    "M66": "defh",
    "M66S": "cdefgh",
    "M67": "degh",
    "M67S": "cdegh",
    "M68": "dgh",
    "M68S": "cdgh",
    "M69S": "cdfgh",
    "MM": "8",
    "NEX": "8",
    "S8": "def",
    "T21": "f",
    "Z121": "d",
    "Z122": "d",
    "Z123": "de",
    "Z124": "d",
    "Z125": "def",
    "Z126": "defg",
    "Z127": "deg",
    "Z128": "d",
    "sofa": "9",
}


def names(model: str) -> tuple[str, str]:
    name = {"sofa": "sofa_123", "NEX": "NEX_123", "MM": "MM_IB_1", "S8": "KUKA S8"}.get(
        model, model + "-123"
    )
    return name, "D " + model if model.startswith("M3") else name


class Mattress:
    def __init__(self, route: Route):
        self.model = route.receiver_options["model"]
        self.flags = MODELS[self.model]
        self.count = route.receiver_options["motors"]
        self.volume = route.receiver_options["volume"]
        self.sides = 1 if "c" in self.flags else 2
        self.alarms = not set("78ij").intersection(self.flags)
        self.subscribed = False
        self.ready = False
        self.presets = bytes((3, 5))
        self.levels = bytes((1, 2, 3, 4))
        self.pressure = [15 + 5 * i for i in range(12)]
        self.slots = [SLOTS, SLOTS]
        self.preferences = {0x75: bytes.fromhex("0001"), 0x58: bytes.fromhex("161e07001700081e")}
        self.heat = {tile: bytes.fromhex("00160007007f2120003c") for tile in (16, 32, 1, 2)}
        self.pad = bytearray.fromhex("0101191a1b1c010201000100")
        self.plans = [PLAN, PLAN]
        self.gears = bytes.fromhex("00000000000000000000050000") * 2
        self.lock = 0

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.flags == "8" and error == "ServiceValidationError":
            if name == "select:mattress_anti_mite=two_hours" and "no longer offers" in detail:
                return "Changing a running four-hour cycle requires stopping it first."
            if (
                name in {f"climate:sensai_{s}_pad={n}" for s in ("left", "right") for n in (16, 40)}
                and "Turn on this side" in detail
            ):
                return "Previous probe turned off the pad. The enabled sequence sets both targets."
        return None

    def status(self) -> bytes:
        return b"\x55" + self.presets + bytes(4) + self.levels

    def volumes(self) -> bytes:
        return bytes([self.volume]) + b"".join(n.to_bytes(2, "big") for n in self.pressure).ljust(
            40 if self.volume == 139 else 24, b"\xff"
        )

    def settings(self) -> list[bytes]:
        rows = [bytes([op]) + data for op, data in self.preferences.items()]
        if self.alarms:
            rows.extend(bytes([106 + i]) + self.slots[i] for i in range(self.sides))
        if "e" in self.flags:
            rows.extend(
                [
                    bytes((129, 0, 0, self.count >= 3, self.count == 4)),
                    bytes((141, self.lock)),
                    self.status(),
                    bytes.fromhex("8005003c050078"),
                ]
            )
        if "d" in self.flags or self.model == "L22":
            rows.extend(
                [self.volumes(), bytes([99 if self.volume == 98 else 140]) + bytes(range(60))]
            )
            if self.model != "L22":
                rows.extend(
                    [bytes.fromhex(v) for v in ("68010000", "69000201", "6c01003c000000", "880102")]
                )
            if "g" in self.flags:
                rows.append(bytes.fromhex("7242120000410e0000"))
        if "f" in self.flags:
            rows.extend(bytes([102, t]) + data for t, data in self.heat.items())
            rows.append(bytes.fromhex("6f0001000001"))
        if "i" in self.flags or "j" in self.flags:
            rows.append(b"\x7e" + self.gears)
        if self.flags == "9":
            rows.extend(bytes.fromhex(v) for v in ("f100", "f265ffff", "f30204", "f404ff"))
        if self.flags == "8":
            rows.extend(
                [
                    bytes.fromhex(v)
                    for v in (
                        "ef0100",
                        "930100",
                        "e91701",
                        "ec010a00",
                        "ed003c0000",
                        "f40101",
                        "7200000000410d",
                    )
                ]
            )
            rows.extend(
                [
                    b"\xe7" + self.pad,
                    b"\xe8" + bytes(20),
                    b"\xf2" + self.plans[0],
                    b"\xf3" + self.plans[1],
                ]
            )
        return rows

    def replies(self, item: bytes) -> list[bytes]:
        op, d = item[0], item[1:]
        ack = bytes((91, 1, op))
        if item == b"\x34\x00":
            self.ready = True
            return self.settings()
        if not self.ready:
            raise ValueError("Command before startup")
        if item == b"\x35\0":
            return [b"\x14V1.0.49-200", b"\x15BT1"]
        if op in (0xB3, 0xEE, 0x12, 0x67, 0x74, 0x6D):
            return [ack]
        if op in self.preferences:
            self.preferences[op] = _merge(self.preferences[op], d)
            return [ack, bytes([op]) + self.preferences[op]]
        if op in (106, 107) and self.alarms and op - 106 < self.sides:
            self.slots[op - 106] = d
            return [ack, item]
        if "e" in self.flags:
            if op == 141:
                self.lock = d[0]
                return [ack, item]
            if op == 146:
                if d != bytes(4):
                    raise ValueError("Unexpected AI MATTRESS motor jog")
                return [ack]
            if op in (24, 83, 128):
                if self.lock:
                    raise ValueError("Motion under lock")
                if op == 24:
                    if self.count != 4 and d[3] != 255:
                        raise ValueError("No independent right foot")
                    self.levels = _merge(self.levels, d)
                if op == 83:
                    self.presets = _merge(self.presets, d)
                    for i, v in enumerate(d):
                        if v != 255:
                            levels = bytearray(self.levels)
                            levels[2 * i] = 0 if v == 6 else v
                            levels[3 if i and self.count == 4 else 1] = 0 if v == 6 else 4
                            self.levels = bytes(levels)
                return [ack, self.status()]
        if op == 102 and "f" in self.flags:
            self.heat[d[0]] = _merge(self.heat[d[0]], d[1:])
            return [ack, bytes((op, d[0])) + self.heat[d[0]]]
        if op == 126 and set("ij").intersection(self.flags):
            self.gears = _merge(self.gears, d)
            return [ack, b"\x7e" + self.gears]
        if op in (104, 105) and "d" in self.flags:
            return [ack]
        if op == self.volume and ("d" in self.flags or self.model == "L22"):
            mask = int.from_bytes(d[40:44], "big")
            for i in range(12):
                value = int.from_bytes(d[2 * i : 2 * i + 2], "big")
                if mask & (1 << i):
                    value = int.from_bytes(d[44:], "big")
                if value != 65535:
                    self.pressure[i] = value
            return [ack, self.volumes()]
        if self.flags == "9" and 241 <= op <= 245:
            return [ack, item]
        if self.flags == "8":
            if op in (242, 243):
                self.plans[op - 242] = d
                return [item]
            if op == 224:
                self.pad[:2] = _merge(self.pad[:2], d)
            elif op in (225, 226):
                self.pad[3 + 2 * d[0] if op == 225 else 6 + d[0]] = d[1]
            elif op in (147, 227, 235, 236, 240, 241, 244):
                return [ack, item]
            else:
                raise ValueError("Unknown pad control")
            return [b"\xe7" + self.pad]
        raise ValueError(f"Unexpected {op:02x} for {self.model}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == NOTIFY:
            self.subscribed = True
        elif action == "disconnect":
            self.subscribed = self.ready = False
        elif action == "write" and uuid == WRITE and self.subscribed:
            for item in _mi_items(data):
                for reply in self.replies(item):
                    packet = _mi_report(reply)
                    for offset in range(0, len(packet), 20):
                        notify(NOTIFY, packet[offset : offset + 20])
        elif action != "before":
            raise ValueError("Wrong receiver or subscription")
        return b""


def build(route: Route) -> Recipe:
    bed = Mattress(route)
    extra: dict[str, Description] = {}
    t1, t2 = {"local_time": [22, 30]}, {"local_time": [7, 0]}
    for side in ("left", "right")[: bed.sides]:
        if bed.model != "MM":
            extra[f"sleep:{side}"] = method("sleep_window", side, t1, t2)
        if bed.alarms:
            extra[f"alarm:{side}"] = method(
                "configure_alarm",
                {
                    "alarm": {
                        "enabled": True,
                        "hour": 8,
                        "minute": 0,
                        "weekdays": [1, 2, 3, 4, 5],
                        "slot": 2,
                        "mattress_side": side,
                        "reference_time": "local_start",
                        "record_identity": None,
                    }
                },
            )
    if "d" in bed.flags:
        extra["zones"] = method("firmness", ["left_shoulder", "left_waist"], 50)
        extra["pressure"] = method(
            "set_pressure", {"left_shoulder": 32, "left_waist": 33}, saved=True
        )
    if "e" in bed.flags:
        extra["targets"] = method("saved_motor", "left", 10, 6)
    if "f" in bed.flags:
        extra["heat"] = method("saved_heat", {"left_1": 33, "left_2": 34})
        extra["schedule"] = method("schedule", 16, True, {"local_time": [22, 0]}, t2, 62, 33, 32)
    move = method("sync_clock")
    if "e" in bed.flags:
        move = set_value("number", "sensai_left_head", 10)
    elif bed.flags == "8":
        move = set_value("select", "mattress_fan", "quiet")
        extra["short_cycle"] = steps(method("anti_mite", "two_hours"), method("anti_mite", "off"))
        if bed.model == "NEX":
            extra["right_enabled"] = steps(
                climate("sensai_right_pad", power=True),
                climate("sensai_right_pad", temperature=16),
                climate("sensai_right_pad", temperature=40),
            )
        extra["reserve"] = method("reserve", t1, True, True)
        extra["curve"] = method("upload_curve", "left", 2, [22, 25.3, 24])
        extra["toggle"] = method("edit_plan", "left", 1, "toggle")
        extra["delete"] = method("edit_plan", "left", 1, "delete")
        extra["enabled"] = steps(
            climate("sensai_left_pad", power=True),
            climate("sensai_left_pad", temperature=16),
            climate("sensai_left_pad", temperature=40),
        )
    elif bed.flags == "9":
        move = set_value("number", "mattress_electric", 5)
    elif bed.flags == "7":
        move = set_value("number", "mattress_left_firmness", 50)
    return Recipe(
        bed,
        connect=("async_on_connect",),
        finite=FiniteProbe(move, 19 if bed.model == "T21" else 5, 3, cancel_only=True),
        extra=extra,
    )
