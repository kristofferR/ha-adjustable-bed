"""BANVILLE's Nordic UART messages and complete-record decoders."""

from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal, NamedTuple

from . import okin_nframe, smart_sleep

Driver = Literal["p1", "p2"]
MassageAction = Literal["timer", "pattern", "foot", "head"]

# The two combined-tilt words are dedicated keys. Motor 5 has its own literal
# mask in this app, unlike similarly named axes in other Okin apps.
P1_MOTOR_KEYS: Final = (
    0, 1, 2, 4, 8, 5, 10, 16, 32, 64, 128, 0x50, 0xA0, 0x40000000, 0x80000000,
)
P2_MOTOR_KEYS: Final = (*P1_MOTOR_KEYS[:-2], 0x100, 0x200)
PRESETS: Final = ("flat", "zero_g", "tv", "anti_snore", "memory_1", "memory_2")
WAKE_ACTIONS: Final = {"memory_1": 5, "memory_2": 6, "massage": 8}
MASSAGE_KEYS: Final[dict[MassageAction, int]] = {
    "timer": 0x200, "pattern": 0x10000000, "foot": 0x400, "head": 0x800,
}
CHECK_LIGHT: Final = bytes.fromhex("2a0000048100")
LIGHT_NORMAL: Final = 0
LIGHT_RGB: Final = 2


def movement(driver: Driver, index: int) -> bytes:
    if driver == "p1":
        return okin_nframe.frame40(P1_MOTOR_KEYS[index])
    return b"\xaa\x00\x00\x01\x01\x04" + P2_MOTOR_KEYS[index].to_bytes(4, "little")


def preset(driver: Driver, name: str, *, save: bool = False) -> bytes:
    if name not in PRESETS:
        raise ValueError("Choose a Banville preset")
    return smart_sleep.preset(driver, name, save=save)


def check_state(driver: Driver) -> bytes:
    return okin_nframe.request(0xB0) if driver == "p1" else bytes.fromhex("2a0000078100")


def check_massage(driver: Driver) -> bytes:
    return smart_sleep.query(driver, "massage")


def check_alarm(driver: Driver) -> bytes:
    return smart_sleep.query(driver, "alarm")


def check_mfp(index: int = 1) -> bytes:
    return bytes((0x2A, 0, 0, 5, 0x81, 9, index, 0xFF, 0xFF, 0, 0, 0x22, 0x25, 0x12, 0x4B))


def clock(driver: Driver, now: datetime) -> bytes:
    if driver == "p1":
        return smart_sleep.clock(driver, now)
    offset = now.utcoffset()
    hours = 0 if offset is None else int(offset.total_seconds() / 3600)
    return bytes((
        0xAA, 0, 0, 3, 1, 8, now.year - 2000, now.month, now.day,
        now.isoweekday(), now.hour, now.minute, now.second, hours & 0xFF,
    ))


def alarm(
    driver: Driver, *, enabled: bool, wake: str = "memory_1",
    hour: int = 0, minute: int = 0, soft: bool = False,
) -> bytes:
    if driver == "p1":
        return smart_sleep.alarm(
            driver, enabled=enabled, week=0xFF, action=WAKE_ACTIONS[wake],
            hour=hour, minute=minute, flexible=enabled and soft,
        )
    if not enabled:
        return bytes.fromhex("aa00000302080100000000000000")
    return bytes((
        0xAA, 0, 0, 3, 2, 8, 1, 0xFF, WAKE_ACTIONS[wake], 1, hour, minute, 0, int(soft),
    ))


def massage(driver: Driver, action: MassageAction, cached: int = 0) -> bytes:
    if driver == "p1":
        return okin_nframe.frame40(MASSAGE_KEYS[action])
    value = cached + 1
    if action == "timer" and value > 3:
        value = 0x41
    elif value > 4:
        value = int(action == "pattern")
    return bytes((0xAA, 0, 0, 2, 1, 1, value))


class LightReport(NamedTuple):
    mode: int
    on: bool
    parameters: tuple[int, int, int, int]


def light(driver: Driver, report: LightReport | None = None) -> bytes:
    if driver == "p1":
        return okin_nframe.frame40(0x20000)
    if report is None or report.mode not in (LIGHT_NORMAL, LIGHT_RGB):
        raise ValueError("The light mode and settings are required")
    return bytes((0xAA, 0, 0, 4, 1, 6, report.mode, int(not report.on), *report.parameters))


