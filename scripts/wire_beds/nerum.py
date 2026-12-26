"""com.okin.bedding.nerum 1.0.8 (12), E02–E14 and REPAIR_AUDIT001 R1/R2.

P1 is selected explicitly after discovery. The Nerum page and retained
2/3/4 pages are independent of the transport. Only live keys are accepted.
The discovered write properties, 7 ms delivery, loss, light toggles, initial
alarms and notification timing are synthetic. Status samples are unsolicited,
not acknowledgments. P2 fragments exercise one HA connection at a time,
including an orphan tail after reconnect. R2's Android global buffer is not
a bed feature. There is no motor position report on any of these routes.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press, steps, stop

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_GATT = {
    "p1": ("00001000" + _BT, "00001001" + _BT, "00001000" + _BT, "00001002" + _BT),
    "p2": ("0000ffe5" + _BT, "0000ffe9" + _BT, "0000ffe0" + _BT, "0000ffe4" + _BT),
    "p3": ("6e400001" + _NUS, "6e400002" + _NUS, "6e400001" + _NUS, "6e400003" + _NUS),
}
# E03/E10: head, foot, both, head tilt, lumbar. P1 opcode and P2/P3 word.
_MOTORS = ((1, 1), (2, 2), (3, 4), (4, 8), (11, 5), (12, 10), (5, 16), (6, 32), (7, 64), (8, 128))
_MOTOR_KEYS = {"nerum": 4, "2": 6, "3": 8, "4": 10}
_PRESETS = ((0x66, 0x08000000), (0x63, 0x8000), (0x61, 0x2000), (0x64, 0x10000), (0x60, 0x1000))
_FRAGMENT = bytes.fromhex("f4fe160000000000000000050600000000000002")
_TAIL = bytes.fromhex("000400")
_QUERY = bytes.fromhex("e28003009a")
_SLOTS = tuple(bytes((0, code)) for code in (0xC0, 0xD0, 0xE0))
_LOSS_MS = 303


def _key(protocol: str, opcode: int, word: int) -> bytes:
    if protocol == "p1":
        return bytes((0xA5, 0x5A, ~(0x20 + opcode) & 255, 0, 0, 0x20, opcode))
    if protocol == "p2":
        frame = b"\xe6\xfe\x16" + word.to_bytes(4, "little") + b"\0"
        return frame + bytes((~sum(frame) & 255,))
    return b"\x05\x02" + word.to_bytes(4, "big") + b"\0"


class Nerum:
    loss_deadline_ms = 607  # Interrupted at +303, settled at +307, release checks the link at +607.

    def __init__(self, protocol: str, layout: str, *, loss: bool) -> None:
        self.protocol = protocol
        _, self.tx, _, self.rx = _GATT[protocol]
        self.double_stop = layout != "nerum"
        self.stop = _key(protocol, 0, 0)
        self.motors = {_key(protocol, *pair) for pair in _MOTORS[: _MOTOR_KEYS[layout]]}
        self.head_up = _key(protocol, 1, 1)
        self.light = _key(protocol, 0x80, 0x20000)
        self.controls = self.motors | {self.light} | {_key(protocol, *pair) for pair in _PRESETS}
        if self.double_stop:
            self.controls.add(_key(protocol, 0x62, 0x4000))
        if protocol != "p1":
            self.controls.add(_key(protocol, 0, 0x40000))
        self.loss = loss
        self.interrupted = False
        self.subscribed = False
        self.startup_clock: int | None = None
        self.last_clock: int | None = None
        self.held: bytes | None = None
        self.last_ms = 0
        self.due: list[tuple[int, bytes]] = []
        self.light_on = False
        self.single_update = False
        self.partial = False
        # E13 parser examples. Incoming P2 byte 15 is ignored.
        self.bank = bytes.fromhex("ed8003061e8211082d0013173bff1200")
        self.slots = [
            bytes.fromhex(raw)
            for raw in ("000c00008205061e0001", "000d00000006082d0000", "000e0000ff07173b0001")
        ]

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = True
            if self.protocol != "p1":
                self.startup_clock = now_ms + 207
            if self.protocol == "p2":
                # R1: neither an unbuffered short ED80 nor a prefix publishes state.
                notify(self.rx, _TAIL if self.partial else bytes.fromhex("ed800300"))
                self.partial = False
        elif action == "before":
            if self.startup_clock is not None or self.held is not None or self.due:
                raise ValueError("Unfinished Nerum startup, press or burst")
            self.last_clock = None
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, now_ms, notify)
        elif (
            action == "disconnect"
            and self.loss
            and self.held == self.head_up
            and now_ms - self.last_ms == _LOSS_MS - 7
        ):
            self.interrupted = True
            self.subscribed = False
            self.held = None
        else:
            raise ValueError(f"Unexpected Nerum {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now: int, notify: Notify) -> None:
        scheduled = bool(self.due)
        if scheduled:
            when, frame = self.due[0]
            if now != when or not data.startswith(frame):
                raise ValueError("Wrong Nerum release or alarm sequence")
            self.due.pop(0)
            if data == self.stop:
                return
        if self.startup_clock is not None:
            if now != self.startup_clock or not self._clock(data):
                raise ValueError("Nerum startup requires a clock after 200 ms")
            self.startup_clock = None
            return
        if data == self.stop:
            if self.held is not None and not 300 <= now - self.last_ms <= 600:
                raise ValueError("Nerum STOP outside release window")
            offsets = (7, 300, 307) if self.double_stop and self.held in self.motors else (300,)
            self.due = [(now + delta, self.stop) for delta in offsets]
            self.held = None
            self._finish_fragment(notify)
        elif self.held is not None:
            if data != self.held or now - self.last_ms != 300:
                raise ValueError("Nerum requires the same key every 300 ms until STOP")
            self.last_ms = now
            self._finish_fragment(notify)
        elif data in self.controls:
            self.held, self.last_ms = data, now
            self._status(data, notify)
        elif self._clock(data):
            self.last_clock = now
        elif self.protocol == "p2" and data == _QUERY:
            notify(self.rx, self.bank)
        elif self.protocol == "p2" and data.startswith(b"\xed\x80\x03"):
            if (
                self.last_clock != now - 300
                or len(data) != 16
                or sum(data) & 255 != 255
                or any(
                    data[i] > 23 or data[i + 1] > 59 or data[i + 3] not in (0, 17, 18, 19)
                    for i in (3, 7, 11)
                )
            ):
                raise ValueError("Invalid Nerum P2 three-alarm bank")
            self.bank = data[:15] + b"\0"
        elif self.protocol == "p3" and data in _SLOTS:
            index = _SLOTS.index(data)
            if index == 0:
                self.due = [(now + 200, _SLOTS[1]), (now + 400, _SLOTS[2])]
            elif not scheduled:
                raise ValueError("Nerum P3 alarm queries start with slot 1")
            notify(self.rx, self.slots[index])
        elif self.protocol == "p3" and data.startswith(b"\x07") and len(data) == 9:
            if data[1] != 5 and not scheduled:
                raise ValueError("Nerum P3 alarm updates start with slot 1")
            self._set_slot(data, now)
        else:
            raise ValueError(f"Unknown Nerum {self.protocol} frame on this layout: {data.hex()}")

    def _clock(self, data: bytes) -> bool:
        if self.protocol == "p2" and len(data) == 10 and data[:3] == b"\xe7\x80\x01":
            year, month, day, hour, minute, second = data[3:9]
            datetime(1900 + year, month + 1, day, hour, minute, second)
            return sum(data) & 255 == 255
        if self.protocol == "p3" and len(data) == 9 and data[:2] == b"\x07\x04":
            year, month, day, dow, hour, minute, second = data[2:]
            return datetime(2000 + year, month, day, hour, minute, second).isoweekday() % 7 == dow
        return False

    def _set_slot(self, data: bytes, now: int) -> None:
        index = data[1] - 5
        if (
            index not in (0, 1, 2)
            or self.last_clock != now - 100 * (index + 1)
            or data[3] not in (0, 5, 6, 7)
            or data[4] > 23
            or data[5] > 59
            or data[6]
            or data[7] > 1
            or data[8]
        ):
            raise ValueError("Invalid Nerum P3 alarm slot")
        self.slots[index] = bytes((0, 12 + index, 0, 0)) + data[2:8]
        if index < 2:
            self.due = [(now + 100, bytes((7, 6 + index)))]
        else:
            self.due = [(now + 100, _SLOTS[0])]

    def _status(self, data: bytes, notify: Notify) -> None:
        if self.protocol == "p1" and data == self.light:
            self.light_on = not self.light_on
            if not self.single_update:
                # Signed 20 80 dispatches to 1F80. Only the later 2050 reports give HA state.
                self.single_update = True
                notify(self.rx, bytes.fromhex("a55a00000020800001"))
            else:
                notify(
                    self.rx, bytes.fromhex("a55a00000720500001020302") + bytes((self.light_on, 1))
                )
        elif self.protocol == "p1" and data == bytes.fromhex("a55a7b00002064"):
            notify(self.rx, bytes.fromhex("a55a0000002064"))
        elif self.protocol == "p2" and data == self.head_up:
            self.partial = True
            notify(self.rx, _FRAGMENT)

    def _finish_fragment(self, notify: Notify) -> None:
        if self.partial:
            notify(self.rx, _TAIL)
            self.partial = False

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.interrupted
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "GATT link lost during write")
        ):
            return "The simulated disconnect interrupts the second head-up write."
        if declared or self.protocol != "p1":
            return None
        if name == "sync_clock" and (error, detail) == ("ValueError", "This bed has no clock"):
            return "E06: P1 has no RTC frame."
        if (
            self.single_update
            and name in ("lights_on", "lights_off")
            and error == "ServiceValidationError"
            and detail
            == "The light's state is not known yet. Use the bed's remote or Toggle light once so the bed reports it, then try again."
        ):
            return "E13: P1's signed 20 80 echo gives no light state before the first 20 50 report."
        return None


def _alarm(
    slot: int, hour: int, minute: int, wake: str, days: list[int], *, enabled: bool = True
) -> Description:
    request = {
        "alarm": {
            "reference_time": "local_start",
            "record_identity": None,
            "slot": slot,
            "hour": hour,
            "minute": minute,
            "enabled": enabled,
            "weekdays": days,
            "wake_action": wake,
        }
    }
    return steps(method("check_alarm", request), method("configure_alarm", request))


def build(route: Route) -> Recipe | None:
    protocol = route.variant or route.entry_data.get("protocol_variant", "auto")
    if protocol == "auto":
        name = route.entry_data.get("ble_device_name", "")
        if not isinstance(name, str):
            return None
        # Smartbed selects P3. OKIN and the original unnamed/unrecognized HA fallback use P2.
        protocol = "p3" if name.lower().startswith("smartbed") else "p2"
    layout = str(route.entry_data.get("product_type", "nerum"))
    if route.bed_type != "nerum" or protocol not in _GATT or layout not in _MOTOR_KEYS:
        return None
    write_service, tx, notify_service, rx = _GATT[protocol]
    services = route.layout.get("services", {})
    props = route.layout.get("properties", {})
    if (
        tx not in services.get(write_service, ())
        or rx not in services.get(notify_service, ())
        or not {"write", "write-without-response"}.intersection(props.get(tx, ()))
        or "notify" not in props.get(rx, ())
    ):
        return None
    loss = route.receiver_options.get("link_loss", False)
    extra: dict[str, Description] = {}
    if protocol == "p1":
        extra["light:known_on"] = method("lights_on")
        extra["light:known_off"] = method("lights_off")
    else:
        extra["alarm:once"] = _alarm(1, 2, 45, "memory_1", [])
        extra["alarm:weekly"] = _alarm(1, 6, 30, "memory_1", [0])
        extra["alarm:daily"] = _alarm(3, 0, 0, "light", list(range(7)))
    if loss:
        extra["fault:link_loss"] = method("hold_control", "back_up", 1000)
        extra["after_reconnect:back_up"] = method("hold_control", "back_up", 450)
        if protocol == "p1":
            extra["after_reconnect:light"] = method("lights_toggle")
    if protocol != "p1":
        extra["alarm:disable"] = _alarm(3, 0, 0, "none", [], enabled=False)
        if protocol == "p2":
            extra["alarm:readback"] = press("nerum_alarm_refresh")
    extra["stop_after_flat"] = steps(method("preset_flat"), method("stop_all"))
    if route.sid == "nerum":
        extra["stop_during_save"] = stop(method("hold_control", "memory_1", 5200), scheduled=True, after_s=1)
        extra["stop_after_save_threshold"] = stop(
            method("hold_control", "memory_1", 12000), scheduled=True, after_s=6.5,
        )
    return Recipe(
        Nerum(protocol, layout, loss=loss),
        lease_control="back_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=_LOSS_MS if loss else None,
    )
