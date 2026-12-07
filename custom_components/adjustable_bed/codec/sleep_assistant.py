"""Sleep Assistant 2.5.5: binary AA controls and uppercase ASCII settings.

Linx's AA frame has an extra reserved byte and different preset handling;
Keeson's E5/P2 carriers also fail the frozen literals. Notifications remain
binary and complete per callback, without an invented checksum or assembler.
"""

from __future__ import annotations

import json
import struct
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
INSTRUCTIONS: Final = frozenset(
    {
        0,
        1,
        2,
        4,
        8,
        16,
        32,
        64,
        128,
        256,
        512,
        1024,
        2048,
        4096,
        8192,
        16384,
        32768,
        65536,
        131072,
        8388608,
        16777216,
        33554432,
        134217728,
        536870912,
        1073741824,
        -2147483648,
    }
)


def instruction(value: int) -> bytes:
    value = ((value + 2**31) % 2**32) - 2**31
    return aa_key(value if value in INSTRUCTIONS else 0)


def aa_key(value: int, *, side: int | None = None) -> bytes:
    """Encode an AA key with the optional checked side byte."""
    body = bytes((0xAA, 3, 0, 10 if side is None else 11, 0, 4, 1))
    body += (value & 0xFFFFFFFF).to_bytes(4, "little")
    if side is not None:
        body += bytes((side,))
    return body + bytes((~sum(body[5:]) & 255, 0xF3, 0x55))


def wellness_colour(progress: int) -> bytes:
    return bytes((0xAA, 10, 1, 0, 0, 0, 0, 210 - progress, 0, 0xBB, 0, 0, 0, 0x8F))


def wellness_identity(name: str) -> bytes:
    suffix = name[-8:]
    if len(suffix) != 8 or not suffix.isascii() or not suffix.isdecimal():
        raise ValueError("The selected BLE identity needs eight trailing decimal digits")
    total = sum(int(suffix[i : i + 2]) for i in range(0, 8, 2))
    return f"7D0E00{suffix}AB54{(117 - total) & 255:02X}".encode("ascii")


def wellness_timer(data: bytes, side: int) -> int | None:
    """Return the reported massage timer, or zero for the unset icon."""
    if len(data) != 22 or not data[0] or data[14] not in ((side,) if side else (0, 1, 2)):
        return None
    mode, active, timer = data[9:12]
    if not active or not (mode or timer):
        return 0
    return (timer + 1) * 10 if timer < 3 else None


def wellness_hardware_version(data: bytes) -> str | None:
    if len(data) == 8 and data[0] == 0x8E:
        return f"{data[5]:x}.{data[6]:02x}" if data[5] < 16 else ""
    return None


_ERGOGUEST_TIMER_MINUTES: Final = {0xFF: 0, 0x01: 10, 0x02: 20, 0x03: 30}


def ergoguest_remote_fields(data: bytes) -> tuple[int | None, bool | None]:
    """Decode the displayed timer duration and, on DD frames, the light state."""
    if len(data) not in (19, 22):
        return None, None
    light_offset = 14 if len(data) == 19 else 15
    # The app arithmetic-shifts a signed byte, so 0xC0 is off.
    light = 0x40 <= data[light_offset] <= 0x7F if data[0] == 0xDD else None
    return _ERGOGUEST_TIMER_MINUTES.get(data[light_offset + 1]), light


_ERGOGUEST_ANTI_SNORE_SENSITIVITY: Final = {0: "off", 1: "high", 2: "medium", 3: "low"}


def ergoguest_anti_snore_sensitivity(data: bytes) -> str | None:
    """Decode the My Bed anti-snore status response."""
    if len(data) != 18 or data[0] != 0x84:
        return None
    return _ERGOGUEST_ANTI_SNORE_SENSITIVITY.get(data[2])


def rgb(mode: int, value: int, red: int = 0, green: int = 0, blue: int = 0) -> bytes:
    body = b"\xaa\x01\x00\x10\x00\x0a\x01\x00\x00\x00\x00" + bytes(
        (mode & 255, value & 255, 0xBB, red & 255, green & 255, blue & 255)
    )
    body += bytes((~sum(body[5:17]) & 255,))
    return body + bytes((~sum(body[1:18]) & 255, 0x55))


