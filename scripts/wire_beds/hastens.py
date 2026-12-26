"""Hästens remote 2.0 (200), de.okin.hastens.remote, A128 report and audit.

The live model must match the handset independently of the control-service marker.
The guide specifies HA's qualification order, write modes and neutral tail.
Synthetic HE150 indicators follow the pressed slot until release. They report
neither a saved position nor travel. The mid-hold disconnect is injected.
"""

from __future__ import annotations

from dataclasses import dataclass

from scripts.wire_beds import Notify, Recipe, Route
from scripts.wire_calls import method, steps

CONTROL = "62741523-52f9-8864-b1ab-3b3a8d65950b"
TX = "62741525-52f9-8864-b1ab-3b3a8d65950b"
RX = "62741625-52f9-8864-b1ab-3b3a8d65950b"
MARKER = "00001721-0000-1000-8000-00805f9b34fb"
INFO = "0000180a-0000-1000-8000-00805f9b34fb"
MODEL = "00002a24-0000-1000-8000-00805f9b34fb"

_MOTORS = {1, 2, 4, 8, 5, 10}
_SLOTS = {0x1000, 0x2000, 0x4000, 0x8000}
_SAVE = 0x10000


@dataclass
class Hastens:
    loss_write_count = 2
    loss_deadline_ms = 194  # Two write completions plus two 90 ms delays.

    model: str
    p2: bool
    identified: bool = False
    subscribed: bool = False
    held: int = 0
    neutrals_due: int = 0
    lost_held: bool = False

    def _decode(self, data: bytes) -> int:
        if self.p2:
            if len(data) == 6 and data[:2] == b"\x04\x02":
                return int.from_bytes(data[2:], "big")
        elif len(data) == 8 and data[:3] == b"\xe5\xfe\x16" and sum(data) % 256 == 255:
            return int.from_bytes(data[3:7], "big")
        raise ValueError("invalid Hästens key frame")

    def _key(self, key: int, notify: Notify) -> None:
        if key and key not in _MOTORS and not (self.subscribed and key in _SLOTS | {_SAVE}):
            raise ValueError("key absent from this handset")
        if key and self.neutrals_due:
            raise ValueError("unfinished Hästens release")
        if key and self.held and key != self.held:
            # Two same-direction holds can add or remove one section at a time.
            if {self.held, key} not in ({1, 5}, {4, 5}, {2, 10}, {8, 10}):
                raise ValueError("missing Hästens release")
        if not key:
            if self.held:
                self.neutrals_due = 11
            if self.neutrals_due:
                self.neutrals_due -= 1
        if key != self.held and (key or self.held) in _SLOTS:
            # The slot LED accepts either bit in each of the four UI masks.
            prefix = b"\x04" if self.p2 else b"\xe5\xfe"
            opcode = b"\x06" if key else b"\x07"
            notify(RX, prefix + opcode + ((key or self.held) << 8).to_bytes(4, "big"))
        self.held = key

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_held = self.held == 2
            self.identified = self.subscribed = False
            self.held = self.neutrals_due = 0
        elif action == "before":
            if self.held or self.neutrals_due:
                raise ValueError("unfinished Hästens release")
        elif action == "read" and uuid == MODEL and not self.identified:
            self.identified = True
            return self.model.encode("ascii")
        elif not self.identified:
            raise ValueError("missing Hästens model read")
        elif action == "subscribe" and uuid == RX and self.model == "HE150" and not self.subscribed:
            self.subscribed = True
        elif action == "write" and uuid == TX and (self.subscribed or self.model == "RF eco BT"):
            self._key(self._decode(data), notify)
        else:
            raise ValueError("unexpected Hästens operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_held
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped with the head-down key still held."
        if declared or error != "ServiceValidationError":
            return None
        if name == "preset_flat" and detail == "Contract Test Bed does not support Flat.":
            return "Combined down is held movement. Neither handset offers a Flat preset."
        if (
            self.model == "RF eco BT"
            and name == "memory_recall_1"
            and detail == "Contract Test Bed does not support Memory position."
        ):
            return "RF eco BT hides recall and SAVE."
        slots = range(1, 5) if self.model == "HE150" else (1,)
        if (
            name in {f"memory_program_{i}" for i in slots}
            and detail == "Contract Test Bed does not support Memory."
        ):
            return "HE150 has a separate SAVE key. Neither handset programs a numbered slot."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "hastens" or route.variant not in ("HE150", "RF eco BT"):
        return None
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})

    def role(service: str, uuid: str, *modes: str) -> bool:
        return services.get(service, []).count(uuid) == 1 and not set(modes).isdisjoint(
            props.get(uuid, props.get("*", modes))
        )

    if not (
        role(CONTROL, TX, "write", "write-without-response")
        and role(CONTROL, RX, "notify")
        and role(INFO, MODEL, "read")
    ):
        return None
    extra = {
        "overlap:back_and_legs": {
            "overlap": [
                {"motor": "back", "action": "up", "at_ms": 0, "duration_ms": 300},
                {"motor": "legs", "action": "up", "at_ms": 120, "duration_ms": 400},
            ]
        },
        "fault:link_loss": method("hold_control", "back_down", 1000),
        "probe:reconnected": method("hold_control", "legs_up", 200),
    }
    if route.variant == "HE150":
        extra["probe:reconnected_slot"] = steps(method("preset_memory", 1), method("stop_all"))
    return Recipe(
        Hastens(route.variant, MARKER in services[CONTROL]),
        renew=(1200, 800),
        loss_after_ms=135,
        extra=extra,
    )
