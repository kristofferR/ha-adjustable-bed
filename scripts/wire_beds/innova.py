"""INNOVA, com.ore.sfm 2.0 (3), repaired report 059-002 and audit 002.

E-GATT, E-WRITE, E-TIMING, C01-C34 and V-NOTIFY-16/19 describe the
single key stream, FFE9/FFE4 roles and lamp/timer fields. Containing
services, properties, a suppressed first lamp update, initial state,
timer progression, notification timing and link loss are synthetic. The
app inherits the write type. There is no position report or key ACK.
"""

from __future__ import annotations

from scripts.wire_calls import method

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

BED_TYPES = ("keeson",)
_TIMER = 0x200
_LIGHT = 0x20000
_SINGLES = {0x100, 0x400, 0x800, 0x1000, 0x800000, 0x1000000, 0x8000000}
_UNKNOWN = (
    "The light's state is not known yet. Use the bed's remote or Toggle light once "
    "so the bed reports it, then try again."
)


class Innova:
    loss_deadline_ms = 214  # The next 100 ms refresh after two 7 ms writes.

    def __init__(self, roles: dict[str, str], motors: int, *, suppress_first_light: bool) -> None:
        self.roles = roles
        self.status = FFE_STATUS
        # The historical direct-method probes include 3M/4M keys even on
        # bedding2. Only the 2M screen offers the combined back/foot keys.
        self.held = {1, 2, 4, 8, 0x10, 0x20, 0x40, 0x80, 0x2000, 0x4000}
        if motors == 2:
            self.held.update((5, 10))
        self.subscribed = False
        self.active = 0
        self.timer_pressed = False
        self.light = True
        self.timer = 1
        self.suppress_first_light = suppress_first_light
        self.suppressed = False
        self.lost_during_hold = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if service != self.roles.get(uuid):
            raise ValueError("INNOVA requires the last matching characteristic for each role")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_during_hold = self.active == 2
            self.subscribed = self.timer_pressed = False
            self.active = 0
        elif action == "subscribe" and uuid == FFE_STATUS and not self.subscribed:
            self.subscribed = True
            if not self.suppress_first_light:
                self._status(notify, short=True)
        elif action == "before":
            if self.active:
                raise ValueError("INNOVA command ended without release")
            self.timer_pressed = False
        elif action == "write" and uuid == FFE_WRITE and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError("INNOVA requires an FFE4 subscription before FFE9 writes")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        key = key_word("e5le", data)
        if self.active and key not in (0, self.active):
            raise ValueError("INNOVA key changed before release")
        if key is None:
            if not (
                len(data) == 18
                and data.startswith(b"\xef\x02")
                and data[2]
                and not data[16]
                and checked(data)
            ):
                raise ValueError("Invalid INNOVA frame")
        elif key == 0 or key in self.held:
            self.active = key
        elif key == _TIMER:
            # C07 is a single press. A second copy identifies C12, a held
            # timer key. Refreshes don't advance this synthetic timer again.
            if self.timer_pressed:
                self.active = key
            else:
                self.timer_pressed = True
                self.timer = {1: 2, 2: 3, 3: 0xFF, 0xFF: 1}[self.timer]
                self._status(notify, short=True)
        elif key == _LIGHT:
            self.light = not self.light
            self._status(notify, short=False, suppress=self.suppress_first_light)
            self.suppressed |= self.suppress_first_light
            self.suppress_first_light = False
        elif key not in _SINGLES:
            raise ValueError("Unknown INNOVA key for this layout")

    def _status(self, notify: Notify, *, short: bool, suppress: bool = False) -> None:
        flags = (0x40 if self.light else 0) | (0x20 if suppress else 0)
        status = bytes((flags, self.timer))
        frame = bytes(13) + status + bytes(1) if short else bytes(14) + status + bytes(3)
        notify(self.status, frame)

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            self.suppressed
            and not declared
            and name in {"lights_on", "lights_off"}
            and error == "ServiceValidationError"
            and detail == _UNKNOWN
        ):
            return "Bit 5 suppressed the only lamp report. The toggle cannot yet target a state."
        if (
            self.lost_during_hold
            and declared
            and name == "fault:link_loss"
            and error == "ConnectionError"
            and detail == "Not connected to bed"
        ):
            return "The link dropped during the back hold, before the next refresh and release."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "keeson" or route.variant != "innova":
        return None
    motors = route.entry_data.get("motor_count", 2)
    services = route.layout.get("services", {})
    roles = {
        uuid: service
        for service, chars in services.items()
        for uuid in chars
        if uuid in (FFE_WRITE, FFE_STATUS)
    }
    if len(roles) != 2 or motors not in (2, 3, 4):
        return None
    bed = Innova(
        roles,
        motors,
        suppress_first_light=route.receiver_options.get("suppress_first_light", False),
    )
    if (
        route.layout.get("service_scoped")
        and sum(FFE_STATUS in chars for chars in services.values()) > 1
    ):
        bed.status = f"{roles[FFE_STATUS]}/{FFE_STATUS}"
    return Recipe(
        bed,
        lease_control="back_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "light:on_after_report": method("lights_on"),
            "light:already_on": method("lights_on"),
            "light:off_after_report": method("lights_off"),
            "rename:short": method("rename_device", "A"),
            "rename:trimmed": method("rename_device", " BED "),
            "fault:link_loss": method("hold_control", "back_down", 1000),
            "after_reconnect:light": method("lights_on"),
        },
    )
