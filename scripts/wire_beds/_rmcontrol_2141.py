"""Simulated receiver for the RMControl 21.4.1 command and callback sequences."""

from datetime import UTC, datetime

from scripts.wire_calls import method, timed_move

from . import Notify, Recipe, Route, gatt_properties
from .rmcontrol import _alarm, _checked

_N1 = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_W1 = "0000fee9-0000-1000-8000-00805f9b34fb"
_TX = {
    _W1: "d44bc439-abfd-45a2-b575-925416129600",
    _N1: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
}
_SIDES = {"left": 0, "right": 1, "both": 2}
_CLOCK = bytes.fromhex("6e0801")
_LIGHT = bytes.fromhex("6e0a00")
_UNIX = bytes.fromhex("6e0c20080201")
_CALENDAR = bytes.fromhex("6e0d20080301")

_HELD = {
    "A0RM": bytes.fromhex("24 25 26 27 3f 40"),
    "ADRM": bytes.fromhex("24 25 26 27 3f 40"),
    "MXRN": bytes.fromhex("24 25 26 27 3f 40"),
    "RNRN": bytes.fromhex("24 25 26 27"),
    "T5RN": bytes.fromhex("24 25 26 27"),
}
_TAPS = {
    "A0RM": bytes.fromhex("2b 2c 2d 2e 2f 30 31 45 46 48 4c 4e 58 5e 64 66 69"),
    "ADRM": bytes.fromhex("2b 2c 2d 2e 2f 30 31 3c 45 46 48 4c 4d 4e 4f 58 59 62 64 65 66 69"),
    "MXRN": bytes.fromhex("2b 2c 2e 2f 31 3d 45 58 59 6b cb cc cd ce cf f2"),
    "RNRN": bytes.fromhex("3c"),
    "T5RN": bytes.fromhex("22 2b 2c 2d 2e 2f 30 31 45 4c 4d 5e 66"),
}
_ALARM_ACTIONS = {
    "ADRM": bytes.fromhex("58 45 46 59 4c 4e"),
    "MXRN": bytes.fromhex("f2 45 58 3d 59 31 6b 2e 2f"),
}
_LIGHT_TIMES = {"ADRM": {300, 600, 900, 65535}, "RNRN": {1800, 3600, 14400, 28800, 65535}}


