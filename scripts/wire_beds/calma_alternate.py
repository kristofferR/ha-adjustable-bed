"""Calma 1.0.1 (3) connection-scan addendum, December 5, Q1 and Q2.

The advertised type selects the controller. The separate device-info reads
choose the CB25 framing and clock. Revisions, manufacturer, read denial,
link loss, configuration pages, stored values and reply timing are synthetic.
Only the CB25 variants report motor progress, simulated at 10 points/second.
"""

from __future__ import annotations

import asyncio
from datetime import datetime

from scripts.wire_calls import Description, method

from . import Notify, ReadDenied, Recipe, Route
from .calma import FLAT, RX, TX, Calma, alarm_action, fault_calls, supports, uart

BED_TYPES = ("calma",)
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_REVISION = "00002a28-0000-1000-8000-00805f9b34fb"
_MAKER = "00002a29-0000-1000-8000-00805f9b34fb"
_CB25 = {"cb25", "cb254202", "cb254257", "kneading", "f23"}
_KEEP = bytes.fromhex("5a0b00a5")
_CONFIG = bytes.fromhex("2a000005810901ffff00002225124b")
_NEXT_PAGE = bytes.fromhex("2a000005810902ffff00002225124b")
_SOFTWARE = bytes.fromhex("2a0000058200")


def _star(key: int) -> bytes:
    return b"\x5a\x01\x03\x10\x30" + bytes((key, 0xA5))


class Alternate(Calma):
    alarm_suffix = 0xA5

    def __init__(self, receiver: str, maker: bytes | None, *, denied: bool = False) -> None:
        super().__init__()
        self.receiver = receiver
        self.maker = maker
        self.revision = b"155"
        self.read_revision = self.read_maker = False
        self.refusal = (
            {
                "error": "BleakError",
                "detail": "Calma revision read denied",
                "read": _REVISION,
                "attempts": 1,
                "connect_only": True,
            }
            if denied
            else None
        )
        self.star = maker is not None and maker.lower() == b"star"
        self.alarms = receiver in {"cb25", "cb254202", "cb37"}
        self.last_move: tuple[int, bytes] | None = None
        self.positions = [29, 41, 17, 18, 23, 27]
        self.page_due = False
        self.retry_after = 0
        if receiver == "cb37":
            self.alarm = bytes(5)
            self.latched = True
            self.arrows = tuple(
                bytes.fromhex("aa0000010104") + bytes((key, 0, 0, 0)) for key in (1, 2, 4, 8)
            )
            self.release = bytes.fromhex("aa0000010200")
            self.flat = bytes.fromhex("aa000001030109")
            self.alarm_query = bytes.fromhex("2a000003810100")
        elif self.star or receiver == "elevate":
            first = 0x40 if receiver == "elevate" else 0
            self.arrows = tuple(_star(first + number) for number in range(4))
            self.release = _star(0x0F)
            self.flat = _star(0x46 if receiver == "elevate" else 0x10)
            self.alarm_query = bytes.fromhex("5ac000a5")
        else:
            self.flat = FLAT

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.read_revision = self.read_maker = False
            self.last_move = None
            self.page_due = False
        if action == "before" and self.page_due:
            raise ValueError("missing CB37 configuration page request")
        if action == "read":
            if uuid == _REVISION and self.receiver != "cb37" and not self.subscribed:
                if self.refusal:
                    raise ReadDenied(self.refusal["detail"])
                self.read_revision = True
                return self.revision
            if uuid == _MAKER and self.maker is not None and self.subscribed:
                self.read_maker = True
                return self.maker
            raise ValueError("unexpected Calma device information read")
        if action == "subscribe":
            self.retry_after = now_ms + 12000
        if action == "write" and uuid == TX and self.subscribed:
            if self.maker is not None and not self.read_maker:
                raise ValueError("missing CB25 manufacturer read")
            # The independent 12-second configuration retry can run during a latched move.
            if self.receiver == "cb37" and data in (_CONFIG, _NEXT_PAGE):
                if data == _CONFIG:
                    if not self.pending and now_ms < self.retry_after:
                        raise ValueError("early CB37 configuration retry")
                    self.expect(data)
                elif not self.page_due:
                    raise ValueError("unexpected CB37 configuration page")
                report = bytes.fromhex("aa000005810003") + data[6:7] + bytes(12)

                def deliver() -> None:
                    self.page_due = data == _CONFIG
                    notify(RX, report)

                if data == _CONFIG and now_ms < self.retry_after:
                    # Only the startup response waits for the clock and revision requests.
                    asyncio.get_running_loop().call_later(0.35, deliver)
                else:
                    deliver()
                return b""
        return super().respond(action, uuid, data, now_ms, notify)

    def subscribe(self, notify: Notify) -> None:
        if self.receiver == "cb37":
            self.pending = [_CONFIG, "clock", _SOFTWARE, "clock", self.alarm_query]
            return
        if not self.read_revision:
            raise ValueError("missing Calma software revision")
        if self.receiver == "elevate":
            self.pending = [_KEEP]
            return
        self.pending = [_KEEP, "clock"] if self.star else ["clock"]
        if self.alarms:
            self.pending.append(self.alarm_query)
        self.report_motion(0, notify)
        if self.receiver == "cb254257":
            notify(RX, bytes.fromhex("5abc1002000000"))
        if self.receiver == "kneading":
            notify(RX, bytes.fromhex("a50f000101020258"))

    def report_motion(self, now_ms: int, notify: Notify) -> None:
        if self.receiver not in _CB25:
            return
        if self.last_move is not None:
            previous_ms, key = self.last_move
            motor, direction = divmod(self.arrows.index(key), 2)
            travel = (now_ms - previous_ms) // 100
            value = self.positions[motor] + (-travel if direction else travel)
            self.positions[motor] = max(0, min(100, value))
        self.last_move = (now_ms, self.held) if self.held else None
        report = bytearray(18)
        report[:2] = b"\xa5\x0d"
        for offset, value in zip((4, 6, 8, 10, 5, 7), self.positions, strict=True):
            report[offset] = value
        report[17] = int(self.held is not None)
        notify(RX, bytes(report))

    def _clock(self, data: bytes) -> bool:
        if self.receiver == "elevate":
            return False
        if self.receiver == "cb37":
            if not data.startswith(bytes.fromhex("aa0000030108")) or len(data) != 14:
                return False
            year, month, weekday, day, hour, minute, second = data[6:13]
            year += 2000
        else:
            star = (
                self.star
                or not self.alarms
                or (self.receiver == "cb254202" and 150 <= int(self.revision) <= 199)
            )
            if star:
                if (
                    not data.startswith(b"\x5a\x14\x07")
                    or not data.endswith(b"\xa5")
                    or len(data) != 11
                ):
                    return False
                data = data[2:-1]
            if len(data) != 8 or data[0] != 7:
                return False
            year, month, weekday, day, hour, minute, second = data[1:]
            # The app and the builder each subtract 2000 before low-byte coercion.
            year = 2000 + ((year + 2000) & 255)
        return datetime(year, month, day, hour, minute, second).isoweekday() == weekday

    def _set_cb37(self, data: bytes) -> None:
        if len(data) != 14 or data[6] or data[12:] != b"\0\0":
            raise ValueError("invalid CB37 alarm slot or padding")
        wake, repeat, enabled, hour, minute = data[7:12]
        if (
            enabled > 1
            or hour >= 24
            or minute >= 60
            or wake > 9
            or (not enabled and (wake, repeat, hour, minute) != (9, 0, 0, 0))
        ):
            raise ValueError("invalid CB37 alarm")
        self.alarm = bytes((repeat, 0, enabled, hour, minute))
        self.pending = [self.alarm_query]

    def alarm_report(self) -> bytes:
        if self.receiver == "cb37":
            return bytes.fromhex("aa000003810000") + self.alarm + bytes(3)
        return super().alarm_report() + (bytes(8) if self.receiver == "cb254202" else b"")

    def write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        clock = self._clock(data)
        expected = bool(self.pending)
        self.expect("clock" if clock else data)
        if clock:
            if not expected and self.alarms:
                self.pending = [self.alarm_query]
        elif data == _KEEP and expected:
            return
        elif data == _SOFTWARE and self.receiver == "cb37":
            notify(RX, bytes.fromhex("aa0000058200") + self.revision.ljust(13))
        elif data == self.flat:
            if self.receiver in _CB25 and not expected:
                self.pending = [self.flat, self.flat, self.release]
        elif data == self.release and expected:
            return
        elif self.alarms and data == self.alarm_query:
            notify(RX, self.alarm_report())
        elif self.receiver == "cb37" and data.startswith(bytes.fromhex("aa0000030208")):
            self._set_cb37(data)
        elif self.receiver in {"cb25", "cb254202"} and data.startswith(b"\x07\x05"):
            self.set_alarm(data)
        else:
            raise ValueError("unexpected Calma alternate key")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.refusal:
            if (
                name == "connect"
                and not declared
                and (error, detail) == (self.refusal["error"], self.refusal["detail"])
            ):
                return "The required software revision read was denied before subscription."
            return None
        if not declared and error == "ServiceValidationError":
            if (
                name == "memory_recall_1"
                and detail == "Contract Test Bed does not support memory presets."
            ):
                return "Calma's memory recall requires CB24 Dot."
            if (
                name == "memory_program_1"
                and detail == "Contract Test Bed does not support saving memory presets."
            ):
                return "Calma's memory save requires CB24 Dot."
            if (
                self.receiver == "elevate"
                and name == "sync_clock"
                and detail == "Contract Test Bed does not support sync clock."
            ):
                return "Elevate does not implement Calma clock calibration."
        return super().intended(name, error, detail, declared=declared)


