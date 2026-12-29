"""Ergomotion Sync 1.1 command and notification vectors on a fake receiver.

Only the reported massage, light, settings and version fields are simulated.
Initial values, relay timing and any readback following a tap are synthetic.
"""

from __future__ import annotations

import json
from pathlib import Path

from scripts.wire_calls import method, set_value, steps

from . import Notify, Recipe, Route

_VECTORS = json.loads(
    (Path(__file__).resolve().parents[2] / "tests/fixtures/ergomotion_sync_vectors.json").read_text()
)
_NOTIFY = {row["id"]: row["input"] for row in _VECTORS["notifications"]}
_CLEAR = bytes.fromhex("0101b0")
_SETTINGS = {bytes.fromhex(frame): int(action[-1]) for action, frame in _VECTORS["frames"]["P2-settings"]}
_MOVEMENT_ENDINGS = (" up", " down", " in", " out")


class Receiver:
    def __init__(self, route: Route, remote: str) -> None:
        service, chars = next(iter(route.layout["services"].items()))
        self.service = service
        self.writer, self.receiver = chars
        self.dock = route.entry_data["ble_device_name"].startswith("Ergo_dock")
        self.remote = remote
        self.frames = {name: bytes.fromhex(frame) for name, frame in _VECTORS["frames"][remote]}
        self.movement = {frame for name, frame in self.frames.items() if name.endswith(_MOVEMENT_ENDINGS)}
        self.query = next(frame for name, frame in self.frames.items() if name.endswith("_query"))
        if remote == "P3-S2" and self.dock:
            self.query = self.frames["dock_query"]
        self.subscribed = False
        self.prepared = False
        self.held: bytes | None = None
        self.flag_attempted = False
        self.light = True
        self.snore = 0
        self.sent_version = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify,
    ) -> bytes:
        if action in {"write", "subscribe", "unsubscribe"} and service != self.service:
            raise ValueError(f"Wrong Ergomotion Sync service: {service}")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.receiver:
            self.subscribed = True
        elif action == "unsubscribe" and uuid == self.receiver:
            self.subscribed = False
        elif action == "disconnect":
            self.subscribed = self.prepared = False
            self.held = None
        elif action == "before":
            if self.held is not None:
                raise ValueError("Ergomotion Sync movement lacked a release")
        elif action == "write" and uuid == self.writer:
            self._write(data, notify)
        else:
            raise ValueError(f"Unexpected Ergomotion Sync {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if data == _CLEAR:
            self.prepared = self.held is None
            self.held = None
        elif data in self.movement:
            if not (self.prepared or self.held == data):
                raise ValueError("Movement without the leading clear")
            self.prepared = False
            self.held = data
        elif self.held is not None:
            raise ValueError("An Ergomotion Sync write interrupted a held key")
        elif data == self.frames["bed_type"]:
            if self.flag_attempted:
                raise ValueError("Repeated Ergomotion Sync bed-type flag")
            self.flag_attempted = True
        elif data == self.query:
            if not self.flag_attempted:
                raise ValueError("Ergomotion Sync query preceded its type flag")
            if self.subscribed:
                self._status(notify)
        elif self.dock and data in _SETTINGS:
            self.snore = _SETTINGS[data]
            if self.subscribed:
                self._status(notify)
        elif data == self.frames.get("Light"):
            self.light = not self.light
            if self.subscribed and self.remote.startswith("P3-"):
                self._status(notify)
        elif data not in self.frames.values() or data in {
            frame for name, frame in self.frames.items() if name.endswith("_query")
        }:
            raise ValueError(f"Unknown Ergomotion Sync frame {data.hex()}")

    def _status(self, notify: Notify) -> None:
        if self.dock:
            report = bytearray.fromhex(_NOTIFY["snore-valid-after-invalid"])
            report[3] = int(self.light)
            report[4] = 0xB8
            report[6:10] = (600 * 100).to_bytes(4, "little")
            report[16] = self.snore
            notify(self.receiver, bytes(report))
            if not self.sent_version:
                self.sent_version = True
                notify(self.receiver, bytes.fromhex(_NOTIFY["versions-len-minus-2"]))
        elif self.remote.startswith("P3-"):
            report = bytearray.fromhex(_NOTIFY["skin-fallback"])
            report[13] = int(self.light)
            notify(self.receiver, bytes(report))
        else:
            notify(self.receiver, bytes.fromhex(_NOTIFY["legacy-600"]))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            return None
        if (
            name == "memory_recall_1" and error == "ValueError"
            and detail == "This memory slot is unavailable"
            and not any("recall" in label.lower() and "snore" not in label.lower() for label in self.frames)
        ):
            return "This layout has no memory recall keys"
        if error != "ServiceValidationError" or detail != "This control is unavailable on the selected remote.":
            return None
        if name.startswith("memory_program_"):
            return "The app only recalls memory"
        if name in {"lights_toggle", "preset_anti_snore"}:
            label = "Light" if name == "lights_toggle" else "Anti-snore"
            if not any(action.startswith(label) for action in self.frames):
                return "This layout has no such tap"
        if name.startswith(("back_", "head_")) and self.remote == "P2-E":
            return "Duetto only binds side A and B motor keys"
        if name.startswith(("back_", "head_")) and self.remote == "P3-S2":
            return "Skin2 exposes its head motors by side or together"
        if name.startswith(("legs_", "feet_")) and self.remote in {"P2-D", "P2-E"}:
            return "This layout has no foot movement key"
        if name.startswith("lumbar_") and not any("lumbar" in action for action in self.frames):
            return "This layout has no lumbar movement key"
        if name in {"massage_head_toggle", "massage_foot_toggle", "massage_mode_step"} and (
            "Head massage" not in self.frames
        ):
            return "This layout has no massage controls"
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "ergomotion_sync":
        return None
    remote = str(route.receiver_options["remote"])
    bed = Receiver(route, remote)
    # A Sync remote reports no angles. A position refresh must stay silent.
    extra = {
        "read_positions": method("read_positions"),
        "refresh:status": method("async_refresh_diagnostics"),
    }
    switch = "ergomotion_sync_automatic_anti_snore"
    if bed.dock:
        extra["snore:reset_to_low"] = steps(
            set_value("switch", switch, False), set_value("switch", switch, True),
            method("async_refresh_diagnostics"),
        )
    return Recipe(
        bed,
        connect=("async_discover_capabilities", "start_notify", "async_refresh_diagnostics"),
        extra=extra,
        first_command=f"switch:{switch}=on" if bed.dock else None,
        lease_control="side_a_head_up" if remote in {"P2-E", "P3-S2"} else "back_up",
        renew=(1200, 800),
    )
