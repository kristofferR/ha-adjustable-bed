"""Products of the Nisco Base, Velocity Sleep and 普托米亚 apps, one row per product.

Extracted from the accepted Nisco Base 1.1.2, Velocity Sleep 1.0.1 and 普托米亚
1.0.2 APK Protocol Audit reports, outside this repository; no generator is
checked in. The apps have no remote codes to share with
``richmat_remote_catalog.py``: the user picks the product by its sales name.

A row lists what the product's pages show, in the app's order. Motors are named
by the title or, without one, the picture the app shows for that product, because
one key moves different parts on different products.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final, Literal

from .richmat_remote_catalog import HOLD, ONCE, TAP, Control, Gesture, LightPage, Remote


def _motor(name: str, up: int, down: int) -> tuple[Control, ...]:
    return Control(f"{name}Up", HOLD, up), Control(f"{name}Down", HOLD, down)


def _massage(
    head: Gesture, foot: Gesture, rest: Gesture, *, off: int = 0x5E
) -> tuple[Control, ...]:
    """The massage page without its mode key; the gestures differ per app."""
    return (
        Control("MassageHeadInstensityStrengthen", head, 0x4C),
        Control("MassageFootInstensityStrengthen", foot, 0x4E),
        Control("MassageModeAllOff", rest, off),
        Control("Massage10MinuteTimer", rest, 0x5F),
        Control("Massage20MinuteTimer", rest, 0x63),
        Control("Massage30MinuteTimer", rest, 0x61),
    )


# What each word in a row stands for.
_PARTS: Final[Mapping[str, tuple[Control, ...]]] = {
    "back": _motor("Back", 0x24, 0x25),
    "head": _motor("Head", 0x24, 0x25),
    "feet": _motor("Foot", 0x26, 0x27),
    "feet_71": _motor("Foot", 0x71, 0x72),
    "leg": _motor("Leg", 0x26, 0x27),
    "leg_71": _motor("Leg", 0x71, 0x72),
    "both": _motor("HeadAndFoot", 0x29, 0x2A),
    "lumbar": _motor("Lumber", 0x3F, 0x40),
    "lumbar_41": _motor("Lumber", 0x41, 0x42),
    # Two lumbar motors with the same picture.
    "lumbars": (*_motor("Lumber1", 0x3F, 0x40), *_motor("Lumber2", 0x71, 0x72)),
    "left_lumbar": _motor("LeftLumbar", 0x3F, 0x40),
    "right_lumbar": _motor("RightLumbar", 0x71, 0x72),
    "pillow": _motor("Pillow", 0x41, 0x42),
    "pillow_3f": _motor("Pillow", 0x3F, 0x40),
    "knee": _motor("Knee", 0x71, 0x72),
    "knee_41": _motor("Knee", 0x41, 0x42),
    "shoulder": _motor("Shoulder", 0x41, 0x42),
    "head_tilt": _motor("HeadEndTilt", 0x41, 0x42),
    "foot_tilt": _motor("FootEndTilt", 0x7A, 0x7B),
    "height": _motor("BedHeight", 0x43, 0x44),
    "flat": (Control("MotorReset", ONCE, 0x31),),
    "flat_tap": (Control("MotorReset", TAP, 0x31),),
    "light": (Control("BedLight", ONCE, 0x3C),),
    "light_tap": (Control("BedLight", TAP, 0x3C),),
    "board": (Control("LightBoard", ONCE, 0x50),),
    "bluetooth": (Control("MusicBlueToothSwitch", ONCE, 0xD8),),
    "massage": _massage(ONCE, TAP, ONCE),
    "massage_47": _massage(ONCE, TAP, ONCE, off=0x47),
    "massage_dc": _massage(ONCE, TAP, ONCE, off=0xDC),
    "massage_stop": _massage(TAP, TAP, ONCE),
    "massage_tap": _massage(TAP, TAP, TAP),
    # The same three timer keys, which this product labels 2, 3 and 5 hours.
    "massage_hours": (
        *_massage(ONCE, TAP, ONCE)[:3],
        Control("Massage120MinuteTimer", ONCE, 0x5F),
        Control("Massage180MinuteTimer", ONCE, 0x63),
        Control("Massage300MinuteTimer", ONCE, 0x61),
    ),
    "mode": (Control("MassageModeChange", ONCE, 0x48),),
    "mode_tap": (Control("MassageModeChange", TAP, 0x48),),
    "modes": (
        Control("MassageModeConstant", ONCE, 0x3A),
        Control("MassageModePulse", ONCE, 0x38),
        Control("MassageModeWave", ONCE, 0x39),
    ),
    "fan_heat": (
        Control("Fan1InstensityStrengthen", TAP, 0x8A),
        Control("Fan2InstensityStrengthen", TAP, 0x8B),
        Control("FanAllOff", ONCE, 0xA1),
        Control("FanConstantMode", ONCE, 0xA3),
        Control("FanPulseMode", ONCE, 0xA4),
        Control("FanWaveMode", ONCE, 0xA5),
        Control("HeatingLowGear", ONCE, 0x78),
        Control("HeatingHighGear", ONCE, 0x79),
        Control("HeatingOff", ONCE, 0x77),
    ),
    "fan": (
        Control("Fan1InstensityStrengthen", TAP, 0x8A),
        Control("Fan2InstensityStrengthen", TAP, 0x8B),
        Control("FanChangeMode", TAP, 0xA2),
        Control("FanForwardAndBackwardChange", TAP, 0x8C),
        Control("FanTimer2Hour", ONCE, 0xA6),
        Control("FanTimer3Hour", ONCE, 0xA7),
        Control("FanTimer5Hour", ONCE, 0xA8),
        Control("FanAllOff", ONCE, 0xA1),
    ),
    "volume": (
        Control("MusicVolumuUp", ONCE, 0xD4),
        Control("MusicVolumuDown", ONCE, 0xD5),
    ),
    "voice": (Control("VoiceSwitch", ONCE, 0x3E),),
    "anti_snore": (Control("AntiSnoring", ONCE, 0x46, save=0x69),),
    "zero_g": (Control("ZeroGravity", ONCE, 0x45, save=0x66),),
    "tv": (Control("TVPosition", ONCE, 0x58, save=0x64),),
    "lounge": (Control("LoungePosition", ONCE, 0x59, save=0x65),),
    "m1": (Control("MemoryPosition1", ONCE, 0x2E, save=0x2B),),
    "m2": (Control("MemoryPosition2", ONCE, 0x2F, save=0x2C),),
    "m3": (Control("MemoryPosition3", ONCE, 0x30, save=0x2D),),
    "soothing": (Control("SleepSoothing", ONCE, 0x86),),
    # The therapy page's own three keys and the sleep aid page's massage.
    "soothing_page": (
        Control("SleepSoothingSwitch", ONCE, 0x87),
        Control("SleepSoothing", ONCE, 0x86),
        Control("SleepSoothingSm", ONCE, 0x89),
        Control("SleepMassage", ONCE, 0x9E),
    ),
    "sleep_aid": (Control("CoaxingSleepMode", ONCE, 0x76),),
    "pressure_relief": (Control("ReleasePressurPosition", ONCE, 0xC5),),
    "demo": (Control("Demo", ONCE, 0x86),),
    "lumbar_stretch": (Control("LumbarStretchPosition", ONCE, 0xF6),),
    # Lumbar5 gives known preset keys its own meaning, and none of them saves.
    "lumbar5_modes": (
        Control("YogaPosition", ONCE, 0x6B),
        Control("FlatSleepPosition", ONCE, 0xC6),
        Control("RippleMode", ONCE, 0xC7),
        Control("SideSleepPosition", ONCE, 0x76),
        Control("SleepMode", ONCE, 0x46),
        Control("LegRelaxationPosition", ONCE, 0x45),
        Control("BackAndLumbarReliefPosition", ONCE, 0x58),
        Control("AlternatingMassage1", ONCE, 0x59),
        Control("ReadingPosition", ONCE, 0xF2),
    ),
}


@dataclass(frozen=True, slots=True, kw_only=True)
class Pages:
    """What a product shows or reports beyond its keys."""

    # The bed speaker's page: once the bed says it has one, or always.
    speaker: Literal["", "reply", "always"] = ""
    # The switch to music from a USB stick, which only one speaker page leaves out.
    usb: bool = True
    # The speaker page's key that shakes the motors with the music.
    motor_shake: bool = False
    # White, pink and brown noise from the bed.
    sounds: bool = False
    # Three fixed shades on the light strip.
    light_therapy: bool = False
    # The app opens the therapy page without waiting for the bed's light reply.
    therapy_always: bool = False
    # The bed reports how far each motor has travelled.
    travel: bool = False
    # Sent once after connecting; the bed's own name for its model.
    model: bytes = b""


@dataclass(frozen=True, slots=True)
class Product:
    label: str
    remote: Remote
    pages: Pages


_PLAIN: Final = Pages()


def _row(
    code: str,
    label: str,
    parts: str,
    alarms: str = "",
    *,
    repeat: bool = True,
    sides: int = 1,
    light: LightPage = "",
    pages: Pages = _PLAIN,
) -> tuple[str, Product]:
    keys = tuple(control for part in parts.split() for control in _PARTS[part])
    remote = Remote(code, keys, alarms, sides, light, bool(alarms) and repeat)
    return code, Product(label, remote, pages)


_SPEAKER: Final = Pages(speaker="reply")

# fmt: off
NISCO: Final[Mapping[str, Product]] = dict((
    _row("NUP210", "NUP210 (NUP)", "back feet both board flat tv lounge anti_snore zero_g m1"),
    _row("NUP300", "NUP300 (NUP)", "back feet both light flat massage mode tv anti_snore zero_g m1", "tv anti_snore zero_g memory_1"),
    _row("NUP355B", "NUP355B (NUP)", "back feet lumbar flat massage mode anti_snore zero_g m1", "anti_snore zero_g memory_1", light="strip", pages=_SPEAKER),
    _row("NUP503B", "NUP503B (NUP)", "back feet lumbar pillow flat massage mode anti_snore zero_g m1", "anti_snore zero_g memory_1", light="steps", pages=_SPEAKER),
    _row("NXC210", "NXC210 (NXC)", "back feet board flat m1"),
    _row("NXC300", "NXC300 (NXC)", "back feet both light flat massage mode anti_snore zero_g tv m1", "anti_snore zero_g tv memory_1"),
    _row("NXC303", "NXC303 (NXC)", "back feet both bluetooth flat massage mode anti_snore zero_g m1", "anti_snore zero_g memory_1", light="strip"),
    _row("NXC310", "NXC310 (NXC)", "back feet both board light flat massage mode anti_snore zero_g m1 m2", "anti_snore zero_g memory_1 memory_2"),
    _row("NXC450", "NXC450 (NXC)", "back feet lumbar pillow light flat massage mode anti_snore zero_g", "anti_snore zero_g"),
    _row("NXC455B", "NXC455B (NXC)", "back feet lumbar pillow flat massage mode m1", "memory_1", light="strip", pages=_SPEAKER),
    _row("NXC513M", "NXC513M (NXC)", "back feet lumbar pillow board flat massage mode anti_snore zero_g m1", "anti_snore zero_g memory_1", light="steps", pages=_SPEAKER),
    _row("TTB01", "TTB01 (TTB)", "back feet both flat m1"),
    _row("NSF550", "NSF550 (NSF)", "back feet lumbars pillow board flat massage mode anti_snore zero_g tv lounge m1 m2 m3", "anti_snore zero_g tv lounge memory_1 memory_2 memory_3", light="steps", pages=_SPEAKER),
    _row("BAFD200", "BAFD200 (BAFD)", "back feet both flat anti_snore zero_g tv lounge m1 m2 m3", "anti_snore zero_g tv lounge memory_1 memory_2 memory_3"),
    _row("BAFD300", "BAFD300 (BAFD)", "back feet both light flat massage mode anti_snore zero_g tv m1 m2 m3", "anti_snore zero_g tv memory_1 memory_2 memory_3"),
    _row("NLP200", "NLP200 (MLILY)", "back feet flat anti_snore zero_g m1"),
    _row("NLP300", "NLP300 (MLILY)", "back feet both light flat massage mode anti_snore zero_g m1 m2"),
    _row("NEB300", "NEB300 (MLILY)", "back feet light flat massage_hours anti_snore zero_g m1 m2"),
    _row("NEF450", "NEF450 (MLILY)", "back feet pillow_3f lumbar_41 light flat massage mode zero_g anti_snore tv m1"),
    _row("NXZ200", "NXZ200 (LAS-2507)", "back feet flat anti_snore zero_g m1", "anti_snore zero_g memory_1"),
    _row("NJ200", "NJ200 (LAS-2507)", "back feet both flat m1"),
    _row("AFD200", "AFD200 (LAS-2507)", "back feet both flat zero_g anti_snore tv lounge m1", "zero_g anti_snore tv lounge memory_1"),
    _row("AFD300", "AFD300 (LAS-2507)", "back feet both light flat massage mode tv anti_snore zero_g m1", "tv anti_snore zero_g memory_1"),
    _row("NXC450G", "NXC450G (LAS-2507)", "back feet lumbar pillow flat board massage mode anti_snore zero_g m1 soothing", "anti_snore zero_g memory_1", light="strip", pages=_SPEAKER),
    _row("BASEPLUS", "Base Plus (LAS-2507)", "back feet lumbar flat massage mode fan_heat anti_snore zero_g tv lounge m1 m2", "anti_snore zero_g tv lounge memory_1 memory_2", repeat=False, light="steps", pages=_SPEAKER),
    _row("BNXE300Q", "BNXE300Q (LAS-2601)", "back feet both flat light fan anti_snore zero_g tv lounge m1 m2 soothing", "anti_snore zero_g tv lounge memory_1 memory_2"),
    _row("BNXE450Q", "BNXE450Q (LAS-2601)", "back feet lumbar pillow flat fan anti_snore zero_g tv lounge m1 m2 soothing", "anti_snore zero_g tv lounge memory_1 memory_2", light="steps"),
    _row("BAFE200Q", "BAFE200Q (LAS-2601)", "back feet both flat anti_snore zero_g tv lounge m1 soothing", "anti_snore zero_g tv lounge memory_1"),
    _row("BAFE300Q", "BAFE300Q (LAS-2601)", "back feet both flat light massage_dc mode anti_snore zero_g tv m1 soothing", "anti_snore zero_g tv memory_1"),
    _row("BAFE350Q", "BAFE350Q (LAS-2601)", "back feet lumbar flat light massage_dc mode anti_snore zero_g tv lounge m1 m2 soothing", "anti_snore zero_g tv lounge memory_1 memory_2"),
    _row("BAFE400Q", "BAFE400Q (LAS-2601)", "back feet pillow flat board massage_dc mode anti_snore zero_g m1 soothing", "anti_snore zero_g memory_1", light="steps", pages=_SPEAKER),
    _row("BAFE450Q", "BAFE450Q (LAS-2601)", "back feet lumbar pillow flat light massage_dc mode anti_snore zero_g tv lounge m1 m2 soothing", "anti_snore zero_g tv lounge memory_1 memory_2"),
    _row("BAFE300F", "BAFE300F (LAS-2601)", "back feet both flat light massage_dc mode anti_snore zero_g tv soothing", "anti_snore zero_g tv"),
    _row("NH200Q", "NH200Q (LAS-2601)", "back feet both flat light anti_snore zero_g tv lounge m1 pressure_relief", "anti_snore zero_g tv lounge memory_1"),
    _row("NSF550-2601", "NSF550 (LAS-2601)", "back feet lumbars pillow flat board massage modes anti_snore zero_g lounge tv m1 m2 m3", "anti_snore zero_g lounge tv memory_1 memory_2 memory_3", light="strip", pages=_SPEAKER),
    _row("BNLP500SH", "BNLP500SH (LAS-2601)", "back feet lumbar pillow flat light massage mode anti_snore zero_g tv lounge m1 m2", "anti_snore zero_g tv lounge memory_1 memory_2", sides=2),
    _row("BNXC300", "BNXC300 (LAS-2601)", "back feet both flat light massage mode anti_snore zero_g tv m1 soothing", "anti_snore zero_g tv memory_1"),
    _row("BNXC390", "BNXC390 (LAS-2601)", "back feet both flat light bluetooth massage mode anti_snore zero_g m1 soothing", "anti_snore zero_g memory_1"),
    _row("BNHC300Q", "BNHC300Q (LAS-2601)", "back feet both flat light massage mode anti_snore zero_g tv m1 soothing", "anti_snore zero_g tv memory_1"),
    _row("BNHC655Q", "BNHC655Q (LAS-2601)", "back feet lumbar pillow flat light massage mode anti_snore zero_g soothing", "anti_snore zero_g"),
    _row("LUMBAR3", "Lumbar3 (LAS-2607)", "back knee_41 lumbar flat m1 demo", "memory_1", pages=Pages(model=b"lumbar3")),
    _row("LUMBAR5", "Lumbar5 (LAS-2607)", "shoulder back lumbar knee leg flat light bluetooth massage_47 mode lumbar5_modes", pages=Pages(travel=True, model=b"lumbar5")),
    _row("RIPPLE3", "Ripple3 (LAS-2701)", "back feet_71 lumbar flat light lumbar_stretch", pages=_SPEAKER),
    _row("AFEX350", "AFEX350 (LAS-2701)", "back feet lumbar flat light massage mode anti_snore zero_g tv lounge m1 m2 soothing"),
    _row("AFEG350", "AFEG350 (LAS-2701)", "back feet both flat light massage mode tv anti_snore lounge zero_g m1 m2"),
    _row("NXCD350", "NXCD350 (LAS-2701)", "back feet lumbar flat light massage mode anti_snore zero_g tv lounge m1 m2 soothing"),
    _row("NXCD450SHF", "NXCD450SHF (LAS-2701)", "back feet lumbar pillow knee flat light massage mode anti_snore zero_g soothing", "anti_snore zero_g"),
    _row("NHC457", "NHC457 (LAS-2701)", "back feet lumbar pillow leg_71 flat board massage mode voice anti_snore zero_g m1 soothing", light="steps", pages=Pages(speaker="always", usb=False, sounds=True, light_therapy=True, therapy_always=True)),
    _row("PM200", "PM200 (LAS-2701)", "back feet flat m1 m2"),
    _row("NXCD450", "NXCD450 (LAS-2607)", "back feet lumbar pillow flat board massage mode zero_g anti_snore m1 soothing_page", "zero_g anti_snore memory_1", light="strip", pages=Pages(speaker="reply", motor_shake=True, sounds=True, light_therapy=True, model=b"NXCD450")),
    _row("FEX300", "FEX300 (LAS-2607)", "back feet lumbar flat light massage mode zero_g anti_snore m1 soothing volume", "zero_g anti_snore memory_1", pages=Pages(sounds=True, therapy_always=True, model=b"FEX300")),
    _row("NXCD490", "NXCD490 (LAS-2607)", "back feet lumbar flat light massage mode zero_g anti_snore m1 soothing", "zero_g anti_snore memory_1", pages=Pages(speaker="reply", sounds=True, therapy_always=True, model=b"NXCD490")),
    _row("NHC", "NHC (LAS-2607)", "back feet pillow left_lumbar right_lumbar flat light massage mode soothing", pages=Pages(model=b"NHC")),
    _row("HJ550", "HJ550 (LAS-2607)", "back feet lumbar knee head_tilt foot_tilt height flat massage mode zero_g anti_snore tv lounge soothing", "zero_g anti_snore tv lounge", light="steps", pages=Pages(speaker="reply", motor_shake=True, sounds=True, light_therapy=True)),
))

_VIP: Final = "head feet both light_tap flat_tap massage_tap mode_tap tv lounge zero_g m1 m2"
_VIP_ALARMS: Final = "tv lounge zero_g memory_1 memory_2"
VELOCITY: Final[Mapping[str, Product]] = dict((
    _row("VIP3", "VIP 3.0", _VIP, _VIP_ALARMS, light="wheel"),
    _row("VIP3SH", "VIP 3.0-SH", _VIP, _VIP_ALARMS, light="wheel", sides=2),
))

_ICARE: Final = "head feet flat m1 m2"
_ICARE_MASSAGE: Final = "head feet both flat anti_snore zero_g tv m1 m2 m3 sleep_aid massage_stop mode"
_ICARE_ALARMS: Final = "anti_snore zero_g tv memory_1 memory_2 memory_3"
# The heart rate belt is a separate Bluetooth sleep sensor; the bed is the same.
PERDORMIRE: Final[Mapping[str, Product]] = dict((
    _row("ICARE", "iCare智能床 (iCare Smart Bed)", _ICARE),
    _row("ICARE_BELT", "iCare智能床心率带 (iCare Smart Bed Heart Rate Belt)", _ICARE),
    _row("ICARE_MASSAGE", "iCare智能床按摩哄睡 (iCare Smart Bed with Massage and Sleep Aid)", _ICARE_MASSAGE, _ICARE_ALARMS),
    _row("ICARE_MASSAGE_BELT", "iCare智能床按摩哄睡心率带 (iCare Smart Bed with Massage, Sleep Aid and Heart Rate Belt)", _ICARE_MASSAGE, _ICARE_ALARMS),
))
# fmt: on
