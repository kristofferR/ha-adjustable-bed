"""GM Control 4.6.6 (46600), com.desarketing.gmmotor, report-repair-sol-001.

The round-two accepted report's variants-016 (KBRN) and -021 (empty fallback),
CONTROL_BUILDER_VECTORS, CATALOG_MENU_VECTORS, CATALOG_ALARM_VECTORS, LIFECYCLE
and P1 notification vectors describe the framed W5 exchange. GATT properties,
reply timing, raw motor indices, initial values, travel, stored alarm contents
and the dropped link and missing capability reply are synthetic. Motor reports
exercise indexed status only. No physical axis mapping or speed is implied.

P2 compatibility only: preserve the MM role conflict and the existing SXB
requests per GATT_TABLES_WORK and SLEEP_BUILDER_VECTORS. No sensor data.
"""

from __future__ import annotations

import json
from datetime import datetime

from scripts.wire_calls import method

from . import FiniteProbe, Notify, Recipe, Route
from ._richmat_layouts import ALL_OFF

BED_TYPES = ("gmmotor", "gmmotor_sleep_mm", "gmmotor_sleep_sxb")
_SERVICE = "0000e0ff-3c17-d293-8e48-14fe2e4da212"
_WRITE = "00000002-3c17-d293-8e48-14fe2e4da212"
_NOTIFY = "00000003-3c17-d293-8e48-14fe2e4da212"

_EXIT = bytes.fromhex("6e02010071")
_EPOCH = bytes.fromhex("6e200c080201")
_CALENDAR = bytes.fromhex("6e200d080301")
_CLOCK = bytes.fromhex("6e08010178")
_LIGHT = bytes.fromhex("6e0a000179")
_LIST = bytes.fromhex("6e2008050100009c")
# KBRN detailsPageDisplayList, grouped by gesture. Only sustained keys repeat.
_MOTION = {0x24: (1, 1), 0x25: (1, -1), 0x5B: (2, 1), 0x5C: (2, -1), 0x26: (3, 1), 0x27: (3, -1)}
_SHORT = {0x31, 0x00, 0x4C, 0x3C, 0x4E, 0x5E, 0x48, 0x5F, 0x63, 0x61}
_RECALL = {0x58, 0x46, 0x45, 0x2E, 0x2F}
_SAVE = {0x64, 0x69, 0x66, 0x2B, 0x2C}
# KBRN alarmList has its own mode values, independent of the gesture opcodes.
_ALARM_MODES = {88, 69, 70, 46, 47}


def _report(category: int, subtype: int, payload: bytes) -> bytes:
    body = bytes((0x6E, 0x20, 7 + len(payload), category, subtype, 2)) + payload
    return body + bytes((sum(body) & 0xFF,))


