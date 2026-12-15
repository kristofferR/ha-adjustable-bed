"""Hush Base 1.0.5 receiver, L400 and restored NXZ200.

Sources: s06 continuation 001 SEMANTICS and COMMON-REPLIES for L400,
attempt 002 product object 022 and s03 continuation 002 for restored NXZ200.
s01 continuation 002 supplies transport and alarm record parsing, and s02
continuation 002 supplies motor release. GATT arrangements, notification
delivery times and repeat-alarm storage are synthetic. Neither route's
controls consume measured motor feedback, so the model tracks active keys
and release without emitting positions. The capture uses finite movement
probes because the integration exposes no renewable hold on these routes.
The L400 drop retires the synthetic held key; physical behavior on link loss
is unverified.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import cover, method

from . import FiniteProbe, Notify, Recipe, Route

_NORDIC = (
    "6e400001-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "6e400003-b5a3-f393-e0a9-e50e24dcca9e",
)
_W1 = (
    "0000fee9-0000-1000-8000-00805f9b34fb",
    "d44bc439-abfd-45a2-b575-925416129600",
    "d44bc439-abfd-45a2-b575-925416129601",
)
_REFUSAL = {"error": "ValueError", "detail": "No supported writable Casper Base service"}
_REFUSED_CONTROLS = {
    *(
        f"{axis}_{action}"
        for axis in ("head", "back", "legs", "feet")
        for action in ("up", "down", "stop")
    ),
    "stop_all",
    "preset_flat",
    *(f"memory_{action}_{slot}" for action in ("program", "recall") for slot in (1, 2, 3)),
    *(f"massage_timer_{minutes}" for minutes in (10, 20, 30)),
    *(
        f"cover:{axis}_{action}"
        for axis in ("back", "legs", "head")
        for action in ("open", "close", "stop")
    ),
    *(f"stop:{axis}_{action}" for axis in ("back", "legs", "head") for action in ("open", "close")),
    *(
        f"button:casper_{key}"
        for key in (
            "massageheadinstensitystrengthen",
            "massagefootinstensitystrengthen",
            "massagemodechange",
            "massagemodealloff",
            "tvposition",
            "tvposition_save",
            "zerogravity",
            "zerogravity_save",
            "loungeposition",
            "loungeposition_save",
            "antisnoring",
            "antisnoring_save",
        )
    ),
}
_PRESETS = {0x31, 0x2E, 0x45, 0x46, 0x2B, 0x66, 0x69}
_L400_EXTRA = {0x2C, 0x2D, 0x2F, 0x30, 0x58, 0x59, 0x64, 0x65, 0x48, 0x5E, 0x5F, 0x63, 0x61}
_ALARM_MODES = {0x2E, 0x45, 0x46}


def _checked(data: bytes) -> bool:
    return data[0] == 0x6E and sum(data[:-1]) & 255 == data[-1]


class HushBase:
    loss_deadline_ms = 314
    loss_write_count = 2

    def __init__(
        self,
        *,
        compact: bool,
        tx: str,
        rx: str,
        properties: list[str],
        l400: bool,
        movement_link_loss: bool = False,
    ) -> None:
        self.tx, self.rx = tx, rx
        self.refusal = None if "write" in properties else _REFUSAL
        self.l400 = l400
        self.movement_link_loss = movement_link_loss
        self.lost_moving = False
        self.startup = (
            ("00", "01", "01", "01")
            if compact
            else (
                "6e02010071",
                "6e08010178",
                "6e0a000179",
                "6e15010185",
            )
        )
        self.compact = compact
        self.subscribed = False
        self.stage = 0
        self.last_write = -100
        self.active_key: int | None = None
        self.alarm_low: int | None = None
        self.countdown: tuple[int, int] | None = None
        self.alarms: dict[int, bytes] = {}
        self.calendar: datetime | None = None
        self.light_seconds = 300
        self.light_color = (255, 255, 255)
        self.light_on = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in {"before", "disconnect"}:
            if action == "disconnect" and self.movement_link_loss and self.active_key == 0x24:
                self.active_key = None
                self.movement_link_loss = False
                self.lost_moving = True
            if self.active_key is not None or self.alarm_low is not None:
                raise ValueError("Hush command ended without release or a complete alarm")
            if action == "disconnect":
                self.subscribed = False
                self.stage, self.last_write = 0, -100
            return b""
        if action == "subscribe" and uuid == self.rx and not self.refusal:
            self.subscribed = True
            return b""
        if action != "write" or uuid != self.tx or not self.subscribed:
            raise ValueError("Unexpected Hush GATT operation")
        if now_ms - self.last_write < 100:
            raise ValueError("Hush writes require a 100 ms tick")
        if self.stage < len(self.startup):
            if data.hex() != self.startup[self.stage]:
                raise ValueError("Unexpected Hush startup sequence")
            if self.stage == 1:
                notify(self.rx, bytes.fromhex("6e09010078"))
            if self.stage == 2 and self.l400:
                notify(self.rx, bytes.fromhex("6e0e00037f"))
            self.stage += 1
        else:
            self._apply(data, notify)
        self.last_write = now_ms
        return b""

    def _apply(self, data: bytes, notify: Notify) -> None:
        if self.alarm_low is not None and not (
            len(data) == 5 and data[:2] == b"\x6e\x06" and _checked(data)
        ):
            raise ValueError("Hush alarm requires the high frame immediately after low")
        if len(data) == 5 and _checked(data) and self.l400:
            if data[:2] == b"\x6e\x05" and data[3] == 0:
                self.alarm_low = data[2]
                return
            if data[:2] == b"\x6e\x06":
                self._countdown(data[2], data[3], notify)
                return
            if data[:2] == b"\x6e\x0b":
                seconds = int.from_bytes(data[2:4], "big")
                if seconds != 0xFFFF and not 1 <= seconds <= 900:
                    raise ValueError("Invalid Hush light timer")
                self.light_seconds = 0 if seconds == 65535 else seconds
                return
        if (
            self.l400
            and len(data) == 10
            and data[:3] == b"\x6e\x0c\xff"
            and (data[5:7] == b"\x6e\x0d" and _checked(data[:5]) and _checked(data[5:]))
        ):
            self.light_color = (data[3], data[7], data[8])
            self.light_on = True
            return
        if len(data) >= 8 and data[:2] == b"\x6e\x20" and data[2] == len(data) and _checked(data):
            if data[3:6] == b"\x08\x03\x01" and len(data) == 13:
                year, month, day, hour, minute, second = data[6:12]
                self.calendar = datetime(1970 + year, month, day, hour, minute, second)
                return
            if not self.l400 and self._repeat_alarm(data, notify):
                return
        if self.compact and len(data) == 1:
            self._control(data[0])
        elif not self.compact and len(data) == 5 and data[:3] == b"\x6e\x01\x00" and _checked(data):
            self._control(data[3])
        else:
            raise ValueError("Invalid Hush frame")

    def _control(self, code: int) -> None:
        if code == 0x6E:
            self.active_key = None
        elif code in {0x24, 0x25, 0x26, 0x27} or self.l400 and code in {0x41, 0x42, 0x4C, 0x4E}:
            if self.active_key not in (None, code):
                raise ValueError("Hush control changed without STOP")
            self.active_key = code
        elif self.active_key is not None:
            raise ValueError("Hush held control requires STOP")
        elif self.l400 and code == 0x75:
            self.light_on = False
        elif code not in _PRESETS and not (self.l400 and code in _L400_EXTRA):
            raise ValueError(f"Action {code:02x} unavailable on this Hush product")

    def _countdown(self, high: int, mode: int, notify: Notify) -> None:
        if self.alarm_low is None:
            raise ValueError("Hush alarm high frame arrived before low")
        minutes = (high << 8) | self.alarm_low
        if minutes == 0 and mode == 0:
            self.countdown = None
            frame = "6e07010278"
        elif 1 <= minutes <= 1440 and mode in _ALARM_MODES | {0x2F, 0x30, 0x58, 0x59}:
            self.countdown = (minutes, mode)
            frame = "6e07010177"
        else:
            raise ValueError("Invalid Hush countdown")
        self.alarm_low = None
        notify(self.rx, bytes.fromhex(frame))

    def _repeat_alarm(self, data: bytes, notify: Notify) -> bool:
        if data.hex() == "6e2008050100009c":
            for fields in self.alarms.values():
                payload = b"\x6e\x20\x0d\x05\x01\x02" + fields
                notify(self.rx, payload + bytes([sum(payload) & 255]))
        elif data[3:6] == b"\x05\x01\x01" and len(data) == 13:
            fields = data[6:12]
            slot, _, hour, minute, mode, _ = fields
            if not (1 <= slot <= 7 and hour < 24 and minute < 60 and mode in _ALARM_MODES):
                raise ValueError("Invalid Hush repeat alarm")
            self.alarms[slot] = fields
        elif data[3:6] == b"\x05\x02\x01" and len(data) == 8:
            self.alarms.pop(data[6], None)
        else:
            return False
        return True

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_moving
            and (error, detail)
            == (
                "ConnectionError",
                "Hush operation belongs to a previous connection",
            )
        ):
            return "The L400 tap lost its connection after two back-up writes."
        if self.refusal:
            if name == "connect" and {"error": error, "detail": detail} == self.refusal:
                return "Hush discovery requires the configured characteristic to advertise write"
            if name in _REFUSED_CONTROLS and (error, detail) == (
                "ConnectionError",
                "Hush operation lost its physical connection",
            ):
                return "The write-property check left no admitted Hush connection"
        if (
            self.l400
            and name == "alarm:repeat_unavailable"
            and (error, detail)
            == (
                "ValueError",
                "This bed has no repeating alarm",
            )
        ):
            return "L400 index 46 has repeat-alarm flag off48=false"
        if (
            self.l400
            and name == "light:strip_unavailable"
            and (error, detail) == ("ValueError", "This bed has no color light")
        ):
            return (
                "L400 index 46 exposes ordinary light (off38=true) without RGB strip (off3c=false)"
            )
        if (
            not self.l400
            and name == "alarm:invalid_mode"
            and (error, detail)
            == (
                "ValueError",
                "Choose an alarm position this bed offers",
            )
        ):
            return "TVPosition is absent from the restored NXZ200 alarm list"
        if (
            not self.l400
            and name in {"head_up", "head_down"}
            and (error, detail)
            == (
                "ValueError",
                "Action unavailable for the selected product",
            )
        ):
            return "Restored NXZ200 has back and legs, with no pillow controls"
        return None


def _request(operation: str, **fields: object) -> dict[str, object]:
    return {"service": "hush_base.request", "data": {"operation": operation, **fields}}


def build(route: Route) -> Recipe | None:
    if route.variant not in {"hushl400", "nisconxz200"}:
        return None
    l400 = route.variant == "hushl400"
    service, tx, rx = _NORDIC if l400 else _W1
    if route.layout.get("services", {}).get(service) != [tx, rx]:
        return None
    properties = route.layout["properties"][tx]
    loss = l400 and route.receiver_options.get("movement_link_loss") is True
    bed = HushBase(
        compact=l400, tx=tx, rx=rx, properties=properties, l400=l400, movement_link_loss=loss
    )
    if bed.refusal:
        return Recipe(bed)
    extra = {"clock:sync": _request("time_sync")}
    if l400:
        extra.update(
            {
                "alarm:set": _request("alarm", hour=3, minute=0, mode="AntiSnoring", enabled=True),
                "alarm:cancel": _request("alarm_cancel"),
                "alarm:repeat_unavailable": _request("repeat_query"),
                "light:color": _request("light_rgb", rgb=[1, 127, 254]),
                "light:timer": _request("light_seconds", value=900),
                "light:off": _request("light_off"),
                "light:strip_unavailable": _request("rgb_power", enabled=True),
            }
        )
    else:
        extra.update(
            {
                "alarm:invalid_mode": _request(
                    "repeat_alarm", hour=7, minute=30, mode="TVPosition", enabled=True
                ),
                "alarm:repeat_set": _request(
                    "repeat_alarm",
                    hour=7,
                    minute=30,
                    mode="AntiSnoring",
                    enabled=True,
                    days=[0, 1, 2, 3, 4],
                ),
                "alarm:repeat_query": _request("repeat_query"),
                "alarm:repeat_delete": _request("repeat_delete", slot=1),
                "alarm:repeat_empty": _request("repeat_query"),
            }
        )
    if loss:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back"] = method("move_back_down")
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        extra=extra,
        finite=FiniteProbe(cover("back", "open"), 375, 475),
        loss_after_ms=260 if loss else None,
    )
