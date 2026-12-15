"""Nectar Adjustable, legacy OKIN seven-byte profile.

No app report covers this route. See the Nectar section in docs/beds/okin-5a.md,
v4.4.2 docs/beds/nectar.md and the pre-v5 okin_7byte literals in
tests/okin_5a_vectors.py. Nectar Move uses CST. The key latch checks HA
cleanup. Tap interruptions and link loss are synthetic. No incoming frames,
motor positions or acknowledgements are established.
"""

from scripts.wire_calls import cover, method

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_MOTORS = {0x00, 0x01, 0x02, 0x03, 0x04, 0x07}
_PRESETS = {0x10, 0x11, 0x13, 0x16, 0x1A, 0x1B}
_TAPS = {0x58, 0x59, 0x5A, 0x71, 0x73, 0x74}


class Nectar:
    loss_write_count = 2
    loss_deadline_ms = 214

    def __init__(self) -> None:
        self.held: int | None = None
        self.interrupted: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError("Nectar command ended without STOP")
        elif action == "disconnect":
            self.interrupted, self.held = self.held, None
        elif action == "write" and uuid == _WRITE:
            if len(data) != 7 or data[:5] != b"\x5a\x01\x03\x10\x30" or data[-1] != 0xA5:
                raise ValueError("invalid Nectar frame")
            key = data[5]
            if key == 0x0F:
                self.held = None
            elif self.held is not None and self.held != key:
                raise ValueError("Nectar key changed before STOP")
            elif key in _MOTORS or key in _PRESETS:
                self.held = key
            elif key not in _TAPS:
                raise ValueError(f"unknown Nectar key {key:02x}")
        else:
            raise ValueError(f"unexpected Nectar {action} on {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.interrupted == 0x04
            and error == "ConnectionError"
            and detail == "Not connected to bed"
        ):
            return "The synthetic link loss after two lumbar-up pulses prevents the cleanup STOP."
        return None


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "okin_7byte"
        or route.variant not in (None, "auto")
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
        or "write-without-response"
        not in props.get(_WRITE, props.get("*", ("write-without-response",)))
    ):
        return None
    lumbar = cover("lumbar", "open")
    return Recipe(
        Nectar(),
        finite=FiniteProbe(cover("back", "open"), expire_ms=450, stop_ms=250),
        loss_after_ms=155,
        extra={
            "fault:link_loss": lumbar,
            "after_reconnect:lumbar_up": lumbar,
            "probe:massage_on": method("massage_on"),
        },
    )
