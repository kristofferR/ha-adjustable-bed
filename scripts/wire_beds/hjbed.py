"""HJBed 2.1.2 repair-sol-002, accepted by audit/sol-round003.

The GATT, command, parser and product tables supply W1, Nordic, BJRN and
the restored FlexxLink RFRN profile. The frozen common notifications and
vector suite supply the reply formats. Layout properties, travel and axis
assignments, report timing, initial light state, alarm storage and link loss
are synthetic. Alarm list reports model readback, not per-write acknowledgments.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_W1 = (
    "0000fee9-0000-1000-8000-00805f9b34fb",
    "d44bc439-abfd-45a2-b575-925416129600",
    "d44bc439-abfd-45a2-b575-925416129601",
)
_NORDIC = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
_REFUSAL = {
    "error": "ValueError",
    "detail": "HJBed requires its writable and notification characteristics",
}
_NO_SESSION = ("ConnectionError", "The HJBed BLE session changed")
_NO_ALARM = "The bed has not reported its alarm settings yet. Reconnect it and try again"
_MENU = ("6e08010178", "6e0a000179", "6e15010185")
_MENU_REPLIES = ("6e09010078", "6e0e00037f", "6e16010186")
_TIMESTAMP = bytes.fromhex("6e200c080201")
_CALENDAR = bytes.fromhex("6e200d080301")
_MOTOR = {
    0x24: (1,),
    0x25: (-1,),
    0x26: (2,),
    0x27: (-2,),
    0x29: (1, 2),
    0x2A: (-1, -2),
    0x3F: (3,),
    0x40: (-3,),
    0x41: (4,),
    0x42: (-4,),
}
_MUSIC = {0xC4, *range(0xD2, 0xD9)}
_BJRN_KEYS = {*_MOTOR, *range(0x2B, 0x32), 0x3C, 0x6E, *_MUSIC}
_FLEXX_KEYS = {
    0x24,
    0x25,
    0x26,
    0x27,
    0x2B,
    0x2E,
    0x31,
    0x3C,
    0x3F,
    0x40,
    0x45,
    0x46,
    0x48,
    0x4C,
    0x4E,
    0x5E,
    0x5F,
    0x61,
    0x63,
    0x66,
    0x69,
    0x6E,
    0x86,
    0x89,
    *_MUSIC,
}
_REFUSED_CONTROLS = {
    *(f"{axis}_{op}" for axis in ("head", "back", "legs", "feet") for op in ("up", "down", "stop")),
    "stop_all",
    "preset_flat",
    "memory_recall_1",
    "memory_program_1",
    "sync_clock",
    *(
        f"{gesture}:hjbed_{axis}_{op}"
        for axis in ("head", "foot", "head_and_foot", "lumber", "pillow")
        for gesture, ops in (("cover", ("open", "close", "stop")), ("stop", ("open", "close")))
        for op in ops
    ),
    *(
        f"hold_hjbed_{axis}_{op}"
        for axis in ("head", "foot", "head_and_foot", "lumber", "pillow")
        for op in ("up", "down")
    ),
    "hold_hjbed_bed_light",
    "hold_hjbed_motor_reset",
    *(f"hold_hjbed_memory_position{i}" for i in range(1, 4)),
    "button:hjbed_bed_light",
    "button:hjbed_motor_reset",
    *(f"button:hjbed_{verb}memory_position{i}" for i in range(1, 4) for verb in ("", "save_")),
    *(
        f"button:hjbed_music_{key}"
        for key in (
            "blue_tooth_switch",
            "next_song",
            "pause_play",
            "previous_song",
            "shake_mode",
            "switch_sound_track",
            "volumu_down",
            "volumu_up",
        )
    ),
}


def _report(group: int, selector: int, payload: bytes) -> bytes:
    data = bytes([0x6E, 0x20, 7 + len(payload), group, selector, 2]) + payload
    return data + bytes([sum(data) & 255])


@dataclass
class _Motion:
    angle_milli: dict[int, int] = field(default_factory=lambda: dict.fromkeys(range(1, 5), 20000))
    axes: tuple[int, ...] = ()
    last_update: int = 0
    last_report: int = 0

    def step(self, axes: tuple[int, ...], now_ms: int) -> bytes:
        payload = bytearray()
        elapsed = now_ms - self.last_update
        for direction in self.axes:
            axis = abs(direction)
            travel = self.angle_milli[axis] + (10 * elapsed if direction > 0 else -10 * elapsed)
            self.angle_milli[axis] = min(45000, max(0, travel))
            payload.extend(bytes([axis]) + (self.angle_milli[axis] // 1000).to_bytes(2, "big"))
        self.last_update = now_ms
        self.axes = axes
        if payload and (not axes or now_ms - self.last_report >= 250):
            self.last_report = now_ms
            return _report(1, 3, bytes(payload))
        return b""


class HJBed:
    # The second write starts at 200 ms. After losing the link mid-write,
    # the controller discovers that its release cannot use it at the next tick.
    loss_deadline_ms = 300

    def __init__(
        self, *, tx: str, rx: str, properties: list[str], compact: bool, repeat: bool
    ) -> None:
        self.tx, self.rx = tx, rx
        self.compact, self.repeat = compact, repeat
        self.refusal = None if "write" in properties else _REFUSAL
        self.keys = _FLEXX_KEYS if repeat else _BJRN_KEYS
        self.subscribed = False
        self.startup = 0
        self.timestamp_pending = False
        self.motion = (_Motion(), _Motion())
        self.light = [False, False]
        self.alarms: dict[int, bytes] = {}
        self.lost_during_motion = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if any(motion.axes for motion in self.motion):
                raise ValueError("HJBed motion ended without a same-side STOP")
            if self.timestamp_pending:
                raise ValueError("HJBed clock ended without the calendar")
            return b""
        if action == "disconnect":
            self.lost_during_motion = any(motion.axes for motion in self.motion)
            for motion in self.motion:
                motion.step((), now_ms)
            self.subscribed = self.timestamp_pending = False
            self.startup = 0
            return b""
        if action == "subscribe" and uuid == self.rx and not self.refusal:
            self.subscribed = True
            return b""
        if action != "write" or not self.subscribed or uuid != self.tx:
            raise ValueError("Unexpected HJBed GATT operation")
        compact_key = self.compact and len(data) == 1
        if not compact_key and (
            len(data) < 5 or data[0] != 0x6E or sum(data[:-1]) & 255 != data[-1]
        ):
            raise ValueError("Invalid HJBed frame or checksum")
        if self.startup < 6:
            self._start(data, notify)
        elif self.timestamp_pending or data.startswith(_TIMESTAMP):
            self._clock(data)
        elif self.repeat and self._alarm(data, notify):
            return b""
        elif compact_key:
            self._key(0, data[0], now_ms, notify)
        elif not self.compact and len(data) == 5 and data[1] == 1 and data[2] in (0, 1):
            self._key(data[2], data[3], now_ms, notify)
        else:
            raise ValueError("Unexpected HJBed command frame")
        return b""

    def _start(self, data: bytes, notify: Notify) -> None:
        if self.startup == 0:
            if data.hex() != ("00" if self.compact else "6e02010071"):
                raise ValueError("Expected HJBed ExitLimit after subscription")
            if not self.repeat:
                self.startup = 2  # Without alarms the app skips the two clock frames.
        elif self.startup < 3:
            self._clock(data)
        else:
            index = self.startup - 3
            if data.hex() != ("01" if self.compact else _MENU[index]):
                raise ValueError("Unexpected HJBed product-menu query")
            notify(self.rx, bytes.fromhex(_MENU_REPLIES[index]))
        self.startup += 1

    def _clock(self, data: bytes) -> None:
        if not self.timestamp_pending and len(data) == 12 and data.startswith(_TIMESTAMP):
            self.timestamp_pending = True
        elif self.timestamp_pending and len(data) == 13 and data.startswith(_CALENDAR):
            self.timestamp_pending = False
        else:
            raise ValueError("HJBed clock requires timestamp then calendar")

    def _key(self, side: int, code: int, now_ms: int, notify: Notify) -> None:
        if code not in self.keys or (side and code in _MUSIC):
            raise ValueError("Unknown HJBed key for this product or side")
        motion = self.motion[side]
        axes = _MOTOR.get(code, ())
        if motion.axes and code != 0x6E and axes != motion.axes:
            raise ValueError("HJBed motion changed without a same-side STOP")
        if reply := motion.step(axes, now_ms):
            notify(self.rx, reply)
        if code == 0x3C:
            self.light[side] = not self.light[side]
            notify(self.rx, _report(3, 1, bytes([0, self.light[side]])))

    def _alarm(self, data: bytes, notify: Notify) -> bool:
        if data.hex() == "6e2008050100009c":
            for record in self.alarms.values():
                notify(self.rx, _report(5, 1, record))
        elif data.startswith(bytes.fromhex("6e200d050101")) and len(data) == 13:
            slot, kind, hour, minute, mode, _ = data[6:-1]
            if not (
                1 <= slot <= 7
                and kind == 0
                and hour < 24
                and minute < 60
                and mode in (0x2E, 0x45, 0x46)
            ):
                raise ValueError("Invalid HJBed repeating alarm")
            self.alarms[slot] = data[6:-1]
        elif (
            data.startswith(bytes.fromhex("6e2008050201")) and len(data) == 8 and 1 <= data[6] <= 7
        ):
            self.alarms.pop(data[6], None)
        else:
            return False
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal:
            if name == "connect" and {"error": error, "detail": detail} == self.refusal:
                return "HJBed selects a Write characteristic even if it can send without response"
            if name in _REFUSED_CONTROLS and (error, detail) == _NO_SESSION:
                return "This control needs the session that failed GATT selection"
        if name == "fault:link_loss" and self.lost_during_motion and (error, detail) == _NO_SESSION:
            return "Link dropped during the second refresh; release could not use the ended session"
        if error == "ValueError":
            if not self.repeat and name == "alarm:repeat_unavailable" and detail == _NO_ALARM:
                return (
                    "BJRN has no static alarm capability even after a clock capability notification"
                )
            if (
                self.repeat
                and name == "alarm:single_unavailable"
                and detail == "Choose the single or repeating alarm operation for this product"
            ):
                return "FlexxLink RFRN offers repeating alarms only"
        return None


def _request(operation: str, **fields: object) -> dict[str, object]:
    return {"service": "hjbed.request", "data": {"operation": operation, **fields}}


def build(route: Route) -> Recipe | None:
    if route.variant == "hj_bedbjrn":
        service, tx, rx = _W1
    elif route.variant == "flexx_linkrfrn":
        service, tx, rx = _NORDIC
    else:
        return None
    if route.layout.get("services", {}).get(service) != [tx, rx]:
        return None
    properties = route.layout["properties"][tx]
    repeat = route.variant == "flexx_linkrfrn"
    bed = HJBed(tx=tx, rx=rx, properties=properties, compact=repeat, repeat=repeat)
    if bed.refusal:
        return Recipe(bed)
    alarm = _request(
        "repeat",
        alarm_id=1,
        action="memory_position1",
        local_time=[7, 30],
        weekdays={"tuple": list(range(7))},
        enabled=True,
    )
    extra = (
        {
            "alarm:repeat_set": alarm,
            "alarm:repeat_query": _request("query"),
            "alarm:repeat_delete": _request("delete", alarm_id=1),
            "alarm:repeat_empty": _request("query"),
            "alarm:single_unavailable": _request(
                "single", action="memory_position1", local_time=[7, 30]
            ),
        }
        if repeat
        else {"alarm:repeat_unavailable": alarm}
    )
    loss = route.receiver_options.get("link_loss", False)
    if loss:
        extra.update(
            {
                "fault:link_loss": method("hold_control", "hjbed_head_up", 1000),
                "fault:after_reconnect": method("move_head_up"),
            }
        )
    return Recipe(
        bed,
        lease_control="hjbed_head_up",
        renew=(1200, 800),
        stop_ms=1375,
        extra=extra,
        loss_after_ms=203 if loss else None,
    )