class GMControl:
    # The synthetic link drops after tick one. The next tick sees a closed session.
    loss_deadline_ms = 207

    def __init__(self, *, kbrn: bool, link_loss: bool = False) -> None:
        self.kbrn = kbrn
        self.link_loss = link_loss
        self.subscribed = False
        self.pending: list[bytes] = []
        self.held: int | None = None
        self.positions = {1: 300, 2: 600, 3: 900}  # Hundredths of a raw angle unit.
        self.last_ms = 0
        self.alarms: dict[int, bytes] = {}
        self.lost_moving = False
        self.missed_clock = False
        self.clock_ready = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.pending or self.held is not None:
                raise ValueError("unfinished GM setup, clock pair or key release")
            return b""
        if action == "disconnect":
            self.lost_moving = self.link_loss and self.held == 0x24
            self.held = None
            self.subscribed = self.clock_ready = False
            return b""
        if action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
            self.last_ms = now_ms - 100
            self.pending = (
                [_EXIT, _EPOCH, _CALENDAR, _CLOCK, _LIGHT] if self.kbrn else [_EXIT, _CLOCK, _LIGHT]
            )
            return b""
        if action != "write" or uuid != _WRITE or not self.subscribed:
            raise ValueError("unexpected GM Control GATT operation")
        if len(data) < 5 or data[0] != 0x6E or sum(data[:-1]) & 0xFF != data[-1]:
            raise ValueError("invalid GM Control frame or checksum")
        if now_ms - self.last_ms < 100:
            raise ValueError("GM Control writes require 100 ms spacing")
        if self.held is not None and data[1] != 1:
            raise ValueError("GM key requires release")
        if not self.pending:
            if self.kbrn and data.startswith(_EPOCH):
                self.pending = [_EPOCH, _CALENDAR]
            elif data == _CLOCK:
                self.pending = [_CLOCK, _LIGHT]
        if self.pending:
            self._setup(data, notify)
            self.pending.pop(0)
        else:
            self._write(data, now_ms, notify)
        self.last_ms = now_ms
        return b""

    def _setup(self, data: bytes, notify: Notify) -> None:
        expected = self.pending[0]
        size = {_EPOCH: 12, _CALENDAR: 13}.get(expected, len(expected))
        if len(data) != size or not data.startswith(expected):
            raise ValueError("wrong GM Control setup or clock order")
        if expected == _CALENDAR:
            year, month, day, hour, minute, second = data[6:12]
            datetime(1970 + year, month, day, hour, minute, second)
        elif expected == _CLOCK:
            if self.lost_moving and not self.missed_clock:
                self.missed_clock = True
            else:
                self.clock_ready = True
                notify(_NOTIFY, bytes.fromhex("6e09010078"))
        elif expected == _LIGHT:
            notify(_NOTIFY, bytes.fromhex("6e0e00037f"))

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if data[1] == 1 and len(data) == 5:
            self._key(data[2], data[3], now_ms, notify)
        elif self.kbrn and data[1] == 0x0B and len(data) == 5:
            # Requests use big-endian seconds. Reports use a minute/second pair.
            seconds = int.from_bytes(data[2:4], "big")
            if not 1 <= seconds <= 900:
                raise ValueError("expected a finite GM light timer")
            notify(_NOTIFY, _report(4, 2, bytes((0, *divmod(seconds, 60)))))
        elif self.kbrn and self.clock_ready and data[1:2] == b"\x20" and data[3] == 5:
            self._alarm(data, notify)
        else:
            raise ValueError(f"unexpected GM Control write {data.hex()}")

    def _key(self, side: int, code: int, now_ms: int, notify: Notify) -> None:
        if side != (1 if self.kbrn else 0):
            raise ValueError("wrong GM Control side")
        if self.held is not None and code != 0x6E and not (code == self.held and code in _MOTION):
            raise ValueError("GM key changed before release")
        if self.held in _MOTION:
            index, direction = _MOTION[self.held]
            updated = self.positions[index] + direction * (now_ms - self.last_ms)
            self.positions[index] = min(25500, max(0, updated))
        if code == 0x6E:
            report_key, self.held = self.held, None
        elif code == ALL_OFF or self.kbrn and (code in _MOTION or code in _SHORT):
            report_key = self.held = code
        elif self.kbrn and code in _RECALL | _SAVE:
            return  # The combined short/long gesture has no release callback.
        else:
            raise ValueError("key absent from the selected GM Control catalog")
        if report_key in _MOTION:
            index, _ = _MOTION[report_key]
            notify(_NOTIFY, _report(1, 3, bytes((index, 2, self.positions[index] // 100))))

    def _alarm(self, data: bytes, notify: Notify) -> None:
        if data == _LIST:
            for record in self.alarms.values():
                notify(_NOTIFY, _report(5, 1, record))
        elif data.startswith(bytes.fromhex("6e2008050201")) and len(data) == 8:
            self.alarms.pop(data[6], None)
        elif data.startswith(bytes.fromhex("6e200d050101")) and len(data) == 13:
            slot, repeat, hour, minute, mode, status = data[6:12]
            if repeat or hour >= 24 or minute >= 60 or mode not in _ALARM_MODES or status != 1:
                raise ValueError("invalid KBRN repeating alarm")
            self.alarms[slot] = data[6:12]
        else:
            raise ValueError("unexpected GM alarm request")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not self.kbrn
            and not declared
            and name == "sync_clock"
            and (error, detail) == ("ValueError", "This bed model has no alarms")
        ):
            return "The empty GM Control fallback has no alarm choices for clock sync."
        if (
            declared
            and self.lost_moving
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "GM Control session is not ready")
        ):
            return "The link dropped between sustained writes. Release cannot use the closed link."
        if (
            declared
            and self.missed_clock
            and name == "alarm:missing_reply"
            and (error, detail)
            == ("ValueError", "GM Control action requires a live clock_capability reply")
        ):
            return "The replacement link has not answered its clock query yet."
        return None


class _Compatibility:
    """Validate only the original P2 probes. A dual-role MM writer cannot also notify."""

    def __init__(self, *, refused: bool) -> None:
        self.refusal = (
            {
                "error": "ValueError",
                "detail": "GM Control sleep module lacks its selected write/notify pair",
            }
            if refused
            else None
        )
        self.next_id = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            return b""
        if self.refusal:
            raise ValueError("unexpected traffic on refused MM layout")
        if action == "subscribe" and uuid == _NOTIFY and self.next_id == 0:
            self.next_id = 1
            return b""
        if action != "write" or uuid != _WRITE or not 1 <= self.next_id <= 4:
            raise ValueError("unexpected SXB exchange")
        length = len(data) - 14
        header = bytes((0, self.next_id, 1, 0, length + 7, 0, 0, 17, 3, 67, 85, 68, length, 0))
        request = json.loads(data[14:])
        if (
            data[:14] != header
            or request["id"] != self.next_id
            or request["cmd"] != ("s_part", "s_time", "s_time", "q_realtime")[self.next_id - 1]
        ):
            raise ValueError("wrong SXB envelope or command order")
        self.next_id += 1
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal:
            if (
                not declared
                and name == "connect"
                and self.refusal == {"error": error, "detail": detail}
            ):
                return "MM selects both characteristics as writers, leaving no separate notification role."
            if (
                declared
                and name in {"sync_clock", "switch:gmmotor_sleep_live=on"}
                and (error, detail)
                == (
                    "ConnectionError",
                    "GM Control sleep session is not ready",
                )
            ):
                return "The refused MM session cannot write."
        return None


def _request(operation: str, **fields: object) -> dict[str, object]:
    return {"service": "gmmotor.request", "data": {"operation": operation, **fields}}


def build(route: Route) -> Recipe | None:
    if route.variant not in (None, "auto") or route.layout.get("services") != {
        _SERVICE: [_WRITE, _NOTIFY]
    }:
        return None
    props = route.layout.get("properties", {})
    tx, rx = props.get(_WRITE, []), props.get(_NOTIFY, [])
    if "notify" not in rx:
        return None
    if route.bed_type == "gmmotor_sleep_mm":
        if "write-without-response" in tx and "write-without-response" in rx:
            return Recipe(_Compatibility(refused=True))
        return None
    if "write" not in tx:
        return None
    if route.bed_type == "gmmotor_sleep_sxb":
        return Recipe(_Compatibility(refused=False), blocked_hold=True)
    if route.bed_type != "gmmotor" or "notify" in tx:
        return None
    product = route.entry_data.get("product_type", "bed")
    side = route.entry_data.get("gmmotor_side", "left")
    if product in ("bed", "") and side == "left":
        return Recipe(GMControl(kbrn=False), blocked_hold=True)
    if (product, side) != ("KBRN", "right"):
        return None

    loss = route.receiver_options.get("link_loss", False)
    move = method("hold_control", "gm_3", 1000)
    extra = {
        "head:sub_tick": method("hold_control", "gm_3", 99),
        "light:timeout": _request("light_timeout", value=62),
        "alarm:set": _request(
            "repeat_alarm",
            slot=5,
            mode="deviceFunctionItemTVPosition",
            hour=6,
            minute=45,
            enabled=True,
            status=1,
        ),
    }
    if loss:
        extra.update(
            {
                "fault:link_loss": move,
                "alarm:missing_reply": _request("repeat_query"),
                "menu:refresh": _request("refresh"),
                "fault:after_reconnect": method("hold_control", "gm_3", 100),
            }
        )
    extra.update(
        {
            "alarm:query": _request("repeat_query"),
            "alarm:delete": _request("repeat_delete", slot=5),
            "alarm:empty": _request("repeat_query"),
        }
    )
    return Recipe(
        GMControl(kbrn=True, link_loss=loss),
        finite=FiniteProbe(move, expire_ms=585, stop_ms=350),
        loss_after_ms=150 if loss else None,
        extra=extra,
    )
