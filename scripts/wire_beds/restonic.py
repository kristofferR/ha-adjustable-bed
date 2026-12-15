"""Restonic 1.0.1 (okin.bedding.restonic), arm64 E-GATT, E-UI and E-HOLD.

The 63 frozen literals include BOX1220's nine 0502 fallbacks. Each live control
streams, then sends two STOPs. Parser examples from E-P15 and E-P24 are
unsolicited, with synthetic timing at subscription and the first refresh.
Their stripped fields do not establish measured positions. BOX1220 has no
state parser. The 7 ms write time and the mid-press link loss are synthetic.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

from scripts.wire_calls import timed_move

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
# Frozen command column, write service / characteristic, notify service / characteristic.
_TRANSPORTS = {
    "box15": ("P1", "0000ffe5" + _BT, "0000ffe9" + _BT, "0000ffe0" + _BT, "0000ffe4" + _BT),
    "box1220": ("P2", "00001000" + _BT, "00001001" + _BT, "00001000" + _BT, "00001002" + _BT),
    "box24": ("P3", "6e400001" + _UART, "6e400002" + _UART, "6e400001" + _UART, "6e400003" + _UART),
}
_COMMON = {
    "underbedLighting",
    "zeroGravity",
    "footDown",
    "footUp",
    "headDown",
    "headUp",
    "flatPosition",
}
_MASSAGE_LUMBAR = {
    "massageSwitch",
    "waveAdd",
    "massageTimer",
    "footStrengthAdd",
    "headStrengthAdd",
    "lumbarDown",
    "lumbarUp",
}
_LAYOUTS = {
    "prime": _COMMON | {"m1", "anti"},
    "lombar": _COMMON | _MASSAGE_LUMBAR | {"m1", "lounge"},
    "infinity": _COMMON | _MASSAGE_LUMBAR | {"tv", "neckTiltDown", "neckTiltUp"},
}
_REPORTS = {
    "box15": ("ed800001020304", "00000000000000060300000000003200"),
    "box1220": (),
    "box24": ("a50c000001050203", "a50b0e002100030306"),
}
_REFRESH_MS = 200
_LOSS_MS = 155


@cache
def _frames() -> dict[str, dict[str, str]]:
    path = Path(__file__).resolve().parents[2] / "tests/fixtures/restonic/frames.json"
    return json.loads(path.read_text())


class Restonic:
    loss_deadline_ms = _REFRESH_MS  # First attempt to refresh on the lost link.

    def __init__(
        self, branch: str, product: str, samples: tuple[bytes, ...], *, loss: bool
    ) -> None:
        column, _, self.writer, _, self.notifier = _TRANSPORTS[branch]
        self.product = product
        self.reports = _REPORTS[branch]
        self.samples = samples
        self.loss = loss
        self.interrupted = False
        self.stop = bytes.fromhex(_frames()["stop"][column])
        # Neck/lumbar and massage switch/timer can share the exact same frame.
        self.controls = {bytes.fromhex(_frames()[key][column]) for key in _LAYOUTS[product]}
        self.head_up = bytes.fromhex(_frames()["headUp"][column])
        self._held: bytes | None = None
        self._last_ms = 0
        self._waiting_stop = False
        self._subscribed = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.notifier and not self._subscribed:
            self._subscribed = True
            for frame in self.reports:
                notify(self.notifier, bytes.fromhex(frame))
        elif action == "write" and uuid == self.writer and self._subscribed:
            self._write(data, now_ms, notify)
        elif action == "before":
            if self._held is not None or self._waiting_stop:
                raise ValueError("Restonic press or STOP pair left incomplete")
        elif (
            action == "disconnect"
            and self.loss
            and self._held == self.head_up
            and now_ms - self._last_ms == _LOSS_MS - 7
        ):
            self.interrupted = True
            self._held = None
            self._subscribed = False
        else:
            raise ValueError(f"Unexpected Restonic {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        elapsed = now_ms - self._last_ms
        if self._waiting_stop:
            if data != self.stop or elapsed != _REFRESH_MS:
                raise ValueError("Restonic requires a second STOP after 200 ms")
            self._waiting_stop = False
        elif data == self.stop:
            if self._held is not None and elapsed > _REFRESH_MS:
                raise ValueError("Restonic press went without refresh before STOP")
            self._held = None
            self._waiting_stop = True
        elif data not in self.controls:
            raise ValueError(f"Restonic frame unavailable on this route: {data.hex()}")
        elif self._held is not None:
            if self._held != data or elapsed != _REFRESH_MS:
                raise ValueError("Expected a matching Restonic 200 ms refresh or STOP")
            for sample in self.samples:
                notify(self.notifier, sample)
            self.samples = ()
        else:
            self._held = data
        self._last_ms = now_ms

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.interrupted
            and declared
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The injected loss interrupts head up before the first refresh."
        if error != "ServiceValidationError":
            return None
        action, _, direction = name.rpartition("_")
        absent_motors = {
            "prime": {"lumbar", "neck", "tilt"},
            "lombar": {"neck", "tilt"},
            "infinity": {"tilt"},
        }
        if self.product == "infinity":
            # The plan tries at least one slot even when the layout has zero.
            if (
                declared
                and name == "recall_memory_1"
                and detail == "Contract Test Bed does not support that Restonic memory."
            ):
                return "E-UI: Infinity has no M1 control to hold."
            if (
                not declared
                and name == "memory_recall_1"
                and detail == "Contract Test Bed does not support memory preset 1."
            ):
                return "E-UI: Infinity has no M1 control to tap."
        if declared:
            return None
        if (
            name == "memory_program_1"
            and detail == "Contract Test Bed does not support saving memory preset 1."
        ):
            return "E-UI: the app exposes no memory programming command."
        if (
            action in absent_motors[self.product]
            and direction in {"up", "down", "stop"}
            and (action != "neck" or direction != "stop")
            and detail == "Contract Test Bed does not support that Restonic motor."
        ):
            return f"E-UI: {self.product} has no separate {action} control."
        presets = {
            "preset_anti_snore": ("anti", "Anti-snore"),
            "preset_lounge": ("lounge", "Lounge"),
            "preset_tv": ("tv", "TV"),
        }
        if name in presets:
            control, label = presets[name]
            if (
                control not in _LAYOUTS[self.product]
                and detail == f"Contract Test Bed does not support the {label} preset."
            ):
                return f"E-UI: {self.product} has no {label} preset."
        if detail == "Contract Test Bed does not support that Restonic control.":
            if name in {"massage_foot_down", "massage_head_down", "massage_intensity_down"}:
                return "E-UI: the app has no dedicated massage decrease command."
            if self.product == "prime" and name in {
                "massage_toggle",
                "massage_foot_toggle",
                "massage_foot_up",
                "massage_head_toggle",
                "massage_head_up",
                "massage_intensity_up",
                "massage_mode_step",
            }:
                return "E-UI: Prime has no massage controls."
        return None


def build(route: Route) -> Recipe | None:
    branch, product = route.variant, route.entry_data.get("product_type")
    if route.bed_type != "restonic" or not branch or branch not in _TRANSPORTS:
        return None
    if not isinstance(product, str) or product not in _LAYOUTS:
        return None
    _, write_service, writer, notify_service, notifier = _TRANSPORTS[branch]
    services, props = route.layout.get("services", {}), route.layout.get("properties", {})
    mode = "write-without-response" if branch == "box1220" else "write"
    if (
        writer not in services.get(write_service, ())
        or notifier not in services.get(notify_service, ())
        or mode not in props.get(writer, ())
        or not {"notify", "indicate"}.intersection(props.get(notifier, ()))
    ):
        return None
    samples = tuple(bytes.fromhex(raw) for raw in route.receiver_options.get("refresh_reports", ()))
    loss = route.receiver_options.get("link_loss", False)
    return Recipe(
        Restonic(branch, product, samples, loss=loss),
        observe_after_notify=("received",),
        timed_lease=True,
        renew=(1250, 750),
        stop_ms=1475,
        loss_after_ms=_LOSS_MS if loss else None,
        extra={
            "fault:link_loss": timed_move("head", True, 1000),
            "after_reconnect:head_up": timed_move("head", True, 450),
        }
        if loss
        else {},
    )
