"""meise.motion 1.0.3 (4), com.okin.meise, frozen A28 report.

Use the reviewed classifier polarity in RECHECK and the December 3 command
and light addenda. The December 5 addenda resolve the FE 16 fragment path:
only standalone A5 0B reaches the settings consumers. A5 0C 0E is the alarm
page's readback selector on either route. Readback values, response timing,
firmware version, and initial settings are synthetic. Neither route reports
motor positions. The original save vectors and December 3 addendum disagree
on the save flag offset. Capture the original vectors' writes without
simulating a successful save.
"""

from datetime import datetime

from scripts import wire_calls

from . import Notify, Recipe, Route

_NORDIC = "-b5a3-f393-e0a9-e50e24dcca9e"
_SIG = "-0000-1000-8000-00805f9b34fb"
_NORDIC_ROLES = ("6e400002" + _NORDIC, "6e400003" + _NORDIC)
_FFE_ROLES = ("0000ffe9" + _SIG, "0000ffe4" + _SIG)
_FIRMWARE = "00002a26" + _SIG
_PROTOCOL = "00002a27" + _SIG

# Literal bytes at the writer boundary (COMMANDS.tsv and the six-model callback table).
_RAW_MOTORS = frozenset(
    map(
        bytes.fromhex,
        [
            "05020000000100",
            "05020000000200",
            "05020000000400",
            "05020000000800",
            "05020000001000",
            "05020000002000",
            "05020000004000",
            "05020000008000",
        ],
    )
)
_SIX_OKIN_MOTORS = frozenset(
    map(
        bytes.fromhex,
        [
            "e6fe16010000000004",
            "e6fe16020000000003",
            "e6fe16040000000001",
            "e6fe160800000000fd",
            "05020000005000",
            "0502000000a000",
            "05022000001000",
            "05022000002000",
            "05022000004000",
            "05022000008000",
            "e6fe161000000000f5",
            "e6fe162000000000e5",
        ],
    )
)
_RAW_PRESETS = frozenset(
    map(
        bytes.fromhex,
        ["05020800000000", "05020000100000", "05020000800000", "05020001000000", "05020004000000"],
    )
)
_SIX_OKIN_PRESETS = frozenset(
    map(
        bytes.fromhex,
        ["e6fe160000000800fd", "e6fe160010000000f5", "e6fe16000001000004", "05020000400000"],
    )
)
_SAVE_WRITES = frozenset(
    map(bytes.fromhex, ["05020000000300", "05020005000000", "05020004100000", "05020004400000"])
)
_MASSAGE = {
    "on": ("05020000010000", "e6fe16000100000004"),
    "off": ("05020200000000", "e6fe16000000020003"),
    "wave": ("05021000000000", "e6fe160000001000f5"),
    "strength": ("050200000c0000", "e6fe16000c000000f9"),
    "timer": ("05020000020000", "e6fe16000200000003"),
}


