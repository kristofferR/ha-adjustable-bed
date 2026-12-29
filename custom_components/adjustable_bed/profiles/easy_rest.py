"""Easy Rest 1.1.1 receiver selection and controls."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import TYPE_CHECKING, Final, NotRequired, TypedDict

from bluetooth_data_tools import parse_advertisement_data

from ..codec import okin_5a, okin_cb37
from ..codec import okin_nframe as codec

if TYPE_CHECKING:
    from datetime import datetime

    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

    from ..alarm import AlarmRequest

TICK_MS: Final = 100
# A bounded Home Assistant tap spans more than one sender tick.
TAP_MS: Final = 200
PRESET_HOLD_MS: Final = 6000
PRESET_ATTEMPTS: Final = 55
STOP: Final = 0
FLAT: Final = 0x08000000
STATUS_QUERIES: Final = (codec.request(0xB0), codec.request(0xC0))
MOVEMENT: Final = MappingProxyType({
    "head_up": 0x01,
    "head_down": 0x02,
    "foot_up": 0x04,
    "foot_down": 0x08,
    "head_foot_up": 0x05,
    "head_foot_down": 0x0A,
    "lumbar_up": 0x40,
    "lumbar_down": 0x80,
})
PRESETS: Final = MappingProxyType({
    "zero_g": 0x1000, "reading": 0x2000, "tv": 0x4000, "anti_snore": 0x8000,
    "memory_1": 0x10000,
})
PRESET_SAVE_LABELS: Final = {
    "zero_g": "Save zero gravity", "reading": "Save reading position",
    "tv": "Save TV position", "anti_snore": "Save anti-snore",
}
LIGHT_TOGGLE: Final = 0x20000
MASSAGE_KEYS: Final = MappingProxyType({
    "timer": 0x200, "head": 0x800, "foot": 0x400, "mode": 0x10000000,
})
WAKE_ACTIONS: Final = MappingProxyType({"zero_g": 1, "memory_1": 5, "massage": 8})
_PREFIX: Final = "smartbed"
_CB37_PREFIXES: Final = ("7", "94", "a2", "e4", *(group + digit for group in "bcd" for digit in "1246"))
_CB37_EXCEPTIONS: Final = ("7404", "7405")
_DOT_SELECTORS: Final = (b"DOT\x00\x00", b"DOT\x00\x01", b"DOT\x00\x02", b"DOT\x00\x04", b"DOT\x00\x31")


class Receiver(StrEnum):
    DOT = "cb24_dot"
    CB254202 = "cb254202"
    CB25_STAR = "cb25_star"
    F23 = "f23_star"
    J47 = "j47"
    KNEADING = "cb2554_kneading"
    CB37 = "cb37_common"
    ELEVATE = "star_elevate"

    @property
    def cb25(self) -> bool:
        return self not in {Receiver.DOT, Receiver.CB37, Receiver.ELEVATE}

    @property
    def normal_alarm(self) -> bool:
        return self in {Receiver.DOT, Receiver.CB254202, Receiver.CB25_STAR, Receiver.CB37}

    @property
    def basic_massage(self) -> bool:
        return self == Receiver.DOT or self.cb25


STAR_PREFIX: Final = "STAR25"
ELEVATE_PREFIX: Final = "ELEVATE"
# The specific creators precede the catch-all STAR25 identifier.
STAR_RECEIVERS: Final = (
    (("STAR254257",), Receiver.J47),
    (("STAR254205", "STAR255401", "STAR254203"), Receiver.F23),
    (("STAR254202", "STAR254201"), Receiver.CB254202),
    (("STAR255402", "STAR255403"), Receiver.KNEADING),
    ((STAR_PREFIX,), Receiver.CB25_STAR),
    ((ELEVATE_PREFIX,), Receiver.ELEVATE),
)
STAR_MOVEMENT: Final = dict(zip(MOVEMENT, (0, 1, 2, 3, 12, 13, 8, 9), strict=True))
ELEVATE_MOVEMENT: Final = dict(zip(tuple(MOVEMENT)[:6], range(0x40, 0x46), strict=True))


def _is_cb37(suffix: str) -> bool:
    """The bedding classifier checks CB37 before considering CB24 Dot."""
    return suffix.startswith(_CB37_PREFIXES) and not suffix.startswith(_CB37_EXCEPTIONS)


def smartbed_name_needs_complete_field(name: str) -> bool:
    """Tell whether extending a SMARTBED name could switch the CB37 branch."""
    name = name.lower()
    if not name.startswith(_PREFIX):
        return False
    suffix = name[len(_PREFIX):]
    return any(boundary != suffix and boundary.startswith(suffix) for boundary in (*_CB37_PREFIXES, *_CB37_EXCEPTIONS))


def is_p1(local_name: str | None, manufacturer_data: Mapping[int, bytes]) -> bool:
    """Classify a packet's local name and manufacturer values as CB24 Dot."""
    if not local_name:
        return False
    name = local_name.lower()
    if not name.startswith(_PREFIX):
        return False
    suffix = name[len(_PREFIX):]
    if _is_cb37(suffix):
        return False
    # Each recognized manufacturer selector chooses the same controller.
    return any(
        selector in value
        for value in manufacturer_data.values()
        for selector in _DOT_SELECTORS
    ) or suffix[:1] in {"0", "1", "2", "4", "5", "8"}


