"""Simulated Best Mattress Power Base 2.0.1 receivers from the app's BLE tables."""

from __future__ import annotations

from scripts.wire_calls import Description, method, set_value, steps, timed_move

from . import Notify, Recipe, Route, gatt_properties

_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_NR = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITES = {
    _W1: "d44bc439-abfd-45a2-b575-925416129600",
    _NR: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
}
_MOTION = {
    "BFRM": "292a",
    "UTRM": "292a",
    "V0RM": "41423f40",
    "VSRM": "3f40",
    "VORM": "41423f40",
    "MQRN": "3f40",
    "MTRN": "3f40",
    "HMRN": "3f404142",
    "D1RN": "3f404142",
    "QLRN_split_head": "3f404142",
    "KWRM": "292a",
    "RERN": "4142",
    "NYRN": "3f404142",
    "J3RN": "3f40717243447a7b",
    "JZRN": "3f40",
    "CFRM": "3f4041427172",
    "JARN": "",
}
_KEYS = {
    "BFRM": "314566466958645965",
    "UTRM": "31456646692e2b2f2c3c4c4e485f6361",
    "V0RM": "314566586459653c4c4e485f636162",
    "VSRM": "314566466958642e2b3c4c4e485e5f6361",
    "VORM": "314566466958642e2b2f2c3c4c4e485f",
    "MQRN": "3145664669586459652e2b3c4c4e485e5f636186",
    "MTRN": "314566466958642e2b3c4c4e485e5f6361d886",
    "HMRN": "314566466958642e2b3c4c4e485e5f6361",
    "D1RN": "3145664669586459652e2b2f2c4c4e485e5f6361d8d6c4d2d3d4d5d7",
    "QLRN_split_head": "314566466958642e2b3cbc4c4e485e5f6361",
    "KWRM": "314566586459652e2b2f2c3c485e5f6361",
    "RERN": "312e2b2f2c302d3c4c4e485f6361",
    "NYRN": "3145583c4c4e485e5f6361",
    "J3RN": "314566466958642e2b4c4e485e5f6361d8d6d2d3d4d5d7",
    "JZRN": "3145664669586459652e2b2f2c302d86504c4e485e5f6361d8d6d2d3d4d5d7",
    "CFRM": "313c84466945662e2b4c4e485e5f6361",
    "JARN": "313c4566466986f2f36b6a765f63614c4e485e",
}
_ALARMS = {
    "VSRM": bytes.fromhex("4546582e"),
    "MQRN": bytes.fromhex("584546592e"),
    "MTRN": bytes.fromhex("4645582e"),
    "HMRN": bytes.fromhex("4546582e"),
    "D1RN": bytes.fromhex("464558592e2f"),
    "QLRN_split_head": bytes.fromhex("462e4558"),
    "JZRN": bytes.fromhex("464558592e2f30"),
    "CFRM": bytes.fromhex("46452e"),
    "JARN": bytes.fromhex("4546f26b"),
}
_REPEAT = {"MQRN", "MTRN", "QLRN_split_head", "JZRN"}
_EXTENDED = {"HMRN": {0: (0,), 1: (0, 1), 2: (1,), 5: (1,), 6: (1,), 7: (0, 1), 8: (0, 1)}}
_PROBES = tuple(
    map(
        bytes.fromhex,
        (
            "6e08010077",
            "6e0a000078",
            "6e1a000088",
            "5e1a000078",
            "6e01000170",
            "6e2100008f",
            "6e22000090",
            "6e9ac000c8",
            "6e9a000008",
        ),
    )
)
_VERSION_PROBES = tuple(
    map(
        bytes.fromhex,
        (
            "6e9a100018",
            "6e9a300139",
            "6e9a30023a",
            "6e9a30033b",
            "6e9a30043c",
            "6e9aa000a8",
            "6e9ab000b8",
        ),
    )
)


def _checked(body: bytes) -> bytes:
    return body + bytes((sum(body) & 255,))


