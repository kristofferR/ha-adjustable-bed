"""SUTA (Intretech) com.intretech.app.suta 1.0.3 (3) framed and legacy direct BLE."""

from __future__ import annotations

from itertools import cycle

from scripts.wire_calls import Description, method, press, set_value, steps

from . import Notify, Recipe, Route

_SERVICE = "0000ff00-0000-1000-8000-00805f9b34fb"
_WRITE = "0000fff1-0000-1000-8000-00805f9b34fb"
_NOTIFY = "0000fff2-0000-1000-8000-00805f9b34fb"

_INTRETECH_MOTORS = {0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08}
_LEGACY_STOP = bytes.fromhex("0100000000")
_LEGACY_MOTORS = {
    0x000001, 0x000002, 0x000004, 0x000008, 0x000010, 0x000020, 0x000040, 0x000080,
}

_MODEL_INTRETECH_KEYS = {
    "suta_900i": {
        0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08,
        0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x15,
    },
    "suta_500i": {
        0x03, 0x04, 0x07, 0x08,
        0x0C, 0x0D, 0x12, 0x14, 0x15, 0x1A, 0x20, 0x21, 0x22, 0x23, 0x24,
    },
}
_MODEL_LEGACY_KEYS = {
    "suta_900i": {
        0x000001, 0x000002, 0x000004, 0x000008, 0x000010, 0x000020, 0x000040, 0x000080,
        0x000100, 0x000200, 0x000400, 0x000800, 0x001000, 0x002000, 0x004000,
        0x008000, 0x010000, 0x020000, 0x040000, 0x200000,
    },
    "suta_500i": {
        0x000004, 0x000008, 0x000040, 0x000080,
        0x000100, 0x000200, 0x000400, 0x000800, 0x001000, 0x002000,
        0x008000, 0x020000, 0x100000, 0x200000, 0x400000,
    },
}


def _checksum(body: bytes) -> int:
    return (~sum(body)) & 0xFF


def _rx(rx_type: int, payload: bytes) -> bytes:
    body = bytes((0xBF, (len(payload) + 2) & 0xFF, rx_type & 0xFF, len(payload) & 0xFF)) + payload
    return body + bytes((_checksum(body),))


def _next_idx(current: int) -> int:
    return current + 1 if current < 256 else 0


