"""OKIN Bedding app reports, each with its own reachable command table.

The com.okin.bedding reports are serenity 1.0.1 (isolated 002), tranquil
1.0.2 (002), restful 1.0.2, rizeii 1.0.1 (Rize Remedy II), glory 1.0.4
(002, Customatic Z-Series) and jobs 1.0.6 (JobsAI). The two command words
encode app keys on one addressed receiver. DIS inputs, ATT modes, stored
alarm contents, notification values and timing and loss are synthetic.
A save indication models the app callback without inferring persistence.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, cover, method, press

from . import Notify, ReadDenied, Recipe, Route

BED_TYPES = ("serenity", "tranquil", "restful", "rize_remedy_ii", "customatic_zseries", "jobs")
_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_NOTIFY = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
_MODEL = "00002a24-0000-1000-8000-00805f9b34fb"
_Z = {"z230", "z280"}
_JOBS = {"mode1", "mode2"}

type Key = tuple[int, int]


def _primary(*values: int) -> set[Key]:
    return {(value, 0) for value in values}


# Intersections of the apps' live keys. In particular, Tranquil has Lounge
# instead of TV, Rize has no numbered memory, and Glory has no wave keys.
_BASE = _primary(1, 2, 4, 8, 0x08000000, 0x8000, 0x1000, 0x08001000)
_M1 = _primary(0x10000, 0x08010000)
_M2 = _primary(0x40000, 0x08040000)
_TV = _primary(0x4000, 0x08004000)  # Called Incline in JobsAI and Remedy II
_LOUNGE = _primary(0x2000, 0x08002000)
_AUX = _primary(0x10, 0x20)
_ZONES = _primary(0x800, 0x400)
_CYCLES = _primary(0x20000, 0x100, 0x10000000, 0x200)  # Light, massage, mode, timer
_DISCRETE = {(0, 0x40), (0, 0x80), (0, 0x80000), (0, 0x100000), (0, 0x200000), (0x02000000, 0)}
_SAVES = _primary(0x08001000, 0x08002000, 0x08004000, 0x08010000, 0x08040000)

# Mode 2 has no massage page. The speech handlers for massagemode1–4,
# massage on/off/up/down and SMB still reach all ten keys (JobsAI E10).
_JOBS_KEYS = (
    _BASE
    | _M1
    | _M2
    | _TV
    | _LOUNGE
    | {
        (0, 0x100),
        (0x02000000, 0x02000000),
        (0x800, 0),
        (0x800000, 0),
        (0x80000, 0x80000),
        (0x100000, 0x100000),
        (0x200000, 0x200000),
        (0, 0x200),
        (0x400000, 0),
        (0x02000000, 0),
    }
)
_LIVE = {
    "serenity": _BASE
    | _AUX
    | _M1
    | _M2
    | _TV
    | _CYCLES
    | _ZONES
    | _DISCRETE
    | _primary(0x40, 0x80, 0x2000),
    "tranquil": _BASE
    | _AUX
    | _M1
    | _M2
    | _LOUNGE
    | _CYCLES
    | _ZONES
    | _DISCRETE
    | _primary(0x40, 0x80),
    "restful": _BASE | _AUX | _M1 | _M2 | _TV | _CYCLES | _DISCRETE | _primary(0x2000, 0xC00),
    "rize_remedy_ii": _BASE
    | _AUX
    | _TV
    | _LOUNGE
    | _DISCRETE
    | _primary(0x20000, 0xC00, 0x01800000),
    "z230": _BASE | _M1 | _TV | _CYCLES | _primary(5, 10, 0xC00),
    "z280": _BASE | _AUX | _M1 | _M2 | _TV | _CYCLES | _ZONES,
    "mode1": _JOBS_KEYS,
    "mode2": _JOBS_KEYS,
}


class Bedding:
    """One subscribed control stream, with independent alarm records where available."""

    def __init__(self, app: str, *, manufacturer: str = "CST13", deny_reads: int = 0) -> None:
        self.app = app
        # The next refresh notices the loss, then both release attempts settle.
        self.loss_deadline_ms = 400 if app in _JOBS else 300
        self.manufacturer = manufacturer
        self.deny_reads = deny_reads
        self.denials = 0
        self.subscribed = False
        self.alarm_available = False
        self.alarms: dict[int, bytes] = {}
        self.pressed: Key | None = None
        self.pulses = self.stops = self.timer = self.status = 0
        self.lost_head_up = False

    @property
    def information(self) -> str:
        return _MODEL if self.app in _JOBS or self.app == "rize_remedy_ii" else _MANUFACTURER

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_head_up = self.pressed == (1, 0) and self.pulses == 1
            self.subscribed = self.alarm_available = False
            self.pressed = None
            self.pulses = self.stops = self.status = 0
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == _WRITE and self.subscribed and data[:2] == b"\x0c\x02":
            self._control(data, notify)
        elif self.pressed is not None or self.stops % 2:
            raise ValueError("Missing neutral pair before next bedding operation")
        elif action == "before":
            self.stops = 0
        elif action == "read" and uuid == self.information and self.subscribed:
            if uuid == _MODEL:
                return b"Demo Base"
            if self.denials < self.deny_reads:
                self.denials += 1
                raise ReadDenied("Manufacturer temporarily unavailable")
            self.alarm_available = self.app in _Z and self.manufacturer in {"CST13", "CST14"}
            return self.manufacturer.encode()
        elif (
            action == "write"
            and uuid == _WRITE
            and self.subscribed
            and (self.app in _JOBS or self.alarm_available)
        ):
            self._time_control(data, notify)
        else:
            raise ValueError(f"Unexpected {self.app} {action} on {uuid}")
        return b""

    def _control(self, data: bytes, notify: Notify) -> None:
        if len(data) != 14 or data[10:] != bytes(4):
            raise ValueError("Invalid bedding control frame")
        key = int.from_bytes(data[2:6]), int.from_bytes(data[6:10])
        if key == (0, 0):
            self.pressed = None
            self.pulses = 0
            self.stops += 1
        elif self.stops or self.pressed not in (None, key):
            raise ValueError("Changed bedding key during a press or release")
        elif self.pressed is not None:
            self.pulses += 1
        else:
            if key in _LIVE[self.app]:
                self._press(key, notify)
            elif not (self.app == "z230" and key in _AUX):
                raise ValueError(f"Unexpected {self.app} key {data.hex()}")
            # Z-230's two inherited, undeclared lumbar probes send Z-280's
            # selector 5 bytes. They get no feedback or app capability.
            self.pressed = key
            self.pulses = 1

    def _press(self, key: Key, notify: Notify) -> None:
        if key == (0x200, 0):
            self.timer = self.timer % 3 + 1
            self.status = self.timer
        elif key in _SAVES:
            if self.app == "rize_remedy_ii":
                # A0 alone is insufficient. Byte 10 must also be positive signed.
                notify(_NOTIFY, bytes(6) + b"\xa0\0\0\0\x80")
                notify(_NOTIFY, bytes(6) + b"\xa0\0\0\0\x01")
                return
            # A change of signed status during a save triggers the app callback.
            self.status = 0 if self.status == 0xFF else 0xFF
        else:
            return
        notify(_NOTIFY, bytes(10) + bytes([self.status]))

    def _time_control(self, data: bytes, notify: Notify) -> None:
        jobs = self.app in _JOBS
        if data == b"\x00\xc0" or (jobs and data == b"\x00\xd0"):
            kind = data[1] >> 4
            record = self.alarms.get(kind, bytes(6))
            notify(_NOTIFY, bytes((0, kind, 0, 0)) + record + bytes([self.status]))
            return
        if len(data) != 9 or data[0] != 7:
            raise ValueError("Invalid clock or alarm frame")
        if data[1] == 6:
            year, month, day, weekday, hour, minute, second = data[2:]
            local = datetime(2000 + year, month, day, hour, minute, second)
            if local.isoweekday() % 7 != weekday:
                raise ValueError("Wrong Sunday-zero weekday")
            return
        if data[1] != 5 and not (jobs and data[1] == 7):
            raise ValueError("Unknown alarm channel")
        repeat, action, hour, minute, reserved, enabled, selection = data[2:]
        if (
            reserved
            or selection != (0 if jobs else 1)
            or enabled not in (0, 1)
            or hour > 23
            or minute > 59
        ):
            raise ValueError("Invalid alarm fields")
        if not enabled:
            if any(data[2:8]):
                raise ValueError("Nonzero disabled alarm")
        elif jobs:
            allowed = {0, 2, 9} if data[1] == 5 else {0, 8, 12 if self.app == "mode1" else 7}
            if (
                action not in allowed
                or not (repeat & 0x7F)
                or (repeat < 128 and repeat.bit_count() != 1)
            ):
                raise ValueError("Invalid JobsAI alarm action or days")
        elif action not in (1, 2) or repeat > 64 or repeat.bit_count() != 1:
            raise ValueError("Invalid Z-Series wake mode or day")
        self.alarms[12 if data[1] == 5 else 13] = data[2:8]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            if name != "fault:link_loss" or not self.lost_head_up:
                return None
            if (self.app, error, detail) in {
                ("rize_remedy_ii", "ConnectionError", "Rize Remedy II command session ended"),
                (
                    "mode2",
                    "BedNotConnectedError",
                    "The bed is not connected. Check that it is powered on and in range, then try again.",
                ),
            }:
                return "The link dropped after one head-up pulse."
            return None
        if self.app in _JOBS and name in {"lumbar_up", "lumbar_down"}:
            if error == "RuntimeError" and detail == "coroutine raised StopIteration":
                return "Inherited lumbar probe has no matching JobsAI action. Only head and foot are advertised."
            return None
        if error != "ValueError":
            return None
        if (
            self.app == "z230"
            and name == "sync_clock"
            and self.denials == 2
            and detail
            == "Could not read the manufacturer string that enables Z-Series alarms; try again"
        ):
            return "Both manufacturer reads failed before the manual refresh enabled alarms."
        if name == "preset_tv" and detail == {
            "mode1": "Unknown JobsAI action",
            "mode2": "Unknown JobsAI action",
            "rize_remedy_ii": "Unknown Rize Remedy II control",
            "tranquil": "Unknown Tranquil action",
        }.get(self.app):
            return (
                "The app has no TV key. Use Lounge on Tranquil and Incline on JobsAI or Remedy II."
            )
        if self.app in _JOBS:
            label = "JobsAI"
            absent = {"lights_toggle", "lights_on", "lights_off"}
        elif self.app in _Z:
            label = "Z-230" if self.app == "z230" else "Z-280"
            absent = {
                "lights_on",
                "lights_off",
                "massage_off",
                "massage_intensity_down",
                "preset_reading",
                "preset_lounge",
            }
            if self.app == "z280":
                absent.add("massage_intensity_up")
        elif self.app in {"serenity", "tranquil"}:
            label = self.app.title()
            absent = {"massage_intensity_up", "massage_intensity_down"}
            if self.app == "tranquil":
                absent.add("preset_incline")
        else:
            return None
        if name in absent and detail == f"Command is not reachable in the {label} app":
            return f"No {name} key on the {label} page."
        return None


def _jobs_alarm(
    slot: int,
    action: str,
    hour: int,
    minute: int,
    days: tuple[int, ...] = (),
    *,
    enabled: bool = True,
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "slot": slot,
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": list(days),
                "wake_action": action,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    app = route.bed_type
    if app == "customatic_zseries":
        if route.variant not in _Z:
            return None
        app = route.variant
    elif app == "jobs":
        mode = "mode1" if route.variant in (None, "auto") else route.variant
        if mode not in _JOBS:
            return None
        app = mode
    elif app not in BED_TYPES or route.variant not in (None, "auto"):
        return None
    bed = Bedding(app, **route.receiver_options)
    props = route.layout.get("properties", {})
    services = route.layout.get("services", {})
    if (
        services.get(_SERVICE) not in ([_WRITE, _NOTIFY], [_NOTIFY, _WRITE])
        or services.get(_DIS) != [bed.information]
        or props.get(_WRITE)
        not in (["write"], ["write-without-response"], ["write", "write-without-response"])
        or props.get(_NOTIFY) != ["notify"]
        or props.get(bed.information) != ["read"]
        or route.layout.get("descriptors", {}).get(_NOTIFY) != [_CCCD]
    ):
        return None
    extra: dict[str, Description] = {}
    observe: dict[str, tuple[str, ...]] = {"head_up": ("cst_profile", "cst_motors")}
    if app in _Z:
        observe["button:zseries_refresh_manufacturer"] = ("alarm_available",)
        extra["timer:third"] = press("zseries_massage_timer_cycle")
        if bed.deny_reads:
            extra["clock:after_refresh"] = method("sync_clock")
        extra["alarm:memory"] = method(
            "configure_clock_alarm", enabled=True, hour=2, minute=45, preset="memory_1"
        )
        extra["alarm:massage"] = method(
            "configure_clock_alarm", enabled=True, hour=7, minute=45, preset="massage"
        )
        extra["alarm:off"] = method(
            "configure_clock_alarm", enabled=False, hour=0, minute=0, preset="massage"
        )
    elif app in _JOBS:
        extra["alarm:sleep"] = _jobs_alarm(1, "flat", 22, 30, (0, 1, 2, 3, 4))
        extra["alarm:wake"] = _jobs_alarm(2, "wake_up", 8, 0, tuple(range(7)))
        extra["alarm:sleep_readback"] = press("jobs_query_sleep")
        extra["alarm:wake_once"] = _jobs_alarm(2, "wake_up", 9, 45)
        extra["alarm:wake_memory"] = _jobs_alarm(2, "memory_2", 8, 0, (0,))
        extra["alarm:sleep_off"] = _jobs_alarm(1, "none", 0, 0, enabled=False)
        if app == "mode2":
            # Reconnect before checking that Sleep Off left the wake record intact.
            extra["fault:link_loss"] = cover("head", "open")
        extra["alarm:wake_readback"] = press("jobs_query_wake")
    elif app == "rize_remedy_ii":
        extra["fault:link_loss"] = cover("head", "open")
        extra["after_reconnect:save"] = method("program_memory", 1)
        observe["head_up"] = ("cst_profile",)
        observe["after_reconnect:save"] = ("save_pending_code", "save_ack_ambiguous")
    else:
        extra["timer:third"] = press(f"{app}_massage_timer_cycle")
    return Recipe(
        bed=bed,
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=50 if "fault:link_loss" in extra else None,
        extra=extra,
        observe_after=observe,
    )
