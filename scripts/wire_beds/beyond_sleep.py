"""Beyond Sleep 1.0.0 (8), com.okin.bedding.sonic.vibra_sonic, corrected A36.

P1 uses the rechecked manufacturer selector and a per-gesture UART STOP.
P2 covers only the existing Vibra Sonic mattress vibration controls on its
own link. Neither listener parses ordinary feedback. Revision, manufacturer
values, link loss and the change of manufacturer on reconnect are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, ReadDenied, Recipe, Route

BED_TYPES = ("beyond_sleep", "vibra_sonic")
_UART = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_RECEIVE = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
_INFO = "0000180a-0000-1000-8000-00805f9b34fb"
_REVISION = "00002a28-0000-1000-8000-00805f9b34fb"
_MANUFACTURER = "00002a29-0000-1000-8000-00805f9b34fb"
_MATTRESS = "0000ab00-0000-1000-8000-00805f9b34fb"
_AB01 = "0000ab01-0000-1000-8000-00805f9b34fb"
_AB02 = "0000ab02-0000-1000-8000-00805f9b34fb"

_WAKE = bytes.fromhex("5a0b00a5")
_P1A = {
    bytes.fromhex("5a01031030") + bytes((op, 0xA5))
    for op in bytes.fromhex("00 01 02 03 0c 0d 10 13 16 1a 1b 71 90 94 95 96")
}
_P1B = {
    bytes.fromhex(f"0502{mask}00")
    for mask in (
        "00000001",
        "00000002",
        "00000004",
        "00000008",
        "00000005",
        "0000000a",
        "08000000",
        "00001000",
        "00008000",
        "00010000",
        "00040000",
        "80001000",
        "08010000",
        "08040000",
        "88000000",
    )
} | {bytes.fromhex("08020002000000000000")}  # Light uses its own ten-byte frame.
_OPCODE_STOP = bytes.fromhex("5a010310300fa5")
_MASK_STOP = bytes.fromhex("05020000000000")


class Base:
    """The same wake precedes either format, even when the selector read fails."""

    loss_write_count = 2
    loss_deadline_ms = 200  # The next 100 ms tick sees the lost link.

    def __init__(
        self,
        has_manufacturer: bool,
        *,
        manufacturer: str | None = "",
        reconnect_manufacturer: str | None = None,
    ) -> None:
        self.has_manufacturer = has_manufacturer
        self.manufacturer = manufacturer
        self.reconnect_manufacturer = reconnect_manufacturer
        self.phase = "revision"
        self.opcode = False
        self.held: tuple[bytes, int] | None = None
        self.lost_head = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_head = (
                self.reconnect_manufacturer is not None
                and self.held is not None
                and self.held[0] == bytes.fromhex("5a0103103000a5")
            )
            if self.reconnect_manufacturer is not None:
                self.manufacturer = self.reconnect_manufacturer
            self.phase, self.opcode, self.held = "revision", False, None
        elif (self.phase, action, uuid) == ("revision", "read", _REVISION):
            self.phase = "subscribe"
            return b"1.2.3"
        elif (self.phase, action, uuid) == ("subscribe", "subscribe", _RECEIVE):
            self.phase = "wake"
        elif (self.phase, action, uuid, data) == ("wake", "write", _WRITE, _WAKE):
            self.phase = "manufacturer" if self.has_manufacturer else "ready"
        elif (self.phase, action, uuid) == ("manufacturer", "read", _MANUFACTURER):
            if self.manufacturer is None:
                raise ReadDenied("Beyond Sleep manufacturer read denied")
            self.opcode = self.manufacturer.lower() == "star"
            self.phase = "ready"
            return self.manufacturer.encode("latin-1")
        elif self.phase == "ready" and action == "before":
            if self.held is not None:
                raise ValueError("Missing Beyond Sleep STOP before the next gesture")
        elif self.phase == "ready" and action == "write" and uuid == _WRITE:
            if data == (_OPCODE_STOP if self.opcode else _MASK_STOP):
                self.held = None
            elif data not in (_P1A if self.opcode else _P1B):
                raise ValueError("Unknown Beyond Sleep key for this manufacturer")
            elif self.held is not None and self.held != (data, now_ms - 100):
                raise ValueError("Expected a 100 ms refresh of the same key or STOP")
            else:
                self.held = (data, now_ms)
        else:
            raise ValueError(f"Unexpected Beyond Sleep {action} on {uuid} during {self.phase}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_head
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped after the first head-up refresh, before release."
        return None


_STEPS = {bytes.fromhex("a501000200a8fb"), bytes.fromhex("a501000100a7fb")}
_VIBRATION = _STEPS | {
    bytes.fromhex("a501000001a7fb"),
    bytes.fromhex("a501001000b6fb"),
    bytes.fromhex("a501000400aafb"),
    bytes.fromhex("a501000800aefb"),
}
_BASE_PROBES = {
    f"{motor}_{key}" for motor in ("head", "back", "legs", "feet") for key in ("up", "down", "stop")
} | {"preset_flat", "memory_recall_1", "memory_program_1"}


class VibraSonic:
    """Separate mattress accessory. Only intensity steps repeat, with no release packet."""

    def __init__(self) -> None:
        self.subscribed = False
        self.previous: tuple[bytes, int] | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _AB02 and not self.subscribed:
            self.subscribed = True
        elif action == "before" and self.subscribed:
            self.previous = None
        elif action == "write" and self.subscribed and uuid == _AB01 and data in _VIBRATION:
            if self.previous is not None and (
                data not in _STEPS or self.previous != (data, now_ms - 250)
            ):
                raise ValueError("Only a 250 ms Vibra Sonic intensity repeat is allowed")
            self.previous = data, now_ms
        else:
            raise ValueError("Unexpected Vibra Sonic vibration exchange")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name in _BASE_PROBES
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support base movement or memory."
        ):
            return "The Vibra Sonic mattress has no adjustable-base motor or memory keys."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant not in (None, "auto"):
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})

    def offers(service: str, char: str, *roles: str) -> bool:
        return services.get(service, ()).count(char) == 1 and not set(roles).isdisjoint(
            props.get(char, props.get("*", roles))
        )

    mattress = route.bed_type == "vibra_sonic"
    service, tx, rx = (_MATTRESS, _AB01, _AB02) if mattress else (_UART, _WRITE, _RECEIVE)
    if not offers(service, tx, "write-without-response") or not offers(
        service, rx, "notify", "indicate"
    ):
        return None
    if mattress:
        return Recipe(
            VibraSonic(),
            lease_control="vibration_up",
            renew=(1200, 800),
            stop_ms=1625,
            extra={"hold_mode_long": method("hold_control", "mode", 1600)},
        )
    manufacturer = _MANUFACTURER in services.get(_INFO, ())
    if not offers(_INFO, _REVISION, "read") or (
        manufacturer and not offers(_INFO, _MANUFACTURER, "read")
    ):
        return None
    base = Base(manufacturer, **route.receiver_options)
    diagnostics = ("software_revision", "dialect")
    observe = {"head_up": diagnostics}
    extra = {}
    if base.reconnect_manufacturer is not None:
        extra["fault:link_loss"] = method("hold_control", "head_up", 1000)
        extra["after_reconnect:head_up"] = method("move_head_up")
        observe.update(dict.fromkeys(extra, diagnostics))
    return Recipe(
        base,
        lease_control="head_up",
        renew=(1200, 800),
        observe_after=observe,
        extra=extra,
        loss_after_ms=150 if extra else None,
    )
