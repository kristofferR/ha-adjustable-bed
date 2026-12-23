"""AVEK Ergo System, com.moteck.TBA4AK 2.0.2, A154 P1 and A154-A1 recheck.

CV01-CV10, IV01 and the PV fixtures supply the keys, persisted app identity,
count format and displayed zones. Travel (one count per 30 ms of refresh),
sampling, GATT properties and link loss are synthetic. Only Initial needs the
identity exchange. Its app waiter requests cancellation conditionally.
The ten-second bound belongs to HA. The firmware timeout is unknown.
"""

from scripts.wire_calls import method, press

from . import Notify, Recipe, Route
from .moteck_tba5 import TX, Uart, checked, has_uart

_MOTION = {0x20: (0, 1), 0x10: (0, -1), 8: (1, 1), 4: (1, -1)}
_INITIAL = 0x0800


class Avek(Uart):
    def __init__(self) -> None:
        keys = (*_MOTION, 0x0200, 0x0100, 2, 1, 0x0400, _INITIAL)
        super().__init__(bytes.fromhex("001122334455"), dict.fromkeys(keys, 90))
        self.counts = [10000, 10462]
        self.sample_ms = 0

    def _report(self, index: int, notify: Notify) -> None:
        prefix = bytes.fromhex("b0061000c3") + bytes([index])
        notify(TX, checked(prefix + self.counts[index].to_bytes(2, "little", signed=True)))

    def identified(self, notify: Notify) -> None:
        for index in (0, 1):
            self._report(index, notify)

    def pressed(self, key: int, now_ms: int, notify: Notify) -> None:
        if key == _INITIAL:
            if not self.recognized:
                raise ValueError("Initial requires this link's identity reply")
            moves = ((0, -1), (1, -1))
        elif key in _MOTION:
            moves = (_MOTION[key],)
        else:
            return  # No known count effect for A-D or Save.
        if self.held is None:
            self.sample_ms = now_ms + 90
            return
        for index, direction in moves:
            old = self.counts[index]
            current = min(10462, max(10000, old + direction * ((now_ms - self.last_ms) // 30)))
            self.counts[index] = current
            if current != old and (now_ms >= self.sample_ms or current in (10000, 10462)):
                self._report(index, notify)
        if now_ms >= self.sample_ms:
            self.sample_ms = now_ms + 540

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if not declared and (name, error, detail) == ("head_up", "unsupported", ""):
            return "The firmness panel has no head motor. The probe receives the identity request."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "avek" or route.variant is not None or not has_uart(route):
        return None
    return Recipe(
        Avek(),
        lease_control="shoulder_hard",
        renew=(1200, 800),
        observe_after_notify=("identity_reply_sent", "raw_counts", "app_display_levels"),
        observe_after={"fault:link_loss": ("identity_reply_sent", "raw_counts")},
        loss_after_ms=135,
        extra={
            "fault:link_loss": method("hold_control", "hip_soft", 1000),
            "after_reconnect:initial": press("initial"),
        },
    )
