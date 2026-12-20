"""vibrasonic 1.0.7 (26041101), P1 keys and P2 firmware. Synthetic version reply."""

from scripts.wire_calls import method

from . import Notify, Recipe, Route, gatt_properties

_SERVICE = "0000ab00-0000-1000-8000-00805f9b34fb"
_WRITE = "0000ab01-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000ab02-0000-1000-8000-00805f9b34fb"
_KEYS = {
    "a501000001a7fb", "a501000002a8fb", "a501000004aafb", "a501000008aefb",
    "a501000010b6fb", "a501000020c6fb", "a501000040e6fb", "a50100008026fb",
    "a501000100a7fb", "a501000200a8fb", "a501000400aafb", "a501000800aefb",
    "a501001000b6fb", "a501002000c6fb",
}
_BASE_PROBES = {
    f"{motor}_{key}" for motor in ("head", "back", "legs", "feet") for key in ("up", "down", "stop")
} | {"preset_flat", "memory_recall_1", "memory_program_1"}


class Audio:
    subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            return b""
        elif action == "write" and uuid == _WRITE:
            if data.hex() == "55aa020405" and self.subscribed:
                notify(_NOTIFY, bytes.fromhex("0000041341"))
            elif data.hex() not in _KEYS:
                raise ValueError("Unexpected vibrasonic frame")
        else:
            raise ValueError("Expected one vibrasonic key or version exchange")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared and name in _BASE_PROBES and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support base movement or memory."
        ):
            return "The audio controller has no base movement or memory keys."
        return None


def build(route: Route) -> Recipe | None:
    chars = route.layout["services"].get(_SERVICE, ())
    if (
        chars.count(_WRITE) != 1 or chars.count(_NOTIFY) != 1
        or "write-without-response" not in gatt_properties(route.layout, _WRITE)
        or not {"notify", "indicate"}.intersection(gatt_properties(route.layout, _NOTIFY))
    ):
        return None
    # Interrupt the single long press during its 7 ms simulated write.
    return Recipe(
        Audio(), lease_control="massage", renew=(1200, 805), stop_ms=2002,
        extra={"long_play": method("hold_control", "play_pause", 2500)},
    )
