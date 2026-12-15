"""RF ECO BT stair lift, the single actuator from docs/beds/okin-nframe.md.

No dedicated report. The two pre-v5 keys in tests/okin_nframe_vectors.py
refresh until release. The reporter observed that a zero word switched a
light on. There is no STOP packet, position report or second motor. GATT
properties, probe deadlines and loss during a refresh are synthetic.
"""

from __future__ import annotations

from scripts.wire_calls import cover

from . import FiniteProbe, Notify, Recipe, Route

_SERVICE = "62741523-52f9-8864-b1ab-3b3a8d65950b"
_WRITE = "62741525-52f9-8864-b1ab-3b3a8d65950b"
_OUT = bytes.fromhex("040200000001")
_IN = bytes.fromhex("040200000002")
# The original capture also calls three inherited, unadvertised light methods
# directly. Preserve the isolated writes without giving them any stair effect.
_PROBE = bytes.fromhex("040200020000")
_UNAVAILABLE = {
    "preset_zero_g": "the Zero G preset",
    "preset_anti_snore": "the Anti-snore preset",
    "child_lock_toggle": "the child lock",
    "sync_positions": "syncing both sides",
}


class Stair:
    loss_deadline_ms = 221  # The third submission is still in flight when the link drops.
    loss_write_count = 3

    def __init__(self) -> None:
        self.key = b""
        self.last_ms = 0
        self.lost_moving = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            self.key = b""
        elif action == "disconnect":
            self.lost_moving = self.key == _OUT
            self.key = b""
        elif action == "write" and uuid == _WRITE:
            if data not in (_IN, _OUT, _PROBE):
                raise ValueError("Invalid stair key or fabricated STOP")
            if self.key:
                if data != self.key or data == _PROBE:
                    raise ValueError("Expected a refresh of the same stair direction")
                if now_ms - self.last_ms < 100:
                    raise ValueError("Stair refresh before 100 ms")
            self.key, self.last_ms = data, now_ms
        else:
            raise ValueError("Expected only stair command writes")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.lost_moving
            and declared
            and (name, error, detail)
            == ("fault:link_loss", "ConnectionError", "GATT link lost during write")
        ):
            return "The link dropped during the third stair-out write."
        if (
            not declared
            and error == "ServiceValidationError"
            and name in _UNAVAILABLE
            and detail == f"Contract Test Bed does not support {_UNAVAILABLE[name]}."
        ):
            return "This single-actuator staircase offers only open, close and stop."
        return None


def build(route: Route) -> Recipe | None:
    props = route.layout.get("properties", {})
    if (
        route.bed_type != "okin_rf_eco_bt"
        or route.variant not in (None, "auto")
        or _WRITE not in route.layout.get("services", {}).get(_SERVICE, ())
        or "write" not in props.get(_WRITE, props.get("*", ("write",)))
    ):
        return None
    return Recipe(
        Stair(),
        finite=FiniteProbe(cover("stair", "open"), expire_ms=550, stop_ms=250),
        loss_after_ms=217,
        extra={
            "fault:link_loss": cover("stair", "open"),
            "after_reconnect:stair_close": cover("stair", "close"),
        },
    )
