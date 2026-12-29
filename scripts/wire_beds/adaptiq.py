"""Adaptiq Sleep 1.2.0 and 1.4.0. Synthetic values and immediate pneumatic settling."""

from __future__ import annotations

import struct

from scripts.wire_calls import method, press, set_value, steps

from . import FiniteProbe, Notify, Recipe, Route


def _uuid(i: int, group: int) -> str:
    return f"9987f29a-{i:04x}-{group:04x}-a9d3-3fcc1d77aa8e"


_LEVELS = {struct.pack("<f", i / 10) for i in range(11)}
_TARGET = {_uuid(i, 0): _uuid(i - 1, 0) for i in range(2, 11, 2)}
_SLOTS = {_uuid(i, 6) for i in range(1, 4)}
_MODE, _PLAY, _DURATION, _INTENSITY, _PROGRESS = (_uuid(i, 1) for i in range(1, 6))
_ACTIVE, _DETECT = _uuid(11, 0), _uuid(4, 6)


class Mattress:
    def __init__(self, fresh: bool, *, flow_after_slots: int = 0) -> None:
        self.fresh = fresh
        self.flow_after_slots = flow_after_slots
        self.values = {
            **{_uuid(i, 0): bytes.fromhex("0000003f") for i in range(1, 11)},
            **{slot: bytes(20) for slot in _SLOTS},
            _ACTIVE: b"\x00",
            _DETECT: b"\x00",
            _uuid(5, 6): b"\xff",
            _MODE: b"\x00",
            _DURATION: bytes.fromhex("c0270900"),
            _INTENSITY: bytes.fromhex("0000003f"),
            _PROGRESS: bytes(4),
            _uuid(1, 3): bytes.fromhex("2500000000000000"),
            _uuid(2, 3): bytes.fromhex("0205000000000000"),
            "00002a25-0000-1000-8000-00805f9b34fb": b" SIM-1\0",
            "00002a26-0000-1000-8000-00805f9b34fb": b" 1.1.0+0\0",
        }
        self.subscribed: set[str] = set()

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid in self.values:
            self.subscribed.add(uuid)
        elif action == "read":
            if uuid.startswith("9987") and uuid not in self.subscribed:
                raise ValueError("Expected notification subscription before read")
            return self.values[uuid]
        elif action == "write":

            def publish(key: str, value: bytes) -> None:
                if key not in self.subscribed:
                    raise ValueError("Missing subscription")
                self.values[key] = value
                notify(key, value)

            if uuid in _TARGET and data in _LEVELS:
                publish(_ACTIVE, b"\x01")
                publish(uuid, data)
                publish(_TARGET[uuid], data)
                publish(_ACTIVE, b"\x00")
            elif (
                uuid in _SLOTS
                and len(data) == 20
                and all(data[i : i + 4] in _LEVELS for i in range(0, 20, 4))
            ):
                publish(uuid, data)
                if uuid == _uuid(3, 6) and self.flow_after_slots:
                    publish(_MODE, self.flow_after_slots.to_bytes(1, signed=True))
                    self.flow_after_slots = 0
            elif uuid == _PLAY and len(data) == 1 and data[0] <= 4:
                publish(_MODE, data)
                publish(_PROGRESS, bytes.fromhex("0000003f") if data[0] else bytes(4))
            elif (
                uuid == _DETECT
                and data in (b"\0", b"\1")
                or uuid == _DURATION
                and data.hex() in ("e0930400", "c0270900", "a0bb0d00")
                or uuid == _INTENSITY
                and data.hex() in ("00000000", "0000003f", "0000803f")
            ):
                publish(uuid, data)
            else:
                raise ValueError("Unexpected Adaptiq value or destination")
        elif action not in ("before", "disconnect"):
            raise ValueError("Unexpected Adaptiq operation")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.fresh
            and declared
            and name == "switch:adaptiq_detection=on"
            and error == "ServiceValidationError"
            and detail
            == "Assign a firmness preset for side, back and stomach sleeping before enabling automatic detection."
        ):
            return "A fresh profile has no posture assignments. Enable succeeds after assigning all three."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "adaptiq" or route.variant not in (None, "auto", "v2"):
        return None
    v2 = route.variant == "v2"
    options = route.receiver_options
    extra = {}
    if v2:
        extra["profile:absolute-edit"] = steps(
            method("profile_action", "apply", body="a_type", weight_kg=110, posture="belly"),
            method("profile_action", "edit_zone", zone=3, level=0.8),
            method("profile_action", "store_edit", zone=4, level=0.6),
        )
    return Recipe(
        Mattress(
            route.sid in ("adaptiq", "adaptiq:v2"),
            flow_after_slots=int(options.get("flow_after_slots", 0)),
        ),
        extra={
            "profile:configure": steps(
                method("profile_action", "assign", body="square", weight_kg=80, posture="back"),
                method("profile_action", "generate"),
                method("profile_action", "select_profile", enabled=True),
            ),
            "profile:enable": set_value("switch", "adaptiq_detection", True),
            "profile:preview": method("profile_action", "preview_code", comfort_code="0234560"),
            "profile:import": method("profile_action", "import_code", comfort_code="0234560"),
            "profile:reset": method("profile_action", "reset_zones"),
            "profile:onboarding": method(
                "profile_action", "onboarding_edit", zone=4 if v2 else 5, level=0.9
            ),
            "profile:edits": steps(
                method("profile_action", "edit_zone", zone=1, level=0.6),
                method("profile_action", "store_edit", zone=2, level=0.8),
                method("profile_action", "apply", general=2),
                method("profile_action", "reset"),
                method("profile_action", "select_posture", posture="side"),
            ),
            "profile:save": steps(
                method("profile_action", "save_main"),
                method("profile_action", "save_profile"),
                method("profile_action", "save_position"),
            ),
            "profile:assignments": steps(
                method("profile_action", "onboarding_remove"),
                method("profile_action", "onboarding_assign"),
                method("profile_action", "unassign"),
                method("profile_action", "onboarding_toggle", enabled=True),
            ),
            "profile:remove": method("profile_action", "remove", posture="side"),
            "intensity:medium": set_value("number", "adaptiq_intensity", 0.5),
            "repeat:active": set_value("select", "adaptiq_relaxation", "gentle_sway"),
            **extra,
        },
        finite=FiniteProbe(press("adaptiq_soft"), 150, 250, cancel_only=True),
    )
