"""RMControl 21.4.1 models with a traced control surface."""

from typing import Final, NamedTuple

from .profiles import RichmatAction, RichmatGesture, RichmatProductProfile, RichmatProductSettings

DETAILS: Final = "get _ detailsPageDisplayList"
ALARMS: Final = "get _ alarmList"


class _Detail(NamedTuple):
    occurrence: int
    name: str
    gesture: RichmatGesture
    short: int
    long: int = 0


# Preserve original detail positions, including gaps for local controls.
_DETAILS: Final[dict[str, tuple[_Detail, ...]]] = {
    "A0RM": (
        _Detail(0, "ItemHeadUp", "sustainPress", 0x24),
        _Detail(1, "ItemPillowUp", "sustainPress", 0x3F),
        _Detail(2, "ItemFootUp", "sustainPress", 0x26),
        _Detail(3, "ItemHeadDown", "sustainPress", 0x25),
        _Detail(4, "ItemPillowDown", "sustainPress", 0x40),
        _Detail(5, "ItemFootDown", "sustainPress", 0x27),
        _Detail(6, "ItemMotorReset", "shortPress", 0x31),
        _Detail(7, "ItemTVPosition", "shortAndLongPress", 0x58, 0x64),
        _Detail(8, "ItemAntiSnoring", "shortAndLongPress", 0x46, 0x69),
        _Detail(9, "ItemZeroGravity", "shortAndLongPress", 0x45, 0x66),
        _Detail(10, "ItemMassageHeadInstensityStrengthen", "shortPress", 0x4C),
        _Detail(11, "ItemMemoryPosition1", "shortAndLongPress", 0x2E, 0x2B),
        _Detail(12, "ItemMassageFootInstensityStrengthen", "shortPress", 0x4E),
        _Detail(13, "ItemMassageModeChange", "shortPress", 0x48),
        _Detail(14, "ItemMemoryPosition2", "shortAndLongPress", 0x2F, 0x2C),
        _Detail(15, "ItemMassageModeAllOff", "shortPress", 0x5E),
        _Detail(16, "ItemMemoryPosition3", "shortAndLongPress", 0x30, 0x2D),
    ),
    "ADRM": (
        _Detail(0, "ItemZeroGravity", "shortAndLongPress", 0x45, 0x66),
        _Detail(1, "ItemPillowUp", "sustainPress", 0x3F),
        _Detail(2, "ItemAntiSnoring", "shortAndLongPress", 0x46, 0x69),
        _Detail(3, "ItemTVPosition", "shortAndLongPress", 0x58, 0x64),
        _Detail(4, "ItemPillowDown", "sustainPress", 0x40),
        _Detail(5, "ItemLoungePosition", "shortAndLongPress", 0x59, 0x65),
        _Detail(6, "ItemHeadUp", "sustainPress", 0x24),
        _Detail(7, "ItemMotorReset", "shortPress", 0x31),
        _Detail(8, "ItemFootUp", "sustainPress", 0x26),
        _Detail(9, "ItemHeadDown", "sustainPress", 0x25),
        _Detail(10, "ItemRelieveZeroGravitySetting", "shortPress", 0x62),
        _Detail(11, "ItemFootDown", "sustainPress", 0x27),
        _Detail(13, "ItemMassageHeadInstensityStrengthen", "shortPress", 0x4C),
        _Detail(14, "ItemMassageModeChange", "shortPress", 0x48),
        _Detail(15, "ItemMassageFootInstensityStrengthen", "shortPress", 0x4E),
        _Detail(16, "ItemMassageHeadInstensityWeaken", "shortPress", 0x4D),
        _Detail(17, "ItemBedLight", "shortPress", 0x3C),
        _Detail(18, "ItemMassageFootInstensityWeaken", "shortPress", 0x4F),
        _Detail(19, "ItemMemoryPosition1", "shortAndLongPress", 0x2E, 0x2B),
        _Detail(20, "ItemMemoryPosition2", "shortAndLongPress", 0x2F, 0x2C),
        _Detail(21, "ItemMemoryPosition3", "shortAndLongPress", 0x30, 0x2D),
    ),
    "MXRN": (
        _Detail(0, "ItemHeadUp", "sustainPress", 0x24),
        _Detail(1, "ItemFootUp", "sustainPress", 0x26),
        _Detail(2, "ItemLumberUp", "sustainPress", 0x3F),
        _Detail(3, "ItemHeadDown", "sustainPress", 0x25),
        _Detail(4, "ItemFootDown", "sustainPress", 0x27),
        _Detail(5, "ItemLumberDown", "sustainPress", 0x40),
        _Detail(6, "AirbagPillowSwitch", "shortPress", 0xCF),
        _Detail(7, "AirbagBackSwitch", "shortPress", 0xCC),
        _Detail(8, "AirbagAllSwitch", "shortPress", 0xCB),
        _Detail(9, "AirbagFootSwitch", "shortPress", 0xCD),
        _Detail(10, "AirbagLumbarSwitch", "shortPress", 0xCE),
        _Detail(11, "ItemReadingPosition", "shortPress", 0xF2, 0xF3),
        _Detail(12, "ItemHelpGetUpPosition", "shortPress", 0x3D, 0xF8),
        _Detail(13, "ItemLoungePosition", "shortPress", 0x59, 0x65),
        _Detail(14, "ItemZeroGravity", "shortPress", 0x45, 0x66),
        _Detail(15, "ItemMemoryPosition1", "shortAndLongPress", 0x2E, 0x2B),
        _Detail(16, "ItemMotorReset", "shortPress", 0x31),
        _Detail(17, "ItemTVPosition", "shortPress", 0x58, 0x64),
        _Detail(18, "ItemMemoryPosition2", "shortAndLongPress", 0x2F, 0x2C),
        _Detail(19, "ItemYogaPosition", "shortPress", 0x6B, 0x6A),
    ),
    "RNRN": (
        _Detail(2, "ItemBedLight", "shortPress", 0x3C),
        _Detail(13, "ItemHeadUp", "sustainPress", 0x24),
        _Detail(15, "ItemFootUp", "sustainPress", 0x26),
        _Detail(16, "ItemHeadDown", "sustainPress", 0x25),
        _Detail(18, "ItemFootDown", "sustainPress", 0x27),
    ),
    "T5RN": (
        _Detail(0, "ItemZeroGravity", "shortAndLongPress", 0x45, 0x66),
        _Detail(1, "ItemMemoryPosition1", "shortAndLongPress", 0x2E, 0x2B),
        _Detail(2, "ItemMemoryPosition2", "shortAndLongPress", 0x2F, 0x2C),
        _Detail(3, "ItemMemoryPosition3", "shortAndLongPress", 0x30, 0x2D),
        _Detail(4, "ItemHeadUp", "sustainPress", 0x24),
        _Detail(6, "ItemFootUp", "sustainPress", 0x26),
        _Detail(7, "ItemHeadDown", "sustainPress", 0x25),
        _Detail(8, "ItemMotorReset", "shortPress", 0x31),
        _Detail(9, "ItemFootDown", "sustainPress", 0x27),
        _Detail(11, "ItemMassageHeadInstensityStrengthen", "shortPress", 0x4C),
        _Detail(12, "ItemMassageModeAllOff", "shortAndLongPress", 0x4C, 0x5E),
        _Detail(13, "ItemMassageHeadInstensityWeaken", "shortPress", 0x4D),
        _Detail(14, "ItemRelieveZeroGravitySetting", "shortPress", 0x22),
    ),
}

