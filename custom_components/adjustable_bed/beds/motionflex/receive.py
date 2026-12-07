"""MotionFlex's direct-bed replies and bounded notification framing."""

from dataclasses import dataclass

from ...alarm import WEEKDAYS
from ...codec import richmat as codec

type Value = str | int | float | bool | list[int] | dict[str, Value]

LITERALS = {
    bytes.fromhex("6e09010078"): "alarm_capability",
    bytes.fromhex("6e0e00037f"): "light_capability",
    bytes.fromhex("6e07010177"): "alarm_add_success",
    bytes.fromhex("6e07010278"): "alarm_cancel_success",
    bytes.fromhex("6e1a000189"): "aromatherapy_capability",
    bytes.fromhex("6e90c101c0"): "detection_capability",
    bytes.fromhex("6e2100008f"): "snore_capability",
    bytes.fromhex("6e16010186"): "music_capability",
}

@dataclass(frozen=True, slots=True)
class RepeatAlarmReply:
    listed: bool
    alarm_id: int
    auxiliary: int
    hour: int
    minute: int
    mask: int
    preset_code: int

    def attributes(self) -> dict[str, object]:
        return {
            "id": self.alarm_id,
            "auxiliary": self.auxiliary,
            "hour": self.hour,
            "minute": self.minute,
            "enabled": bool(self.mask & 1),
            "weekdays": [day for i, day in enumerate(WEEKDAYS) if self.mask & (0x80 >> i)],
            "preset_code": self.preset_code,
        }


def _common(packet: bytes) -> dict[str, Value] | None:
    selector, value = packet[2:4]
    high, low = selector >> 4, selector & 0xF
    if selector == 0:
        return {"protocol_version": value}
    if high == 1:
        return {"bed_mode_v1": low}
    if high == 3:
        return {"motor_v1": {"number": low >> 2, "status": low & 3, "angle": value}}
    if high == 0xB:
        # The music status bits the music page shows: USB channel and Bluetooth.
        return {"music_usb": bool(low & 1), "music_bluetooth": bool(value & 0x20)}
    if high == 0xA:
        packed = low << 8 | value
        return {"massage_v1": {
            "mode": packed >> 9,
            "massage1": packed >> 6 & 7,
            "massage2": packed >> 3 & 7,
            "massage3": packed & 7,
        }}
    if selector == 0xC2:
        return {"detection_status": {2: "stop", 3: "pause", 4: "repeat"}.get(value >> 4, "start")}
    if 0xC3 <= selector <= 0xC6:
        part = ("motor", "massage", "under_bed_light", "usb")[selector - 0xC3]
        status = {0: "abnormal", 1: "normal", 2: "control_box_malfunction"}
        return {f"detection_{part}": {"channel": value >> 4, "status": status.get(value & 0xF, "not_plugged_in")}}
    return None


def _blanket(sub: int, payload: bytes) -> dict[str, Value] | None:
    # The app discards these fields after parsing them. Keep their raw values
    # in diagnostics without assigning temperature units or exposing controls.
    match sub:
        case 1 | 6 | 8 if len(payload) > 7:
            key = {1: "power", 6: "mite_removal", 8: "setting"}[sub]
            return {f"blanket_{key}": payload[7]}
        case 2 if len(payload) > 9:
            seconds = int.from_bytes(payload[8:10], "big")
            return {"blanket_delay": {"setting": payload[7], "minutes": (seconds + 30) // 60}}
        case 5 if len(payload) > 9:
            return {"blanket_mode": list(payload[7:10])}
        case 7 if len(payload) > 20:
            return {"blanket_schedule": list(payload[6:21])}
        case 9 if len(payload) > 11:
            return {"blanket_live": list(payload[7:12])}
    return None


def parse(packet: bytes) -> dict[str, Value] | RepeatAlarmReply | None:
    if packet in LITERALS:
        return {"event": LITERALS[packet]}
    if len(packet) == 5 and packet[:2] == b"\x6e\x90":
        return _common(packet)
    if (
        len(packet) < 7
        or packet[:2] != b"\x6e\x20"
        or packet[2] != len(packet)
        or not codec.is_valid(packet)
    ):
        return None
    # The checksum cannot supply a missing payload field.
    p = packet[:-1]
    category, sub, operation = p[3:6]
    if category == 0xA and 1 <= sub <= 5:
        key = ("motor", "massage", "under_bed_light", "rgb", "c65")[sub - 1]
        return {f"check_{key}": packet.hex()}
    if operation not in (2, 3):
        return None
    if category == 1 and sub == 2 and len(p) > 9:
        if len(p) == 12:
            return None  # A monitoring height requires both bytes.
        return {
            "height": (p[7] * 256 + p[8]) / 10,
            "type": p[9],
            "angle": p[10] if len(p) > 10 else -1,
            "monitorHeight": (p[11] * 256 + p[12]) / 10 if len(p) > 12 else 0,
        }
    if category == 2:
        if sub == 1 and len(p) > 6 and (len(p) - 6) % 2 == 0:
            return {
                "head" if p[i] == 1 else "foot": p[i + 1]
                for i in range(6, len(p), 2)
                if p[i] in (1, 2)
            }
        if sub in (2, 4, 5, 6) and len(p) > 7:
            return {
                {2: "mode", 4: "frequency", 5: "vibrationIntensity", 6: "switch"}[sub]: p[7] == 1
                if sub == 6
                else p[7]
            }
    if category == 3 and sub == 1 and len(p) > 7:
        return {"whiteLed": p[7] == 1}
    if category == 4:
        if sub == 1 and len(p) > 9:
            return {"rgb": list(p[7:10])}
        if sub == 2 and len(p) > 8:
            return {"seconds": p[7] * 60 + p[8]}
        if sub in (3, 4) and len(p) > 7:
            return {"sensing" if sub == 3 else "rgbSwitch": p[7] == 1}
    if category == 5 and sub == 1 and len(p) >= 12:
        return RepeatAlarmReply(operation == 2, *p[6:12])
    if category == 9 and sub == 3 and len(p) > 7:
        return {"music_bluetooth": p[7] == 1}
    if category == 6 and sub in (1, 2) and len(p) > 7:
        return {"anti_snore" if sub == 1 else "get_off_bed": p[7] == 1}
    if category == 0xB and len(p) > 7:
        if sub == 2:
            return {"box_mode": "standard" if p[7] == 2 else "head_split"}
        if sub in (1, 4):
            return {"press_mode" if sub == 1 else "same_split_mode": p[7]}
    if category == 0xD:
        return _blanket(sub, p)
    return None


class Stream:
    """Extra frames use their total length; common frames end at the next 6E.

    Common fragmentation deliberately retains the artifact's limited behavior.
    Invalid lengths are dropped for progress instead of copying its stalled loop.
    """

    def __init__(self) -> None:
        self.buffer = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self.buffer.extend(data)
        if len(self.buffer) > 4096:
            self.buffer.clear()
            return []
        frames = []
        while len(self.buffer) >= 3:
            start = self.buffer.find(0x6E)
            if start < 0:
                self.buffer.clear()
                break
            del self.buffer[:start]
            if len(self.buffer) < 3:
                break
            if self.buffer[1] == 0x20:
                length = self.buffer[2]
                if length < 7:
                    del self.buffer[0]
                    continue
                if len(self.buffer) < length:
                    break
            else:
                length = self.buffer.find(0x6E, 1)
                if length < 0:
                    length = len(self.buffer)
            frames.append(bytes(self.buffer[:length]))
            del self.buffer[:length]
        return frames
