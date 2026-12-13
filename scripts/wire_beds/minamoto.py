"""Minamoto Bed 1.1.4 (40), APK queue 143, E06–E16 and alarm follow-up.

The scoped recheck supplies the P2 reply marker 0e. The audited follow-up
supplies slot 2 write opcode 07. Its confirmation correction distinguishes
the app's detail save (M1) from list enable (raw zero or the slot's M1/M2).
Home Assistant requires explicit confirmation for either saved position.
Names, startup fields, reserved reply bytes, lengths and delivery are synthetic.
Queries report stored fields. Motion has no app-visible position or ACK.
"""

from dataclasses import dataclass

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method, press

_UART = ("6e400002-b5a3-f393-e0a9-e50e24dcca9e", "6e400003-b5a3-f393-e0a9-e50e24dcca9e")
_FFE = ("0000ffe9-0000-1000-8000-00805f9b34fb", "0000ffe4-0000-1000-8000-00805f9b34fb")
# E11, M01–M11: command body (before framing), in wire byte order.
_MOTION = {
    "p1": frozenset(bytes.fromhex(word) for word in (
        "00000000", "01000000", "02000000", "04000000", "08000000",
        "00000008", "00100000", "00800000", "00400000", "00000100", "00000400",
    )),
    "p2": frozenset(bytes.fromhex(word) for word in (
        "00000000", "00000001", "00000002", "00000004", "00000008",
        "08000000", "00001000", "00008000", "00004000", "00010000", "00002000",
    )),
}
_QUERIES = {b"\x00\xc0": 1, b"\x00\xd0": 2}
_SET_P2 = {b"\x07\x05": 1, b"\x07\x07": 2}
_TABLE = b"\xed\x80\x03"
_EMPTY = bytes(4)


@dataclass
class _Receiver:
    variant: str
    writer: str
    notification: str
    alarms: dict[int, bytes]  # hour, minute, weekday mask, position mode
    subscribed: bool = False
    motion: bytes | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion is not None:
                raise ValueError("Minamoto movement crossed a command boundary without STOP")
            return b""
        if action == "disconnect":
            self.subscribed = False
            self.motion = None
        elif action == "subscribe" and uuid == self.notification:
            self.subscribed = True
        elif action == "write" and uuid == self.writer:
            self._write(data, notify)
        else:
            raise ValueError(f"unexpected Minamoto {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.variant == "p1":
            if sum(data) & 0xFF != 0xFF:
                raise ValueError("invalid Minamoto P1 checksum")
            if data.startswith(b"\xe6\xfe\x16") and len(data) == 9 and data[7] == 0:
                self._move(data[3:7])
                return
            if data.startswith(b"\xe7\x80\x01") and len(data) == 10:
                return
            if data == b"\xe1\x80\x03\x9b":
                self._reply(notify, _TABLE + self.alarms[1] + self.alarms[2])
                return
            if data.startswith(_TABLE) and len(data) == 16 and data[11:15] == _EMPTY:
                self.alarms.update({1: data[3:7], 2: data[7:11]})
                return
        else:
            if data.startswith(b"\x05\x02") and len(data) == 7 and data[6] == 0:
                self._move(data[2:6])
                return
            if data.startswith(b"\x07\x04") and len(data) == 9:
                return
            if slot := _QUERIES.get(data):
                hour, minute, days, mode = self.alarms[slot]
                reply = bytes((0xA5, 0x0B + slot, 0x0E, 0, days, mode, hour, minute, 0, bool(days)))
                # Both corrected observers use offsets, with no exact-length gate.
                self._reply(notify, reply if slot == 1 else reply + bytes(5))
                return
            if (slot := _SET_P2.get(data[:2])) and len(data) == 9:
                if data[2:] == bytes(7):
                    self.alarms[slot] = _EMPTY
                    return
                if data[6:] == b"\x00\x01\x01":
                    self.alarms[slot] = data[4:6] + data[2:4]
                    return
        raise ValueError(f"unexpected Minamoto {self.variant} write {data.hex()}")

    def _move(self, word: bytes) -> None:
        if word not in _MOTION[self.variant]:
            raise ValueError(f"unknown Minamoto movement {word.hex()}")
        self.motion = None if word == _EMPTY else word

    def _reply(self, notify: Notify, data: bytes) -> None:
        if not self.subscribed:
            raise ValueError("Minamoto alarm query without notification subscription")
        notify(self.notification, data)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared and error == "ServiceValidationError":
            for slot in (1, 2):
                if name == f"button:minamoto_enable_alarm_{slot}" and detail == (
                    f"Home Assistant has no saved schedule for alarm slot {slot}. "
                    "Set its time and wake position first."
                ):
                    return "No schedule has been saved through Home Assistant on this cold link."
        return None


def _alarm(
    slot: int, *, enabled: bool = True, hour: int = 0, minute: int = 0,
    weekdays: tuple[int, ...] = (),
) -> dict:
    return method("configure_alarm", {"alarm": {
        "enabled": enabled,
        "slot": slot,
        "hour": hour,
        "minute": minute,
        "weekdays": list(weekdays),
        "wake_action": f"memory_{slot}",
        "confirm_custom_position": enabled,
        "record_identity": None,
        "reference_time": "local_start",
    }})


def build(route: Route) -> Recipe | None:
    """Resolve framing from the saved variant and characteristics from GATT."""
    if route.bed_type != "minamoto" or route.variant not in ("p1", "p2"):
        return None
    services = route.layout.get("services", {})
    matches = []
    if set(_UART) <= set(services.get("6e400001-b5a3-f393-e0a9-e50e24dcca9e", ())):
        matches.append(_UART)
    if (
        _FFE[0] in services.get("0000ffe5-0000-1000-8000-00805f9b34fb", ())
        and _FFE[1] in services.get("0000ffe0-0000-1000-8000-00805f9b34fb", ())
    ):
        matches.append(_FFE)
    if len(matches) != 1:
        return None
    writer, notification = matches[0]
    # V40's disabled P1 neighbor retains time and mode when slot 1 is set.
    second = bytes.fromhex("16 05 80 13") if route.variant == "p1" else _EMPTY
    return Recipe(
        _Receiver(route.variant, writer, notification, {1: _EMPTY, 2: second}),
        observe_after_notify=("alarm_reports",),
        extra={
            "alarm:set_1": _alarm(1, hour=6, minute=45, weekdays=(0, 1, 2, 3, 4)),
            "alarm:set_2": _alarm(2, hour=21, minute=5, weekdays=(5, 6)),
            "alarm:disable_1": _alarm(1, enabled=False),
            "alarm:enable_saved_1": press("minamoto_enable_alarm_1"),
            "alarm:disable_2": _alarm(2, enabled=False),
            "alarm:enable_saved_2": press("minamoto_enable_alarm_2"),
            "alarm:set_once_1": _alarm(1, hour=3, minute=4),
        },
    )