def scaled_rgb(color: tuple[int, int, int], level: float) -> tuple[int, int, int]:
    """Java float32 multiplication, then truncation, of the inverted channels."""

    def channel(value: int) -> int:
        return int(
            struct.unpack(
                "f",
                struct.pack("f", (255 - value) * struct.unpack("f", struct.pack("f", level))[0]),
            )[0]
        )

    red, green, blue = color
    return channel(red), channel(green), channel(blue)


def rgb_channels(red: int, green: int, blue: int, level: float) -> bytes:
    return rgb(1, 1, *scaled_rgb((red, green, blue), level))


def light(value: int = 0, query: bool = True) -> bytes:
    body = bytes((0xAA, 1, 0, 9, int(query), 0x21, 0, 0, 2, 0, value & 255))
    return body + bytes((~sum(body[1:11]) & 255, 0x55))


def ascii_frame(body_hex: str) -> bytes:
    return (body_hex.upper() + f"{~sum(bytes.fromhex(body_hex)) & 255:02X}").encode("ascii")


def serial_identity(serial: str) -> bytes:
    if len(serial) != 8 or not serial.isascii() or not serial.isdecimal():
        raise ValueError("The selected BLE identity needs eight decimal digits")
    pairs = [int(serial[i : i + 2]) for i in range(0, 8, 2)]
    return (
        "7D0E00"
        + "".join(f"{v:02X}" for v in reversed(pairs))
        + "AB54"
        + f"{117 - sum(pairs) & 255:02X}"
    ).encode("ascii")


def clock(fields: list[int] | tuple[int, ...]) -> bytes:
    return ascii_frame("7308" + bytes(fields).hex())


def local_clock(now: datetime) -> bytes:
    return clock(
        (
            now.year // 100,
            now.year % 100,
            now.month,
            now.day,
            now.isoweekday() % 7,
            now.hour,
            now.minute,
            now.second,
        )
    )


def alarm(slot: int, hour: int, minute: int, position: str, week_mask: int, enabled: bool) -> bytes:
    pos = "10" if position == "0" else "80" if position == "2" else "03"
    return ascii_frame(
        f"7B07{slot:02d}{hour:02X}{minute:02X}00{pos}{week_mask:02X}{int(enabled):02X}"
    )


def clear_alarm(slot: int) -> bytes:
    return ascii_frame(f"7B07{slot:02d}" + "00" * 6)


ALARM_QUERY: Final = b"7102060680"
ANTI_SNORE_QUERY: Final = b"79031602016A"


def anti_snore(level: int, intensity: int, package: int, period: int, movement: int) -> bytes:
    mapped = 4 - level if level in (1, 2, 3) else 0
    parts = [0] * 14
    if mapped:
        for start, value in ((0, intensity), (3, package), (6, movement)):
            parts[start + 3 - mapped] = value
        parts[12] = period
    body = "7815" + ("0" + str(level))[:2] + bytes(parts).hex().upper()
    crc = 114 - level - intensity - package - period - movement if mapped else 114
    return (body + f"{crc & 255:02X}").encode("ascii")


def anti_hours(begin: int = 6, end: int = 21) -> bytes:
    b, e = (48 if v == -1 else v for v in (begin, end))
    crc = 31 if -1 in (begin, end) else 127 - begin - end
    return f"7A06{b:02X}0000{e:02X}0000{crc:02X}".encode("ascii")


def storage(enabled: int) -> bytes:
    return ascii_frame("600473653D" + ("00" if enabled == 0 else "01"))


def storage_query() -> bytes:
    return ascii_frame("610473653D3F")


def gain(side: str, value_hex: str) -> bytes:
    """The source overwrites both ports irrespective of side."""
    value = value_hex.upper()[:2]
    return ascii_frame("7504" + value + "00" + value + "00")


def out_of_bed(queue: str, king: str, *, opcode: int = 0x7D) -> bytes:
    return ascii_frame(f"{opcode:02X}13" + queue.upper() + king.upper())


