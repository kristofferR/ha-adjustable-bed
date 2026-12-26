"""TSI RFP 1.0.3 (16), com.keeson.tsi A194, signed ordinary P1 path.

The partial Dec 1 report establishes the five button layouts, CSNs, bursts,
zero-key polling and status fields. The peer, properties, immediate replies,
initial light/frequency, retention across loss and two signed counter ticks
per delivered refresh are synthetic. Counters have no known physical units.
There is no direction release frame or unsolicited position feedback.
"""

from struct import pack_into

from scripts.wire_calls import method, press, steps

from . import Notify, Recipe, Route

_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dc4179"
_TX = "6e400002-b5a3-f393-e0a9-e50e24dc4179"
_RX = "6e400003-b5a3-f393-e0a9-e50e24dc4179"
_SIDES = {"both": 0, "a": 1, "b": 2}
_SLOTS = {
    "GOOD_BOX": (4,),
    "GOOD+_BOX": (2, 4, 5),
    "BETTER_BOX": (2, 3, 4, 5),
    "BEST_BOX": (2, 3, 4, 5, 6, 7, 8),
    "BEST+_BOX": (2, 3, 4, 5, 6, 7, 8),
}
_MEMORY = {2: 0x2000, 3: 0x4000, 4: 0x8000, 5: 0x10000, 6: 0x40000000, 7: 0x80000000, 8: 0x10000000}
_PICKER = {_MEMORY[n] for n in (2, 6, 7, 8)}
_MOTION = {1: (0, -2), 2: (0, 2), 4: (1, -2), 8: (1, 2), 16: (2, -2), 32: (2, 2)}
_MODE = 0x04000000
_LIGHT = 0x20000
_FLAT = 0x08000000
_YOGA = 0x400000
_SLEEP = 0x100
_QUERY = bytes(4)
_UNAVAILABLE = "This control is unavailable for the TSI RFP receiver."


