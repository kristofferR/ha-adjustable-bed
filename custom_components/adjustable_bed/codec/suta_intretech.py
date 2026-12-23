"""Wire codec for SUTA (Intretech) framed (`0xAF`/`0xBF`) and legacy 5-byte protocols.

Derived from `com.intretech.app.suta` 1.0.3 (versionCode 3):
- Framed protocol (MAC uppercase starts with ``A4:0D:BC``): ``MyBleUtil.makePackage`` /
  ``MyBleUtil.getCheckSum``, ``BLEControler.parseData``, ``BedPositionManage.analyzeBedPosition``.
- Legacy raw 5-byte protocol (all other MACs): ``RemoteOldFragment`` + ``OldSutaKeyValue``.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Final

SERVICE_UUID: Final = "0000ff00-0000-1000-8000-00805f9b34fb"
WRITE_CHAR_UUID: Final = "0000fff1-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR_UUID: Final = "0000fff2-0000-1000-8000-00805f9b34fb"

INTRETECH_MAC_PREFIX: Final = "A4:0D:BC"
MTU_CHUNK_SIZE: Final = 20

# Intretech framed envelope constants (SutaKeyValue.java)
TX_HEAD: Final = 0xAF
RX_HEAD: Final = 0xBF

CMD_APP: Final = 0x22  # 34: KEY_COMMAND_FROM_APP
CMD_MODIFY: Final = 0x44  # 68: KEY_COMMAND_MODIFY_PARAMETER
CMD_RESET_ACK: Final = 0x66  # 102: KEY_COMMAND_RESET_ACK

BED_LEFT: Final = 0x21  # 33: KEY_ACTION_LEFT_BED
BED_RIGHT: Final = 0x22  # 34: KEY_ACTION_RIGHT_BED
BED_BOTH: Final = 0x23  # 35: KEY_ACTION_BOTH_BED

SIDE_TO_INTRETECH_BED: Final[dict[str, int]] = {
    "left": BED_LEFT,
    "right": BED_RIGHT,
    "both": BED_BOTH,
}
INTRETECH_BED_TO_SIDE: Final[dict[int, str]] = {
    BED_LEFT: "left",
    BED_RIGHT: "right",
    BED_BOTH: "both",
}

# Intretech app command keys (cmdType = 0x22, payload = [key, 0x02, bed, isAction])
KEY_HEAD_UP: Final = 0x01
KEY_HEAD_DOWN: Final = 0x02
KEY_FOOT_UP: Final = 0x03
KEY_FOOT_DOWN: Final = 0x04
KEY_WAIST_UP: Final = 0x05
KEY_WAIST_DOWN: Final = 0x06
KEY_BACK_UP: Final = 0x07
KEY_BACK_DOWN: Final = 0x08
KEY_HEAD_SHAKE: Final = 0x09
KEY_FOOT_SHAKE: Final = 0x0A
KEY_MASSAGE: Final = 0x0B
KEY_ZEROG: Final = 0x0C
KEY_FLAT: Final = 0x0D
KEY_M1: Final = 0x0E
KEY_M2: Final = 0x0F
KEY_SAVE_M1: Final = 0x10
KEY_SAVE_M2: Final = 0x11
KEY_TIMER: Final = 0x12
KEY_LIGHT: Final = 0x13
KEY_MEMORY: Final = 0x14
KEY_SAVE_ZEROG: Final = 0x15
KEY_SAVE_MEMORY: Final = 0x1A
KEY_HEAD_SHAKE_SWITCH: Final = 0x20
KEY_FOOT_SHAKE_SWITCH: Final = 0x21
KEY_INTENSITY_LOW: Final = 0x22
KEY_INTENSITY_MEDIUM: Final = 0x23
KEY_INTENSITY_HIGH: Final = 0x24

# Intretech query / config subcommands (cmdType = 0x22)
SUBCMD_SYNC_TIME: Final = 0x50
SUBCMD_SET_ALARM: Final = 0x51
SUBCMD_GET_BED_COUNT: Final = 0x52
SUBCMD_GET_BED_POSITION: Final = 0x53
SUBCMD_GET_BED_STATUS: Final = 0x55
SUBCMD_GET_BED_VERSION: Final = 0x58
SUBCMD_GET_SENSOR_STATUS: Final = 0x71
SUBCMD_SET_SENSOR_STATUS: Final = 0x72

# Intretech parameter subcommands (cmdType = 0x44 / 0x66)
SUBCMD_MODIFY_PIN: Final = 0x30
SUBCMD_MODIFY_NAME: Final = 0x31
SUBCMD_TEST_PIN: Final = 0x32
SUBCMD_RESET_BLE: Final = 0x44

# Intretech RX types (bArr[2] in 0xBF frames)
RX_TIMER: Final = 0x02
RX_MODIFY_PIN: Final = 0x30
RX_RENAME: Final = 0x31
RX_TEST_PIN: Final = 0x32
RX_ALARM_DATA: Final = 0x51
RX_ALARM_ACK: Final = 0x52
RX_BED_COUNT: Final = 0x53
RX_BED_POSITION: Final = 0x54
RX_BED_STATUS: Final = 0x55
RX_BED_VERSION: Final = 0x56
RX_SENSOR_STATUS: Final = 0x57

# Alarm constants (DeviceClockManage.java / TimingBean.java)
ALARM_POS_ZEROG: Final = 0
ALARM_POS_FLAT: Final = 1
ALARM_POS_M1: Final = 2
ALARM_POS_M2: Final = 3
ALARM_POS_BACK_FOOT: Final = 4
ALARM_POS_MEMORY: Final = 5

ALARM_TYPE_DELETE: Final = -1
ALARM_TYPE_COMPLETED: Final = 0
ALARM_TYPE_ONCE: Final = 1
ALARM_TYPE_REPEAT: Final = 2

# Position scaling maxima (BedPositionManage.java)
HEAD_ANGLE_MAX: Final = 56.0
FOOT_ANGLE_MAX: Final = 40.0
WAIST_LENGTH_MAX_CM: Final = 9.0
BACK_ANGLE_MAX: Final = 65.0

TIMER_CODE_TO_MINUTES: Final[dict[int, int]] = {0: 10, 1: 20, 2: 30}

# Legacy raw 5-byte constants (OldSutaKeyValue.java)
LEGACY_HEAD: Final = 0x01
LEGACY_BED_BOTH: Final = 0x00
LEGACY_BED_LEFT: Final = 0x01
LEGACY_BED_RIGHT: Final = 0x02

SIDE_TO_LEGACY_BED: Final[dict[str, int]] = {
    "both": LEGACY_BED_BOTH,
    "left": LEGACY_BED_LEFT,
    "right": LEGACY_BED_RIGHT,
}

LEGACY_KEY_STOP: Final = 0x000000
LEGACY_KEY_HEAD_UP: Final = 0x000001
LEGACY_KEY_HEAD_DOWN: Final = 0x000002
LEGACY_KEY_FOOT_UP: Final = 0x000004
LEGACY_KEY_FOOT_DOWN: Final = 0x000008
LEGACY_KEY_WAIST_UP: Final = 0x000010
LEGACY_KEY_WAIST_DOWN: Final = 0x000020
LEGACY_KEY_BACK_UP: Final = 0x000040
LEGACY_KEY_BACK_DOWN: Final = 0x000080
LEGACY_KEY_HEAD_SHAKE: Final = 0x000100
LEGACY_KEY_FOOT_SHAKE: Final = 0x000200
LEGACY_KEY_MASSAGE_TWO: Final = 0x000400  # Massage mode (900i) / Intensity medium (500i)
LEGACY_KEY_ZEROG: Final = 0x000800
LEGACY_KEY_FLAT: Final = 0x001000
LEGACY_KEY_M1: Final = 0x002000  # M1 (900i) / Memory (500i)
LEGACY_KEY_M2: Final = 0x004000
LEGACY_KEY_SAVE_M1: Final = 0x008000  # Save M1 (900i) / Save Memory (500i)
LEGACY_KEY_SAVE_M2: Final = 0x010000
LEGACY_KEY_TIMER: Final = 0x020000
LEGACY_KEY_LIGHT: Final = 0x040000
LEGACY_KEY_MASSAGE_ONE: Final = 0x100000  # Intensity low (500i)
LEGACY_KEY_SAVE_ZEROG: Final = 0x200000
LEGACY_KEY_MASSAGE_THREE: Final = 0x400000  # Intensity high (500i)

LEGACY_RX_HEADS: Final[dict[int, str]] = {0x09: "500i", 0x01: "800", 0x10: "900i"}


# ---------------------------------------------------------------------------
# Intretech framed encoders
# ---------------------------------------------------------------------------


def ones_complement_checksum(frame_without_checksum: bytes) -> int:
    """Compute ``MyBleUtil.getCheckSum``: ``(~sum(bytes)) & 0xFF``."""
    return (~sum(frame_without_checksum)) & 0xFF


def next_package_index(current: int) -> int:
    """Advance ``MyBleUtil.packageIndex`` exactly as the app does.

    The app stores ``packageIndex`` as a static ``int`` and runs:
    ``if (packageIndex < 256) packageIndex++; else packageIndex = 0;``
    so the emitted byte sequence wraps ``254, 255, 0 (from 256), 0, 1``.
    """
    return current + 1 if current < 256 else 0


def chunk_mtu20(frame: bytes) -> tuple[bytes, ...]:
    """Split a TX frame into 20-byte chunks matching ``BLEControler.writeCharacteristic``."""
    if len(frame) <= MTU_CHUNK_SIZE:
        return (frame,)
    return tuple(frame[i : i + MTU_CHUNK_SIZE] for i in range(0, len(frame), MTU_CHUNK_SIZE))


def frame_tx(cmd_type: int, payload: bytes, *, package_index: int = 0) -> bytes:
    """Build one ``0xAF`` Intretech TX frame."""
    length = 5 + len(payload)
    body = bytes((TX_HEAD, (length - 3) & 0xFF, package_index & 0xFF, cmd_type & 0xFF)) + payload
    return body + bytes((ones_complement_checksum(body),))


def key_frame(
    key: int,
    *,
    bed: int = BED_LEFT,
    is_action: bool = True,
    package_index: int = 0,
) -> bytes:
    """Build an Intretech remote key press (``is_action=True``) or release (``False``) frame."""
    return frame_tx(
        CMD_APP,
        bytes((key & 0xFF, 0x02, bed & 0xFF, 0x01 if is_action else 0x00)),
        package_index=package_index,
    )


def query_frame(subcmd: int, *, bed: int = BED_LEFT, package_index: int = 0) -> bytes:
    """Build an Intretech query frame (``0x52``, ``0x53``, ``0x55``, ``0x58``, ``0x71``)."""
    wire_bed = BED_LEFT if subcmd == SUBCMD_GET_BED_POSITION and bed == BED_BOTH else bed
    return frame_tx(
        CMD_APP,
        bytes((subcmd & 0xFF, 0x02, wire_bed & 0xFF, 0x01)),
        package_index=package_index,
    )


def set_sensor_frame(enabled: bool, *, package_index: int = 0) -> bytes:
    """Build a lamp-sensor write frame (always targets ``BED_BOTH`` ``0x23``)."""
    return frame_tx(
        CMD_APP,
        bytes((SUBCMD_SET_SENSOR_STATUS, 0x02, BED_BOTH, 0x01 if enabled else 0x00)),
        package_index=package_index,
    )


def sync_time_frame(
    *,
    year: int,
    month: int,
    day: int,
    weekday_mon1_sun7: int,
    hour: int,
    minute: int,
    second: int,
    package_index: int = 0,
) -> bytes:
    """Build a ``0x50`` device clock sync frame (also triggers stored ``0x51`` alarm dump)."""
    payload = bytes(
        (
            SUBCMD_SYNC_TIME,
            0x09,
            BED_BOTH,
            (year - 2000) & 0xFF,
            month & 0xFF,
            day & 0xFF,
            weekday_mon1_sun7 & 0xFF,
            hour & 0xFF,
            minute & 0xFF,
            second & 0xFF,
            0x01,
        )
    )
    return frame_tx(CMD_APP, payload, package_index=package_index)


def encode_alarm_shake_mask(back_level: int, foot_level: int) -> int:
    """Encode alarm back/foot massage intensities (each ``0..3``) into the app's bitfield.

    Matches ``TimingShakeActivity`` and ``DeviceClockManage``:
    - low nibble (bits 0..3): back Off (bit 0), Low (bit 1), Med (bit 2), High (bit 3)
    - high nibble (bits 4..7): foot Off (bit 4), Low (bit 5), Med (bit 6), High (bit 7)
    """
    if back_level not in range(4) or foot_level not in range(4):
        raise ValueError("Alarm massage intensity levels must be in 0..3")
    return (1 << back_level) | (1 << (4 + foot_level))


def decode_alarm_shake_mask(mask: int) -> tuple[int, int]:
    """Decode ``shake_mask`` into ``(back_level, foot_level)`` in ``0..3`` (highest bit wins)."""
    back = 3 if mask & 0x08 else 2 if mask & 0x04 else 1 if mask & 0x02 else 0
    foot = 3 if mask & 0x80 else 2 if mask & 0x40 else 1 if mask & 0x20 else 0
    return back, foot


def encode_weekdays_mask(weekdays: tuple[int, ...]) -> int:
    """Encode Monday=0..Sunday=6 indices into bit0=Mon..bit6=Sun mask."""
    mask = 0
    for day in weekdays:
        if day not in range(7):
            raise ValueError(f"Invalid weekday index: {day}")
        mask |= 1 << day
    return mask


def decode_weekdays_mask(mask: int) -> tuple[int, ...]:
    """Decode bit0=Mon..bit6=Sun mask into Monday=0..Sunday=6 indices."""
    return tuple(day for day in range(7) if mask & (1 << day))


def alarm_frame(
    *,
    bed: int,
    clock_id: int,
    minute: int,
    hour: int,
    week_mask: int,
    position_id: int,
    shake_mask: int,
    clock_type: int,
    package_index: int = 0,
) -> bytes:
    """Build a ``0x51`` create/modify/disable/delete alarm frame."""
    payload = bytes(
        (
            SUBCMD_SET_ALARM,
            0x08,
            bed & 0xFF,
            clock_id & 0xFF,
            minute & 0xFF,
            hour & 0xFF,
            week_mask & 0xFF,
            position_id & 0xFF,
            shake_mask & 0xFF,
            clock_type & 0xFF,
        )
    )
    return frame_tx(CMD_APP, payload, package_index=package_index)


def pin_frame(subcmd: int, pin: str, *, package_index: int = 0) -> bytes:
    """Build a ``0x44`` Verify PIN (``0x32``) or Modify PIN (``0x30``) frame."""
    if len(pin) != 6 or not pin.isascii() or not pin.isdecimal():
        raise ValueError("PIN must be exactly 6 ASCII digits")
    payload = bytes((subcmd & 0xFF, 0x04)) + struct.pack(">I", int(pin, 10))
    return frame_tx(CMD_MODIFY, payload, package_index=package_index)


def reset_ble_ack_frame(*, package_index: int = 0) -> bytes:
    """Build the ``0x66`` / ``0x44`` BLE reset ACK frame sent after PIN change."""
    return frame_tx(
        CMD_RESET_ACK,
        bytes((SUBCMD_RESET_BLE, 0x02, BED_LEFT, 0x01)),
        package_index=package_index,
    )


def rename_frame(name: str, *, package_index: int = 0) -> bytes:
    """Build a ``0x44`` / ``0x31`` BLE rename frame (1..6 ASCII alphanumeric chars, zero-padded)."""
    if not name or len(name) > 6 or not name.isascii() or not name.isalnum():
        raise ValueError("Name must be 1 to 6 ASCII letters or digits")
    raw = name.encode("ascii")
    return frame_tx(
        CMD_MODIFY,
        bytes((SUBCMD_MODIFY_NAME, 0x06)) + raw + bytes(6 - len(raw)),
        package_index=package_index,
    )


# ---------------------------------------------------------------------------
# Legacy 5-byte raw encoder
# ---------------------------------------------------------------------------


def legacy_frame(key_code: int, *, bed: int = LEGACY_BED_BOTH) -> bytes:
    """Build one 5-byte legacy raw command frame ``01 <bed> <24-bit key>``."""
    return bytes(
        (
            LEGACY_HEAD,
            bed & 0xFF,
            (key_code >> 16) & 0xFF,
            (key_code >> 8) & 0xFF,
            key_code & 0xFF,
        )
    )


# ---------------------------------------------------------------------------
# RX notification decoders
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TimerReport:
    raw_value: int
    minutes: int | None


@dataclass(frozen=True, slots=True)
class ModifyPinResult:
    success: bool


@dataclass(frozen=True, slots=True)
class RenameResult:
    success: bool


@dataclass(frozen=True, slots=True)
class VerifyPinResult:
    success: bool


@dataclass(frozen=True, slots=True)
class AlarmRecord:
    bed: int
    clock_id: int
    minute: int
    hour: int
    week_mask: int
    position_id: int
    shake_mask: int
    clock_type: int

    @property
    def enabled(self) -> bool:
        return self.clock_type in (ALARM_TYPE_ONCE, ALARM_TYPE_REPEAT)


@dataclass(frozen=True, slots=True)
class AlarmAck:
    bed: int
    clock_id: int

    @property
    def success(self) -> bool:
        return self.clock_id != -1


@dataclass(frozen=True, slots=True)
class BedCountReport:
    count: int


@dataclass(frozen=True, slots=True)
class PositionReport:
    bed: int
    head_angle: float
    foot_angle: float  # signed as in app (-40.0..0.0)
    waist_length_cm: float
    back_angle: float
    head_max_time: int
    foot_max_time: int
    waist_max_time: int
    back_max_time: int
    head_shake_state: int  # 0..3
    foot_shake_state: int  # 0..3
    light_on: bool


@dataclass(frozen=True, slots=True)
class SideElectronicStatus:
    control_box_ok: bool
    remote_ok: bool
    head_actuator_ok: bool
    lumbar_actuator_ok: bool
    back_actuator_ok: bool
    foot_actuator_ok: bool


@dataclass(frozen=True, slots=True)
class ElectronicStatusReport:
    left: SideElectronicStatus
    right: SideElectronicStatus


@dataclass(frozen=True, slots=True)
class VersionReport:
    major: int
    minor: int

    @property
    def version_string(self) -> str:
        return f"V{self.major}.{self.minor}"

    @property
    def supports_light_sensor(self) -> bool:
        return self.minor >= 22


@dataclass(frozen=True, slots=True)
class LightSensorReport:
    enabled: bool


@dataclass(frozen=True, slots=True)
class LegacyTimerReport:
    model_hint: str
    minutes: int | None


type IntretechNotification = (
    TimerReport
    | ModifyPinResult
    | RenameResult
    | VerifyPinResult
    | AlarmRecord
    | AlarmAck
    | BedCountReport
    | PositionReport
    | ElectronicStatusReport
    | VersionReport
    | LightSensorReport
)


def _signed_byte(value: int) -> int:
    return value - 256 if value >= 128 else value


def parse_intretech_notification(raw: bytes) -> IntretechNotification | None:
    """Parse one ``0xBF`` Intretech notification matching ``BLEControler.parseData``."""
    if len(raw) <= 5 or raw[0] != RX_HEAD:
        return None
    frame_len = _signed_byte(raw[1]) + 3
    if frame_len <= 5 or frame_len > len(raw):
        return None
    frame = raw[:frame_len]
    if ones_complement_checksum(frame[:-1]) != frame[-1]:
        return None

    rx_type = frame[2]
    data_len = frame[3]

    if rx_type == RX_TIMER and data_len == 1:
        val = frame[4]
        return TimerReport(val, TIMER_CODE_TO_MINUTES.get(val))
    if rx_type == RX_MODIFY_PIN and data_len == 1:
        return ModifyPinResult(frame[4] == 1)
    if rx_type == RX_RENAME and data_len == 1:
        return RenameResult(frame[4] == 1)
    if rx_type == RX_TEST_PIN and data_len == 1:
        return VerifyPinResult(frame[4] == 1)
    if rx_type == RX_ALARM_DATA and data_len == 8 and frame_len >= 13:
        return AlarmRecord(
            bed=frame[4],
            clock_id=frame[5],
            minute=frame[6],
            hour=frame[7],
            week_mask=frame[8],
            position_id=frame[9],
            shake_mask=frame[10],
            clock_type=_signed_byte(frame[11]),
        )
    if rx_type == RX_ALARM_ACK and data_len == 2 and frame_len >= 7:
        return AlarmAck(bed=frame[4], clock_id=_signed_byte(frame[5]))
    if rx_type == RX_BED_COUNT and data_len == 1:
        return BedCountReport(frame[4])
    if rx_type == RX_BED_POSITION and data_len == 15 and frame_len >= 20:
        head_pct = min(frame[5], 100)
        foot_pct = min(frame[6], 100)
        waist_pct = min(frame[7], 100)
        back_pct = min(frame[8], 100)
        head_max_time = (frame[9] << 8) | frame[10]
        foot_max_time = (frame[11] << 8) | frame[12]
        waist_max_time = (frame[13] << 8) | frame[14]
        back_max_time = (frame[15] << 8) | frame[16]
        head_shake, foot_shake = decode_alarm_shake_mask(frame[17])
        return PositionReport(
            bed=frame[4],
            head_angle=(head_pct * HEAD_ANGLE_MAX) / 100.0,
            foot_angle=(foot_pct * -FOOT_ANGLE_MAX) / 100.0,
            waist_length_cm=(waist_pct * WAIST_LENGTH_MAX_CM) / 100.0,
            back_angle=(back_pct * BACK_ANGLE_MAX) / 100.0,
            head_max_time=head_max_time,
            foot_max_time=foot_max_time,
            waist_max_time=waist_max_time,
            back_max_time=back_max_time,
            head_shake_state=head_shake,
            foot_shake_state=foot_shake,
            light_on=frame[18] == 1,
        )
    if rx_type == RX_BED_STATUS and data_len == 12 and frame_len >= 17:
        return ElectronicStatusReport(
            left=SideElectronicStatus(
                control_box_ok=frame[4] == 1,
                remote_ok=frame[5] == 1,
                head_actuator_ok=frame[6] == 1,
                lumbar_actuator_ok=frame[7] == 1,
                back_actuator_ok=frame[8] == 1,
                foot_actuator_ok=frame[9] == 1,
            ),
            right=SideElectronicStatus(
                control_box_ok=frame[10] == 1,
                remote_ok=frame[11] == 1,
                head_actuator_ok=frame[12] == 1,
                lumbar_actuator_ok=frame[13] == 1,
                back_actuator_ok=frame[14] == 1,
                foot_actuator_ok=frame[15] == 1,
            ),
        )
    if rx_type == RX_BED_VERSION and frame_len >= 7:
        return VersionReport(major=_signed_byte(frame[5]), minor=_signed_byte(frame[4]))
    if rx_type == RX_SENSOR_STATUS and frame_len >= 6:
        return LightSensorReport(enabled=frame[4] == 1)
    return None


def parse_legacy_notification(raw: bytes) -> LegacyTimerReport | None:
    """Parse one unframed legacy notification matching ``RemoteOldFragment.onEvent``."""
    if len(raw) < 2 or raw[0] not in LEGACY_RX_HEADS:
        return None
    return LegacyTimerReport(
        model_hint=LEGACY_RX_HEADS[raw[0]],
        minutes=TIMER_CODE_TO_MINUTES.get(raw[-1]),
    )
