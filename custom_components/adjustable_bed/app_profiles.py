"""What each bed type or app profile owns in the setup and options forms.

- ``hidden_generic_fields``: generic fields a profile sets itself or never
  reads, so no form shows them. Each profile declares them in
  ``setup_questions.py`` with its setup questions.
- ``per_side_profile``: app settings that belong to one physical bed. The
  shared form of a two-address pair refuses to change them, or to change
  either side to, from or between such profiles; each side is configured
  alone instead. Every question a route's declarations ask is one of them;
  the table below adds what the declarations cannot say (see "Per-side
  settings" in docs/design/setup-questions.md).
- ``profile_settings``: every setting a bed type's profiles own. Changing the
  bed type drops the settings other bed types own (``foreign_settings``).

A profile is keyed by bed type, or by bed type and protocol variant when the
variant selects the app. A variant entry replaces the bed type's entry.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import cache
from typing import Final

from .const import (
    ADAPTIQ_VARIANT_V2,
    BED_TYPE_ADAPTIQ,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_ADJUSTAMATTRESS,
    BED_TYPE_AEROFLEX,
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_AIRELOOM_REMOTE,
    BED_TYPE_ALYA,
    BED_TYPE_AMADA,
    BED_TYPE_AMBIENT,
    BED_TYPE_AMINACH_BASIC,
    BED_TYPE_AMINACH_CONTROL,
    BED_TYPE_ATLAS_LIFT,
    BED_TYPE_AUPING,
    BED_TYPE_AVANTI_MOTION,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_AXIS,
    BED_TYPE_BANVILLE,
    BED_TYPE_BEDFLEX,
    BED_TYPE_BEDSENSE,
    BED_TYPE_BEDTECH_BED_CONTROL,
    BED_TYPE_BEST_MATTRESS_POWER,
    BED_TYPE_BETTERLIVING2,
    BED_TYPE_BEVMARKS,
    BED_TYPE_BF,
    BED_TYPE_CALMA,
    BED_TYPE_CARESSE_LIMOSS,
    BED_TYPE_CHEERS_RELAX,
    BED_TYPE_CHEERS_SMART_BED,
    BED_TYPE_CHEERS_SMART_BUTLER,
    BED_TYPE_CHEERS_Z_SERIES,
    BED_TYPE_CHERISH,
    BED_TYPE_CISLEEP,
    BED_TYPE_COMFORT_BED,
    BED_TYPE_COMFORT_ENHANCEMENT3,
    BED_TYPE_COMFORT_ENHANCEMENTS,
    BED_TYPE_COMFORTBASE,
    BED_TYPE_COMFORTBASE_ORE,
    BED_TYPE_COMFYDS,
    BED_TYPE_COSYWORLD,
    BED_TYPE_CUSTOMATIC_DEMO,
    BED_TYPE_DANDY_HOME,
    BED_TYPE_DAUPHIN,
    BED_TYPE_DEWERT_SMART_REMOTE,
    BED_TYPE_DIAMOND_MATTRESS,
    BED_TYPE_DOUBLESLEEP,
    BED_TYPE_DREAM_COMFORT,
    BED_TYPE_DREAM_MOTION,
    BED_TYPE_DREAM_RELAX,
    BED_TYPE_DUNLOPILLO,
    BED_TYPE_DUNLOPILLO_OFFLINE,
    BED_TYPE_DUROFLEX_WAVE,
    BED_TYPE_DYNASTY_BASE_A,
    BED_TYPE_ELECTROBED,
    BED_TYPE_EMMA_MOTION,
    BED_TYPE_ENSO2,
    BED_TYPE_ENWO,
    BED_TYPE_ERGOBED,
    BED_TYPE_ERGOGUEST,
    BED_TYPE_ERGOMOTION_SYNC,
    BED_TYPE_ESHINE,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_FITBED,
    BED_TYPE_FLEX_REMOTE,
    BED_TYPE_FLEXISPOT,
    BED_TYPE_FLEXSTEEL_PULSE,
    BED_TYPE_FLEXX_LINK,
    BED_TYPE_FROLI_REMOTE,
    BED_TYPE_FSM_RELAX,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_GALAXY,
    BED_TYPE_GERBRSI,
    BED_TYPE_GHOSTBED,
    BED_TYPE_GLAMOUR_SMART_BED,
    BED_TYPE_GLIDEAWAY_MOTION,
    BED_TYPE_GMMOTORS_302,
    BED_TYPE_GOODVIBE,
    BED_TYPE_HASTENS,
    BED_TYPE_HEKA,
    BED_TYPE_HILDING_ANDERS,
    BED_TYPE_HJBED,
    BED_TYPE_HOLLYWOOD_DREAMS,
    BED_TYPE_HOMELINK,
    BED_TYPE_ICTRL_B1,
    BED_TYPE_ICTRL_K1,
    BED_TYPE_ICTRL_X1,
    BED_TYPE_IFIT_TRANSFORMER,
    BED_TYPE_INNOVA_SLEEP,
    BED_TYPE_ISLEEP,
    BED_TYPE_JALON,
    BED_TYPE_JALON_BED,
    BED_TYPE_JEROME_ADJUSTABLE_BASE,
    BED_TYPE_JEROME_C3,
    BED_TYPE_JIECANG_APP,
    BED_TYPE_JOBS,
    BED_TYPE_JUNASLEEP,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_KINGTRONIC,
    BED_TYPE_KOMFYD,
    BED_TYPE_KOMFYD_SEATING,
    BED_TYPE_LACE_SMART_BED,
    BED_TYPE_LACLOUD_PHARAOH,
    BED_TYPE_LANGJUE,
    BED_TYPE_LDFY,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_LP_LEGACY,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LEGGETT_WILINKE,
    BED_TYPE_LEISI,
    BED_TYPE_LEVA,
    BED_TYPE_LIKIMIO,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LINX,
    BED_TYPE_LOGICDATA_APP,
    BED_TYPE_LOWRIDER,
    BED_TYPE_LP_COMFORT,
    BED_TYPE_LUNA,
    BED_TYPE_M_FIRM_900,
    BED_TYPE_M_MOTION,
    BED_TYPE_MALOUF_APP,
    BED_TYPE_MATTRESS1ST,
    BED_TYPE_MEDELI,
    BED_TYPE_MINAMOTO,
    BED_TYPE_MINDCLOUD,
    BED_TYPE_MLILY,
    BED_TYPE_MLILY0,
    BED_TYPE_MLILY_CLASSIC,
    BED_TYPE_MLILY_REMOTE,
    BED_TYPE_MLS_SLEEP,
    BED_TYPE_MOBE_MOTIONBED,
    BED_TYPE_MOK_PLANET,
    BED_TYPE_MOODBASE,
    BED_TYPE_MORPHEUS,
    BED_TYPE_MOTECK_BED_CONTROL,
    BED_TYPE_MOTECK_TBA3,
    BED_TYPE_MOTECK_TBA5,
    BED_TYPE_MOTION_BED,
    BED_TYPE_MOTOMOTION,
    BED_TYPE_MOTOSLEEP,
    BED_TYPE_MOVITA,
    BED_TYPE_MPE_V2,
    BED_TYPE_MYSIDE,
    BED_TYPE_N32_MOTION_BED,
    BED_TYPE_NEOMOTION,
    BED_TYPE_NEUMA,
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_NOWSLEEP,
    BED_TYPE_OCTO_INTELLIGENT_HOME,
    BED_TYPE_OKIMATTMOTION,
    BED_TYPE_OKIMIKI,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_MOTIONBED,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_ORTHO_FALCON,
    BED_TYPE_ORTHO_FALCON_102,
    BED_TYPE_ORTHO_TITAN,
    BED_TYPE_ORTHO_TITAN_10,
    BED_TYPE_PMT,
    BED_TYPE_POWER_BOB_PLUS,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_PURELY_SLEEP,
    BED_TYPE_PURPLE_POWERBASE,
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_REMACRO,
    BED_TYPE_RESIDENT,
    BED_TYPE_RESTFUL,
    BED_TYPE_RESTONIC,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_REVERIE_PAIRLINK,
    BED_TYPE_REVERIE_REMOTE,
    BED_TYPE_RICHMAT_APP,
    BED_TYPE_RICHMAT_APP_SLEEP,
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    BED_TYPE_RICHMAT_EASY_REST,
    BED_TYPE_RIZE,
    BED_TYPE_RIZE_AVIADA,
    BED_TYPE_RIZE_CLARITY_II,
    BED_TYPE_RIZE_CONTEMPO_III,
    BED_TYPE_RIZE_HOME,
    BED_TYPE_RIZE_REMEDY_II,
    BED_TYPE_RMT_RELAX,
    BED_TYPE_ROEWA_LEGACY,
    BED_TYPE_RUIMENGSI_SLEEP,
    BED_TYPE_SEALY_SMART_LIFE,
    BED_TYPE_SECRET_MOTIONBED,
    BED_TYPE_SENSAI,
    BED_TYPE_SERTA_MOTION_SIGNATURE,
    BED_TYPE_SHUDA,
    BED_TYPE_SHUS,
    BED_TYPE_SILVERMOTION,
    BED_TYPE_SIMMONS,
    BED_TYPE_SIMMONS_BLUE,
    BED_TYPE_SIMMONS_PLUS,
    BED_TYPE_SKYE_NIGHTSTAND,
    BED_TYPE_SLEEP_ASSIST_PRO,
    BED_TYPE_SLEEP_SMARTER,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPONE,
    BED_TYPE_SLEEPTRACKER,
    BED_TYPE_SLEEPYS_ELITE_APP,
    BED_TYPE_SMART_BASE,
    BED_TYPE_SMART_BED_LEA,
    BED_TYPE_SMART_LIFE_BASE,
    BED_TYPE_SMATIC,
    BED_TYPE_SOFASIS_HOME,
    BED_TYPE_SOFTIDE_335,
    BED_TYPE_SOLACE,
    BED_TYPE_SOMOS,
    BED_TYPE_SS_SLEEP,
    BED_TYPE_STAGEHANDS,
    BED_TYPE_STAR_ELEVATE,
    BED_TYPE_STARCODE_ABM5_4,
    BED_TYPE_STARCODE_M1X12,
    BED_TYPE_STARCODE_M5X5,
    BED_TYPE_STAWETT_REMOTE,
    BED_TYPE_SUPERIOR_SLEEP,
    BED_TYPE_SUTA_INTRETECH,
    BED_TYPE_SVANE,
    BED_TYPE_SWISS_SENSE,
    BED_TYPE_SYMPHONY,
    BED_TYPE_SYMPHONY_SLEEP,
    BED_TYPE_TEC_MOON,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_TERALIFE,
    BED_TYPE_TITAN_ENSO,
    BED_TYPE_TOPCARE,
    BED_TYPE_TRANQUIL,
    BED_TYPE_UMEC_TBA3,
    BED_TYPE_VIBRADORM_APP,
    BED_TYPE_VINDO,
    BED_TYPE_VITAPUR_RISEPRO,
    BED_TYPE_VIVASLEEP,
    BED_TYPE_VMATBASIC,
    BED_TYPE_WELLNESS_RETREAT,
    BED_TYPE_WHALE_SLEEP,
    BED_TYPE_XPBASE,
    BED_TYPE_YAMADA,
    BED_TYPE_YUNZHIMIAN,
    BED_TYPE_ZINUS,
    BED_TYPE_ZLEEP,
    BED_TYPE_ZSERIES,
    CONF_BLE_DEVICE_NAME,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_HASTENS_RECEIVER_ADDRESS,
    CONF_IFIT_TRANSFORMER_RECEIVER,
    CONF_JEROME_C3_RECEIVER,
    CONF_JIECANG_APP_PROFILE,
    CONF_KAIDI_PRODUCT_ID,
    CONF_KAIDI_ROOM_ID,
    CONF_KAIDI_SOFA_ACU_NO,
    CONF_KAIDI_TARGET_VADDR,
    CONF_KOMFYD_SEATING_RECEIVER,
    CONF_LEGGETT_APP_PROFILE,
    CONF_LEGGETT_GEN2_PRODUCT_ID,
    CONF_LINAK_LA10,
    CONF_M_FIRM_900_RECEIVER,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_OKIN_GATEWAY_RECEIVER,
    CONF_PAIRLINK_HOME_ID,
    CONF_PAIRLINK_HOST_SOURCE,
    CONF_PAIRLINK_PASSWORD_HEX,
    CONF_PAIRLINK_PASSWORD_TEXT,
    CONF_PAIRLINK_ROLE,
    CONF_POWER_BOB_ULTRA_RECEIVER,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_RIZE_AVIADA_RECEIVER,
    CONF_RIZE_CLARITY_II_RECEIVER,
    CONF_RIZE_CONTEMPO_III_RECEIVER,
    CONF_SLEEPTRACKER_FOUNDATION,
    CONF_STARCODE_UI_SELECTOR,
    CONF_VIBRADORM_APP_METADATA,
    CONF_VIBRADORM_APP_PROFILE,
    ERGOMOTION_SYNC_CHOICES,
    KAIDI_VARIANT_FLOYD,
    KEESON_VARIANT_AMERICANSTAR,
    KEESON_VARIANT_AVANTI_BASES,
    KEESON_VARIANT_BEDSENSE_BASES,
    KEESON_VARIANT_CHEERS_REMOTE,
    KEESON_VARIANT_COMFORTFURNITURE,
    KEESON_VARIANT_DYNASTY_BASES,
    KEESON_VARIANT_HEAL_EVERY_NIGHT,
    KEESON_VARIANT_INNOVA,
    KEESON_VARIANT_LEVA_SLEEP,
    KEESON_VARIANT_MAXCOIL_UNA,
    KEESON_VARIANT_MMKDT,
    KEESON_VARIANT_OKIN_COMFORT_BED,
    KEESON_VARIANT_OKIN_SEATING,
    KEESON_VARIANT_ORE_ULTRAMATIC,
    KEESON_VARIANT_PURPLE_PREMIUM,
    KEESON_VARIANT_PURPLE_PREMIUM_PLUS,
    KEESON_VARIANT_SIALIY,
    KEESON_VARIANT_SIMON_LI,
    LEGGETT_VARIANT_OKIN,
    OKIN_CST_VARIANT_NECTAR_MOVE,
    OKIN_GATEWAY_APP_TYPES,
    RICHMAT_MH_BED_TYPES,
    RICHMAT_REMOTE_APPS,
    SOFTIDE_EEBB_BED_TYPES,
    SOLACE_VARIANT_FLEXIREST,
    SOLACE_VARIANT_HOMEKOBO,
    SOLACE_VARIANT_MOTION_FLEX,
    SOLACE_VARIANT_SLEEP_SOPHIE,
    SOLACE_VARIANT_SOPHIE,
    SOLACE_VARIANT_WOOSA,
    STAR_ELEVATE_VARIANT_M1X12,
    SUTA_VARIANT_32337,
)
from .profiles import adaptiq, moteck_tba3, richmat_blbm
from .profiles.ativita import PROFILES as ATIVITA_PROFILES
from .profiles.lp_control import VARIANT as LP_CONTROL_VARIANT
from .profiles.richmat_early import APPS as RICHMAT_EARLY_APPS
from .profiles.richmat_page_apps import APPS as RICHMAT_PAGE_APPS
from .profiles.richmat_remote_apps import APPS as REMOTE_APPS
from .profiles.tec_moon import CONF_TEC_MOON_UNIT_ID


def hidden_generic_fields(bed_type: str | None, variant: str | None) -> frozenset[str]:
    """Return the generic fields no form shows for this profile."""
    from .setup_questions import owned_fields

    return owned_fields(bed_type, variant)


@dataclass(frozen=True, slots=True)
class SideProfile:
    """App settings that belong to one physical bed of a two-address pair."""

    # Shown as {profile} in the "unpair first" error.
    label: str
    # Settings stored for each side that no setup question asks, such as a
    # detected product or values an action saves. Declared questions are added.
    keys: frozenset[str] = frozenset()
    # True when every protocol variant of the bed type is a side's own choice.
    variant_owned: bool = False
    # App routing contracts, independent of how its setup questions are loaded.
    ordered_pair: bool = False
    primary_features: frozenset[str] = frozenset()


_MOTECK_MOTOR_KEYS: Final = frozenset(moteck_tba3.MOTOR_FIELDS.values())


_BY_BED_TYPE: Final[dict[str, SideProfile]] = {
    "taly": SideProfile("Taly Sleep", variant_owned=True),
    "ar_connect": SideProfile("AR Connect", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    "ormatek": SideProfile("OrmatekTechnoSmart", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "dorsal": SideProfile("Dorsal and Roomi", variant_owned=True),
    "berun": SideProfile("BERUN", variant_owned=True),
    BED_TYPE_AUPING: SideProfile("Auping Connect"),
    BED_TYPE_MEDELI: SideProfile("Medeli Smart Bed", frozenset()),
    BED_TYPE_LACE_SMART_BED: SideProfile("Lace Smart Bed", frozenset()),
    BED_TYPE_LEISI: SideProfile("蕾丝智慧睡眠V8", frozenset({CONF_HAS_MASSAGE})),
    BED_TYPE_SOFASIS_HOME: SideProfile("Sofasis Home"),
    BED_TYPE_MOBE_MOTIONBED: SideProfile("MOBE Motion Bed"),
    BED_TYPE_MOK_PLANET: SideProfile("Mok Planet"),
    BED_TYPE_ICTRL_B1: SideProfile("iCtrl B1"),
    BED_TYPE_ICTRL_K1: SideProfile("iCtrlK1"),
    BED_TYPE_ICTRL_X1: SideProfile("iCtrl X1"),
    "nerum": SideProfile("Nerum", variant_owned=True),
    "relax_motion": SideProfile("Relax Motion", variant_owned=True),
    "smartlife": SideProfile("KingKoil Smartlife", frozenset({CONF_PRODUCT_TYPE}), variant_owned=True),
    "king_care": SideProfile("KINGKOIL King Care"),
    "ghostbed_topper": SideProfile("GhostBed Massage Topper"),
    "massage_mattress": SideProfile("Massage Mattress"),
    "sleepyq": SideProfile("SleepyQ (星港智能)"),
    "fangchuibo": SideProfile("纺锤波 (Fangchuibo)"),
    "auto_pilot_2": SideProfile("Auto Pilot 2.0 (Diamond Mattress)"),
    "aireloom_adapt": SideProfile("Aireloom Adapt / React"),
    "ibedflex": SideProfile("iBedFLEX, BlueTec, Rezet and NGmatt", variant_owned=True),
    "airwavy": SideProfile("AirWavy"),
    "cnzxa": SideProfile("众信安智能设备", frozenset({CONF_BLE_DEVICE_NAME})),
    "intex": SideProfile("INTEX Air Mattress Remote", frozenset({CONF_BLE_DEVICE_NAME})),
    "saatva_solaire": SideProfile("Saatva Solaire / Digital Sleep"),
    "smart_mattress_pro": SideProfile("Smart Mattress Pro"),
    "smart_air_bed": SideProfile("Smart Air Bed", frozenset({CONF_BLE_DEVICE_NAME})),
    "smart_zone_bed": SideProfile("Smart Zone Bed"),
    "smartbed": SideProfile("SmartBed", frozenset({CONF_HAS_MASSAGE}), variant_owned=True),
    "aminach": SideProfile("AMINACH Platinum"),
    BED_TYPE_AMINACH_BASIC: SideProfile("AMINACH Basic"),
    BED_TYPE_AMINACH_CONTROL: SideProfile("Aminach Control"),
    BED_TYPE_AEROFLEX: SideProfile("Aeroflex"),
    BED_TYPE_AEROFLEX_BED: SideProfile("Aeroflex Bed"),
    BED_TYPE_MOTECK_BED_CONTROL: SideProfile("Moteck Bed Control"),
    BED_TYPE_MOTECK_TBA5: SideProfile("MOTECK TBA5 / SIGMA BK"),
    BED_TYPE_MOTECK_TBA3: SideProfile("BLE Adapter (MOTECK)", _MOTECK_MOTOR_KEYS),
    BED_TYPE_UMEC_TBA3: SideProfile("UMEC BLE Adapter", _MOTECK_MOTOR_KEYS),
    "ifit": SideProfile("iFit"),
    BED_TYPE_MATTRESS1ST: SideProfile("Mattress1st Remote"),
    BED_TYPE_RIZE_AVIADA: SideProfile(
        "Rize Aviada", frozenset({CONF_RIZE_AVIADA_RECEIVER}),
    ),
    BED_TYPE_RIZE_CONTEMPO_III: SideProfile(
        "Rize Contempo III", frozenset({CONF_RIZE_CONTEMPO_III_RECEIVER}),
    ),
    BED_TYPE_POWER_BOB_ULTRA: SideProfile(
        "Power Bob Ultra", frozenset({CONF_POWER_BOB_ULTRA_RECEIVER}),
    ),
    BED_TYPE_RIZE_CLARITY_II: SideProfile(
        "Rize Clarity II", frozenset({CONF_RIZE_CLARITY_II_RECEIVER}),
    ),
    BED_TYPE_JEROME_C3: SideProfile("Jerome's C3", frozenset({CONF_JEROME_C3_RECEIVER})),
    BED_TYPE_IFIT_TRANSFORMER: SideProfile(
        "iFit Transformer", frozenset({CONF_IFIT_TRANSFORMER_RECEIVER}),
    ),
    "easyctrl": SideProfile("EasyCtrl"),
    BED_TYPE_HOMELINK: SideProfile("HomeLink"),
    BED_TYPE_CHEERS_SMART_BED: SideProfile("CHEERS Smart Bed", variant_owned=True),
    "cheerssleep": SideProfile("CheersSleep"),
    BED_TYPE_RMT_RELAX: SideProfile("RMT-Relax", variant_owned=True),
    BED_TYPE_CHEERS_RELAX: SideProfile("CHEERS Z series (BG200 and BH200)", variant_owned=True),
    BED_TYPE_GERBRSI: SideProfile("GERBRSI / Sofaland", variant_owned=True),
    BED_TYPE_ENWO: SideProfile("Enwo", variant_owned=True),
    "askona": SideProfile("Askona model", variant_owned=True),
    "enso": SideProfile("Enso Remote", frozenset({CONF_MOTOR_COUNT})),
    BED_TYPE_TEMPUR_CHINA: SideProfile("Tempur China"),
    BED_TYPE_TITAN_ENSO: SideProfile("Titan by Enso"),
    BED_TYPE_GMMOTORS_302: SideProfile(
        "Germany Motions GM Bed Control 3.0.2", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True,
    ),
    BED_TYPE_ENSO2: SideProfile(
        "ENSO Sleep Control", frozenset({CONF_BLE_DEVICE_NAME}),
        variant_owned=True,
    ),
    "sealy_posturematic": SideProfile("Sealy Posturematic", frozenset({CONF_MOTOR_COUNT})),
    "agingplace": SideProfile("Aging in Place / Dawn House"),
    "ergo_wellness": SideProfile("Ergo Wellness"),
    "sleep_assistant": SideProfile("Sleep Assist"),
    BED_TYPE_WELLNESS_RETREAT: SideProfile("Wellness Retreat"),
    BED_TYPE_SMART_LIFE_BASE: SideProfile("Smart Life Base"),
    BED_TYPE_AXIS: SideProfile("Axis Adjustable Base"),
    BED_TYPE_ERGOMOTION_SYNC: SideProfile(
        "Ergomotion Sync",
        frozenset({CONF_BLE_DEVICE_NAME, CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_HAS_LIGHT}),
        variant_owned=True,
    ),
    BED_TYPE_SLEEP_ASSIST_PRO: SideProfile("Sleep Assist Pro"),
    BED_TYPE_SEALY_SMART_LIFE: SideProfile("Sealy Smart Life China"),
    "onlysnore": SideProfile("Snore Monitor"),
    "smart_sleep": SideProfile("OKIN Smart Sleep", variant_owned=True),
    "bedtech": SideProfile("BedTech model", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    "gmmotor": SideProfile("GM Control product", frozenset({CONF_BLE_DEVICE_NAME})),
    "gmmotor_sleep_mm": SideProfile("GM Control MM sleep module"),
    "gmmotor_sleep_sxb": SideProfile("GM Control SXB sleep module"),
    BED_TYPE_LEVA: SideProfile(
        "Leva Bed Remote", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True
    ),
    **dict.fromkeys(OKIN_GATEWAY_APP_TYPES, SideProfile(
        "DewertOkin app layout",
        frozenset({CONF_OKIN_GATEWAY_RECEIVER, CONF_MOTOR_COUNT}),
        variant_owned=True,
    )),
    BED_TYPE_HASTENS: SideProfile(
        "Hästens remote", frozenset({CONF_HASTENS_RECEIVER_ADDRESS}), variant_owned=True
    ),
    BED_TYPE_DAUPHIN: SideProfile("DAUPHIN SMART CONTROL", variant_owned=True),
    BED_TYPE_DEWERT_SMART_REMOTE: SideProfile(
        "DEWERT smart remote", frozenset({CONF_MOTOR_COUNT}),
        variant_owned=True,
    ),
    BED_TYPE_AI_MATTRESS: SideProfile("AI MATTRESS"),
    BED_TYPE_SENSAI: SideProfile("TSC SensAI Mattress"),
    BED_TYPE_LOWRIDER: SideProfile("LowRider"),
    BED_TYPE_KINGTRONIC: SideProfile("iFLEX Remote"),
    BED_TYPE_POWER_BOB_PLUS: SideProfile("Power Bob Plus"),
    BED_TYPE_SLEEP_SMARTER: SideProfile("Sleep Smarter"),
    BED_TYPE_LUNA: SideProfile("智眠Luna", variant_owned=True),
    BED_TYPE_HILDING_ANDERS: SideProfile("HILDING ANDERS app"),
    "sven": SideProfile("Sven & Son", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    "roewa": SideProfile("RÖWA Fernbedienung", variant_owned=True),
    BED_TYPE_FROLI_REMOTE: SideProfile("Froli remote", variant_owned=True),
    BED_TYPE_M_FIRM_900: SideProfile(
        "M-Firm 900", frozenset({CONF_M_FIRM_900_RECEIVER}),
    ),
    BED_TYPE_ROEWA_LEGACY: SideProfile("RÖWA remote", variant_owned=True),
    "avek": SideProfile("AVEK Ergo System"),
    "bryte": SideProfile("Bryte Balance", frozenset({CONF_PRODUCT_TYPE, "bryte_serial"})),
    "bryte_sleep": SideProfile("BRYTE Bed & Sleep Service"),
    BED_TYPE_NEUMA: SideProfile("Neuma By Duroflex"),
    BED_TYPE_EMMA_MOTION: SideProfile("Emma Remote Control"),
    BED_TYPE_SMATIC: SideProfile("S-Matic 2.0"),
    BED_TYPE_TERALIFE: SideProfile("Teralife"),
    BED_TYPE_TEC_MOON: SideProfile("TEC MOON / Shindo", frozenset({CONF_TEC_MOON_UNIT_ID})),
    "active_sleep": SideProfile("Active Sleep"),
    BED_TYPE_LANGJUE: SideProfile(
        "Langjue bed app",
        frozenset({CONF_BLE_DEVICE_NAME}),
        variant_owned=True,
    ),
    BED_TYPE_CHEERS_SMART_BUTLER: SideProfile("CHEERS Smart Butler"),
    BED_TYPE_CHEERS_Z_SERIES: SideProfile(
        "CHEERS Z series (Z007 to Z009)", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}),
    ),
    BED_TYPE_NOWSLEEP: SideProfile("Nowsleep"),
    BED_TYPE_WHALE_SLEEP: SideProfile("whaleSLEEP"),
    BED_TYPE_SS_SLEEP: SideProfile(
        "SS-Sleep", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}),
    ),
    BED_TYPE_INNOVA_SLEEP: SideProfile("INNOVA Sleep System", frozenset({CONF_MOTOR_COUNT})),
    BED_TYPE_M_MOTION: SideProfile("M-Motion Bed", frozenset({CONF_MOTOR_COUNT})),
    BED_TYPE_SECRET_MOTIONBED: SideProfile("Secret Motion Bed"),
    BED_TYPE_ZINUS: SideProfile("Zinus智能", variant_owned=True),
    BED_TYPE_OKIN_REMOTE_BTS: SideProfile(
        "OKIN smart remote (DewertOkin)", frozenset({CONF_MOTOR_COUNT}), variant_owned=True,
    ),
    BED_TYPE_BEVMARKS: SideProfile("Bevmarks", frozenset({CONF_HAS_MASSAGE})),
    BED_TYPE_BEDFLEX: SideProfile("BedFlex"),
    BED_TYPE_DIAMOND_MATTRESS: SideProfile("Diamond Mattress", frozenset({CONF_HAS_MASSAGE})),
    BED_TYPE_GHOSTBED: SideProfile("GhostBed", frozenset({CONF_HAS_LIGHT})),
    BED_TYPE_FLEXISPOT: SideProfile("Flexispot", frozenset({CONF_HAS_LIGHT})),
    BED_TYPE_LINX: SideProfile("Linx", variant_owned=True),
    BED_TYPE_AMBIENT: SideProfile("M3 Ambient", variant_owned=True),
    BED_TYPE_VINDO: SideProfile("Vindö"),
    BED_TYPE_SYMPHONY_SLEEP: SideProfile("Symphony Sleep", variant_owned=True),
    BED_TYPE_JALON_BED: SideProfile("OkinComfortBed Ⅱ"),
    BED_TYPE_ORTHO_FALCON: SideProfile("Ortho Falcon (older)"),
    BED_TYPE_ORTHO_FALCON_102: SideProfile("Ortho Falcon"),
    BED_TYPE_ORTHO_TITAN: SideProfile("Ortho Titan"),
    BED_TYPE_ORTHO_TITAN_10: SideProfile("Ortho Titan (older)"),
    BED_TYPE_SYMPHONY: SideProfile("Symphony Sleep Sense", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_BF: SideProfile("BF"),
    BED_TYPE_CHERISH: SideProfile("Cherish"),
    "tempur_curve": SideProfile("Tempur Curve"),
    "qplus_app": SideProfile("Q-Plus Adjustable Remote"),
    "members_mark": SideProfile("Member's Mark Base Remote"),
    "serta_mp_remote": SideProfile("Serta MP Remote"),
    "omazz_adjusto_iii": SideProfile("Omazz Adjusto III"),
    "ergomotion_app": SideProfile("Ergomotion (app)"),
    "ergomotion_4": SideProfile("Ergomotion 4.0", frozenset({CONF_BLE_DEVICE_NAME})),
    "row_control": SideProfile("ROW Control"),
    "ergo_slim": SideProfile("Ergo Slim"),
    "tempur_au": SideProfile("TEMPUR AU"),
    "lotus_slimflex": SideProfile("Lotus Slimflex III"),
    "emmas_remote": SideProfile("Emmas Remote"),
    "scott_living": SideProfile("Scott Living", frozenset({CONF_MOTOR_COUNT, CONF_BLE_DEVICE_NAME})),
    "casper_base": SideProfile("Casper Base product", variant_owned=True),
    "ronco_motion": SideProfile("Ronco Motion layout", variant_owned=True),
    "hush_base": SideProfile("Hush Base product", variant_owned=True),
    "silksnow": SideProfile("Silk & Snow product", variant_owned=True),
    "luuna": SideProfile("Luuna + product", variant_owned=True),
    "myisense": SideProfile("myisense", variant_owned=True),
    "ahb_mybed": SideProfile("AHB MyBed"),
    "air_pedic": SideProfile("Air-Pedic Adjustable Air Bed", variant_owned=True),
    "kingsdown": SideProfile("Kingsdown SleepSmart", variant_owned=True),
    "mianchong_sleep": SideProfile(
        "Mianchong Sleep", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True
    ),
    "instant_comfort": SideProfile("Instant Comfort", variant_owned=True),
    "personal_comfort": SideProfile("Personal Comfort", variant_owned=True),
    "mline": SideProfile("M Line protocol and layout", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "meise_motion": SideProfile("meise.motion", frozenset({CONF_MOTOR_COUNT})),
    "sinca_comfort": SideProfile(
        "Sinca Comfort Bed", frozenset({CONF_BLE_DEVICE_NAME, CONF_MOTOR_COUNT}), variant_owned=True
    ),
    "ai_bed": SideProfile("AI Bed", variant_owned=True),
    BED_TYPE_MPE_V2: SideProfile("MPE Smart Bedding", variant_owned=True),
    "suta": SideProfile("SUTA Smart Home name-selected layout"),
    BED_TYPE_STAGEHANDS: SideProfile(
        "Stagehands",
        frozenset({CONF_BLE_DEVICE_NAME}),
        variant_owned=True,
    ),
    BED_TYPE_SUTA_INTRETECH: SideProfile(
        "SUTA (Intretech) app",
        frozenset({CONF_BLE_DEVICE_NAME}),
        variant_owned=True,
    ),
    "suta_king_koil": SideProfile("King Koil SUTA app"),
    "intellibed": SideProfile("Intellibed remote", variant_owned=True),
    "powersbedding": SideProfile("PowersBedding", frozenset({CONF_BLE_DEVICE_NAME})),
    "hestia_motion": SideProfile("Hestia Motion"),
    BED_TYPE_COMFORTBASE_ORE: SideProfile("ComfortBase model", frozenset({CONF_HAS_LIGHT})),
    "truemotion": SideProfile("trueMotion Bluetooth name"),
    "luniosmart": SideProfile("Lunio Smart+", frozenset()),
    "sleep_evolution": SideProfile("SleepEvolution", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "wsilver_legacy": SideProfile("W.Silver Products (older)", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "gmcontrol": SideProfile("GM Bed Control", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "zero_g": SideProfile("ZERO G", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "mlily_legacy": SideProfile("MLILY 3.3.5", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "rmcontrol_legacy": SideProfile("RMControl 5", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    "thrivesleep": SideProfile("Thrive Sleep product", variant_owned=True),
    "super_colchones": SideProfile("Super Colchones product", variant_owned=True),
    BED_TYPE_ADAPTIQ: SideProfile("Adaptiq Sleep"),
    "ergobq": SideProfile("ErgoBQ BED", frozenset({CONF_MOTOR_COUNT})),
    "sonicsleep": SideProfile("SonicSleep", frozenset({"product_type"})),
    "casper_sleep_mm": SideProfile("Casper Base MM sensor"),
    "casper_sleep_sxb": SideProfile("Casper Base SXB sensor"),
    "hush_sleep_mm": SideProfile("Hush Base MM sensor"),
    "hush_sleep_sxb": SideProfile("Hush Base SXB sensor"),
    # The layout, handset or control box decides one side's massage (#787).
    BED_TYPE_COMFORT_ENHANCEMENTS: SideProfile(
        "Comfort Enhancements", frozenset({CONF_HAS_MASSAGE}), variant_owned=True
    ),
    BED_TYPE_GALAXY: SideProfile("Galaxy Bed Control", variant_owned=True),
    **{app: SideProfile(REMOTE_APPS[app].name, variant_owned=True) for app in RICHMAT_REMOTE_APPS},
    BED_TYPE_GOODVIBE: SideProfile("Good Vibe Sleep", variant_owned=True),
    BED_TYPE_MLILY: SideProfile("MLILY Control", variant_owned=True),
    "majestichome": SideProfile("Majestic Home", variant_owned=True),
    BED_TYPE_OKIMIKI: SideProfile("Okimiki product", variant_owned=True),
    BED_TYPE_LIKIMIO: SideProfile("Likimio", variant_owned=True),
    BED_TYPE_XPBASE: SideProfile("+XP BASE", frozenset(), variant_owned=True),
    BED_TYPE_NORDIC_ERGO: SideProfile("Nordic-Ergo", frozenset({CONF_HAS_MASSAGE}), variant_owned=True),
    "progressive_sleep": SideProfile(
        "Progressive Sleep", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})
    ),
    BED_TYPE_AVANTI_MOTION: SideProfile(
        "Avanti Motion", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_HAS_LIGHT}), variant_owned=True
    ),
    BED_TYPE_NEOMOTION: SideProfile(
        "NeomotionF", frozenset({CONF_MOTOR_COUNT}), variant_owned=True
    ),
    BED_TYPE_VITAPUR_RISEPRO: SideProfile(
        "Vitapur RisePro", frozenset({CONF_MOTOR_COUNT}), variant_owned=True
    ),
    BED_TYPE_DREAM_MOTION: SideProfile(
        "Dream Motion 2", frozenset({CONF_MOTOR_COUNT}), variant_owned=True
    ),
    BED_TYPE_DREAM_COMFORT: SideProfile(
        "Dream Comfort", frozenset({CONF_MOTOR_COUNT}), variant_owned=True
    ),
    BED_TYPE_DREAM_RELAX: SideProfile(
        "Dream Relax", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_HAS_LIGHT}), variant_owned=True
    ),
    BED_TYPE_SMART_BED_LEA: SideProfile(
        "Smart Bed or Smart Bed LEA", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_HAS_LIGHT}), variant_owned=True
    ),
    BED_TYPE_DUROFLEX_WAVE: SideProfile(
        "Duroflex Wave", frozenset({CONF_MOTOR_COUNT}), variant_owned=True
    ),
    "dreamotion_smart": SideProfile("Dreamotion Smart", frozenset()),
    BED_TYPE_FLEXX_LINK: SideProfile("FLEXX LINK", variant_owned=True),
    "flexx_motion": SideProfile("Flexx Motion", frozenset(), variant_owned=True),
    "awmotion": SideProfile("AW MOTION", frozenset(), variant_owned=True),
    "muuegm": SideProfile("MUUEGM", variant_owned=True),
    "dreamsense": SideProfile("Dream Sense Bed", frozenset({CONF_PRODUCT_TYPE}), variant_owned=True),
    "saatva": SideProfile("Saatva", frozenset({CONF_PRODUCT_TYPE}), variant_owned=True),
    "bobpowerbase": SideProfile("Power Bob Base", variant_owned=True),
    BED_TYPE_MLILY0: SideProfile("MLILY", variant_owned=True),
    BED_TYPE_MLILY_CLASSIC: SideProfile("MLILY (older)", variant_owned=True),
    BED_TYPE_MLILY_REMOTE: SideProfile("MLILY Remote", variant_owned=True),
    BED_TYPE_RICHMAT_CLASSIC_APPS: SideProfile("Classic Richmat apps", variant_owned=True),
    "bedgear": SideProfile("Bedgear"),
    "l2motion": SideProfile("L2 Motion"),
    BED_TYPE_ERGOBED: SideProfile("ErgoBed Control"),
    BED_TYPE_ADJUSTABLE_LIFT_BED: SideProfile("Adjustable Lift Bed"),
    BED_TYPE_MOODBASE: SideProfile("MoodBase"),
    BED_TYPE_VIVASLEEP: SideProfile("VivaSleep"),
    BED_TYPE_HOLLYWOOD_DREAMS: SideProfile("Dreams by Hollywood"),
    BED_TYPE_MOTOMOTION: SideProfile("MotoMotion"),
    BED_TYPE_MOTOSLEEP: SideProfile("MotoSleep / Power Bob", frozenset({CONF_BLE_DEVICE_NAME})),
    BED_TYPE_SMART_BASE: SideProfile("Smart Base", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})),
    BED_TYPE_BEDTECH_BED_CONTROL: SideProfile(
        "Bedtech Bed Control", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}),
    ),
    BED_TYPE_RICHMAT_EASY_REST: SideProfile(
        "Richmat Easy Rest", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}),
    ),
    BED_TYPE_PURELY_SLEEP: SideProfile("Purely Sleep", variant_owned=True),
    BED_TYPE_COMFORT_BED: SideProfile("Comfort Bed (ComfortCareBed)", frozenset({CONF_PRODUCT_TYPE})),
    BED_TYPE_AVOCADO_2: SideProfile("Avocado 2.0", variant_owned=True),
    BED_TYPE_AVOCADO_PLUS: SideProfile("Avocado Adjustable Base (Plus)"),
    BED_TYPE_ATLAS_LIFT: SideProfile("Atlas Lift (Cama Lift)"),
    BED_TYPE_TOPCARE: SideProfile("TOP CARE"),
    BED_TYPE_HJBED: SideProfile("HJBed", variant_owned=True),
    BED_TYPE_JALON: SideProfile("OkinComfortBed II", frozenset({CONF_BLE_DEVICE_NAME})),
    BED_TYPE_RESTONIC: SideProfile("Restonic", variant_owned=True),
    "konfurt": SideProfile("KONFURT", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    "ergosportive": SideProfile("ErgoSportive", frozenset({CONF_MOTOR_COUNT}), variant_owned=True),
    BED_TYPE_ERGOGUEST: SideProfile("ErgoGuest"),
    "softide": SideProfile("Softide", frozenset({CONF_MOTOR_COUNT}), variant_owned=True),
    BED_TYPE_SOFTIDE_335: SideProfile("Softide (舒福德)", variant_owned=True),
    **dict.fromkeys(SOFTIDE_EEBB_BED_TYPES, SideProfile("Softide remote")),
    "kingkoil": SideProfile("King Koil Bed", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    BED_TYPE_DUNLOPILLO: SideProfile("Dunlopillo Remote", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    BED_TYPE_DUNLOPILLO_OFFLINE: SideProfile(
        "Dunlopillo", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})
    ),
    BED_TYPE_COSYWORLD: SideProfile("Cosyworld Smart Control", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})),
    BED_TYPE_JUNASLEEP: SideProfile("JunaSleep", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_MOVITA: SideProfile("Movita AI-1000", frozenset({CONF_MOTOR_COUNT}), variant_owned=True),
    BED_TYPE_SOMOS: SideProfile("Somos", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    BED_TYPE_DYNASTY_BASE_A: SideProfile("Dynasty Base A", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    BED_TYPE_COMFORTBASE: SideProfile("ComfortBaseForBluetooth", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    BED_TYPE_JEROME_ADJUSTABLE_BASE: SideProfile("Jerome's Adjustable Base", variant_owned=True),
    BED_TYPE_MYSIDE: SideProfile("My Side", variant_owned=True),
    BED_TYPE_RICHMAT_APP: SideProfile("Richmat", variant_owned=True),
    BED_TYPE_RICHMAT_APP_SLEEP: SideProfile("Richmat sleep session", variant_owned=True),
    BED_TYPE_GLIDEAWAY_MOTION: SideProfile("Glideaway Motion", variant_owned=True),
    BED_TYPE_ISLEEP: SideProfile("ISleep"),
    BED_TYPE_KOMFYD: SideProfile("KomfyD"),
    BED_TYPE_COMFYDS: SideProfile("ComfyDS"),
    "smart_comfort_synargy": SideProfile("Smart Comfort by SYNARGY"),
    "smart_comfort_synergy": SideProfile("Smart Comfort"),
    BED_TYPE_RIZE: SideProfile("Rize Beds"),
    BED_TYPE_QMS_TRIMIX: SideProfile("Adjustable bed (QMS / Tri-mix)", variant_owned=True),
    BED_TYPE_BEDSENSE: SideProfile("BedSense", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_CARESSE_LIMOSS: SideProfile("Caresse (Limoss)"),
    BED_TYPE_STAWETT_REMOTE: SideProfile("stawett Remote and PM Control"),
    BED_TYPE_FSM_RELAX: SideProfile("FSM Relax"),
    BED_TYPE_LIMOSS_REMOTE: SideProfile("Limoss Remote"),
    BED_TYPE_BANVILLE: SideProfile("BANVILLE SMART CONTROL", variant_owned=True),
    BED_TYPE_CALMA: SideProfile("Calma"),
    BED_TYPE_FLEXSTEEL_PULSE: SideProfile("Flexsteel Pulse", frozenset({CONF_BLE_DEVICE_NAME})),
    BED_TYPE_DANDY_HOME: SideProfile("DANDY HOME"),
    BED_TYPE_FURNIMOVE: SideProfile("FurniMove", frozenset({CONF_HAS_MASSAGE})),
    BED_TYPE_SILVERMOTION: SideProfile("SILVERmotion Android"),
    BED_TYPE_LOGICDATA_APP: SideProfile("Logicdata bed app"),
    # The family step picks the app, so no question asks its key.
    BED_TYPE_JIECANG_APP: SideProfile(
        "Jiecang / Comfort Motion app",
        frozenset({CONF_JIECANG_APP_PROFILE}),
    ),
    BED_TYPE_MALOUF_APP: SideProfile("Malouf / Lucid app"),
    BED_TYPE_LEGGETT_GEN2: SideProfile("LP Control Gen2", frozenset({CONF_LEGGETT_GEN2_PRODUCT_ID})),
    BED_TYPE_LEGGETT_LP_LEGACY: SideProfile("L&P Adjustable Base app (older)"),
    BED_TYPE_LP_COMFORT: SideProfile("LP Comfort", frozenset({CONF_PRODUCT_TYPE})),
    BED_TYPE_LEGGETT_OKIN: SideProfile(
        "Leggett & Platt app", frozenset({CONF_LEGGETT_APP_PROFILE})
    ),
    BED_TYPE_DOUBLESLEEP: SideProfile("OKIN SleepEase"),
    # Older setups saved the app's foundation size; it stays this profile's to drop.
    BED_TYPE_SLEEPTRACKER: SideProfile(
        "Sleeptracker Smart Bed", frozenset({CONF_SLEEPTRACKER_FOUNDATION})
    ),
    BED_TYPE_SLEEPYS_ELITE_APP: SideProfile("Sleepy's Elite app", frozenset({CONF_HAS_MASSAGE})),
    BED_TYPE_MOTION_BED: SideProfile("Motion Bed"),
    BED_TYPE_ELECTROBED: SideProfile("ELECTROBED", frozenset({CONF_BLE_DEVICE_NAME})),
    # The command selector's change sets the app's UI selector.
    BED_TYPE_STARCODE_ABM5_4: SideProfile("AdjustableM5X4", frozenset({CONF_STARCODE_UI_SELECTOR})),
    BED_TYPE_STARCODE_M5X5: SideProfile("AdjustableM5X5"),
    BED_TYPE_STARCODE_M1X12: SideProfile("Adjustable Comfort M1X12"),
    BED_TYPE_SLEEP_SPA: SideProfile("Sleep Spa Technology", variant_owned=True),
    BED_TYPE_VIBRADORM_APP: SideProfile("Vibradorm app", frozenset({CONF_VIBRADORM_APP_PROFILE})),
    BED_TYPE_VMATBASIC: SideProfile("V-MAT Basic"),
    BED_TYPE_ALYA: SideProfile("Alya Smart Furnishing", variant_owned=True),
    BED_TYPE_ESHINE_OKIN: SideProfile("eShine E2000/E3000/E3100/E3101G/E5000", variant_owned=True),
    "motionflex": SideProfile("MotionFlex", variant_owned=True),
    BED_TYPE_ESHINE: SideProfile("Eshine E6000"),
    BED_TYPE_JOBS: SideProfile("JobsAI", variant_owned=True),
    BED_TYPE_TRANQUIL: SideProfile("Tranquil"),
    BED_TYPE_RESTFUL: SideProfile("Restful"),
    BED_TYPE_CUSTOMATIC_DEMO: SideProfile("Independence"),
    BED_TYPE_RIZE_REMEDY_II: SideProfile("Rize Remedy II"),
    BED_TYPE_ZSERIES: SideProfile("Customatic Z-Series", variant_owned=True),
    BED_TYPE_ADJUSTAMATTRESS: SideProfile("AdjustaMattress", variant_owned=True),
    BED_TYPE_ADJUSTABLE_BED: SideProfile("Adjustable bed", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_ADJUSTABLE_LUMBAR: SideProfile("Adjustable bed (Lumbar)", variant_owned=True),
    BED_TYPE_SUPERIOR_SLEEP: SideProfile("Superior Sleep product", variant_owned=True),
    BED_TYPE_RIZE_HOME: SideProfile("Rize Home product", variant_owned=True),
    BED_TYPE_FLEX_REMOTE: SideProfile("Flex Remote"),
    BED_TYPE_AIRELOOM_REMOTE: SideProfile("Aireloom Remote"),
    **{key: SideProfile(profile.name) for key, profile in ATIVITA_PROFILES.items()},
    BED_TYPE_OKIN_MOTIONBED: SideProfile("OKIN Motion Bed"),
    BED_TYPE_OKIMATTMOTION: SideProfile("OkimattMotion"),
    BED_TYPE_COMFORT_ENHANCEMENT3: SideProfile("Comfort Enhancement 3", variant_owned=True),
    BED_TYPE_AMADA: SideProfile("Amada Smart"),
    BED_TYPE_N32_MOTION_BED: SideProfile("N32 Motion Bed"),
    BED_TYPE_SHUDA: SideProfile("Shuda"),
    BED_TYPE_MINDCLOUD: SideProfile("智慧云", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_CISLEEP: SideProfile("CISleep", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_YUNZHIMIAN: SideProfile("云智眠3.0", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_LDFY: SideProfile("乐德飞翼", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True),
    BED_TYPE_FITBED: SideProfile("FitBed", variant_owned=True),
    BED_TYPE_GLAMOUR_SMART_BED: SideProfile("Smart Bed (Glamour)", variant_owned=True),
    BED_TYPE_MLS_SLEEP: SideProfile("MLS Sleep", variant_owned=True),
    BED_TYPE_RUIMENGSI_SLEEP: SideProfile("瑞梦思Sleep", variant_owned=True),
    BED_TYPE_HEKA: SideProfile("HEKA", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    BED_TYPE_ZLEEP: SideProfile("ZLEEP AI", variant_owned=True),
    BED_TYPE_SLEEPONE: SideProfile("SLEEPONE AI / SE SLEEP", variant_owned=True),
    BED_TYPE_SHUS: SideProfile("SHUS"),
    BED_TYPE_RESIDENT: SideProfile("Resident Adjustable Base"),
    "mattresspoint": SideProfile("MattressPoint", variant_owned=True),
    "sleeptime": SideProfile("Sleeptime", variant_owned=True),
    "sleeptone": SideProfile("Sleeptone", variant_owned=True),
    BED_TYPE_MORPHEUS: SideProfile("Morpheus Bed"),
    "ultramatic_smart_bed": SideProfile("Ultramatic Smart Bed"),
    BED_TYPE_YAMADA: SideProfile("アシステック / Yamada", variant_owned=True),
    BED_TYPE_BETTERLIVING2: SideProfile("BetterLiving2", variant_owned=True),
    "meisemobell": SideProfile("Meisemobell", variant_owned=True),
    BED_TYPE_MINAMOTO: SideProfile("Minamoto Bed", variant_owned=True),
    BED_TYPE_SIMMONS: SideProfile("SIMMONS", variant_owned=True),
    BED_TYPE_SIMMONS_BLUE: SideProfile("Simmons Blue"),
    BED_TYPE_LACLOUD_PHARAOH: SideProfile("LACLOUD Pharaoh"),
    BED_TYPE_SIMMONS_PLUS: SideProfile(
        "SIMMONS+ / SIMMONS HK", frozenset({CONF_BLE_DEVICE_NAME}), variant_owned=True
    ),
    BED_TYPE_BEST_MATTRESS_POWER: SideProfile("Best Mattress Power Base", variant_owned=True),
    **dict.fromkeys(RICHMAT_MH_BED_TYPES, SideProfile("Richmat app model", variant_owned=True)),
    "richmat_sleep_receiver": SideProfile("Richmat sleep receiver app", variant_owned=True),
    BED_TYPE_REMACRO: SideProfile("Remacro app", variant_owned=True),
    # The model sets the motors and massage; the model and angle sensing are asked.
    BED_TYPE_REVERIE: SideProfile("Reverie", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})),
    BED_TYPE_REVERIE_REMOTE: SideProfile("Reverie Remote"),
    BED_TYPE_SERTA_MOTION_SIGNATURE: SideProfile("Serta Motion Signature and America's Sleep Specialists"),
    # The model sets the motors and massage; the model and angle sensing are asked.
    BED_TYPE_REVERIE_NIGHTSTAND: SideProfile("Reverie Nightstand", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})),
    BED_TYPE_PURPLE_POWERBASE: SideProfile("Purple Powerbase", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})),
    BED_TYPE_SKYE_NIGHTSTAND: SideProfile("Skye Nightstand", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})),
    BED_TYPE_REVERIE_PAIRLINK: SideProfile(
        "Reverie Pairlink R510L / Harmoniq",
        frozenset(
            {
                CONF_PROTOCOL_VARIANT,
                CONF_PAIRLINK_ROLE,
                CONF_PAIRLINK_HOST_SOURCE,
                CONF_PAIRLINK_HOME_ID,
                CONF_PAIRLINK_PASSWORD_TEXT,
                CONF_PAIRLINK_PASSWORD_HEX,
                CONF_DISABLE_ANGLE_SENSING,
            }
        ),
    ),
    BED_TYPE_SVANE: SideProfile("Svane Remote", variant_owned=True),
    BED_TYPE_SWISS_SENSE: SideProfile("Spirit Adaptix / Swiss Sense"),
    BED_TYPE_OCTO_INTELLIGENT_HOME: SideProfile("OCTO-Intelligent Home"),
    BED_TYPE_PMT: SideProfile("PMT", frozenset({CONF_MOTOR_COUNT})),
}
_BY_VARIANT: Final[dict[tuple[str, str], SideProfile]] = {
    (BED_TYPE_ADAPTIQ, ADAPTIQ_VARIANT_V2): SideProfile(adaptiq.V2_LABEL, variant_owned=True),
    ("suta", SUTA_VARIANT_32337): SideProfile("SUTA Smart Home app (3.23.37)", variant_owned=True),
    (BED_TYPE_RICHMAT_CLASSIC_APPS, richmat_blbm.APP): SideProfile(
        richmat_blbm.NAME, variant_owned=True,
    ),
    (BED_TYPE_RICHMAT_CLASSIC_APPS, "innova2"): SideProfile("Innova Control", variant_owned=True),
    (BED_TYPE_RICHMAT_CLASSIC_APPS, "homezone"): SideProfile(
        "Home Zone Adjustable", variant_owned=True
    ),
    (BED_TYPE_RICHMAT_CLASSIC_APPS, "svenson"): SideProfile("SVEN & SON (older)", variant_owned=True),
    **{
        (BED_TYPE_RICHMAT_CLASSIC_APPS, app): SideProfile(profile.name, variant_owned=True)
        for app, profile in RICHMAT_EARLY_APPS.items()
    },
    ("linak", "carpe_diem"): SideProfile("Carpe Diem Beds", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}), variant_owned=True),
    ("linak", "iloom"): SideProfile("iloom bed control"),
    ("linak", "aa_control_my_bed"): SideProfile(
        "AA Control My Bed", ordered_pair=True,
        primary_features=frozenset({"favorites", "alarm"}),
    ),
    ("linak", "tempur_relax"): SideProfile(
        "Tempur Relax Control", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}),
        variant_owned=True, ordered_pair=True,
        primary_features=frozenset({"favorites", "massage", "alarm", "automatic_drive", "reset"}),
    ),
    ("linak", "bed_control_6_2"): SideProfile(
        "Bed Control 6.2", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_LINAK_LA10}),
        variant_owned=True, ordered_pair=True,
        primary_features=frozenset({"favorites", "alarm", "home"}),
    ),
    **{
        (BED_TYPE_RICHMAT_CLASSIC_APPS, app): SideProfile(profile.name, variant_owned=True)
        for app, profile in RICHMAT_PAGE_APPS.items()
    },
    (BED_TYPE_RICHMAT_CLASSIC_APPS, "maxprime"): SideProfile(
        "Maxprime layout", variant_owned=True
    ),
    (BED_TYPE_STAR_ELEVATE, STAR_ELEVATE_VARIANT_M1X12): SideProfile(
        "Adjustable Comfort M1X12 Elevate lift", frozenset({CONF_PROTOCOL_VARIANT})
    ),
    (BED_TYPE_KAIDI, KAIDI_VARIANT_FLOYD): SideProfile(
        "Floyd Home", frozenset({CONF_KAIDI_ROOM_ID, CONF_KAIDI_TARGET_VADDR,
                                 CONF_KAIDI_PRODUCT_ID, CONF_KAIDI_SOFA_ACU_NO}),
    ),
    (BED_TYPE_SOLACE, SOLACE_VARIANT_MOTION_FLEX): SideProfile("Sealy MotionFlex"),
    (BED_TYPE_SOLACE, SOLACE_VARIANT_HOMEKOBO): SideProfile("HomeKobo"),
    (BED_TYPE_SOLACE, SOLACE_VARIANT_WOOSA): SideProfile("Woosa Sleep"),
    (BED_TYPE_SOLACE, SOLACE_VARIANT_SOPHIE): SideProfile("Sophie"),
    (BED_TYPE_SOLACE, SOLACE_VARIANT_SLEEP_SOPHIE): SideProfile("Sleep Sophie"),
    (BED_TYPE_SOLACE, SOLACE_VARIANT_FLEXIREST): SideProfile("Sealy FlexiRest"),
    (BED_TYPE_RICHMAT_CLASSIC_APPS, "tss_remote"): SideProfile(
        "TSS Remote", variant_owned=True
    ),
    (BED_TYPE_RICHMAT_CLASSIC_APPS, "dreamlab2"): SideProfile(
        "Dreamlab Control", variant_owned=True
    ),
    (BED_TYPE_OKIN_CST, OKIN_CST_VARIANT_NECTAR_MOVE): SideProfile("Nectar Move"),
    # Saved before schema 5.11; the migration steps read a side as it was read then.
    (BED_TYPE_LEGGETT_PLATT, LEGGETT_VARIANT_OKIN): SideProfile(
        "Leggett & Platt app", frozenset({CONF_LEGGETT_APP_PROFILE})
    ),
    # LP Control on the MlRM receiver: each side answers its own setup questions.
    (BED_TYPE_LEGGETT_WILINKE, LP_CONTROL_VARIANT): SideProfile("LP Control app"),
    (BED_TYPE_KEESON, KEESON_VARIANT_SIMON_LI): SideProfile("Simon Li"),
    (BED_TYPE_KEESON, KEESON_VARIANT_PURPLE_PREMIUM): SideProfile(
        "Purple Smart Base Premium", frozenset({CONF_MOTOR_COUNT}),
    ),
    (BED_TYPE_KEESON, KEESON_VARIANT_PURPLE_PREMIUM_PLUS): SideProfile(
        "Purple Smart Base Premium Plus", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE}),
    ),
    # The motor count picks the Healing 6/7/8 product of one receiver.
    (BED_TYPE_KEESON, KEESON_VARIANT_HEAL_EVERY_NIGHT): SideProfile(
        "Heal Every Night", frozenset({CONF_MOTOR_COUNT})
    ),
    (BED_TYPE_KEESON, KEESON_VARIANT_OKIN_SEATING): SideProfile("OKIN-Seating"),
    (BED_TYPE_KEESON, KEESON_VARIANT_AVANTI_BASES): SideProfile("Avanti Bases"),
    (BED_TYPE_KEESON, KEESON_VARIANT_ORE_ULTRAMATIC): SideProfile("ORE Ultramatic"),
    (BED_TYPE_KEESON, KEESON_VARIANT_LEVA_SLEEP): SideProfile("Leva Sleep"),
    (BED_TYPE_KEESON, KEESON_VARIANT_OKIN_COMFORT_BED): SideProfile("OKIN Comfort Bed"),
    (BED_TYPE_KEESON, KEESON_VARIANT_SIALIY): SideProfile("SIALIY"),
    (BED_TYPE_KEESON, KEESON_VARIANT_CHEERS_REMOTE): SideProfile("CHEERS Bluetooth Bed Remote"),
    (BED_TYPE_KEESON, KEESON_VARIANT_COMFORTFURNITURE): SideProfile("ComfortFurniture bedding"),
    (BED_TYPE_KEESON, KEESON_VARIANT_AMERICANSTAR): SideProfile("AMERICANSTAR"),
    (BED_TYPE_KEESON, KEESON_VARIANT_BEDSENSE_BASES): SideProfile("Bedsense Bases"),
    (BED_TYPE_KEESON, KEESON_VARIANT_INNOVA): SideProfile("INNOVA"),
    (BED_TYPE_KEESON, KEESON_VARIANT_MAXCOIL_UNA): SideProfile("MaxCoil Una"),
    (BED_TYPE_KEESON, KEESON_VARIANT_DYNASTY_BASES): SideProfile("Dynasty Bases"),
    # The MMKDT remote fixes its own motors and massage.
    (BED_TYPE_KEESON, KEESON_VARIANT_MMKDT): SideProfile(
        "Member's Mark MMKDT remote", frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE})
    ),
    **{
        (BED_TYPE_KEESON, variant): SideProfile(label, frozenset({CONF_MOTOR_COUNT}))
        for variant, label in ERGOMOTION_SYNC_CHOICES.items()
    },
}


def pair_profile(bed_type: str, variant: str | None) -> SideProfile | None:
    """Read routing policy without loading questions or a protocol module."""
    selected = _BY_VARIANT.get((bed_type, variant)) if variant is not None else None
    return selected or _BY_BED_TYPE.get(bed_type)


@cache
def per_side_profile(bed_type: str | None, variant: str | None) -> SideProfile | None:
    """Return the per-side app profile of a bed type and variant, if any.

    Its keys include every question the route's setup declarations ask, for
    any app, since each receiver answers those for itself.
    """
    if bed_type is None:
        return None
    if variant is not None and (bed_type, variant) in _BY_VARIANT:
        profile = _BY_VARIANT[bed_type, variant]
    elif (found := _BY_BED_TYPE.get(bed_type)) is not None:
        profile = found
    else:
        return None
    return replace(profile, keys=profile.keys | _declared_questions(bed_type, variant))


def _declared_questions(bed_type: str, variant: str | None) -> frozenset[str]:
    """Return the questions a route's declarations ask, under every app they name."""
    from .profile_id import profile_route
    from .setup_questions import SETUP_PROFILES, setup_profile

    apps = {None} | {
        route.app_profile
        for route in map(profile_route, SETUP_PROFILES)
        if route.bed_type == bed_type
    }
    return frozenset(
        question.key
        for app in apps
        if (profile := setup_profile(bed_type, variant, app)) is not None
        for question in profile.questions
    )