def build(route: Route) -> Recipe | None:
    options = route.receiver_options
    receiver = options.get("receiver")
    if not uart(route) or receiver not in _CB25 | {"elevate", "cb37"}:
        return None
    if receiver != "cb37" and not supports(route, _INFO, _REVISION, "read"):
        return None
    maker = None
    if receiver in _CB25 and _MAKER in route.layout["services"][_INFO]:
        if not supports(route, _INFO, _MAKER, "read"):
            return None
        maker = options.get("manufacturer", "OKIN").encode("latin-1")
    bed = Alternate(receiver, maker, denied=options.get("deny_revision", False))
    if bed.refusal:
        return Recipe(bed)
    observe = ()
    after = {}
    if receiver in _CB25:
        observe = ("motor_position_percent", "motion_stopped")
        if receiver == "cb254257":
            after["preset_flat"] = ("model", "motor_count")
        elif receiver == "kneading":
            after["preset_flat"] = ("kneading",)
    if receiver == "cb37":
        observe = ("configuration_pages", "configuration_complete", "software_revision")
    extra: dict[str, Description] = {}
    if bed.alarms:
        extra.update({"alarm:anti_snore": alarm_action(True), "alarm:disable": alarm_action(False)})
    loss = receiver == "cb25" and bed.star
    if loss:
        extra.update(fault_calls())
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        bed,
        observe_after_notify=observe,
        observe_after=after,
        renew=(1200, 800),
        lease_control="motor_1_out",
        extra=extra,
        loss_after_ms=145 if loss else None,
    )
