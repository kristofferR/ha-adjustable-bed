"""com.richmat.myside 1.0.6 (10600), P1–P3 and both Dec 5 addenda.

Only picker products 76–79. Service order, startup, held keys, alarm records
and the corrected group 06 name selector follow the app. The capability
responses, linked name, alarm contents, immediate reports and link loss are
synthetic. No listener on these products reports motor travel. The name is
queried from the bed only, with no separate sensor connection.
"""

from datetime import datetime

from scripts.wire_calls import method

from . import Notify, Recipe, Route

_N = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
_WRITERS = {
    _N: "6e400002-b5a3-f393-e0a9-e50e24dcca9e",
    "0000fee9-0000-1000-8000-00805f9b34fb": "d44bc439-abfd-45a2-b575-925416129600",
    "0000fee9-0000-1000-8000-00805f9b34bb": "d44bc439-abfd-45a2-b575-925416129622",
    "0000ffe0-0000-1000-8000-00805f9b34fb": "0000ffe2-0000-1000-8000-00805f9b34fb",
    "0000fff0-0000-1000-8000-00805f9b34fb": "0000fff2-0000-1000-8000-00805f9b34fb",
    "0000e0ff-3c17-d293-8e48-14fe2e4da212": "00000002-3c17-d293-8e48-14fe2e4da212",
}
_PROBES = tuple(map(bytes.fromhex, ("6e02010071", "6e08010178", "6e0a000179", "6e15010185")))
_REPLIES = tuple(map(bytes.fromhex, ("6e09010078", "6e0e00037f", "6e16010186")))
_NAME = bytes.fromhex("6e2008060300009f")
_LIST = bytes.fromhex("6e2008050100009c")
# Side 0. A text button held for three seconds sends 00, distinct from STOP.
_BASIC = {0, 0x24, 0x25, 0x26, 0x27, 0x2B, 0x2C, 0x2E, 0x2F, 0x31, 0x6E}
_WAKE = {0x45, 0x46, 0x58, 0x2E, 0x2F, 0x30}
_MASSAGE = {0x48, 0x4C, 0x4E, 0x5E, 0x5F, 0x61, 0x63}
_COAXING = _BASIC | _WAKE | _MASSAGE | {0x29, 0x2A, 0x2D, 0x64, 0x66, 0x69, 0x76}
_DIRECTIONS = {0x24, 0x25, 0x26, 0x27, 0x29, 0x2A}


def _report(payload: bytes) -> bytes:
    # The notify header swaps the type and length bytes of an outgoing record.
    body = bytes((0x6E, 0x20, len(payload) + 4)) + payload
    return body + bytes((sum(body) & 0xFF,))


