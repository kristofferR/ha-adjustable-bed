"""Auto Pilot 2.0 build 9. A mattress with synthetic users and four valve readings."""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route

SERIAL = "aa40ed00-65c2-11e4-9de0-0002a5d5c51b"
CLOCK = "0ccd9540-86c0-11e4-9f08-0002a5d5c51b"
LEGACY = "96dcd8c0-5a8a-11e4-b07a-0002a5d5c51b"
STATUS = "83e26b60-5a8d-11e4-8a2e-0002a5d5c51b"
PIC = "00002a28-0000-1000-8000-00805f9b34fb"
BLE = "00002a26-0000-1000-8000-00805f9b34fb"
CAL = "194a8742-e757-480c-958a-7f749fd22946"
PROFILE = "0f62279c-cc98-4071-bb8d-1039741ce4c4"
PRESSURE = "b323ab4e-b8fd-4cea-a382-4b0d51b218c8"
BCG = "c84c3f2f-9d46-4294-9c5b-182044de97a9"
USER = {"weight": 70, "height": 175, "age": 36, "sex": "female"}
CALIBRATED = {
    "effective": [1] * 4,
    "baseline": [2] * 4,
    "current": [3] * 4,
    "effective_levels": [1] * 4,
    "baseline_levels": [2] * 4,
    "owned": True,
    "calibrated": True,
    "identified": True,
    "override": True,
}


class Diamond:
    def __init__(self, patch: int = 14) -> None:
        self.patch = patch
        self.pic = bytes([0, 1, patch])
        self.status = bytes.fromhex("0102030405060708090a0b0c0000000005033f00")
        self.subscribed: set[str] = set()
        self.levels = bytes([1, 2, 3, 4])

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe":
            self.subscribed.add(uuid)
            if uuid == STATUS:
                notify(uuid, self.status)
            if uuid == BCG:
                notify(
                    uuid,
                    bytes.fromhex(
                        "010100000002000000030000000400000005000000060000000100000008000000090000000a000000"
                    ),
                )
        if action == "read":
            return {PIC: self.pic, BLE: bytes([1, 2, 3])}[uuid]
        if action != "write":
            return b""
        if uuid == CLOCK and len(data) == 7 and data[0] == 15 and data[2] == sum(data[3:]) % 256:
            return b""
        if (
            uuid == SERIAL
            and data[:2] == bytes([255, len(data) - 4])
            and int.from_bytes(data[2:4], "little") == sum(data[4:])
        ):
            if data[4:7] in (b"\xa5\x01\x06", b"\xa5\x00\x04", b"\xa5\x01\x04") and len(data) == 25:
                return b""
            if uuid not in self.subscribed:
                if data[4:7] == b"\xa5\x01\x08" and data[12] in (1, 5):
                    return b""
                raise ValueError("Missing serial listener")
            if data[4:] == bytes.fromhex("080000000000010000000002"):
                notify(uuid, bytes.fromhex("ff0209000801"))
            elif data[4:] == bytes.fromhex("a501000000000002"):
                notify(uuid, bytes.fromhex("ff05a800a501000200"))
            elif data[4:7] == b"\xa5\x01\x08":
                side, kind = data[11:13]
                if kind in (1, 5):
                    return b""
                if kind == (7 if self.patch >= 14 else 4):
                    self.levels = data[17:21]
                elif kind != 6 or self.patch < 5:
                    raise ValueError("Invalid firmware branch")
                notify(uuid, bytes.fromhex("ff05a600a501000000"))
                notify(uuid, bytes([255, 5, 176 + side, 0, 165, 1, 5, side, 5]))
            else:
                raise ValueError("Unexpected serial operation")
        elif uuid not in self.subscribed:
            raise ValueError("Missing subscription")
        elif uuid == CAL and len(data) == 67 and data[:3] == b"\x00\x01\x00":
            notify(uuid, data[:5] + b"\x00")
        elif uuid == PROFILE and (len(data), data[0]) in ((10, 0), (11, 5)):
            notify(uuid, b"\x00")
        elif (
            uuid == LEGACY
            and len(data) == 28
            and sum(data[4:]) == int.from_bytes(data[2:4], "little")
        ):
            notify(uuid, bytes.fromhex("00e5000020301000"))
            notify(uuid, bytes.fromhex("0001"))
        elif uuid == PRESSURE and len(data) == 10:
            if data[0]:
                notify(
                    uuid,
                    data[1:2]
                    + bytes.fromhex("c409")
                    + self.levels
                    + bytes.fromhex("98081027000000000000000000"),
                )
        else:
            raise ValueError("Unknown mattress request")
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
    if route.bed_type != "auto_pilot_2":
        return None
    model = route.entry_data["product_type"]
    layout = route.entry_data["auto_pilot_layout"]
    side = {"shared": 0, "right": 1, "single": 2, "double": 2}[layout]
    key = ("left", "right", "both")[side]
    patch = route.receiver_options.get("patch", 14)
    extra = {}
    if model != "WTC-X2":
        person = {**USER, "chambers": list(range(7))} if model == "RZT-TP" else USER
        extra["setup"] = method("configure", side, {key: person}, rotate=False)
        if layout == "shared":
            extra["rotate"] = method(
                "configure",
                side,
                {"left": person, "right": {"weight": 80, "height": 180}},
                rotate=True,
            )
    if model in ("WTC-XABV", "WTC-X4B", "WTC-X3"):
        extra["accelerometers"] = method("calibrate_sensors")
    if model not in ("RZT-TP", "WTC-X6A"):
        extra["live"] = method("pressures", side)
        extra["end_stream"] = method("stop_pressures")
        if patch >= 5:
            extra["fine_tune"] = method("fine", side, -5, 5)
        for op in ("save", "discard", "restore"):
            extra[f"adjust:{op}"] = method("apply", side, "firm")
            extra[op] = method(
                "finalize", side, op, dict.fromkeys(("left", "right", "both"), CALIBRATED)
            )
        for step in ("prepare", "guided_levels", "guided_fine", "back", "lateral", "finish"):
            if step != "guided_fine" or patch >= 5:
                extra[step] = method("guided", side, step)
    return Recipe(Diamond(patch), extra=extra, blocked_hold=True)
