"""ISleep 1.6.3, accepted revision 002, P1.

E-DISCOVERY, E-SESSION and E-PARSERS describe the room and mesh handshake.
E-VARIANTS, E-BUILDER and E-JS-CONTROL give the rendered layouts and keys.
The wrapper service, room, addresses, feedback timing and link loss are
synthetic. The app sends one press and one release on a 50 ms queue.
The capture records Home Assistant's own send timing.
Controls are write-only. Light, timer and strength are local intent. The
phone dispatches alarm presets. No bed clock or position feedback is known.
"""

from __future__ import annotations

from scripts.wire_calls import Description, method

from . import Notify, Recipe, Route

_WRITE = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
_NOTIFY = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
_BROADCAST = bytes.fromhex("ffffffff")
_MAC = bytes.fromhex("ffeeddccbbaa")
_ENROLL = "button:isleep_enroll"
# Each axis starts an up/down/release triple. The right and both banks
# belong only to role 1 on the split product exercised here.
_AXES = {129: (1, 4, 7), 132: (122, 4, 1, 131, 7), 143: (1, 4, 7, 10, 13, 16, 19, 22, 25)}
_SINGLE_KEYS = {
    28,  # Flat
    *range(37, 40),  # Save
    *range(41, 44),  # Recall
    71,
    72,  # Massage
    *range(83, 86),  # Timers
    92,
    93,  # Light
    98,
    101,  # Zero gravity, anti-snore
    *range(107, 120, 3),  # Patterns and cancellation
}
_SPLIT_KEYS = {
    *range(28, 31),
    *range(37, 40),
    *range(41, 44),
    *range(45, 48),
    *range(49, 52),
    *range(53, 56),
    *range(57, 60),
    *range(71, 77),
    *range(83, 104),
    *range(107, 122),
}


