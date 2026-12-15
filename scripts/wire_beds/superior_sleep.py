"""Superior sleep 1.0.0 (2), com.okin.bedding.superior.superior, continued A1/A2.

E04–E14 give one live BOX2422 format over two GATT routes. Speech can
reach controls missing from a product's buttons, but no massage adjustment.
The initial parser examples, one adjustment per press, retained state, one
reply on the second query, 7 ms delivery and link loss are synthetic. The
synthetic alarm readback preserves the selected weekdays across the distinct
G1 picker and E19 display orders. Actual firmware mapping is unknown.
There is no motor position parser.
"""

from __future__ import annotations

from datetime import datetime

from scripts.wire_calls import Description, method, press

from . import Notify, Recipe, Route

_BT = "-0000-1000-8000-00805f9b34fb"
_NUS = "-b5a3-f393-e0a9-e50e24dcca9e"
_BLE = ("00001000" + _BT, "00001001" + _BT, "00001002" + _BT)
_NORDIC = ("6e400001" + _NUS, "6e400002" + _NUS, "6e400003" + _NUS)
_MASSAGE = bytes.fromhex("00b0")
_ALARM = bytes.fromhex("00c0")
_STOP = bytes.fromhex("05020000000000")
_VOICE_STOP = bytes.fromhex("05020000000300")
_HEAD_UP = bytes.fromhex("05020000000100")
_MOTORS = {bytes.fromhex(f"0502000000{key:02x}00") for key in (1, 2, 4, 8, 16, 32, 64, 128)}
_SENSOR = {bytes.fromhex("05020002100000"), bytes.fromhex("05020002800000")}
_MEMORY_LOUNGE = {
    bytes.fromhex(key) for key in ("05020001000000", "05020004000000", "05020000200000")
}
_RESET = bytes.fromhex("05020800100000")
_ON = bytes.fromhex("05020008000000")
_OFF = bytes.fromhex("05020200000000")
# The selected non-motor speech keys also have a two-write, no-release path.
_VOICE = _MEMORY_LOUNGE | {
    _ON,
    _OFF,
    bytes.fromhex("05020800000000"),
    bytes.fromhex("05020000100000"),
    bytes.fromhex("05020000800000"),
    bytes.fromhex("05020002000000"),
}
_TIMER = bytes.fromhex("05020000020000")
_NEXT = bytes.fromhex("05021000000000")  # SS350 waveAdd and SS650 massageMode
_PREVIOUS = bytes.fromhex("05020400000000")
_LEVELS = {
    bytes.fromhex("050200000c0000"): (1, 1),
    bytes.fromhex("05020180000000"): (-1, -1),
    bytes.fromhex("05020000080000"): (1, 0),
    bytes.fromhex("05020080000000"): (-1, 0),
    bytes.fromhex("05020000040000"): (0, 1),
    bytes.fromhex("05020100000000"): (0, -1),
}
_LOSS_MS = 103


