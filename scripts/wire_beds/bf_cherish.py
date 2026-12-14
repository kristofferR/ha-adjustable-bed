"""P1 from com.BF 1.2.3 (11), accepted revision01, and com.okin.ore.cherish 1.0.4 (5).

The command tables, alarm fields and BF parser fixtures come from the two
November 3 reports. The containing services, inherited write mode, initial
alarm, link loss and immediate query responses (including stale data on an
earlier FFE4) are synthetic. BF's alarm uses settled wheel values. Cherish
does not consume notifications. Neither app reports travel or acknowledges
keys, so track requests without predicting physical movement.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method, press, set_value, steps

from . import Notify, Recipe, Route

BED_TYPES = ("bf", "cherish")
_TX = "0000ffe9-0000-1000-8000-00805f9b34fb"
_RX = "0000ffe4-0000-1000-8000-00805f9b34fb"
# BF's two light branches collide with Zero Gravity.
_BF_KEYS = {1: (0, 1, 2, 4, 8, 9), 0x20: (8, 9)}
_CHERISH_KEYS = {
    0x21: (0, 1, 2, 3, 4, 6, 0x14, 0x16),
    0x31: (0, 1),
    0x10: (0x10, 0x11, 0x12, 0x13, 0x20, 0x21, 0x22, 0x23, 0x30, 0x31, 0x32),
}
_LEVELS = {
    "massage_intensity_up": method("massage_intensity_up"),
    "massage_wave_next": method("massage_wave_next"),
    **{
        f"number:bf_cherish_{field}={value}": set_value("number", f"bf_cherish_{field}", value)
        for field in ("intensity", "wave")
        for value in (3, 1)
    },
}


class BfCherish:
    loss_deadline_ms = 200  # The next refresh attempts cleanup on the lost link.

    def __init__(self, app: str, writer: str, readers: tuple[str, ...]) -> None:
        self.cherish = app == "cherish"
        self.moves = (0, 1, 2, 4, 8, 5, 10) if self.cherish else (0, 1, 2, 4, 8, 16, 32)
        self.writer = writer
        self.readers = readers
        self.motion: int | None = None
        self.last_refresh = 0
        self.interrupted: int | None = None
        self.keys = _CHERISH_KEYS if self.cherish else _BF_KEYS
        self.alarm: tuple[int, int, int] | None = None if self.cherish else (5, 13, 0xF8)
        self.disabling = False

    def respond_gatt(
        self, action: str, service_uuid: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if action == "write" and service_uuid != self.writer:
            raise ValueError("expected the last discovered FFE9")
        if action == "subscribe" and service_uuid not in self.readers:
            raise ValueError("unknown FFE4 service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.interrupted, self.motion = self.motion, None
            self.disabling = False
        elif action == "before":
            if self.motion is not None or self.disabling:
                raise ValueError("missing movement release or second alarm disable")
        elif action == "subscribe" and uuid == _RX:
            pass
        elif action == "write" and uuid == _TX:
            if len(data) not in (8, 13, 14) or data[1:3] != b"\xfe\x16" or sum(data) % 256 != 255:
                raise ValueError("invalid BF/Cherish frame or checksum")
            if self.disabling:
                if not _disable(data):
                    raise ValueError("expected EA as second alarm disable")
                self.disabling = False
            elif data[0] == 0xE5 and len(data) == 8 and data[4:6] == b"\x00\x00":
                self._key(data[3], data[6], now_ms)
            elif self.motion is None:
                self._time(data, notify)
            else:
                raise ValueError("expected movement release")
        else:
            raise ValueError(f"unexpected {action} on {uuid}")
        return b""

    def _key(self, group: int, key: int, now_ms: int) -> None:
        if self.motion is not None and (group != 0 or key not in (0, self.motion)):
            raise ValueError("expected the active key or movement release")
        if group == 0 and key in self.moves:
            if key and self.motion and now_ms - self.last_refresh < 200:
                raise ValueError("movement refresh before 200 ms")
            self.motion, self.last_refresh = key or None, now_ms
        elif key not in self.keys.get(group, ()):
            raise ValueError("unknown key for this app")

    def _time(self, data: bytes, notify: Notify) -> None:
        if not _clock(data):
            raise ValueError("invalid local clock")
        if not self.cherish and data[0] == 0xE2 and len(data) == 8 and data[6] <= 6:
            for service in self.readers[:-1]:
                notify(f"{service}/{_RX}", bytes.fromhex("e2fe16010000000000f9"))
            minute, hour, memory = self.alarm or (255, 255, 255)
            target = _RX if len(self.readers) == 1 else f"{self.readers[-1]}/{_RX}"
            notify(target, bytes((0xE2, 0xFE, 0x16, minute, hour, 0, 0, 0, 0, memory)))
            return
        minute, hour, memory = data[6], data[7], data[-2]
        if self.cherish and data[0] == 0xEA and len(data) == 13:
            if _disable(data):
                self.disabling, self.alarm = True, None
                return
            valid = data[8:11] == b"\xff" * 3 and memory in (4, 6, 255)
        elif not self.cherish and data[0] == 0xEB and len(data) == 14 and data[8] <= 6:
            if data[6:8] == b"\xff\xff" and data[9:13] == b"\xff" * 4:
                self.disabling, self.alarm = True, None
                return
            day = (data[8] + ((hour, minute) < (data[5], data[4]))) % 7
            valid = data[9:12] == bytes((1 << day, 0, 0)) and memory in (0xF8, 0xF9, 255)
        else:
            raise ValueError("unexpected alarm frame for this app")
        if not valid or minute > 59 or hour > 23:
            raise ValueError("invalid settled alarm fields")
        self.alarm = minute, hour, memory

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not self.cherish
            and len(self.readers) > 1
            and self.interrupted == 1
            and declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Not connected to bed"
        ):
            return "The synthetic disconnect interrupts back-up before its next refresh."
        if not self.cherish or error != "ValueError":
            return None
        if (
            not declared
            and name in ("head_up", "head_down")
            and detail == "This bed has no such motor"
        ):
            return "Cherish moves back, legs or both together, with no separate head motor."
        if declared and name in _LEVELS and detail == "Start massage before changing its levels":
            return "Cherish disables level changes after massage off or a timer-only selection."
        return None


def _clock(data: bytes) -> bool:
    return data[3] < 60 and data[4] < 60 and data[5] < 24


def _disable(data: bytes) -> bool:
    return data[0] == 0xEA and data[6:-1] == b"\xff" * 6 and _clock(data)


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant not in (None, "auto"):
        return None
    services = route.layout.get("services", {})
    writers = [service for service, chars in services.items() if _TX in chars]
    readers = tuple(service for service, chars in services.items() if _RX in chars)
    props = route.layout.get("properties", {})
    if (
        not writers
        or not readers
        or "write" not in props.get(_TX, ())
        or "notify" not in props.get(_RX, ())
    ):
        return None
    if max(len(writers), len(readers)) > 1 and not route.layout.get("service_scoped"):
        raise ValueError("duplicate BF/Cherish roles need service-scoped GATT")
    bed = BfCherish(route.bed_type, writers[-1], readers)
    extra: dict[str, Description] = {
        "memory:recall_then_stop": steps(method("preset_memory", 2), method("preset_memory", 2)),
    }
    if bed.cherish:
        extra["massage:restart"] = method("massage_on")
        extra.update({f"running:{name}": call for name, call in _LEVELS.items()})
        extra["massage:finish"] = method("massage_off")
    # 02:45 has passed at the first instant and is still ahead at the second.
    extra["alarm:memory_b"] = method(
        "configure_clock_alarm", enabled=True, hour=2, minute=45, preset="memory_2"
    )
    fault = not bed.cherish and len(readers) > 1
    if fault:
        extra["fault:link_loss"] = method("move_back_up")
        extra["after_reconnect:back_up"] = method("move_back_up")
    if not bed.cherish:
        extra["alarm:read_enabled"] = press("bf_query_alarm")
    extra["alarm:disable"] = method(
        "configure_clock_alarm", enabled=False, hour=0, minute=0, preset="none"
    )
    if not bed.cherish:
        extra["alarm:read_disabled"] = press("bf_query_alarm")
    return Recipe(bed, extra=extra, renew=(1200, 800), loss_after_ms=75 if fault else None)
