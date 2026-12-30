"""Names for the functions shown on the Best Mattress control pages."""

from typing import Final

from ..catalog_buttons import MUSIC_KEYS

_LABELS: Final = {
    "BreastfeedingPosition": "Breastfeeding position",
    "CoaxingSleepMode": "Sleep soothing",
    "CoaxingSleepMode2": "Sleep soothing 2",
    "CoaxingSleepMode3": "Sleep soothing 3",
    "DeepSleepPosition": "Deep sleep position",
    "HeadUpAndFootStop": "Raise head",
    "HeadUpAndFootDown": "Raise head and lower legs",
    "FootUpAndHeadDown": "Raise legs and lower head",
    "HeadAndFootAllUp": "Raise head and legs",
    "MotorReset2": "Alternate flat position",
    "HelpGetUp": "Get-up assist",
    "HelpGetUpPosition": "Get-up assist position",
    "HelpSleepMode1": "Sleep aid",
    "LumberMemoryPosition": "Lumbar memory position",
    "Massage15MinuteSpineGuard": "15-minute spine massage",
    "Massage15MinuteUpAndDown": "15-minute up and down massage",
    "Massage30MinuteUpAndDown": "30-minute up and down massage",
    "ReadingPosition": "Reading position",
    "RelaxPosition": "Relax position",
    "ReleasePressurPosition": "Pressure relief position",
    "RelieveSnoreSetting": "Reset anti-snore position",
    "RelieveZeroGravitySetting": "Reset zero gravity position",
    "SideSleepPosition": "Side sleep position",
    "SleepPosition": "Sleep position",
    "TimingFlatPosition": "Timed flat position",
    "UnWindPosition": "Unwind position",
    "WakeUp": "Wake-up mode",
    "WakeUpPosition": "Wake-up position",
    "YogaPosition": "Yoga position",
    "ZeroGravity2": "Zero gravity 2",
    "AdjustVolume": MUSIC_KEYS[0xB7],
    "MusicBlueToothSwitch": MUSIC_KEYS[0xD8],
    "MusicClose": MUSIC_KEYS[0xB9],
    "MusicCut": MUSIC_KEYS[0xB8],
    "MusicMotorShake": "Music vibration",
    "MusicNextSong": MUSIC_KEYS[0xD3],
    "MusicPausePlay": MUSIC_KEYS[0xD7],
    "MusicPreviousSong": MUSIC_KEYS[0xD2],
    "MusicShakeMode": MUSIC_KEYS[0xD6],
    "MusicSwitchSoundTrack": MUSIC_KEYS[0xC4],
    "MusicVolumuDown": MUSIC_KEYS[0xD5],
    "MusicVolumuUp": MUSIC_KEYS[0xD4],
    "MassageModeAllOff": "Stop massage",
    "MassageModeAllOn": "Start massage",
    "MassageModeChange": "Cycle massage mode",
    "MassageModeConstant": "Constant massage",
    "MassageModePulse": "Pulse massage",
    "MassageModeWave": "Wave massage",
    "MassageSpeedStrengthen": "Increase massage speed",
    "MassageSpeedWeaken": "Decrease massage speed",
    "MassageInstensityStrengthen": "Increase massage strength",
    "MassageInstensityWeaken": "Decrease massage strength",
    "MassageSwitch": "Toggle massage",
    "Massage1OpenOrClose": "Toggle zone 1 massage",
    "Massage2OpenOrClose": "Toggle zone 2 massage",
    "MassageFanInstensityStrengthen": "Increase massage fan speed",
    "Heating30Min": "30-minute heating timer",
    "Heating60Min": "60-minute heating timer",
    "HeatingHighGear": "High heating",
    "HeatingMiddleGear": "Medium heating",
    "HeatingLowGear": "Low heating",
    "HeatingOff": "Turn heating off",
    "HeatingSwitch": "Toggle heating",
    "Fan1InstensityStrengthen": "Increase fan 1 speed",
    "Fan2InstensityStrengthen": "Increase fan 2 speed",
    "FanAllOff": "Turn fans off",
    "FanChangeMode": "Cycle fan mode",
    "FanBackwardChange": "Reverse fan direction",
    "FanForwardChange": "Forward fan direction",
    "FanForwardAndBackwardChange": "Toggle fan direction",
    "SwingHelpSleep": "Sleep aid rocking",
    "SwingModeSwitch": "Cycle rocking mode",
    "SwingOnAndOff": "Toggle rocking",
    "AntiPinchSensitivityModeChange": "Cycle anti-pinch sensitivity",
    **{f"FanTimer{hours}Hour": f"{hours}-hour fan timer" for hours in (2, 3, 5)},
    **{f"MemoryPosition{slot}": f"Memory {slot}" for slot in range(1, 6)},
    **{
        f"Massage{zone}Instensity{change}": f"{label} {zone.lower()} massage"
        for zone in ("Head", "Foot", "Lumbar")
        for change, label in (("Strengthen", "Increase"), ("Weaken", "Decrease"))
    },
    **{
        f"Massage{zone}Instens{ordinal}Mode": f"{label} {zone.lower()} massage"
        for zone in ("Head", "Foot")
        for ordinal, label in (("First", "Low"), ("Second", "Medium"), ("Third", "High"))
    },
    **{f"Massage{zone}Off": f"Stop {zone.lower()} massage" for zone in ("Head", "Foot")},
    **{
        f"MassageModeWave{ordinal}Mode": f"Wave massage {i}"
        for i, ordinal in enumerate(("First", "Second", "Third"), 1)
    },
    **{
        f"MassageInstensity{ordinal}Gear": f"{label} massage"
        for ordinal, label in (("First", "Low"), ("Second", "Medium"), ("Third", "High"))
    },
}


def item_label(name: str) -> str | None:
    return _LABELS.get(name)
