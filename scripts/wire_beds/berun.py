"""BERUN 1.1.1 (7), com.okin.bedding.berun, E02–E10 and parser vectors N1–N8.

The app inherits write type from the selected characteristic. GATT roles and
the advertisement's command version are independent. Alarm storage, massage
cycles, query/reply associations, latency and link loss are synthetic. There
is no motor position report. The v7 A55A notification is log-only.
"""

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_UART = "-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    "0000ffe5" + _BT: "0000ffe9" + _BT,
    "00001000" + _BT: "00001001" + _BT,
    "6e400001" + _UART: "6e400002" + _UART,
}
_UPDATES = {
    "0000ffe0" + _BT: "0000ffe4" + _BT,
    "00001000" + _BT: "00001002" + _BT,
    "6e400001" + _UART: "6e400003" + _UART,
}
# Six held positions and the four motor keys. v7 uses discrete opcodes.
_HELD = {1, 2, 4, 8, 0x08000000, 0x1000, 0x10000, 0x4000, 0x2000, 0x8000}
_V7_HELD = {1, 2, 3, 4, 0x66, 0x60, 0x64, 0x62, 0x61, 0x63}
_V7_CLICK = {0x80, 0x81, 0x84, 0x85, 0x70}
_MASSAGE = {0x100, 0x200, 0x800, 0x400, 0x10000000}


def _checked(data: bytes) -> bool:
    return sum(data) % 256 == 255


class Berun:
    # A drop between ticks is detected on the next attempted refresh.
    loss_deadline_ms = 200

    def __init__(self, version: int, tx: str, rx: str, target: str, extended: bool) -> None:
        self.version = version
        self.tx = tx
        self.rx = rx
        self.target = target
        self.extended = extended
        self.legacy = version < 8
        self.subscribed = self.ready = self.lost_head = False
        self.held: int | None = None
        self.last_ms = 0
        self.timer = self.mode = self.head = self.foot = 0
        self.alarm = self._report_alarm(7, 30, 0x81, 9 if self.legacy else 8)

    def respond_gatt(
        self,
        action: str,
        service: str,
        uuid: str,
        data: bytes,
        now_ms: int,
        notify: Notify,
    ) -> bytes:
        if (_UPDATES if action == "subscribe" else _WRITERS).get(service) != uuid:
            raise ValueError("BERUN characteristic on the wrong service")
        return self.respond(action, uuid, data, now_ms, notify)

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_head = self.held == 1 and 0 < now_ms - self.last_ms < 200
            self.subscribed = self.ready = False
            self.held = None
        elif action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
        elif action == "before":
            if self.held is not None:
                raise ValueError("BERUN hold ended without STOP")
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected BERUN {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now_ms: int, notify: Notify) -> None:
        if self.held is None:
            if data.startswith(b"\xe7\x80\x01" if self.legacy else b"\x07\x04"):
                self._clock(data)
                self.ready = True
                return
            if not self.ready:
                raise ValueError("BERUN requires the startup calendar")
            if data.startswith(b"\xed\x80\x03" if self.legacy else b"\x07\x05"):
                self._set_alarm(data)
                return
            if data == (bytes.fromhex("e28003009a") if self.legacy else b"\x00\xc0"):
                notify(self.target, self.alarm)
                return
            # P2 intentionally sends the P1 massage query, not an A55A command.
            if data == (bytes.fromhex("e6fe16030000000002") if self.legacy else b"\x00\xb0"):
                notify(self.target, self._massage_report())
                return

        key = self._key(data)
        if key == 0:
            self.held = None
        elif self.held is not None and (key != self.held or now_ms - self.last_ms != 200):
            raise ValueError("BERUN hold changed before STOP or missed a refresh")
        elif key in (_V7_HELD if self.version == 7 else _HELD):
            self.held, self.last_ms = key, now_ms
        elif self.version == 7:
            if key not in _V7_CLICK:
                raise ValueError("unknown BERUN v7 click")
        elif key in _MASSAGE:
            self._massage(key)
        elif key != 0x20000 or self.version == 8:
            raise ValueError("unknown BERUN control")

    def _key(self, data: bytes) -> int:
        if self.version == 6:
            if len(data) == 9 and data[:3] == b"\xe6\xfe\x16" and not data[7] and _checked(data):
                return int.from_bytes(data[3:7], "little")
        elif self.version == 7:
            if (
                len(data) == 7
                and data[:2] == b"\xa5\x5a"
                and data[3:6] == b"\x00\x00\x20"
                and _checked(data[2:])
            ):
                return data[6]
        elif len(data) == 7 and data[:2] == b"\x05\x02" and not data[6]:
            return int.from_bytes(data[2:6])
        raise ValueError(f"invalid BERUN v{self.version} frame {data.hex()}")

    def _clock(self, data: bytes) -> None:
        if self.legacy and len(data) == 10 and _checked(data):
            datetime(1900 + data[3], 1 + data[4], data[5], data[6], data[7], data[8])
        elif not self.legacy and len(data) == 9:
            local = datetime(2000 + data[2], data[3], data[4], data[6], data[7], data[8])
            if local.isoweekday() % 7 != data[5]:
                raise ValueError("BERUN calendar weekday mismatch")
        else:
            raise ValueError("invalid BERUN calendar")

    def _set_alarm(self, data: bytes) -> None:
        if self.legacy and len(data) == 16 and not any(data[7:15]) and _checked(data):
            hour, minute, days, wake = data[3:7]
        elif not self.legacy and len(data) == 9 and data[6:] == bytes((0, bool(data[3]), 0)):
            days, wake, hour, minute = data[2:6]
        else:
            raise ValueError("invalid BERUN alarm frame")
        if any((hour, minute, days, wake)) and (
            hour > 23
            or minute > 59
            or days != 255
            or wake not in ((9, 17) if self.legacy else (8, 5))
        ):
            raise ValueError("expected a daily BERUN massage or Memory alarm")
        self.alarm = self._report_alarm(hour, minute, days, wake)

    def _report_alarm(self, hour: int, minute: int, days: int, wake: int) -> bytes:
        if self.legacy:
            return b"\xed\x80\x03" + bytes((hour, minute, days, wake))
        return b"\xa5\x0c\x0e\x00" + bytes((days, wake, hour, minute, 0, bool(wake)))

    def _massage(self, key: int) -> None:
        if key == 0x100:
            if self.timer or self.head or self.foot:
                self.timer = self.mode = self.head = self.foot = 0
            elif self.version == 6:
                self.timer, self.mode = 2, 1
                self.head, self.foot = (6, 9) if self.extended else (3, 6)
            elif self.version == 8:
                self.timer, self.mode, self.head, self.foot = 1, 2, 4, 6
            else:
                self.timer, self.mode, self.head, self.foot = 2, 1, 2, 4
        elif key == 0x200:
            self.timer = self.timer % 3 + 1
        elif key == 0x10000000:
            self.mode = self.mode % 3 + 1
        elif key == 0x800:
            self.head = (self.head + (3 if self.legacy else 2)) % (12 if self.legacy else 8)
        else:
            self.foot = (self.foot + (3 if self.legacy else 2)) % (12 if self.legacy else 8)

    def _massage_report(self) -> bytes:
        if self.version == 7:
            return b"\xa5\x5a" + bytes(12)
        if self.extended:
            return (
                b"\xf4\xfe\x16"
                + bytes(8)
                + bytes((self.head, self.foot))
                + bytes(6)
                + bytes((self.timer, 0, self.mode))
            )
        if self.legacy:
            return (
                b"\xed\xfe\x16"
                + bytes(4)
                + bytes((self.head, self.foot))
                + bytes(5)
                + bytes((16 * self.mode + self.timer,))
            )
        return (
            b"\xa5\x0b\x0e\x00"
            + (600 * self.timer).to_bytes(2)
            + bytes((self.mode, self.head, self.foot))
            + bytes(5)
        )

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and name == "fault:link_loss"
            and self.lost_head
            and error == "ConnectionError"
            and detail == "BERUN physical BLE session changed or disconnected"
        ):
            return "The original link dropped during the held head-up command."
        if not declared and error == "ValueError":
            if (
                name == "stop_wake_routine"
                and detail == "This bed's alarm cannot be dismissed from Home Assistant"
            ):
                return "BERUN can disable the alarm schedule but has no dismiss command."
            if name == "rename_device" and detail == "This bed cannot be renamed":
                return "BERUN saves the selected name locally and has no rename command."
        return None