class ISleep:
    loss_deadline_ms = 7

    def __init__(self, route: Route) -> None:
        self.product = route.entry_data["product_type"]
        self.room = route.entry_data["kaidi_room_id"].to_bytes(4, "little", signed=True)
        options = route.receiver_options
        self.own = bytes.fromhex(options.get("own", "efcdab90"))
        self.target = bytes.fromhex(options.get("target", "78563412"))
        self.link_loss = options.get("link_loss", False)
        self.fresh = options.get("fresh_room", False)
        self.assigned = not self.fresh
        self.pending_ack = False
        self.phase = "offline"
        self.parameter = 0
        self.release: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.release is not None:
                raise ValueError("ISleep movement ended without its release")
            return b""
        if action == "disconnect":
            if self.link_loss and self.phase == "ready":
                # Exercise both zero-address sentinels on the replacement link.
                self.own = self.target = bytes(4)
            self.phase = "offline"
            self.release = None
            return b""
        if action == "subscribe" and uuid == _NOTIFY and self.phase == "offline":
            self.phase = "subscribed"
            return b""
        if action != "write" or uuid != _WRITE or self.phase == "offline":
            raise ValueError(f"ISleep unexpected GATT {action} on {uuid}")

        source = self.own if self.own != bytes(4) else _BROADCAST
        if self.phase == "subscribed" and not self.assigned:
            if data != b"\x01\x03" + self.room + b"1122" + bytes(4):
                raise ValueError("ISleep requires fresh enrollment into the selected room")
            self.assigned = self.pending_ack = True
            self.phase = "enrolling"
            notify(_NOTIFY, bytes.fromhex("020300"))
        elif self.phase == "subscribed":
            if data != b"\x01\x16\x01" + self.room + b"1122":
                raise ValueError("ISleep expected authentication for the selected room")
            self.phase = "joined"
            notify(_NOTIFY, bytes.fromhex("021600"))
            notify(_NOTIFY, b"\x01\x0a" + self.own)
        elif self.phase == "joined":
            if data != b"\x03" + _BROADCAST + b"\xfe" + source:
                raise ValueError("ISleep expected a ping from the current source")
            self.phase = "ready"
            notify(_NOTIFY, b"\x03" + bytes(4) + b"\xff" + _MAC + self.target)
        elif self.phase == "ready":
            if (
                len(data) != 14
                or data[:11] != b"\x03" + self.target + b"\x20" + source + b"\x01"
                or data[13]
            ):
                raise ValueError("ISleep invalid control or stale mesh route")
            self._control(data[11], data[12])
        else:
            raise ValueError("ISleep enrollment must end with a disconnect")
        return b""

    def _control(self, opcode: int, parameter: int) -> None:
        if self.pending_ack:
            if opcode != 0x45 or parameter:
                raise ValueError("ISleep expected the post-enrollment acknowledgment")
            self.pending_ack = False
            return
        if self.release is not None and opcode != self.release:
            raise ValueError("ISleep expected a release of the original axis and side")
        split = self.product == 143
        if opcode in ({77, 78, 81} if split else {77, 79}):
            if parameter > 100:
                raise ValueError("ISleep strength exceeds 100")
            self.parameter = parameter
            return
        if parameter != self.parameter:
            raise ValueError("ISleep dropped the last strength")
        for start in _AXES[self.product]:
            if start <= opcode <= start + 2:
                self.release = None if opcode == start + 2 else start + 2
                return
        if opcode not in (_SPLIT_KEYS if split else _SINGLE_KEYS):
            raise ValueError(f"Unknown ISleep {self.product} control {opcode:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.link_loss
            and (name, error, detail)
            == (
                "fault:link_loss",
                "ConnectionError",
                "GATT link lost during write",
            )
        ):
            return "The injected disconnect interrupts the ISleep light write."
        if error != "ValueError":
            return None
        if not declared and self.product in (129, 143):
            for axis in ("head", "lumbar"):
                if (
                    name in {f"{axis}_up", f"{axis}_down", f"{axis}_stop"}
                    and detail == f"This bed model has no {axis} control"
                ):
                    return f"ISleep product {self.product} has no separate {axis} axis."
        if (
            declared
            and name == _ENROLL
            and not self.fresh
            and detail == "Enrollment requires this bed's live unprovisioned mode09 advertisement"
        ):
            return "Enrollment requires a matching fresh mode09 advertisement."
        if declared and self.product == 143:
            if (
                name == "isleep:foot_50"
                and detail == "Choose a massage zone this bed offers and a strength from 0 to 100"
            ):
                return "Product 143 only renders the head strength slider."
            if name == "isleep:timer_45" and detail == "Choose a massage timer this bed offers":
                return "Product 143 offers only 10, 20 and 30 minute timers."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "isleep" or route.entry_data.get("product_type") not in _AXES:
        return None
    if (
        route.entry_data["product_type"] == 143
        and route.entry_data.get("kaidi_sofa_acu_no", 2) == 2
    ):
        return None
    bed = ISleep(route)
    extra: dict[str, Description] = {}
    first_move = "head_up" if bed.product == 132 else "back_up"
    session = ("authenticated", "live_roster", "pending_enrollment_ack")
    observe = {first_move: session}
    if bed.fresh:
        observe[_ENROLL] = ("pending_enrollment_ack",)
    if bed.product == 143:
        extra.update(
            {
                "isleep:foot_50": method("set_massage_intensity", "foot", 50),
                "isleep:timer_45": method("set_massage_timer", 45),
                "isleep:repeat_pattern_3": method("set_pattern", 3),
                "isleep:left_head_50": {
                    **method("set_massage_intensity", "head", 50),
                    "side": "left",
                },
                "isleep:left_raise": {**method("move_back_up"), "side": "left"},
                "isleep:right_raise": {**method("move_back_up"), "side": "right"},
                "isleep:right_timer_20": {**method("set_massage_timer", 20), "side": "right"},
                "isleep:right_timer_repeat": {**method("set_massage_timer", 20), "side": "right"},
                "isleep:both_flat": method("preset_flat"),
            }
        )
    if bed.link_loss:
        extra.update(
            {
                "isleep:head_50": method("set_massage_intensity", "head", 50),
                "fault:link_loss": method("lights_on"),
                "after_reconnect:raise": method("move_back_up"),
            }
        )
        observe["after_reconnect:raise"] = session
    return Recipe(
        bed,
        first_command=_ENROLL if bed.fresh else None,
        observe_after=observe,
        extra=extra,
        loss_after_ms=3 if bed.link_loss else None,
        renew=(1200, 800),
        stop_ms=1375,
    )
