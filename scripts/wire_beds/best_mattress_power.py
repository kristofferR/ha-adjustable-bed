"""Simulated Best Mattress Power Base 2.0.1 receivers from the app's BLE tables."""

from __future__ import annotations

from scripts.wire_calls import Description, method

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
}
_KEYS = {
    "BFRM": "314566466958645965",
    "UTRM": "31456646692e2b2f2c3c4c4e485f6361",
    "V0RM": "314566586459653c4c4e485f6361",
    "VSRM": "314566466958642e2b3c4c4e485e5f6361",
    "VORM": "31",
    "MQRN": "3145664669586459652e2b3c4c4e485e5f6361",
    "MTRN": "314566466958642e2b3c4c4e485e5f6361d8",
}
_ALARMS = {
    "VSRM": bytes.fromhex("4546582e"),
    "MQRN": bytes.fromhex("584546592e"),
    "MTRN": bytes.fromhex("4645582e"),
}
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
    def __init__(self, model: str, writer: str, notifier: str, single: bool, version: int) -> None:
        self.model = model
        self.writer = writer
        self.notifier = notifier
        self.single = single
        self.version = version
        self.probes: list[bytes] = []
        self.angle = [20, 12, 7, 5]
        self.motion: int | None = None
        self.minutes: int | None = None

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
        elif key not in bytes.fromhex(_KEYS[self.model]):
            raise ValueError(f"Unrecognized Best Mattress key {key:02x}")

    def _write(self, data: bytes, notify: Notify) -> None:
        if data.startswith((b"\x6e\x20\x0c\x08\x02", b"\x6e\x20\x0d\x08\x03")):
            if self.model not in _ALARMS or len(data) != data[2] or _checked(data[:-1]) != data:
                raise ValueError("Unexpected clock synchronization")
            return
        if self.probes and self.probes[0] == data:
            self.probes.pop(0)
            version = b"\x00" if self.single else _PROBES[-1]
            if data == version and not self.probes:
                notify(self.notifier, _checked(bytes((0x6E, 0x90, 0, self.version))))
            elif data == (b"\x00" if self.single else _PROBES[0]) and len(self.probes) == 8:
                notify(self.notifier, bytes.fromhex("6e09010078"))
            return
        if self.version == 1 and not self.single and data in _VERSION_PROBES:
            if data[2] == 0x30:
                self._angle(data[3] - 1, 0, notify)
            return
        if self.single and len(data) == 1:
            self._key(data[0], notify)
            return
        if len(data) != 5 or data[0] != 0x6E or _checked(data[:-1]) != data:
            raise ValueError("Unexpected Best Mattress frame")
        if data[1] == 0x01 and not self.single:
            self._key(data[3], notify)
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
                        "hour": 7,
                        "minute": 30,
                        "slot": 1,
                        "wake_action": "tv" if enabled else "none",
                        "weekdays": [],
                        "reference_time": "local_start",
                        "record_identity": None,
                    },
                },
            )
    return Recipe(
        BestMattress(route.variant, writer, notifier, framing == _NR, version),
        connect=("async_discover_capabilities", "async_on_connect"),
        extra=extra,
        renew=(750, 450),
        pulse_lease=True,
        lease_up=True,
        omit_undeclared_prefixes=("preset_", "memory_", "lights_toggle", "sync_clock"),
    )
