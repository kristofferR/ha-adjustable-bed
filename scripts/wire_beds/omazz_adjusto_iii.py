"""Omazz Adjusto III 1.0.5 (14), com.sfd.Omazz, repaired P1 report and audit.

RemoteB alone is live. E03–E07 and E16 establish the independent last GATT
matches, gestures and two alarm tables. Service IDs, properties, link loss
and the timing and progression of P1-V25..29 timer samples are synthetic.
There is no observed angle, alarm readback or command acknowledgement.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route
from ._keeson_frames import FFE_STATUS, FFE_WRITE, checked, key_word

_HELD = {1, 2, 4, 8, 0x2000, 0x4000, 0x10000, 0x40000000}
_MASSAGE = {0x100, 0x200, 0x400, 0x800}
_SINGLE = {0x1000, 0x20000, 0x8000000}
_TIMER = (
    bytes(14) + b"\xff" + bytes(5),
    bytes(14) + b"\x01\x00",
    bytes(14) + b"\x02" + bytes(5),
    bytes(15) + b"\x03" + bytes(7),
)


class Omazz:
    def __init__(self, roles: dict[str, str], status: str) -> None:
        self.roles = roles
        self.status = status
        self.subscribed = False
        self.active = 0
        self.timer = 0
        self.weekly_full = False

    def respond_gatt(
        self, action: str, service: str, uuid: str, data: bytes, now_ms: int, notify: Notify
    ) -> bytes:
        if self.roles.get(uuid) != service:
            raise ValueError("Omazz requires the last match for each characteristic")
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
                raise ValueError("Omazz command ended without a zero release")
        elif action == "write" and uuid == FFE_WRITE and self.subscribed:
            self._write(data, notify)
        else:
            raise ValueError("Omazz needs an FFE4 subscription before writing FFE9")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if not checked(data):
            raise ValueError("invalid Omazz checksum")
        key = key_word("e5le", data)
        if self.active and key != 0 and (key != self.active or key in _MASSAGE):
            raise ValueError("expected Omazz release before another command")
        if key == 0 or key in _HELD or key in _MASSAGE:
            self.active = key
            if key == 0x200:
                self.timer = (self.timer + 1) % len(_TIMER)
                if self.timer == 1:
                    # The same value with bit 5 set must be ignored.
                    notify(self.status, bytes(13) + b"\x20\x01\x00")
                notify(self.status, _TIMER[self.timer])
        elif len(data) == 10 and data.startswith(b"\xe7\x80\x01"):
            year, month, day, hour, minute, second = data[3:9]
            datetime(1900 + year, month + 1, day, hour, minute, second)
        elif len(data) == 16 and data[:3] in (b"\xed\x80\x03", b"\xed\x80\x02"):
            _check_table(data)
            if data[2] == 3:
                self.weekly_full = all(data[5:15:4])
        elif key not in _SINGLE:
            raise ValueError("unknown Omazz RemoteB frame")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.weekly_full
            and name == "alarm:overflow"
            and error == "ValueError"
            and detail == "Each alarm table supports at most 3 enabled records"
        ):
            return "The weekly table is full. A fourth weekly row overflows before dispatch (P1-V30..32)."
        if not declared and error == "ValueError":
            if name == "rename_device" and detail == "This bed cannot be renamed":
                return "Omazz disables the name field. Its dormant builder has no UI sender."
            if (
                name == "stop_wake_routine"
                and detail == "This bed's alarm cannot be dismissed from Home Assistant"
            ):
                return "Omazz updates alarm tables but has no BLE dismissal command."
        return None


def _check_table(data: bytes) -> None:
    for offset in (3, 7, 11):
        row = data[offset : offset + 4]
        if not any(row):
            continue
        if data[2] == 3:
            valid = row[0] < 24 and row[1] < 60 and 0 < row[2] < 128
        else:
            # Same-date deltas may be negative. Java truncates each field toward zero.
            h, m, s = memoryview(row[:3]).cast("b")
            valid = (
                abs(h) < 24 and abs(m) < 60 and abs(s) < 60 and not min(h, m, s) < 0 < max(h, m, s)
            )
        if not valid or row[3] not in (0, 3):
            raise ValueError("invalid Omazz alarm record")


def _alarm(
    slot: int = 1, hour: int = 6, *, enabled: bool = True, weekly: bool = False, wake: bool = True
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "reference_time": "local_start",
                "record_identity": None,
                "slot": slot,
                "enabled": enabled,
                "hour": hour,
                "minute": 30,
                "weekdays": [0, 6] if weekly else [],
                "massage": wake,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    services = route.layout.get("services", {})
    roles = {
        uuid: service
        for service, chars in services.items()
        for uuid in chars
        if uuid in (FFE_WRITE, FFE_STATUS)
    }
    props = route.layout.get("properties", {})
    writer = props.get(FFE_WRITE, props.get("*", ["write"]))
    reader = props.get(FFE_STATUS, props.get("*", ["notify"]))
    if (
        route.bed_type != "omazz_adjusto_iii"
        or route.variant not in (None, "auto")
        or route.entry_data.get("product_type", "RemoteB") != "RemoteB"
        or len(roles) != 2
        or not {"write", "write-without-response"}.intersection(writer)
        or "notify" not in reader
    ):
        return None
    status = FFE_STATUS
    if route.layout.get("service_scoped") and sum(status in c for c in services.values()) > 1:
        status = f"{roles[FFE_STATUS]}/{FFE_STATUS}"
    return Recipe(
        Omazz(roles, status),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=155,
        extra={
            "stop:after_recall": steps(method("preset_flat"), method("stop_all")),
            "timer:next": press("massage_timer"),
            "fault:link_loss": method("hold_control", "head_down", 1000),
            "after_reconnect:timer": press("massage_timer"),
            "alarm:clear": _alarm(enabled=False),
            "alarm:once": _alarm(),
            "alarm:weekly": _alarm(weekly=True),
            "alarm:second": _alarm(2, 7, weekly=True, wake=False),
            "alarm:third": _alarm(3, 8, weekly=True),
            "alarm:overflow": _alarm(4, 9, weekly=True),
        },
    )