def bed_calibration(lift_time: int, lift_speed: int, down_time: int, down_speed: int) -> bytes:
    body = (
        b"\xaa\x05\x01\x09\x00"
        + lift_time.to_bytes(2, "little")
        + bytes((lift_speed & 255,))
        + down_time.to_bytes(2, "little")
        + bytes((down_speed & 255,))
    )
    return body + bytes((~sum(body[1:11]) & 255, 0x55))


def private_notification(data: bytes) -> bool:
    """Mask live sleep samples, archived samples and sensor calibration snapshots."""
    return bool(data) and data[0] in (0x89, 0x8A, 0x8D)


def split_notifications(data: bytes) -> list[bytes]:
    if len(data) > 2 and data[:2] != b"\xdd\xee":
        return [data]
    frames: list[bytes] = []
    current = bytearray()
    active = False
    for i, value in enumerate(data):
        last = i == len(data) - 1
        following = value if last else data[i + 1]
        if value == 0xDD and not last and following == 0xEE and not active:
            current = bytearray((value,))
            active = True
        elif value == 0xEE and not last and following == 0xDD and active:
            current.extend((value, following))
            frames.append(bytes(current))
            active = False
        elif active:
            current.append(value)
    return frames or [data]


def signed(value: int) -> int:
    return value - 256 if value >= 128 else value


def remote_fields(data: str, hw218: bool = False) -> dict[str, object]:
    b = bytes.fromhex(data)
    n = len(b)
    if n < 4:
        return {}
    out: dict[str, object] = {}

    def timer(value: int) -> None:
        if value in (255, 1, 2, 3):
            out["timer"] = {255: -1, 1: 0, 2: 1, 3: 2}[value]

    if b[:4] == b"\xdd\xee\x09\xa1" and n > 6:
        out["palette"] = b[6]
    if n > 22:
        if b[2:4] == b"\x10\x9c" or b[13:15] == b"\x10\x9c":
            nibble = b[28] >> 4 if b[13:15] == b"\x10\x9c" and n > 30 else b[17] >> 4
            if nibble > 5:
                out["one_key"] = True
        if n > 44 and b[23:25] == b"\xdd\xee" and b[26] == 1:
            out["massage"] = True
            timer(b[39])
    if b[2:4] == b"\x04\x9d" and n > 32:
        out["massage"] = True
        timer(b[27])
    if b[:4] == b"\xdd\xee\x14\x94" and n > 19:
        out["brightness_logged"] = b[19]
        if hw218:
            out["light"] = signed(b[15]) >> 6 > 0
    if n == 19 and b[0] == 0xDD:
        out["light"] = signed(b[14]) >> 6 > 0
    elif n == 22 and b[0] == 0xDD:
        out["light"] = signed(b[15]) >> 6 > 0
    if n == 19:
        timer(b[15])
    if b[:2] == b"\xdd\xee" and b[3] == 1:
        if n in (22, 33):
            timer(b[16])
        if n == 32:
            timer(b[21])
            out["light"] = signed(b[19]) >> 6 > 0
        if hw218:
            out["massage"] = True
            if n in (19, 22):
                out["light"] = signed(b[14 if n == 19 else 15]) >> 6 > 0
    return out