class SutaIntretechBed:
    """Simulated SUTA (Intretech) receiver verifying framing, PIN, releases and reports."""

    def __init__(self, *, intretech: bool, model: str, bed_count: int, fw_minor: int) -> None:
        self.intretech = intretech
        self.model = model
        self.bed_count = bed_count
        self.fw_minor = fw_minor
        self.subscribed = False
        self.authenticated = not intretech
        self.pkg_idx = 0
        self.active_motor: tuple[int, int] | None = None  # (key, bed) or (legacy_key, bed)
        self.lost_in_motion = False
        self.pin = 123456
        self.light_on = {0x21: True, 0x22: True}
        self.sensor_on = True
        self.head_pct = 50
        self.foot_pct = 25
        self.waist_pct = 100
        self.back_pct = 50
        self.head_shake = 2
        self.foot_shake = 1
        self.timers = cycle((0, 1, 2))
        self.alarms: dict[tuple[int, int], tuple[int, int, int, int, int, int]] = {
            (0x21, 0): (30, 7, 0x1F, 0, 0x12, 2)
        }
        # 120 ms inter-frame gate + 7 ms write + 1000 ms latched hold = 1127 ms.
        self.loss_deadline_ms = 1127

    def respond(self, action: str, uuid: str, data: bytes, now_ms: int, notify: Notify) -> bytes:
        del now_ms
        if action == "disconnect":
            if self.intretech:
                self.lost_in_motion = self.active_motor is not None and self.active_motor[0] == 0x08
            else:
                self.lost_in_motion = self.active_motor is not None and self.active_motor[0] == 0x000080
            self.subscribed = False
            self.authenticated = not self.intretech
            self.pkg_idx = 0
            self.active_motor = None
            return b""
        if action == "before":
            if self.active_motor is not None:
                raise ValueError("SUTA (Intretech) movement ended without release")
            return b""
        if action == "subscribe" and uuid == _NOTIFY and not self.subscribed:
            self.subscribed = True
            return b""
        if action == "write" and uuid == _WRITE and self.subscribed:
            if self.intretech:
                self._write_intretech(data, notify)
            else:
                self._write_legacy(data, notify)
            return b""
        raise ValueError(f"Unexpected SUTA (Intretech) GATT operation: {action} on {uuid}")

    def _emit_position(self, bed: int, notify: Notify) -> None:
        shake_mask = (1 << self.head_shake) | (1 << (4 + self.foot_shake))
        payload = bytes(
            (
                bed,
                self.head_pct,
                self.foot_pct,
                self.waist_pct,
                self.back_pct,
                0, 10, 0, 15, 0, 8, 0, 20,
                shake_mask,
                1 if self.light_on.get(bed, self.light_on[0x21]) else 0,
            )
        )
        notify(_NOTIFY, _rx(0x54, payload))

    def _write_intretech(self, frame: bytes, notify: Notify) -> None:
        if len(frame) < 6 or frame[0] != 0xAF:
            raise ValueError(f"Invalid Intretech frame header: {frame.hex()}")
        if frame[1] != (len(frame) - 3) & 0xFF:
            raise ValueError(f"Invalid Intretech frame length byte: {frame.hex()}")
        if _checksum(frame[:-1]) != frame[-1]:
            raise ValueError(f"Invalid Intretech checksum: {frame.hex()}")
        if frame[2] != (self.pkg_idx & 0xFF):
            raise ValueError(f"Expected packageIndex {self.pkg_idx & 0xFF}, got {frame[2]}")
        cmd_type = frame[3]
        subcmd = frame[4]
        data_len = frame[5]

        if cmd_type == 0x44:
            if subcmd == 0x32 and data_len == 4 and len(frame) == 11:
                self.pkg_idx = _next_idx(self.pkg_idx)
                supplied = int.from_bytes(frame[6:10], "big")
                ok = supplied == self.pin
                self.authenticated = ok
                notify(_NOTIFY, _rx(0x32, bytes((1 if ok else 0,))))
                return
            if not self.authenticated:
                raise ValueError("Parameter write before PIN verification")
            if subcmd == 0x30 and data_len == 4 and len(frame) == 11:
                self.pkg_idx = _next_idx(self.pkg_idx)
                self.pin = int.from_bytes(frame[6:10], "big")
                notify(_NOTIFY, _rx(0x30, bytes((1,))))
                return
            if subcmd == 0x31 and data_len == 6 and len(frame) == 13:
                self.pkg_idx = _next_idx(self.pkg_idx)
                notify(_NOTIFY, _rx(0x31, bytes((1,))))
                return
            raise ValueError(f"Unknown 0x44 subcommand: {frame.hex()}")

        if cmd_type == 0x66:
            if subcmd == 0x44 and data_len == 2 and frame[6:8] == bytes((0x21, 0x01)):
                self.pkg_idx = _next_idx(self.pkg_idx)
                return
            raise ValueError(f"Unknown 0x66 reset ACK: {frame.hex()}")

        if cmd_type != 0x22:
            raise ValueError(f"Unknown Intretech cmdType 0x{cmd_type:02X}")
        if not self.authenticated:
            raise ValueError("App command before PIN verification")
        self.pkg_idx = _next_idx(self.pkg_idx)

        if subcmd == 0x52 and data_len == 2:
            notify(_NOTIFY, _rx(0x53, bytes((self.bed_count,))))
        elif subcmd == 0x53 and data_len == 2:
            if frame[6] == 0x23:
                raise ValueError("Position query must remap BED_BOTH (0x23) to BED_LEFT (0x21)")
            self._emit_position(frame[6], notify)
        elif subcmd == 0x50 and data_len == 9:
            for (bed, clock_id), (minute, hour, week, pos, shake, ctype) in sorted(self.alarms.items()):
                notify(_NOTIFY, _rx(0x51, bytes((bed, clock_id, minute, hour, week, pos, shake, ctype & 0xFF))))
        elif subcmd == 0x58 and data_len == 2:
            notify(_NOTIFY, _rx(0x56, bytes((self.fw_minor, 1))))
        elif subcmd == 0x71 and data_len == 2:
            notify(_NOTIFY, _rx(0x57, bytes((1 if self.sensor_on else 0,))))
        elif subcmd == 0x72 and data_len == 2:
            if frame[6] != 0x23:
                raise ValueError("Sensor write must target BED_BOTH (0x23)")
            self.sensor_on = frame[7] == 1
            notify(_NOTIFY, _rx(0x57, bytes((1 if self.sensor_on else 0,))))
        elif subcmd == 0x55 and data_len == 2:
            notify(_NOTIFY, _rx(0x55, bytes((1, 1, 1, 0, 1, 1, 1, 1, 0, 1, 1, 1))))
        elif subcmd == 0x51 and data_len == 8:
            bed, clock_id, minute, hour, week, pos, shake, raw_type = frame[6:14]
            ctype = raw_type - 256 if raw_type >= 128 else raw_type
            if ctype == -1:
                self.alarms.pop((bed, clock_id), None)
            else:
                self.alarms[(bed, clock_id)] = (minute, hour, week, pos, shake, ctype)
            notify(_NOTIFY, _rx(0x52, bytes((bed, clock_id))))
        elif data_len == 2 and subcmd in _MODEL_INTRETECH_KEYS[self.model]:
            bed, is_action = frame[6], frame[7]
            if subcmd in _INTRETECH_MOTORS:
                if is_action == 1:
                    if self.active_motor is not None:
                        raise ValueError("Intretech motor pressed before releasing active motor")
                    self.active_motor = (subcmd, bed)
                elif is_action == 0:
                    if self.active_motor is not None and self.active_motor != (subcmd, bed):
                        raise ValueError("Intretech release key/bed does not match active motor")
                    self.active_motor = None
                else:
                    raise ValueError(f"Invalid is_action byte: {is_action}")
            else:
                if self.active_motor is not None:
                    raise ValueError("Non-motor key sent while motor active")
                if is_action != 1:
                    raise ValueError("Non-motor Intretech key must send is_action=1 only")
                if subcmd == 0x13:
                    toggled = (0x21, 0x22) if bed == 0x23 else (bed,)
                    for side_bed in toggled:
                        self.light_on[side_bed] = not self.light_on.get(side_bed, True)
                        self._emit_position(side_bed, notify)
                elif subcmd == 0x12:
                    notify(_NOTIFY, _rx(0x02, bytes((next(self.timers),))))
        else:
            raise ValueError(f"Unknown {self.model} Intretech frame: {frame.hex()}")

    def _write_legacy(self, frame: bytes, notify: Notify) -> None:
        if len(frame) != 5 or frame[0] != 0x01 or frame[1] not in (0x00, 0x01, 0x02):
            raise ValueError(f"Invalid Legacy 5-byte frame: {frame.hex()}")
        bed = frame[1]
        key_code = (frame[2] << 16) | (frame[3] << 8) | frame[4]
        if key_code == 0x000000:
            self.active_motor = None
            return
        if self.active_motor is not None:
            raise ValueError("Legacy key sent before mandatory 000000 release")
        if key_code not in _MODEL_LEGACY_KEYS[self.model]:
            raise ValueError(f"Unknown {self.model} Legacy key: 0x{key_code:06X}")
        self.active_motor = (key_code, bed)
        if key_code == 0x020000:
            head = 0x09 if self.model == "suta_500i" else 0x10
            notify(_NOTIFY, bytes((head, next(self.timers))))

    def intended(self, name: str, error: str, detail: str, *, declared: bool) -> str | None:
        if (
            name == "fault:link_loss"
            and declared
            and self.lost_in_motion
            and error == "BedNotConnectedError"
            and detail
            == "The bed is not connected. Check that it is powered on and in range, then try again."
        ):
            return "The link dropped while back_down was held, before release."
        if error != "ServiceValidationError" or declared:
            return None
        if detail.startswith("Contract Test Bed does not support "):
            return f"The {self.model} {'Intretech' if self.intretech else 'Legacy'} layout does not offer {name}."
        return None


