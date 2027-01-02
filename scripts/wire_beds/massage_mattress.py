"""Massage Mattress 1.0.1 receiver examples, injected during a passive session.

The sample service is arbitrary. The app selects by characteristic alone.
Subscription gives the test a point to inject reports, with no assertion that
a physical mattress volunteers them without a request.
"""

from . import Notify, Recipe, Route
from .glamour import absent_controls

NOTIFY = "0000ffe1-0000-1000-8000-00805f9b34fb"
REPORTS = (
    "aabbcc0000000100002101020a",  # Firmware
    "aabbcc000000000000000402030259",  # Full body, 10:01
    "aabbcc000000ff000013080301",  # Twist
    "aabbcc000000ff000001",  # No change
    "aabbcc000000ff000010080303",  # Off
    "aabbcc000000000000000000000000",  # Idle
    "aabbcc00000001000020021b0102000100020003000400050006000701081b010300000000000000000000000000000001",
)


class Mattress:
    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == NOTIFY:
            for report in REPORTS:
                notify(NOTIFY, bytes.fromhex(report))
        elif action not in {"before", "disconnect", "unsubscribe"}:
            raise ValueError(f"Unexpected operation on a read-only mattress: {action} {uuid}")
        return b""

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        return absent_controls(name, error, declared=declared)


def build(route: Route) -> Recipe:
    return Recipe(Mattress(), blocked_hold=True)