class SuperiorSleep:
    loss_deadline_ms = 107  # Loss during the second 7 ms write.

    def __init__(
        self, product: str, tx: str, rx: str, massage: str, alarm: str, *, loss: bool
    ) -> None:
        self.product, self.tx, self.rx = product, tx, rx
        self.massage = bytearray.fromhex(massage)
        self.alarm = bytes.fromhex(alarm)
        self.loss = loss
        self.interrupted = False
        self.adjustments = {_TIMER, _NEXT, _ON, _OFF}
        if product == "ss350":
            self.adjustments.add(_PREVIOUS)
        for frame, (head, foot) in _LEVELS.items():
            layout = "ss350" if head == foot else "ss650"
            if product == layout:
                self.adjustments.add(frame)
        self.subscribed = False
        self.starting = False
        self.pending: list[tuple[int, bytes]] = []
        self.held: bytes | None = None
        self.count = self.last_ms = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "subscribe" and uuid == self.rx and not self.subscribed:
            self.subscribed = self.starting = True
        elif action == "before":
            if self.pending or self.starting:
                raise ValueError("Incomplete Superior sleep startup or burst")
            if self.held is not None:
                sensor = self.held in _SENSOR and self.count == 50
                spoken = self.held in _VOICE and self.count == 2
                if not (sensor or spoken):
                    raise ValueError("Unfinished Superior sleep gesture")
                self.held = None
        elif action == "write" and uuid == self.tx and self.subscribed:
            self._write(data, now_ms, notify)
        elif (
            action == "disconnect"
            and self.loss
            and self.held == _HEAD_UP
            and self.count == 1
            and now_ms - self.last_ms == _LOSS_MS - 7
        ):
            self.interrupted = True
            self.subscribed = False
            self.held = None
        else:
            raise ValueError(f"Unexpected Superior sleep {action} on {uuid}")
        return b""

    def _write(self, data: bytes, now: int, notify: Notify) -> None:
        if self.pending:
            if (now, data) != self.pending[0]:
                raise ValueError("Wrong Superior sleep burst order or cadence")
            self.pending.pop(0)
            if not self.pending and data in (_MASSAGE, _ALARM):
                notify(self.rx, self.alarm if data == _ALARM else bytes(self.massage))
            return
        if self.held is not None:
            elapsed = now - self.last_ms
            if self.held == data and elapsed == 100:
                if self.product == "ss650" and data in _MEMORY_LOUNGE and self.count >= 2:
                    raise ValueError("SS650 memory and lounge are speech only")
                self.count += 1
                self.last_ms = now
                return
            cleanup = _MASSAGE if self.held in self.adjustments else _STOP
            if (
                self.held in _SENSOR
                or (self.product == "ss650" and self.held in _MEMORY_LOUNGE)
                or data != cleanup
                or not 0 < elapsed <= 100
                or (cleanup == _MASSAGE and elapsed != 100)
            ):
                raise ValueError("Superior sleep press missing its matching refresh or release")
            self.held = None
        if self.starting and not data.startswith(b"\x07\x04"):
            raise ValueError("Superior sleep must set the clock before control")
        if data.startswith(b"\x07\x04") and len(data) == 9:
            year, month, day, weekday, hour, minute, second = data[2:]
            if datetime(2000 + year, month, day, hour, minute, second).isoweekday() != weekday:
                raise ValueError("Invalid Superior sleep clock weekday")
            self.pending = [(now + 100, data)]
            if self.starting:
                self.pending += [(now + 500, _MASSAGE), (now + 600, _MASSAGE)]
                self.starting = False
        elif data.startswith(b"\x07\x05") and len(data) == 9:
            mask, mode, hour, minute = data[2:6]
            if (
                mode != 6
                or hour > 23
                or minute > 59
                or data[6:] != b"\x00\x01\x01"
                or (not mask & 0x80 and (mask or hour or minute))
            ):
                raise ValueError("Invalid Superior sleep picker alarm")
            # Sunday stays at bit 0. Monday through Saturday reverse order.
            display = (mask & 1) | sum(1 << (7 - bit) for bit in range(1, 7) if mask & (1 << bit))
            # Preserve a nonzero report for enabled with no selected days.
            self.alarm = (
                b"\xa5\x0c\x00\x00" + bytes((display or mask, mode, hour, minute)) + bytes(4)
            )
            self.pending = [(now + 100, data), (now + 500, _ALARM), (now + 600, _ALARM)]
        elif data in (_STOP, _VOICE_STOP, _MASSAGE, _ALARM):
            self.pending = [(now + 100, data)]
        elif (
            data in _MOTORS
            or data in _VOICE
            or data in _SENSOR
            or data == _RESET
            or data in self.adjustments
        ):
            self.held, self.last_ms, self.count = data, now, 1
            if data in self.adjustments:
                self._adjust(data)
        else:
            raise ValueError(f"Unknown Superior sleep frame on {self.product}: {data.hex()}")

    def _adjust(self, frame: bytes) -> None:
        report = self.massage
        if frame in _LEVELS:
            # Raw 2 and 6 both display level 3. Use 6 when stepping back to it.
            levels = (0, 1, 3, 6, 5)
            for offset, step in enumerate(_LEVELS[frame], 7):
                if step:
                    raw = report[offset] & 15
                    level = levels.index(6 if raw == 2 else raw)
                    report[offset] = (report[offset] & 0xF0) | levels[min(4, max(0, level + step))]
        elif frame in (_NEXT, _PREVIOUS):
            report[6] = 1 + (report[6] - 1 + (1 if frame == _NEXT else -1)) % 3
        else:
            seconds = int.from_bytes(report[4:6], "big")
            if frame == _TIMER:
                seconds = (((seconds + 599) // 600) % 3 + 1) * 600
            else:
                seconds = 600 if frame == _ON else 0
            report[4:6] = seconds.to_bytes(2, "big")

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            declared
            and self.interrupted
            and name == "fault:link_loss"
            and (error, detail) == ("ConnectionError", "GATT link lost during write")
        ):
            return "The injected link loss interrupts the second head-up write."
        if declared or error != "ServiceValidationError":
            return None
        unavailable = {"feet_up": "feet_up", "feet_down": "feet_down"}
        if self.product == "ss350":
            unavailable.update(
                head_up="back_up",
                head_down="back_down",
                lumbar_up="lumbar_up",
                lumbar_down="lumbar_down",
            )
        else:
            unavailable.update(
                memory_recall_1="memory_1", memory_program_1="memory_1", preset_lounge="lounge"
            )
        control = unavailable.get(name)
        if (
            not control
            or detail
            != f"The selected Superior Sleep product or command input does not offer {control}."
        ):
            return None
        if name.startswith("feet_"):
            return "The app's Foot pair is on Legs. There is no additional Feet pair."
        return f"E14: {self.product.upper()} has no {control} button."


def _alarm(wake: str, days: list[int], *, enabled: bool = True) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "reference_time": "local_start",
                "record_identity": None,
                "enabled": enabled,
                "hour": 6,
                "minute": 42,
                "wake_action": wake,
                "weekdays": days,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    product = "ss350" if route.variant in (None, "auto") else route.variant
    name = route.entry_data.get("ble_device_name")
    if (
        route.bed_type != "superior_sleep"
        or product not in ("ss350", "ss650")
        or not isinstance(name, str)
        or not name
    ):
        return None
    service, tx, rx = _BLE if name.startswith("BLE") else _NORDIC
    chars = route.layout.get("services", {}).get(service, ())
    props = route.layout.get("properties", {})
    if (
        tx not in chars
        or rx not in chars
        or "write-without-response" not in props.get(tx, ())
        or not {"notify", "indicate"}.intersection(props.get(rx, ()))
    ):
        return None
    options = route.receiver_options
    loss = options.get("link_loss", False)
    speech = (
        ("back_up", "back_down", "lumbar_up", "lumbar_down")
        if product == "ss350"
        else ("memory_1", "memory_2", "lounge")
    )
    extra = {
        "speech:" + action: method("action", action, speech=True, duration_ms=350)
        for action in (*speech, "massage_on", "massage_off")
    }
    extra["button:after_speech"] = press("superior_sleep_massage_timer")
    extra["alarm:empty_picker"] = _alarm("wake_mode_2", [])
    extra["alarm:weekdays"] = _alarm("wake_mode_1", [0, 2, 6])
    extra["alarm:sunday"] = _alarm("wake_mode_2", [6])
    if loss:
        extra["fault:link_loss"] = method("hold_control", "head_up", 1000)
        extra["after_reconnect:alarm"] = press("superior_sleep_query_alarm")
    extra["alarm:disable"] = _alarm("wake_mode_2", [0, 2, 6], enabled=False)
    return Recipe(
        SuperiorSleep(
            product,
            tx,
            rx,
            options.get("initial_massage", "a50b0e0002580202030000"),
            options.get("initial_alarm", "a50c00003e05061e00000000"),
            loss=loss,
        ),
        lease_control="head_up",
        renew=(1200, 800),
        extra=extra,
        loss_after_ms=_LOSS_MS if loss else None,
    )
