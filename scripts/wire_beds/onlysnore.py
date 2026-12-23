"""Snore Monitor 2.3.8 (202), com.okin.sleepMonitor.onlySnore, BED P1.

E6–E11 and E17 (ONLYSNORE-238-A001) give the control flags, alarm formats,
queries and parsed fields. Identity, initial state, massage steps, persistence,
reply timing, two missed status reports and loss during a hold are synthetic.
Only direct bed controls are modeled. No motor feedback or side byte is known.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_VERSIONS = {
    "00002a26-0000-1000-8000-00805f9b34fb": b"1.2",
    "00002a27-0000-1000-8000-00805f9b34fb": b"BED",
}
_STOP = bytes.fromhex("0502000000000000")
_SAVE_STOP = bytes.fromhex("050200000000000f")
_DEMO_STOP = bytes.fromhex("020b0001")
_BACK_UP = bytes.fromhex("0502000000010000")
# Four packed key bytes. The trailing 00 and program flag are separate.
_MOTORS = {1 << bit for bit in range(8)} | {0x40000000, 0x80000000}
_PROGRAMMABLE = {0x1000, 0x2000, 0x4000, 0x8000, 0x010000, 0x040000}
_UTILITIES = {0x020000, 0x0100, 0x02000000, 0x10000000, 0x0200, 0x0400, 0x0800}
_KEYS = _MOTORS | _PROGRAMMABLE | _UTILITIES | {0x08000000}  # Flat is recall only.


class Receiver:
    loss_write_count = 2
    loss_deadline_ms = 414  # Two 7 + 150 ms refreshes, then the 100 ms cleanup wait.

    def __init__(
        self,
        versions: dict[str, bytes],
        *,
        triple: bool = False,
        silent_start: bool = False,
        active_start: bool = False,
    ) -> None:
        self.versions = versions
        self.triple = triple
        self.silent_start = silent_start
        self.missed = 0
        self.subscribed = False
        self.held: bytes | None = None
        self.pressed_at = 0
        self.lost_hold = False
        # parser_vectors status_1/status_2, alarm_unset and alarm_reply.
        self.status = bytearray.fromhex(
            "a50b000059020304060000000000000107000006"
            if active_start
            else "a50b000000000100010000000000000001000000"
        )
        self.alarms = [bytes.fromhex("a50c080000000000000100")]
        if triple:
            self.alarms.extend(
                (bytes.fromhex("a50d080000000000000000"), bytes.fromhex("a50e08007f05071e000101"))
            )

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != (_INFO if action == "read" else _SERVICE):
            raise ValueError("Wrong Snore Monitor service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_hold = self.held == _BACK_UP
            self.subscribed = False
            self.held = None
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif not self.subscribed:
            raise ValueError("Snore Monitor requires a BED subscription")
        elif action == "before":
            if self.held is not None:
                raise ValueError("Missing BED release before next command")
        elif action == "read" and uuid in self.versions:
            return self.versions[uuid]
        elif action == "write" and uuid == _WRITE:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"Unexpected BED {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.held is not None:
            release = _DEMO_STOP if self.held[0] == 2 else (_SAVE_STOP if self.held[-1] else _STOP)
            if data == release:
                self.held = None
                return
            if data == self.held:
                return
            if (
                self.held[:2] == b"\x05\x02"
                and int.from_bytes(self.held[2:6], "big") in _PROGRAMMABLE
                and data == self.held[:-1] + b"\x0f"
                and now_ms - self.pressed_at >= 5500
            ):
                self.held = data
                return
            raise ValueError("Changed BED key or wrong release while held")

        if data in (_STOP, _DEMO_STOP):
            return
        if len(data) == 8 and data[:2] == b"\x05\x02":
            key = int.from_bytes(data[2:6], "big")
            if key not in _KEYS or not (
                data[6:] == b"\x00\x00" or (key in _PROGRAMMABLE and data[6:] == b"\x00\x0f")
            ):
                raise ValueError("Invalid BED key or program flag")
            self.held, self.pressed_at = data, now_ms
            if key == 0x0100:
                self.status[4:6] = b"\x59\x02"
            elif key == 0x02000000:
                self.status[4:6] = b"\x00\x00"
            elif key == 0x0200:
                timer = int.from_bytes(self.status[4:6], "little")
                step = (timer + 599) // 600
                self.status[4:6] = (step % 3 * 600 + 1).to_bytes(2, "little")
            elif key == 0x10000000:
                self.status[6] = self.status[6] % 4 + 1
            elif key in (0x0800, 0x0400):
                i = 7 if key == 0x0800 else 8
                # Raw 4 and 6 both represent the highest intensity, which wraps to zero.
                self.status[i] = {0: 1, 1: 3, 3: 4, 4: 0, 6: 0}[self.status[i]]
        elif data == b"\x00\xa0":
            notify(_NOTIFY, bytes.fromhex("a50a080000000000") + bytes([len(self.alarms)]))
        elif data == b"\x00\xb0":
            if self.silent_start and self.missed < 2:
                self.missed += 1
            else:
                notify(_NOTIFY, bytes(self.status))
        elif data in (b"\x00\xc0", b"\x00\xd0", b"\x00\xe0"):
            slot = (data[1] - 0xC0) // 16
            if slot >= len(self.alarms):
                raise ValueError("Unavailable BED alarm slot")
            notify(_NOTIFY, self.alarms[slot])
        elif len(data) == 3 and data[:2] in (b"\x01\xb2", b"\x01\xb5") and data[2] in (0, 1):
            bit = 2 if data[1] == 0xB2 else 4
            self.status[19] = (self.status[19] & ~bit) | (bit * data[2])
        elif len(data) == 7 and data[:2] == b"\x02\x0b" and data[4:] == b"\x01\x00\x00":
            mode, level = data[2:4]
            if mode == 2 and level in (1, 3, 6):
                self.held = data
            elif (mode, level) == (0, 0) or (mode == 1 and level in (1, 3, 6)):
                self.status[15:17] = data[2:4]
            else:
                raise ValueError("Invalid BED intervention")
        elif data[:2] == b"\x07\x04" and len(data) == 9:
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(1900 + year, month + 1, day, hour, minute, second).weekday() != weekday:
                raise ValueError("Invalid BED weekday")
        elif data[:1] == b"\x07":
            self._set_alarm(data)
        else:
            raise ValueError(f"Unknown BED frame {data.hex()}")

    def _set_alarm(self, data: bytes) -> None:
        if len(data) != (10 if self.triple else 9):
            raise ValueError("Wrong BED alarm format")
        slot = data[1] - 5
        if slot not in range(len(self.alarms)):
            raise ValueError("Unavailable BED alarm slot")
        close = not self.triple and data[2:] == bytes(7)
        if not close and (
            # Bit 7 repeats the chosen days. Without it one day is set, once.
            (data[2] <= 0x80 and data[2] not in (1, 2, 4, 8, 16, 32, 64))
            or data[3] not in (1, 9, 5, 6, 8)
            or data[4] > 23
            or data[5] > 59
            or data[6]
            or data[7] > 1
            or (self.triple and (data[8] != 0 or data[9] > 1))
            or (not self.triple and data[7:9] != b"\x01\x01")
        ):
            raise ValueError("Invalid BED alarm")
        self.alarms[slot] = (
            bytes([0xA5, 12 + slot, 8, 0]) + data[2:8] + bytes([data[9] if self.triple else 0])
        )

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and self.silent_start
            and self.missed == 2
            and name == "massage_toggle"
            and error == "ValueError"
            and detail == "Refresh BED state before toggling massage"
        ):
            return (
                "Both initial status queries went unanswered. The toggle needs the reported timer."
            )
        if (
            declared
            and not self.triple
            and name == "alarm:slot_3"
            and error == "AlarmError"
            and detail == "Contract Test Bed accepts slot 1 to 1"
        ):
            return "This configuration reports a single alarm. Slot 3 needs the triple format."
        if (
            declared
            and self.triple
            and self.lost_hold
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Snore Monitor BED session ended"
        ):
            return "The injected disconnect interrupted a held head key before its next refresh."
        return None


def _alarm(
    slot: int,
    *,
    enabled: bool = True,
    hour: int = 7,
    minute: int = 30,
    week: int = 255,
    action: int = 0,
    soft: bool = False,
) -> Description:
    return method(
        "set_alarm",
        slot=slot,
        enabled=enabled,
        hour=hour,
        minute=minute,
        week=week,
        type_index=action,
        soft=soft,
    )


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    chars = services.get(_SERVICE, ())
    properties = route.layout.get("properties", {})
    default = properties.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    if (
        route.bed_type != "onlysnore"
        or route.variant not in (None, "auto")
        or route.entry_data.get("product_type", "unKnow")
        not in (
            "single",
            "double",
            "meise",
            "dormimundo",
            "singleOnlySound",
            "noBreathheart",
            "unKnow",
        )
        or _WRITE not in chars
        or _NOTIFY not in chars
        or "write-without-response" not in properties.get(_WRITE, default)
        or not {"notify", "indicate"}.intersection(properties.get(_NOTIFY, default))
    ):
        return None
    versions = {
        uuid: value
        for uuid, value in _VERSIONS.items()
        if uuid in services.get(_INFO, ()) and "read" in properties.get(uuid, default)
    }
    bed = Receiver(versions, **route.receiver_options)
    extra: dict[str, Description] = {}
    if bed.silent_start:
        extra["massage:retry"] = method("massage_toggle")
    if bed.triple:
        extra["hold:save_memory_1"] = method("hold_control", "preset_memory_1", 5750)
        extra["alarm:soft"] = _alarm(1, hour=8, minute=15, action=2, soft=True)
    else:
        for action in range(5):
            extra[f"alarm:action_{action}"] = _alarm(1, action=action)
    extra["alarm:slot_3"] = _alarm(3, action=2)
    extra["alarm:repeat"] = _alarm(1, week=193)
    extra["alarm:once"] = _alarm(2 if bed.triple else 1, hour=2, minute=45, week=0)
    if bed.triple:
        extra["alarm:close_once"] = _alarm(1, enabled=False, hour=2, minute=45, week=128)
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:refresh"] = press("onlysnore_refresh")
    extra["alarm:off"] = _alarm(
        3 if bed.triple else 1, enabled=False, hour=23, minute=59, week=2, action=4
    )
    return Recipe(bed, renew=(1200, 800), extra=extra, loss_after_ms=230 if bed.triple else None)
