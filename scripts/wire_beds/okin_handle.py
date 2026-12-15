"""Plain DewertOkin from docs/beds/okin-nframe.md and tests/okin_nframe_vectors.py.

This legacy route has pre-v5 literals, no app report and no position reports.
The writer is selected by UUID even when its handle changes. Probe deadlines,
the peripheral's GATT properties and the mid-refresh link loss are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import cover, method

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_GATEWAY = "92111420-72ab-4564-62ef-2a881286a6b0"
_GATEWAY_NAME = "92111422-72ab-4564-62ef-2a881286a6b0"
_MOTORS = {1, 2, 4, 8}
_PRESETS = {0x10000000, 0x4000, 0x3000, 0x8000, 0x1000, 0x2000}
_TAPS = {0x20000, 0x80000000, 0x800, 0x400, 0x02000000}


class DewertOkin:
    loss_deadline_ms = 221  # Third submission at 214 ms, lost during its 7 ms write.
    loss_write_count = 3

    def __init__(self) -> None:
        self.held = 0
        self.tapped = False
        self.lost_moving = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_moving = self.held == 1
            self.held = 0
            self.tapped = False
        elif action == "before":
            if self.held:
                raise ValueError("DewertOkin command ended without STOP")
            self.tapped = False
        elif action == "write" and uuid == _WRITE:
            if len(data) != 6 or data[:2] != b"\x04\x02":
                raise ValueError("Expected a plain DewertOkin frame")
            word = int.from_bytes(data[2:], "big")
            if self.held and word not in (self.held, 0):
                raise ValueError("DewertOkin key changed before STOP")
            if self.tapped:
                raise ValueError("DewertOkin light and massage keys take a single write")
            if not word or word in _MOTORS or word in _PRESETS:
                self.held = word
            elif word in _TAPS:
                self.tapped = True
            else:
                raise ValueError("Unknown DewertOkin key")
        else:
            raise ValueError("Expected only DewertOkin command writes")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_moving
            and declared
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "Not connected to bed")
        ):
            return "The link dropped during head-up, so STOP cannot reach the original writer."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "okin_handle"
        or route.variant not in (None, "auto")
        or _WRITE not in services.get(_SERVICE, ())
        or "write" not in props.get(_WRITE, props.get("*", ("write",)))
        or _GATEWAY_NAME in services.get(_GATEWAY, ())
    ):
        return None
    return Recipe(
        DewertOkin(),
        finite=FiniteProbe(cover("back", "open"), expire_ms=550, stop_ms=250),
        loss_after_ms=217,
        extra={
            "fault:link_loss": cover("back", "open"),
            "after_reconnect:back_close": cover("back", "close"),
            "after_reconnect:light": method("lights_toggle"),
        },
    )
