"""SHUS (com.jx.sleep_shus) 1.0.1 (6), A181 E04–E07 and E09.

The offline vectors establish the packet shapes. Initial state, reporting
cadence and travel speed are synthetic. The model samples movement on GATT
activity, and firmness settles by the next report. Excluded fields are zero
placeholders. Clock and heat flags use the report's synthetic BB24/28 examples.
Their association with writes and the simulated link loss are test conditions.
"""

from __future__ import annotations

from datetime import datetime
from functools import reduce
from operator import xor

from scripts.wire_beds import FiniteProbe, Notify, Recipe, Route
from scripts.wire_calls import Description, method, set_value, steps, timed_move

_WRITE = "00003001-0606-0505-0404-030302020101"
_NOTIFY = "00003002-0606-0505-0404-030302020101"
_HEARTBEAT = bytes.fromhex("aa07c9000000ce")
_MOTION_UNAVAILABLE = "This movement is unavailable for the selected SHUS lift layout."
_LIFT_PROBES = frozenset(
    {
        "head_up",
        "head_down",
        "head_stop",
        "back_up",
        "back_down",
        "back_stop",
        "legs_up",
        "legs_down",
        "legs_stop",
        "feet_up",
        "feet_down",
        "feet_stop",
        "stop_all",
        "preset_flat",
        "memory_recall_1",
        "memory_program_1",
    }
)
_ABSENT_CONTROLS = {
    **dict.fromkeys(
        (
            f"{axis}_{action}"
            for axis in ("lumbar", "neck", "pillow", "tilt", "hip", "bed_height")
            for action in ("up", "down", "stop")
        ),
        "The app's lift layouts only address the heads and foot.",
    ),
    **dict.fromkeys(
        ("lights_on", "lights_off", "lights_toggle"), "The app has no BLE light command."
    ),
    **dict.fromkeys(("massage_toggle", "massage_off"), "The app has no BLE massage command."),
    "preset_anti_snore": "The app exposes anti-snore as a mode, with no lift target.",
    "preset_zero_g": "The app exposes Flat, Relax and TV lift targets.",
}
_SCHEDULE_ACTIONS = ("set_alarm:True", "set_alarm:False", "inflation:on", "inflation:off")


def _status(subtype: int, fields: bytes, trailer: int) -> bytes:
    # E07 includes different ignored trailers, not a receive-side XOR.
    return bytes((0xBB, len(fields) + 5, 0x31, subtype)) + fields + bytes((trailer,))


