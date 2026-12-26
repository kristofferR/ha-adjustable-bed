"""Lotus Slimflex III 1.0 (5), com.sfd.LotusRemote: one remote with 15 buttons.

Head, foot, I, II, III and M stream and end with a zero key. Flat, Zero G, the
light and massage are one frame each, so a zero key after one of them is wrong.
Service IDs, properties, link loss, the timer's progression and its sample
triggers are synthetic. The massage timer is the only feedback the app reads.
"""

from scripts.wire_calls import method, press, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

_HELD = {1, 2, 4, 8, 0x2000, 0x4000, 0x8000, 0x10000}
_TAPS = {0x100, 0x200, 0x400, 0x800, 0x1000, 0x20000, 0x8000000}
# Off, 10, 20 and 30 minutes, at byte 14 of a 16-byte report.
_TIMER = tuple(bytes(14) + bytes((status, 0)) for status in (0xFF, 1, 2, 3))


class LotusSlimflex:
    def __init__(self, roles: dict[str, str], status: str) -> None:
        self.roles = roles
        self.status = status
        self.subscribed = False
        self.active = 0
        self.tapped = False
        self.timer = 0

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if self.roles.get(uuid) != service:
            raise ValueError("Lotus Slimflex requires the last match for each characteristic")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.subscribed = False
            self.active = 0
        elif action == "subscribe" and uuid == FFE_STATUS and not self.subscribed:
            self.subscribed = True
            notify(self.status, _TIMER[self.timer])
        elif action == "before":
            if self.active:
                raise ValueError("Lotus Slimflex hold ended without its zero release")
            self.tapped = False
        elif action == "write" and uuid == FFE_WRITE:
            self._write(data, notify)
        else:
            raise ValueError("Unexpected Lotus Slimflex GATT operation")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if not checked(data):
            raise ValueError("Invalid Lotus Slimflex checksum")
        if len(data) == 18 and data[:2] == b"\xef\x02" and data[2] and not data[16]:
            return
        key = key_word("e5le", data)
        if self.active and key not in (0, self.active):
            raise ValueError("Expected the Lotus Slimflex release before another key")
        if key == 0 and self.tapped:
            raise ValueError("A Lotus Slimflex tap has no zero release")
        if key == 0 or key in _HELD:
            self.tapped = False
            self.active = key
        elif key in _TAPS:
            self.tapped = True
            if key == 0x200:
                self.timer = (self.timer + 1) % len(_TIMER)
                if self.timer == 1:
                    # Bit 5 of byte 13, a status of 0 and other lengths leave the timer alone.
                    notify(self.status, bytes(13) + b"\x20\x03\0")
                    notify(self.status, bytes(16))
                    notify(self.status, bytes(14) + b"\x03" + bytes(4))
                notify(self.status, _TIMER[self.timer])
        else:
            raise ValueError("Unknown Lotus Slimflex frame")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and error == "ValueError":
            if name == "sync_clock" and detail == "This bed has no clock":
                return "The app has no clock command. Its alarm clock runs on the phone."
            if (
                name == "stop_wake_routine"
                and detail == "This bed's alarm cannot be dismissed from Home Assistant"
            ):
                return "The app has no bed alarm to dismiss."
        return None


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    roles = {
        uuid: service
        for service, chars in services.items()
        for uuid in chars
        if uuid in (FFE_WRITE, FFE_STATUS)
    }
    if (
        route.bed_type != "lotus_slimflex"
        or route.variant not in (None, "auto")
        or route.entry_data.get("product_type", "standard") != "standard"
        or len(roles) != 2
    ):
        return None
    status = FFE_STATUS
    if route.layout.get("service_scoped") and sum(status in c for c in services.values()) > 1:
        status = f"{roles[FFE_STATUS]}/{FFE_STATUS}"
    return Recipe(
        LotusSlimflex(roles, status),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            "timer:20": press("massage_timer"),
            "fault:link_loss": method("hold_control", "head_down", 1000),
            "after_reconnect:timer": press("massage_timer"),
            "rename:limit": method("rename_device", "ABCDEFGHIJKLMN"),
        },
    )
