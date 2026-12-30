"""ASCII commands shared by the Leggett & Platt Gen2 apps."""

import re
from typing import Final

LP_ESP_VERSION: Final = b"ESP VER"
LP_STM_VERSION: Final = b"STM VER"
LP_PAIR_ENABLE: Final = b"PAIR ENABLE"
LP_CONTROL_RESPONSE_UUID: Final = "45e25102-3171-4cfc-ae89-1d83cf8d8071"
LP_SERIAL: Final = b"ESP SERIAL"
LP_ERROR_LOOKUP: Final = b"FLOOKUP"
LP_ERROR_GET: Final = b"FGET"
LP_SYNC_STATUS: Final = b"SYNC STATUS"
LP_SYNC_DATA: Final = b"SYNC DATA"
LP_SECONDARY_ESP_VERSION: Final = b"S ESP VER"
LP_SECONDARY_STM_VERSION: Final = b"S STM VER"
LP_SECONDARY_SERIAL: Final = b"S ESP SERIAL"
LP_LIGHT_TIMEOUT: Final = b"UTG 0"
LP_LIGHT_DEFAULT: Final = b"RGD 0"

_VERSION: Final = re.compile(
    rb"([0-9]+)(?:\.([0-9]+))?(?:\.([0-9]+))?"
    rb"(-[0-9A-Za-z.-]+)?(?:\+[0-9A-Za-z.-]+)?"
)


def lp_comfort_version(reply: bytes) -> tuple[int, int, int, bool] | None:
    """Decode a bare numeric version and whether it is a release."""
    if (match := _VERSION.fullmatch(reply)) is None:
        return None
    major, minor, patch, prerelease = match.groups()
    return int(major), int(minor or b"0"), int(patch or b"0"), prerelease is None


def lp_comfort_serial(reply: bytes) -> str | None:
    """Return the primary serial, which the app accepts only as 16 characters."""
    if len(reply) != 16 or not reply.isascii() or not reply.decode().isprintable():
        return None
    return reply.decode()


def lp_comfort_error_codes(reply: bytes) -> str:
    """Return the reported codes as the app shows them, or "" for none.

    The app drops the reply's last character, unless the reply says "No Errors".
    """
    if b"No Errors" in reply:
        return ""
    return reply[:-1].decode(errors="replace")


def lp_comfort_legacy_secondary(reply: bytes) -> tuple[str, str] | None:
    """Return the legacy serial and version, omitting the network status."""
    if len(reply) < 20 or not reply[16:19].isdigit():
        return None
    serial = reply[:16]
    if not serial.isascii() or not serial.decode().isprintable():
        return None
    return serial.decode(), ".".join(reply[16:19].decode())


def lp_comfort_light_timeout(reply: bytes) -> int | None:
    """Read the one- or two-digit light timeout from an ordinary reply."""
    field = reply[6:]
    if reply.startswith(b"UTG 0,") and len(field) in (1, 2) and field.isdigit():
        return int(field)
    return None


def lp_comfort_light_default(reply: bytes) -> tuple[int, int, int] | None:
    """Read the first three bytes of the app's formatted 32-bit color."""
    field = reply[6:]
    if not reply.startswith(b"RGD 0,") or len(field) != 10 or not field.lstrip(b"-+").isdigit():
        return None
    try:
        argb = int(field) & 0xFFFFFFFF
    except ValueError:
        return None
    return (argb >> 24) & 0xFF, (argb >> 16) & 0xFF, (argb >> 8) & 0xFF