def parse_light(data: bytes, previous_mode: int = LIGHT_NORMAL) -> LightReport | None:
    if len(data) < 12 or not data.startswith(b"\x2a\x00\x00\x04\x81\x06"):
        return None
    mode, on, first, second, third, fourth = data[6:12]
    return LightReport(
        mode if mode in (LIGHT_NORMAL, LIGHT_RGB) else previous_mode,
        bool(on), (first, second, third, fourth),
    )


class MfpReport(NamedTuple):
    retry_index: int | None
    light_mode: int | None


def parse_mfp(data: bytes) -> MfpReport | None:
    if len(data) < 13 or not data.startswith(b"\x2a\x00\x00\x05\x81\x0e"):
        return None
    index, mask = data[6:8]
    retry = mask if index & mask != mask else None
    local_index = mask if retry is None else retry + 1
    mode = data[12] if local_index == 1 else 0
    return MfpReport(retry, (LIGHT_NORMAL if mode == 1 else LIGHT_RGB) if mode else None)


class MassageReport(NamedTuple):
    timer: int
    pattern: int
    foot: int
    head: int
    active: bool

    @property
    def timer_minutes(self) -> int | None:
        """The app highlights one of three ten-minute timer settings."""
        return self.timer * 10 if self.timer in range(4) else None


def _p1_timer(data: bytes) -> int:
    raw = int.from_bytes(data[4:6], "little")
    return raw // 600 + 1 if raw else 0


def _p1_intensity(value: int) -> int:
    steps, remainder = divmod(value, 3)
    return steps + remainder + int(value > 1)


def parse_massage_p1(data: bytes) -> MassageReport | None:
    if len(data) < 9 or not data.startswith(b"\xa5\x0b"):
        return None
    timer = _p1_timer(data)
    return MassageReport(
        timer, data[6] if timer else 0,
        _p1_intensity(data[8]), _p1_intensity(data[7] & 0xF), bool(timer),
    )


def parse_massage_p2(data: bytes) -> MassageReport | None:
    if (
        len(data) < 13 or not data.startswith(b"\x2a\x00\x00\x02\x81")
        or data[6] != 3
    ):
        return None
    head = data[7] & 0xF
    foot = data[10] & 0xF
    head_timer = int.from_bytes(data[8:10], "little")
    foot_timer = int.from_bytes(data[11:13], "little")
    timer = max(head_timer, foot_timer)
    if timer <= 1 or not (head or foot):
        return MassageReport(0, 0, 0, 0, False)
    return MassageReport(
        (timer - 1) // 600 + 1, max(data[7] >> 4, data[10] >> 4),
        foot // 3 + 1 if foot else 0, head // 3 + 1 if head else 0, True,
    )


@dataclass(frozen=True, slots=True)
class AlarmReport:
    hour: int
    minute: int
    week: int
    wake: int
    enabled: int
    soft: int

    @property
    def is_enabled(self) -> bool:
        return self.enabled == 1


def parse_alarm(driver: Driver, data: bytes, now: datetime) -> AlarmReport | None:
    if driver == "p1":
        if len(data) < 11 or not data.startswith(b"\xa5\x0c"):
            return None
        week, hour, minute, wake = data[4:8]
        enabled, soft = data[9:11]
        if not enabled or enabled == 1 and not any(data[4:8]):
            return AlarmReport(now.hour, now.minute, 0, 0, 0, 0)
    else:
        if len(data) < 13 or not data.startswith(b"\x2a\x00\x00\x03\x81") or data[6] != 1:
            return None
        week, wake = data[7:9]
        hour, minute, enabled, soft = data[9:13]
    return AlarmReport(hour, minute, week if week >= 0x80 else 0, wake, enabled, soft)


def state_observers(driver: Driver, data: bytes) -> dict[str, int]:
    if driver == "p1" and len(data) >= 9 and data.startswith(b"\xa5\x0b"):
        pair = int.from_bytes(data[4:6], "little")
        fields = {
            "raw_pair_4_5": pair, "massage_timer_index": _p1_timer(data),
        }
        if len(data) >= 19:
            fields.update(
                status_14=data[14], status_15=data[15], mapped_16={3: 2, 6: 3}.get(data[16], 1),
            )
        return fields
    if driver == "p2" and len(data) >= 12 and data.startswith(b"\x2a\x00\x00\x07\x81\x09"):
        return {"status_6": data[6], "status_8": data[8], "status_11": data[11]}
    return {}