def identify(local_name: str, manufacturer_data: Mapping[int, bytes]) -> Receiver | None:
    """Identify the receiver from the app's ordered bedding branches."""
    name = local_name.upper()
    for prefixes, receiver in STAR_RECEIVERS:
        if name.startswith(prefixes):
            return receiver
    if name.startswith("SMARTBED") and _is_cb37(name[len(_PREFIX):].lower()):
        return Receiver.CB37
    return Receiver.DOT if is_p1(local_name, manufacturer_data) else None


def advertised_receiver(info: BluetoothServiceInfoBleak) -> Receiver | None:
    """Classify the local name and manufacturer data from the same packet."""
    raw = getattr(info, "raw", None)
    if not isinstance(raw, bytes):
        return None
    packet = parse_advertisement_data((raw,))
    return identify(packet.local_name or "", packet.manufacturer_data)


def movement_frame(receiver: Receiver, star: bool, control: str) -> bytes:
    if receiver == Receiver.ELEVATE:
        return okin_5a.command(ELEVATE_MOVEMENT[control])
    if receiver == Receiver.CB37:
        # The app selects the highest set part bit. Combined selects Foot.
        if control.startswith("head_foot"):
            control = control.removeprefix("head_")
        return okin_cb37.motion(MOVEMENT[control])
    return okin_5a.command(STAR_MOVEMENT[control]) if star else codec.frame40(MOVEMENT[control])


def flat_frame(receiver: Receiver, star: bool) -> bytes:
    if receiver == Receiver.CB37:
        return okin_cb37.FLAT
    if receiver == Receiver.ELEVATE:
        return okin_5a.command(0x46)
    return okin_5a.command(0x10) if star else codec.frame40(FLAT)


def stop_frame(receiver: Receiver, star: bool) -> bytes:
    if receiver == Receiver.CB37:
        return okin_cb37.STOP
    return okin_5a.STOP if star or receiver == Receiver.ELEVATE else codec.frame40(STOP)


def massage_query(star: bool) -> bytes:
    return okin_5a.request(0xB0) if star else STATUS_QUERIES[0]


def alarm_query(receiver: Receiver, star: bool) -> bytes:
    if receiver == Receiver.CB37:
        return okin_cb37.QUERY_ALARM
    return okin_5a.request(0xC0) if star else STATUS_QUERIES[1]


def cb25_massage_frames(star: bool, control: str, on: bool, seconds: int) -> tuple[bytes, ...]:
    if control == "timer" and star:
        if not on:
            return ()
        bucket = timer_bucket(seconds)
        if bucket:
            return (okin_5a.extended(7, (2, 3, 1)[bucket - 1]),)
        return (okin_5a.command(0x6F),) * 2
    if star:
        return (okin_5a.command({"head": 0x66, "foot": 0x68, "mode": 0x58}[control]),)
    if control in {"head", "foot"}:
        # The app uses a Star carrier with the unmodified intensity word.
        return (okin_5a.normal(MASSAGE_KEYS[control]),)
    return (codec.frame40(MASSAGE_KEYS[control]),)