# These choices supply an alarm operand, independent of the details-page buttons.
_ALARMS: Final[dict[str, tuple[_Detail, ...]]] = {
    "ADRM": (
        _Detail(0, "ItemTVPosition", "shortPress", 0x58, 0x64),
        _Detail(1, "ItemZeroGravity", "shortPress", 0x45, 0x66),
        _Detail(2, "ItemAntiSnoring", "shortPress", 0x46, 0x69),
        _Detail(3, "ItemLoungePosition", "shortPress", 0x59, 0x65),
        _Detail(4, "ItemMassageHeadInstensityStrengthen", "shortPress", 0x4C),
        _Detail(5, "ItemMassageFootInstensityStrengthen", "shortPress", 0x4E),
    ),
    "MXRN": (
        _Detail(0, "ItemReadingPosition", "shortPress", 0xF2, 0xF3),
        _Detail(1, "ItemZeroGravity", "shortPress", 0x45, 0x66),
        _Detail(2, "ItemTVPosition", "shortPress", 0x58, 0x64),
        _Detail(3, "ItemHelpGetUpPosition", "shortPress", 0x3D, 0xF8),
        _Detail(4, "ItemLoungePosition", "shortPress", 0x59, 0x65),
        _Detail(5, "ItemMotorReset", "shortPress", 0x31),
        _Detail(6, "ItemYogaPosition", "shortPress", 0x6B, 0x6A),
        _Detail(7, "ItemMemoryPosition1", "shortPress", 0x2E, 0x2B),
        _Detail(8, "ItemMemoryPosition2", "shortPress", 0x2F, 0x2C),
    ),
}

PRODUCTS_2141: Final = tuple(_DETAILS)


def product_profile(code: str) -> RichmatProductProfile:
    """Use the effective details page and the separate alarm choices."""
    actions = tuple(
        RichmatAction(
            getter,
            row.occurrence,
            "deviceFunction" + row.name,
            None,
            row.short,
            row.long,
            row.short,
            row.gesture,
            "deviceFunctionButtonImage",
            None,
            None,
            None,
        )
        for getter, rows in ((DETAILS, _DETAILS[code]), (ALARMS, _ALARMS.get(code, ())))
        for row in rows
    )
    settings = RichmatProductSettings(
        richmat_sleep_monitoring_type="deviceSleepMonitoringNone",
        is_richmat_forced_display_ble_sleep=False,
        is_richmat_forced_display_light_therapy=False,
        is_richmat_support_repeat_alarm=False,
        is_have_smart_lock=False,
        is_richmat_have_light_strip=False,
        is_richmat_have_groove_light_strip=False,
        is_richmat_support_light_therapy=False,
        is_richmat_support_blanket=False,
        is_richmat_have_warm_cold_strip=False,
        is_avocado_support_repeat_alarm=False,
        is_have_light_strip=code in {"ADRM", "RNRN"},
        bed_light_display_type="deviceBedLightDisplayCirclePanchromaticGamut",
        is_support_repeat_alarm=code == "MXRN",
        rmc_sleep_monitoring_type="deviceSleepMonitoringNone",
        is_have_bottom_massage_count_down=False,
    )
    return RichmatProductProfile(code, actions, settings)
