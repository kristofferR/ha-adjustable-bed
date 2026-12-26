"""Simmons Blue 1.0.0 (30), com.okin.simmonsBlue, verified P1 subset.

The corrected control table, D1, final scope and alarm vectors cover one
ready link. Scan-completion UI is outside that subset. Initial records,
immediate query replies, persistence across link loss and the fault are
synthetic. No motor position or light report is defined.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps, stop

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_STOP = bytes.fromhex("05020000000000")
_FLAT = 0x08000000
_BALANCE = {1, 2, 0x10000, 0x40000}
_MOTION = _BALANCE | {4, 8, 0x1000, 0x4000, 0x8000, _FLAT}
_COMBINED = _MOTION | {0x50, 0xA0}
_HELD = {
    "balance": _BALANCE,
    "motion2": _MOTION,
    "motion3": _COMBINED,
    "motion4": _COMBINED | {0x10},
}
_QUERIES = (b"\x00\xc0", b"\x00\xd0", b"\x00\xe0")


class SimmonsBlue:
    loss_deadline_ms = 200  # First refresh after losing the connection.

    def __init__(self, layout: str) -> None:
        self.layout = layout
        self.subscribed = False
        self.held: bytes | None = None
        self.lost_during_hold = False
        self.pending_query: bytes | None = None
        # Week, action, hour, minute, reserved, enabled. The empty first
        # record and low week mask on slot three exercise normalization.
        self.alarms = [
            bytes.fromhex("000000000001"),
            bytes.fromhex("8206080f0001"),
            bytes.fromhex("7f0206000001"),
        ]

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_during_hold = self.held == bytes.fromhex("05020000000100")
            self.held = self.pending_query = None
            self.subscribed = False
        elif action == "before":
            if self.held is not None:
                raise ValueError("Simmons Blue hold ended without STOP")
            if self.pending_query is not None:
                raise ValueError("Missing Simmons Blue alarm readback")
        elif action == "subscribe" and uuid == _RX:
            self.subscribed = True
        elif action != "write" or uuid != _TX or not self.subscribed:
            raise ValueError("Expected a subscribed Simmons Blue UART link")
        elif self.held is not None and data not in (self.held, _STOP):
            raise ValueError("Simmons Blue key changed before STOP")
        elif self.pending_query is not None and data != self.pending_query:
            raise ValueError("Expected the programmed Simmons Blue slot query")
        elif data in _QUERIES:
            index = _QUERIES.index(data)
            self.pending_query = None
            notify(_RX, bytes((0xA5, 0x0C + index, 0, 0)) + self.alarms[index])
        elif len(data) == 9 and data[0] == 7:  # No 05 02 head: it is not a key.
            self._setting(data)
        elif data == _STOP:
            self.held = None
        elif len(data) == 7 and data.startswith(b"\x05\x02") and not data[-1]:
            key = int.from_bytes(data[2:6])
            if key in _HELD[self.layout]:
                self.held = data
            elif key != 0x20000 and not (key == _FLAT and self.layout == "balance"):
                raise ValueError(f"Unknown Simmons Blue {self.layout} key {key:x}")
        else:
            raise ValueError(f"Invalid Simmons Blue frame {data.hex()}")
        return b""

    def _setting(self, data: bytes) -> None:
        if data[1] == 4:
            year, month, day, weekday, hour, minute, second = data[2:9]
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() != weekday:
                raise ValueError("Wrong Simmons Blue local weekday")
            return
        slot = data[1] - 5
        week, mode, hour, minute, reserved, enabled, tail = data[2:9]
        if (
            slot not in range(3)
            or 0 < week < 128
            or mode not in {2, 3, 4, 5, 6, 9}
            or hour >= 24
            or minute >= 60
            or reserved
            or enabled > 1
            or tail
        ):
            raise ValueError("Invalid Simmons Blue alarm")
        self.alarms[slot] = data[2:8]
        self.pending_query = _QUERIES[slot]

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.layout == "motion4"
            and self.lost_during_hold
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The first-section hold lost its link before the second pulse."
        axis, _, direction = name.partition("_")
        if (
            not declared
            and axis in {"head", "back", "legs", "feet"}
            and direction in {"up", "down"}
            and error == "ServiceValidationError"
            and detail == f"Contract Test Bed does not support {axis}."
        ):
            return "Simmons Blue identifies sections, without mapping them to physical cover axes."
        return None


def _alarm(slot: int, *, days: tuple[int, ...] = (), **settings: object) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "slot": slot,
                "weekdays": list(days),
                "record_identity": None,
                "reference_time": "local_start",
                **settings,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    layout = route.entry_data.get("product_type", "balance")
    if layout == "bed":  # The capture's generic product default.
        layout = "balance"
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    default = props.get("*", ("write", "notify"))
    if (
        route.bed_type != "simmons_blue"
        or route.variant not in (None, "auto")
        or layout not in _HELD
        or _TX not in chars
        or _RX not in chars
        or "write" not in props.get(_TX, default)
        or not {"notify", "indicate"}.intersection(props.get(_RX, default))
    ):
        return None
    extra = {
        "alarm:monday": _alarm(
            1, enabled=True, days=(0,), wake_action="memory_1", hour=7, minute=30
        ),
        "alarm:disable_second": _alarm(2, enabled=False),
    }
    if layout == "balance":
        extra["alarm:once"] = _alarm(1, enabled=True, wake_action="memory_2", hour=23, minute=59)
    extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    extra["stop:running_memory"] = steps(method("preset_memory", 1), method("stop_all"))
    if route.sid == "simmons_blue":
        extra["stop_during_save"] = stop(method("program_memory", 1), scheduled=True, after_s=1)
    if layout == "motion4":
        extra.update(
            {
                "alarm:daily": _alarm(
                    3, enabled=True, days=tuple(range(7)), wake_action="lounge", hour=6, minute=0
                ),
                "fault:link_loss": method("hold_control", "first_up", 1000),
                "after_reconnect:move": press("first_down"),
                "after_reconnect:alarms": press("refresh_alarms"),
            }
        )
    return Recipe(
        SimmonsBlue(layout),
        lease_control="first_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=120 if layout == "motion4" else None,
    )