class MySide:
    loss_deadline_ms = 200  # The next 100 ms refresh detects the lost link.

    def __init__(self, product: str, tx: str, rx: str, single: bool) -> None:
        self.coaxing = product in {"78", "79"}
        self.sleep = product in {"77", "79"}
        self.tx, self.rx, self.single = tx, rx, single
        self.startup = (b"\0", b"\1", b"\1", b"\1") if single else _PROBES
        self.phase = -1
        self.last = 0
        self.held: int | None = None
        self.lost_key: int | None = None
        # Slots 1 and 3 leave a gap. Slot 1 carries an opaque nonzero byte.
        self.alarms = {1: bytes.fromhex("37061e45a9"), 3: bytes.fromhex("00071e2e81")}

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "disconnect":
            self.lost_key, self.held, self.phase = self.held, None, -1
        elif action == "before":
            if self.held is not None:
                raise ValueError("My Side command ended without STOP")
            if self.phase != 4 + self.coaxing + self.sleep:
                raise ValueError("incomplete My Side startup")
        elif action == "subscribe" and uuid == self.rx and self.phase == -1:
            self.phase = 0
        elif action == "write" and uuid == self.tx and self.phase >= 0:
            if self.phase and now_ms - self.last < (1000 if self.phase == 1 else 100):
                raise ValueError("early My Side FIFO write")
            self._write(data, notify)
            self.last = now_ms
        else:
            raise ValueError(f"unexpected My Side {action} on {uuid}")
        return b""

    def _write(self, data: bytes, notify: Notify) -> None:
        if self.phase < 4:
            if data != self.startup[self.phase]:
                raise ValueError("unexpected My Side startup probe")
            if self.phase:
                notify(self.rx, _REPLIES[self.phase - 1])
            self.phase += 1
            return

        if self.coaxing and self.phase == 4 and not data.startswith(b"\x6e\x20\x0d\x08\x03\x01"):
            raise ValueError("expected My Side startup calendar")
        if self.sleep and self.phase == 4 + self.coaxing and data != _NAME:
            raise ValueError("expected My Side linked name query")
        if self.single and len(data) == 1:
            self._ordinary(data[0])
            return
        if len(data) < 5 or data[0] != 0x6E or sum(data[:-1]) & 255 != data[-1]:
            raise ValueError("invalid My Side frame or checksum")
        if not self.single and len(data) == 5 and data[1:3] == b"\x01\x00":
            self._ordinary(data[3])
            return
        if self.held is not None or len(data) < 8 or data[1] != 0x20 or data[2] != len(data):
            raise ValueError("invalid My Side record or missing STOP")
        if self.coaxing and len(data) == 13 and data[3:6] == b"\x08\x03\x01":
            datetime(1970 + data[6], data[7], data[8], data[9], data[10], data[11])
            if self.phase == 4:
                self.phase += 1
        elif self.sleep and data == _NAME:
            if self.phase == 4 + self.coaxing:
                self.phase += 1
            notify(self.rx, _report(b"\x06\x03\x02\x00RM-001"))
        elif self.coaxing and data[3] == 5:
            self._alarm(data, notify)
        else:
            raise ValueError("unsupported My Side extended command")

    def _ordinary(self, key: int) -> None:
        if self.held is not None and key != 0x6E and (key != self.held or key not in _DIRECTIONS):
            raise ValueError("My Side key changed before STOP")
        if key not in (_COAXING if self.coaxing else _BASIC):
            raise ValueError("unsupported My Side product key")
        if key in _DIRECTIONS or key in (0x4C, 0x4E):
            self.held = key
        elif key == 0x6E:
            self.held = None

    def _alarm(self, data: bytes, notify: Notify) -> None:
        if data == _LIST:
            for slot, record in sorted(self.alarms.items()):
                notify(self.rx, _report(bytes((5, 1, 2, slot)) + record))
            return
        slot = data[6]
        if len(data) == 8 and data[4:6] == b"\x02\x01" and slot in self.alarms:
            del self.alarms[slot]
            return
        if len(data) != 13 or data[4:6] != b"\x01\x01" or not 1 <= slot <= 7:
            raise ValueError("invalid My Side alarm record")
        record = data[7:12]
        unknown, hour, minute, mode, _ = record
        if hour > 23 or minute > 59 or mode not in _WAKE:
            raise ValueError("invalid My Side wake time or preset")
        if unknown and self.alarms.get(slot) != record[:-1] + bytes((record[-1] ^ 1,)):
            raise ValueError("only a toggle retains the My Side alarm's opaque byte")
        self.alarms[slot] = record
        notify(self.rx, _report(b"\x05\x01\x03" + data[6:12]))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and self.lost_key == 0x24
            and declared
            and error == "BedNotConnectedError"
            and detail == "The My Side BLE session ended."
        ):
            return "The link dropped after head up. The next refresh cannot use the old session."
        if not self.coaxing and not declared and error == "ServiceValidationError":
            if name in {"preset_zero_g", "preset_anti_snore", "preset_tv"} and (
                detail == "This My Side product does not offer that control."
            ):
                return "The basic and Sleep products offer Flat and two memories only."
            if name == "sync_clock" and detail == "This product has no repeat alarms.":
                return "Only Coaxing products have a repeat alarm clock."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "myside" or route.variant not in ("76", "77", "78", "79"):
        return None
    props = route.layout.get("properties", {})
    default = props.get("*", ("read", "write", "write-without-response", "notify", "indicate"))
    tx = rx = None
    single = False
    # The first two eligible handles survive changes to the framing selector.
    for service, chars in route.layout.get("services", {}).items():
        if service not in _WRITERS:
            continue
        single = service == _N
        for char in chars:
            flags = props.get(char, default)
            if tx is None and char == _WRITERS[service] and "write" in flags:
                tx = char
            if rx is None and "notify" in flags:
                rx = char
    if tx is None or rx is None:
        return None
    if route.receiver_options.keys() - {"link_loss"}:
        raise ValueError("unknown My Side receiver option")
    bed = MySide(route.variant, tx, rx, single)
    extra = {"long:flat": method("hold_control", "flat", 3000)}
    if bed.coaxing:
        for minutes in (10, 20, 30):
            extra[f"long:timer_{minutes}"] = method("hold_control", f"massage_timer{minutes}", 3000)
        extra.update(
            {
                "alarm:list": method("operation", "query"),
                "alarm:disable": method("operation", "enable", alarm_id=1, enabled=False),
                "alarm:edit": method(
                    "operation",
                    "edit",
                    alarm_id=1,
                    hour=6,
                    minute=30,
                    mode="zero_gravity",
                    weekdays={"tuple": [0, 2, 4]},
                    enabled=True,
                ),
                "alarm:add": method(
                    "operation",
                    "add",
                    hour=7,
                    minute=30,
                    mode="memory1",
                    weekdays={"tuple": [0]},
                    enabled=True,
                ),
                "alarm:delete": method("operation", "delete", alarm_id=3),
                "alarm:refresh": method("operation", "query"),
            }
        )
    loss = route.receiver_options.get("link_loss") is True
    if loss:
        extra["fault:link_loss"] = method("hold_control", "head_up", 1000)
        extra["after_reconnect:foot_down"] = method("move_feet_down")
        if bed.coaxing:
            extra["after_reconnect:alarms"] = method("operation", "query")
    return Recipe(
        bed,
        lease_control="head_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=155 if loss else None,
    )
