"""CHEERS Smart Bed P1 and CHEERS 5-Star Mattress (com.manwah.wxcd 1.3.0).

The frozen command tables describe one FFF3 press and its matching release.
Smart Bed 1.0.1 and 5-Star Mattress initialize each saved-address session.
All apps inherit the characteristic write type. Properties, press duration
and link loss are synthetic. No read, acknowledgement, position report or
global STOP is defined for the ordinary bed screen. A lost release records
uncertainty, without assuming that the hardware stopped.
"""

from scripts.wire_calls import cover, method, stop

from . import Notify, Recipe, Route

_SERVICE = "0000fff0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff3-0000-1000-8000-00805f9b34fb"
_INITIALIZE = bytes.fromhex("41542b415554483d313233343536")
_RELEASE = {b"AT+IO2=0": b"AT+IO2=1", b"AT+IO3=0": b"AT+IO3=1"}
_SECTIONS = {
    f"{axis}_{direction}"
    for axis in ("head", "back", "legs", "feet")
    for direction in ("up", "down")
}


class StorageBed:
    loss_deadline_ms = 607  # Delivered press, 500 ms hold, 100 ms until release.
    loss_write_count = 1

    def __init__(self, initialize: bool, drop: bool) -> None:
        self.initialize = initialize
        self.drop = drop
        self.ready = not initialize
        self.pending: bytes | None = None
        self.lost_release: bytes | None = None

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("Wrong Smart Bed service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_release = self.lost_release or self.pending
            self.pending = None
            self.ready = not self.initialize
        elif action == "before":
            if self.pending is not None:
                raise ValueError("Missing directional release before next command")
            if not self.ready:
                raise ValueError("Missing Smart Bed initialization")
        elif action != "write" or uuid != _WRITE:
            raise ValueError("Unexpected Smart Bed operation")
        elif not self.ready:
            if data != _INITIALIZE:
                raise ValueError("Expected Smart Bed initialization")
            self.ready = True
        elif self.lost_release is not None:
            raise ValueError("Movement or stale release after losing the original link")
        elif self.pending is not None:
            if data != self.pending:
                raise ValueError("Expected the matching directional release")
            self.pending = None
        elif data in _RELEASE:
            self.pending = _RELEASE[data]
        else:
            raise ValueError("Expected a Smart Bed press")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if self.drop and self.lost_release == b"AT+IO3=1" and declared:
            if (
                name == "fault:link_loss"
                and error == "BedNotConnectedError"
                and detail
                == "The bed is not connected. Check that it is powered on and in range, then try again."
            ):
                return "The original link dropped after the lower press and before its release."
            if (
                self.ready
                and name == "after_reconnect:blocked"
                and error == "HomeAssistantError"
                and detail
                == "Home Assistant could not confirm that the bed received Stop on the original Bluetooth connection."
            ):
                return "Reinitializing the link cannot confirm the previous directional release."
        if declared or error != "ServiceValidationError":
            return None
        if (
            name in _SECTIONS
            and detail == "Contract Test Bed does not support independent bed sections."
        ):
            return "The storage platform has one lift and no independent sections."
        if name == "preset_flat" and detail == "Contract Test Bed does not support flat preset.":
            return "The storage platform has no flat preset."
        if (
            name in ("memory_recall_1", "memory_program_1")
            and detail == "Contract Test Bed does not support memory presets."
        ):
            return "The storage platform has no memory slots."
        return None


def build(route: Route) -> Recipe | None:
    initialize = route.variant in ("storage_101", "five_star")
    parts = ("storage_platform",) if initialize else ("storage_platform", "bed_movement")
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    props = route.layout.get("properties", {})
    writable = {"write", "write-without-response"}
    drop = route.receiver_options.get("drop_during_lower") is True
    if (
        route.bed_type != "cheers_smart_bed"
        or (not initialize and route.variant not in (None, "auto"))
        or route.entry_data.get("product_type", "storage_platform") not in parts
        or chars.count(_WRITE) != 1
        or not writable.intersection(props.get(_WRITE, props.get("*", writable)))
        or (route.receiver_options and not (initialize and drop and len(route.receiver_options) == 1))
    ):
        return None
    extra = {}
    if drop:
        extra["fault:link_loss"] = method("hold_control", "lift_down", 500)
        extra["after_reconnect:blocked"] = method("hold_control", "lift_up", 500)
    elif route.variant != "storage_101":
        extra["stop:before_press"] = stop(cover("lift", "open"), False, 0.05)
    return Recipe(
        StorageBed(initialize, drop),
        lease_control="lift_up",
        renew=(1200, 800),
        loss_after_ms=150 if drop else None,
        extra=extra,
    )