class RMControl2141:
    loss_deadline_ms = 200
    loss_write_count = 1

    def __init__(self, product: str, writer: str, notifier: str, nordic: bool, side: int) -> None:
        self.product = product
        self.writer = writer
        self.notifier = notifier
        self.nordic = nordic
        self.side = side
        self.subscribed = False
        self.probes: list[tuple[bytes, bytes]] = []
        self.last_ms: int | None = None
        self.motion: int | None = None
        self.angle = 300
        self.epoch: tuple[int, int] | None = None
        self.low: int | None = None
        self.alarms: dict[int, bytes] = {}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.last_ms = self.motion = self.low = None
            self.epoch = None
        elif action == "subscribe" and not self.subscribed and uuid == self.notifier:
            self.subscribed = True
            self.probes = [(b"\x00" if self.nordic else bytes.fromhex("6e02010071"), b"")]
            for enabled, packet, reply in (
                (self.product in _ALARM_ACTIONS, _CLOCK, "6e09010078"),
                (self.product in _LIGHT_TIMES, _LIGHT, "6e0e00037f"),
            ):
                if enabled:
                    probe = b"\x01" if self.nordic else _checked(packet + bytes((self.side,)))
                    self.probes.append((probe, bytes.fromhex(reply)))
        elif action == "before":
            if self.motion is not None or self.low is not None or self.epoch or self.probes:
                raise ValueError("RMControl gesture, record pair or setup left unfinished")
        elif action == "write" and uuid == self.writer and self.subscribed:
            if self.last_ms is not None and now_ms - self.last_ms < 100:
                raise ValueError("RMControl writes must start at least 100 ms apart")
            self._write(data, now_ms, notify)
            self.last_ms = now_ms
        else:
            raise ValueError("RMControl used the wrong GATT role")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.probes:
            expected, reply = self.probes.pop(0)
            if data != expected:
                raise ValueError("Wrong RMControl startup frame")
            if reply:
                notify(self.notifier, reply)
        elif self.nordic and len(data) == 1:
            self._key(data[0], now_ms, notify)
        elif (
            len(data) == 5 and data[1] == 1 and data[3] == self.side and _checked(data[:-1]) == data
        ):
            self._key(data[2], now_ms, notify)
        elif self.motion is not None:
            raise ValueError("Expected RMControl STOP")
        elif data.startswith(bytes.fromhex("6e0cff")) and len(data) == 10:
            if self.product != "ADRM" or data[5:7] != b"\x6e\x0d":
                raise ValueError("Unexpected RMControl RGB pair")
            if data != _checked(data[:4]) + _checked(data[5:9]):
                raise ValueError("Bad RMControl RGB checksum")
            notify(self.notifier, _checked(bytes.fromhex("6e0b2004010300") + data[3:4] + data[7:9]))
        elif len(data) >= 5 and data[0] == 0x6E and _checked(data[:-1]) == data:
            self._record(data, notify)
        else:
            raise ValueError("Invalid RMControl checksum or command")

    def _key(self, key: int, now_ms: int, notify: Notify) -> None:
        old = self.motion
        if old is not None and key not in (0x6E, old):
            raise ValueError("Changed movement without STOP")
        if key not in _HELD[self.product] + _TAPS[self.product] + b"\x6e":
            raise ValueError(f"Unknown {self.product} key {key:02x}")
        if old in (0x24, 0x25) or key in (0x24, 0x25):
            if old is not None:
                assert self.last_ms is not None
                self.angle += (1 if old == 0x24 else -1) * ((now_ms - self.last_ms) // 100)
            packet = bytes.fromhex("6e0d2001030301") + self.angle.to_bytes(2) + b"\x02\x01\xf4"
            notify(self.notifier, _checked(packet))
        self.motion = key if key in _HELD[self.product] else None

    def _record(self, data: bytes, notify: Notify) -> None:
        if self.epoch is not None:
            if not data.startswith(_CALENDAR) or len(data) != 13:
                raise ValueError("Expected local calendar")
            unix, zone = self.epoch
            offset = datetime(1970 + data[6], *data[7:12], tzinfo=UTC).timestamp() - unix
            expected = int(f"{int(offset / 3600) & 0xFFFFFFFF:02x}"[:2], 16)
            if offset % 60 or zone != expected:
                raise ValueError("Local calendar and zone disagree")
            self.epoch = None
        elif self.low is not None:
            if len(data) != 5 or data[1] != 6:
                raise ValueError("Expected countdown high byte")
            minutes = self.low + (data[2] << 8)
            self.low = None
            if data[3] not in (_ALARM_ACTIONS[self.product] if minutes else b"\x00"):
                raise ValueError("Unknown countdown action")
            notify(self.notifier, bytes.fromhex("6e07010177" if minutes else "6e07010278"))
        elif self.product in _ALARM_ACTIONS and len(data) == 12 and data.startswith(_UNIX):
            self.epoch = int.from_bytes(data[6:10]), data[10]
        elif self.product == "ADRM" and len(data) == 5 and data[1] == 5 and data[3] == 0:
            self.low = data[2]
        elif self.product == "MXRN" and data[1:3] == bytes((len(data), 0x20)) and data[3] == 5:
            self._repeat(data, notify)
        elif data[1] == 0x0B and len(data) == 5:
            if int.from_bytes(data[2:4]) not in _LIGHT_TIMES.get(self.product, ()):
                raise ValueError("Unknown light timeout")
            notify(self.notifier, _checked(bytes.fromhex("6e0a2004020200") + data[2:4]))
        else:
            raise ValueError(f"Unexpected {self.product} frame {data.hex()}")

    def _repeat(self, data: bytes, notify: Notify) -> None:
        if data == bytes.fromhex("6e0820050100009c"):
            for fields in self.alarms.values():
                prefix = bytes((0x6E, len(fields) + 7, 0x20, 5, 1, 2))
                notify(self.notifier, _checked(prefix + fields))
        elif data[4:6] == b"\x02\x01" and len(data) == 8 and 1 <= data[6] <= 7:
            self.alarms.pop(data[6], None)
        elif data[4:6] == b"\x01\x01" and len(data) == 13:
            slot, flag, hour, minute, command, mask = data[6:-1]
            if not (
                1 <= slot <= 7
                and flag == 0
                and hour < 24
                and minute < 60
                and command in _ALARM_ACTIONS["MXRN"]
                and mask & 1
            ):
                raise ValueError("Bad repeat alarm fields")
            self.alarms[slot] = data[6:-1]
        else:
            raise ValueError("Unknown repeat alarm command")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and (error, detail) == (
            "ValueError",
            "Action is absent or ambiguous for this RMControl product",
        ):
            return f"The {self.product} controls do not contain this probe"
        if (
            not declared
            and name.startswith("memory_")
            and (error, detail)
            in {
                ("ValueError", "This bed has no such memory position"),
                ("ValueError", "This memory position cannot be saved"),
            }
        ):
            return f"The {self.product} controls do not contain this memory position"
        if self.product == "MXRN" and name == "fault:link_loss" and error == "BedNotConnectedError":
            return "The link was removed after one movement write, before the next refresh"
        if (
            name == "rmcontrol_sync_alarm_time"
            and error == "ValueError"
            and (detail == "Alarm time synchronization requires an aware datetime")
        ):
            return "Use the local clock with its timezone offset"
        if error == "unsupported":
            if self.product == "ADRM" and name in {
                "rmcontrol_query_alarms",
                "rmcontrol_delete_alarm_1",
            }:
                return "ADRM uses countdown alarms"
            if self.product == "MXRN" and name == "rmcontrol_alarm_30":
                return "MXRN uses repeat alarms"
        if name == "rmcontrol_alarm_30" and detail == "An active alarm requires an action":
            return "A nonzero countdown requires a wake action"
        return None


def build(route: Route, product: str) -> Recipe | None:
    if product not in _HELD:
        return None
    writer = notifier = None
    nordic = False
    for service, chars in route.layout.get("services", {}).items():
        if service not in _TX:
            continue
        nordic = service == _N1
        for char in chars:
            roles = gatt_properties(route.layout, char)
            if writer is None and char == _TX[service] and "write" in roles:
                writer = char
            if notifier is None and "notify" in roles:
                notifier = route.notification_target(service, char)
    if writer is None or notifier is None:
        return None
    bed = RMControl2141(
        product, writer, notifier, nordic, _SIDES[route.entry_data.get("rmcontrol_side", "left")]
    )
    extra = {}
    if product == "T5RN":
        extra.update(
            {
                f"timed:head:{duration}": timed_move("head", True, duration)
                for duration in (100, 200)
            }
        )
    if product == "ADRM":
        extra["alarm:once"] = _alarm(True, hour=11, minute=37, wake_action="lounge")
        extra["alarm:cancel"] = _alarm(False)
    if product == "MXRN":
        extra["alarm:repeat"] = _alarm(
            True, slot=3, hour=7, minute=35, weekdays=[0, 6], wake_action="lounge"
        )
        extra["alarm:readback"] = method("rmcontrol_query_alarms")
        extra["fault:link_loss"] = {**method("move_head_up"), "before": {"wait_ms": 100}}
        extra["alarm:delete"] = _alarm(False, slot=3)
    return Recipe(
        bed,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=160 if product == "MXRN" else None,
        observe_after={"alarm:readback": ("last_received_alarm_records",)}
        if product == "MXRN"
        else {},
    )