def corrected_float(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        fixed = text.replace(",", ".")
        for char in "abcdef":
            fixed = fixed.replace(char, "0")
        try:
            number = float(fixed)
            return number + 1 if number < 1 else number
        except ValueError:
            return None


def version_fields(data: str, kind: int) -> str | None:
    b = bytes.fromhex(data)
    if kind not in (1, 2, 3):
        return "00"
    major, minor = {1: (3, 4), 2: (9, 10), 3: (7, 8)}[kind]
    if len(b) <= max(major, minor):
        return None
    number = corrected_float(
        str(signed(b[major])) + "." + format(signed(b[minor]) & 0xFFFFFFFF, "x").zfill(2)
    )
    return f"{number:.2f}" if number is not None else None


def dsp_fields(data: str) -> str | None:
    b = bytes.fromhex(data)
    if len(b) < 15:
        return None
    text = "".join(chr(signed(b[i]) & 0xFFFF) for i in range(3, 15) if b[i] != 46 or i == 4)
    number = corrected_float(text)
    return f"{number:.2f}" if number is not None else None


def raw_fields(data: str, bt: float = 3.0) -> dict[str, object]:
    b = bytes.fromhex(data)
    if not b:
        return {}
    if b[0] == 0x8D and len(b) == 22:
        return {
            "gain_queue": b[3],
            "gain_king": b[4],
            "queue": (b[5:9][::-1] + b[9:13][::-1]).hex(),
            "king": (b[13:17][::-1] + b[17:21][::-1]).hex(),
        }
    if b[0] == 0x90 and len(b) == 7:
        return {"storage": b[5] != 0}
    if b[0] == 0x8A and len(b) >= 16 and b[15] in (0, 1) and b[14] in (0, 1):
        out: dict[str, object] = {"side": "left" if b[15] == 1 else "right", "absent": b[14] == 1}
        if b[14] == 0:
            out.update(
                heart=signed(b[9]),
                breathing=signed(b[10 if bt < 3 else 11]),
                movement=signed(b[12 if bt < 3 else 13]),
            )
            out["increment_twitch"] = out["movement"] != 0
        else:
            out.update(heart="--", breathing="--", twitch_reset=0)
        return out
    return {}


def scalar_fields(data: str) -> dict[str, object]:
    b = bytes.fromhex(data)
    if not b:
        return {}
    if b[0] == 0x84 and len(b) == 18:
        level = b[2]
        pair = (b[5 + level], b[8 + level]) if level in (1, 2, 3) else (0, 0)
        return {
            "level": {1: "HIGH", 2: "MID", 3: "LOW"}.get(level, "OFF"),
            "trigger": [b[15], pair[0], pair[1], level],
        }
    if b[0] == 0x83 and len(b) == 10:
        if b[6] == 0:
            return {"time": "", "position": "", "state": "", "week": ""}
        week = (
            "Alarm"
            if b[7] == 0
            else ", ".join(
                name
                for bit, name in (
                    (1, "Mon"),
                    (2, "Tue"),
                    (3, "Wed"),
                    (4, "Thur"),
                    (5, "Fri"),
                    (6, "Sat"),
                    (0, "Sun"),
                )
                if b[7] & (1 << bit)
            )
        )
        return {
            "time": f"{b[3]:02d}:{b[4]:02d}",
            "position": "Zero G" if b[6] == 16 else "Massage",
            "state": "open" if b[8] == 1 else "close",
            "week": week,
        }
    return {}


def ergosportive_yoga(mode: int, value: int) -> bytes:
    """A100 Hardware221 yoga frame: signed sums, terminator assigned after both checksums."""
    frame = bytearray.fromhex("aa07000c000405010000000000000000")
    frame[8], frame[9] = value, mode
    frame[13] = (448 - sum(signed(byte) for byte in frame)) & 255
    frame[14] = (425 - sum(signed(byte) for byte in frame)) & 255
    frame[15] = 0x55
    return bytes(frame)


def ergosportive_secondary_release() -> bytes:
    """A100 Hardware221: the zero yoga frame after a release."""
    return ergosportive_yoga(0, 0)


def ergosportive_one_key(*, sleep: bool) -> bytes:
    """A100 one-key Sleep or Recovery, as ASCII hex."""
    return ascii_frame("64050000400001" if sleep else "64050000004001")


def ergosportive_soundwave_massage(level: int, program: int) -> bytes:
    """A100 SoundWave massage, as ASCII hex: one level for all four zones, then the program."""
    return ascii_frame(f"650A{f'{level:02X}' * 4}0000EE{program:02X}0000")


def ergosportive_massage_timer(minutes: int) -> bytes:
    """A100 massage timer, as ASCII hex between ``AA`` and ``55``: seconds, low byte first."""
    seconds = (minutes * 60).to_bytes(2, "little").hex()
    return b"AA" + ascii_frame(f"07000F000A00000000000010{seconds}0000") + b"55"


@dataclass(slots=True)
class ErgoSportiveSensor:
    """Accumulate the app's live readings for one configured sleeper.

    Refuse truncated data safely. The app has no checksum/length gate here;
    presence values other than 0/1 retain prior readings, including signed rates.
    """
    heart: int | None = None
    respiration: int | None = None
    presence: bool | None = None
    twitch: int = 0

    def feed(self, data: bytes, *, new_dsp: bool = False, single: bool = True) -> bool:
        if len(data) < 15 or data[0] != 0x8A:
            return False
        present = data[1] == 0x0E if new_dsp and single else data[14] == 0
        if present:
            self.heart, self.respiration = signed(data[9]), signed(data[11 if new_dsp else 10])
            self.presence = True
            self.twitch += bool(data[13 if new_dsp else 12])
            return True
        if data[14] == 1:
            self.heart = self.respiration = None
            self.presence, self.twitch = False, 0
            return True
        return False


@dataclass(frozen=True, slots=True)
class ErgoSportiveFeedback:
    lamp: bool | None = None
    timer_minutes: int | None = None
    brightness: int | None = None


def ergosportive_feedback(data: bytes, *, hardware_218: bool) -> ErgoSportiveFeedback:
    """Decode only the remote's exact status branches and readable fields."""
    if len(data) >= 20 and data[:4] == b"\xdd\xee\x14\x94":
        return ErgoSportiveFeedback(
            lamp=data[15] >> 6 == 1 if hardware_218 else None,
            brightness=data[19],
        )
    if data[:2] == b"\xdd\xee" and len(data) in (19, 22, 32) and data[3] == 1:
        light, timer = {19: (14, 15), 22: (15, 16), 32: (19, 21)}[len(data)]
        return ErgoSportiveFeedback(
            lamp=data[light] >> 6 == 1,
            timer_minutes={255: 0, 1: 10, 2: 20, 3: 30}.get(data[timer]),
        )
    return ErgoSportiveFeedback()


def ergosportive_control_box(data: bytes) -> tuple[str | None, int | None] | None:
    """The control box report's name and version; the app applies each one it carries."""
    if len(data) <= 36 or data[:2] != b"\xdd\xee" or data[3] != 0xB0:
        return None
    try:
        decoded = json.loads(data[4:-3])
    except (ValueError, UnicodeError):
        return None
    if not isinstance(decoded, dict) or not isinstance(payload := decoded.get("data"), dict):
        return None
    name, version = payload.get("BTname"), payload.get("fws")
    name = name if isinstance(name, str) else None
    version = version if type(version) is int and version >= 0 else None
    return None if name is None and version is None else (name, version)


# Softide 1.2.4's auxiliary records are frozen literals, not an inferred
# parameter/checksum family. The AA carrier above reproduces all its key frames.
SOFTIDE_LITERALS: Final = {
    "query": bytes.fromhex("AA100009000303020708E8E755"),
    "relaxation": bytes.fromhex("AA0B001000100A040404040000EE0A0000DDE555"),
    "lumbar_relaxation": bytes.fromhex("AA0B001000100A030303030000EE0E0000DDE555"),
    "sleep_relaxation": bytes.fromhex("AA0B001000100A020202020000EE090000E6E555"),
    "prepare_program": bytes.fromhex("AA07000C00040501B00400000045E955"),
    "disable_uploads": bytes.fromhex("AA100009000303000000F9E755"),
    "prepare_frequency": bytes.fromhex("AA0B001000100A000000000000EE040000F3E555"),
}


type SoftideHeatZone = Literal["waist", "foot"]


def softide_heat_set(
    zone: SoftideHeatZone, enabled: bool, temperature: int, hours: int, minutes: int, flag: int,
) -> bytes:
    """Encode one Softide 3.3.5 heating setting, including the app's checksum."""
    mode = 4 if enabled else 0xFF
    index = int(zone == "foot")
    body = (
        bytes((0, mode, 0, temperature, 0, hours, minutes, 0, 0, flag, 0))
        if zone == "waist"
        else bytes((1, 0, mode, 0, temperature, 0, 0, hours, minutes, flag, 0))
    )
    checksum = 0xFF - 0x10 - 1 - 0xCC - index - mode - temperature - hours - minutes - flag
    return bytes.fromhex("AA0700170008100100000000CC") + body + bytes((checksum & 255, 0xDA, 0x55))


@dataclass(frozen=True, slots=True)
class SoftideHeatStatus:
    zone: SoftideHeatZone
    enabled: bool
    temperature: float | None
    remaining_minutes: int


def softide_heat_status(data: bytes) -> SoftideHeatStatus | None:
    """Read the one zone selected by a standard-route CD report."""
    if len(data) < 18 or data[:2] != b"\x12\x9d" or data[8] != 0xCD or data[9] not in (0, 1):
        return None
    index = data[9]
    offset = 14 + index * 2
    enabled = 1 <= data[10 + index] <= 4
    return SoftideHeatStatus(
        "waist" if index == 0 else "foot",
        enabled,
        float(min(data[12 + index], 45)) if enabled else None,
        int.from_bytes(data[offset : offset + 2], "big") // 60 if enabled else 0,
    )


def softide_335_massage_minutes(data: bytes, *, json_route: bool) -> int | None:
    """Return the minutes displayed by the Softide 3.3.5 remote."""
    if json_route:
        try:
            record = json.loads(data)
        except (ValueError, UnicodeError):
            return None
        fields = record.get("data") if isinstance(record, dict) else None
        if not isinstance(fields, dict):
            return None
        kind, enabled, counter = (fields.get(key) for key in ("Ftype", "FuncF", "Tim"))
        if type(kind) is not int or kind != 0 or type(enabled) is not int:
            return None
        if enabled != 1:
            return 0
        return counter // 6000 + 1 if type(counter) is int and 0 <= counter < 2**31 else None
    mode_offset = {b"\x0c\x9c": 12, b"\x10\x9c": 16}.get(data[:2])
    if mode_offset is None or len(data) <= mode_offset:
        return None
    if data[mode_offset] == 0xFF:
        return 0
    counter = int.from_bytes(data[6:10], "little")
    return (counter + 5999) // 6000 if counter < 2**31 else None


@dataclass(frozen=True, slots=True)
class SoftideData:
    bm: int = 0
    br: int = 0
    hr: int = 0
    lb: int = 0
    si: int = 0
    sn: int = 0

    @property
    def rates(self) -> tuple[int, int]:
        return (self.hr, self.br) if self.lb == 0 else (0, 0)


@dataclass(frozen=True, slots=True)
class SoftideFunction:
    Ftype: int = 0
    FuncF: int = 0
    Tim: int = 0
    Tmasg: int = 0
    fmasg: int = 0
    hmasg: int = 0

    @property
    def timer_minutes(self) -> int | None:
        if self.Ftype != 0:
            return None
        # Java integer division truncates toward zero, including negative input.
        return (abs(self.Tim) // 6000 * (-1 if self.Tim < 0 else 1) + 1
                if self.FuncF == 1 else 0)


@dataclass(frozen=True, slots=True)
class SoftideNotification:
    device: str | None
    timestamp: str | None
    data: SoftideData | SoftideFunction


def softide_notification(packet: bytes) -> SoftideNotification | None:
    """Whole-callback Gson records, exact field case and signed-byte-to-char.

    Null/truncated/malformed records are ignored safely. There is no stream
    assembler, checksum, response opcode or command acknowledgement.
    """
    try:
        obj = json.loads("".join(chr(b if b < 128 else b + 0xFF00) for b in packet))
        if not isinstance(obj, dict) or not isinstance(obj.get("data"), dict):
            return None
        code = obj.get("code", 0)
        cls = SoftideData if code == 1 else SoftideFunction if code == 3 else None
        if cls is None:
            return None
        fields = {}
        for key in cls.__dataclass_fields__:
            value = obj["data"].get(key, 0)
            if value is None:
                value = 0
            if type(value) is not int or not -(2**31) <= value < 2**31:
                return None
            fields[key] = value
        return SoftideNotification(
            obj.get("dvid") if isinstance(obj.get("dvid"), str) else None,
            obj.get("ts") if isinstance(obj.get("ts"), str) else None,
            cls(**fields),
        )
    except (ValueError, UnicodeError):
        return None
