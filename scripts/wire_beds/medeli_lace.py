"""Medeli and Lace iPhone receivers with synthetic travel, state and packet loss."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from scripts.wire_calls import Description, method, set_value

from . import Notify, Recipe, Route

BED_TYPES = ("medeli", "lace_smart_bed")
WRITER = "bbeb5503-0000-4000-8000-000000000001"
NOTIFY = "bbeb5502-0000-4000-8000-000000000001"
MOTORS = {1: ("head", 1), 2: ("head", -1), 5: ("legs", 1), 6: ("legs", -1)}
LUMBAR = {9: ("lumbar", 1), 10: ("lumbar", -1)}
PRESETS = {
    0x12,
    0x0F,
    0x15,
    0x11,
    0x32,
    0x18,
    0x33,
    0x31,
    0x34,
    0x35,
    0x1A,
    0x19,
    0x36,
    0x37,
    0x1B,
    0x38,
    0x39,
    0x14,
    0x16,
    0x3A,
    0x3B,
}
CUE_ONLY = {0x0E, 0x10, 0x13, 0x17, 0x1D, 0x1F, 0x20, 0x21, 0x22, 0x23}


def reply(group: int, data: bytes) -> bytes:
    envelope = bytearray.fromhex("58 5a 00 00 02 00 00 03 00 00 00 01 00 00")
    envelope[2:4] = (len(data) + 15).to_bytes(2, "big")
    envelope[8:10] = group.to_bytes(2, "big")
    envelope[12:14] = len(data).to_bytes(2, "big")
    body = envelope + data
    return bytes(body) + bytes((sum(body) % 256,))


class Bed:
    def __init__(
        self,
        app: str,
        motors: int,
        *,
        report_limits: Iterable[int | None] = (),
        initial_echoes: Mapping[int, tuple[int | None, ...]] | None = None,
    ) -> None:
        self.motors = motors
        self.lace = app == "lace_smart_bed"
        self.report_limits = iter(report_limits)
        self.report_tail: bytes | None = None
        self.initial_echoes = {key: iter(echoes) for key, echoes in (initial_echoes or {}).items()}
        self.axes = MOTORS | (LUMBAR if motors == 3 else {})
        self.position = {"head": 25, "legs": 25, "lumbar": 25}
        self.light = False
        self.leg = 0
        self.mode = 0
        self.anti_snore = bytes(6)
        self.wake = self.sleep = bytes(3)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == NOTIFY or action == "before" or action == "disconnect":
            return b""
        if action != "write" or uuid != WRITER:
            raise ValueError(f"unexpected Medeli/Lace GATT operation {action} {uuid}")
        if (
            len(data) < 16
            or data[:2] != b"\x58\x5a"
            or int.from_bytes(data[2:4], "big") != len(data)
            or data[4:8] != b"\x01\x00\x00\x03"
            or data[10:12] != b"\x00\x01"
            or int.from_bytes(data[12:14], "big") != len(data) - 15
            or sum(data[:-1]) % 256 != data[-1]
        ):
            raise ValueError("invalid Medeli/Lace command frame")
        group = int.from_bytes(data[8:10], "big")
        fields = data[14:-1]
        feedback = self._write(group, fields)
        if feedback is not None:
            frame = reply(group, feedback)
            if group == 0x23 and (limit := next(self.report_limits, None)) is not None:
                self.report_tail = frame[limit : limit + 1]
                frame = frame[:limit]
            elif self.report_tail is not None:
                if group == 1:
                    # One more history byte was in flight when the key was sent.
                    notify(NOTIFY, self.report_tail)
                self.report_tail = None
                # A key echo or status can start with a lone preamble byte.
                notify(NOTIFY, frame[:1])
                frame = frame[1:]
            notify(NOTIFY, frame)
        return b""

    def _write(self, group: int, fields: bytes) -> bytes | None:
        if group == 1 and len(fields) == 1:
            key = fields[0]
            if key in self.axes:
                axis, direction = self.axes[key]
                # The model tracks its own travel; the report defines no position reply.
                self.position[axis] = max(0, min(100, self.position[axis] + direction))
                return None
            if key in (0x28, 0x29):
                self.light = key == 0x28
            elif 0x24 <= key <= 0x27:
                self.leg = (key - 0x23) % 4
            elif key in PRESETS or self.lace and key in CUE_ONLY:
                if key not in {0x20, 0x21, 0x22, 0x23}:
                    self.mode = key
            else:
                raise ValueError("unproved key on this layout")
            scripted = self.initial_echoes.get(key)
            echo = next(scripted, key) if scripted is not None else key
            return None if echo is None else bytes((echo,))
        if group == 3 and fields == b"\x01":
            flags = (
                int(self.light)
                | self.wake[0] << 1
                | self.sleep[0] << 2
                | self.anti_snore[0] << 3
                | int(self.lace and self.leg != 0) << 4
            )
            return (
                bytes((self.mode, flags))
                + self.wake[1:]
                + self.sleep[1:]
                + self.anti_snore[1:]
                + bytes((self.leg,))
            )
        if group == 4 and fields == b"\x01":
            return bytes((self.motors,))
        if group == 0xFAFD and fields == b"\x01":
            return b"\x01\x0b"
        if group == 0x23 and fields == b"\x01":
            record = bytes.fromhex("00 81 01 00 00 00 00 00 08")
            return (record + bytes(99)) if self.lace else record
        if group == 9 and len(fields) == 8:
            return None
        if group in (0x20, 0x21) and len(fields) == 3:
            if group == 0x20:
                self.wake = fields
            else:
                self.sleep = fields
            return b"\x00"
        if group == 0x22 and len(fields) == 6:
            self.anti_snore = fields
            return b"\x00"
        raise ValueError(f"unproved command group {group:#x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES:
        return None
    extra: dict[str, Description] = {
        "massage:legs_1": set_value("number", "leg_massage_level", 1),
        "massage:legs_2": set_value("number", "leg_massage_level", 2),
        **{
            f"schedule:{name}_{'on' if enabled else 'off'}": method(
                "configure_alarm",
                {
                    "alarm": {
                        "enabled": enabled,
                        "hour": hour,
                        "minute": minute,
                        "weekdays": [],
                        "wake_action": action,
                        "reference_time": "local_start",
                        "record_identity": None,
                    }
                },
            )
            for name, action, hour, minute in (
                ("wake", "wake_up", 7, 30),
                ("sleep", "flat", 22, 30),
            )
            for enabled in (True, False)
        },
        "schedule:anti_snore_on": method(
            "set_anti_snore",
            True,
            {"local_time": [23, 0]},
            {"local_time": [5, 0]},
            "high",
        ),
        "schedule:anti_snore_off": method(
            "set_anti_snore",
            False,
            {"local_time": [22, 15]},
            {"local_time": [5, 30]},
            "low",
        ),
    }
    initial = {"head_", "feet_", "memory_"}
    if route.entry_data["motor_count"] == 2:
        initial.add("lumbar_")
    if route.bed_type == "lace_smart_bed":
        extra.update(
            {
                "massage:back_1": set_value("number", "back_massage_level", 1),
                "massage:back_2": set_value("number", "back_massage_level", 2),
            }
        )
    # After a lost report, capture both status recovery and a complete retry.
    limits = route.receiver_options.get("report_limits", ())
    extra["history:start"] = set_value("switch", "medeli_lace_report", True)
    extra["history:light"] = method("lights_on")
    extra["history:stop"] = {
        **set_value("switch", "medeli_lace_report", False),
        "before": {"wait_ms": 21_000 if limits else 13_000},
    }
    initial_echoes = None
    if route.bed_type == "medeli":
        # The first Flat and light-on commands confirm on attempts two and
        # three. The first level-three leg massage write gets no echo at all.
        initial_echoes = {0x12: (None, 0x12), 0x28: (0x29, None, 0x28), 0x26: (None,) * 3}
    return Recipe(
        Bed(
            route.bed_type, route.entry_data["motor_count"], report_limits=limits,
            initial_echoes=initial_echoes,
        ),
        extra=extra,
        renew=(600, 300),
        stop_ms=550,
        omit_undeclared_prefixes=tuple(sorted(initial)),
    )
