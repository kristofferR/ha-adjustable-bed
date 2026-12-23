"""SonicSleep 1.0.4 (com.richmat.sonicsleep), fixed one/IQRM product.

E-GATT/E-SESSION establish the six routes. E-MOTOR/E-PRESET specify
refresh without a release frame and separate confirmed saves. E-NOTIFY
and E-ALARM-CALLERS (R179-A001) distinguish cached toggles from edits.

Synthetic choices include GATT properties, response timing, initial
presets and alarm records, lost link and raw motor simulation. Each
refresh advances its axes by one unit. The sample uses head index 1
and foot index 0. Neither physical mapping, calibration nor a firmware
watchdog is established. The link-name reply ends at the bed.
"""

from __future__ import annotations

from datetime import UTC, datetime

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_WRITERS = {
    _NORDIC: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    _W1: "d44bc439-abfd-45a2-b575-925416129600",
    "0000fee9-0000-1000-8000-00805f9b34bb": "d44bc439-abfd-45a2-b575-925416129622",
    "0000ffe0-0000-1000-8000-00805f9b34fb": "0000ffe2-0000-1000-8000-00805f9b34fb",
    "0000fff0-0000-1000-8000-00805f9b34fb": "0000fff2-0000-1000-8000-00805f9b34fb",
    "0000e0ff-3c17-d293-8e48-14fe2e4da212": "00000002-3c17-d293-8e48-14fe2e4da212",
}
_LINK = "6e2008060300009f"
_LIST = "6e2008050100009c"
_MOTORS = {0x24: (1, 0), 0x25: (-1, 0), 0x26: (0, 1), 0x27: (0, -1), 0x29: (1, 1), 0x2A: (-1, -1)}
_SAVE = {0x66: 0x45, 0x65: 0x59, 0x64: 0x58, 0x69: 0x46, 0x2B: 0x2E, 0x2C: 0x2F}


def _checked(body: bytes) -> bytes:
    return body + bytes((sum(body) & 255,))


class SonicSleep:
    loss_deadline_ms = 207

    def __init__(self, service: str, notifier: str) -> None:
        self.writer = _WRITERS[service]
        self.notifier = notifier
        self.raw = service == _NORDIC
        self.startup = ("00", "01", _LINK) if self.raw else ("6e02010071", "6e08010178", _LINK)
        self.subscribed = False
        self.stage = 0
        self.epoch: tuple[int, int] | None = None
        self.last_ms = 0
        self.moving: int | None = None
        self.refreshes = 0
        self.dropped = False
        self.angles = (67, 24)
        self.presets = {key: (30 + i * 4, 15 + i * 2) for i, key in enumerate(_SAVE.values())}
        # The repair's raw record is outside every new-form domain.
        self.alarms = {9: bytes.fromhex("0988fafba755")}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.stage != 5 or self.epoch is not None:
                raise ValueError("Incomplete SonicSleep startup or clock pair")
            self.moving = None
            self.refreshes = 0
        elif action == "disconnect":
            self.dropped = self.moving == 0x24 and self.refreshes == 1
            self.subscribed = False
            self.moving = self.epoch = None
            self.stage = 0
        elif action == "subscribe" and uuid == self.notifier and not self.subscribed:
            self.subscribed = True
            self.last_ms = now_ms
        elif action == "write" and uuid == self.writer and self.subscribed:
            # HA can shorten a held refresh at the deadline. The app's
            # 100 ms pump is not a proven minimum between radio writes.
            if self.moving is None and now_ms - self.last_ms < 100:
                raise ValueError("Write before SonicSleep queue tick")
            self._write(data, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("Unexpected SonicSleep GATT operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.stage < 3:
            if data.hex() != self.startup[self.stage]:
                raise ValueError("Out-of-order SonicSleep startup")
            if self.stage == 1:
                notify(self.notifier, bytes.fromhex("6e09010078"))
            elif self.stage == 2:
                notify(self.notifier, bytes.fromhex("6e200d06030200524d2d4100b3"))
            self.stage += 1
        elif self.stage < 5 or self.epoch is not None or data[1:2] == b"\x20":
            if self.moving is not None:
                raise ValueError("Setting during a held control")
            self._extended(data, notify)
            self.stage = 5 if self.epoch is None else 4
        elif self.raw and len(data) == 1:
            self._key(data[0], notify)
        elif (
            not self.raw
            and len(data) == 5
            and data[:3] == b"\x6e\x01\x00"
            and data == _checked(data[:-1])
        ):
            self._key(data[3], notify)
        else:
            raise ValueError("Invalid SonicSleep function")

    def _key(self, code: int, notify: Notify) -> None:
        if self.moving is not None and self.moving != code:
            raise ValueError("Changed direction during a held control")
        if code in _MOTORS:
            self.moving = code
            self.refreshes += 1
            head, foot = _MOTORS[code]
            self.angles = (
                max(0, min(90, self.angles[0] + head)),
                max(0, min(90, self.angles[1] + foot)),
            )
            if self.refreshes != 1 and self.refreshes % 5:
                return
        elif code in _SAVE:
            self.presets[_SAVE[code]] = self.angles
            return
        elif code == 0x31 or code in self.presets:
            self.angles = self.presets.get(code, (0, 0))
            head = foot = 1
        else:
            raise ValueError(f"Unsupported SonicSleep function {code:02x}")
        for axis, active in enumerate((head, foot)):
            if active:
                status = 0x35 if axis == 0 else 0x31
                notify(self.notifier, _checked(bytes((0x6E, 0x90, status, self.angles[axis]))))

    def _extended(self, data: bytes, notify: Notify) -> None:
        if (
            len(data) < 8
            or data[:3] != bytes((0x6E, 0x20, len(data)))
            or data != _checked(data[:-1])
        ):
            raise ValueError("Invalid SonicSleep extended frame")
        command, payload = data[3:6], data[6:-1]
        if self.epoch is not None:
            if command != b"\x08\x03\x01" or len(payload) != 6:
                raise ValueError("Expected SonicSleep calendar after epoch")
            epoch, hours = self.epoch
            local = datetime(1970 + payload[0], *payload[1:], tzinfo=UTC)
            # The epoch frame truncates fractional timezone hours toward zero.
            offset = local.timestamp() - epoch
            if offset % 60 or int(offset / 3600) != hours:
                raise ValueError("Calendar does not match SonicSleep epoch and timezone")
            self.epoch = None
        elif command == b"\x08\x02\x01" and len(payload) == 5:
            self.epoch = (int.from_bytes(payload[:4]), int.from_bytes(payload[4:], signed=True))
        elif self.stage == 3:
            raise ValueError("Expected SonicSleep epoch before calendar")
        elif data.hex() == _LIST:
            for record in self.alarms.values():
                notify(self.notifier, _checked(bytes.fromhex("6e200d050102") + record))
        elif command == b"\x05\x01\x01" and len(payload) == 6:
            self._upsert(payload)
            notify(self.notifier, bytes.fromhex("6e07010177"))
        elif command == b"\x05\x02\x01" and len(payload) == 1 and payload[0] in self.alarms:
            del self.alarms[payload[0]]
            notify(self.notifier, bytes.fromhex("6e07010278"))
        else:
            raise ValueError("Unsupported SonicSleep record")

    def _upsert(self, payload: bytes) -> None:
        number, opaque, hour, minute, preset, repeat = payload
        existing = self.alarms.get(number)
        if existing is None:
            # The 1..7 allocator applies to creation, never to received IDs.
            free = next((i for i in range(1, 8) if i not in self.alarms), None)
            if len(self.alarms) > 6 or number != free:
                raise ValueError("Unexpected SonicSleep new alarm ID")
        elif payload[:-1] == existing[:-1] and repeat >> 1 == existing[-1] >> 1:
            self.alarms[number] = payload
            return
        if opaque or hour >= 24 or minute >= 60 or preset not in _SAVE.values():
            raise ValueError("Invalid SonicSleep form or altered cached fields")
        self.alarms[number] = payload

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.dropped
            and self.writer == _WRITERS[_W1]
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "SonicSleep physical session changed")
        ):
            return "The session dropped between two head refreshes"
        return None


