"""PMT (SMART CONTROL) 1.0.4 (4), three button-count recliner layouts.

The receiver never answers a key. Its services are those a DA1458x exposes; the
second writable control characteristic and Immediate Alert are synthetic.
"""

from . import Notify, Recipe, Route, gatt_properties

_CONTROL = "0000aa5c-0000-1000-8000-00805f9b34fb"
_ALERT = "00001802-0000-1000-8000-00805f9b34fb"
_REPLY = "00005a33-0000-1000-8000-00805f9b34fb"
_LIGHT = "683031303030303030313239313d16"
_BACK = {"683031303030303030313036313816", "683031303030303030313039313b16"}
_LEGS = {"683031303030303030313034313616", "683031303030303030313037313916"}
_COMBINED = {"683031303030303030313237313b16", "683031303030303030313238313c16"}
_LAYOUT_MOTORS = {
    "6": _BACK | _LEGS | _COMBINED,
    "4": _BACK | _LEGS,
    "2": _COMBINED,
}
_REFUSED = {
    "preset_flat": "Contract Test Bed does not support a flat preset.",
    "memory_recall_1": "Contract Test Bed does not support memory presets.",
    "memory_program_1": "Contract Test Bed does not support memory presets.",
    "head_up": "Contract Test Bed does not support the back motor.",
    "head_down": "Contract Test Bed does not support the back motor.",
    "back_up": "Contract Test Bed does not support the back motor.",
    "back_down": "Contract Test Bed does not support the back motor.",
    "legs_up": "Contract Test Bed does not support the legs motor.",
    "legs_down": "Contract Test Bed does not support the legs motor.",
    "feet_up": "Contract Test Bed does not support the legs motor.",
    "feet_down": "Contract Test Bed does not support the legs motor.",
}


class Receiver:
    def __init__(self, writers: list[str], alerts: list[str], layout: str) -> None:
        self.writers, self.alerts = writers, alerts
        self.motors = _LAYOUT_MOTORS[layout]
        self.due = 0  # The control characteristic the current refresh must reach next.
        self.refresh: tuple[str, int] | None = None
        self.subscribed = self.alerted = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self.due = 0  # A STOP can end the last refresh between two characteristics.
            return b""
        if action == "disconnect":
            if self.alerts and not self.alerted:
                raise ValueError("The app writes the alert before it disconnects")
            return b""
        if action == "subscribe" and uuid == _REPLY and not self.subscribed:
            self.subscribed = True
            return b""
        if action != "write" or not self.subscribed or self.alerted:
            raise ValueError("Unexpected operation")
        if uuid in self.alerts and data == b"\x04":
            self.alerted = True
            return b""
        frame = data.hex()
        if frame != _LIGHT and frame not in self.motors or uuid != self.writers[self.due]:
            raise ValueError("Unknown key for this layout or characteristic out of order")
        if self.due == 0 and frame in self.motors:
            if self.refresh is not None and self.refresh[0] == frame and now_ms - self.refresh[1] < 60:
                raise ValueError("A held key refreshes every 60 ms")
            self.refresh = frame, now_ms
        self.due = (self.due + 1) % len(self.writers)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError" and _REFUSED.get(name) == detail:
            return "This PMT layout has no such key."
        return None


def build(route: Route) -> Recipe | None:
    layout = route.entry_data.get("product_type", "6")
    if layout not in _LAYOUT_MOTORS:
        return None

    def writable(service: str) -> list[str]:
        return [
            uuid for uuid in route.layout["services"].get(service, ())
            if {"write", "write-without-response"}.intersection(gatt_properties(route.layout, uuid))
        ]

    if not (writers := writable(_CONTROL)):
        return None
    return Recipe(Receiver(writers, writable(_ALERT), layout), renew=(1200, 800), stop_ms=2010)
