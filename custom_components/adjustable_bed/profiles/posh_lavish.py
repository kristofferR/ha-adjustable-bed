"""Posh+ Lavish 2.8.4 wizard surfaces from its accepted APK Protocol Audit.

The split BT2000 choice uses the same a7rm commands with its separate
three-mode picker. The mode byte never selects a separate Bluetooth link.
"""

from typing import Final, NamedTuple

APP: Final = "posh_lavish"


class Layout(NamedTuple):
    name: str
    controls: tuple[str, ...]
    alarm: tuple[str, ...] = ()


# Every layout owns the exact legacy funList of its signed constructor.
# BT3000 and BT3000FH share the constructor, but retain their picker labels.
LAYOUTS: Final[dict[str, Layout]] = {
    'a7rm': Layout(
        'BT2000',
        (
            'HEAD_UP', 'HEAD_DOWN', 'FOOT_UP', 'FOOT_DOWN', 'FLAT', 'M1_BACK', 'M1_SET',
        ),
    ),
    't3rm': Layout(
        'BT2500',
        (
            'HEAD_UP', 'HEAD_DOWN', 'FOOT_UP', 'FOOT_DOWN', 'FLAT', 'ZG_BACK', 'ZG_SET',
            'SNORE_BACK', 'SNORE_SET', 'TV_BACK', 'TV_SET', 'M1_BACK', 'M1_SET', 'M2_BACK',
            'M2_SET', 'MSG_HEAD_FOOT_BOTH_ON',
        ),
    ),
    'ufrm': Layout(
        'BT3000',
        (
            'HEAD_UP', 'HEAD_DOWN', 'FOOT_UP', 'FOOT_DOWN', 'HEAD_FOOT_BOTH_UP',
            'HEAD_FOOT_BOTH_DOWN', 'FLAT', 'UBL_ON_OFF', 'TV_BACK', 'TV_SET', 'ZG_BACK', 'ZG_SET',
            'LOUNGE_BACK', 'LOUNGE_SET', 'M1_BACK', 'M1_SET', 'M2_BACK', 'M2_SET',
            'MSG_HEAD_INTENSITY_INC', 'MSG_FOOT_INTENSITY_INC', 'MSG_MODE', 'MSG_10MIN',
            'MSG_20MIN', 'MSG_30MIN', 'MSG_HEAD_FOOT_BOTH_OFF',
        ),
        ('TV_BACK', 'ZG_BACK', 'LOUNGE_BACK', 'M1_BACK', 'M2_BACK', 'MSG_HEAD_INTENSITY_INC', 'MSG_FOOT_INTENSITY_INC'),
    ),
    'ufrm_fh': Layout(
        'BT3000FH',
        (
            'HEAD_UP', 'HEAD_DOWN', 'FOOT_UP', 'FOOT_DOWN', 'HEAD_FOOT_BOTH_UP',
            'HEAD_FOOT_BOTH_DOWN', 'FLAT', 'UBL_ON_OFF', 'TV_BACK', 'TV_SET', 'ZG_BACK', 'ZG_SET',
            'LOUNGE_BACK', 'LOUNGE_SET', 'M1_BACK', 'M1_SET', 'M2_BACK', 'M2_SET',
            'MSG_HEAD_INTENSITY_INC', 'MSG_FOOT_INTENSITY_INC', 'MSG_MODE', 'MSG_10MIN',
            'MSG_20MIN', 'MSG_30MIN', 'MSG_HEAD_FOOT_BOTH_OFF',
        ),
        ('TV_BACK', 'ZG_BACK', 'LOUNGE_BACK', 'M1_BACK', 'M2_BACK', 'MSG_HEAD_INTENSITY_INC', 'MSG_FOOT_INTENSITY_INC'),
    ),
    'vcrm': Layout(
        'BT4000',
        (
            'HEAD_UP', 'HEAD_DOWN', 'FOOT_UP', 'FOOT_DOWN', 'PILLOW_UP', 'PILLOW_DOWN', 'FLAT',
            'UBL_ON_OFF', 'TV_BACK', 'TV_SET', 'ZG_BACK', 'ZG_SET', 'LOUNGE_BACK', 'LOUNGE_SET',
            'M1_BACK', 'M1_SET', 'M2_BACK', 'M2_SET', 'MSG_HEAD_INTENSITY_INC',
            'MSG_FOOT_INTENSITY_INC', 'MSG_MODE', 'MSG_10MIN', 'MSG_20MIN', 'MSG_30MIN',
        ),
    ),
    'vfrm': Layout(
        'BT6500',
        (
            'HEAD_UP', 'HEAD_DOWN', 'FOOT_UP', 'FOOT_DOWN', 'PILLOW_UP', 'PILLOW_DOWN',
            'LUMBAR_UP', 'LUMBAR_DOWN', 'FLAT', 'TV_BACK', 'TV_SET', 'ZG_BACK', 'ZG_SET',
            'M1_BACK', 'M1_SET', 'FACTORY_RESET', 'MSG_HEAD_INTENSITY_INC',
            'MSG_FOOT_INTENSITY_INC', 'MSG_MODE', 'MSG_10MIN', 'MSG_20MIN', 'MSG_30MIN',
        ),
    ),
    'u5rm': Layout(
        'BT7000',
        (
            'HEAD_UP', 'HEAD_DOWN', 'FOOT_UP', 'FOOT_DOWN', 'PILLOW_UP', 'PILLOW_DOWN',
            'LUMBAR_DOWN', 'LUMBAR_UP', 'UBL_ON_OFF', 'FLAT', 'TV_BACK', 'TV_SET', 'ZG_BACK',
            'ZG_SET', 'SNORE_BACK', 'SNORE_SET', 'M1_BACK', 'M1_SET', 'M2_BACK', 'M2_SET',
            'MSG_HEAD_INTENSITY_INC', 'MSG_FOOT_INTENSITY_INC', 'MSG_MODE', 'MSG_10MIN',
            'MSG_20MIN', 'MSG_30MIN', 'MSG_HEAD_FOOT_BOTH_OFF',
        ),
    ),
}


