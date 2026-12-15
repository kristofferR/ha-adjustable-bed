"""INTEX Air Mattress Remote 1.6 (6), E04–E11 and V063–V083.

This synthetic pump starts with the example pressures. It moves one step on a
key, echoes a pressure setting immediately and issues one replay request.
Timing and physical effects are illustrative. There are no position motors.
"""

from __future__ import annotations

from scripts.wire_calls import method, press, steps

from . import Notify, Recipe, Route, gatt_properties

_SERVICE = "0000fee0-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fee2-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fee4-0000-1000-8000-00805f9b34fb"
_SCREENS = {"AIRBED-01": 241, "AIRBED-10": 242, "MEDIUM": 245}
_BASE_PROBES = {
    f"{axis}_{direction}"
    for axis in ("head", "back", "legs", "feet")
    for direction in ("up", "down", "stop")
} | {"preset_flat", "memory_recall_1", "memory_program_1"}


class Mattress:
    def __init__(self, screen: int) -> None:
        self.screen = screen
        self.pressures = {241: [0], 242: [35, 60], 245: [34]}[screen]
        self.subscribed = False
        self.requested = False

    def respond_gatt(
        self,
        action: str,
        service: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("INTEX requires FEE0")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            return b""
        if action == "subscribe" and uuid == _NOTIFY:
            self.subscribed = True
            self._heartbeat(notify)
            if self.screen == 245:
                notify(_NOTIFY, bytes.fromhex("ffff05f588007c"))
            return b""
        if action != "write" or uuid != _WRITE or not self.subscribed:
            raise ValueError("Unexpected INTEX GATT operation")
        if (
            len(data) < 8
            or data[:2] != b"\x88\x88"
            or data[2] != len(data) - 2
            or data[3] != self.screen
            or sum(data) % 255
            or not data[-1]
        ):
            raise ValueError("Invalid INTEX envelope")
        if self.screen == 245 and data[4] == 136 and len(data) == 11:
            if not data[5:10].hex().isdigit():
                raise ValueError("Invalid clock digits")
        elif data[4] == 12 and self.screen != 241 and len(data) == 8:
            if data[5] not in (161, 162) or (
                self.screen == 245 and (data[5] != 161 or data[6] not in range(0, 101, 10))
            ):
                raise ValueError("Invalid pressure")
            self.pressures[data[5] - 161] = data[6]
            self._heartbeat(notify)
        elif data[4] == 1 and len(data) == 8 and data[6] == 0 and data[5].bit_count() == 1:
            index = data[5].bit_length() - 1
            if self.screen != 241 and index >= 6:
                raise ValueError("Unknown INTEX key")
            mask = ((1, 2, 4, 8) if self.screen == 241 else (1, 8, 16))[index // 2]
            if self.screen != 241 and mask in (1, 8):
                self.pressures = [
                    min(100, max(0, p + (5 if mask == 1 else -5))) for p in self.pressures
                ]
            self._heartbeat(notify, mask, mask if index % 2 else 0)
            if self.screen != 242 and not self.requested:
                self.requested = True
                notify(
                    _NOTIFY,
                    bytes.fromhex("ffff06f1eeaa016d" if self.screen == 241 else "ffff06f5eeaa0169"),
                )
        else:
            raise ValueError("Unknown INTEX command")
        return b""

    def _heartbeat(self, notify: Notify, active: int = 0, held: int = 0) -> None:
        body = bytes(
            (255, 255, 6 + len(self.pressures), self.screen, 1, *self.pressures, active, held)
        )
        notify(_NOTIFY, body + bytes([255 - sum(body) % 255]))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            not declared
            and name == "sync_clock"
            and self.screen != 245
            and error == "ServiceValidationError"
            and detail == "Contract Test Bed does not support clock synchronization."
        ):
            return "Only Medium accepts a clock setting."
        if (
            not declared
            and name in _BASE_PROBES
            and error == "ServiceValidationError"
            and detail
            == "Contract Test Bed does not support adjustable base motors or position presets."
        ):
            return "INTEX controls the air pump only."
        return None


def build(route: Route) -> Recipe | None:
    token = route.entry_data.get("product_type")
    chars = route.layout["services"].get(_SERVICE, ())
    if (
        route.bed_type != "intex"
        or token not in _SCREENS
        or token != route.entry_data.get("ble_device_name")
        or _WRITE not in chars
        or _NOTIFY not in chars
        or "notify" not in gatt_properties(route.layout, _NOTIFY)
        or not {"write", "write-without-response"}.intersection(
            gatt_properties(route.layout, _WRITE)
        )
    ):
        return None
    extra = {}
    if token == "AIRBED-10":
        for side in ("left", "right"):
            extra[f"stop:{side}"] = steps(press(f"intex_select_{side}"), method("stop_all"))
        extra["switch"] = steps(press("intex_select_left"), press("intex_select_right"))
        # Let each prior target reach the pump, including the unedited switch target.
        for label, action in (
            ("edit:right:down", "decrease_right"),
            ("edit:right:up", "increase_right"),
            ("switch:left", "select_left"),
            ("edit:left:down", "decrease_left"),
            ("edit:left:up", "increase_left"),
            ("reselect:left", "select_left"),
        ):
            extra[label] = {
                **press(f"intex_{action}"),
                "before": {"wait_ms": 3100},
            }
    return Recipe(
        Mattress(_SCREENS[token]), lease_control="inflate", renew=(1200, 800), extra=extra
    )