class _Shus:
    loss_write_count = 2
    loss_deadline_ms = 600

    def __init__(self, product: str, lift: str) -> None:
        self.product = product
        self.lift = lift
        self.subscribed = False
        self.lost_during_step = False
        self.steps: list[tuple[int, bytes]] = []
        self.heat = 3
        self.body = bytes((20, 30) if product == "shus_heat" else (40, 60))
        self.current_body = bytes((19, 29))
        self.waist = bytes((20, 15))
        self.current_waist = bytes((21, 22))
        self.mode = 1
        self.inflation = bytes((8, 15, 1) if lift == "split" else (7, 45, 0))
        self.awakening = bytes((6, 30, 31) if lift == "split" else (7, 0, 0))
        # Report order is left head, right head, left foot, right foot.
        self.position = [300, 700, 900, 1000] if lift == "split" else [300, 300, 1000, 1000]
        self.target = self.position.copy()
        self.sample_ms = 0
        self.report_ms = 0
        self.last_settings = b""

    def _advance(self, now_ms: int) -> None:
        # One wire position increment per 100 ms; keep fractional travel when
        # another operation samples us between two whole increments.
        elapsed = now_ms - self.sample_ms
        self.position = [
            current + min(elapsed, max(-elapsed, target - current))
            for current, target in zip(self.position, self.target, strict=True)
        ]
        self.sample_ms = now_ms

    def _settings(self, notify: Notify, *, force: bool = False, fragment: bool = False) -> None:
        positions = bytes((position + 50) // 100 for position in self.position)
        fields = positions + bytes((self.mode,)) + self.inflation + b"\x00\x77" + self.awakening
        if force or fields != self.last_settings:
            report = _status(5, fields, 0xAA)
            if fragment:
                notify(_NOTIFY, report[:6])
                report = report[6:]
            notify(_NOTIFY, report)
            self.last_settings = fields

    def _body(self, notify: Notify) -> None:
        notify(
            _NOTIFY,
            _status(
                1,
                bytes((self.heat,)) + self.body + bytes((25, 35)) + self.current_body + bytes(6),
                0xFF,
            ),
        )

    def _waist(self, notify: Notify) -> None:
        notify(_NOTIFY, _status(6, self.waist + bytes((20, 25)) + self.current_waist, 0x7E))

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if len(data) < 3 or data[0] != 0xAA:
            raise ValueError(f"invalid SHUS write {data.hex()}")
        size, opcode = data[1:3]
        payload = data[3:]
        match opcode:
            case 0xC3 if size == len(data) == 16:
                if payload[6:-1] == bytes.fromhex("f10100000001") and not reduce(xor, data[1:], 0):
                    year, month, day, hour, minute, second = payload[:6]
                    datetime(2000 + year, month, day, hour, minute, second)
                    notify(_NOTIFY, bytes.fromhex("bb05280100"))
                    return
            case 0xC4 if size == 5 and len(payload) == 1 and payload[0] <= 5:
                self.heat = payload[0]
                notify(_NOTIFY, bytes.fromhex("bb052401ff"))
                self._body(notify)
                return
            case 0xC5 if self.product != "shus_heat":
                sectional = self.product != "shus_one"
                points = self.body + (self.waist if sectional else b"")
                if size != len(points) + 4 or len(payload) != len(points):
                    raise ValueError("wrong SHUS pressure layout")
                changed = [i for i, value in enumerate(payload) if value != points[i]]
                if len(changed) > 1:
                    raise ValueError("SHUS adjustment overwrote another setpoint")
                for i in changed:
                    allowed = range(5, 101, 5) if i < 2 else range(5, 161, 5)
                    if payload[i] not in allowed or (
                        self.product == "shus_three" and i >= 2 and payload[i] not in (5, 10, 160)
                    ):
                        raise ValueError("invalid SHUS level")
                self.body = self.current_body = payload[:2]
                self._body(notify)
                if sectional:
                    self.waist = self.current_waist = payload[2:]
                    self._waist(notify)
                return
            case 0xC7 if size == 8 and len(payload) == 6 and self.lift != "none":
                head, foot, right, shared, *tail = payload
                if (
                    tail == [0x14, 0x12]
                    and max(head, right) <= 20
                    and foot == shared <= 18
                    and (self.lift == "split" or head == right)
                ):
                    self.target = [head * 100, right * 100, foot * 100, shared * 100]
                    self.steps.append((now_ms, data))
                    self._settings(notify)
                    return
            case 0xC8 | 0xD1 if size == len(data) == 8:
                hour, minute, days, reserved, _ = payload
                if (
                    hour < 24
                    and minute < 60
                    and days < 128
                    and not reserved
                    and not reduce(xor, data[1:], 0)
                ):
                    if opcode == 0xC8:
                        self.inflation = payload[:3]
                    else:
                        self.awakening = payload[:3]
                    self._settings(notify, force=True)
                    return
            case 0xC9 if data == _HEARTBEAT:
                return
            case 0xD8 if size == 10 and len(payload) == 6:
                if payload[0] in (0, 1, 4, 8) and payload[1:] == bytes(5):
                    self.mode = payload[0]
                    self._settings(notify, force=True)
                    return
        raise ValueError(f"invalid SHUS write {data.hex()} for {self.product}/{self.lift}")

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        self._advance(now_ms)
        if action == "disconnect":
            self.lost_during_step = (
                len(self.steps) == 2 and self.steps[1][0] - self.steps[0][0] == 300
            )
            self.steps.clear()
            self.subscribed = False
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
            self._body(notify)
            if self.product in {"shus_two", "shus_three"}:
                self._waist(notify)
            self._settings(notify, force=True, fragment=True)
            self.report_ms = now_ms
        elif not self.subscribed:
            raise ValueError("SHUS needs a notification subscription")
        elif action == "before":
            # Sliders and presets write once. Our long gestures end between
            # ticks so a regular 300 ms refresh can't stand in for cleanup.
            if len(self.steps) > 1:
                (prev, target), (end, release) = self.steps[-2:]
                if target != release or (len(self.steps) > 2 and end - prev == 300):
                    raise ValueError("missing SHUS cached-target release")
            self.steps.clear()
            if now_ms - self.report_ms >= 4_000:
                self._body(notify)
                if self.product in {"shus_two", "shus_three"}:
                    self._waist(notify)
                self.report_ms = now_ms
            # Treat each command boundary as a report sample. This includes
            # the legacy probes that must stay visible even without a write.
            self._settings(notify, force=True)
        elif action == "write" and uuid == _WRITE:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected SHUS GATT {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lift == "split"
            and self.lost_during_step
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The split lift lost its original link during a right head adjustment."
        if (
            self.lift == "none"
            and not declared
            and name in _LIFT_PROBES
            and error == "ServiceValidationError"
            and detail == _MOTION_UNAVAILABLE
        ):
            return "This setup did not select either of the app's lift layouts."
        if not declared and error == "unsupported" and not detail:
            if self.lift == "none" and name in {"preset_tv", "move_back_legs_up"}:
                return "This setup did not select either of the app's lift layouts."
            return _ABSENT_CONTROLS.get(name)
        return None


def build(route: Route) -> Recipe | None:
    product = route.entry_data.get("product_type", "shus_heat")
    lift = route.entry_data.get("shus_lift_layout", "none")
    if (
        route.bed_type != "shus"
        or product not in {"shus_heat", "shus_one", "shus_two", "shus_three"}
        or lift not in {"none", "whole", "split"}
    ):
        return None
    # The app traverses services by characteristic UUID, with no service filter.
    chars = [char for service in route.layout.get("services", {}).values() for char in service]
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "write-without-response", "notify"))
    if (
        chars.count(_WRITE) != 1
        or chars.count(_NOTIFY) != 1
        or not {"write", "write-without-response"}.intersection(props.get(_WRITE, default))
        or "notify" not in props.get(_NOTIFY, default)
    ):
        return None
    extra: dict[str, Description] = {}
    if product == "shus_one":
        extra = {
            "gauge:left": method("run_gauge", 0, 50),
            "gauge:right": method("run_gauge", 1, 85),
        }
        if lift == "none":
            extra["firmness:restore"] = steps(
                set_value("number", "shus_right_firmness", 60),
                set_value("number", "shus_left_firmness", 55),
                set_value("number", "shus_left_firmness", 40),
            )
    if product == "shus_two":
        extra["firmness:restore"] = steps(
            set_value("number", "shus_right_firmness", 60),
            set_value("number", "shus_left_firmness", 40),
            set_value("number", "shus_left_waist_firmness", 20),
            set_value("number", "shus_right_waist_firmness", 15),
        )
    if product == "shus_three":
        extra["traction:second_end"] = set_value("switch", "shus_right_traction", False)
    if lift == "whole":
        extra["whole:raise"] = steps(set_value("select", "shus_mode", "off"), method("preset_tv"))
        extra["whole:pregnancy"] = {
            **set_value("select", "shus_mode", "pregnancy"),
            "before": {"wait_ms": 1500},
        }
    if lift == "split":
        extra.update(
            {
                "split:target": method(
                    "set_motor_positions", {"back": 75, "right_back": 30, "legs": 45}
                ),
                "split:save": {**method("program_memory", 2), "before": {"wait_ms": 1500}},
                "fault:link_loss": timed_move("right_back", False, 1500),
                "after_reconnect:recall": method("preset_memory", 2),
            }
        )
    # Two idle heartbeat intervals give the keepalive time to rearm and send.
    extra["session:unsubscribe"] = {**method("stop_notify"), "before": {"wait_ms": 10_000}}
    finite = None
    setup = None
    if lift == "none":
        # Without a lift, interrupt a real one-shot control. There is no global STOP.
        finite = FiniteProbe(set_value("number", "shus_heat", 2), 5, 3, cancel_only=True)
    else:
        # Leave room for both holds to cross a five-unit wire step.
        start = (
            {"back": 45, "right_back": 70, "legs": 45}
            if lift == "split"
            else {"back": 65, "legs": 25}
        )
        setup = method("set_motor_positions", start)
    return Recipe(
        bed=_Shus(product, lift),
        finite=finite,
        timed_lease=lift != "none",
        lease_setup=setup,
        renew=(1200, 800) if lift != "none" else None,
        stop_ms=1925 if lift != "none" else None,
        extra=extra,
        loss_after_ms=450 if lift == "split" else None,
        observe_after={
            **dict.fromkeys(_SCHEDULE_ACTIONS, ("settings",)),
            "sync_clock": ("reply_status",),
            "number:shus_heat=5": ("reply_status",),
        },
    )