class BestMattress:
    def __init__(self, model: str, writer: str, notifier: str, single: bool, version: int, strip: bool) -> None:
        self.model = model
        self.writer = writer
        self.notifier = notifier
        self.single = single
        self.version = version
        self.strip = strip or model in {"J3RN", "JZRN"}
        self.probes: list[bytes] = []
        self.angle = [20, 12, 7, 5]
        self.motion: int | None = None
        self.minutes: int | None = None
        self.playing = True

    def _start(self) -> None:
        probes = list(_PROBES)
        if self.single:
            probes = [bytes((probe[3],)) for probe in probes]
        self.probes = [
            b"\x00" if self.single else bytes.fromhex("6e02010071"),
            *probes,
        ]

    def _angle(self, axis: int, status: int, notify: Notify) -> None:
        notify(
            self.notifier,
            _checked(bytes((0x6E, 0x90, 0x30 | axis << 2 | status, self.angle[axis]))),
        )

    def _travel(self, key: int, notify: Notify) -> None:
        offset = key - 0x24
        if key in (0x29, 0x2A):
            offset = key - 0x29
        elif key in (0x3F, 0x40):
            offset = key - 0x3F + (6 if self.model in ("MQRN", "MTRN") else 4)
        elif key in (0x41, 0x42):
            offset = key - 0x41 + 6
        axis, direction = divmod(offset, 2)
        if not 0 <= axis < len(self.angle):
            return
        self.motion = axis
        self.angle[axis] = max(0, min(40, self.angle[axis] + (-1 if direction else 1)))
        self._angle(axis, 2 if direction else 1, notify)

    def _key(self, key: int, notify: Notify) -> None:
        if key in bytes.fromhex("24252627" + _MOTION[self.model]):
            self._travel(key, notify)
        elif key == 0x6E:
            if self.motion is not None:
                self._angle(self.motion, 0, notify)
                self.motion = None
        elif self.model == "D1RN" and key == 0xD7:
            self.playing = not self.playing
            notify(self.notifier, _checked(bytes((0x6E, 0x90, 0xB1, int(self.playing)))))
        elif key not in bytes.fromhex(_KEYS[self.model]) and not (self.strip and key == 0x75):
            raise ValueError(f"Unrecognized Best Mattress key {key:02x}")

    def _write(self, data: bytes, notify: Notify) -> None:
        if (self.model == "HMRN" and data == bytes.fromhex("6e20090d01000000a5")
            and self.probes):
            notify(self.notifier, bytes.fromhex("6e20090d01020001a8"))
            notify(self.notifier, bytes.fromhex("6e20090d08020001af"))
            notify(self.notifier, bytes.fromhex("6e20160d0702010101161e0700890102191a1b1c00ee"))
            return
        if data.startswith((b"\x6e\x20\x0c\x08\x02", b"\x6e\x20\x0d\x08\x03")):
            if self.model not in _ALARMS or len(data) != data[2] or _checked(data[:-1]) != data:
                raise ValueError("Unexpected clock synchronization")
            return
        if self.probes and self.probes[0] == data:
            self.probes.pop(0)
            version = b"\x00" if self.single else _PROBES[-1]
            if data == version and not self.probes:
                notify(self.notifier, _checked(bytes((0x6E, 0x90, 0, self.version))))
                if self.model == "D1RN":
                    notify(self.notifier, bytes.fromhex("6e90b101b0"))
            elif data == (b"\x00" if self.single else _PROBES[0]) and len(self.probes) == 8:
                notify(self.notifier, bytes.fromhex("6e09010078"))
            elif self.strip and data == _PROBES[1]:
                notify(self.notifier, bytes.fromhex("6e0e00037f"))
            elif self.model == "CFRM" and data == _PROBES[5]:
                notify(self.notifier, bytes.fromhex("6e2100008f"))
            return
        if self.version == 1 and not self.single and data in _VERSION_PROBES:
            if data[2] == 0x30:
                self._angle(data[3] - 1, 0, notify)
            elif data == bytes.fromhex("6e9aa000a8") and self.model == "KWRM":
                notify(self.notifier, bytes.fromhex("6e90502977"))
            return
        if len(data) >= 7 and data[:2] == b"\x6e\x20":
            if len(data) != data[2] or _checked(data[:-1]) != data:
                raise ValueError("Invalid Best Mattress extended record")
            group, sub, flag = data[3:6]
            if group == 13 and flag in _EXTENDED.get(self.model, {}).get(sub, ()):
                return
            if group == 4 and self.model == "J3RN" and sub in (1, 2, 4, 5, 6) and flag == 1:
                return
            if group == 6 and self.model == "CFRM":
                if data == bytes.fromhex("6e2008060000009c"):
                    notify(self.notifier, bytes.fromhex("6e20090601020001a1"))
                    return
                if sub == 1 and flag == 1 and data[6:-1] in (b"\x00\x00", b"\x00\x01"):
                    return
            if group == 5 and self.model in _REPEAT:
                if sub == 1 and flag == 1 and len(data) == 13 and data[10] in _ALARMS[self.model]:
                    reply = data[:5] + b"\x02" + data[6:-1]
                    notify(self.notifier, _checked(reply))
                    return
                if data[3:6] in (b"\x05\x01\x00", b"\x05\x02\x01") and len(data) == 8:
                    return
            raise ValueError(f"Unexpected Best Mattress extended operation {data.hex()}")
        if self.model == "KWRM" and self.version == 1 and len(data) == 5 and data[1] == 0x88:
            if _checked(data[:-1]) == data and data[2] in (0x30, 0x34, 0x50):
                return
        if self.strip and self.model != "J3RN":
            if (len(data) == 10 and data[:3] == b"\x6e\x0c\xff"
                and data[5:7] == b"\x6e\x0d"
                and _checked(data[:4]) == data[:5] and _checked(data[5:9]) == data[5:]):
                return
            if len(data) == 5 and data[:2] == b"\x6e\x0b" and _checked(data[:-1]) == data:
                return
        if self.single and len(data) == 1:
            self._key(data[0], notify)
            return
        if len(data) != 5 or data[0] != 0x6E or _checked(data[:-1]) != data:
            raise ValueError("Unexpected Best Mattress frame")
        if data[1] == 0x01 and not self.single:
            self._key(data[3], notify)
        elif self.model == "CFRM" and data[1:4] in (b"\x13\x00\x00", b"\x13\x00\x45", b"\x13\x00\x46"):
            return
        elif data[1] == 0x05 and data[3] == 0 and self.model in _ALARMS:
            self.minutes = data[2]
        elif data[1] == 0x06 and self.minutes is not None:
            minutes, self.minutes = self.minutes + (data[2] << 8), None
            if minutes and data[3] not in _ALARMS[self.model]:
                raise ValueError("Unavailable wake action")
            notify(self.notifier, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        else:
            raise ValueError(f"Unexpected Best Mattress operation {data.hex()}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.notifier:
            self._start()
        elif action == "subscribe" and uuid != self.notifier:
            raise ValueError("Subscribed to the wrong Best Mattress characteristic")
        elif action == "write":
            if uuid != self.writer:
                raise ValueError("Best Mattress command sent to the wrong characteristic")
            self._write(data, notify)
        elif action == "disconnect":
            self.probes.clear()
            self.motion = self.minutes = None
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.model != "J3RN" and not declared
            and name in {"lights_on", "lights_off", "light_color"}
            and (error, detail) == (
                "ServiceValidationError",
                "This control is unavailable for the selected Best Mattress model or receiver version.",
            )
        ):
            return "The selected receiver has no admitted Groove Strip route."
        return None


def build(route: Route) -> Recipe | None:
    if route.variant not in _MOTION:
        return None
    framing = None
    writer = notifier = None
    for service, chars in route.layout["services"].items():
        if service not in _WRITES:
            continue
        framing = service
        for char in chars:
            props = gatt_properties(route.layout, char)
            if writer is None and char == _WRITES[service] and "write" in props:
                writer = route.notification_target(service, char)
            if notifier is None and "notify" in props:
                notifier = route.notification_target(service, char)
    if writer is None or notifier is None:
        return None
    version = int(route.receiver_options.get("version", 0))
    extra: dict[str, Description] = {}
    if route.variant in _ALARMS:
        for enabled in (True, False):
            extra[f"alarm:{'enable' if enabled else 'disable'}"] = method(
                "configure_alarm",
                {
                    "alarm": {
                        "enabled": enabled,
                        "time_provided": enabled,
                        "hour": 7,
                        "minute": 30,
                        "slot": 3 if route.variant in _REPEAT else 1,
                        "confirm_slot_overwrite": route.variant in _REPEAT,
                        "wake_action": ("zero_g" if route.variant in ("CFRM", "JARN") else "tv")
                        if enabled else "none",
                        "weekdays": [],
                        "reference_time": "local_start",
                        "record_identity": None,
                    },
                },
            )
    if route.variant in ("D1RN", "J3RN", "JZRN"):
        for action in ("previous", "next"):
            extra[f"speaker {action}"] = {
                "entity": "media_player", "key": "best_mattress_speaker", "action": action,
            }
    if route.variant == "D1RN":
        extra["speaker playback"] = steps(*(
            {"entity": "media_player", "key": "best_mattress_speaker", "action": action}
            for action in ("pause", "pause", "play")
        ))
    if route.variant == "KWRM":
        extra["set head angle"] = method("set_motor_position", "back", 35)
        extra["set foot angle"] = method("set_motor_position", "legs", 31)
    if route.variant == "QLRN_split_head":
        extra["move right side"] = steps(
            set_value("select", "best_mattress_side", "1"),
            method("move_back_up"),
        )
    if route.variant == "HMRN":
        extra["after-sales movement"] = method("after_sales", "head_up")
    if route.variant == "BFRM":
        extra["minimum timed move"] = timed_move("back", True, 100)
    if route.variant in ("NYRN", "RERN"):
        for name in (("flat", "zero_g", "tv") if route.variant == "NYRN" else ("flat", "memory_3")):
            extra[f"held {name}"] = method("hold_control", name, 250)
    return Recipe(
        BestMattress(route.variant, writer, notifier, framing == _NR, version,
                    bool(route.receiver_options.get("strip"))),
        connect=("async_discover_capabilities", "async_on_connect"),
        extra=extra,
        renew=(750, 450),
        timed_lease=True,
        lease_up=True,
        omit_undeclared_prefixes=("preset_", "memory_", "lights_toggle", "sync_clock"),
    )