class _MeiseMotion:
    def __init__(self, roles: tuple[str, str], *, six: bool, light: bool, massage: bool) -> None:
        self.write, self.receive = roles
        self.six = six
        self.light = False if light else None
        self.massage = False if massage else None
        self.massage_commands = {
            bytes.fromhex(checked if six else raw): effect
            for effect, (raw, checked) in _MASSAGE.items()
        }
        self.massage_steps: dict[str, int] = {}
        self.subscribed = False
        self.motion: bytes | None = None
        self.last_motor_ms = 0
        self.preset: bytes | None = None
        self.clock: datetime | None = None
        self.alarm: bytes | None = None
        self.privacy = False
        self.anti_snore_level = 0

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        if action == "before":
            if self.motion is not None:
                raise ValueError("Meise Motion movement crossed a command boundary without STOP")
        elif action == "disconnect":
            self.subscribed = False
            self.motion = None
        elif action == "subscribe" and uuid == self.receive:
            self.subscribed = True
        elif (
            action == "read" and self.subscribed and not self.six and uuid in (_FIRMWARE, _PROTOCOL)
        ):
            return b"1.1" if uuid == _FIRMWARE else b"SENSOR_VOICE"
        elif action == "write" and self.subscribed and uuid == self.write:
            self._command(data, now_ms, notify)
        else:
            raise ValueError(f"unexpected Meise Motion GATT {action} on {uuid}")
        return b""

    def _command(self, data: bytes, now_ms: int, notify: Notify) -> None:
        stop = bytes.fromhex("e6fe16000000000005" if self.six else "05020000000000")
        if data == stop:
            if self.motion is not None and now_ms - self.last_motor_ms < (300 if self.six else 100):
                raise ValueError("Meise Motion STOP arrived before the app's release delay")
            self.motion = None
        elif data in (_SIX_OKIN_MOTORS if self.six else _RAW_MOTORS):
            self.motion, self.last_motor_ms = data, now_ms
        elif data in (_SIX_OKIN_PRESETS if self.six else _RAW_PRESETS):
            self.preset = data
        elif data == b"\x00\xb0":
            # OKIN's settings page sends the initial probe, while checkState skips it.
            if not self.six:
                state = bytearray(20)
                state[:2] = b"\xa5\x0b"
                state[15] = bool(self.anti_snore_level)
                state[16] = self.anti_snore_level
                state[19] = 2 * self.privacy
                notify(self.receive, bytes(state))
        elif data == bytes.fromhex("e180039b" if self.six else "00c0"):
            if self.alarm is not None:
                notify(self.receive, b"\xa5\x0c\x0e\0" + self.alarm + b"\0\x01")
            else:
                notify(self.receive, b"\xa5\x0c\x0e" + bytes(7))
        elif self.six and data in _SAVE_WRITES:
            # Write-without-response preserves these disputed vectors for comparison.
            return
        elif data == bytes.fromhex("05020002000000") and self.light is not None:
            self.light = not self.light
        elif self.massage is not None and (effect := self.massage_commands.get(data)) is not None:
            if effect in ("on", "off"):
                self.massage = effect == "on"
            else:
                self.massage_steps[effect] = self.massage_steps.get(effect, 0) + 1
        elif not self.six and data in (b"\x01\xb2\x00", b"\x01\xb2\x01"):
            self.privacy = bool(data[2])
        elif not self.six and len(data) == 5 and data[:2] == b"\x04\x0b":
            self._anti_snore(data[2:])
        elif data.startswith(b"\xe7\x80\x01" if self.six else b"\x07\x04"):
            self._clock(data)
        elif data.startswith(b"\xed\x80\x03" if self.six else b"\x07\x05"):
            self._alarm(data)
        else:
            raise ValueError(f"unexpected Meise Motion command {data.hex()}")

    def _anti_snore(self, fields: bytes) -> None:
        enabled, position, level = fields
        if fields == b"\0\0\0" or (enabled == 1 and position in (1, 2) and level in (1, 3, 6)):
            self.anti_snore_level = level
        elif not (enabled == 2 and position == 1 and level in (1, 2)):
            raise ValueError("invalid Meise Motion anti-snore fields")

    def _clock(self, data: bytes) -> None:
        if self.six and len(data) == 10 and sum(data) % 256 == 255:
            year, month, day, hour, minute, second = data[3:-1]
            self.clock = datetime(year + 1900, month + 1, day, hour, minute, second)
        elif not self.six and len(data) == 9:
            year, month, day, weekday, hour, minute, second = data[2:]
            clock = datetime(year + 1900, month + 1, day, hour, minute, second)
            if clock.weekday() != weekday:
                raise ValueError("Meise Motion SLEEP clock uses Monday as weekday zero")
            self.clock = clock
        else:
            raise ValueError("invalid Meise Motion clock frame")

    def _alarm(self, data: bytes) -> None:
        if self.six and len(data) == 16 and sum(data) % 256 == 255 and data[7:15] == bytes(8):
            fields = data[3:7]
        elif not self.six and len(data) == 9 and data[6:] in (b"\0\x01\x01", bytes(3)):
            fields = data[2:6]
            if (data[6:] == bytes(3)) != (fields == bytes(4)):
                raise ValueError("invalid Meise Motion SLEEP alarm enable trailer")
        else:
            raise ValueError("invalid Meise Motion alarm frame")
        if fields == bytes(4):
            self.alarm = None
            return
        wake, mode, hour, minute = fields
        if (
            not (wake & 0x7F)
            or (not wake & 0x80 and wake.bit_count() != 1)
            or mode not in ((17,) if self.six else (1, 4, 5, 6, 9))
            or hour >= 24
            or minute >= 60
        ):
            raise ValueError("invalid Meise Motion weekday, wake action or alarm time")
        self.alarm = fields

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if declared or error != "ServiceValidationError":
            return None
        if (
            name == ("preset_anti_snore" if self.six else "preset_tv")
            and detail
            == "Choose an available control and a duration from 1 millisecond to 60 seconds."
        ):
            return (
                "The selected app layout has no anti-snore preset."
                if self.six
                else "The four-motor page has no TV preset."
            )
        if (
            not self.six
            and name in {"memory_program_1", "memory_program_2"}
            and detail == "This meise.motion layout does not offer that saved position."
        ):
            return "Only the six-motor page offers preset saving."
        if (
            self.six
            and name == "lights_toggle"
            and detail == "Contract Test Bed does not support ambient light."
        ):
            return "The six-motor page skips the ambient light button."
        return None


def build(route: Route) -> Recipe | None:
    if route.bed_type != "meise_motion" or route.variant is not None:
        return None
    model = route.entry_data.get("product_type")
    name = str(route.entry_data.get("ble_device_name", "")).upper()
    six = model == "six"
    okin = "OKIN" in name
    sleep = not okin and "SMART" not in name and "SLEEP" in name
    if not ((six and okin) or (model == "four" and sleep)):
        return None
    services = route.layout.get("services", {})
    if list(_NORDIC_ROLES) == services.get("6e400001" + _NORDIC):
        roles = _NORDIC_ROLES
    elif all(
        services.get(service + _SIG) == [role]
        for service, role in zip(("0000ffe5", "0000ffe0"), _FFE_ROLES, strict=True)
    ):
        roles = _FFE_ROLES
    else:
        return None
    alarm = {
        "hour": 2,
        "minute": 15,
        "weekdays": [],
        "wake_action": "memory_1",
        "reference_time": "local_start",
        "record_identity": None,
    }
    extra = {
        "alarm:one_shot": wire_calls.method(
            "configure_alarm", {"alarm": {**alarm, "enabled": True}}
        ),
        "alarm:weekdays": wire_calls.method(
            "configure_alarm", {"alarm": {**alarm, "enabled": True, "weekdays": [0, 5]}}
        ),
        "alarm:disable": wire_calls.method(
            "configure_alarm", {"alarm": {**alarm, "enabled": False}}
        ),
    }
    if not six:
        extra["anti_snore:head_medium"] = wire_calls.method("set_anti_snore", True, 1, 3)
        extra["anti_snore:disable"] = wire_calls.method("set_anti_snore", False, 0, 0)
    return Recipe(
        _MeiseMotion(
            roles,
            six=six,
            light=not six and bool(route.entry_data.get("has_light")),
            massage=bool(route.entry_data.get("has_massage")),
        ),
        extra=extra,
        renew=(1200, 800),
    )
