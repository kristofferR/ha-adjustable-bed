"""Mattress Firm 900 / iFlex, the legacy Nordic UART profile.

No app report covers this route. See docs/beds/okin-5a.md (iFlex),
v4.4.2 docs/beds/mattressfirm.md and the pre-v5 okin_nordic literals in
tests/okin_5a_vectors.py. MFirm 900-O uses CST. The latch checks the HA
single-STOP sequence. Probe deadlines and link loss are synthetic. No
notification, position or application acknowledgement is known.
"""

from scripts.wire_calls import cover, method

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
_INIT = (bytes.fromhex("09050a23050000"), bytes.fromhex("5a0b00a5"))
_MOTORS = {0x00, 0x01, 0x02, 0x03, 0x06, 0x07}
_PRESETS = {0x10, 0x13, 0x16, 0x17, 0x18}
_TAPS = {0x52, 0x59, 0x5A, 0x6F, 0x71, 0x73, 0x74}


class IFlex:
    loss_write_count = 2
    loss_deadline_ms = 214

    def __init__(self) -> None:
        self.stage = 0
        self.ready_ms = 0
        self.held: int | None = None
        self.interrupted: int | None = None

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.held is not None:
                raise ValueError("iFlex command ended without STOP")
        elif action == "disconnect":
            self.interrupted, self.held = self.held, None
            self.stage = self.ready_ms = 0
        elif action == "write" and uuid == _WRITE:
            if now_ms < self.ready_ms:
                raise ValueError("missing iFlex initialization delay")
            if self.stage < len(_INIT):
                if data != _INIT[self.stage]:
                    raise ValueError("wrong iFlex initialization order")
                self.stage += 1
                self.ready_ms = now_ms + 100
            else:
                self._press(data)
        else:
            raise ValueError(f"unexpected iFlex {action} on {uuid}")
        return b""

    def _press(self, data: bytes) -> None:
        if len(data) != 7 or data[:4] != b"\x5a\x01\x03\x10" or data[-1] != 0xA5:
            raise ValueError("invalid iFlex frame")
        page, key = data[4:6]
        if (page, key) == (0x30, 0x0F):
            self.held = None
        elif self.held is not None and (page, key) != (0x30, self.held):
            raise ValueError("iFlex key changed before STOP")
        elif page == 0x30 and (key in _MOTORS or key in _PRESETS):
            self.held = key
        elif not (page == 0x30 and key in _TAPS or page == 0x40 and key in {0x60, 0x63}):
            raise ValueError(f"unknown iFlex key {page:02x}/{key:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.interrupted == 0x06
            and error == "ConnectionError"
            and detail == "Not connected to bed"
        ):
            return "The synthetic link loss after two lumbar-up pulses prevents the cleanup STOP."
        return None


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "okin_nordic"
        or route.variant not in (None, "auto")
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
        or "write" not in props.get(_WRITE, props.get("*", ("write",)))
    ):
        return None
    lumbar = cover("lumbar", "open")
    return Recipe(
        IFlex(),
        finite=FiniteProbe(cover("back", "open"), expire_ms=450, stop_ms=250),
        loss_after_ms=155,
        extra={
            "fault:link_loss": lumbar,
            "after_reconnect:lumbar_up": lumbar,
            "probe:massage_on": method("massage_on"),
        },
    )
