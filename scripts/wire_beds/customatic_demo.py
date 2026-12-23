"""Independence 1.1.0 (5), com.okin.bedding.customaticdemo.

The resume query, ordinary controls and status offsets come from the app.
The reported timer cycle, initial demo, transient problem, manufacturer,
write property, response timing and link loss are synthetic. Status is not
a per-write acknowledgement. HA runs one confirmed sit/flat cycle.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method, press

from . import Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_NOTIFY = "62741625-52f9-8864-b1ab-3b3a8d65950b"
_CCCD = "00002902-0000-1000-8000-00805f9b34fb"
_DIS = "0000180a-0000-1000-8000-00805f9b34fb"
_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
_QUERY = bytes.fromhex("040400000000")
_TIMER = 0x200
_KEYS = {
    1,
    2,
    4,
    8,
    0x10,
    0x20,
    0x40,
    0x80,  # Head, foot, rotation and seat
    0x100000,
    0x80000,  # Auto flat, auto sit
    0x20000,
    0x40000000,
    _TIMER,  # Light toggle, auto and timer cycle
}


class Independence:
    loss_deadline_ms = 300

    def __init__(
        self, *, timer: int = 1, demo: bool = False, problem_on_cycle: int | None = None
    ) -> None:
        self.subscribed = False
        self.queried = False
        self.pressed = 0
        self.pulses = 0
        self.stops = 0
        self.timer = timer
        self.demo = demo
        self.cycles = 0
        self.problem_on_cycle = problem_on_cycle
        self.reported_problem = False
        self.lost_back_up = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_back_up = self.pressed == 1 and self.pulses == 1
            self.subscribed = self.queried = False
            self.pressed = self.pulses = self.stops = 0
        elif action == "before":
            if self.pressed or self.stops % 2:
                raise ValueError("Missing Independence neutral pair")
            self.stops = 0
        elif action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == _WRITE and self.subscribed:
            if not self.queried and data == _QUERY:
                self.queried = True
                self._status(notify)
            elif self.queried:
                self._control(data, notify)
            else:
                raise ValueError("Missing Independence resume query")
        elif (
            action == "read"
            and uuid == _MANUFACTURER
            and self.queried
            and not (self.pressed or self.stops)
        ):
            return b"Test Bedding"
        else:
            raise ValueError(f"Unexpected Independence {action} on {uuid}")
        return b""

    def _control(self, data: bytes, notify: Notify) -> None:
        if len(data) != 14 or data[:2] != b"\x0c\x02" or data[6:] != bytes(8):
            raise ValueError("Invalid Independence frame")
        key = int.from_bytes(data[2:6])
        if not key:
            self.pressed = self.pulses = 0
            self.stops += 1
            return
        if key not in _KEYS or self.pressed not in (0, key) or self.stops % 2:
            raise ValueError("Invalid Independence press or incomplete release")
        self.stops = 0
        self.pressed = key
        self.pulses += 1
        if key == _TIMER and self.pulses == 1:
            self.cycles += 1
            self.timer = self.timer % 3 + 1
            self.demo = False
            self._status(notify)

    def _status(self, notify: Notify) -> None:
        # Inject a transient protection flag independently of the timer value.
        problem = self.cycles == self.problem_on_cycle
        self.reported_problem |= problem
        notify(_NOTIFY, bytes(10) + bytes((self.timer, 0, 0, 3 if self.demo else 0, 0, problem)))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_back_up
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped during a head lift, before the next refresh and neutral pair."
        if error != "ServiceValidationError":
            return None
        if declared:
            if (
                name == "demo:problem"
                and self.reported_problem
                and detail == "The bed reports a problem. Clear it before running the demo."
            ):
                return "The protection report blocks the confirmed demo until the problem clears."
        elif (
            name == "memory_recall_1" and detail == "Contract Test Bed does not support memory."
        ) or (
            name == "memory_program_1"
            and detail == "Contract Test Bed does not support memory programming."
        ):
            return "Independence has auto sit and flat but no memory slots."
        return None


def build(route: Route) -> Recipe | None:
    if (
        route.bed_type != "customatic_demo"
        or route.variant not in (None, "auto")
        or route.layout.get("services") != {_SERVICE: [_WRITE, _NOTIFY], _DIS: [_MANUFACTURER]}
        or route.layout.get("properties")
        != {_WRITE: ["write"], _NOTIFY: ["notify"], _MANUFACTURER: ["read"]}
        or route.layout.get("descriptors", {}).get(_NOTIFY) != [_CCCD]
    ):
        return None
    return Recipe(
        bed=Independence(**route.receiver_options),
        lease_control="back_up",
        renew=(1200, 800),
        loss_after_ms=50,
        extra={
            "demo:problem": method("run_demo"),
            "timer:cycle": press("customatic_demo_light_timer_cycle"),
            # The second phase starts at +120 s, beyond the normal command budget.
            "demo:confirmed": {
                **method("run_demo"),
                "limits": {"hold_cap_ms": None, "budget_ms": 125000},
            },
            # The demo's last flat still runs after its release.
            "demo:stop": method("stop_all"),
            "fault:link_loss": cover("back", "open"),
            "after_reconnect:seat": cover("seat", "open"),
        },
    )