LAYOUTS["a7rm_split"] = LAYOUTS["a7rm"]._replace(name="BT2000 (split controls)")
NAME_PREFIXES: Final = tuple(key.upper() for key in LAYOUTS if len(key) == 4)

# Kind, area, group, display label, command and KEEP interval in milliseconds.
# Each command is encoded by the Richmat MH codec at dispatch time.
# fmt: off
CONTROLS: Final[dict[str, tuple[str, str, str, str, int, int]]] = {
    'HEAD_UP': ('up', 'motor', 'HEAD', 'Back', 0x24, 100),
    'HEAD_DOWN': ('down', 'motor', 'HEAD', 'Back', 0x25, 100),
    'FOOT_UP': ('up', 'motor', 'FOOT', 'Foot', 0x26, 100),
    'FOOT_DOWN': ('down', 'motor', 'FOOT', 'Foot', 0x27, 100),
    'FLAT': ('press', 'motor_btn', 'FLAT', 'Flat', 0x31, 0),
    'M1_BACK': ('recall', 'memory', 'M1', 'Memory 1', 0x2E, 0),
    'M1_SET': ('save', 'memory', 'M1', 'Memory 1', 0x2B, 0),
    'ZG_BACK': ('recall', 'memory', 'ZG', 'Zero gravity', 0x45, 0),
    'ZG_SET': ('save', 'memory', 'ZG', 'Zero gravity', 0x66, 0),
    'SNORE_BACK': ('recall', 'memory', 'SNORE', 'Anti-snore', 0x46, 0),
    'SNORE_SET': ('save', 'memory', 'SNORE', 'Anti-snore', 0x69, 0),
    'TV_BACK': ('recall', 'memory', 'TV', 'TV', 0x58, 0),
    'TV_SET': ('save', 'memory', 'TV', 'TV', 0x64, 0),
    'M2_BACK': ('recall', 'memory', 'M2', 'Memory 2', 0x2F, 0),
    'M2_SET': ('save', 'memory', 'M2', 'Memory 2', 0x2C, 0),
    'MSG_HEAD_FOOT_BOTH_ON': ('press', 'massage', 'MSG_HEAD_FOOT_BOTH_ON', 'Massage all off', 0x5D, 0),
    'HEAD_FOOT_BOTH_UP': ('up', 'motor', 'HEAD_FOOT_BOTH', 'Back Foot Both', 0x29, 100),
    'HEAD_FOOT_BOTH_DOWN': ('down', 'motor', 'HEAD_FOOT_BOTH', 'Back Foot Both', 0x2A, 100),
    'UBL_ON_OFF': ('press', 'motor_btn', 'UBL_ON_OFF', 'Under-bed light', 0x3C, 0),
    'LOUNGE_BACK': ('recall', 'memory', 'LOUNGE', 'Lounge', 0x59, 0),
    'LOUNGE_SET': ('save', 'memory', 'LOUNGE', 'Lounge', 0x65, 0),
    'MSG_HEAD_INTENSITY_INC': ('press', 'massage', 'MSG_HEAD_INTENSITY_INC', 'Head massage increase', 0x4C, 0),
    'MSG_FOOT_INTENSITY_INC': ('press', 'massage', 'MSG_FOOT_INTENSITY_INC', 'Foot massage increase', 0x4E, 0),
    'MSG_MODE': ('press', 'massage', 'MSG_MODE', 'Massage mode', 0x48, 0),
    'MSG_10MIN': ('press', 'massage', 'MSG_10MIN', 'Massage timer 10 minutes', 0x5F, 0),
    'MSG_20MIN': ('press', 'massage', 'MSG_20MIN', 'Massage timer 20 minutes', 0x63, 0),
    'MSG_30MIN': ('press', 'massage', 'MSG_30MIN', 'Massage timer 30 minutes', 0x61, 0),
    'MSG_HEAD_FOOT_BOTH_OFF': ('press', 'massage', 'MSG_HEAD_FOOT_BOTH_OFF', 'Massage all off', 0x5E, 0),
    'PILLOW_UP': ('up', 'motor', 'PILLOW', 'Pillow', 0x3F, 100),
    'PILLOW_DOWN': ('down', 'motor', 'PILLOW', 'Pillow', 0x40, 100),
    'LUMBAR_UP': ('up', 'motor', 'LUMBAR', 'Lumbar', 0x41, 100),
    'LUMBAR_DOWN': ('down', 'motor', 'LUMBAR', 'Lumbar', 0x42, 100),
    'FACTORY_RESET': ('press', 'memory', 'FACTORY_RESET', 'Factory reset', 0x62, 0),
}
# fmt: on
