"""Spirit Adaptix / Swiss Sense 2.070601.18.20 (5) and OCTO-Intelligent Home 1.1.3 (13).

The receiver never answers a key. Its services are those a DA1458x exposes; the
second writable control characteristic and Immediate Alert are synthetic.
"""

from . import Notify, Recipe, Route, gatt_properties

BED_TYPES = ("swiss_sense", "octo_intelligent_home")
_CONTROL = "0000aa5c-0000-1000-8000-00805f9b34fb"
_ALERT = "00001802-0000-1000-8000-00805f9b34fb"
_REPLY = "00005a33-0000-1000-8000-00805f9b34fb"
_FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
_FIRMWARE_BYTES = bytes.fromhex("56312e3032")  # "V1.02"
_LIGHT = "683031303030303030313239313d16"
_MOTORS = {
    "683031303030303030313036313816",
    "683031303030303030313039313b16",
    "683031303030303030313034313616",
    "683031303030303030313037313916",
    "683031303030303030313237313b16",
    "683031303030303030313238313c16",
}
_NO_PRESETS = {
    "preset_flat": "Contract Test Bed does not support a flat preset.",
    "memory_recall_1": "Contract Test Bed does not support memory presets.",
    "memory_program_1": "Contract Test Bed does not support memory presets.",
}


class Receiver:
    def __init__(
        self,
        writers: list[str],
        alerts: list[str],
        *,
        refresh_ms: int = 60,
        single_shot_light: bool = False,
        read_firmware: bool = False,
    ) -> None:
        self.writers, self.alerts = writers, alerts
        self.refresh_ms = refresh_ms
        self.single_shot_light = single_shot_light
        self.read_firmware = read_firmware
        self.due = 0  # The control characteristic the current refresh must reach next.
        self.alert_due = 0
        self.refresh: tuple[str, int] | None = None
        self.firmware_read = False
        self.subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self.due = 0  # A STOP can end the last refresh between two characteristics.
            self.refresh = None
            return b""
        if action == "disconnect":
            if self.alert_due != len(self.alerts):
                raise ValueError("The apps write the alert before they disconnect")
            return b""
        if action == "read" and uuid == _FIRMWARE:
            if not self.read_firmware or self.firmware_read or self.subscribed:
                raise ValueError("DIS firmware revision is read once before notification subscribe")
            self.firmware_read = True
            return _FIRMWARE_BYTES
        if action == "subscribe" and uuid == _REPLY:
            if self.subscribed or (self.read_firmware and not self.firmware_read):
                raise ValueError("Subscribe 5a33 once after any firmware read")
            self.subscribed = True
            return b""
        if action != "write" or not self.subscribed:
            raise ValueError("Unexpected operation")
        if (
            self.alert_due < len(self.alerts)
            and uuid == self.alerts[self.alert_due]
            and data == b"\x04"
        ):
            self.alert_due += 1
            return b""
        if self.alert_due > 0:
            raise ValueError("Unexpected control write after disconnect alert")
        frame = data.hex()
        if (frame != _LIGHT and frame not in _MOTORS) or uuid != self.writers[self.due]:
            raise ValueError("Unknown key or characteristic out of order")
        if frame in _MOTORS and self.due == 0:
            if (
                self.refresh is not None
                and self.refresh[0] == frame
                and now_ms - self.refresh[1] < self.refresh_ms
            ):
                raise ValueError(f"A held key refreshes every {self.refresh_ms} ms")
            self.refresh = frame, now_ms
        self.due = (self.due + 1) % len(self.writers)
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ServiceValidationError" and _NO_PRESETS.get(name) == detail:
            return (
                "The bed layout has six motor keys and a light toggle, without presets or memory."
                if self.single_shot_light
                else "The remote has seven hold keys, without presets or memory."
            )
        return None


def build(route: Route) -> Recipe | None:
    def writable(service: str) -> list[str]:
        return [
            uuid for uuid in route.layout["services"].get(service, ())
            if {"write", "write-without-response"}.intersection(gatt_properties(route.layout, uuid))
        ]

    if not (writers := writable(_CONTROL)):
        return None
    if route.bed_type == "octo_intelligent_home":
        has_firmware = any(
            _FIRMWARE in chars and "read" in gatt_properties(route.layout, _FIRMWARE)
            for chars in route.layout["services"].values()
        )
        return Recipe(
            Receiver(
                writers,
                writable(_ALERT),
                refresh_ms=100,
                single_shot_light=True,
                read_firmware=has_firmware,
            ),
            renew=(1200, 800),
            stop_ms=1350,
        )
    return Recipe(Receiver(writers, writable(_ALERT)), renew=(1200, 800), stop_ms=2010)