def timer_bucket(seconds: int) -> int:
    return (seconds + 599) // 600 if 0 < seconds <= 1800 else 0


def clock_frame(
    now: datetime, receiver: Receiver = Receiver.DOT, *, star: bool = False, version: int = 0,
) -> bytes:
    """Encode the local calendar using the selected receiver's field order."""
    fields = (
        (now.year - (4000 if receiver.cb25 else 2000)) & 0xFF,
        now.month, now.day, now.isoweekday(), now.hour, now.minute, now.second,
    )
    if receiver == Receiver.CB37:
        offset = now.utcoffset()
        return okin_cb37.clock(fields, int(offset.total_seconds() / 3600) if offset else 0)
    if receiver.cb25:
        if star or not receiver.normal_alarm or advanced_cb254202(receiver, version):
            return okin_5a.clock(fields)
        return okin_5a.cb25_clock(fields)
    year, month, day, weekday, hour, minute, second = fields
    return codec.clock((year, month, day, weekday % 7, hour, minute, second))


def advanced_cb254202(receiver: Receiver, version: int) -> bool:
    return receiver == Receiver.CB254202 and 150 <= version <= 199


class AlarmStatus(TypedDict):
    repeat_mask: int
    wake_code: NotRequired[int]
    hour: int
    minute: int
    second: NotRequired[int]
    enabled: bool


class MassageStatus(TypedDict):
    timer_index: int
    working: bool
    mode: int
    head_intensity: int
    foot_intensity: int


class BedStatus(TypedDict, total=False):
    alarm: AlarmStatus
    massage: MassageStatus
    under_bed_light_on: bool
    massage_seconds: int
    motor_progress: tuple[int, ...]
    rgb_light: dict[str, object]
    sonic_massage: dict[str, object]
    alarm_slots: dict[int, AlarmStatus]
    advanced_alarms: tuple[dict[str, object], ...]
    box_model_code: int
    kneading: dict[str, object]
    software_version: str
    configuration_pages: dict[int, dict[str, int | str]]
    memory_confirmed_code: int
    massage_on: bool


def alarm_frame(
    alarm: AlarmRequest, reported: AlarmStatus | None, receiver: Receiver = Receiver.DOT,
) -> bytes:
    """Enable the daily schedule or disable it while retaining known fields."""
    if receiver == Receiver.CB37:
        if not alarm.enabled:
            return okin_cb37.alarm((0, 0, 9), False, 0, 0)
        return okin_cb37.alarm(
            (0, 0xFF, WAKE_ACTIONS.get(alarm.wake_action, 9)), True, alarm.hour, alarm.minute,
        )
    trailer = 0xA5 if receiver.cb25 else 0
    if alarm.enabled:
        return codec.alarm((0xFF, WAKE_ACTIONS[alarm.wake_action], alarm.hour, alarm.minute, 0, 1, trailer))
    if reported is None:
        return codec.alarm((0, 0, 0, 0, 0, 0, trailer))
    return codec.alarm((
        reported["repeat_mask"], reported.get("wake_code", 0),
        reported["hour"], reported["minute"], 0, 0, trailer,
    ))


def status_fields(data: bytes) -> BedStatus:
    """Decode a complete CB24 Dot notification."""
    if len(data) >= 17 and data.startswith(b"\xa5\x0c"):
        return {"alarm": {
            "repeat_mask": data[4], "wake_code": data[5], "hour": data[6],
            "minute": data[7], "second": data[8], "enabled": data[9] > 0,
        }}
    if len(data) < 16 or data[:2] not in (b"\xa5\xb0", b"\xa5\x0b"):
        return {}
    status: BedStatus = {"under_bed_light_on": bool(data[13] & 1)}
    if data[1] == 0x0B:
        timer = int.from_bytes(data[4:6], "big")
        bucket = timer_bucket(timer)
        status["massage"] = {
            "timer_index": bucket, "working": timer > 0, "mode": data[6],
            "head_intensity": (data[7] + 1) // 2, "foot_intensity": (data[8] + 1) // 2,
        }
    return status