def _alarm(
    hour: int,
    minute: int,
    days: list[int],
    *,
    slot: int = 1,
    wake_action: str = "zero_g",
    head_level: int = 1,
    foot_level: int = 0,
    enabled: bool = True,
) -> Description:
    return method(
        "configure_alarm",
        {
            "alarm": {
                "enabled": enabled,
                "hour": hour,
                "minute": minute,
                "weekdays": days,
                "slot": slot,
                "wake_action": wake_action,
                "head_massage_level": head_level,
                "foot_massage_level": foot_level,
                "reference_time": "local_start",
                "record_identity": None,
            }
        },
    )


def build(route: Route) -> Recipe | None:
    if route.bed_type != "suta_intretech" or route.variant not in ("suta_900i", "suta_500i"):
        return None
    chars = route.layout.get("services", {}).get(_SERVICE, ())
    if _WRITE not in chars or _NOTIFY not in chars:
        return None
    opts = route.receiver_options
    intretech = bool(opts.get("intretech", False))
    bed_count = int(opts.get("bed_count", 2 if route.variant == "suta_900i" else 1))
    fw_minor = int(opts.get("fw_minor", 22 if route.variant == "suta_900i" else 21))

    bed = SutaIntretechBed(
        intretech=intretech,
        model=route.variant,
        bed_count=bed_count,
        fw_minor=fw_minor,
    )
    extra: dict[str, Description] = {}
    if intretech:
        extra["clock:sync"] = method("sync_clock")
        extra["alarm:weekly"] = _alarm(7, 30, [0, 1, 2, 3, 4], slot=1, wake_action="zero_g")
        extra["alarm:once"] = _alarm(
            8, 15, [], slot=2, wake_action="memory_1", head_level=2, foot_level=1
        )
        extra["alarm:disable"] = _alarm(
            7, 30, [0, 1, 2, 3, 4], slot=1, wake_action="zero_g", enabled=False
        )
        extra["alarm:list"] = method("list_alarms", refresh=True)
        extra["alarm:delete"] = method("delete_alarm", 2)
        extra["rename"] = method("rename_device", "MYBED1")
        if route.variant == "suta_900i":
            extra["side:right"] = set_value("select", "suta_intretech_controlled_side", "right")
            extra["side:both"] = set_value("select", "suta_intretech_controlled_side", "both")
            extra["sensor:off"] = method("set_automatic_light", False)
            extra["sensor:on"] = method("set_automatic_light", True)
        extra["fault:link_loss"] = method("hold_control", "back_down", 1000)
        extra["after_reconnect:change_pin"] = method("change_pin", "654321")
    else:
        timer = press("suta_intretech_massage_timer")
        extra["timer:next"] = steps(timer, timer)
        extra["fault:link_loss"] = method("hold_control", "back_down", 1000)
        extra["after_reconnect:timer"] = timer
        if route.variant == "suta_500i":
            extra["stop:running_flat"] = steps(method("preset_flat"), method("stop_all"))

    return Recipe(
        bed,
        lease_control="back_up",
        renew=(1200, 800),
        loss_after_ms=375,
        extra=extra,
    )
