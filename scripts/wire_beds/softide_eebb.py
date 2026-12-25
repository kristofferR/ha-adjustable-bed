"""A115 Luxury 2.0 Remote 1.0 (corrected), A137 Softide BLE H 1.4, A138 BLE M 1.3.

Each app enumerates FFF1/FFF2/FFF6 across services. FFF2 timer samples are
the only decoded input. Service grouping, ATT mode, sampling on subscription
and timer changes, initial state and the two-tick motion timeout are synthetic.
The 190 ms stream ends by dropping refreshes. There is no release packet.
"""

from dataclasses import dataclass
from datetime import datetime
from functools import reduce
from operator import xor

from scripts.wire_calls import method, steps

from . import Notify, Recipe, Route

BED_TYPES = ("luxury_20_remote", "softide_ble_h", "softide_ble_m")

_INFO = "0000fff1-0000-1000-8000-00805f9b34fb"
_STATUS = "0000fff2-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff6-0000-1000-8000-00805f9b34fb"
_MOTORS = bytes.fromhex("07 10 09 12")
_TILT_LUMBAR = bytes.fromhex("71 72 73 74")
_PRESETS_LIGHT = bytes.fromhex("04 06 08 11 75 76")
_TIMERS = {0x13: 1, 0x14: 2, 0x15: 3, 0x18: 0xFF}
_HEAD = bytes.fromhex("29 19 1a 1b 1c 1d 1e 1f")
_FOOT = bytes.fromhex("28 20 21 5f 60 24 25 63")


@dataclass
class SoftideReceiver:
    loss_deadline_ms = 190  # Next scheduled refresh.

    side: int
    motors: bytes
    app: str
    notifiers: tuple[str, ...]
    writer: str
    subscribed: int = 0
    moving: int | None = None
    motion_until: int = 0
    head_level: int = 0
    foot_level: int = 0
    timer: int = 0xFF
    lost_moving: bool = False

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_moving = self.moving == 0x07 and now_ms < self.motion_until
            self.moving = None
            self.subscribed = 0
        elif action == "before":
            if now_ms >= self.motion_until:
                self.moving = None
        else:
            if len(self.notifiers) != 1:
                raise ValueError("ambiguous Softide characteristic")
            service = self.notifiers[0] if uuid == _STATUS else self.writer
            return self.respond_gatt(action, service, uuid, data, now_ms, notify)
        return b""

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if action == "subscribe" and uuid == _STATUS:
            if self.subscribed >= len(self.notifiers) or service != self.notifiers[self.subscribed]:
                raise ValueError("wrong Softide FFF2 subscription order")
            self.subscribed += 1
            if self.subscribed == 1:
                self._sample(notify)
        elif action == "write" and uuid == _WRITE and service == self.writer:
            if self.subscribed != len(self.notifiers):
                raise ValueError("missing Softide subscription")
            if data.startswith(b"\xef\x02"):
                name = data[2:-1].rstrip(b"\0")
                if (
                    self.app == "luxury_20_remote"
                    or len(data) != 18
                    or not 1 <= len(name) <= 14
                    or 0 in name
                ):
                    raise ValueError("unexpected Softide rename")
                if sum(data) & 255 != 255:
                    raise ValueError("invalid Softide name checksum")
            else:
                self._control(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected Softide GATT operation: {action} {uuid}")
        return b""

    def _sample(self, notify: Notify) -> None:
        target = f"{self.notifiers[0]}/{_STATUS}" if len(self.notifiers) > 1 else _STATUS
        # A137 feedback-80-02 also exercises the unrelated high bit.
        flag = 0x80 if self.app == "softide_ble_h" and self.timer == 2 else 0
        notify(target, bytes(13) + bytes((flag, self.timer, 0)))

    def _control(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if (
            len(data) != 28
            or data[:2] != b"\xee\xbb"
            or data[4:7] != bytes(3)
            or data[13:25] != b"\xff" * 5 + bytes(7)
        ):
            raise ValueError("invalid Softide control framing")
        if data[25:] != bytes((sum(data[:25]) & 255, 255, reduce(xor, data[:26]))):
            raise ValueError("invalid Softide control checksum")
        if data[2] != self.side:
            raise ValueError(f"unexpected Softide selector {data[2]} for route {self.side}")
        year, month, day, hour, minute, second = data[7:13]
        datetime(2000 + year, month, day, hour, minute, second)
        key = data[3]
        if key in self.motors:
            self.moving, self.motion_until = key, now_ms + 2 * 190
        elif key in _TIMERS:
            self.timer = _TIMERS[key]
            if key == 0x18:
                self.head_level = self.foot_level = 0
            self._sample(notify)
        elif key in _HEAD:
            self.head_level = _HEAD.index(key)
        elif key in _FOOT:
            self.foot_level = _FOOT.index(key)
        elif key == 0:
            # Only saturated massage steps produce 00. Its physical effect is unknown.
            if self.head_level not in (0, 7) and self.foot_level not in (0, 7):
                raise ValueError("unexpected Softide massage boundary")
        elif key not in _PRESETS_LIGHT:
            raise ValueError(f"unexpected Softide control key {key:02x}")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.app == "softide_ble_h"
            and len(self.notifiers) > 1
            and self.lost_moving
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped during back-up before the next 190 ms refresh."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type not in BED_TYPES or route.variant is not None:
        return None
    services = route.layout.get("services", {})
    notifiers = tuple(s for s, chars in services.items() if _STATUS in chars)
    writers = [s for s, chars in services.items() if _WRITE in chars]
    props = route.layout.get("properties", {})
    split = len(notifiers) > 1 or len(writers) > 1
    if (
        not any(_INFO in chars for chars in services.values())
        or not notifiers
        or not writers
        or (split and not route.layout.get("service_scoped"))
        or "notify" not in props.get(_STATUS, props.get("*", ("notify",)))
        or not {"write", "write-without-response"}
        & set(props.get(_WRITE, props.get("*", ("write",))))
    ):
        return None
    luxury = route.bed_type == "luxury_20_remote"
    # Luxury saves title-case labels. Its uppercase QUEEN and ALL are unreachable.
    side = (
        1
        if luxury
        else {"left": 1, "right": 2, "both": 3}.get(
            route.entry_data.get("softide_bed_side", "left")
        )
    )
    if side is None:
        return None
    motors = _MOTORS if route.bed_type == "softide_ble_m" else _MOTORS + _TILT_LUMBAR
    extra = {"massage:saturated_head_up": method("massage_head_up")}
    drop_link = route.bed_type == "softide_ble_h" and len(notifiers) > 1
    if drop_link:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["recovered:back_down"] = method("move_back_down")
    extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))
    extra["session:unsubscribe"] = method("stop_notify")
    return Recipe(
        SoftideReceiver(side, motors, route.bed_type, notifiers, writers[-1]),
        startup=("settle_notifications",),
        renew=(1100, 900),
        extra=extra,
        loss_after_ms=100 if drop_link else None,
    )