def _request(operation: str, **values: object) -> Description:
    return {"service": "sonicsleep.request", "data": {"operation": operation, **values}}


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type != "sonicsleep"
        or route.variant
        or route.entry_data.get("product_type", "one") != "one"
    ):
        return None
    services = route.layout.get("services", {})
    if len(services) != 1:
        return None
    service, chars = next(iter(services.items()))
    props = route.layout.get("properties", {})
    writer = _WRITERS.get(service)
    if writer is None or writer not in chars or "write" not in props.get(writer, ()):
        return None
    # E-GATT chooses the first notify property, independent of the UUID constant.
    notifier = next((char for char in chars if "notify" in props.get(char, ())), None)
    if not notifier:
        return None
    bed = SonicSleep(service, notifier)
    if slots := route.receiver_options.get("occupied_slots"):
        # A new form can allocate ID 3 here, distinct from toggling cached ID 3.
        bed.alarms.update({slot: bytes((slot, 0, 7, 30, 0x45, 1)) for slot in slots})
        extra = {
            "alarm:list": _request("list"),
            "alarm:new": _request("new", hour=6, minute=30, days=[0, 6], enabled=False),
            "alarm:readback": _request("list"),
            "alarm:edit": _request("edit", id=3, hour=6, minute=30, days=[0, 6], enabled=True),
            "alarm:toggle_off": _request("toggle", id=3, enabled=False),
            "alarm:toggle_on": _request("toggle", id=3, enabled=True),
            "alarm:toggle_raw": _request("toggle", id=9, enabled=False),
            "alarm:delete": _request("delete", id=7),
        }
    else:
        bed.alarms[3] = bytes.fromhex("0307061e4583")
        extra = {
            "alarm:list": _request("list"),
            "alarm:toggle_off": _request("toggle", id=3, enabled=False),
            "alarm:toggle_on": _request("toggle", id=3, enabled=True),
            "alarm:new": _request("new", hour=6, minute=37, days=[0, 6], enabled=True),
            "alarm:readback": _request("list"),
            "alarm:toggle_raw": _request("toggle", id=9, enabled=False),
            "alarm:edit": _request("edit", id=9, hour=6, minute=30, days=[0, 6], enabled=False),
            "alarm:delete": _request("delete", id=9),
        }
    extra["alarm:after_delete"] = _request("list")
    if service == _W1 and "write-without-response" in props[writer]:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:list"] = _request("list")
        extra["after_reconnect:back"] = method("move_back_down")
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        extra=extra,
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=150 if "fault:link_loss" in extra else None,
    )