class TsiRfp:
    loss_write_count = 2
    loss_deadline_ms = 200

    def __init__(self, layout: str, side: int) -> None:
        self.layout = layout
        self.side = side
        self.best = layout in ("BEST_BOX", "BEST+_BOX")
        self.bursts = {_LIGHT, _FLAT, _YOGA, _SLEEP, 0x02000003, 0x1000}
        self.bursts.update(_MEMORY[slot] for slot in _SLOTS[layout])
        if layout != "GOOD_BOX":
            self.bursts.update((0x800, 0x800000 if layout == "GOOD+_BOX" else 0x400))
        self.counters = [0, 0, 0]
        self.light = False
        self.frequency = 35
        self.subscribed = False
        self.csn = 0
        self.held = 0
        self.last_refresh = 0
        self.lost_moving = False
        self.pending: list[bytes] = []
        self.queried_at: int | None = None
        self.raised_report = False
        self.reported_raised = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != _SERVICE:
            raise ValueError("wrong TSI RFP service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_moving = (
                self.held == (32 if self.best else 2) and 0 < now_ms - self.last_refresh < 100
            )
            self.subscribed = False
            self.pending.clear()
            self.held = 0
            self.queried_at = None
        elif action == "subscribe" and uuid == _RX and not self.subscribed:
            self.subscribed = True
            # The harness constructs a new sender. A surviving app service would keep its CSN.
            self.csn = 0
        elif action == "before":
            if self.pending or self.held == _MODE:
                raise ValueError("incomplete TSI burst or missing status queries")
            self.held = 0
            self.queried_at = None
        elif action == "write" and uuid == _TX and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError("TSI requires the selected receiver's notification subscription")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if len(data) not in (8, 9) or data[:4] != bytes(
            (len(data), self.csn % 255 + 1, 4, self.side)
        ):
            raise ValueError("invalid TSI length, CSN or channel")
        body = data[4:]
        key = int.from_bytes(body[:4], "big")
        if len(data) == 9 and not (key == _MODE and self.best and 10 <= data[8] <= 100):
            raise ValueError("invalid TSI frequency parameter")
        if self.pending:
            if self.pending[0] != body:
                raise ValueError("unexpected TSI burst continuation")
            self.pending.pop(0)
        elif self.held == _MODE and not key:
            self.held = 0
            self.pending = [_QUERY, _QUERY]
        elif self.held and (key != self.held or len(data) != 8):
            raise ValueError("TSI directions stop by cessation and mode ends with queries")
        elif key in _MOTION:
            self.held = key
            self.last_refresh = now_ms
            index, delta = _MOTION[key]
            self.counters[index] += delta
        elif key == _MODE and len(data) == 8 and self.layout != "GOOD_BOX":
            self.held = key
        elif key:
            self._start(key, body, now_ms)
        self.csn = data[1]
        if not key:
            self.queried_at = now_ms
            notify(_RX, self._status())

    def _start(self, key: int, body: bytes, now_ms: int) -> None:
        if self.best and key in _PICKER:
            return
        if key == _MODE and len(body) == 5:
            if self.queried_at is None:
                raise ValueError("missing TSI frequency check")
            self.frequency = body[4]
        elif key not in self.bursts:
            raise ValueError("unknown TSI layout key")
        elif key in (_YOGA, _SLEEP):
            if self.queried_at is None or self.raised_report:
                raise ValueError("missing or blocked TSI routine check")
            if key == _YOGA and now_ms - self.queried_at < 5000:
                raise ValueError("premature TSI yoga command")
        elif key == _LIGHT:
            self.light = not self.light
        elif key == _FLAT:
            self.counters = [0, 0, 0]
        self.pending = [body, body, _QUERY, _QUERY, _QUERY]

    def _status(self) -> bytes:
        # The report has no proven request token. Preserve the sample's reserved bytes.
        packet = bytearray(32)
        packet[:4] = b"\x20\x06\x04\x00"
        packet[12] = int(self.light)
        packet[13] = self.frequency if self.layout == "BEST_BOX" else 3
        packet[-3] = self.frequency if self.layout == "BEST+_BOX" else 35
        pack_into("<hhh", packet, 20, *self.counters)
        inspected = self.counters[:2] if self.layout == "BEST_BOX" else self.counters
        self.raised_report = any(abs(value) >= 50 for value in inspected)
        self.reported_raised |= self.raised_report
        return bytes(packet)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.lost_moving
            and name == "fault:link_loss"
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "Two directional writes reached the receiver before loss. The next refresh needs that same link."
        if (
            declared
            and name == "probe:raised_yoga"
            and self.reported_raised
            and error == "ServiceValidationError"
            and detail
            == "Lower the bed to Flat and end any active routine before starting this one."
        ):
            return "A reported counter used by this layout has magnitude at least 50. Yoga requires a flat bed."
        slots = _SLOTS[self.layout]
        probes = range(1, max(slots) + 1)
        # The plan checks slot 1 individually, then probes through the highest slot.
        if (
            error == "ValueError"
            and detail == "This memory slot is unavailable"
            and any(
                name == f"memory_recall_{slot}" and slot not in slots and declared == (slot > 1)
                for slot in probes
            )
        ):
            return "The selected TSI layout has no recall for this slot."
        if not declared and error == "ServiceValidationError" and detail == _UNAVAILABLE:
            if name in {f"memory_program_{slot}" for slot in probes}:
                return "TSI RFP exposes preset recall but no memory programming command."
            if self.layout == "GOOD_BOX" and name in {
                "massage_head_up",
                "massage_head_down",
                "massage_foot_up",
            }:
                return "GOOD hides the entire massage row."
            if self.layout == "GOOD+_BOX" and name == "massage_foot_up":
                return "GOOD+ has a head weaken button in place of the foot step."
            if name == "massage_head_down" and self.layout in (
                "BEST+_BOX",
                "BEST_BOX",
                "BETTER_BOX",
            ):
                return "Only GOOD+ has the head massage weaken key."
        return None


def build(route: Route) -> Recipe | None:
    data = route.entry_data
    peer = data.get("tsi_rfp_receiver")
    layout = data.get("tsi_rfp_layout")
    side = _SIDES.get(data.get("tsi_rfp_channel", "both"))
    roles = route.layout.get("services", {}).get(_SERVICE, [])
    props = route.layout.get("properties", {})
    writer = props.get(_TX, props.get("*", ["write", "write-without-response"]))
    reader = props.get(_RX, props.get("*", ["notify", "indicate"]))
    if (
        route.bed_type != "tsi_rfp"
        or route.variant not in (None, "auto")
        or not isinstance(peer, str)
        or peer.upper() != "AA:BB:CC:DD:EE:FF"
        or not isinstance(layout, str)
        or layout not in _SLOTS
        or side is None
        or roles.count(_TX) != 1
        or roles.count(_RX) != 1
        or not {"write", "write-without-response"}.intersection(writer)
        or "notify" not in reader
        or "indicate" in reader
    ):
        return None
    bed = TsiRfp(layout, side)
    axis = "lumbar" if bed.best else "head"
    return Recipe(
        bed,
        observe_after_notify=("app_reported_light_bit", "raw_counter_magnitudes"),
        lease_control=f"{axis}_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "fault:link_loss": method("hold_control", f"{axis}_down", 1000),
            "after_reconnect:refresh": press("tsi_rfp_status_refresh"),
            "after_reconnect:toggle": press("tsi_rfp_light_toggle"),
            "probe:raised_yoga": press("tsi_rfp_yoga"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
            "stop_after_sleep_aid": steps(
                method("start_routine", "sleep_aid"), method("stop_all")
            ),
        },
    )