# Settings a bed type saves that no declared question asks and no side profile
# lists: repair markers, app metadata and its own settings outside a profile.
_STORED_BY_BED_TYPE: Final[dict[str, frozenset[str]]] = {
    BED_TYPE_KOMFYD_SEATING: frozenset({
        CONF_PRODUCT_TYPE, CONF_KAIDI_ROOM_ID, CONF_KAIDI_SOFA_ACU_NO, CONF_KOMFYD_SEATING_RECEIVER,
    }),
    BED_TYPE_OKIN_CST: frozenset({"okimat_model_on_cst", "okin_cst_kept"}),
    BED_TYPE_VIBRADORM_APP: frozenset({CONF_VIBRADORM_APP_METADATA}),
}
# Settings every route reads, which no profile owns.
_SHARED_SETTINGS: Final = frozenset(
    {
        CONF_MOTOR_COUNT,
        CONF_HAS_MASSAGE,
        CONF_DISABLE_ANGLE_SENSING,
        CONF_MOTOR_PULSE_COUNT,
        CONF_MOTOR_PULSE_DELAY_MS,
        CONF_PROTOCOL_VARIANT,
        CONF_BLE_DEVICE_NAME,
    }
)


@cache
def profile_settings(bed_type: str) -> frozenset[str]:
    """Return the settings a bed type's profiles own, under every variant and app.

    That is every question its declarations ask, every per-side setting of its
    side profiles and what it stores outside them.
    """
    from .profile_id import profile_route
    from .setup_questions import SETUP_PROFILES
    from .validators import get_variants_for_bed_type

    owned = set(_STORED_BY_BED_TYPE.get(bed_type, ()))
    for variant in (None, *(get_variants_for_bed_type(bed_type) or ())):
        if (side := per_side_profile(bed_type, variant)) is not None:
            owned |= side.keys
    for key, profile in SETUP_PROFILES.items():
        if profile_route(key).bed_type == bed_type:
            owned.update(question.key for question in profile.questions)
    return frozenset(owned) - _SHARED_SETTINGS


@cache
def _every_profile_setting() -> frozenset[str]:
    from .const import SUPPORTED_BED_TYPES

    return frozenset().union(*map(profile_settings, SUPPORTED_BED_TYPES))


def foreign_settings(bed_type: str) -> frozenset[str]:
    """Return the settings other bed types own that this bed type does not."""
    return _every_profile_setting() - profile_settings(bed_type)


def is_per_side_variant(bed_type: str | None, variant: str | None) -> bool:
    """Return True when this variant is a side's own app or model choice."""
    if bed_type is None:
        return False
    if variant is not None and (bed_type, variant) in _BY_VARIANT:
        return True
    profile = _BY_BED_TYPE.get(bed_type)
    return profile is not None and profile.variant_owned
