"""Sleep Smarter 1.0.00 (1000), ``com.reidea.ormatek``: Ormatek's one-bed app.

One fixed layout: head and feet, four presets, one favorite, massage and a light.
"""

from typing import Final

from ..codec import sleep_smarter as codec
from ..execution import ExecutionCapabilities

# The whole, case-sensitive Bluetooth name. The app accepts no other bed.
NAME: Final = "APEX BLE Bedding"
WRITE_GAP_MS: Final = 200
"""The app's pause after every write and read."""
STOP_ATTEMPTS: Final = 3
"""The app also tries a refused write again. Only a stop is worth repeating."""
START_DELAY_MS: Final = 200
"""A touch shorter than this moves nothing."""
TAP_MS: Final = 1000
"""How long one press in Home Assistant moves a motor. The app only holds."""
EXECUTION: Final = ExecutionCapabilities(hold="latched")

MOTIONS: Final = {
    "head_up": codec.position(1, 0),
    "head_down": codec.position(-1, 0),
    "feet_up": codec.position(0, 1),
    "feet_down": codec.position(0, -1),
}
PRESETS: Final = {"zero_g": 1, "flat": 2, "quiet_sleep": 3, "tv": 4}
FAVORITE: Final = "A"
LEVEL_MAX: Final = 3
WAVES: Final = (1, 2, 3)
TIMERS: Final = {10: 1, 20: 2, 30: 3}


def preset(name: str) -> tuple[bytes, ...]:
    """Cancel whatever preset runs, then recall this one."""
    return codec.auto_mode(0), codec.auto_mode(PRESETS[name])


def light(on: bool) -> tuple[bytes, ...]:
    """The app always sends off before on."""
    return (codec.light(False), codec.light(True)) if on else (codec.light(False),)


def wave(number: int) -> tuple[bytes, ...]:
    """A wave also sets both ends to the highest level."""
    return (
        codec.massage(True),
        codec.massage_wave(number),
        codec.massage_head(LEVEL_MAX),
        codec.massage_feet(LEVEL_MAX),
    )


def timer(minutes: int, wave_number: int, head: int, feet: int) -> tuple[bytes, ...]:
    """Restart the massage on a timer with the current wave (0 for none) and levels."""
    return (
        codec.massage(False),
        codec.massage_timer(TIMERS[minutes]),
        codec.massage(wave_number > 0),
        codec.massage_wave(wave_number),
        codec.massage_head(head),
        codec.massage_feet(feet),
    )
