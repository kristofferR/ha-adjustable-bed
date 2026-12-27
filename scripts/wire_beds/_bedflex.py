"""BedFlex uk.njsn.Sleepmotion 1.0 (7).

The app writes one characteristic with response, once for each tap, and never reads
or subscribes. The GATT properties and the write time are synthetic, and what a key
does on the bed is unverified.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method, press, steps

from . import FiniteProbe, Notify, Recipe, Route, gatt_properties

_SERVICE = "0000fee9-0000-1000-8000-00805f9b34fb"
_WRITE = "d44bc439-abfd-45a2-b575-925416129600"
_MOTORS = bytes.fromhex("24252627")
_POSITIONS = bytes.fromhex("312e2f30")
_ZERO_GRAVITY = 0x66
_RELEASE = 0x6E
_POSITION_MS = 46_000  # The 45 s a position may run, and the Stop itself.


class BedFlex:
    def __init__(self) -> None:
        # The release only comes from Home Assistant's Stop, while a position may run.
        self.position_at_ms: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action in ("before", "disconnect"):
            return b""
        if action != "write" or uuid != _WRITE:
            raise ValueError(f"Unexpected BedFlex {action} on {uuid}")
        if len(data) != 5 or data[:3] != b"\x6e\x01\x00" or data[4] != sum(data[:4]) & 0xFF:
            raise ValueError(f"Invalid BedFlex frame {data.hex()}")
        key = data[3]
        if key == _RELEASE:
            if self.position_at_ms is None or now_ms - self.position_at_ms > _POSITION_MS:
                raise ValueError("The app never releases a key")
        elif key in _POSITIONS or key == _ZERO_GRAVITY:
            self.position_at_ms = now_ms
        elif key not in _MOTORS:
            raise ValueError(f"No BedFlex button sends {data.hex()}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared:
            return None
        if name.startswith("memory_program_") and error == "ServiceValidationError":
            return "The app recalls three memories and saves none."
        if error == "unsupported" and not detail:
            if name.startswith("massage_"):
                return "The app has no massage."
            if name.startswith("light"):
                return "The app has no light."
            if name == "preset_zero_g":
                return "The app's zero gravity key is offered as a save."
        return None


def build(route: Route) -> Recipe | None:
    if (
        route.variant not in (None, "auto")
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
        or not {"write", "write-without-response"}.intersection(
            gatt_properties(route.layout, _WRITE)
        )
    ):
        return None
    return Recipe(
        BedFlex(),
        # A press is one write, so there is nothing to hold.
        finite=FiniteProbe(cover("back", "open"), 5, 3),
        extra={
            "stop:running_flat": steps(method("preset_flat"), method("stop_all")),
            "stop:flat_then_motor": steps(
                method("preset_flat"), cover("legs", "open"), method("stop_all")
            ),
            "stop:after_save": steps(press("bedflex_save_zero_g"), method("stop_all")),
        },
    )
