"""Comfort Bed 1.0.2 (com.richmat.comfortbed, 10200), ComfortCareBed only.

Based on the product 86 report and its December 5 addendum.

Product 86 has no alarm or measured motion. Clock and light are capability
literals only. The addendum's passive anti-snore setting stays diagnostic.
Delivery on subscription or after queries and the lost link are synthetic.
The movement latch checks the app's same-side STOP contract without claiming
anything about physical travel or stopping on disconnect.
"""

from __future__ import annotations

from scripts.wire_calls import method, set_value

from . import Notify, Recipe, Route

_NORDIC = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    _NORDIC: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "0000fee9-0000-1000-8000-00805f9b34fb": "d44bc439-abfd-45a2-b575-925416129600",
}
_RAW = (b"\x00", b"\x01", b"\x01")
_FRAMED = tuple(map(bytes.fromhex, ("6e02010071", "6e08010178", "6e0a000179")))
_REPORTS = (None, bytes.fromhex("6e09010078"), bytes.fromhex("6e0e00037f"))
_MOVE = bytes.fromhex("24 25 26 27 29 2a")
_TAPS = bytes.fromhex(
    "00 31 bc 3c "  # Missing text-button long value, reset, sync, light
    "58 46 45 59 2e 2f 64 69 66 65 2b 2c "  # Recall and save
    "4c 4e 48 5e 5f 63 61"  # Massage and timers
)


class ComfortBed:
    loss_deadline_ms = 300  # The first tick after the synthetic loss at 250 ms.

    def __init__(
        self, tx: str, rx: str, *, raw: bool, drop_motion: bool, passive: bool = False
    ) -> None:
        self.tx, self.rx = tx, rx
        self.raw = raw
        self.startup = _RAW if raw else _FRAMED
        self.step = -1
        self.held: tuple[int, int] | None = None
        self.drop_motion = drop_motion
        self.passive = passive
        self.lost_moving = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_moving = self.held == (1, 0x24)
            self.held = None
            self.step = -1
        elif action == "subscribe" and uuid == self.rx and self.step == -1:
            self.step = 0
            if self.passive:
                notify(self.rx, bytes.fromhex("6e20090601020001a1"))
        elif action == "before":
            if self.step != len(self.startup):
                raise ValueError("incomplete Comfort Bed startup")
            if self.held is not None:
                raise ValueError("missing Comfort Bed STOP")
        elif action == "write" and uuid == self.tx and self.step >= 0:
            if self.step == len(self.startup):
                self._control(data)
            else:
                if data != self.startup[self.step]:
                    raise ValueError("unexpected Comfort Bed startup frame")
                report = _REPORTS[self.step]
                self.step += 1
                if report is not None:
                    notify(self.rx, report)
        else:
            raise ValueError("unexpected Comfort Bed GATT operation")
        return b""

    def _control(self, data: bytes) -> None:
        if self.raw:
            if len(data) != 1:
                raise ValueError("Comfort Bed Nordic requires one byte")
            side, code = 0, data[0]
        else:
            if len(data) != 5 or data[:2] != b"\x6e\x01" or data[2] not in (0, 1):
                raise ValueError("invalid Comfort Bed W1 header or side")
            if sum(data[:4]) & 0xFF != data[4]:
                raise ValueError("invalid Comfort Bed checksum")
            side, code = data[2:4]
        if self.held is not None and self.held[0] != side:
            raise ValueError("Comfort Bed side changed before STOP")
        if code == 0x6E:
            self.held = None
        elif self.held is not None and self.held != (side, code):
            raise ValueError("Comfort Bed control changed before STOP")
        elif code in _MOVE or code in (0x4C, 0x4E):
            # The app lets go of the head and foot massage keys as well.
            self.held = (side, code)
        elif code not in _TAPS:
            raise ValueError("unknown Comfort Bed control")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.drop_motion
            and self.lost_moving
            and name == "fault:link_loss"
            and declared
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The right head was moving when the link dropped before its next refresh."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "comfort_bed" or route.variant is not None:
        return None
    services = route.layout.get("services", {})
    candidates = [service for service in services if service in _WRITERS]
    if len(candidates) != 1:
        return None
    service = candidates[0]
    tx = _WRITERS[service]
    chars = services[service]
    props = route.layout.get("properties", {})
    default = props.get("*", ("notify", "write"))
    if chars.count(tx) != 1 or "write" not in props.get(tx, default):
        return None
    rx = next((char for char in chars if "notify" in props.get(char, default)), None)
    if rx is None:
        return None

    raw = service == _NORDIC
    drop = route.receiver_options.get("drop_motion", False)
    passive = route.receiver_options.get("passive_status", False)
    observed = ("comfort_bed_capability_replies",)
    if passive:
        observed += ("comfort_bed_reported_settings",)
    extra = {
        f"long:{control}": method("hold_control", control, 3000)
        for control in ("reset", "sync", "timer_10", "timer_20", "timer_30")
    }
    # The ordinary plan ends on the right. Exercise both framed sides and
    # confirm the selected side survives a disconnected movement.
    if drop:
        extra["fault:link_loss"] = method("move_head_up")
        extra["after_reconnect:head_down"] = method("move_head_down")
    elif not raw:
        extra["left:lounge"] = method("preset_lounge")
    return Recipe(
        ComfortBed(tx, rx, raw=raw, drop_motion=drop, passive=passive),
        observe_after_notify=observed,
        timed_lease=True,
        lease_setup=set_value("select", "comfort_bed_side", "left")
        if not raw and not drop
        else None,
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=250 if drop else None,
    )