def _alarm(wake: str) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": wake != "none",
                "hour": 7,
                "minute": 30,
                "weekdays": [],
                "wake_action": wake,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    variant = route.variant or route.entry_data.get("protocol_variant")
    if variant not in ("v6", "v7", "v8", "v9"):
        return None
    # HA resolves each known role in service order, independent of version.
    services = route.layout.get("services", {})
    tx = rx = rx_service = None
    for service, chars in services.items():
        if service in _WRITERS and _WRITERS[service] in chars:
            tx = _WRITERS[service]
        if service in _UPDATES and _UPDATES[service] in chars:
            rx = _UPDATES[service]
            rx_service = service
    props = route.layout.get("properties", {})
    default = props.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    if (
        not tx
        or not rx
        or not {"write", "write-without-response"}.intersection(props.get(tx, default))
        or not {"notify", "indicate"}.intersection(props.get(rx, default))
    ):
        return None
    extended = route.receiver_options.get("extended_massage", False)
    if extended and variant != "v6":
        return None
    # On split links a bare ambiguous UUID would target the write service.
    scoped = (
        route.layout.get("service_scoped")
        and sum(group.count(rx) for group in services.values()) > 1
    )
    target = f"{rx_service}/{rx}" if scoped else rx
    extra = {}
    if variant == "v6":
        for label in ("off", "on"):
            extra[f"massage:{label}"] = steps(press("massage_toggle"), method("refresh_massage"))
    return Recipe(
        Berun(int(variant[1]), tx, rx, target, extended),
        lease_control="head_up",
        renew=(1200, 800),
        loss_after_ms=135,
        extra={
            **extra,
            "alarm:massage": _alarm("massage"),
            "alarm:memory": _alarm("memory_1"),
            "fault:link_loss": method("hold_control", "head_up", 1000),
            "after_reconnect:read_alarm": method("refresh_alarm"),
            "alarm:disable": _alarm("none"),
            "stop_after_flat": steps(method("preset_flat"), method("stop_all")),
        },
    )
