"""ASCII commands shared by the Leggett & Platt Gen2 apps."""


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
    # The app uses the plain "STOP" string to halt all actuators.
    MOTOR_STOP_ALL = b"STOP"


def rgb_enable(enabled: bool) -> bytes:
    """Encode LP Comfort's separate under-bed light power action."""
    return b"RGBENABLE 0:1" if enabled else b"RGBENABLE 0:0"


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