class LeggettGen2Commands:
    """Leggett & Platt Gen2 ASCII commands."""

    # Presets
    PRESET_FLAT = b"MEM 0"
    PRESET_UNWIND = b"MEM 1"
    PRESET_SLEEP = b"MEM 2"
    PRESET_WAKE_UP = b"MEM 3"
    PRESET_RELAX = b"MEM 4"
    PRESET_ANTI_SNORE = b"SNR"

    # Programming
    PROGRAM_UNWIND = b"SMEM 1"
    PROGRAM_SLEEP = b"SMEM 2"
    PROGRAM_WAKE_UP = b"SMEM 3"
    PROGRAM_RELAX = b"SMEM 4"
    # LP Control's Gen2 route does not send an anti-snore save.

    # Control
    STOP = b"STOP"
    GET_STATE = b"GET STATE"

    # Lighting (under-bed light, LightID 0). The LP Control app has NO "RGBENABLE"
    # command (the previous off/toggle command was invalid). The confirmed GEN2
    # light commands are:
    #   UBL TOGGLE            - toggle the under-bed light on/off (the only on/off
    #                           primitive; the app has no separate on/off command)
    #   RGBSET 0:RRGGBBAA     - set colour (8 hex: red, green, blue, alpha/brightness)
    #   RGBBRT 0:AA           - set brightness (2 hex)
    # Source: com.leggett.android.universal Gen2BedControlBoxInterface.
    # On/off is the toggle; the live light state (on/off + colour) is read back from
    # the 45e25103 STATE frame (see _handle_state_notification), so Home Assistant
    # knows the current state and the toggle resolves to the intended on/off.
    LIGHT_TOGGLE = b"UBL TOGGLE"

    @staticmethod
    def rgb_set(red: int, green: int, blue: int, alpha: int = 0xFF) -> bytes:
        """Create an RGBSET colour command (``RGBSET 0:RRGGBBAA``)."""
        hex_str = f"{red:02X}{green:02X}{blue:02X}{alpha:02X}"
        return f"RGBSET 0:{hex_str}".encode()

    @staticmethod
    def brightness_set(level: int) -> bytes:
        """Create an RGBBRT brightness command (``RGBBRT 0:AA``, level 0-255)."""
        return f"RGBBRT 0:{max(0, min(255, level)):02X}".encode()

    # Massage. Gen2 intensity is RELATIVE: "VII :<ch>" raises and "VII <ch>::"
    # lowers a channel (0=head, 1=foot; "0123" = all channels). Absolute set uses
    # "MVI <ch>:<level>" with level 0=off, 1=low, 2=med, 3=high (used for "off").
    # Mode is "MMODE <group>:<mode>" (group 0=primary; mode 0=wave, 1=pulse,
    # 2=always-on); "WVE TOGGLE" toggles wave.
    # Source: Gen2BedControlBoxInterface/Gen2CommandFormatter.
    MASSAGE_HEAD_UP = b"VII :0"
    MASSAGE_HEAD_DOWN = b"VII 0::"
    MASSAGE_FOOT_UP = b"VII :1"
    MASSAGE_FOOT_DOWN = b"VII 1::"
    MASSAGE_ALL_UP = b"VII :0123"
    MASSAGE_ALL_DOWN = b"VII 0123::"
    WAVE_TOGGLE = b"WVE TOGGLE"

    # MMODE mode codes (primary group).
    MODE_WAVE = 0
    MODE_PULSE = 1
    MODE_ALWAYS_ON = 2

    @staticmethod
    def massage_set(channel: int, level: int) -> bytes:
        """Set absolute massage intensity (``MVI <channel>:<level>``, level 0-3)."""
        return f"MVI {channel}:{max(0, min(3, level))}".encode()

    @staticmethod
    def massage_mode(mode: int) -> bytes:
        """Set the primary massage mode (``MMODE 0:<mode>``)."""
        return f"MMODE 0:{mode}".encode()

    # Motor control: the LP Control app formats motor commands as
    #   M {down_codes}:{up_codes}:{stop_codes}
    # with the actuator code in exactly ONE of the three colon-separated fields
    # (the others empty), and no trailing stop list. Actuator codes:
    #   0=head, 1=feet, 2=pillow, 3=lumbar.
    # Examples (from com.leggett.android.universal Gen2CommandFormatter):
    #   head up = "M :0:", head down = "M 0::", stop head = "M ::0".
    # Source: APK reverse engineering (replaces the earlier smartbed-mqtt guess,
    # which had up/down swapped and appended a stop list).
    @staticmethod
    def motor_move(down: str = "", up: str = "", stop: str = "") -> bytes:
        """Build a motor move/stop command (``M {down}:{up}:{stop}``)."""
        return f"M {down}:{up}:{stop}".encode()

    MOTOR_HEAD_UP = b"M :0:"
    MOTOR_HEAD_DOWN = b"M 0::"
    MOTOR_HEAD_STOP = b"M ::0"
    MOTOR_FEET_UP = b"M :1:"
    MOTOR_FEET_DOWN = b"M 1::"
    MOTOR_FEET_STOP = b"M ::1"
    MOTOR_PILLOW_UP = b"M :2:"
    MOTOR_PILLOW_DOWN = b"M 2::"
    MOTOR_PILLOW_STOP = b"M ::2"
    MOTOR_LUMBAR_UP = b"M :3:"
    MOTOR_LUMBAR_DOWN = b"M 3::"
    MOTOR_LUMBAR_STOP = b"M ::3"
    MOTOR_SECOND_HEAD_UP = motor_move(up="4")
    MOTOR_SECOND_HEAD_DOWN = motor_move(down="4")
    MOTOR_SECOND_HEAD_STOP = motor_move(stop="4")
    # The app uses the plain "STOP" string to halt all actuators.
    MOTOR_STOP_ALL = b"STOP"


def rgb_enable(enabled: bool) -> bytes:
    """Encode LP Comfort's separate under-bed light power action."""
    return b"RGBENABLE 0:1" if enabled else b"RGBENABLE 0:0"


def memory_recall(index: int) -> bytes:
    """Recall a LP Comfort catalog position by its wire index."""
    return f"MEM {index:x}".encode("ascii")


def memory_save(index: int) -> bytes:
    """Save a LP Comfort catalog position by its original index."""
    return f"SMEM {index:x}".encode("ascii")


def rgb_save(rgb: tuple[int, int, int], brightness: int | None = None) -> bytes:
    """Save the light default, with brightness only on the basic page."""
    color = "".join(f"{value:02X}" for value in rgb)
    suffix = "" if brightness is None else f"{brightness:02X}"
    return f"RGBSAVE 0:{color}{suffix}".encode("ascii")


def lp_comfort_timer(kind: str, minutes: int) -> bytes:
    """Build a LP Comfort settings timer using decimal minutes."""
    prefix = {"light": "UTO 0,", "massage": "MTO 0,", "snore": "STO "}[kind]
    return f"{prefix}{minutes}".encode("ascii")


def lp_comfort_light_flags(mode: int) -> tuple[bool, bool] | None:
    """Decode the two light flags from the lower nibble of initial state."""
    return {1: (False, False), 3: (True, True), 4: (False, True)}.get(mode & 0x0F)


def lp_comfort_massage_level(value: int) -> int | None:
    """Decode the on bit and zero-based level from the reported channel byte."""
    level = value & 0x0F
    if not value & 0x80:
        return 0
    return level + 1 if level < 3 else None


def massage_wave_speed(speed: int) -> bytes:
    """Encode LP Comfort's primary-group wave speed (zero-based)."""
    return f"WSP 0:{speed}".encode("ascii")


def control_lock(enabled: bool) -> bytes:
    """Encode an explicit LP Comfort Control Lock setting."""
    return b"LOCK ON" if enabled else b"LOCK OFF"


def lp_sense(level: int) -> bytes:
    """LP Control's LP Sense sensitivity for the frame sensor (``LPSENS 0:<level>``)."""
    return f"LPSENS 0:{level}".encode("ascii")


def lp_control_motion(data: bytes | bytearray) -> tuple[bool, bool, int] | None:
    """Return moving, moving to memory and target index, independently of angle."""
    if len(data) <= 14:
        return None
    flags = data[14]
    return bool(flags & 0x80), bool(flags & 0x40), flags & 0x3F


def lp_control_sense_status(data: bytes | bytearray) -> str:
    """The LP Sense high nibble from a state record with the settings bytes."""
    return {0: "initializing", 2: "triggered", 3: "error"}.get(data[11] >> 4, "clear")


def lp_control_stop_uses_fixed_mode(stm: bytes, esp: bytes) -> bool:
    """The app weights dotted integer parts as decimal places for STOP mode."""
    def number(raw: bytes) -> float:
        return sum(
            int(part) / 10**index
            for index, part in enumerate(raw.split(b".")) if part.isdigit()
        )

    return number(stm) < 0.302 or number(esp) < 1.4


def rgb_default(rgb: tuple[int, int, int], alpha: int) -> bytes:
    """LP Control's saved light default: the RGBA word as an unsigned decimal."""
    red, green, blue = rgb
    return f"RGD 0,{red << 24 | green << 16 | blue << 8 | alpha}".encode("ascii")

