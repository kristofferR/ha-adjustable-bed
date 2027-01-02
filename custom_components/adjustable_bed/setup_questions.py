"""Setup questions and owned generic fields, declared per profile (#779).

A profile declares the questions setup and Configure ask for it, and the
generic fields it sets itself, so no form shows them. One generic config-flow
step renders the questions; a dedicated step remains only for what data cannot
express (authentication sessions, bonding, product catalogs, pairing).

Declarations are keyed like a profile id (``profile_id.py``): ``bed_type``,
``bed_type:variant``, ``bed_type@app`` or ``bed_type:variant@app``. The most
specific key that matches a route wins.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Container, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal, cast
from uuid import UUID

import voluptuous as vol
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.helpers.field_visibility import (
    ConditionOperator,
    FieldCondition,
    is_field_visible,
)
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .bed_traits import bed_type_has_position_feedback, store_read_positions
from .beds.ergomotion4.profiles import PRODUCT_CHOICES as ERGOMOTION4_PRODUCTS
from .beds.galaxy.catalog import PROFILE_CHOICES as GALAXY_PROFILES
from .beds.gmmotor.discovery import resolve_selection, selector_from_name
from .beds.gmmotor.profiles import load_profile as load_gmmotor_profile
from .beds.gmmotor.profiles import profile_choices as gmmotor_profile_choices
from .beds.goodvibe.catalog import PROFILE_CHOICES as GOODVIBE_PROFILES
from .beds.hjbed.catalog import PROFILE_CHOICES as HJBED_PROFILES
from .beds.leggett.gen2_profiles import compute_product_id, configured_product_id
from .beds.leggett.lp_legacy_profiles import LP_LEGACY_PROFILE_CODES
from .beds.richmat_app.catalog import ALL_CHOICES as RICHMAT_APP_PRODUCTS
from .beds.richmat_app.sleep_profiles import CHOICES as RICHMAT_SLEEP_CHOICES
from .beds.sleeptracker.protocol import MODELS as SLEEPTRACKER_MODELS
from .beds.starcode.m1x12_protocol import profile_from_name as m1x12_profile_from_name
from .const import (
    ALYA_LAYOUTS,
    APP_PROFILE_DR_OZ,
    ATIVITA_BED_TYPES,
    AUTOMATIC_LABEL,
    BED_TYPE_ADAPTIQ,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_ADJUSTAMATTRESS,
    BED_TYPE_AEROFLEX,
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_AIRELOOM_ADAPT,
    BED_TYPE_AIRWAVY,
    BED_TYPE_ALYA,
    BED_TYPE_AMADA,
    BED_TYPE_AMBIENT,
    BED_TYPE_AMINACH_CONTROL,
    BED_TYPE_ATLAS_LIFT,
    BED_TYPE_AUPING,
    BED_TYPE_AUTO_PILOT_2,
    BED_TYPE_AVANTI_MOTION,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_AXIS,
    BED_TYPE_BANVILLE,
    BED_TYPE_BEDFLEX,
    BED_TYPE_BEDSENSE,
    BED_TYPE_BEST_MATTRESS_POWER,
    BED_TYPE_BETTERLIVING2,
    BED_TYPE_BEVMARKS,
    BED_TYPE_BEYOND_SLEEP,
    BED_TYPE_BEYOSA,
    BED_TYPE_BF,
    BED_TYPE_BTVIBRO,
    BED_TYPE_CALMA,
    BED_TYPE_CARESSE_LIMOSS,
    BED_TYPE_CASPER_BASE,
    BED_TYPE_CHEERS_SMART_BED,
    BED_TYPE_CHEERS_SMART_BUTLER,
    BED_TYPE_CHEERS_Z_SERIES,
    BED_TYPE_CHERISH,
    BED_TYPE_CNZXA,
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
    BED_TYPE_DREAMOTION_SMART,
    BED_TYPE_DUNLOPILLO,
    BED_TYPE_DUNLOPILLO_OFFLINE,
    BED_TYPE_DUROFLEX_WAVE,
    BED_TYPE_DYNASTY_BASE_A,
    BED_TYPE_EASY_REST,
    BED_TYPE_ELECTROBED,
    BED_TYPE_EMMA_MOTION,
    BED_TYPE_EMONS,
    BED_TYPE_ENSO2,
    BED_TYPE_ERGOBED,
    BED_TYPE_ERGOMOTION_SYNC,
    BED_TYPE_ESHINE,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_FANGCHUIBO,
    BED_TYPE_FITBED,
    BED_TYPE_FLEXISPOT,
    BED_TYPE_FLEXSTEEL_PULSE,
    BED_TYPE_FLEXX_LINK,
    BED_TYPE_FSM_RELAX,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_GALAXY,
    BED_TYPE_GARDAFLEX,
    BED_TYPE_GHOSTBED,
    BED_TYPE_GHOSTBED_TOPPER,
    BED_TYPE_GLIDEAWAY_MOTION,
    BED_TYPE_GMCONTROL,
    BED_TYPE_GMMOTOR,
    BED_TYPE_GMMOTORS_302,
    BED_TYPE_GOODVIBE,
    BED_TYPE_HARLEQUIN,
    BED_TYPE_HASTENS,
    BED_TYPE_HEKA,
    BED_TYPE_HILDING_ANDERS,
    BED_TYPE_HJBED,
    BED_TYPE_HOLLYWOOD_DREAMS,
    BED_TYPE_HOMELINK,
    BED_TYPE_HUGEL,
    BED_TYPE_IBEDFLEX,
    BED_TYPE_ICTRL_B1,
    BED_TYPE_ICTRL_K1,
    BED_TYPE_ICTRL_X1,
    BED_TYPE_IFIT_TRANSFORMER,
    BED_TYPE_INNOVA_SLEEP,
    BED_TYPE_INTEX,
    BED_TYPE_ISLEEP,
    BED_TYPE_JALON,
    BED_TYPE_JALON_BED,
    BED_TYPE_JD_JINGZAO,
    BED_TYPE_JENSEN,
    BED_TYPE_JEROME_ADJUSTABLE_BASE,
    BED_TYPE_JEROME_C3,
    BED_TYPE_JIECANG_APP,
    BED_TYPE_JOBS,
    BED_TYPE_JUNASLEEP,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_KING_CARE,
    BED_TYPE_KINGTRONIC,
    BED_TYPE_KOMFYD,
    BED_TYPE_KOMFYD_SEATING,
    BED_TYPE_LACE_SMART_BED,
    BED_TYPE_LACLOUD_PHARAOH,
    BED_TYPE_LANGJUE,
    BED_TYPE_LATTOFLEX,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_LP_LEGACY,
    BED_TYPE_LEGGETT_WILINKE,
    BED_TYPE_LEISI,
    BED_TYPE_LENART_WALL_BED,
    BED_TYPE_LEVA,
    BED_TYPE_LIKIMIO,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LINX,
    BED_TYPE_LOGICDATA,
    BED_TYPE_LOGICDATA_AIR_PUMP,
    BED_TYPE_LOGICDATA_APP,
    BED_TYPE_LOWRIDER,
    BED_TYPE_LP_COMFORT,
    BED_TYPE_LUFFABENZPRO3,
    BED_TYPE_LUNA,
    BED_TYPE_M_FIRM_900,
    BED_TYPE_M_MOTION,
    BED_TYPE_MALOUF_APP,
    BED_TYPE_MALOUF_LEGACY_OKIN,
    BED_TYPE_MALOUF_NEW_OKIN,
    BED_TYPE_MASSAGE_MATTRESS,
    BED_TYPE_MATTRESS1ST,
    BED_TYPE_MEDELI,
    BED_TYPE_MINAMOTO,
    BED_TYPE_MLILY,
    BED_TYPE_MLILY0,
    BED_TYPE_MLILY_CLASSIC,
    BED_TYPE_MLILY_REMOTE,
    BED_TYPE_MOBE_MOTIONBED,
    BED_TYPE_MOK_PLANET,
    BED_TYPE_MOODBASE,
    BED_TYPE_MORPHEUS,
    BED_TYPE_MOTECK_BED_CONTROL,
    BED_TYPE_MOTECK_TBA5,
    BED_TYPE_MOTION_BED,
    BED_TYPE_MOTOMOTION,
    BED_TYPE_MOVITA,
    BED_TYPE_MPE_V2,
    BED_TYPE_MYSIDE,
    BED_TYPE_N32_MOTION_BED,
    BED_TYPE_NEOMOTION,
    BED_TYPE_NEUMA,
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_OCTO,
    BED_TYPE_OCTO_INTELLIGENT_HOME,
    BED_TYPE_OKIMATTMOTION,
    BED_TYPE_OKIMIKI,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_MOTIONBED,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_ORMATEK_SMARTBED,
    BED_TYPE_ORTHO_WELL,
    BED_TYPE_ORTHOWELL_SMART,
    BED_TYPE_PMT,
    BED_TYPE_POSH_LAVISH,
    BED_TYPE_POWER_BOB_PLUS,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_PROGRESSIVE_SLEEP,
    BED_TYPE_PURELY_SLEEP,
    BED_TYPE_PURPLE_POWERBASE,
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_RESIDENT,
    BED_TYPE_RESTFUL,
    BED_TYPE_RESTONIC,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_REVERIE_REMOTE,
    BED_TYPE_RICHMAT,
    BED_TYPE_RICHMAT_APP,
    BED_TYPE_RICHMAT_APP_SLEEP,
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    BED_TYPE_RICHMAT_THOMAS,
    BED_TYPE_RIZE,
    BED_TYPE_RIZE_AVIADA,
    BED_TYPE_RIZE_CLARITY_II,
    BED_TYPE_RIZE_CONTEMPO_III,
    BED_TYPE_RIZE_HOME,
    BED_TYPE_RIZE_REMEDY_II,
    BED_TYPE_RONCO_MOTION,
    BED_TYPE_RUF_BETTEN_MOTOR,
    BED_TYPE_SAATVA_SOLAIRE,
    BED_TYPE_SEALY_SMART_LIFE,
    BED_TYPE_SECRET_MOTIONBED,
    BED_TYPE_SENSAI,
    BED_TYPE_SERENITY,
    BED_TYPE_SERTA_MOTION_SIGNATURE,
    BED_TYPE_SHERWOOD,
    BED_TYPE_SHUDA,
    BED_TYPE_SHUS,
    BED_TYPE_SILVERMOTION,
    BED_TYPE_SIMMONS,
    BED_TYPE_SIMMONS_BLUE,
    BED_TYPE_SIMMONS_PLUS,
    BED_TYPE_SKYE_NIGHTSTAND,
    BED_TYPE_SLEEP_ASSIST_PRO,
    BED_TYPE_SLEEP_AZ,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEP_NUMBER_MCR,
    BED_TYPE_SLEEP_SMARTER,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPTIME,
    BED_TYPE_SLEEPTONE,
    BED_TYPE_SLEEPTRACKER,
    BED_TYPE_SLEEPYQ,
    BED_TYPE_SLEEPYS_BOX15,
    BED_TYPE_SLEEPYS_BOX24,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_SLEEPYS_ELITE_APP,
    BED_TYPE_SMART_AIR_BED,
    BED_TYPE_SMART_BED_LEA,
    BED_TYPE_SMART_LIFE_BASE,
    BED_TYPE_SMART_MATTRESS_PRO,
    BED_TYPE_SMART_ZONE_BED,
    BED_TYPE_SMARTLIFE,
    BED_TYPE_SMARTOFFICE,
    BED_TYPE_SMARTREST,
    BED_TYPE_SMATIC,
    BED_TYPE_SOFASIS_HOME,
    BED_TYPE_SOFLIER,
    BED_TYPE_SOFTIDE_335,
    BED_TYPE_SOMOS,
    BED_TYPE_SS_SLEEP,
    BED_TYPE_STAGEHANDS,
    BED_TYPE_STAR_ELEVATE,
    BED_TYPE_STARCODE_ABM5_4,
    BED_TYPE_STARCODE_M1X12,
    BED_TYPE_STARCODE_M5X5,
    BED_TYPE_STAREEP,
    BED_TYPE_STAWETT_REMOTE,
    BED_TYPE_SUPERIOR_SLEEP,
    BED_TYPE_SUTA_INTRETECH,
    BED_TYPE_SVANE,
    BED_TYPE_SWISS_SENSE,
    BED_TYPE_SYMPHONY,
    BED_TYPE_SYMPHONY_SLEEP,
    BED_TYPE_TALY,
    BED_TYPE_TEC_MOON,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_TERALIFE,
    BED_TYPE_TIMOTION_AHF,
    BED_TYPE_TITAN_ENSO,
    BED_TYPE_TOPCARE,
    BED_TYPE_TRANQUIL,
    BED_TYPE_TSI_RFP,
    BED_TYPE_VIBRA_SONIC,
    BED_TYPE_VIBRADORM,
    BED_TYPE_VIBRADORM_APP,
    BED_TYPE_VIBRASONIC,
    BED_TYPE_VINDO,
    BED_TYPE_VISPRING,
    BED_TYPE_VITAPUR_RISEPRO,
    BED_TYPE_VIVASLEEP,
    BED_TYPE_VMATBASIC,
    BED_TYPE_WELLNESS_RETREAT,
    BED_TYPE_XPBASE,
    BED_TYPE_YAMADA,
    BED_TYPE_ZINUS,
    BED_TYPE_ZSERIES,
    CB24_BED_SELECTION_A,
    CB24_BED_SELECTION_B,
    CB24_BED_SELECTION_DEFAULT,
    CONF_ADJUSTABLE_LIFT_BED_RECEIVER,
    CONF_AEROFLEX_CONFIRMED_ADDRESS,
    CONF_AEROFLEX_RECEIVER,
    CONF_AEROFLEX_TRANSPORT,
    CONF_AGINGPLACE_BED_MODE,
    CONF_AGINGPLACE_BED_SIDE,
    CONF_AGINGPLACE_SELECTED_SIDE,
    CONF_AUTO_PILOT_LAYOUT,
    CONF_BASEREMOTE_SINGLE_BASE,
    CONF_BED_TYPE,
    CONF_BEYOND_SLEEP_RECEIVER,
    CONF_BEYOSA_CONFIRMED_ADDRESS,
    CONF_BEYOSA_RECEIVER,
    CONF_BLE_DEVICE_NAME,
    CONF_CB24_BED_SELECTION,
    CONF_CHEERS_SMART_BUTLER_RECEIVER,
    CONF_COMFORTBASE_ORE_RECEIVER,
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    CONF_DEWERT_SMART_REMOTE_RECEIVER,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_DR_OZ_RECEIVER,
    CONF_EMONS_CONFIRMED_ADDRESS,
    CONF_ENSO2_PROPERTY_FALLBACK,
    CONF_ERGO_WELLNESS_BED_ID,
    CONF_ERGO_WELLNESS_DUAL_READINGS,
    CONF_ERGO_WELLNESS_TIMED_MODES,
    CONF_FITBED_EXTRAS,
    CONF_FSM_RELAX_MEMORY_NAMES,
    CONF_FURNIMOVE_REMOTE,
    CONF_GARDAFLEX_CONFIRMED_ADDRESS,
    CONF_GMMOTOR_SIDE,
    CONF_HAS_LAMP,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_HILDING_ANDERS_RECEIVER_ADDRESS,
    CONF_HUGEL_CONFIRMED_ADDRESS,
    CONF_IDLE_DISCONNECT_SECONDS,
    CONF_JD_JINGZAO_RECEIVER,
    CONF_JENSEN_PIN,
    CONF_JIECANG_APP_LAYOUT,
    CONF_JIECANG_APP_PROFILE,
    CONF_JIECANG_APP_TRANSPORT,
    CONF_KAIDI_ROOM_ID,
    CONF_KAIDI_SOFA_ACU_NO,
    CONF_KOMFYD_SEATING_CONFIGURED,
    CONF_KOMFYD_SEATING_RECEIVER,
    CONF_LATTOFLEX_RECEIVER,
    CONF_LEGGETT_GEN2_PRODUCT_ID,
    CONF_LEGGETT_GEN2_SPLIT_HEAD,
    CONF_LINAK_SUPPORT_ENTRY,
    CONF_LOGICDATA_APP_FAMILY,
    CONF_LOGICDATA_APP_LAYOUT,
    CONF_LOGICDATA_APP_PROFILE,
    CONF_LOGICDATA_APP_TRANSPORT,
    CONF_LP_LEGACY_MODE,
    CONF_LP_LEGACY_MODEL,
    CONF_LP_LEGACY_READ_UUID,
    CONF_LP_LEGACY_WRITE_UUID,
    CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS,
    CONF_MALOUF_APP_MODEL,
    CONF_MALOUF_APP_PRIMARY,
    CONF_MALOUF_APP_PROFILE,
    CONF_MALOUF_APP_TRANSPORT,
    CONF_MALOUF_LAYOUT,
    CONF_MALOUF_MEMORY_SLOTS,
    CONF_MATTRESS1ST_CONFIRMED_ADDRESS,
    CONF_MORPHEUS_RECEIVER,
    CONF_MOTION_BED_MOVEMENT,
    CONF_MOTION_BED_PRESET,
    CONF_MOTION_BED_RESTORED,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_MOTOR_PULSE_USER_SET,
    CONF_OCTO_MOTOR_COUNT_OVERRIDE,
    CONF_OCTO_PIN,
    CONF_OKIN_COWAY_CONFIRMED_ADDRESS,
    CONF_OKIN_REMOTE_BTS_RECEIVER,
    CONF_PAIR_MODE,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_QMS_TRIMIX_RECEIVER,
    CONF_REVERSE_MOTORS,
    CONF_RICHMAT_CLASSIC_THIRD_SERVICE,
    CONF_RICHMAT_REMOTE,
    CONF_RMCONTROL_PRODUCT,
    CONF_RMCONTROL_SIDE,
    CONF_SECRET_MOTIONBED_RECEIVER,
    CONF_SHERWOOD_CONFIRMED_ADDRESS,
    CONF_SHUS_LIFT_LAYOUT,
    CONF_SLEEPTRACKER_PROCESSOR_TYPE,
    CONF_SLEEPTRACKER_RESTRICTED,
    CONF_SLEEPTRACKER_SNAPSHOT_SIDE,
    CONF_SLEEPTRACKER_UNIT,
    CONF_SLEEPYS_ELITE_SELECTOR,
    CONF_SMARTREST_CONFIRMED_ADDRESS,
    CONF_SOFLIER_RECEIVER_CONFIRMED,
    CONF_STARCODE_COMMAND_SELECTOR,
    CONF_STARCODE_LIFT_ENTRIES,
    CONF_STARCODE_M1X12_PROFILE,
    CONF_STARCODE_M5X5_PROFILE,
    CONF_STARCODE_TRANSPORT_SELECTOR,
    CONF_STARCODE_UI_SELECTOR,
    CONF_STAREEP_APP_PROFILE,
    CONF_STAREEP_RECEIVER,
    CONF_SUTA_INTRETECH_PIN,
    CONF_SYMPHONY_SIDE,
    CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS,
    CONF_TITAN_ENSO_CONFIRMED_ADDRESS,
    CONF_TSI_RFP_CHANNEL,
    CONF_TSI_RFP_LAYOUT,
    CONF_TSI_RFP_RECEIVER,
    CONF_VIBRADORM_APP_METADATA,
    CONF_VIBRADORM_APP_PROFILE,
    CONF_VIBRADORM_CONTROL_TYPE,
    CONF_VIBRADORM_FLOOR_DEFAULT,
    CONF_VIBRADORM_FLOOR_LIGHT,
    CONF_VIBRADORM_LIGHT_EXTENSION,
    CONF_VIBRADORM_RESTORED,
    CONF_VIBRADORM_RGB,
    CONF_VIBRADORM_VMAT_REMOTE,
    CONF_VMATBASIC_FLOOR_LEVEL,
    CONF_VMATBASIC_FLOOR_MINUTES,
    CONF_VMATBASIC_PROFILE,
    CONF_ZINUS_RECEIVER,
    DEFAULT_OCTO_PIN,
    ERGOBQ_VARIANT_1_9,
    ERGOMOTION_SYNC_CHOICES,
    HAS_LIGHT_DEFAULTS,
    JALON_LAYOUTS,
    JIECANG_APP_LAYOUTS,
    JIECANG_APP_TRANSPORTS,
    JIECANG_DREAMOTION_108,
    KAIDI_VARIANT_FLOYD,
    KEESON_LAYOUT_APP_BED_TYPES,
    KEESON_VARIANT_AMERICANSTAR,
    KEESON_VARIANT_AVANTI_BASES,
    KEESON_VARIANT_BEDSENSE_BASES,
    KEESON_VARIANT_CHEERS_REMOTE,
    KEESON_VARIANT_COMFORTFURNITURE,
    KEESON_VARIANT_DYNASTY_BASES,
    KEESON_VARIANT_ERGOMOTION,
    KEESON_VARIANT_HEAL_EVERY_NIGHT,
    KEESON_VARIANT_INNOVA,
    KEESON_VARIANT_MAXCOIL_UNA,
    KEESON_VARIANT_MMKDT,
    KEESON_VARIANT_OKIN_COMFORT_BED,
    KEESON_VARIANT_PURPLE_PREMIUM,
    KEESON_VARIANT_PURPLE_PREMIUM_PLUS,
    KEESON_VARIANT_SIALIY,
    LOGICDATA_APP_FAMILIES,
    LOGICDATA_APP_LAYOUTS,
    LOGICDATA_APP_PROFILES,
    LOGICDATA_APP_TRANSPORTS,
    MALOUF_APP_MODELS,
    MALOUF_APP_PROFILES,
    MALOUF_APP_TRANSPORTS,
    MALOUF_LAYOUT_AUTO,
    MALOUF_LAYOUTS,
    MALOUF_MEMORY_SLOT_OPTIONS,
    MALOUF_MEMORY_SLOTS_AUTO,
    MOTECK_TBA3_BED_TYPES,
    OKIN_CST_VARIANT_NECTAR_MOVE,
    OKIN_KEY_REMOTE_BED_TYPES,
    OKIN_LEGACY_REMOTE_BED_TYPES,
    ORE_GATT_ROUTED_VARIANTS,
    PAIR_MODE_SINGLE_ADDRESS,
    PRODUCT_TYPES,
    RICHMAT_LEGACY_BED_TYPES,
    RICHMAT_MH_APPS,
    RICHMAT_MH_BED_TYPES,
    RICHMAT_REMOTE_APPS,
    RICHMAT_REMOTE_AUTO,
    RICHMAT_REMOTES,
    RICHMAT_VARIANT_NORDIC,
    RICHMAT_VARIANT_WILINKE,
    SIMMONS_PLUS_VARIANT_HK,
    SLEEPYS_ELITE_SELECTORS,
    STAR_ELEVATE_VARIANT_M1X12,
    SVANE_VARIANT_JENSEN_LINON,
    VARIANT_AUTO,
    VIBRADORM_APP_PROFILES,
    VIBRADORM_NORDIC_APPS,
    VIBRADORM_RESTORED_CONTROLS,
    VIBRADORM_WERKMEISTER_CONTROLS,
    VMATBASIC_PROFILES,
)
from .import_executor import async_import_modules
from .profiles import adjustable_bed as adjustable_bed_app
from .profiles import (
    aeroflex,
    aeroflex_bed,
    aireloom_adapt,
    auto_pilot_2,
    avocado_2,
    bryte,
    bryte_sleep,
    cheers_smart_butler,
    cheers_z_series,
    dauphin,
    dewert_smart_remote,
    emons,
    fitbed,
    glamour,
    gmmotors_302,
    heka,
    ibedflex,
    innova_sleep,
    king_care,
    leisi,
    lowrider,
    lp_control,
    luna,
    m_motion,
    mobe_motionbed,
    moteck_bed_control,
    moteck_tba3,
    moteck_tba5,
    nowsleep,
    okin_gateway_apps,
    okin_remote_bts,
    ormatek_smartbed,
    orthowell,
    pmt,
    purple_powerbase,
    relax_remote,
    richmat_blbm,
    richmat_early,
    richmat_page_apps,
    sealy_smart_life,
    secret_motionbed,
    simmons_plus,
    skye_nightstand,
    sleep_spa,
    sleeptone,
    smart_life_base,
    smartoffice,
    softide_335,
    softide_eebb,
    ss_sleep,
    stareep_106,
    svenson,
    vispring,
    wellness_retreat,
    xpbase,
    yzm_p1,
    zleep,
)
from .profiles import aminach as aminach_app
from .profiles import ar_connect as ar_connect_profiles
from .profiles import askona as askona_profiles
from .profiles import axis as axis_app
from .profiles import banville as banville_app
from .profiles import cheers_smart_bed as cheers_smart_bed_app
from .profiles import enso2 as enso2_profiles
from .profiles import ergo_wellness as ergo_wellness_app
from .profiles import ergoguest as ergoguest_app
from .profiles import ergomotion_sync as sync_app
from .profiles import ergosportive as ergosportive_app
from .profiles import hugel as hugel_app
from .profiles import jerome_adjustable_base as jerome_app
from .profiles import jiecang as jiecang_profiles
from .profiles import langjue as langjue_app
from .profiles import logicdata as logicdata_profiles
from .profiles import malouf as malouf_profiles
from .profiles import okimattmotion as okimattmotion_app
from .profiles import ortho_falcon as ortho_app
from .profiles import richmat_thomas as thomas_app
from .profiles import roewa as roewa_app
from .profiles import sleep_assist_pro as sleep_assist_pro_app
from .profiles import sleep_assistant as sleep_assistant_app
from .profiles import softide as softide_app
from .profiles import stagehands as stagehands_app
from .profiles import stareep as stareep_app
from .profiles import suta_intretech as suta_intretech_app
from .profiles import taly as taly_app
from .profiles import tsi_rfp as tsi_rfp_app
from .profiles.ai_bed import ROUTE_CHOICES as AI_BED_ROUTES
from .profiles.ai_bed import V2_SHARED_MODELS
from .profiles.ambient import LAYOUTS as AMBIENT_LAYOUTS
from .profiles.avocado_plus import PROFILE as AVOCADO_PLUS
from .profiles.awmotion import CHOICES as AWMOTION_CHOICES
from .profiles.baseremote import SIDE_LAYOUTS as BASEREMOTE_SIDE_LAYOUTS
from .profiles.bedgear import ergobed_eligible
from .profiles.bobpowerbase import LAYOUTS as BOB_LAYOUTS
from .profiles.bobpowerbase import PROFILE_CHOICES as BOB_PROFILES
from .profiles.comfort_enhancement3 import CHOICES_WITH_CODE, REMOTE_CODE, REMOTES
from .profiles.comfort_enhancement3 import resolve as resolve_apex
from .profiles.cosyworld import PROFILE as COSYWORLD_PROFILE
from .profiles.diamond_mattress import AF_DM05
from .profiles.diamond_mattress import LAYOUTS as DIAMOND_MATTRESS_LAYOUTS
from .profiles.dreamsense import CHOICES as DREAMSENSE_CHOICES
from .profiles.dreamsense import PROFILES as DREAMSENSE_PROFILES
from .profiles.flexx_link import CHOICES as FLEXX_LINK_CHOICES
from .profiles.flexx_motion import CHOICES as FLEXX_CHOICES
from .profiles.flexx_motion import PROFILES as FLEXX_PROFILES
from .profiles.likimio import ABM10 as LIKIMIO_ABM10
from .profiles.likimio import CHOICES as LIKIMIO_CHOICES
from .profiles.linak import ILOOM
from .profiles.majestichome import PROFILE_CHOICES as MAJESTICHOME_PROFILES
from .profiles.mlily0 import VARIANTS as MLILY0_PROFILES
from .profiles.mlily_choices import PROFILE_CHOICES as MLILY_PROFILES
from .profiles.mlily_classic import FACEPLATES as MLILY_CLASSIC_PROFILES
from .profiles.mlily_classic import VARIANTS as MLILY_CLASSIC_FACEPLATES
from .profiles.mlily_remote import VARIANTS as MLILY_REMOTE_PROFILES
from .profiles.motionflex import CHOICES as MOTIONFLEX_CHOICES
from .profiles.motionflex import PRODUCTS as MOTIONFLEX_PRODUCTS
from .profiles.motionflex import SERIES_CHOICES as MOTIONFLEX_SERIES_CHOICES
from .profiles.mpe_v2 import COMFORT_MODELS as MPE_COMFORT_MODELS
from .profiles.muuegm import CHOICES as MUUEGM_CHOICES
from .profiles.myside import CHOICES as MYSIDE_PRODUCTS
from .profiles.myside import PROFILES as MYSIDE_PROFILES
from .profiles.nordic_ergo import AFEG300 as NORDIC_ERGO_AFEG300
from .profiles.nordic_ergo import CHOICES as NORDIC_ERGO_CHOICES
from .profiles.okimiki import PROFILE_CHOICES as OKIMIKI_PROFILES
from .profiles.okin_nframe import HASTENS_LAYOUTS, hilding_anders_confirms_address
from .profiles.purely_sleep import PRODUCT_CHOICES as PURELY_SLEEP_PRODUCTS
from .profiles.restonic import AXES as RESTONIC_AXES
from .profiles.restonic import BRANCH_CHOICES as RESTONIC_BRANCHES
from .profiles.restonic import LAYOUT_CHOICES as RESTONIC_LAYOUTS
from .profiles.richmat import (
    ATLAS_LIFT,
    BEDTECH_APP_PROFILES,
    BEDTECH_VARIANTS,
    GARVEE_LABEL,
    GARVEE_VARIANT,
    RMCONTROL_2141_PREFIX,
)
from .profiles.richmat_remote_apps import choices as remote_app_choices
from .profiles.saatva import CHOICES as SAATVA_CHOICES
from .profiles.saatva import LAYOUTS as SAATVA_LAYOUTS
from .profiles.smart_base import BEDTECH as BEDTECH_A8RM
from .profiles.smart_base import EASY_REST as EASY_REST_A8RM
from .profiles.smart_base import SMART_BASE as SMART_BASE_A8RM
from .profiles.smart_base import TICK_MS as A8RM_TICK_MS
from .profiles.smart_base import app_layout as smart_base_layout
from .profiles.smart_base import layout_choices as smart_base_layout_choices
from .profiles.smart_base import receiver_layout as a8rm_receiver_layout
from .profiles.smart_base import smart_base_receiver_layout
from .profiles.smart_zone_bed import SOLAIRE_LAYOUTS
from .validators import MLINE_PROTOCOL_LABELS, SMART_SLEEP_CONTROLS, get_variants_for_bed_type

if TYPE_CHECKING:
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak
    from homeassistant.core import HomeAssistant

# The generic fields a profile can own.
GENERIC_FIELDS: Final = frozenset(
    {
        CONF_MOTOR_COUNT,
        CONF_HAS_MASSAGE,
        CONF_DISABLE_ANGLE_SENSING,
        CONF_MOTOR_PULSE_COUNT,
        CONF_MOTOR_PULSE_DELAY_MS,
        CONF_PROTOCOL_VARIANT,
    }
)
# The app fixes the layout and its own refresh interval.
_FIXED_LAYOUT: Final = frozenset({CONF_MOTOR_COUNT, CONF_MOTOR_PULSE_DELAY_MS})
# The app step defines every control and its held behavior.
_APP_DEFINED: Final = GENERIC_FIELDS
_ALWAYS_MASSAGE: Final = frozenset({CONF_HAS_MASSAGE})
# The pulse count stays visible: it bounds each HA movement at the app's cadence.
_NECTAR_MOVE: Final = _FIXED_LAYOUT | _ALWAYS_MASSAGE | {CONF_DISABLE_ANGLE_SENSING}

# A mattress without motors or massage, whose settings are single writes.
_MATTRESS_ONLY: Final[Mapping[str, Any]] = {
    CONF_MOTOR_COUNT: 2,
    CONF_HAS_MASSAGE: False,
    CONF_DISABLE_ANGLE_SENSING: True,
    CONF_MOTOR_PULSE_COUNT: 1,
    CONF_MOTOR_PULSE_DELAY_MS: 0,
}

_OWNED_BY_BED_TYPE: Final[dict[str, frozenset[str]]] = {
    BED_TYPE_DUNLOPILLO: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_SYMPHONY: frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING}),
    "ergomotion_4": _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_GMCONTROL: GENERIC_FIELDS,
    "gmmotor": GENERIC_FIELDS,
    "gmmotor_sleep_mm": GENERIC_FIELDS,
    "gmmotor_sleep_sxb": GENERIC_FIELDS,
    BED_TYPE_BF: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_HOMELINK: _APP_DEFINED,
    BED_TYPE_CHEERS_SMART_BED: _APP_DEFINED,
    BED_TYPE_CHERISH: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    **dict.fromkeys(KEESON_LAYOUT_APP_BED_TYPES, _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT}),
    # OCTO motor layout comes from its advertised capability record, with an
    # OCTO-specific explicit override in the profile's own setup/options UI.
    BED_TYPE_OCTO: frozenset({CONF_MOTOR_COUNT}),
    BED_TYPE_COSYWORLD: GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    "casper_remote": GENERIC_FIELDS,
    "casper_base": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT},
    "casper_sleep_mm": GENERIC_FIELDS,
    "casper_sleep_sxb": GENERIC_FIELDS,
    # The Hush Base product owns every generic field; the sensors and the remote
    # finder have no motors.
    "hush_remote": GENERIC_FIELDS,
    "hush_base": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT},
    "silksnow": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT},
    "luuna": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "air_pedic": frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING}),
    "kingsdown": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT},
    "instant_comfort": frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING}),
    "personal_comfort": frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING}),
    "mline": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT, CONF_HAS_MASSAGE, CONF_MOTOR_PULSE_COUNT},
    "meise_motion": GENERIC_FIELDS - {CONF_HAS_MASSAGE, CONF_HAS_LIGHT, CONF_MOTOR_PULSE_COUNT},
    "sinca_comfort": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT},
    "luniosmart": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    "sleep_evolution": GENERIC_FIELDS,
    "wsilver_legacy": GENERIC_FIELDS,
    "zero_g": GENERIC_FIELDS,
    "mlily_legacy": GENERIC_FIELDS,
    "rmcontrol_legacy": GENERIC_FIELDS,
    "thrivesleep": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "super_colchones": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "ergobq": GENERIC_FIELDS,
    "sonicsleep": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_AI_MATTRESS: _APP_DEFINED,
    BED_TYPE_SENSAI: _APP_DEFINED,
    "ai_bed": GENERIC_FIELDS,
    BED_TYPE_JD_JINGZAO: GENERIC_FIELDS,
    BED_TYPE_MPE_V2: GENERIC_FIELDS,
    "suta": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    "mattresspoint": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    "powersbedding": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    "hestia_motion": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    "truemotion": GENERIC_FIELDS,
    "suta_king_koil": GENERIC_FIELDS,
    "agingplace": GENERIC_FIELDS,
    "ergo_wellness": GENERIC_FIELDS,
    BED_TYPE_SOFLIER: GENERIC_FIELDS,
    BED_TYPE_GARDAFLEX: GENERIC_FIELDS,
    BED_TYPE_HUGEL: GENERIC_FIELDS,
    BED_TYPE_OKIN_COWAY: GENERIC_FIELDS,
    BED_TYPE_LUFFABENZPRO3: GENERIC_FIELDS,
    BED_TYPE_TEMPUR_CHINA: GENERIC_FIELDS,
    BED_TYPE_SHERWOOD: GENERIC_FIELDS,
    BED_TYPE_TITAN_ENSO: GENERIC_FIELDS,
    BED_TYPE_SMARTREST: GENERIC_FIELDS,
    BED_TYPE_MATTRESS1ST: GENERIC_FIELDS,
    "hush_sleep_mm": GENERIC_FIELDS,
    "hush_sleep_sxb": GENERIC_FIELDS,
    BED_TYPE_RESTONIC: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "konfurt": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "ergoguest": _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    "ergosportive": _APP_DEFINED,
    "softide": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "kingkoil": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_JUNASLEEP: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_SOMOS: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_COMFORTBASE_ORE: GENERIC_FIELDS,
    BED_TYPE_LATTOFLEX: GENERIC_FIELDS,
    **dict.fromkeys(OKIN_LEGACY_REMOTE_BED_TYPES, GENERIC_FIELDS),
    BED_TYPE_OKIN_REMOTE_BTS: GENERIC_FIELDS,
    BED_TYPE_COMFORTBASE: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_COMFORT_ENHANCEMENTS: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_ALYA: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT, CONF_HAS_MASSAGE},
    BED_TYPE_ESHINE_OKIN: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_EASY_REST: _APP_DEFINED,
    "motionflex": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_ESHINE: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_GALAXY: GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT},
    **dict.fromkeys(RICHMAT_REMOTE_APPS, _APP_DEFINED - {CONF_PROTOCOL_VARIANT}),
    BED_TYPE_GOODVIBE: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_MLILY: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    "majestichome": GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_OKIMIKI: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_LIKIMIO: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_XPBASE: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_NORDIC_ERGO: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    "progressive_sleep": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_DUROFLEX_WAVE: GENERIC_FIELDS,
    BED_TYPE_AVANTI_MOTION: GENERIC_FIELDS,
    BED_TYPE_NEOMOTION: GENERIC_FIELDS,
    BED_TYPE_VITAPUR_RISEPRO: GENERIC_FIELDS,
    BED_TYPE_SMART_BED_LEA: GENERIC_FIELDS,
    BED_TYPE_DREAM_MOTION: GENERIC_FIELDS,
    BED_TYPE_DREAM_COMFORT: GENERIC_FIELDS,
    BED_TYPE_DREAM_RELAX: GENERIC_FIELDS,
    "dreamotion_smart": GENERIC_FIELDS - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_FLEXX_LINK: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    "flexx_motion": _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    "awmotion": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "muuegm": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "dreamsense": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "saatva": _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    "bobpowerbase": _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_MLILY0: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_MLILY_CLASSIC: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_MLILY_REMOTE: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_RONCO_MOTION: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_HJBED: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_JALON: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_GMMOTORS_302: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_ENSO2: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_ICTRL_B1: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_ICTRL_K1: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_ICTRL_X1: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_AMINACH_CONTROL: _APP_DEFINED,
    BED_TYPE_JEROME_ADJUSTABLE_BASE: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_RICHMAT_APP: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_RICHMAT_APP_SLEEP: GENERIC_FIELDS - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_GLIDEAWAY_MOTION: _APP_DEFINED - {CONF_PROTOCOL_VARIANT, CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_ISLEEP: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_KOMFYD: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_KOMFYD_SEATING: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_COMFYDS: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    "smart_comfort_synargy": _APP_DEFINED - {CONF_DISABLE_ANGLE_SENSING},
    "smart_comfort_synergy": _APP_DEFINED - {CONF_DISABLE_ANGLE_SENSING},
    BED_TYPE_RIZE: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_QMS_TRIMIX: frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING}),
    BED_TYPE_BEDSENSE: frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING}),
    BED_TYPE_SERENITY: _FIXED_LAYOUT,
    BED_TYPE_JOBS: _FIXED_LAYOUT | _ALWAYS_MASSAGE,
    BED_TYPE_TRANQUIL: _FIXED_LAYOUT,
    BED_TYPE_RESTFUL: _FIXED_LAYOUT,
    BED_TYPE_RIZE_REMEDY_II: _FIXED_LAYOUT
    | _ALWAYS_MASSAGE
    | {CONF_DISABLE_ANGLE_SENSING, CONF_PROTOCOL_VARIANT},
    BED_TYPE_ZSERIES: _FIXED_LAYOUT,
    BED_TYPE_MINAMOTO: _FIXED_LAYOUT | {CONF_MOTOR_PULSE_COUNT, CONF_HAS_MASSAGE},
    BED_TYPE_SIMMONS: _FIXED_LAYOUT,
    **dict.fromkeys(RICHMAT_MH_BED_TYPES, _FIXED_LAYOUT),
    BED_TYPE_BEST_MATTRESS_POWER: _FIXED_LAYOUT | _ALWAYS_MASSAGE,
    "richmat_sleep_receiver": _FIXED_LAYOUT,
    BED_TYPE_ADAPTIQ: GENERIC_FIELDS,
    BED_TYPE_LOGICDATA_AIR_PUMP: _FIXED_LAYOUT,
    "paramount": GENERIC_FIELDS - {CONF_DISABLE_ANGLE_SENSING},
    # AHF has no massage. Motor count still sizes the legacy covers.
    BED_TYPE_TIMOTION_AHF: frozenset({CONF_HAS_MASSAGE}),
    # These apps always show their massage page.
    BED_TYPE_ADJUSTAMATTRESS: _FIXED_LAYOUT | {CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING},
    BED_TYPE_ADJUSTABLE_BED: _FIXED_LAYOUT | _ALWAYS_MASSAGE,
    BED_TYPE_ADJUSTABLE_LUMBAR: _FIXED_LAYOUT | _ALWAYS_MASSAGE,
    BED_TYPE_STARCODE_ABM5_4: _FIXED_LAYOUT | _ALWAYS_MASSAGE,
    # The handset table sets the layout and massage; the receiver sets the protocol.
    BED_TYPE_FURNIMOVE: _FIXED_LAYOUT | {CONF_HAS_MASSAGE, CONF_PROTOCOL_VARIANT},
    BED_TYPE_STARCODE_M5X5: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_STARCODE_M1X12: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_SLEEP_SPA: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    # The app step asks for massage; the pulse count bounds a held control.
    BED_TYPE_FSM_RELAX: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_CARESSE_LIMOSS: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_STAWETT_REMOTE: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_LIMOSS_REMOTE: _APP_DEFINED,
    BED_TYPE_VIBRADORM_APP: _APP_DEFINED,
    BED_TYPE_VMATBASIC: _APP_DEFINED,
    BED_TYPE_MOTION_BED: _APP_DEFINED,
    BED_TYPE_ELECTROBED: _APP_DEFINED,
    "bedgear": _APP_DEFINED,
    "l2motion": _APP_DEFINED,
    BED_TYPE_AMBIENT: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    BED_TYPE_ERGOBED: _APP_DEFINED,
    BED_TYPE_ADJUSTABLE_LIFT_BED: _APP_DEFINED,
    BED_TYPE_MOODBASE: _APP_DEFINED,
    BED_TYPE_VIVASLEEP: _APP_DEFINED,
    BED_TYPE_HOLLYWOOD_DREAMS: _APP_DEFINED,
    BED_TYPE_MOTOMOTION: _APP_DEFINED,
    BED_TYPE_DOUBLESLEEP: _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT},
    BED_TYPE_SLEEPTRACKER: _APP_DEFINED,
    BED_TYPE_SLEEPYS_ELITE_APP: _APP_DEFINED,
    # The variant selects the Svane Remote app profile or Jensen LinOn.
    BED_TYPE_SVANE: _APP_DEFINED - {CONF_PROTOCOL_VARIANT},
    # The app's layout or model sets the axes and its own command cadence. The
    # Logicdata pulse count still bounds each held movement.
    BED_TYPE_MALOUF_APP: _FIXED_LAYOUT,
    BED_TYPE_LOGICDATA_APP: _FIXED_LAYOUT,
    BED_TYPE_SILVERMOTION: _FIXED_LAYOUT | {CONF_DISABLE_ANGLE_SENSING, CONF_PROTOCOL_VARIANT},
}
_OWNED_BY_VARIANT: Final[dict[tuple[str, str], frozenset[str]]] = {
    (BED_TYPE_KEESON, KEESON_VARIANT_COMFORTFURNITURE): frozenset({CONF_MOTOR_COUNT, CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING, CONF_MOTOR_PULSE_DELAY_MS}),
    # Nectar Move fixes two axes, has massage, and uses its own refresh interval.
    (BED_TYPE_OKIN_CST, OKIN_CST_VARIANT_NECTAR_MOVE): _NECTAR_MOVE,
    (BED_TYPE_KAIDI, KAIDI_VARIANT_FLOYD): _APP_DEFINED - {CONF_MOTOR_PULSE_COUNT, CONF_MOTOR_PULSE_DELAY_MS},
    (BED_TYPE_SVANE, SVANE_VARIANT_JENSEN_LINON): frozenset(),
    (BED_TYPE_STAR_ELEVATE, STAR_ELEVATE_VARIANT_M1X12): _FIXED_LAYOUT | {CONF_PROTOCOL_VARIANT},
    **{
        (BED_TYPE_KEESON, variant): frozenset(
            {CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING, CONF_MOTOR_PULSE_DELAY_MS}
        )
        for variant in ORE_GATT_ROUTED_VARIANTS
    },
    (BED_TYPE_KEESON, KEESON_VARIANT_OKIN_COMFORT_BED): frozenset(
        {CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING, CONF_MOTOR_PULSE_DELAY_MS}
    ),
    (BED_TYPE_KEESON, KEESON_VARIANT_AVANTI_BASES): frozenset(
        {CONF_HAS_MASSAGE, CONF_DISABLE_ANGLE_SENSING, CONF_MOTOR_PULSE_DELAY_MS}
    ),
    **{
        (BED_TYPE_KEESON, variant): _ALWAYS_MASSAGE
        for variant in (
            KEESON_VARIANT_INNOVA,
            KEESON_VARIANT_MAXCOIL_UNA,
            KEESON_VARIANT_DYNASTY_BASES,
            KEESON_VARIANT_AMERICANSTAR,
            KEESON_VARIANT_BEDSENSE_BASES,
            KEESON_VARIANT_HEAL_EVERY_NIGHT,
        )
    },
}


class _SetByProfile:
    """An owned field the profile sets from its answers or at runtime."""

    def __repr__(self) -> str:
        return "SET_BY_PROFILE"


SET_BY_PROFILE: Final = _SetByProfile()
# A question without a default: setup cannot finish until it is answered.
REQUIRED: Final = object()
# A question without a default that may stay unanswered.
OPTIONAL: Final = object()

Choices = Mapping[Any, str] | Callable[[Mapping[str, Any]], Mapping[Any, str]]


@dataclass(frozen=True, slots=True)
class FlowContext:
    """What a question or check may read beyond the staged setup."""

    hass: HomeAssistant
    # The entry Configure edits; None during setup.
    entry_id: str | None = None
    # Setup checks the connection before it saves, through a connectable scanner.
    verifiable: bool = False


ContextChoices = Callable[[FlowContext, Mapping[str, Any]], Mapping[Any, str]]


@dataclass(frozen=True, slots=True)
class Question:
    """One setup question; its answer is stored under ``key``.

    ``choices`` lists the answers and their labels, or derives them from the
    staged setup; without choices the question is yes or no, or free ``text``.
    ``default`` is a value, a function of the staged setup, or :data:`REQUIRED`.
    An ``advanced`` question sits in a collapsed Advanced section. ``when`` is
    the condition for asking it, a Home Assistant field condition on another
    answer of the same form, rendered as a native conditional field: a hidden
    question is neither required nor saved. ``staged_when`` limits when a
    staged answer is the default, for a value the profile set itself rather than
    the user. ``validator`` replaces the one the choices imply, for a range or a
    format. A ``searchable`` question's choices are a picker searched by label.
    A ``multiple`` question takes a list: several of its choices, or several
    lines of text. ``context_choices`` reads its choices from Home Assistant,
    such as other config entries, in place of ``choices``.
    """

    key: str
    choices: Choices | None = None
    default: Any = REQUIRED
    advanced: bool = False
    text: bool = False
    when: FieldCondition | list[FieldCondition] | None = None
    staged_when: FieldCondition | None = None
    validator: Any = None
    # A long list of choices is a picker the user can search by label.
    searchable: bool = False
    multiple: bool = False
    context_choices: ContextChoices | None = None
    # An optional value of its own ``validator`` that emptying the field removes.
    clearable: bool = False

    def asked(self, data: Mapping[str, Any]) -> bool:
        """Return True when the condition holds for these answers."""
        from homeassistant.helpers.field_visibility import is_field_visible

        return self.when is None or is_field_visible(self.when, data)

    def conditions(self) -> list[FieldCondition]:
        """Return the conditions for asking, all of which must hold."""
        if self.when is None:
            return []
        return self.when if isinstance(self.when, list) else [self.when]

    def condition_fields(self) -> frozenset[str]:
        """Return the fields the condition reads."""
        return frozenset(condition["field"] for condition in self.conditions())

    def options(
        self, data: Mapping[str, Any], context: FlowContext | None = None
    ) -> Mapping[Any, str] | None:
        if self.context_choices is not None:
            if context is None:
                raise ValueError(f"{self.key} reads its choices from Home Assistant")
            return self.context_choices(context, data)
        if self.choices is None or isinstance(self.choices, Mapping):
            return self.choices
        return self.choices(data)

    def default_for(self, data: Mapping[str, Any], context: FlowContext | None = None) -> Any:
        """Return the staged answer when it is still valid, else the declared default."""
        from homeassistant.helpers.field_visibility import is_field_visible

        if self.multiple:
            staged = data.get(self.key)
            return staged if isinstance(staged, list) else list(self.default)
        options = self.options(data, context)
        staged = data.get(self.key)
        if (
            staged is not None
            and (options is None or staged in options)
            and (self.staged_when is None or is_field_visible(self.staged_when, data))
        ):
            return staged
        default = self.default(data) if callable(self.default) else self.default
        if (
            options is not None
            and default not in (REQUIRED, OPTIONAL)
            and default not in options
        ):
            return REQUIRED
        return default


@dataclass(frozen=True, slots=True)
class SetupProfile:
    """What one profile asks in setup and Configure, and what it sets itself.

    ``owns`` maps each generic field the profile owns to its fixed value, or to
    :data:`SET_BY_PROFILE` when the profile derives it. ``validate`` returns
    errors by field for the staged setup with the answers applied, and
    ``derive`` returns the fields the profile computes from them. ``normalize``
    builds the staged setup from the previous one and the submitted answers,
    for a profile whose answers need cleaning or clear other settings. ``seed``
    fills setup's defaults from the bed's advertisement (the discovery that
    started setup, if any) before the first form; Configure never runs it.
    ``check`` returns errors that read Home Assistant, such as other config
    entries or the live link, once ``validate`` has none. ``imports`` names the
    modules the callbacks read that load only on demand (controllers and large
    tables); :func:`async_import_profile` imports them off the event loop.
    """

    owns: Mapping[str, Any] = field(default_factory=dict)
    questions: tuple[Question, ...] = ()
    validate: Callable[[Mapping[str, Any]], dict[str, str]] | None = None
    normalize: Callable[[Mapping[str, Any], Mapping[str, Any]], dict[str, Any]] | None = None
    derive: Callable[[Mapping[str, Any]], Mapping[str, Any]] | None = None
    title: Callable[[Mapping[str, Any]], str] | None = None
    seed: (
        Callable[
            [HomeAssistant, Mapping[str, Any], BluetoothServiceInfoBleak | None], dict[str, Any]
        ]
        | None
    ) = None
    check: Callable[[FlowContext, Mapping[str, Any]], dict[str, str]] | None = None
    imports: tuple[str, ...] = ()

    def errors(self, data: Mapping[str, Any], context: FlowContext) -> dict[str, str]:
        """Return the staged setup's errors by field, its own checks first."""
        errors = self.validate(data) if self.validate else {}
        if not errors and self.check is not None:
            errors = self.check(context, data)
        return errors

    def staged(self, previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
        """Return the staged setup with the answers applied."""
        if self.normalize is not None:
            return self.normalize(previous, answers)
        return {**previous, **answers}

    def fixed_values(self) -> dict[str, Any]:
        """Return the owned fields that have a fixed value."""
        return {key: value for key, value in self.owns.items() if value is not SET_BY_PROFILE}

    def settled(self, data: Mapping[str, Any]) -> dict[str, Any]:
        """Return what saving sets beyond the answers: fixed and derived fields."""
        return {**self.fixed_values(), **(self.derive(data) if self.derive else {})}

    def hidden(self) -> frozenset[str]:
        """Return the generic fields no generic form shows: owned or asked here."""
        asked = {question.key for question in self.questions} & GENERIC_FIELDS
        return frozenset(self.owns) | asked


def _apex_errors(data: Mapping[str, Any]) -> dict[str, str]:
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if variant not in CHOICES_WITH_CODE:
        return {CONF_PROTOCOL_VARIANT: "apex_remote_required"}
    try:
        resolve_apex(variant, data.get(REMOTE_CODE, ""))
    except ValueError:
        return {REMOTE_CODE: "apex_remote_code"}
    return {}


def _apex_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    index = resolve_apex(data.get(CONF_PROTOCOL_VARIANT), data.get(REMOTE_CODE, ""))
    return {CONF_HAS_MASSAGE: REMOTES[index].massage, CONF_PROTOCOL_VARIANT: f"apex_{index}"}


def _ormatek_smartbed_errors(data: Mapping[str, Any]) -> dict[str, str]:
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if variant not in ormatek_smartbed.CHOICES_WITH_CODE:
        return {CONF_PROTOCOL_VARIANT: "apex_remote_required"}
    try:
        ormatek_smartbed.resolve(variant, data.get(ormatek_smartbed.REMOTE_CODE, ""))
    except ValueError:
        return {ormatek_smartbed.REMOTE_CODE: "apex_remote_code"}
    return {}


def _ormatek_smartbed_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    index = ormatek_smartbed.resolve(
        data.get(CONF_PROTOCOL_VARIANT), data.get(ormatek_smartbed.REMOTE_CODE, "")
    )
    return {CONF_HAS_MASSAGE: ormatek_smartbed.REMOTES[index].massage,
            CONF_PROTOCOL_VARIANT: f"ormatek_{index}"}


def _jiecang_profile(data: Mapping[str, Any]) -> jiecang_profiles.JiecangProfile | None:
    return jiecang_profiles.APP_PROFILES.get(data.get(CONF_JIECANG_APP_PROFILE, ""))


def _jiecang_layouts(data: Mapping[str, Any]) -> Mapping[str, str]:
    profile = _jiecang_profile(data)
    keys = profile.layouts if profile is not None else JIECANG_APP_LAYOUTS
    manual = {key: JIECANG_APP_LAYOUTS[key] for key in keys}
    return {"auto": "Detect from bed", **manual} if profile is jiecang_profiles.DREAMASK_V2 else manual


def _jiecang_transports(data: Mapping[str, Any]) -> Mapping[str, str]:
    profile = _jiecang_profile(data)
    keys = ("auto", *profile.transports) if profile is not None else JIECANG_APP_TRANSPORTS
    return {key: JIECANG_APP_TRANSPORTS[key] for key in keys}


def _jiecang_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Require a layout and transport the selected app knows how to use."""
    profile = _jiecang_profile(data)
    if profile is None:
        return {CONF_JIECANG_APP_PROFILE: "jiecang_app_required"}
    error = (
        "comfort_motion_selection"
        if profile is jiecang_profiles.COMFORT_MOTION
        else "jiecang_app_required"
    )
    errors = {}
    if data.get(CONF_JIECANG_APP_LAYOUT) not in _jiecang_layouts(data):
        errors[CONF_JIECANG_APP_LAYOUT] = error
    if data.get(CONF_JIECANG_APP_TRANSPORT, "auto") not in ("auto", *profile.transports):
        errors[CONF_JIECANG_APP_TRANSPORT] = error
    return errors


def _jiecang_title(data: Mapping[str, Any]) -> str:
    from .const import JIECANG_APP_PROFILES

    return JIECANG_APP_PROFILES.get(data.get(CONF_JIECANG_APP_PROFILE, ""), "Jiecang app")


_JIECANG_APP_OWNS: Final = {
    CONF_MOTOR_COUNT: SET_BY_PROFILE,
    CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    CONF_DISABLE_ANGLE_SENSING: True,
}
_JIECANG_APP_LIGHT: Final = Question(CONF_HAS_LIGHT, default=HAS_LIGHT_DEFAULTS[BED_TYPE_JIECANG_APP])
_JIECANG_APP_TRANSPORT: Final = Question(
    CONF_JIECANG_APP_TRANSPORT, _jiecang_transports, "auto", advanced=True
)


def _mattress1st_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.mattress1st import confirmed_address

    if confirmed_address(data, data.get(CONF_ADDRESS)):
        return {}
    return {CONF_MATTRESS1ST_CONFIRMED_ADDRESS: "mattress1st_address_confirmation"}


def _aeroflex_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if not aeroflex.valid_layout(data):
        errors[CONF_PRODUCT_TYPE] = "aeroflex_layout_required"
    if not aeroflex.confirmed_address(data, data.get(CONF_ADDRESS)):
        errors[CONF_AEROFLEX_CONFIRMED_ADDRESS] = "aeroflex_address_confirmation"
    return errors


def _emons_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if data.get(CONF_PROTOCOL_VARIANT) not in emons.MODELS:
        errors[CONF_PROTOCOL_VARIANT] = "emons_model_required"
    address = data.get(CONF_ADDRESS)
    if not isinstance(address, str) or not emons.confirms_address(data, address):
        errors[CONF_EMONS_CONFIRMED_ADDRESS] = "emons_address_confirmation"
    return errors


def _hilding_anders_errors(data: Mapping[str, Any]) -> dict[str, str]:
    address = data.get(CONF_ADDRESS)
    if isinstance(address, str) and hilding_anders_confirms_address(data, address):
        return {}
    return {CONF_HILDING_ANDERS_RECEIVER_ADDRESS: "hilding_anders_address_confirmation"}


def _address_qualified_keeson(
    bed_type: str,
    confirmation_key: str,
    *,
    motor_count: int = 2,
    has_massage: bool = False,
    pulse_delay_ms: int = 100,
) -> SetupProfile:
    def validate(data: Mapping[str, Any]) -> dict[str, str]:
        from .profiles.keeson_qualified import RECEIVERS

        address = data.get(CONF_ADDRESS)
        if isinstance(address, str) and RECEIVERS[bed_type].is_confirmed(data, address):
            return {}
        return {confirmation_key: f"{bed_type}_address_confirmation"}

    return _asking(
        bed_type,
        questions=(Question(confirmation_key, text=True),),
        owns={
            CONF_MOTOR_COUNT: motor_count,
            CONF_HAS_MASSAGE: has_massage,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: pulse_delay_ms,
        },
        validate=validate,
    )


def _beyosa_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if not jiecang_profiles.beyosa_confirmation_matches(
        data.get(CONF_ADDRESS), data.get(CONF_BEYOSA_CONFIRMED_ADDRESS)
    ):
        errors[CONF_BEYOSA_CONFIRMED_ADDRESS] = "beyosa_address_confirmation"
    if data.get(CONF_BEYOSA_RECEIVER) not in jiecang_profiles.BEYOSA.receivers:
        errors[CONF_BEYOSA_RECEIVER] = "beyosa_receiver_required"
    if data.get(CONF_JIECANG_APP_LAYOUT, "standard_2") not in jiecang_profiles.BEYOSA.layouts:
        errors[CONF_JIECANG_APP_LAYOUT] = "invalid_variant_for_bed_type"
    return errors


def _logicdata_profile(data: Mapping[str, Any]) -> logicdata_profiles.LogicdataProfile | None:
    return logicdata_profiles.APP_PROFILES.get(data.get(CONF_LOGICDATA_APP_PROFILE, ""))


def _logicdata_layouts(data: Mapping[str, Any]) -> Mapping[str, str]:
    """The chosen app's layouts. A MOTIONrelax app's middle layout is its P2 answer."""
    profile = _logicdata_profile(data)
    keys = profile.layouts if profile is not None else LOGICDATA_APP_LAYOUTS
    if profile is not None and profile.session == "motionrelax":
        keys = [key for key in keys if key != "middle"]
    return {key: LOGICDATA_APP_LAYOUTS[key] for key in keys}


def _logicdata_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    """A MOTIONrelax app's P2 family runs the middle layout, which it never asks."""
    data = {**previous, **answers}
    profile = _logicdata_profile(data)
    if (
        profile is not None
        and profile.session == "motionrelax"
        and data.get(CONF_LOGICDATA_APP_FAMILY) == "p2"
    ):
        data[CONF_LOGICDATA_APP_LAYOUT] = "middle"
    return data


def _logicdata_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Require the app's own family, layout and transport; nothing is inferred."""
    profile = _logicdata_profile(data)
    if profile is None:
        return {CONF_LOGICDATA_APP_PROFILE: "logicdata_app_required"}
    errors = {}
    family = data.get(CONF_LOGICDATA_APP_FAMILY)
    layout = data.get(CONF_LOGICDATA_APP_LAYOUT)
    if family not in LOGICDATA_APP_FAMILIES:
        errors[CONF_LOGICDATA_APP_FAMILY] = "logicdata_app_required"
    elif layout not in profile.layouts:
        errors[CONF_LOGICDATA_APP_LAYOUT] = (
            "logicdata_app_sleep_smart_layout"
            if profile.session == "sleep_smart"
            else "logicdata_app_family_layout"
        )
    elif profile.session == "motionrelax" and (family == "p2") != (layout == "middle"):
        errors[CONF_LOGICDATA_APP_LAYOUT] = "logicdata_app_family_layout"
    if data.get(CONF_LOGICDATA_APP_TRANSPORT, "auto") not in LOGICDATA_APP_TRANSPORTS:
        errors[CONF_LOGICDATA_APP_TRANSPORT] = "logicdata_app_required"
    return errors


def _logicdata_title(data: Mapping[str, Any]) -> str:
    return LOGICDATA_APP_PROFILES.get(data.get(CONF_LOGICDATA_APP_PROFILE, ""), "LOGICDATA app")


# A MOTIONrelax app asks its layout only for the P1 family.
_LOGICDATA_P1: Final[FieldCondition] = {"field": CONF_LOGICDATA_APP_FAMILY, "value": "p1"}
# The app's layout sets the axes and its own cadence; its pulse count still
# bounds each held movement, and none of these apps reports positions.
_LOGICDATA_OWNS: Final[Mapping[str, Any]] = {
    CONF_MOTOR_COUNT: SET_BY_PROFILE,
    CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    CONF_DISABLE_ANGLE_SENSING: True,
}


def _logicdata_questions(
    *, app: bool = False, layout_when: FieldCondition | None = None
) -> tuple[Question, ...]:
    return (
        *((Question(CONF_LOGICDATA_APP_PROFILE, LOGICDATA_APP_PROFILES),) if app else ()),
        Question(CONF_LOGICDATA_APP_FAMILY, LOGICDATA_APP_FAMILIES),
        Question(CONF_LOGICDATA_APP_LAYOUT, _logicdata_layouts, when=layout_when),
        Question(CONF_HAS_LIGHT, default=HAS_LIGHT_DEFAULTS[BED_TYPE_LOGICDATA_APP]),
        Question(CONF_LOGICDATA_APP_TRANSPORT, LOGICDATA_APP_TRANSPORTS, "auto", advanced=True),
    )


_DECLARED: Final[dict[str, SetupProfile]] = {
    "intellibed": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_PROTOCOL_VARIANT, {"old": "Old / white remote", "hhc": "HHC / silver remote"}),),
        title=lambda data: "Intellibed Sleep Genius",
    ),
    BED_TYPE_SILVERMOTION: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_MOTOR_PULSE_DELAY_MS: 150,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, {"queen": "Queen", "king": "King", "twin_xl": "Twin XL"}, "queen"),
            Question(CONF_HAS_MASSAGE, default=True),
        ),
        title=lambda data: "SILVERmotion Android",
    ),
    **{
        app: SetupProfile(owns={
            CONF_MOTOR_COUNT: count,  # Maximum visible controls, selected at entry.
            CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 50, CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
        })
        for app, count in ((BED_TYPE_ICTRL_X1, 3), (BED_TYPE_ICTRL_K1, 3), (BED_TYPE_ICTRL_B1, 1))
    },
    **dict.fromkeys(("smart_comfort_synargy", "smart_comfort_synergy"), SetupProfile(owns={
        CONF_MOTOR_COUNT: 3, CONF_HAS_MASSAGE: False, CONF_MOTOR_PULSE_COUNT: 10,
        CONF_MOTOR_PULSE_DELAY_MS: 100, CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
    })),
    # The family step asks the app; the app's layout sets the axes and its own
    # cadence, and none of these apps reports positions.
    BED_TYPE_JIECANG_APP: SetupProfile(
        owns=_JIECANG_APP_OWNS,
        questions=(
            Question(CONF_JIECANG_APP_LAYOUT, _jiecang_layouts),
            _JIECANG_APP_LIGHT,
            _JIECANG_APP_TRANSPORT,
        ),
        validate=_jiecang_errors,
        title=_jiecang_title,
    ),
    f"{BED_TYPE_JIECANG_APP}@{jiecang_profiles.DREAMASK_V2.key}": SetupProfile(
        owns=_JIECANG_APP_OWNS,
        questions=(
            Question(CONF_JIECANG_APP_LAYOUT, _jiecang_layouts, "auto"),
            _JIECANG_APP_LIGHT,
            Question(CONF_HAS_MASSAGE, default=False),
            _JIECANG_APP_TRANSPORT,
        ),
        validate=_jiecang_errors,
        title=_jiecang_title,
    ),
    f"{BED_TYPE_JIECANG_APP}@{JIECANG_DREAMOTION_108}": SetupProfile(
        owns={**_JIECANG_APP_OWNS, CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(
            Question(CONF_JIECANG_APP_LAYOUT, _jiecang_layouts),
            _JIECANG_APP_LIGHT,
            _JIECANG_APP_TRANSPORT,
            Question(CONF_HAS_MASSAGE, default=False),
        ),
        validate=_jiecang_errors,
        derive=lambda data: {CONF_MOTOR_COUNT: jiecang_profiles.motor_count(data[CONF_JIECANG_APP_LAYOUT])},
        title=_jiecang_title,
    ),
    BED_TYPE_BEYOSA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: jiecang_profiles.BEYOSA.hold.repeat_ms,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
        },
        questions=(
            Question(CONF_BEYOSA_CONFIRMED_ADDRESS, text=True),
            Question(CONF_BEYOSA_RECEIVER, {"g1": "FF12", "g3": "FE60"}),
            Question(
                CONF_JIECANG_APP_LAYOUT,
                {layout: JIECANG_APP_LAYOUTS[layout] for layout in jiecang_profiles.BEYOSA.layouts},
                "standard_2",
            ),
            Question(CONF_HAS_MASSAGE, default=False),
            Question(CONF_HAS_LIGHT, default=False),
        ),
        validate=_beyosa_errors,
        derive=lambda data: {
            CONF_MOTOR_COUNT: jiecang_profiles.motor_count(
                data.get(CONF_JIECANG_APP_LAYOUT, "standard_2")
            ),
        },
        title=lambda _data: "Beyosa",
    ),
    # The family step asks the app. An entry switched in from another bed type
    # with Configure's bed-type list answers the app here too.
    BED_TYPE_LOGICDATA_APP: SetupProfile(
        owns=_LOGICDATA_OWNS,
        questions=_logicdata_questions(app=True),
        validate=_logicdata_errors,
        title=_logicdata_title,
    ),
    **{
        f"{BED_TYPE_LOGICDATA_APP}@{app}": SetupProfile(
            owns=_LOGICDATA_OWNS,
            questions=_logicdata_questions(layout_when=_LOGICDATA_P1),
            normalize=_logicdata_normalize,
            validate=_logicdata_errors,
            title=_logicdata_title,
        )
        for app in ("phone", "tablet")
    },
    # Sleep Smart's two-motor layout or split series, under either family.
    f"{BED_TYPE_LOGICDATA_APP}@sleep_smart": SetupProfile(
        owns=_LOGICDATA_OWNS,
        questions=_logicdata_questions(),
        validate=_logicdata_errors,
        title=_logicdata_title,
    ),
}


def _owned_only(fields: frozenset[str]) -> SetupProfile:
    return SetupProfile(owns=dict.fromkeys(fields, SET_BY_PROFILE))


def _routes(bed_type: str) -> Callable[[Mapping[str, Any]], Mapping[Any, str]]:
    def choices(data: Mapping[str, Any]) -> Mapping[Any, str]:
        from .config_flow import _labelled_routes, get_variants_for_bed_type

        routes = dict(_labelled_routes(bed_type))
        # A saved route that new setups no longer offer stays this entry's choice.
        saved = data.get(CONF_PROTOCOL_VARIANT)
        variants = get_variants_for_bed_type(bed_type) or {}
        if data.get(CONF_BED_TYPE) == bed_type and saved in variants and saved not in routes:
            routes[saved] = variants[saved]
        return routes

    return choices


def _banville_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    profile = banville_app.PROFILES.get(data.get(CONF_PROTOCOL_VARIANT))
    if profile is None:
        return {}
    return {CONF_MOTOR_COUNT: profile.motors, CONF_HAS_MASSAGE: profile.has_massage}


def _motor_counts(bed_type: str) -> Callable[[Mapping[str, Any]], Mapping[Any, str]]:
    def choices(data: Mapping[str, Any]) -> Mapping[Any, str]:
        from .config_flow import _motor_count_options

        variant = data.get(CONF_PROTOCOL_VARIANT)
        counts = _motor_count_options(bed_type, variant if isinstance(variant, str) else "auto")
        return {count: str(count) for count in counts}

    return choices


def _angle_sensing(bed_type: str, variant: str = VARIANT_AUTO) -> tuple[Question, ...]:
    """Ask whether to ignore a route's position reports; a route without them asks nothing."""
    if not bed_type_has_position_feedback(bed_type, variant):
        return ()
    return (Question(CONF_DISABLE_ANGLE_SENSING, default=False),)


def _furnimove_handsets(data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.furnimove.profiles import furnimove_handset_choices

    return furnimove_handset_choices(data.get(CONF_FURNIMOVE_REMOTE))


def _furnimove_errors(data: Mapping[str, Any]) -> dict[str, str]:
    if data.get(CONF_FURNIMOVE_REMOTE) not in _furnimove_handsets(data):
        return {CONF_FURNIMOVE_REMOTE: "furnimove_remote_required"}
    return {}


def _furnimove_table(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """The handset's table sets the motors and massage."""
    from .beds.furnimove.profiles import get_furnimove_profile

    profile = get_furnimove_profile(data[CONF_FURNIMOVE_REMOTE])
    return {
        CONF_FURNIMOVE_REMOTE: profile.handset_id,
        CONF_MOTOR_COUNT: profile.motor_count,
        CONF_HAS_MASSAGE: bool(profile.by_type("massage-function")),
    }


def _leggett_gen2_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Keep the split-head choice attached to the advertised product of this receiver."""
    from homeassistant.components import bluetooth

    seeded = dict(data)
    address = data.get(CONF_ADDRESS)
    if not isinstance(address, str):
        return seeded
    latest = bluetooth.async_last_service_info(hass, address, connectable=False)
    if latest is None and discovered is not None and discovered.address.upper() == address.upper():
        latest = discovered
    if latest is None or (product := compute_product_id(latest.manufacturer_data)) is None:
        return seeded
    if product != seeded.get(CONF_LEGGETT_GEN2_PRODUCT_ID):
        seeded.pop(CONF_LEGGETT_GEN2_SPLIT_HEAD, None)
    seeded[CONF_LEGGETT_GEN2_PRODUCT_ID] = product
    if configured_product_id(seeded) is None:
        seeded.pop(CONF_LEGGETT_GEN2_PRODUCT_ID, None)
    return seeded


_LP_LEGACY_MODES: Final[Mapping[Any, str]] = {"legacy": "Legacy", "framed": "Framed"}


def _lp_legacy_codes(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    return {code: code for code in LP_LEGACY_PROFILE_CODES}


def _uuid_text(value: object) -> str:
    """Return a UUID in canonical form, or the trimmed text when it is not one."""
    raw = str(value or "").strip()
    try:
        return str(UUID(raw))
    except ValueError:
        return raw


def _lp_legacy_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    data = {**previous, **answers}
    # Only answered fields are cleaned, so an unanswered one stays required.
    if CONF_LP_LEGACY_MODEL in data:
        data[CONF_LP_LEGACY_MODEL] = str(data[CONF_LP_LEGACY_MODEL]).strip().upper()
    for key in (CONF_LP_LEGACY_WRITE_UUID, CONF_LP_LEGACY_READ_UUID):
        if key in data:
            data[key] = _uuid_text(data[key])
    return data


def _lp_legacy_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Reject incomplete protocol settings; nothing is guessed from the bed."""
    errors: dict[str, str] = {}
    if data.get(CONF_LP_LEGACY_MODEL) not in _lp_legacy_codes(data):
        errors[CONF_LP_LEGACY_MODEL] = "invalid_lp_legacy_model"
    if data.get(CONF_LP_LEGACY_MODE) not in _LP_LEGACY_MODES:
        errors[CONF_LP_LEGACY_MODE] = "invalid_lp_legacy_mode"
    for key in (CONF_LP_LEGACY_WRITE_UUID, CONF_LP_LEGACY_READ_UUID):
        value = data.get(key, "")
        if key == CONF_LP_LEGACY_READ_UUID and not value:
            continue
        try:
            UUID(str(value))
        except ValueError:
            errors[key] = "invalid_characteristic_uuid"
    return errors


# The 2M, 3M and 4M screens of the ORE and INNOVA apps (keeson.md).
_APP_SCREENS: Final[Mapping[Any, str]] = {
    2: "2M: back and feet",
    3: "3M: back, feet and head",
    4: "4M: back, feet, waist and lumbar",
}
_SCREEN_VARIANTS: Final = (
    *sorted(ORE_GATT_ROUTED_VARIANTS),
    KEESON_VARIANT_AVANTI_BASES,
    KEESON_VARIANT_OKIN_COMFORT_BED,
    KEESON_VARIANT_AMERICANSTAR,
    KEESON_VARIANT_BEDSENSE_BASES,
    KEESON_VARIANT_DYNASTY_BASES,
    KEESON_VARIANT_INNOVA,
    KEESON_VARIANT_MAXCOIL_UNA,
)

_BASE: Final[dict[str, SetupProfile]] = {
    **{key: _owned_only(fields) for key, fields in _OWNED_BY_BED_TYPE.items()},
    **{f"{bed}:{variant}": _owned_only(fields) for (bed, variant), fields in _OWNED_BY_VARIANT.items()},
}


def _vibradorm_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    """Clear retained settings an answer no longer allows, and the stale app metadata."""
    from .config_flow import _vibradorm_app_data

    data = _vibradorm_app_data(previous, answers)
    if any(
        data.get(key) != previous.get(key)
        for key in (CONF_VIBRADORM_CONTROL_TYPE, CONF_VIBRADORM_VMAT_REMOTE)
    ):
        data.pop(CONF_VIBRADORM_APP_METADATA, None)
    return data


def _vibradorm_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .config_flow import _vibradorm_app_errors

    return _vibradorm_app_errors(data)


def _vibradorm_profile(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """The validated app profile sets the motor groups and massage."""
    from .profiles.vibradorm import validate_vibradorm_app_profile

    control = data[CONF_VIBRADORM_CONTROL_TYPE]
    profile = validate_vibradorm_app_profile(
        data[CONF_VIBRADORM_APP_PROFILE],
        "other" if control == "other" else int(control),
        restored=data[CONF_VIBRADORM_RESTORED],
        floor_light=data[CONF_VIBRADORM_FLOOR_LIGHT],
        rgb=data[CONF_VIBRADORM_RGB],
        massage=data[CONF_HAS_MASSAGE],
        light_extension=data[CONF_VIBRADORM_LIGHT_EXTENSION],
        remote=data.get(CONF_VIBRADORM_VMAT_REMOTE),
    )
    return {
        CONF_MOTOR_COUNT: max(2, len(profile.groups)),
        CONF_HAS_MASSAGE: profile.massage,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_USER_SET: False,
    }


def _vibradorm_title(data: Mapping[str, Any]) -> str:
    """The app or V-MAT Basic product, and the remote or controls chosen for it."""
    if data.get(CONF_BED_TYPE) == BED_TYPE_VMATBASIC:
        product = VMATBASIC_PROFILES.get(data.get(CONF_VMATBASIC_PROFILE, ""))
        return f"V-MAT Basic: {product}" if product else "V-MAT Basic"
    app = data.get(CONF_VIBRADORM_APP_PROFILE, "")
    control = str(data.get(CONF_VIBRADORM_CONTROL_TYPE))
    if app in VIBRADORM_NORDIC_APPS:
        from .profiles.vibradorm import app_remotes

        remotes = app_remotes(app)

        remote = data.get(CONF_VIBRADORM_VMAT_REMOTE)
        detail = (
            remotes[remote].title(remote)
            if isinstance(remote, str) and remote in remotes else None
        )
    elif app == "werkmeister":
        detail = VIBRADORM_WERKMEISTER_CONTROLS.get(control)
    elif data.get(CONF_VIBRADORM_RESTORED):
        detail = VIBRADORM_RESTORED_CONTROLS.get(control)
    else:
        detail = "Standard controls"
    name = VIBRADORM_APP_PROFILES.get(app, "Vibradorm app")
    return f"{name}: {detail}" if detail else name


def _vmat_remotes(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .profiles.vibradorm import app_remotes

    return {
        remote: profile.title(remote)
        for remote, profile in app_remotes(_data[CONF_VIBRADORM_APP_PROFILE]).items()
    }


def _vmatbasic_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    from .config_flow import _vmatbasic_data

    return _vmatbasic_data(previous, answers)


def _vmatbasic_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .config_flow import _vmatbasic_errors as errors

    return errors(data)


def vmatbasic_integer(value: object) -> int:
    """Keep whole numeric form values without silently truncating fractions."""
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError as error:
            raise vol.Invalid("Expected a whole number") from error
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise vol.Invalid("Expected a whole number")
    if not math.isfinite(value) or value != int(value):
        raise vol.Invalid("Expected a whole number")
    return int(value)


# HA registers selectors with a decorator typed as returning type[Selector],
# so ty sees the concrete selector names as variables, not classes.
class _WholeNumber(NumberSelector):  # ty: ignore[unsupported-base]
    """A number box up to ``maximum`` that saves a whole number and rejects a fraction.

    A plain function cannot be a form field: Home Assistant fails to serialize
    it and the step never renders (#1160). The product's own range is checked
    on save.
    """

    def __init__(self, maximum: int) -> None:
        super().__init__(
            NumberSelectorConfig(min=0, max=maximum, step=1, mode=NumberSelectorMode.BOX)
        )

    def __call__(self, data: Any) -> int:
        value = vmatbasic_integer(data)
        # Home Assistant's selector typing does not declare __call__.
        cast(Any, super()).__call__(value)
        return value


_RESTORED: Final[FieldCondition] = {"field": CONF_VIBRADORM_RESTORED, "value": True}
_FLOOR_PRODUCTS: Final[FieldCondition] = {
    "field": CONF_VMATBASIC_PROFILE,
    "operator": ConditionOperator.IN,
    "value": ["cbi", "xtbox"],
}


# Factory-test layouts, and the ZRS6 screen that only picks another layout.
_CLASSIC_EXCLUDED: Final = frozenset({"TEST", "RMCS", "ZRS6"})


def _classic_layouts(data: Mapping[str, Any]) -> Mapping[Any, str]:
    """The chosen app's own layout codes, aliases and ZRS6 layout picks."""
    from .beds.richmat_classic.models import LAYOUT_PICKER_CHOICES, MANUAL_ALIASES, MODEL_CHOICES
    from .profiles import dreamlab, tss_remote
    from .profiles.richmat_resource_apps import APPS

    app = str(data.get(CONF_PROTOCOL_VARIANT, ""))
    codes = {
        *MODEL_CHOICES.get(app, ()),
        *MANUAL_ALIASES.get(app, {}),
        *LAYOUT_PICKER_CHOICES.get(app, {}),
    } - _CLASSIC_EXCLUDED
    if app == dreamlab.APP:
        codes -= dreamlab.NON_CONTROL_LAYOUTS
    if app == tss_remote.APP:
        codes -= tss_remote.NON_CONTROL_LAYOUTS | tss_remote.NAVIGATION.keys()
        codes -= {k for k, v in tss_remote.ALIASES.items() if v not in tss_remote.LAYOUTS or v in tss_remote.NAVIGATION}
    if app == "bedsmart":
        from .profiles.bedsmart import ALIASES, EXCLUDED_LAYOUTS, NAVIGATION_LAYOUTS

        unavailable = EXCLUDED_LAYOUTS | NAVIGATION_LAYOUTS.keys()
        codes -= unavailable | {k for k, v in ALIASES.items() if v in unavailable}
    if app == "innova2":
        from .profiles.innova_control import EXCLUDED_LAYOUTS as INNOVA_CONTROL_EXCLUDED_LAYOUTS

        codes -= INNOVA_CONTROL_EXCLUDED_LAYOUTS | {
            alias
            for alias, layout in MANUAL_ALIASES.get(app, {}).items()
            if layout in INNOVA_CONTROL_EXCLUDED_LAYOUTS
        }
    if app == "homezone":
        from .profiles.homezone import EXCLUDED_LAYOUTS as HOMEZONE_EXCLUDED_LAYOUTS

        codes -= HOMEZONE_EXCLUDED_LAYOUTS
    if app == "lp2":
        codes -= {"209A05", "6HRM", "QRRM", "ZRS3"}
    if app in ("luunarise2", "powercool", "sleepfunction", "baseremote", "dynasty"):
        codes -= {"WFRM", "FWRM"}
    if app == "sleepfunction":
        from .profiles.sleepfunction import PICKER_LAYOUTS

        codes -= PICKER_LAYOUTS
    if app in APPS:
        codes -= APPS[app].excluded_layouts
    if app == "jerome2":
        from .profiles.jerome2 import EXCLUDED_LAYOUTS as JEROME_EXCLUDED_LAYOUTS

        codes -= JEROME_EXCLUDED_LAYOUTS
    from .profiles import maxprime

    if app == maxprime.APP:
        codes -= maxprime.NAVIGATION.keys()
        return {code: code.replace(":", " → ") for code in sorted(codes)}
    return {code: code for code in sorted(codes)}


def _classic_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve an alias or a ZRS6 pick to the layout the app opens."""
    from .beds.richmat_classic.models import LAYOUT_PICKER_CHOICES, MANUAL_ALIASES

    data = {**previous, **answers}
    if CONF_PRODUCT_TYPE in answers:
        app = str(data.get(CONF_PROTOCOL_VARIANT, ""))
        from .profiles import maxprime

        raw = str(data[CONF_PRODUCT_TYPE])
        if app == maxprime.APP:
            data[CONF_PRODUCT_TYPE] = (
                LAYOUT_PICKER_CHOICES[app].get(raw) or maxprime.manual_layout(raw) or raw
            )
            return data
        layout = raw.strip().upper()
        layout = MANUAL_ALIASES.get(app, {}).get(layout, layout)
        data[CONF_PRODUCT_TYPE] = LAYOUT_PICKER_CHOICES.get(app, {}).get(layout, layout)
    return data


def _classic_layout_default(data: Mapping[str, Any]) -> Any:
    from .profiles import dreamlab, tss_remote

    name = data.get(CONF_BLE_DEVICE_NAME)
    if data.get(CONF_PROTOCOL_VARIANT) == dreamlab.APP and isinstance(name, str):
        return dreamlab.layout_from_name(name) or REQUIRED
    if data.get(CONF_PROTOCOL_VARIANT) == tss_remote.APP and isinstance(name, str):
        return tss_remote.layout_from_name(name) or REQUIRED
    return REQUIRED


def _classic_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Require a layout the chosen app ships; a shared service never selects one."""
    from .beds.richmat_classic.models import MODEL_CHOICES
    from .profiles import dreamlab, tss_remote
    from .profiles.richmat_resource_apps import APPS

    layout = data.get(CONF_PRODUCT_TYPE)
    shipped = MODEL_CHOICES.get(str(data.get(CONF_PROTOCOL_VARIANT, "")), ())
    excluded = _CLASSIC_EXCLUDED
    if data.get(CONF_PROTOCOL_VARIANT) == dreamlab.APP:
        excluded = excluded | dreamlab.NON_CONTROL_LAYOUTS
    if data.get(CONF_PROTOCOL_VARIANT) == tss_remote.APP:
        excluded = excluded | tss_remote.NON_CONTROL_LAYOUTS | tss_remote.NAVIGATION.keys()
    if data.get(CONF_PROTOCOL_VARIANT) in ("luunarise2", "powercool", "sleepfunction", "baseremote", "dynasty"):
        excluded = excluded | {"WFRM", "FWRM"}
    if data.get(CONF_PROTOCOL_VARIANT) == "sleepfunction":
        from .profiles.sleepfunction import PICKER_LAYOUTS

        excluded = excluded | PICKER_LAYOUTS
    if (profile := APPS.get(str(data.get(CONF_PROTOCOL_VARIANT, "")))) is not None:
        excluded = excluded | profile.excluded_layouts
    if data.get(CONF_PROTOCOL_VARIANT) == "bedsmart":
        from .profiles.bedsmart import EXCLUDED_LAYOUTS, NAVIGATION_LAYOUTS

        excluded = excluded | EXCLUDED_LAYOUTS | NAVIGATION_LAYOUTS.keys()
    if data.get(CONF_PROTOCOL_VARIANT) == "innova2":
        from .profiles.innova_control import EXCLUDED_LAYOUTS as INNOVA_CONTROL_EXCLUDED

        excluded |= INNOVA_CONTROL_EXCLUDED
    if data.get(CONF_PROTOCOL_VARIANT) == "homezone":
        from .profiles.homezone import EXCLUDED_LAYOUTS as HOMEZONE_EXCLUDED_LAYOUTS

        excluded = excluded | HOMEZONE_EXCLUDED_LAYOUTS
    if data.get(CONF_PROTOCOL_VARIANT) == "lp2":
        excluded = excluded | {"209A05", "6HRM", "QRRM", "ZRS3"}
    if data.get(CONF_PROTOCOL_VARIANT) == "jerome2":
        from .profiles.jerome2 import EXCLUDED_LAYOUTS as JEROME_EXCLUDED_LAYOUTS

        excluded = excluded | JEROME_EXCLUDED_LAYOUTS
    from .profiles import maxprime

    if data.get(CONF_PROTOCOL_VARIANT) == maxprime.APP:
        excluded |= maxprime.NAVIGATION.keys()
    if layout in excluded or layout not in shipped:
        return {CONF_PRODUCT_TYPE: "richmat_classic_layout"}
    return {}


def _heka_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    model = heka.advertised(advertised_local_name(discovered) or "")
    if model and data.get(CONF_PROTOCOL_VARIANT) in (None, "auto"):
        return {**data, CONF_PROTOCOL_VARIANT: model}
    return dict(data)


def _zleep_seed(
    app: zleep.App,
    hass: HomeAssistant,
    data: Mapping[str, Any],
    discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    address = data.get(CONF_ADDRESS)
    if discovered is None and isinstance(address, str):
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    found = zleep.identify(discovered.service_data) if discovered is not None else None
    if found is None or zleep.trusted_product(app, found[1]) is None:
        return dict(data)
    return {**data, CONF_PROTOCOL_VARIANT: found[0].key}


def _zleep_title(app: zleep.App, data: Mapping[str, Any]) -> str:
    return f"{app.name.split()[0]} {zleep.CHOICES.get(data.get(CONF_PROTOCOL_VARIANT), 'AI')}"


def _fitbed_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    kind = fitbed.advertised(advertised_local_name(discovered))
    if kind and data.get(CONF_PROTOCOL_VARIANT) in (None, "auto"):
        return {**data, CONF_PROTOCOL_VARIANT: kind}
    return dict(data)


def _orthowell_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    dialect = orthowell.dialect(advertised_local_name(discovered))
    if dialect and data.get(CONF_PROTOCOL_VARIANT) in (None, "auto"):
        return {**data, CONF_PROTOCOL_VARIANT: dialect}
    return dict(data)


def _orthowell_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    """OrthoWell Smart renames a new pump, behind a password, before it can use it."""
    from homeassistant.components import bluetooth

    from .bluetooth_transport import advertised_local_name

    address = data.get(CONF_ADDRESS) or ""
    found = [
        info
        for connectable in (True, False)
        if (
            info := bluetooth.async_last_service_info(
                context.hass, address, connectable=connectable
            )
        )
    ]
    found.sort(key=lambda info: info.time, reverse=True)
    # A cached name can still be the one from before the app renamed the pump.
    name = orthowell.pump_name(
        [
            *map(advertised_local_name, found),
            *(name for info in found for name in (info.name, info.device.name)),
        ]
    )
    if name and name.startswith(orthowell.FACTORY_PREFIX):
        return {CONF_PROTOCOL_VARIANT: "orthowell_factory_name"}
    return {}


def _glamour_seed(
    app: glamour.App,
    _hass: HomeAssistant,
    data: Mapping[str, Any],
    discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    receiver = app.receiver(advertised_local_name(discovered))
    if receiver and data.get(CONF_PROTOCOL_VARIANT) in (None, "auto"):
        return {**data, CONF_PROTOCOL_VARIANT: receiver}
    return dict(data)


def _smart_base_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    if (name := advertised_local_name(discovered)) and CONF_PRODUCT_TYPE not in data:
        layout = smart_base_receiver_layout(name)
        if layout == "A8RM":
            return {**data, CONF_PRODUCT_TYPE: SMART_BASE_A8RM.product}
        if layout and smart_base_layout(SMART_BASE_A8RM, layout) is not None:
            return {**data, CONF_PRODUCT_TYPE: layout}
    return dict(data)


def _flexsteel_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name
    from .profiles.flexsteel_pulse import identify

    result = dict(data)
    if discovered is not None:
        name = advertised_local_name(discovered) or discovered.name
        result[CONF_BLE_DEVICE_NAME] = name
        if data.get(CONF_PROTOCOL_VARIANT) in (None, VARIANT_AUTO):
            if (model := identify(name, discovered.manufacturer_data)) is not None:
                result[CONF_PROTOCOL_VARIANT] = model.key
    return result


def _flexsteel_models(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.flexsteel_pulse import MODEL_LABELS

    return MODEL_LABELS


def _flexsteel_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.flexsteel_pulse import MODELS, ashley_motors

    model = MODELS.get(data.get(CONF_PROTOCOL_VARIANT))
    if model is None:
        return {}
    name = str(data.get(CONF_BLE_DEVICE_NAME, ""))
    return {
        **_NO_PULSE_CHOICE,
        CONF_MOTOR_COUNT: ashley_motors(model.key, name) or max(1, model.motors),
        CONF_HAS_MASSAGE: model.key in ("audio", "rush", "sofa_okin", "kuka", "dot_air", "dot_sonic", "palliser"),
    }


def _easy_rest_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    if (name := advertised_local_name(discovered)) and CONF_PRODUCT_TYPE not in data:
        if name == EASY_REST_A8RM.receiver_name:
            return {**data, CONF_PRODUCT_TYPE: EASY_REST_A8RM.product}
        layout = a8rm_receiver_layout(name)
        if layout == "OTRM" and hass.config.language.partition("-")[0] == "ru":
            layout = "O0RM"
        if layout and smart_base_layout(EASY_REST_A8RM, layout) is not None:
            return {**data, CONF_PRODUCT_TYPE: layout}
    return dict(data)


def _classic_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """Suggest a layout using the selected app's discovery rules."""
    from .bluetooth_transport import advertised_local_name
    from .profiles import dreamlab, maxprime, tss_remote

    if discovered is None:
        return dict(data)
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if variant in (dreamlab.APP, tss_remote.APP):
        name = advertised_local_name(discovered)
        if name is not None and (dreamlab.scan_matches(name) if variant == dreamlab.APP else tss_remote.scan_matches(name)):
            return {**data, CONF_BLE_DEVICE_NAME: name}
        return dict(data)
    if variant == "innova2":
        from .beds.richmat_classic.profiles import resolve_layout
        from .profiles import innova_control

        name = advertised_local_name(discovered)
        if name is None or not innova_control.scan_matches(name):
            return dict(data)
        seeded = {**data, CONF_BLE_DEVICE_NAME: name}
        if "209A05" not in name.upper():
            try:
                layout = resolve_layout("innova2", name, from_name=True,
                                        russian=hass.config.language.partition("-")[0] == "ru")
            except ValueError:
                return seeded
            if layout not in innova_control.EXCLUDED_LAYOUTS:
                seeded.setdefault(CONF_PRODUCT_TYPE, layout)
        return seeded
    if (page_app := richmat_page_apps.APPS.get(str(variant))) is not None:
        name = advertised_local_name(discovered)
        if name is None or not page_app.scan_matches(name):
            return dict(data)
        seeded = {**data, CONF_BLE_DEVICE_NAME: name}
        layout = page_app.layout_for_name(
            name, russian=hass.config.language.partition("-")[0] == "ru"
        )
        if layout is not None:
            seeded.setdefault(CONF_PRODUCT_TYPE, layout)
        return seeded
    if variant != maxprime.APP:
        return dict(data)
    seeded = _discovered_name_seed(hass, data, discovered)
    offered_services = {uuid.lower() for uuid in discovered.service_uuids}
    if offered_services & maxprime.RECEIVER_SERVICES:
        layout = maxprime.advertised_layout(
            discovered.name, russian=hass.config.language.partition("-")[0] == "ru"
        )
        if layout and layout not in maxprime.NAVIGATION:
            seeded.setdefault(CONF_PRODUCT_TYPE, layout)
    return seeded


def _classic_title(data: Mapping[str, Any]) -> str:
    from .beds.richmat_classic.profiles import APP_NAMES

    return APP_NAMES.get(str(data.get(CONF_PROTOCOL_VARIANT, "")), "Classic Richmat app")


def _blbm_title(data: Mapping[str, Any]) -> str:
    layout = richmat_blbm.LAYOUTS.get(str(data.get(CONF_PRODUCT_TYPE, "")))
    return f"{richmat_blbm.NAME} · {layout.label}" if layout is not None else richmat_blbm.NAME


def _svenson_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    name = advertised_local_name(discovered)
    return {**data, CONF_BLE_DEVICE_NAME: name} if name else dict(data)


def _svenson_layout_choices(data: Mapping[str, Any]) -> Mapping[str, str]:
    choices = svenson.layouts_for_name(data.get(CONF_BLE_DEVICE_NAME)) or tuple(svenson.LAYOUTS)
    return {code: code for code in choices}


def _early_layout_choices(data: Mapping[str, Any]) -> Mapping[str, str]:
    """The app's layouts, or the few its chooser offers for this Bluetooth name."""
    app = str(data[CONF_PROTOCOL_VARIANT])
    named = richmat_early.layouts_for_name(app, data.get(CONF_BLE_DEVICE_NAME))
    codes = named if len(named) > 1 else sorted(richmat_early.layouts(app))
    return {code: code for code in codes}


def _early_layout_default(data: Mapping[str, Any]) -> Any:
    named = richmat_early.layouts_for_name(
        str(data[CONF_PROTOCOL_VARIANT]), data.get(CONF_BLE_DEVICE_NAME)
    )
    return named[0] if len(named) == 1 else REQUIRED


def _early_errors(data: Mapping[str, Any]) -> dict[str, str]:
    if data.get(CONF_PRODUCT_TYPE) in richmat_early.layouts(str(data[CONF_PROTOCOL_VARIANT])):
        return {}
    return {CONF_PRODUCT_TYPE: "richmat_classic_layout"}


def _mlily_classic_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from .profiles.mlily_classic import advertised_faceplate

    seeded = _discovered_name_seed(hass, data, discovered)
    name = seeded.get(CONF_BLE_DEVICE_NAME)
    if isinstance(name, str) and seeded.get(CONF_PROTOCOL_VARIANT) in (None, VARIANT_AUTO):
        layout = advertised_faceplate(name, russian=hass.config.language.partition("-")[0] == "ru")
        if layout is not None:
            seeded[CONF_PROTOCOL_VARIANT] = layout
    return seeded


# The app's control box selectors, named as the app names them.
_SLEEPYS_SELECTORS: Final[Mapping[Any, str]] = {
    selector: selector for selector in SLEEPYS_ELITE_SELECTORS
}


def _sleepys_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """The control box the app picks from the bed's name, never over a chosen one."""
    from homeassistant.components import bluetooth

    from .beds.sleepys.app import suggested_selector

    if discovered is None and isinstance(address := data.get(CONF_ADDRESS), str):
        # Changing an existing bed's app starts without its advertisement.
        discovered = bluetooth.async_last_service_info(hass, address, connectable=False)
    if discovered is None or not discovered.name:
        return dict(data)
    return {CONF_SLEEPYS_ELITE_SELECTOR: suggested_selector(discovered.name), **data}


def _sleepys_app_features(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """The BOX25 selectors carry the app's massage and position feedback."""
    box25 = data.get(CONF_SLEEPYS_ELITE_SELECTOR) in ("BOX25", "BOX25_STAR")
    return {
        CONF_HAS_MASSAGE: box25,
        CONF_DISABLE_ANGLE_SENSING: not box25,
        CONF_MOTOR_PULSE_USER_SET: False,
    }


def _sleepys_title(data: Mapping[str, Any]) -> str:
    """Every control box selector runs the same bed type, so name the selector."""
    from .profile_review import route_label

    selector = data.get(CONF_SLEEPYS_ELITE_SELECTOR)
    return f"{route_label(data)}: {selector}" if selector else route_label(data)


def _gmcontrol_default(data: Mapping[str, Any]) -> str | object:
    from .profiles.gmcontrol import CHOICES

    # Discovery folds case, but the class lookup on selection uses the original name.
    code = str(data.get(CONF_BLE_DEVICE_NAME) or "")[:4]
    return code if code in CHOICES else REQUIRED


def _gmcontrol_choices(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.gmcontrol import CHOICES

    return CHOICES


def _gmmotor_products(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    return gmmotor_profile_choices()


def _gmmotor_product_default(data: Mapping[str, Any]) -> str:
    """The product the raw Bluetooth name selects, or the app's empty fallback."""
    product = data.get(CONF_PRODUCT_TYPE)
    if product is None:
        try:
            product = resolve_selection(selector_from_name(data.get(CONF_BLE_DEVICE_NAME, "")))
        except ValueError:
            product = ""
    return product if product in _gmmotor_products(data) else ""


_GMMOTOR_SIDES: Final[Mapping[Any, str]] = {"left": "Left", "right": "Right", "both": "Both"}


def _gmmotor_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Require a catalog product, and an app side the product exposes."""
    try:
        profile = load_gmmotor_profile(data.get(CONF_PRODUCT_TYPE, ""))
    except ValueError:
        return {CONF_PRODUCT_TYPE: "gmmotor_product"}
    if {"left": 0, "right": 1, "both": 2}.get(data.get(CONF_GMMOTOR_SIDE, "left")) not in profile.sides:
        return {CONF_GMMOTOR_SIDE: "gmmotor_side"}
    return {}


def _galaxy_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .beds.galaxy.catalog import resolve_product
    try:
        resolve_product(data.get(CONF_PROTOCOL_VARIANT, ""))
    except ValueError:
        return {CONF_PROTOCOL_VARIANT: "invalid_variant"}
    return {}


def _galaxy_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .beds.galaxy.discovery import suggested_profile
    if data.get(CONF_PROTOCOL_VARIANT) in GALAXY_PROFILES or discovered is None:
        return dict(data)
    profile = suggested_profile(discovered.name)
    return {**data, CONF_PROTOCOL_VARIANT: profile} if profile is not None else dict(data)


def _remote_app_default(data: Mapping[str, Any]) -> Any:
    """No product is a safe guess, so the form starts empty unless one is staged."""
    product = data.get(CONF_PROTOCOL_VARIANT)
    return product if product in remote_app_choices(str(data.get(CONF_BED_TYPE))) else REQUIRED


def _remote_app_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """The product the app picks from the Bluetooth name, never over a chosen one."""
    from .beds.rmcontrol.discovery import suggested_product

    app = str(data.get(CONF_BED_TYPE))
    if data.get(CONF_PROTOCOL_VARIANT) in remote_app_choices(app) or discovered is None:
        return dict(data)
    product = suggested_product(app, discovered.name, russian=hass.config.language == "ru")
    return {**data, CONF_PROTOCOL_VARIANT: product} if product is not None else dict(data)


def _goodvibe_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """The product the app's own name rule suggests, never over a chosen one."""
    from .beds.goodvibe.discovery import suggested_profile

    if data.get(CONF_PROTOCOL_VARIANT) in GOODVIBE_PROFILES or discovered is None:
        return dict(data)
    suggested = suggested_profile(discovered.name)
    return {**data, CONF_PROTOCOL_VARIANT: suggested} if suggested else dict(data)


def _mlily_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .beds.mlily import suggested_profile

    if data.get(CONF_PROTOCOL_VARIANT) in MLILY_PROFILES or discovered is None:
        return dict(data)
    suggested = suggested_profile(discovered.name)
    return {**data, CONF_PROTOCOL_VARIANT: suggested} if suggested else dict(data)


def _comfy_products(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .profiles.comfy import COMFY_PRODUCTS

    return COMFY_PRODUCTS


def _comfy_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .profiles.comfy import add_comfy_metadata

    info = discovered or bluetooth.async_last_service_info(hass, data[CONF_ADDRESS], connectable=False)
    return add_comfy_metadata(data, info.manufacturer_data if info else {})


def _comfy_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.comfy import validate_comfy_profile

    try:
        profile = validate_comfy_profile(data)
    except ValueError:
        return {"base": "comfy_profile"}
    if data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS and not profile.split:
        return {"base": "comfy_unpair_first"}
    return {}


def _komfyd_seating_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .profiles.komfyd_seating import seating_profile, seating_record

    try:
        seating_profile(data)
    except ValueError:
        pass
    else:
        # Reselecting the profile keeps its verified binding. Check live evidence
        # separately so a contradictory advertisement cannot replace that binding.
        return dict(data)

    address = data[CONF_ADDRESS]
    info = bluetooth.async_last_service_info(hass, address, connectable=False) or discovered
    result = {
        key: value for key, value in data.items()
        if key not in (
            CONF_PRODUCT_TYPE, CONF_KAIDI_ROOM_ID, CONF_KAIDI_SOFA_ACU_NO,
            CONF_KOMFYD_SEATING_RECEIVER,
        )
    }
    if info is not None and info.address.upper() == address.upper():
        result.update(seating_record(address, info.manufacturer_data))
    return result


def _komfyd_seating_errors(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    from homeassistant.components import bluetooth

    from .profiles.komfyd_seating import seating_profile, seating_record_conflicts

    if data.get(CONF_KOMFYD_SEATING_CONFIGURED) is not True:
        return {CONF_KOMFYD_SEATING_CONFIGURED: "komfyd_seating_confirm"}
    try:
        profile = seating_profile(data)
    except ValueError:
        return {"base": "komfyd_seating_receiver"}
    address = data[CONF_ADDRESS]
    info = bluetooth.async_last_service_info(context.hass, address, connectable=False)
    if info is not None and seating_record_conflicts(
        address, info.address, info.manufacturer_data, profile
    ):
        return {"base": "komfyd_seating_receiver"}
    return {}


def _isleep_products(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .profiles.kaidi import ISLEEP_PRODUCTS

    return {product: str(product) for product in ISLEEP_PRODUCTS}


def _dandy_home_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.dandy_home import confirmed_address

    if confirmed_address(data.get(CONF_ADDRESS), data.get(CONF_DANDY_HOME_CONFIRMED_ADDRESS)):
        return {}
    return {CONF_DANDY_HOME_CONFIRMED_ADDRESS: "dandy_home_confirmation_required"}


def _ergo_wellness_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    from .bluetooth_transport import async_last_advertised_local_name

    address = data.get(CONF_ADDRESS) or ""
    bed_id = ergo_wellness_app.known_bed_id(data.get(CONF_ERGO_WELLNESS_BED_ID))
    if bed_id is None:
        return {CONF_ERGO_WELLNESS_BED_ID: "ergo_wellness_bed_id"}
    name = async_last_advertised_local_name(context.hass, address)
    if not ergo_wellness_app.matches_id(bed_id, name):
        return {CONF_ERGO_WELLNESS_BED_ID: "ergo_wellness_name_mismatch"}
    return {}


def _isleep_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """The advertised product, room and actuator descriptor, never over a chosen one."""
    from homeassistant.components import bluetooth

    from .profiles.kaidi import add_isleep_metadata

    info = discovered or bluetooth.async_last_service_info(
        hass, data[CONF_ADDRESS], connectable=False
    )
    return add_isleep_metadata(data, info.manufacturer_data if info else {})


def _isleep_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.kaidi import validate_isleep_profile

    try:
        profile = validate_isleep_profile(data)
    except ValueError:
        return {"base": "isleep_profile"}
    # A single-address pair needs the product's separate side controls.
    if data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS and not profile.split:
        return {"base": "isleep_unpair_first"}
    return {}


def _isleep_layout(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """The product's rendered axes set the motor count."""
    from .profiles.kaidi import validate_isleep_profile

    return {
        CONF_MOTOR_COUNT: len(validate_isleep_profile(data).axes),
        CONF_MOTOR_PULSE_USER_SET: False,
    }


def _rize_products(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .profiles.kaidi import RIZE_PRODUCTS

    return {product: f"{name} ({product})" for product, name in RIZE_PRODUCTS.items()}


def _rize_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .profiles.kaidi import add_rize_metadata

    info = discovered or bluetooth.async_last_service_info(
        hass, data.get(CONF_ADDRESS, ""), connectable=True
    )
    return add_rize_metadata(data, info.manufacturer_data if info else {})


def _rize_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.kaidi import validate_rize_profile

    try:
        profile = validate_rize_profile(data)
    except ValueError:
        return {"base": "rize_profile"}
    if data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS and not profile.split:
        return {"base": "rize_unpair_first"}
    return {}


def _rize_layout(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.kaidi import validate_rize_profile

    return {
        CONF_MOTOR_COUNT: len(validate_rize_profile(data).axes),
        CONF_MOTOR_PULSE_USER_SET: False,
    }


def _doublesleep_models(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.doublesleep.protocol import MODELS

    return {str(key): label for key, label in MODELS.items()}


def _doublesleep_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """The app model the platform name and advertisement select, unless one is chosen."""
    if discovered is None:
        return dict(data)
    from .beds.doublesleep.protocol import select_model

    model = select_model(discovered.device.name or "", discovered.manufacturer_data)
    return {CONF_PRODUCT_TYPE: str(model), **data}


def _doublesleep_normalize(
    previous: Mapping[str, Any], answers: Mapping[str, Any]
) -> dict[str, Any]:
    data = {**previous, **answers}
    if CONF_PRODUCT_TYPE in data:
        data[CONF_PRODUCT_TYPE] = str(data[CONF_PRODUCT_TYPE])
    return data


def _doublesleep_errors(data: Mapping[str, Any]) -> dict[str, str]:
    if data.get(CONF_PRODUCT_TYPE) not in _doublesleep_models(data) or data.get(
        CONF_PROTOCOL_VARIANT, "auto"
    ) not in ("auto", "p1", "p2", "p3"):
        return {"base": "doublesleep_profile"}
    return {}


def _sleeptracker_models(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    return {key: model.label for key, model in SLEEPTRACKER_MODELS.items()}


# A signed 32-bit value, as the apps store their mesh and processor identities.
_INT32_RANGE: Final = vol.Range(min=-(2**31), max=2**31 - 1)
_INT32: Final = vol.All(int, _INT32_RANGE)


def _sleeptracker_errors(data: Mapping[str, Any]) -> dict[str, str]:
    if data.get(CONF_PRODUCT_TYPE) not in SLEEPTRACKER_MODELS:
        return {CONF_PRODUCT_TYPE: "sleeptracker_profile"}
    if type(
        snapshot := data.get(CONF_SLEEPTRACKER_SNAPSHOT_SIDE, 0)
    ) is not int or snapshot not in range(4):
        return {CONF_SLEEPTRACKER_SNAPSHOT_SIDE: "sleeptracker_profile"}
    if (
        type(processor := data.get(CONF_SLEEPTRACKER_PROCESSOR_TYPE, 0)) is not int
        or not -(2**31) <= processor < 2**31
    ):
        return {CONF_SLEEPTRACKER_PROCESSOR_TYPE: "sleeptracker_profile"}
    if type(unit := data.get(CONF_SLEEPTRACKER_UNIT, 0)) is not int or not -(2**31) <= unit < 2**31:
        return {CONF_SLEEPTRACKER_UNIT: "sleeptracker_profile"}
    if data.get(CONF_SLEEPTRACKER_RESTRICTED, False) and unit != 0:
        return {CONF_SLEEPTRACKER_UNIT: "sleeptracker_restricted_unit"}
    if not isinstance(data.get(CONF_SLEEPTRACKER_RESTRICTED, False), bool):
        return {CONF_SLEEPTRACKER_RESTRICTED: "sleeptracker_profile"}
    return {}


def _sleeptracker_layout(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """A layout with lumbar adds the third motor."""
    return {
        CONF_MOTOR_COUNT: 3 if SLEEPTRACKER_MODELS[data[CONF_PRODUCT_TYPE]].lumbar else 2,
        CONF_MOTOR_PULSE_USER_SET: False,
    }


def _sensai_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    if discovered is None:
        return dict(data)
    return {**data, CONF_BLE_DEVICE_NAME: discovered.device.name or discovered.name}


def _ai_mattress_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.ai_mattress import identify

    return {} if identify(data.get(CONF_BLE_DEVICE_NAME)) else {CONF_BLE_DEVICE_NAME: "ai_mattress_name"}


def _sensai_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.sensai import identify

    return {} if identify(data.get(CONF_BLE_DEVICE_NAME)) else {CONF_BLE_DEVICE_NAME: "sensai_name"}


def _motion_bed_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """The advertised name, unless one is saved; the editable title is no identity."""
    if discovered is None or not discovered.name:
        return dict(data)
    return {CONF_BLE_DEVICE_NAME: discovered.name, **data}


def _vivasleep_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.vivasleep import accepts_name

    name = data.get(CONF_BLE_DEVICE_NAME)
    return {} if isinstance(name, str) and accepts_name(name) else {CONF_BLE_DEVICE_NAME: "vivasleep_profile"}


def _hollywood_dreams_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.bedgear import eligible

    name = data.get(CONF_BLE_DEVICE_NAME)
    return {} if isinstance(name, str) and eligible(name) else {CONF_BLE_DEVICE_NAME: "hollywood_dreams_profile"}


def _moodbase_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.bedgear import eligible

    name = data.get(CONF_BLE_DEVICE_NAME)
    return {} if isinstance(name, str) and eligible(name) else {CONF_BLE_DEVICE_NAME: "moodbase_profile"}


def _ergobed_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    name = advertised_local_name(discovered)
    return {CONF_BLE_DEVICE_NAME: name, **data} if name else dict(data)


def _adjustable_lift_bed_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.adjustable_lift_bed import confirmed_address, eligible

    errors = {}
    address, name = data.get(CONF_ADDRESS), data.get(CONF_BLE_DEVICE_NAME)
    if not isinstance(address, str) or not confirmed_address(data, address):
        errors[CONF_ADJUSTABLE_LIFT_BED_RECEIVER] = "adjustable_lift_bed_confirmation"
    if not isinstance(name, str) or not eligible(name):
        errors[CONF_BLE_DEVICE_NAME] = "adjustable_lift_bed_name"
    return errors


def _ergobed_errors(data: Mapping[str, Any]) -> dict[str, str]:
    name = data.get(CONF_BLE_DEVICE_NAME)
    if not isinstance(name, str) or not ergobed_eligible(name):
        return {CONF_BLE_DEVICE_NAME: "ergobed_profile"}
    return {}


def _l2motion_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.bedgear import eligible

    name = data.get(CONF_BLE_DEVICE_NAME)
    return {} if isinstance(name, str) and eligible(name) else {CONF_BLE_DEVICE_NAME: "l2motion_profile"}


def _bedgear_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.bedgear import eligible

    name = data.get(CONF_BLE_DEVICE_NAME)
    return {} if isinstance(name, str) and eligible(name) else {CONF_BLE_DEVICE_NAME: "bedgear_profile"}


def _motomotion_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """The app reads its panel and feature flags from the exact Bluetooth name."""
    from .profiles.motomotion import Profile

    try:
        Profile(str(data.get(CONF_BLE_DEVICE_NAME, "")))
    except (ValueError, TypeError):
        return {CONF_BLE_DEVICE_NAME: "motomotion_profile"}
    return {}


def _motion_bed_choices(layouts: tuple[str, ...]) -> Mapping[Any, str]:
    return {layout: layout for layout in ("auto", *layouts)}


def _motion_bed_presets(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.motion_bed.models import PRESET_VARIANTS

    return _motion_bed_choices(tuple(PRESET_VARIANTS))


def _motion_bed_movements(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.motion_bed.models import MOVEMENT_LAYOUTS

    return _motion_bed_choices(tuple(MOVEMENT_LAYOUTS))


def _motion_bed_normalize(
    previous: Mapping[str, Any], answers: Mapping[str, Any]
) -> dict[str, Any]:
    """Auto follows the name, so it is stored as no retained layout."""
    data = {**previous, **answers}
    for key in (CONF_MOTION_BED_PRESET, CONF_MOTION_BED_MOVEMENT):
        if data.get(key) == "auto":
            data.pop(key)
    return data


def _motion_bed_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .beds.motion_bed.models import select_motion_bed

    try:
        select_motion_bed(
            data.get(CONF_BLE_DEVICE_NAME, ""),
            restored=data.get(CONF_MOTION_BED_RESTORED, False),
            preset_override=None
            if data.get(CONF_MOTION_BED_PRESET, "auto") == "auto"
            else data[CONF_MOTION_BED_PRESET],
            movement_override=None
            if data.get(CONF_MOTION_BED_MOVEMENT, "auto") == "auto"
            else data[CONF_MOTION_BED_MOVEMENT],
        )
    except ValueError:
        return {"base": "motion_bed_profile"}
    return {}


_NO_PULSE_CHOICE: Final[Mapping[str, Any]] = {CONF_MOTOR_PULSE_USER_SET: False}


def _malouf_models(data: Mapping[str, Any]) -> Mapping[Any, str]:
    """The chosen app's model picker, plus a stored model the picker no longer lists."""
    app = malouf_profiles.APP_PROFILES.get(data.get(CONF_MALOUF_APP_PROFILE, ""))
    models = {model: MALOUF_APP_MODELS[model] for model in (app.models if app else ())}
    stored = data.get(CONF_MALOUF_APP_MODEL)
    if app is not None and app.key != APP_PROFILE_DR_OZ and stored in MALOUF_APP_MODELS:
        models.setdefault(stored, MALOUF_APP_MODELS[stored])
    return models


def _malouf_app_normalize(
    previous: Mapping[str, Any], answers: Mapping[str, Any]
) -> dict[str, Any]:
    """Drop a model the app's picker did not offer, so it reads as unanswered."""
    data = {**previous, **answers}
    if answers.get(CONF_MALOUF_APP_MODEL, previous.get(CONF_MALOUF_APP_MODEL)) not in (
        _malouf_models(previous)
    ):
        data.pop(CONF_MALOUF_APP_MODEL, None)
    return data


def _malouf_app_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Refuse to save without a model instead of guessing one from a retail name."""
    if data.get(CONF_MALOUF_APP_MODEL) in MALOUF_APP_MODELS:
        return {}
    return {CONF_MALOUF_APP_MODEL: "malouf_app_required"}


def _dr_oz_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    address = data.get(CONF_ADDRESS)
    confirmed = data.get(CONF_DR_OZ_RECEIVER)
    if not isinstance(address, str) or not isinstance(confirmed, str) or confirmed.casefold() != address.casefold():
        errors[CONF_DR_OZ_RECEIVER] = "dr_oz_confirm_receiver"
    if data.get(CONF_MALOUF_APP_MODEL) not in malouf_profiles.DR_OZ_MODELS:
        errors[CONF_MALOUF_APP_MODEL] = "malouf_app_required"
    return errors


def _every_malouf_model(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    """Every app's model picker, for a form that asks the app at the same time."""
    return {
        model: MALOUF_APP_MODELS[model]
        for app in malouf_profiles.APP_PROFILES.values()
        for model in app.models
    }


def _malouf_switch_in_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Check the app and model chosen together, since one form asked both."""
    app = malouf_profiles.APP_PROFILES.get(data.get(CONF_MALOUF_APP_PROFILE, ""))
    if app is None or app.key == APP_PROFILE_DR_OZ:
        return {CONF_MALOUF_APP_PROFILE: "malouf_app_required"}
    if data.get(CONF_MALOUF_APP_MODEL) not in app.models:
        return {CONF_MALOUF_APP_MODEL: "malouf_app_required"}
    return {}


def _malouf_title(data: Mapping[str, Any]) -> str:
    """The app, and the model chosen in it: both apps run one bed type."""
    app = MALOUF_APP_PROFILES.get(data.get(CONF_MALOUF_APP_PROFILE, ""), "")
    model = MALOUF_APP_MODELS.get(data.get(CONF_MALOUF_APP_MODEL, ""))
    return f"{app}: {model}" if model else app


_MALOUF_APP_OWNS: Final[Mapping[str, Any]] = {
    CONF_MOTOR_COUNT: SET_BY_PROFILE,
    CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    CONF_DISABLE_ANGLE_SENSING: True,
}
# The physical receiver's role and transport, asked after the model.
_MALOUF_RECEIVER_QUESTIONS: Final = (
    Question(CONF_MALOUF_APP_PRIMARY, default=True),
    Question(CONF_MALOUF_APP_TRANSPORT, MALOUF_APP_TRANSPORTS, "auto", advanced=True),
)


def _reverie_models(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.reverie.profiles import REVERIE_MODEL_CHOICES

    return REVERIE_MODEL_CHOICES


# The RMControl app's standing-desk products run a separate desk protocol.
_RMCONTROL_DESKS: Final = frozenset({"FWRM", "WFRM"})
# The app's command side; Home Assistant's paired sides route separately.
_RMCONTROL_SIDES: Final[Mapping[Any, str]] = {"left": "Left", "right": "Right", "both": "Both"}
_RMCONTROL_CHOSEN: Final[FieldCondition] = {
    "field": CONF_RMCONTROL_PRODUCT,
    "operator": ConditionOperator.EXISTS,
}
_RMCONTROL_SIDE_CONDITIONS: Final[list[FieldCondition]] = [
    _RMCONTROL_CHOSEN,
    *(
        FieldCondition(field=CONF_RMCONTROL_PRODUCT, operator=ConditionOperator.NOT_EQ,
                       value=RMCONTROL_2141_PREFIX + code)
        for code in sorted(_RMCONTROL_DESKS)
    ),
]
_NO_RMCONTROL: Final[FieldCondition] = {
    "field": CONF_RMCONTROL_PRODUCT,
    "operator": ConditionOperator.NOT_EXISTS,
}


def _rmcontrol_products(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.rmcontrol.products_2141 import product_choices
    from .beds.rmcontrol.profiles import RICHMAT_PRODUCT_CODES

    return {
        "": "None: Richmat remote controls",
        **{RMCONTROL_2141_PREFIX + code: f"{name} (RMControl 21.4.1)" for code, name in product_choices().items()},
        **{code: code for code in RICHMAT_PRODUCT_CODES if code not in _RMCONTROL_DESKS},
    }


def _rmcontrol_default(data: Mapping[str, Any]) -> Any:
    """The RMControl answer still names its product; the remote answer has none.

    The Richmat question stages ``None`` for the RMControl app until the product
    is chosen, so nothing is saved without one.
    """
    if CONF_RMCONTROL_PRODUCT in data and data[CONF_RMCONTROL_PRODUCT] is None:
        return REQUIRED
    return data.get(CONF_RMCONTROL_PRODUCT, "")


def _rmcontrol_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    if CONF_RMCONTROL_PRODUCT not in data or data[CONF_RMCONTROL_PRODUCT] is not None or discovered is None:
        return dict(data)
    from .beds.rmcontrol.discovery import current_suggested_product

    product = current_suggested_product(discovered.name, russian=hass.config.language == "ru")
    return {**data, CONF_RMCONTROL_PRODUCT: RMCONTROL_2141_PREFIX + product} if product else dict(data)


def _richmat_remotes(data: Mapping[str, Any]) -> Mapping[Any, str]:
    """The listed remote codes, plus a detected or saved code the list lacks."""
    remotes: dict[Any, str] = dict(RICHMAT_REMOTES)
    current = data.get(CONF_RICHMAT_REMOTE)
    if isinstance(current, str) and current not in remotes:
        remotes[current] = f"{current.upper()} (detected code)"
    return remotes


def _richmat_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """An RMControl product runs only over the app's Nordic or WiLinke transport."""
    if data.get(CONF_RMCONTROL_PRODUCT) and data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO) not in (
        VARIANT_AUTO,
        RICHMAT_VARIANT_NORDIC,
        RICHMAT_VARIANT_WILINKE,
    ):
        return {CONF_PROTOCOL_VARIANT: "invalid_variant_for_bed_type"}
    return {}


def _richmat_mh_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Report a model the app's name rule cannot resolve from the raw name."""
    from .beds.richmat_mh.controller import resolve_model
    from .detection import is_mac_like_name

    app = RICHMAT_MH_APPS.get(str(data.get(CONF_BED_TYPE)))
    if app is None:
        return {}
    name = data.get(CONF_BLE_DEVICE_NAME)
    name = name if isinstance(name, str) and not is_mac_like_name(name) else None
    _model, problem = resolve_model(app, data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO), name)
    return {CONF_PROTOCOL_VARIANT: f"richmat_mh_{problem}"} if problem else {}


def _thomas_model_default(data: Mapping[str, Any]) -> object:
    from .beds.richmat_mh.controller import resolve_model

    name = data.get(CONF_BLE_DEVICE_NAME)
    model, _ = resolve_model(thomas_app.APP, VARIANT_AUTO, name if isinstance(name, str) else None)
    return f"model_{model}" if model else REQUIRED


def _limoss_remote_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .config_flow import _limoss_remote_errors as errors

    return errors(dict(data))


def _sinca_setup_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .profiles.sinca_comfort import protocol_from_scan

    result = dict(data)
    if discovered is not None:
        name = discovered.device.name or discovered.name or ""
        result[CONF_BLE_DEVICE_NAME] = name
        if result.get(CONF_PROTOCOL_VARIANT) in (None, VARIANT_AUTO):
            result[CONF_PROTOCOL_VARIANT] = protocol_from_scan(name, discovered.manufacturer_data)
    return result


def _sinca_setup_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        CONF_MOTOR_COUNT: 2 if data.get(CONF_PRODUCT_TYPE, "two") == "two" else 3,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True,
    }


def _sinca_layouts(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.sinca_comfort import LAYOUT_LABELS

    return LAYOUT_LABELS


def _mline_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    return {CONF_MOTOR_COUNT: {"two": 2, "triple": 3, "four": 4}.get(str(data.get(CONF_PRODUCT_TYPE)), 2),
            CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 200}


def _mline_layouts(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.mline import LAYOUT_LABELS

    return LAYOUT_LABELS


def _meise_motion_layouts(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.meise_motion import LAYOUT_LABELS

    return LAYOUT_LABELS


def _meise_motion_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.meise_motion import MOTOR_REFRESH_MS

    return {
        CONF_MOTOR_COUNT: 2 if data.get(CONF_PRODUCT_TYPE) == "two" else 4,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_DELAY_MS: MOTOR_REFRESH_MS,
    }


def _mline_protocols(_data: Mapping[str, Any]) -> Mapping[str, str]:
    return {"auto": AUTOMATIC_LABEL, **MLINE_PROTOCOL_LABELS}


def _air_pedic_route(data: Mapping[str, Any]) -> object:
    from .profiles.air_pedic import route

    return route(str(data.get(CONF_BLE_DEVICE_NAME, ""))) or REQUIRED


def _air_pedic_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.air_pedic import BASES, PROFILES

    variant = data.get(CONF_PROTOCOL_VARIANT)
    profile = PROFILES.get(str(variant))
    return {
        CONF_MOTOR_COUNT: len(profile.axes) if profile else 2,
        CONF_HAS_MASSAGE: variant in BASES,
        CONF_DISABLE_ANGLE_SENSING: True,
    }


def _kingsdown_device(data: Mapping[str, Any]) -> object:
    from .profiles.kingsdown import route

    return route(str(data.get(CONF_BLE_DEVICE_NAME, ""))) or REQUIRED


def _kingsdown_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.kingsdown import PROFILES

    profile = PROFILES.get(str(data.get(CONF_PROTOCOL_VARIANT)))
    return {
        CONF_MOTOR_COUNT: len(profile.axes) if profile else 2,
        CONF_HAS_MASSAGE: profile is not None and "massage_head" in profile.codes,
        CONF_DISABLE_ANGLE_SENSING: True,
    }


def _mianchong_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """Two names belong to the bed base. No other name says which product it is."""
    from .profiles.mianchong import BASE, BASE_NAMES

    seeded = _discovered_name_seed(hass, data, discovered)
    if (
        seeded.get(CONF_BLE_DEVICE_NAME) in BASE_NAMES
        and seeded.get(CONF_PROTOCOL_VARIANT) in (None, VARIANT_AUTO)
    ):
        seeded[CONF_PROTOCOL_VARIANT] = BASE
    return seeded


def _mianchong_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.mianchong import BASE

    return {CONF_HAS_MASSAGE: data.get(CONF_PROTOCOL_VARIANT) == BASE}


def _instant_comfort_models(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.instant_comfort import MODELS

    return MODELS


def _personal_comfort_models(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.personal_comfort import MODELS

    return MODELS


def _personal_comfort_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    base = data.get(CONF_PROTOCOL_VARIANT) in ("malouf", "reverie_v1", "reverie_v2")
    return {CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: base and data.get(CONF_PRODUCT_TYPE) in ("pf3", "pf4", "other"),
            CONF_DISABLE_ANGLE_SENSING: True}


def _mlily0_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.mlily0 import ACTIONS, PROFILES

    profile = PROFILES.get(str(data.get(CONF_PROTOCOL_VARIANT)))
    axes = sum(ACTIONS[i][0].endswith("Up") for i in profile.row[1]) if profile else 2
    return {CONF_MOTOR_COUNT: axes, CONF_HAS_MASSAGE: bool(profile and profile.row[2]),
            CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_COUNT: 10,
            CONF_MOTOR_PULSE_DELAY_MS: 100}


def _mlily_remote_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.mlily_remote import PROFILES

    profile = PROFILES.get(str(data.get(CONF_PROTOCOL_VARIANT)))
    return {
        CONF_MOTOR_COUNT: 4 if profile is not None and profile.key == "ms600" else 2,
        CONF_HAS_MASSAGE: profile is not None and bool(profile.row[2]) and not profile.cooling,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_COUNT: 10,
        CONF_MOTOR_PULSE_DELAY_MS: 100,
    }


def _thrivesleep_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    product = data.get(CONF_PROTOCOL_VARIANT)
    return {
        CONF_MOTOR_COUNT: 4 if product in ("cool_flow", "level5") else 3,
        CONF_HAS_MASSAGE: product in ("level5", "eco_comfort"),
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_DELAY_MS: 100,
    }


def _super_colchones_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    return {
        CONF_MOTOR_COUNT: 3 if data.get(CONF_PROTOCOL_VARIANT) == "afeg350" else 2,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_DELAY_MS: 100,
    }


def _luuna_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.luuna import PROFILES

    profile = PROFILES.get(str(data.get(CONF_PROTOCOL_VARIANT)))
    return {
        CONF_MOTOR_COUNT: 2 if profile is None or profile.key == "rise" else 4,
        CONF_HAS_MASSAGE: profile is not None and bool(profile.row[2]),
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_DELAY_MS: 100,
    }


def _silksnow_products(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .profiles.silksnow import CHOICES
    return CHOICES


def _hush_products(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    """The app's own twelve products first, then the profiles it restores."""
    from .profiles.hush import HUSH_BASE_VARIANTS, PROFILES

    return {
        key: HUSH_BASE_VARIANTS[key]
        for key in sorted(PROFILES, key=lambda key: (not PROFILES[key].current, PROFILES[key].index))
    }


_OCTO_MOTOR_OVERRIDES: Final[Mapping[Any, str]] = {
    "auto": "Use advertised motor count",
    "1": "1 motor",
    "2": "2 motors",
    "3": "3 motors",
    "4": "4 motors",
}


def _suta_intretech_normalize(
    previous: Mapping[str, Any], answers: Mapping[str, Any]
) -> dict[str, Any]:
    data = {**previous, **answers}
    if CONF_SUTA_INTRETECH_PIN in answers:
        raw = answers[CONF_SUTA_INTRETECH_PIN]
        data[CONF_SUTA_INTRETECH_PIN] = "" if raw is None else str(raw).strip()
    return data


def _suta_intretech_errors(data: Mapping[str, Any]) -> dict[str, str]:
    pin = data.get(CONF_SUTA_INTRETECH_PIN, "")
    if pin and not suta_intretech_app.is_valid_pin(pin):
        return {CONF_SUTA_INTRETECH_PIN: "suta_intretech_invalid_pin"}
    return {}


def _suta_intretech_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    address = data.get(CONF_ADDRESS)
    intretech = suta_intretech_app.is_intretech_mac(address if isinstance(address, str) else None)
    variant = data.get(CONF_PROTOCOL_VARIANT)
    ble_name = data.get(CONF_BLE_DEVICE_NAME)
    layout = suta_intretech_app.resolve_layout(
        variant if isinstance(variant, str) else None,
        ble_name if isinstance(ble_name, str) else None,
        intretech=intretech,
    )
    return {
        CONF_MOTOR_COUNT: len(layout.motors),
        CONF_HAS_MASSAGE: layout.has_massage,
    }


def _octo_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    from .validators import normalize_octo_pin

    data = {**previous, **answers}
    if CONF_OCTO_PIN in answers:
        data[CONF_OCTO_PIN] = normalize_octo_pin(answers[CONF_OCTO_PIN])
    return data


def _octo_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .validators import is_valid_octo_pin

    if not is_valid_octo_pin(data.get(CONF_OCTO_PIN, DEFAULT_OCTO_PIN)):
        return {CONF_OCTO_PIN: "invalid_pin"}
    return {}


# The native CB24 A/B selector; Both uses the broadcast selector.
_CB24_SIDES: Final[Mapping[Any, str]] = {
    CB24_BED_SELECTION_DEFAULT: "Both sides",
    CB24_BED_SELECTION_A: "Side A / Left",
    CB24_BED_SELECTION_B: "Side B / Right",
}


def _xpbase_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from .bluetooth_transport import advertised_local_name

    name = advertised_local_name(discovered) if discovered else None
    prefix = (name or "")[:4].upper()
    # Shared names require an explicit product. Only a direct prefix suggests one.
    return {**data, CONF_PROTOCOL_VARIANT: prefix} if prefix in xpbase.PROFILES else dict(data)


def _stagehands_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """Capture the advertised name and seed Ceily/Wally from it when unset."""
    seeded = _discovered_name_seed(hass, data, discovered)
    if seeded.get(CONF_PROTOCOL_VARIANT) in (None, "", VARIANT_AUTO):
        ble_name = seeded.get(CONF_BLE_DEVICE_NAME) or (discovered.name if discovered else None)
        if isinstance(ble_name, str) and ble_name:
            detected = stagehands_app.classify_domain_name(ble_name)
            if detected is not None:
                seeded[CONF_PROTOCOL_VARIANT] = detected
    return seeded


def _discovered_name_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    """The advertised name, unless one is saved; the editable title is no identity."""
    if discovered is None or not discovered.name:
        return dict(data)
    return {CONF_BLE_DEVICE_NAME: discovered.name, **data}


def _langjue_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    if discovered is None and isinstance(address := data.get(CONF_ADDRESS), str):
        discovered = bluetooth.async_last_service_info(hass, address, connectable=False)
    return _discovered_name_seed(hass, data, discovered)


def _langjue_setup_profile(profile: langjue_app.Profile, title: str) -> SetupProfile:
    rest_assist = profile is langjue_app.REST_ASSIST
    alya = profile is langjue_app.ALYA
    layouts = {
        langjue_app.PRESETS_ONLY: "Presets and STOP",
        langjue_app.HEAD_FOOT: (
            "Head and foot" if rest_assist else "Two motors, confirmed Head then Foot in the app"
        ),
        **{
            code: f"{code} · " + (f"{row.name} · " if row.name else "") + ", ".join(
                langjue_app.MOTOR_LABELS[motor] for motor in row.slots if motor is not None
            )
            for code, row in langjue_app.CATALOG.items()
        },
    }
    if alya:
        for key in (langjue_app.PRESETS_ONLY, langjue_app.HEAD_FOOT):
            layouts[key] = f"Bed confirmed in Alya Smart Bed · {layouts[key]}"

    def derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
        if (row := langjue_app.CATALOG.get(data.get(CONF_PRODUCT_TYPE))) is not None:
            return row.settings
        if rest_assist:
            return {CONF_MOTOR_COUNT: 2, CONF_HAS_LIGHT: False, CONF_HAS_MASSAGE: False}
        return {CONF_MOTOR_COUNT: 2} if alya else {}

    def default_layout(data: Mapping[str, Any]) -> Any:
        return langjue_app.model_from_name(data.get(CONF_BLE_DEVICE_NAME)) or (
            REQUIRED if alya else langjue_app.HEAD_FOOT if rest_assist else langjue_app.PRESETS_ONLY
        )

    legacy: FieldCondition = {
        "field": CONF_PRODUCT_TYPE,
        "operator": ConditionOperator.IN,
        "value": [langjue_app.PRESETS_ONLY, langjue_app.HEAD_FOOT],
    }
    return SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: langjue_app.MOTOR_REFRESH_MS,
            **({CONF_HAS_MASSAGE: SET_BY_PROFILE} if rest_assist else {}),
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, layouts, default_layout, searchable=True),
            *(() if rest_assist else (
                Question(CONF_HAS_LIGHT, default=False, when=legacy),
                Question(CONF_HAS_MASSAGE, default=False, when=legacy),
            )),
        ),
        derive=derive,
        seed=_langjue_seed,
        title=lambda _data: title,
    )


def _wellness_retreat_validate(data: Mapping[str, Any]) -> dict[str, str]:
    from .codec.sleep_assistant import wellness_identity

    name = data.get(CONF_BLE_DEVICE_NAME)
    try:
        wellness_identity(name if isinstance(name, str) else "")
    except ValueError:
        return {CONF_BLE_DEVICE_NAME: "wellness_retreat_identity"}
    return {}


def _sleeptone_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    if discovered is not None and data.get(CONF_PROTOCOL_VARIANT) in (None, VARIANT_AUTO):
        if route := sleeptone.route_for_name(discovered.device.name):
            return {**data, CONF_PROTOCOL_VARIANT: route}
    return dict(data)


def _sleeptime_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .profiles.sleeptime import select

    if discovered is not None and (
        selector := select(discovered.device.name or discovered.name or "")
    ) is not None and data.get(CONF_PROTOCOL_VARIANT) in (None, VARIANT_AUTO):
        return {**data, CONF_PROTOCOL_VARIANT: selector}
    return dict(data)


def _sleeptime_default(data: Mapping[str, Any]) -> str | object:
    from .profiles.sleeptime import select

    return select(str(data.get(CONF_BLE_DEVICE_NAME) or "")) or REQUIRED


def _sleeptime_selectors(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.sleeptime import SELECTORS

    return SELECTORS


def _starcode_selectors(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.starcode.abm5_4_profiles import SELECTORS

    # The app saves none until the control box classifies itself.
    return {selector: AUTOMATIC_LABEL if selector == "none" else selector for selector in SELECTORS}


_STARCODE_TRANSPORTS: Final[Mapping[Any, str]] = {
    "auto": AUTOMATIC_LABEL,
    "BOX1220": "BOX1220 control box",
    "BOX3633": "BOX3633 control box",
    "BOX25": "BOX25 control box",
    "BOX25_STAR": "BOX25 Star control box",
}


def _starcode_app_normalize(
    previous: Mapping[str, Any], answers: Mapping[str, Any]
) -> dict[str, Any]:
    """The app's UI selector follows a changed command selector; Auto reads the name."""
    from .beds.starcode.abm5_4_profiles import SELECTORS
    from .config_flow import _starcode_initial_transport

    data = {**previous, **answers}
    command = data.get(CONF_STARCODE_COMMAND_SELECTOR, "none")
    if command != previous.get(CONF_STARCODE_COMMAND_SELECTOR) or previous.get(
        CONF_STARCODE_UI_SELECTOR, "none"
    ) not in SELECTORS:
        data[CONF_STARCODE_UI_SELECTOR] = command
    if data.get(CONF_STARCODE_TRANSPORT_SELECTOR) == "auto":
        del data[CONF_STARCODE_TRANSPORT_SELECTOR]
        if (transport := _starcode_initial_transport(data, None)) is not None:
            data[CONF_STARCODE_TRANSPORT_SELECTOR] = transport
    return data


def _starcode_app_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .beds.starcode.abm5_4_profiles import SELECTORS, TRANSPORTS

    errors: dict[str, str] = {}
    if data.get(CONF_STARCODE_COMMAND_SELECTOR, "none") not in SELECTORS:
        errors[CONF_STARCODE_COMMAND_SELECTOR] = "starcode_app_invalid"
    if (data.get(CONF_STARCODE_TRANSPORT_SELECTOR) or "auto") not in (*TRANSPORTS, "auto"):
        errors[CONF_STARCODE_TRANSPORT_SELECTOR] = "starcode_app_invalid"
    if CONF_STARCODE_UI_SELECTOR in data and data[CONF_STARCODE_UI_SELECTOR] not in SELECTORS:
        errors[CONF_STARCODE_COMMAND_SELECTOR] = "starcode_app_invalid"
    return errors


def _starcode_app_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    """Require a transport the bed offers.

    Setup's connection check reads it from the bed's own name, so only setup
    without a scanner needs it now. Configure checks a changed transport on the
    live link, without connecting.
    """
    from .config_flow import _starcode_initial_transport, starcode_live_transport_valid

    transport = data.get(CONF_STARCODE_TRANSPORT_SELECTOR)
    invalid = {CONF_STARCODE_TRANSPORT_SELECTOR: "starcode_app_invalid"}
    if context.entry_id is None:
        return invalid if transport is None and not context.verifiable else {}
    saved = context.hass.config_entries.async_get_entry(context.entry_id)
    saved_transport = _starcode_initial_transport(saved.data, None) if saved else None
    if transport == saved_transport:
        return {}
    if transport is None or (
        starcode_live_transport_valid(context.hass, context.entry_id, transport) is False
    ):
        return invalid
    return {}


# The bedding class the exact Bluetooth name prefix selects.
_STARCODE_CLASSES: Final[Mapping[Any, str]] = {"cb25": "CB25", "f23": "F23", "kneading": "Kneading"}


def _lift_choices(context: FlowContext, data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.starcode.accessory_group import lift_choices

    return lift_choices(context.hass, context.entry_id, main_data=data)


def _linak_support_choices(context: FlowContext, data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .beds.linak.support import support_choices

    return {"none": "None", **support_choices(context.hass, data, context.entry_id)}


def _linak_support_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    from .beds.linak.support import support_selection_valid

    if not support_selection_valid(context.hass, data, context.entry_id):
        return {CONF_LINAK_SUPPORT_ENTRY: "linak_support_unavailable"}
    return {}


def _lift_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    from .beds.starcode.accessory_group import validate_lift_entries

    try:
        validate_lift_entries(
            context.hass,
            data,
            data.get(CONF_STARCODE_LIFT_ENTRIES, []),
            main_entry_id=context.entry_id,
        )
    except ValueError as err:
        if data.get(CONF_BED_TYPE) != BED_TYPE_STARCODE_M1X12:
            return {CONF_STARCODE_LIFT_ENTRIES: "starcode_invalid_lifts"}
        return {
            CONF_STARCODE_LIFT_ENTRIES: "starcode_m1x12_elevate_reconfigure"
            if "M1X12 ELEVATE" in str(err)
            else "starcode_invalid_m1x12_lifts"
        }
    return {}


_LIFTS: Final = Question(
    CONF_STARCODE_LIFT_ENTRIES, default=[], multiple=True, context_choices=_lift_choices
)
# The lift helpers import the StarCode controllers; AdjustableM5X5's name rule is one.
_LIFT_IMPORTS: Final = ("beds.starcode.accessory_group",)
# The exact Bluetooth name the app reads; a friendly title is no identity.
_EXACT_NAME: Final = Question(
    CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, REQUIRED), text=True
)


def _m5x5_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .beds.starcode.m5x5 import profile_from_name

    name = data.get(CONF_BLE_DEVICE_NAME)
    if isinstance(name, str) and name.startswith("ELEVATE"):
        return {CONF_STARCODE_M5X5_PROFILE: "starcode_elevate_bed_type"}
    if not isinstance(name, str) or profile_from_name(name) != data.get(CONF_STARCODE_M5X5_PROFILE):
        return {CONF_STARCODE_M5X5_PROFILE: "starcode_profile_mismatch"}
    return {}


def _m1x12_errors(data: Mapping[str, Any]) -> dict[str, str]:
    name = data.get(CONF_BLE_DEVICE_NAME)
    if not isinstance(name, str) or m1x12_profile_from_name(name) != data.get(
        CONF_STARCODE_M1X12_PROFILE
    ):
        return {CONF_STARCODE_M1X12_PROFILE: "starcode_m1x12_profile_mismatch"}
    return {}


def _limoss_keyboard(
    title: str, reversals: tuple[str, ...], products: Mapping[Any, str] = PRODUCT_TYPES
) -> SetupProfile:
    return SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 60,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, products),
            Question(CONF_HAS_LIGHT, default=False, when={"field": CONF_PRODUCT_TYPE, "value": "bed"}),
            Question(CONF_HAS_MASSAGE, default=False, when={"field": CONF_PRODUCT_TYPE, "value": "bed"}),
            *(Question(key, default=False) for key in reversals),
            Question(CONF_FSM_RELAX_MEMORY_NAMES, default=[""] * 8, text=True, multiple=True),
        ),
        validate=partial(_limoss_keyboard_errors, error_key="caresse_limoss_invalid"),
        title=lambda _data: title,
        imports=("beds.fsm_relax.controller",),
    )


def _limoss_keyboard_errors(data: Mapping[str, Any], *, error_key: str) -> dict[str, str]:
    from .beds.fsm_relax.controller import FsmRelaxSetup
    from .beds.fsm_relax.state import validate_names

    try:
        r = tuple(data.get(key, False) for key in CONF_REVERSE_MOTORS)
        FsmRelaxSetup(
            data.get(CONF_PRODUCT_TYPE, "chair"),
            data.get(CONF_HAS_LIGHT, False),
            data.get(CONF_HAS_MASSAGE, False),
            (r[0], r[1], r[2], r[3]),
        )
        validate_names(data.get(CONF_FSM_RELAX_MEMORY_NAMES, [""] * 8))
    except ValueError:
        return {"base": error_key}
    return {}


def _app_layouts(bed_type: str) -> Callable[[Mapping[str, Any]], Mapping[Any, str]]:
    """The layouts the app shows, or Ergomotion 4.0's catalog products."""

    def choices(_data: Mapping[str, Any]) -> Mapping[Any, str]:
        if bed_type == "ergomotion_4":
            return ERGOMOTION4_PRODUCTS
        if bed_type == "scott_living":
            from .profiles.scott_living import LAYOUTS

            return LAYOUTS
        from .profiles.keeson import APP_LAYOUTS

        return {layout: layout for layout in APP_LAYOUTS[bed_type]}

    return choices


def _app_layout_default(bed_type: str) -> Callable[[Mapping[str, Any]], str]:
    def default(_data: Mapping[str, Any]) -> str:
        if bed_type == "ergomotion_4":
            return "H"
        if bed_type == "scott_living":
            return "A"
        from .profiles.keeson import DEFAULT_LAYOUTS

        return DEFAULT_LAYOUTS[bed_type]

    return default


def _app_layout_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Require one of the app's own layouts; an Other product needs its exact keys."""
    bed_type = data[CONF_BED_TYPE]
    if data.get(CONF_PRODUCT_TYPE) not in _app_layouts(bed_type)(data):
        return {"base": "keeson_app_layout"}
    if bed_type == "ergomotion_4" and data[CONF_PRODUCT_TYPE] == "custom":
        from .beds.ergomotion4.controller import (
            CONF_MASSAGE_KEYS,
            CONF_MODEL_KEYS,
            CONF_PRODUCT_NAME,
            CONF_RGB,
            custom_product,
        )

        try:
            custom_product(
                data.get(CONF_PRODUCT_NAME, "Custom"),
                tuple(data.get(CONF_MODEL_KEYS, ())),
                tuple(data.get(CONF_MASSAGE_KEYS, ())),
                data.get(CONF_HAS_LIGHT, False),
                data.get(CONF_RGB, False),
            )
        except ValueError:
            return {"base": "keeson_app_layout"}
    return {}


def _app_layout_title(data: Mapping[str, Any]) -> str:
    from .profiles.keeson import APP_NAMES

    return "Scott Living" if data[CONF_BED_TYPE] == "scott_living" else APP_NAMES.get(data[CONF_BED_TYPE], "Ergomotion 4.0")


# What each of the app's feature keys adds to an Other product, read from the
# controls ``custom_product`` gives it. The fifth preset key adds no control.
_ERGOMOTION4_FEATURES: Final = {
    "k1": "Simple remote: head up and down",
    "k2": "Simple remote: foot up and down",
    "k3": "Simple remote: flat",
    "o1": "Anti-snore preset",
    "o2": "Memory preset",
    "o3": "Relax preset",
    "o4": "TV preset",
    "o5": "Fifth preset (adds no control)",
    "m1": "Massage timer",
    "m2": "Massage stop, with the massage timer",
    "m3": "Head massage levels, with foot massage levels",
    "m4": "Foot massage levels, with head massage levels",
    "m5": "Head massage",
    "m6": "Foot massage",
    "m7": "Head tilt, on a bed with a waist motor",
    "m8": "Waist motor",
    "m9": "Foot tilt, on a bed with a waist motor",
    "m10": "Two head and two foot motors",
}


def _ergomotion4_keys(kind: Literal["model", "massage"]) -> Choices:
    """The catalog's model or massage feature keys, for an Other product, by what they add."""

    def choices(_data: Mapping[str, Any]) -> Mapping[Any, str]:
        from .beds.ergomotion4.controller import MASSAGE_KEYS, MODEL_KEYS

        keys = MODEL_KEYS if kind == "model" else MASSAGE_KEYS
        return {key: _ERGOMOTION4_FEATURES.get(key, key) for key in keys}

    return choices


# The Serta MP Remote app's four local memories, a head and a foot angle each.
CONF_SERTA_MP_MEMORIES: Final = tuple(
    f"serta_mp_memory_{slot}_{axis}" for slot in range(1, 5) for axis in ("head", "foot")
)


def _app_layout_profile(bed_type: str) -> SetupProfile:
    """An app's exact layout; its labelled controls own their entities."""
    questions: tuple[Question, ...] = (
        Question(CONF_PRODUCT_TYPE, _app_layouts(bed_type), _app_layout_default(bed_type)),
    )
    if bed_type == "ergomotion_4":
        # The Other product's fields apply only to it, so they show only for it.
        other: FieldCondition = {"field": CONF_PRODUCT_TYPE, "value": "custom"}
        questions += (
            Question(
                "ergomotion4_model_keys", _ergomotion4_keys("model"), [], multiple=True, when=other
            ),
            Question(
                "ergomotion4_massage_keys",
                _ergomotion4_keys("massage"),
                [],
                multiple=True,
                when=other,
            ),
            Question("ergomotion4_product_name", default="Custom", text=True, when=other),
            Question(CONF_HAS_LIGHT, default=False, when=other),
            Question("ergomotion4_rgb", default=False, when=other),
        )
    if bed_type == "qplus_app":
        questions += (
            Question(CONF_PROTOCOL_VARIANT, {side: side for side in ("both", "side_a", "side_b")}, "both"),
        )
    if bed_type == "members_mark":
        questions += (
            Question(CONF_CB24_BED_SELECTION, {0: "Both sides", 1: "Side A", 2: "Side B"}, 0),
        )
    if bed_type == "serta_mp_remote":
        questions += tuple(
            Question(
                f"serta_mp_memory_{slot}_{axis}",
                default=15 if axis == "head" else 0 if slot == 4 else 35,
                validator=vol.All(int, vol.Range(min=0, max=maximum)),
                # The app's own defaults; only someone who changed them in the app needs these.
                advanced=True,
            )
            for slot in range(1, 5)
            for axis, maximum in (("head", 60), ("foot", 45))
        )
    owns: dict[str, Any] = {
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
        CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    }
    if bed_type != "qplus_app":
        owns[CONF_PROTOCOL_VARIANT] = SET_BY_PROFILE
    if bed_type not in ("qplus_app", "members_mark"):
        # Serta MP Remote reads its positions for its local memories.
        owns[CONF_DISABLE_ANGLE_SENSING] = bed_type != "serta_mp_remote"
    return SetupProfile(
        owns=owns,
        questions=questions,
        validate=_app_layout_errors,
        derive={
            "qplus_app": _qplus_derive,
            "scott_living": _scott_living_derive,
            "members_mark": _members_mark_derive,
        }.get(bed_type, lambda _data: _NO_PULSE_CHOICE),
        title=_app_layout_title,
        imports=(
            ("profiles.keeson", "beds.ergomotion4.controller")
            if bed_type == "ergomotion_4"
            else ("profiles.keeson", "profiles.scott_living") if bed_type == "scott_living"
            else ("profiles.keeson",)
        ),
    )


def _scott_living_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    return {**_NO_PULSE_CHOICE, CONF_MOTOR_COUNT: 3 if data.get(CONF_PRODUCT_TYPE) == "C" else 2}


def _members_mark_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    return {
        **_NO_PULSE_CHOICE,
        CONF_MOTOR_COUNT: {"M2": 3, "H": 4}.get(data.get(CONF_PRODUCT_TYPE, "M2"), 2),
    }


def _qplus_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    """The MX remote reports no position, so reading stays off for it."""
    if data.get(CONF_PRODUCT_TYPE) == "MX":
        return {**_NO_PULSE_CHOICE, CONF_DISABLE_ANGLE_SENSING: True}
    return _NO_PULSE_CHOICE


def _smartbed_receivers(_data: Mapping[str, Any]) -> Mapping[Any, str]:
    from .const import SMARTBED_VARIANTS

    return SMARTBED_VARIANTS


def _smartbed_motor_counts(data: Mapping[str, Any]) -> list[int]:
    from .config_flow import _motor_count_options

    variant = data.get(CONF_PROTOCOL_VARIANT)
    return _motor_count_options("smartbed", variant if isinstance(variant, str) else "auto")


def _smartbed_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    data = {**previous, **answers}
    # Only CB24AB serializes a native side. A deliberate receiver change must
    # not carry the old side into a profile whose normal commands force zero.
    if data.get(CONF_PROTOCOL_VARIANT, "auto") not in ("auto", "cb24_ab"):
        data[CONF_CB24_BED_SELECTION] = CB24_BED_SELECTION_DEFAULT
    # A receiver with one layout sets its own motor count.
    if len(counts := _smartbed_motor_counts(data)) == 1:
        data[CONF_MOTOR_COUNT] = counts[0]
    return data


def _smartbed_errors(data: Mapping[str, Any]) -> dict[str, str]:
    if data.get(CONF_MOTOR_COUNT, 2) in _smartbed_motor_counts(data):
        return {}
    return {CONF_MOTOR_COUNT: "invalid_motor_count_for_bed_type"}


def _gmmotors_302_answers(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    data = {**previous, **answers}
    # Retain only the resolved remote, never the scanned text.
    code = data.pop(gmmotors_302.CODE, "")
    child = data.pop(gmmotors_302.CHILD, None)
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if variant not in gmmotors_302.choices(data.get(CONF_BLE_DEVICE_NAME)):
        data[CONF_PROTOCOL_VARIANT] = None
    elif variant in gmmotors_302.QR:
        key = gmmotors_302.child_key(
            code if isinstance(code, str) else "", scanned=variant == "QRRM_scan"
        )
        if key in gmmotors_302.CHILDREN:
            key = child if child in gmmotors_302.CHILDREN[key] else None
        data[CONF_PROTOCOL_VARIANT] = key
    return data


def _gmmotors_302_validate(data: Mapping[str, Any]) -> dict[str, str]:
    variant = data.get(CONF_PROTOCOL_VARIANT)
    name = data.get(CONF_BLE_DEVICE_NAME)
    if variant not in gmmotors_302.LAYOUTS or (
        name is not None and not gmmotors_302.matches_layout(name, variant)
    ):
        return {CONF_PROTOCOL_VARIANT: "invalid_variant_for_bed_type"}
    return {}


def _enso2_suggested_layout(name: str | None) -> object:
    layout = enso2_profiles.advertised_layout(name)
    return layout if layout in enso2_profiles.LAYOUT_CHOICES else REQUIRED


def _asking(key: str, **declared: Any) -> SetupProfile:
    """Add questions and rules to a profile's owned-field declaration."""
    return replace(_BASE.get(key, SetupProfile()), **declared)


def _jerome_motor_count(data: Mapping[str, Any]) -> dict[str, int]:
    product = jerome_app.ALL_PRODUCTS.get(data.get(CONF_PROTOCOL_VARIANT, ""))
    return {CONF_MOTOR_COUNT: 3 if product is not None and product.lumbar else 2}


def _moteck_layouts(*layouts: str) -> FieldCondition:
    return {"field": CONF_PRODUCT_TYPE, "operator": ConditionOperator.IN, "value": list(layouts)}


def _moteck_motor_question_key(layout: str, axis: str) -> str:
    return f"{moteck_tba3.MOTOR_FIELDS[axis]}_{layout}"


def _moteck_motor_questions() -> tuple[Question, ...]:
    # Each layout gets an independent selector with the right choices and defaults,
    # even when the layout is changed in an already-open Home Assistant form.
    def default_motor(data: Mapping[str, Any], layout_id: str, axis: str) -> int:
        layout = moteck_tba3.LAYOUTS[layout_id]
        default = layout.default_motor(axis)
        if moteck_tba3.layout_id(data) != layout_id:
            return default
        current = data.get(moteck_tba3.MOTOR_FIELDS[axis])
        return current if type(current) is int and 1 <= current <= len(layout.axes) else default

    return tuple(
        Question(
            _moteck_motor_question_key(layout_id, axis),
            {motor: moteck_tba3.MOTOR_CHOICES[motor] for motor in range(1, len(layout.axes) + 1)},
            lambda data, layout_id=layout_id, axis=axis: default_motor(data, layout_id, axis),
            when=_moteck_layouts(layout_id),
        )
        for layout_id, layout in moteck_tba3.LAYOUTS.items()
        for axis in layout.axes
    )


def _moteck_layout_settings(
    previous: Mapping[str, Any], answers: Mapping[str, Any],
) -> dict[str, Any]:
    data = {**previous, **answers}
    layout_id = moteck_tba3.layout_id(data)
    layout = moteck_tba3.LAYOUTS[layout_id]
    reset = layout_id != moteck_tba3.layout_id(previous)
    for axis, stored_key in moteck_tba3.MOTOR_FIELDS.items():
        if reset:
            data.pop(stored_key, None)
        motor = data.pop(_moteck_motor_question_key(layout_id, axis), None)
        if axis in layout.axes and type(motor) is int and 1 <= motor <= len(layout.axes):
            data[stored_key] = motor
    return data


def _moteck_tba3_settings(bed_type: str, data: Mapping[str, Any]) -> Mapping[str, Any]:
    layout = moteck_tba3.layout_for(data)
    return {
        CONF_MOTOR_COUNT: len(layout.axes),
        CONF_MOTOR_PULSE_DELAY_MS: moteck_tba3.PROFILES[bed_type].refresh_ms(layout),
    }


def _restonic_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    axes = RESTONIC_AXES.get(data.get(CONF_PRODUCT_TYPE, ""))
    if axes is None:
        return {}
    return {CONF_MOTOR_COUNT: len(axes), CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 200}


def _sven_choices(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.sven import CHOICES
    return CHOICES


def _sven_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.sven import MODELS
    model = MODELS.get(data.get(CONF_PROTOCOL_VARIANT, "unknown"))
    return {} if model is None else {CONF_MOTOR_COUNT: len(model.axes)}


def _konfurt_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.konfurt import LAYOUTS

    layout = LAYOUTS.get(data.get(CONF_PROTOCOL_VARIANT, ""))
    return {} if layout is None else {
        CONF_MOTOR_COUNT: len(layout.axes), CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300,
    }


def _softide_validate(data: Mapping[str, Any]) -> dict[str, str]:
    try:
        softide_app.selected(data)
    except ValueError as err:
        return {str(err): "invalid_selection"}
    return {}


def _softide_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    profile = softide_app.selected(data)
    return {CONF_MOTOR_COUNT: 3 if profile.layout == "S300Y" else 2,
            CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: softide_app.REFRESH_MS}


def _ergosportive_validate(data: Mapping[str, Any]) -> dict[str, str]:
    try:
        ergosportive_app.selected(data)
    except ValueError as err:
        return {str(err): "ergosportive_selection"}
    return {}


def _ergosportive_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    profile = ergosportive_app.selected(data)
    return {CONF_MOTOR_COUNT: max(2, sum(axis in profile.controls for axis in ("head", "feet", "tilt"))),
            CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: ergosportive_app.REFRESH_MS}


def _kingkoil_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.kingkoil import LAYOUTS

    layout = LAYOUTS.get(data.get(CONF_PROTOCOL_VARIANT, ""))
    return {} if layout is None else {
        CONF_MOTOR_COUNT: len(layout.axes), CONF_HAS_MASSAGE: layout.massage,
        CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300,
    }


def _dunlopillo_choices(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.dunlopillo import CHOICES

    return CHOICES


def _dunlopillo_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.dunlopillo import AXES, REFRESH_MS

    layout = data.get(CONF_PROTOCOL_VARIANT, "b2")
    if layout == "auto":
        layout = "b2"
    if layout not in AXES:
        return {}
    return {CONF_MOTOR_COUNT: len(AXES[layout]), CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: REFRESH_MS}


def _movita_choices(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.movita import LAYOUTS

    return LAYOUTS


def _movita_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    layout = data.get(CONF_PROTOCOL_VARIANT)
    if not isinstance(layout, str) or layout not in _movita_choices(data):
        return {}
    return {CONF_MOTOR_COUNT: int(layout)}


def _dynasty_base_a_choices(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.dynasty_base_a import CHOICES

    return CHOICES


def _dynasty_base_a_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.dynasty_base_a import LAYOUTS, REFRESH_MS

    axes = LAYOUTS.get(data.get(CONF_PROTOCOL_VARIANT, "40"))
    return {} if axes is None else {
        CONF_MOTOR_COUNT: len(axes), CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: REFRESH_MS,
    }


def _junasleep_choices(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.junasleep import CHOICES

    return CHOICES


def _junasleep_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.junasleep import AXES, PROFILES

    remote = data.get(CONF_PROTOCOL_VARIANT, "")
    if remote not in PROFILES:
        return {}
    return {CONF_MOTOR_COUNT: len(AXES[remote]), CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: PROFILES[remote].refresh_ms}


def _somos_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.somos import PRODUCTS

    product = PRODUCTS.get(data.get(CONF_PROTOCOL_VARIANT, ""))
    if product is None:
        return {}
    return {CONF_MOTOR_COUNT: len(product.axes), CONF_HAS_MASSAGE: product.massage,
            CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300}


def _comfortbase_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.comfortbase import PRODUCTS

    product = PRODUCTS.get(data.get(CONF_PROTOCOL_VARIANT, ""))
    if product is None:
        return {}
    return {
        CONF_MOTOR_COUNT: len(product.axes) - ("both" in product.axes),
        CONF_HAS_MASSAGE: product.massage_light,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_DELAY_MS: 100,
    }


def _smart_sleep_models(data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.smart_sleep import MODELS
    return {str(model): f"{label} ({model})" for model, label in MODELS.items()
            if data.get(CONF_PROTOCOL_VARIANT) != "p2" or model == 80}


def _sync_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    if discovered is None and isinstance(address := data.get(CONF_ADDRESS), str):
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    result = dict(data)
    if discovered is not None and sync_app.receiver_prefix(name := discovered.device.name):
        result.setdefault(CONF_BLE_DEVICE_NAME, name)
    return result


def _sync_choices(data: Mapping[str, Any]) -> Mapping[str, str]:
    choices = sync_app.route_choices(data.get(CONF_BLE_DEVICE_NAME))
    saved = data.get(CONF_PROTOCOL_VARIANT)
    if isinstance(saved, str) and (remote := sync_app.REMOTES.get(saved)) is not None:
        choices.setdefault(saved, remote.title)
    return choices


def _sync_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    data = {**previous, **answers}
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if not isinstance(variant, str) or variant not in _sync_choices(previous):
        data.pop(CONF_PROTOCOL_VARIANT, None)
    return data


def _sync_default(data: Mapping[str, Any]) -> object:
    choices = _sync_choices(data)
    return next(iter(choices)) if len(choices) == 1 else REQUIRED


def _sync_validate(data: Mapping[str, Any]) -> dict[str, str]:
    if data.get(CONF_PROTOCOL_VARIANT) not in _sync_choices(data):
        return {CONF_PROTOCOL_VARIANT: "ergomotion_sync_select_remote"}
    return {}


def _sync_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    if (remote := sync_app.REMOTES.get(data.get(CONF_PROTOCOL_VARIANT, ""))) is None:
        return {}
    return {
        CONF_MOTOR_COUNT: len(remote.motors) - ("both_heads" in remote.motors),
        CONF_HAS_MASSAGE: remote.massage,
        CONF_HAS_LIGHT: remote.light is not None,
    }


def _axis_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    result = dict(data)
    if discovered is not None and (name := discovered.name):
        if axis_app.valid_id(name):
            result.setdefault(CONF_BLE_DEVICE_NAME, name)
        if (model := axis_app.model_for_name(name)) is not None:
            result.setdefault(CONF_PRODUCT_TYPE, model)
    return result


def _axis_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    data = {**previous, **answers}
    if isinstance(name := data.get(CONF_BLE_DEVICE_NAME), str):
        data[CONF_BLE_DEVICE_NAME] = name.strip()
    return data


def _axis_validate(data: Mapping[str, Any]) -> dict[str, str]:
    try:
        axis_app.selected(data)
    except ValueError as err:
        key = str(err)
        return {key: "axis_invalid_model" if key == CONF_PRODUCT_TYPE else "axis_invalid_device_id"}
    return {}


def _axis_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    model = axis_app.selected(data)
    return {
        CONF_MOTOR_COUNT: len(model.motors),
        CONF_HAS_MASSAGE: model.massage_light,
        CONF_HAS_LIGHT: model.massage_light,
        CONF_MOTOR_PULSE_DELAY_MS: model.repeat_ms,
    }


def _sleep_assist_pro_validate(data: Mapping[str, Any]) -> dict[str, str]:
    try:
        sleep_assist_pro_app.selected(data)
    except ValueError as err:
        field = str(err)
        return {field: {
            sleep_assist_pro_app.CONF_SLEEP_LAYOUT: "sleep_assist_pro_realtime_unavailable",
            sleep_assist_pro_app.CONF_RECORDING_SIDE: "sleep_assist_pro_recording_side_unavailable",
        }.get(field, "sleep_assist_pro_invalid_selection")}
    return {}


def _sleep_assist_pro_receiver(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    if context.entry_id is None:
        return {}

    from homeassistant.config_entries import ConfigEntryState

    from .config_flow import sleep_assist_pro_live_match

    matches = sleep_assist_pro_live_match(context.hass, context.entry_id, data)
    if matches is False:
        return {CONF_BLE_DEVICE_NAME: "sleep_assist_pro_invalid_selection"}
    entry = context.hass.config_entries.async_get_entry(context.entry_id)
    if matches is None and entry is not None and entry.state is ConfigEntryState.LOADED:
        # Configure can't probe an idle receiver. Reconfigure can, before applying.
        before = sleep_assist_pro_app.selected(entry.data)
        after = sleep_assist_pro_app.selected(data)
        if (before.route, before.indication) != (after.route, after.indication):
            return {CONF_BLE_DEVICE_NAME: "sleep_assist_pro_needs_reconfigure"}
    return {}


def _sleep_assist_pro_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    profile = sleep_assist_pro_app.selected(data)
    return {
        CONF_MOTOR_COUNT: max(2, len(profile.controls & {"head", "feet", "tilt", "side_b", "lumbar"})),
        CONF_HAS_MASSAGE: not sleep_assist_pro_app.PICKER_MASSAGE.keys().isdisjoint(profile.controls),
        CONF_HAS_LIGHT: profile.light,
        CONF_MOTOR_PULSE_DELAY_MS: profile.motion_interval_ms,
    }


def _sleep_assist_pro_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    staged = {**previous, **answers}
    if (
        sleep_assist_pro_app.route_for_id(previous.get(CONF_BLE_DEVICE_NAME)) == "p3"
        and sleep_assist_pro_app.route_for_id(staged.get(CONF_BLE_DEVICE_NAME)) != "p3"
    ):
        staged.pop(sleep_assist_pro_app.CONF_RECORDING_SIDE, None)
    return staged


_SLEEP_ASSIST_PRO_CUSTOM: Final[FieldCondition] = {
    "field": sleep_assist_pro_app.CONF_MODEL,
    "operator": ConditionOperator.NOT_IN,
    "value": [key for key in sleep_assist_pro_app.MODEL_CHOICES if key != sleep_assist_pro_app.CUSTOM_MODEL],
}
_SLEEP_ASSIST_PRO_TAGS: Final[FieldCondition] = {
    "field": sleep_assist_pro_app.CONF_MODEL,
    "operator": ConditionOperator.EQ,
    "value": sleep_assist_pro_app.TAG_LAYOUT,
}
_SLEEP_ASSIST_PRO_MANUAL: Final[FieldCondition] = {
    "field": sleep_assist_pro_app.CONF_MODEL,
    "operator": ConditionOperator.NOT_IN,
    "value": [
        key for key in sleep_assist_pro_app.MODEL_CHOICES
        if key not in (sleep_assist_pro_app.CUSTOM_MODEL, sleep_assist_pro_app.TAG_LAYOUT)
    ],
}


def _sleep_assist_pro_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    seeded = _discovered_name_seed(hass, data, discovered)
    if sleep_assist_pro_app.CONF_MODEL not in seeded and sleep_assist_pro_app.CONF_CONTROLS not in seeded:
        if (model := sleep_assist_pro_app.detected_model(seeded.get(CONF_BLE_DEVICE_NAME))) is not None:
            seeded[sleep_assist_pro_app.CONF_MODEL] = model
    return seeded


_SLEEP_ASSIST_PRO_SETUP: Final = SetupProfile(
    owns={
        CONF_MOTOR_COUNT: SET_BY_PROFILE,
        CONF_HAS_MASSAGE: SET_BY_PROFILE,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_PROTOCOL_VARIANT: "auto",
        CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    },
    questions=(
        Question(CONF_BLE_DEVICE_NAME, text=True),
        Question(sleep_assist_pro_app.CONF_MODEL, sleep_assist_pro_app.MODEL_CHOICES,
                 sleep_assist_pro_app.CUSTOM_MODEL, searchable=True),
        Question(sleep_assist_pro_app.CONF_SLEEP_LAYOUT, sleep_assist_pro_app.SLEEP_LAYOUTS, "off"),
        Question(CONF_PRODUCT_TYPE, default="", text=True, when=_SLEEP_ASSIST_PRO_MANUAL),
        Question(sleep_assist_pro_app.CONF_CONTROLS, sleep_assist_pro_app.CONTROL_CHOICES,
                 [], multiple=True, when=_SLEEP_ASSIST_PRO_CUSTOM),
        Question(CONF_HAS_LIGHT, default=False, when=_SLEEP_ASSIST_PRO_MANUAL),
        Question(sleep_assist_pro_app.CONF_MODEL_TAGS, default=[], text=True, multiple=True,
                 when=_SLEEP_ASSIST_PRO_TAGS),
        Question(sleep_assist_pro_app.CONF_MASSAGE_TAGS, default=[], text=True, multiple=True,
                 when=_SLEEP_ASSIST_PRO_TAGS),
        Question(sleep_assist_pro_app.CONF_RGB, default=False, when=_SLEEP_ASSIST_PRO_TAGS),
        Question(sleep_assist_pro_app.CONF_LEGACY, default=False, when=_SLEEP_ASSIST_PRO_MANUAL),
    ),
    seed=_sleep_assist_pro_seed,
    normalize=_sleep_assist_pro_normalize,
    validate=_sleep_assist_pro_validate,
    check=_sleep_assist_pro_receiver,
    derive=_sleep_assist_pro_derive,
)


# A listed series sets the remote's keys; Other asks for them.
_SLEEP_ASSISTANT_OTHER: Final[FieldCondition] = {
    "field": sleep_assistant_app.CONF_SLEEP_ASSISTANT_SERIES,
    "value": sleep_assistant_app.OTHER_SERIES,
}


def _smart_life_base_validate(data: Mapping[str, Any]) -> dict[str, str]:
    name = data.get(CONF_BLE_DEVICE_NAME, "")
    if not smart_life_base.valid_identity(name):
        return {CONF_BLE_DEVICE_NAME: "smart_life_base_id"}
    try:
        smart_life_base.selected(data)
    except ValueError:
        return {sleep_assistant_app.CONF_SLEEP_ASSISTANT_PARAMETERS: "sleep_assistant_invalid_settings"}
    return {}


def _sleep_assistant_validate(data: Mapping[str, Any]) -> dict[str, str]:
    try:
        sleep_assistant_app.selected(data)
    except (ValueError, TypeError):
        return {sleep_assistant_app.CONF_SLEEP_ASSISTANT_PARAMETERS: "sleep_assistant_invalid_settings"}
    return {}


def _sleep_assistant_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    profile = sleep_assistant_app.selected(data)
    return {CONF_MOTOR_COUNT: 2 + int("m7" in profile.controls) + int("m8" in profile.controls),
            CONF_HAS_MASSAGE: bool(profile.controls & {"m1", "m2", "m3", "m4", "m5", "m6"})}


def _onlysnore_models(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.onlysnore import MODELS

    return {model: model for model in MODELS}


def _shus_layouts(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.shus import LAYOUTS

    return dict(LAYOUTS)


def _shus_lifts(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.shus import LIFT_LAYOUTS

    return dict(LIFT_LAYOUTS)


_SHUS_POSITION_LAYOUT: Final[FieldCondition] = {
    "field": CONF_SHUS_LIFT_LAYOUT, "operator": ConditionOperator.IN, "value": ["whole", "split"],
}


def _shus_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    data = {**previous, **answers}
    if not is_field_visible(_SHUS_POSITION_LAYOUT, data):
        data.pop(CONF_DISABLE_ANGLE_SENSING, None)
    store_read_positions(data)
    return data


def _shus_derive(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.shus import LiftLayout

    lift = data.get(CONF_SHUS_LIFT_LAYOUT, LiftLayout.NONE)
    return {CONF_MOTOR_COUNT: 3 if lift == LiftLayout.SPLIT else 2}


def _onlysnore_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    from .profiles.onlysnore import advertisement

    result = dict(data)
    if discovered and result.get(CONF_PRODUCT_TYPE) not in _onlysnore_models(result):
        result[CONF_PRODUCT_TYPE] = (
            advertisement(
                discovered.name or "", discovered.manufacturer_data or {}, discovered.address
            )
            or "unKnow"
        )
    return result


def _smart_sleep_seed(hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    from .profiles.smart_sleep import advertisement
    result = dict(data)
    if discovered:
        found = advertisement(discovered.name or "", discovered.manufacturer_data or {}, discovered.address)
        if found:
            if result.get(CONF_PROTOCOL_VARIANT) not in ("p1", "p2"):
                result[CONF_PROTOCOL_VARIANT] = found.format
            if str(result.get(CONF_PRODUCT_TYPE)) not in _smart_sleep_models(result):
                result[CONF_PRODUCT_TYPE] = str(found.model)
    return result


def _smart_sleep_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    result = {**previous, **answers}
    if result.get(CONF_PROTOCOL_VARIANT) == "p2":
        result[CONF_PRODUCT_TYPE] = "80"
    return result


def _ergobq_setup(*, current: bool) -> SetupProfile:
    def products(_data: Mapping[str, Any]) -> dict[str, str]:
        from .profiles import ergobq

        return ergobq.CURRENT_PRODUCTS if current else ergobq.LEGACY_PRODUCTS

    def errors(data: Mapping[str, Any]) -> dict[str, str]:
        from .profiles.ergobq import validate_setup

        return validate_setup(data, current=current)

    def settings(data: Mapping[str, Any]) -> dict[str, Any]:
        from .profiles.ergobq import axes_for

        try:
            return {CONF_MOTOR_COUNT: len(axes_for(data, current=current))}
        except ValueError, TypeError, AttributeError:
            return {}

    def seed(
        _hass: HomeAssistant, data: Mapping[str, Any], info: BluetoothServiceInfoBleak | None
    ) -> dict[str, Any]:
        from .codec.ergobq import IDENTITY_SERVICE
        from .profiles.ergobq import product

        if info is not None and CONF_PRODUCT_TYPE not in data:
            identity = (info.service_data or {}).get(IDENTITY_SERVICE, b"")
            if selected := product(identity, info.name):
                return {**data, CONF_PRODUCT_TYPE: selected}
        return dict(data)

    return SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(
            Question(CONF_PRODUCT_TYPE, products),
            *(() if current else (Question("ergobq_serial", text=True, default=""),)),
            Question("ergobq_stamp", default="", validator=TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))),
        ),
        derive=settings, validate=errors, seed=seed if current else None,
        title=lambda _data: "ErgoBQ BED (1.9)" if current else "ErgoBQ BED",
        imports=("profiles.ergobq",),
    )


def _flexispot_models(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.flexispot import PROFILES
    return {key: profile.label for key, profile in PROFILES.items()}


def _flexispot_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.flexispot import PROFILES
    profile = PROFILES.get(str(data.get(CONF_PRODUCT_TYPE)))
    return {CONF_MOTOR_COUNT: len(profile.motors) if profile else 2,
            CONF_HAS_MASSAGE: True, CONF_HAS_LIGHT: profile.light if profile else False}


def _bevmarks_layouts(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.bevmarks import PROFILES
    return {key: profile.label for key, profile in PROFILES.items()}


def _bevmarks_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.bevmarks import PROFILES
    profile = PROFILES.get(str(data.get(CONF_PRODUCT_TYPE)))
    return {CONF_HAS_MASSAGE: profile is not None and profile.massage}


def _leisi_layouts(_data: Mapping[str, Any]) -> dict[str, str]:
    return {key: layout.label for key, layout in leisi.LAYOUTS.items()}


def _leisi_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Preselect the page the app opens for the bed's serial number."""
    from homeassistant.components import bluetooth

    from .bluetooth_transport import advertised_local_name

    if data.get(CONF_PRODUCT_TYPE) in leisi.LAYOUTS:
        return dict(data)
    info = discovered or bluetooth.async_last_service_info(hass, data[CONF_ADDRESS])
    layout = info and (
        leisi.layout_from_name(info.name) or leisi.layout_from_name(advertised_local_name(info))
    )
    return {**data, CONF_PRODUCT_TYPE: layout} if layout else dict(data)


def _leisi_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    layout = leisi.LAYOUTS.get(str(data.get(CONF_PRODUCT_TYPE)))
    return {CONF_MOTOR_COUNT: len(layout.motors) if layout else 2}


def _moteck_bed_control_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    remote = moteck_bed_control.REMOTES.get(str(data.get(CONF_PRODUCT_TYPE)))
    # "Both" is a key, not a motor.
    return {CONF_MOTOR_COUNT: len(remote.motors.keys() - {"head_legs"}) if remote else 2}


def _linx_models(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.linx import PROFILES
    return {key: profile.label for key, profile in PROFILES.items()}


def _linx_transports(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.linx import TRANSPORT_CHOICES
    return dict(TRANSPORT_CHOICES)


def _linx_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .codec.linx import startup_query
    from .profiles.linx import ROUTES
    errors = {}
    if data.get(CONF_PRODUCT_TYPE) not in _linx_models(data):
        errors[CONF_PRODUCT_TYPE] = "invalid_selection"
    if data.get(CONF_PROTOCOL_VARIANT) not in _linx_transports(data):
        errors[CONF_PROTOCOL_VARIANT] = "invalid_selection"
    name = data.get(CONF_BLE_DEVICE_NAME)
    if not isinstance(name, str) or not name or len(name.encode()) > 248:
        errors[CONF_BLE_DEVICE_NAME] = "invalid_selection"
    elif (route := ROUTES.get(str(data.get(CONF_PROTOCOL_VARIANT)))) is not None and route.event_transport == "uart":
        try:
            startup_query(name)
        except (ValueError, UnicodeError):
            errors[CONF_BLE_DEVICE_NAME] = "invalid_selection"
    return errors


def _jiecang_layout_app(bed_type: str) -> SetupProfile:
    """Vitapur RisePro, Dream Motion and Dream Comfort ask for the motor layout, massage and light."""
    return SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(bed_type), lambda _data: REQUIRED),
            Question(CONF_HAS_MASSAGE, default=False),
            Question(CONF_HAS_LIGHT, default=False),
        ),
        derive=lambda data: {
            CONF_MOTOR_COUNT: jiecang_profiles.motor_count(str(data.get(CONF_PROTOCOL_VARIANT, "standard_2"))),
        },
    )


def _avanti_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    model = jiecang_profiles.AVANTI_MODELS.get(str(data.get(CONF_PROTOCOL_VARIANT)))
    if model is None:
        return {}
    return {
        CONF_MOTOR_COUNT: jiecang_profiles.motor_count(model.layout),
        CONF_HAS_LIGHT: model.light,
        CONF_HAS_MASSAGE: model.massage,
    }


def _jiecang_model_app(
    bed_type: str, models: Mapping[str, jiecang_profiles.LeaModel | jiecang_profiles.DreamRelaxModel], repeat_ms: int,
) -> SetupProfile:
    """Smart Bed LEA and Dream Relax ask for the bed, which decides its massage and light."""

    def settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
        model = models.get(str(data.get(CONF_PROTOCOL_VARIANT)))
        return {} if model is None else {CONF_HAS_MASSAGE: model.massage, CONF_HAS_LIGHT: model.light}

    return SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: repeat_ms,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(bed_type), lambda _data: REQUIRED),),
        derive=settings,
    )


def _a80_models(_data: Mapping[str, Any]) -> Mapping[str, str]:
    return {key: model.label for key, model in jiecang_profiles.A80_MODELS.items()}


def _a80_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    models = jiecang_profiles.A80_MODELS
    model = models.get(str(data.get(CONF_PRODUCT_TYPE)), models["classic"])
    return {
        CONF_MOTOR_COUNT: len(jiecang_profiles.A80.layouts[model.layout]),
        CONF_HAS_MASSAGE: model.accessories,
    }


def _leva_models(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.leva import MODELS

    return {key: model.label for key, model in MODELS.items()}


def _leva_receivers(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.leva import RECEIVERS

    return dict(RECEIVERS)


def _leva_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if str(data.get(CONF_PRODUCT_TYPE)) not in _leva_models(data):
        errors[CONF_PRODUCT_TYPE] = "invalid_selection"
    if str(data.get(CONF_PROTOCOL_VARIANT)) not in _leva_receivers(data):
        errors[CONF_PROTOCOL_VARIANT] = "invalid_selection"
    return errors


def _leva_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.leva import selected_profile

    profile = selected_profile(data.get(CONF_PRODUCT_TYPE), data.get(CONF_PROTOCOL_VARIANT))
    if profile is None:
        return {}
    return {
        CONF_MOTOR_COUNT: max(2, len(profile.axes)),
        CONF_HAS_MASSAGE: profile.expanded_remote,
    }


def _symphony_sleep_choices(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.symphony_sleep import MODELS
    return {key: model.label for key, model in MODELS.items()}


def _symphony_sleep_transports(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.symphony_sleep import TRANSPORT_CHOICES
    return dict(TRANSPORT_CHOICES)


def _symphony_sleep_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if data.get(CONF_PRODUCT_TYPE) not in _symphony_sleep_choices(data):
        errors[CONF_PRODUCT_TYPE] = "invalid_selection"
    if data.get(CONF_PROTOCOL_VARIANT) not in _symphony_sleep_transports(data):
        errors[CONF_PROTOCOL_VARIANT] = "invalid_selection"
    return errors


def _symphony_sleep_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    return {CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: data.get(CONF_PRODUCT_TYPE) != "400E"}


def _symphony_seed(_hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    from .profiles.symphony import SELECTORS, selector_from_scan

    if discovered is None:
        return dict(data)
    name = discovered.device.name or discovered.name
    seeded = {CONF_BLE_DEVICE_NAME: name, **data}
    if data.get(CONF_PROTOCOL_VARIANT) not in SELECTORS:
        seeded[CONF_PROTOCOL_VARIANT] = str(selector_from_scan(name, discovered.manufacturer_data))
    return seeded


def _symphony_products(data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.symphony import CATALOG_PRODUCTS, PRODUCTS

    choices = {key: product.name for key, product in CATALOG_PRODUCTS.items()}
    if data.get(CONF_PRODUCT_TYPE) == "20":
        choices["20"] = PRODUCTS["20"].name
    return choices


def _symphony_selectors(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.symphony import SELECTORS

    return SELECTORS


def _symphony_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.symphony import PRODUCTS

    product = PRODUCTS.get(data.get(CONF_PRODUCT_TYPE, ""))
    if product is None:
        return {}
    return {CONF_MOTOR_COUNT: len(product.axes) - int("head_foot_lift" in product.axes), CONF_HAS_MASSAGE: product.massage is not None or data.get(CONF_PROTOCOL_VARIANT) in ("8", "9")}


def _symphony_errors(data: Mapping[str, Any]) -> dict[str, str]:
    if data.get(CONF_PRODUCT_TYPE) not in _symphony_products(data) or data.get(CONF_PROTOCOL_VARIANT) not in _symphony_selectors(data):
        return {"base": "symphony_profile"}
    from .profiles.symphony import PRODUCTS

    if data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS and PRODUCTS[data[CONF_PRODUCT_TYPE]].page not in ("split_p1", "split_p3"):
        return {"base": "symphony_unpair_first"}
    return {}


def _berun_seed(_hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    from .profiles.berun import PROFILES, advertisement
    result = dict(data)
    if discovered is not None and result.get(CONF_PROTOCOL_VARIANT) not in PROFILES:
        variant = advertisement(discovered.name or "", discovered.manufacturer_data or {})
        if variant is not None:
            result[CONF_PROTOCOL_VARIANT] = variant
    return result


def _nerum_seed(_hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    from .profiles.nerum import advertisement

    result = dict(data)
    if discovered is not None:
        name = discovered.device.name or discovered.name
        found = advertisement(name)
        if found is not None:
            if result.get(CONF_PROTOCOL_VARIANT) not in ("p1", "p2", "p3"):
                result[CONF_PROTOCOL_VARIANT] = found.protocol
            result.setdefault(CONF_BLE_DEVICE_NAME, name)
    return result


def _suta_derive(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.suta import profile_for_name

    name = str(data.get(CONF_BLE_DEVICE_NAME, ""))
    profile = profile_for_name(name, data.get(CONF_PROTOCOL_VARIANT))
    return {CONF_DISABLE_ANGLE_SENSING: not name.startswith("SUTA-RBHC"),
            CONF_MOTOR_PULSE_DELAY_MS: profile.refresh_ms or 150 if profile else 150}


def _truemotion_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.truemotion import name_matches

    return {} if name_matches(data.get(CONF_BLE_DEVICE_NAME)) else {CONF_BLE_DEVICE_NAME: "truemotion_name"}


def _suta_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.suta import profile_for_name

    name = data.get(CONF_BLE_DEVICE_NAME)
    profile = (
        profile_for_name(name, data.get(CONF_PROTOCOL_VARIANT))
        if isinstance(name, str) and name.startswith("SUTA-") else None
    )
    return {} if profile is not None and profile.key != "MattressControllerDrawerFragment" else {CONF_BLE_DEVICE_NAME: "suta_name"}


def relax_motion_seed_input(data: Mapping[str, Any], answers: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    """Discard only an unchanged detected suggestion when its app page changes."""
    from .profiles.relax_motion import advertisement, discovery_matches, model_number, route_name
    result = {**data, **answers}
    if answers.get(CONF_PRODUCT_TYPE) == "":
        result.pop(CONF_PRODUCT_TYPE, None)
    if discovered and discovery_matches(discovered.advertisement.local_name, discovered.service_uuids or (), route=route_name(data.get(CONF_PROTOCOL_VARIANT))) and result.get(CONF_PROTOCOL_VARIANT) != data.get(CONF_PROTOCOL_VARIANT):
        previous = model_number(data.get(CONF_PRODUCT_TYPE))
        detected = advertisement(discovered.manufacturer_data or {}, legacy=data.get(CONF_PROTOCOL_VARIANT) == "legacy")
        if previous is not None and previous == detected and model_number(answers.get(CONF_PRODUCT_TYPE)) == previous:
            result.pop(CONF_PRODUCT_TYPE, None)
    return result


def _dorsal_routes(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.dorsal import ROUTES

    return ROUTES


def _dorsal_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.dorsal import code_for

    route, code = data.get(CONF_PROTOCOL_VARIANT), data.get(CONF_PRODUCT_TYPE)
    if (route == "restored" or route == "roomi" and code) and code_for(route, code) is None:
        return {CONF_PRODUCT_TYPE: "dorsal_project_code"}
    return {}


def _relax_motion_seed(hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    from .profiles.relax_motion import advertisement, discovery_matches, route_name
    result = dict(data)
    if discovered and CONF_PRODUCT_TYPE not in result and discovery_matches(discovered.advertisement.local_name, discovered.service_uuids or (), route=route_name(result.get(CONF_PROTOCOL_VARIANT))):
        number = advertisement(discovered.manufacturer_data or {}, legacy=result.get(CONF_PROTOCOL_VARIANT) == "legacy")
        if number is not None:
            result[CONF_PRODUCT_TYPE] = str(number)
    return result


def _relax_motion_normalize(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.relax_motion import model_number
    result = {**previous, **answers}
    number = model_number(result.get(CONF_PRODUCT_TYPE))
    if number is not None:
        result[CONF_PRODUCT_TYPE] = str(number)
    return result


def _cheers_smart_butler_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .bluetooth_transport import advertised_local_name

    seeded = dict(data)
    address = data.get(CONF_ADDRESS)
    if CONF_PRODUCT_TYPE in seeded or not isinstance(address, str):
        return seeded
    if discovered is None or discovered.address.casefold() != address.casefold():
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    if (
        discovered is None
        or discovered.address.casefold() != address.casefold()
        or cheers_smart_butler.MOTOR_SERVICE not in {
            uuid.lower() for uuid in discovered.service_uuids
        }
        or any(cheers_smart_butler.sofa_name(name) for name in (
            discovered.name, discovered.device.name, advertised_local_name(discovered)
        ))
    ):
        return seeded
    raw = discovered.raw if isinstance(discovered.raw, bytes) else None
    number = cheers_smart_butler.advertised_motor_model(discovered.manufacturer_data, raw)
    if number is not None:
        seeded[CONF_PRODUCT_TYPE] = cheers_smart_butler.product_for_motor_model(number)
    return seeded


def _cheers_smart_butler_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if cheers_smart_butler.profile(data.get(CONF_PRODUCT_TYPE)) is None:
        errors[CONF_PRODUCT_TYPE] = "cheers_smart_butler_model"
    if not cheers_smart_butler.address_matches(data.get(CONF_ADDRESS), data.get(CONF_CHEERS_SMART_BUTLER_RECEIVER)):
        errors[CONF_CHEERS_SMART_BUTLER_RECEIVER] = "cheers_smart_butler_confirm_receiver"
    return errors


def _relax_motion_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.relax_motion import ROUTES, model_number
    errors = {} if model_number(data.get(CONF_PRODUCT_TYPE)) is not None else {CONF_PRODUCT_TYPE: "relax_motion_model"}
    if data.get(CONF_PROTOCOL_VARIANT, "relax") not in ROUTES:
        errors[CONF_PROTOCOL_VARIANT] = "invalid_selection"
    return errors


def _relax_motion_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.relax_motion import axes, model, model_number
    number = model_number(data.get(CONF_PRODUCT_TYPE))
    selected = model(number, str(data.get(CONF_PROTOCOL_VARIANT, "relax"))) if number is not None else None
    return {CONF_MOTOR_COUNT: len(axes(selected)) if selected else 2, CONF_HAS_MASSAGE: False}


def _relax_motion_routes(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.relax_motion import ROUTES
    return ROUTES


def _easyctrl_models(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.easyctrl import CHOICES
    return CHOICES


def _easyctrl_seed(hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    from .profiles.easyctrl import advertised_model
    result = dict(data)
    if discovered and CONF_PRODUCT_TYPE not in result:
        model = advertised_model(discovered.manufacturer_data or {})
        if model is not None:
            result[CONF_PRODUCT_TYPE] = str(model)
    return result


def _easyctrl_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .profiles.easyctrl import MODELS
    model = MODELS.get(int(data[CONF_PRODUCT_TYPE])) if str(data.get(CONF_PRODUCT_TYPE, "")).isdigit() else None
    return {CONF_MOTOR_COUNT: model.motor_count if model else 2, CONF_HAS_MASSAGE: bool(model and model.massage)}


def _relax_remote_seed(
    bed_type: str,
    hass: HomeAssistant,
    data: Mapping[str, Any],
    discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Fill in the model the bed advertises, as the apps read it."""
    from homeassistant.components import bluetooth

    address = data.get(CONF_ADDRESS)
    if isinstance(address, str) and (
        discovered is None or discovered.address.casefold() != address.casefold()
    ):
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    company = relax_remote.advertised(discovered.manufacturer_data) if discovered else None
    if (
        relax_remote.model(bed_type, data.get(CONF_PROTOCOL_VARIANT)) is None
        and company in relax_remote.MODELS[bed_type]
    ):
        return {**data, CONF_PROTOCOL_VARIANT: str(company)}
    return dict(data)


def _relax_remote_settings(bed_type: str, data: Mapping[str, Any]) -> dict[str, Any]:
    model = relax_remote.model(bed_type, data.get(CONF_PROTOCOL_VARIANT))
    return {
        CONF_MOTOR_COUNT: model.motor_count if model else 2,
        CONF_HAS_MASSAGE: bool(model and model.page.massage),
    }


def _cheerssleep_models(data: Mapping[str, Any]) -> Mapping[str, str]:
    from .beds.cheerssleep.catalog import MODELS

    # App entries that differ only in their key show once; a saved entry keeps
    # its own. Entries that share a name but not their commands keep the key.
    saved = str(data.get(CONF_PRODUCT_TYPE, ""))
    by_model: dict[Any, str] = {}
    for key, model in MODELS.items():
        same = replace(model, key=0)
        if same not in by_model or str(key) == saved:
            by_model[same] = str(key)
    names = [model.label for model in by_model]
    return {
        key: model.label if names.count(model.label) == 1 else f"{model.label} ({key})"
        for model, key in by_model.items()
    }


def _cheerssleep_seed(hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None) -> dict[str, Any]:
    from .beds.cheerssleep.catalog import advertisement
    result = dict(data)
    if discovered and (found := advertisement(discovered.manufacturer_data or {})) and CONF_PRODUCT_TYPE not in result:
        result[CONF_PRODUCT_TYPE] = str(found[0].key)
    return result


def _cheerssleep_errors(data: Mapping[str, Any]) -> dict[str, str]:
    return {} if str(data.get(CONF_PRODUCT_TYPE, "45")) in _cheerssleep_models(data) else {CONF_PRODUCT_TYPE: "cheerssleep_model_required"}


def _cheerssleep_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    from .beds.cheerssleep.catalog import MODELS
    model = MODELS.get(int(data.get(CONF_PRODUCT_TYPE, 45)), MODELS[45])
    motors = len(model.axes) - ("all" in model.axes) if model.format == "p3" else min(4, max(2, len(model.axes)))
    return {CONF_MOTOR_COUNT: motors, CONF_HAS_MASSAGE: model.massage or model.sonic or model.as_layout}


def _legacy_choices(data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.richmat_legacy import choices

    return choices(data[CONF_BED_TYPE])


def _legacy_default(data: Mapping[str, Any]) -> str:
    from .profiles.richmat_legacy import matching_profile

    selected = data.get(CONF_PROTOCOL_VARIANT)
    if isinstance(selected, str) and selected in _legacy_choices(data):
        return selected
    return matching_profile(data[CONF_BED_TYPE], data.get(CONF_BLE_DEVICE_NAME))


def _legacy_title(data: Mapping[str, Any]) -> str:
    from .profiles.richmat_legacy import APP_NAMES

    app = data[CONF_BED_TYPE]
    app_label = "W.Silver Products (older)" if app == "wsilver_legacy" else APP_NAMES[app]
    variant = data.get(CONF_PROTOCOL_VARIANT)
    return f"{app_label} {_legacy_choices(data).get(variant, variant)}" if variant else app_label


def _legacy_errors(data: Mapping[str, Any]) -> dict[str, str]:
    return {} if data.get(CONF_PROTOCOL_VARIANT) in _legacy_choices(data) else {CONF_PROTOCOL_VARIANT: "invalid_selection"}


def _simmons_blue_layouts(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.simmons_blue import LAYOUTS

    return {key: layout.label for key, layout in LAYOUTS.items()}


def _qms_trimix_model_choices(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.qms_trimix import MODEL_CHOICES

    return MODEL_CHOICES


def _qms_trimix_selection_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.qms_trimix import selection_errors

    return selection_errors(data, data.get(CONF_ADDRESS, ""))


def _okin_legacy_remote_questions(bed_type: str) -> SetupProfile:
    from .profiles.okin_legacy_remotes import PROFILES, REFRESH_MS

    profile = PROFILES[bed_type]
    choices = {key: layout.label for key, layout in profile.layouts.items()}

    def errors(data: Mapping[str, Any]) -> dict[str, str]:
        result = {}
        if data.get(CONF_PROTOCOL_VARIANT) not in choices:
            result[CONF_PROTOCOL_VARIANT] = "invalid_selection"
        if not data.get(CONF_ADDRESS) or data.get(profile.receiver_key) != data[CONF_ADDRESS]:
            result[profile.receiver_key] = "okin_legacy_confirm_receiver"
        return result

    return _asking(
        bed_type,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, lambda _data: choices),
            Question(
                profile.receiver_key,
                lambda data: {data[CONF_ADDRESS]: f"Yes, the app moves the bed at {data[CONF_ADDRESS]}"},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: REFRESH_MS,
        },
        derive=lambda data: {CONF_MOTOR_COUNT: len(profile.layouts[data[CONF_PROTOCOL_VARIANT]].axes)}
        if data.get(CONF_PROTOCOL_VARIANT) in choices else {},
        validate=errors,
    )


def _lattoflex_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.lattoflex import confirmed_receiver

    address = data.get(CONF_ADDRESS)
    if isinstance(address, str) and confirmed_receiver(data, address):
        return {}
    return {CONF_LATTOFLEX_RECEIVER: "lattoflex_confirm_receiver"}


def _comfortbase_ore_models(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.comfortbase_ore import MODEL_CHOICES

    return MODEL_CHOICES


def _comfortbase_ore_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.comfortbase_ore import selection_errors

    return selection_errors(data, data.get(CONF_ADDRESS, ""))


def _aeroflex_bed_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if data.get(CONF_PRODUCT_TYPE) not in aeroflex_bed.LAYOUT_LABELS:
        errors[CONF_PRODUCT_TYPE] = "aeroflex_layout"
    if data.get(CONF_AEROFLEX_TRANSPORT) not in aeroflex_bed.ROUTES:
        errors[CONF_AEROFLEX_TRANSPORT] = "aeroflex_transport"
    address, confirmed = data.get(CONF_ADDRESS), data.get(CONF_AEROFLEX_RECEIVER)
    if not isinstance(address, str) or confirmed != address:
        errors[CONF_AEROFLEX_RECEIVER] = "aeroflex_confirm_receiver"
    return errors


def _auto_pilot_seed(
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    if discovered and discovered.name and discovered.name.startswith(auto_pilot_2.PREFIXES):
        return {CONF_PRODUCT_TYPE: auto_pilot_2.identify(discovered.name), **data}
    return dict(data)


def _simmons_plus_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Keep the Bluetooth name, which picks the default remote and gates status."""
    from homeassistant.components import bluetooth

    info = discovered or bluetooth.async_last_service_info(hass, data[CONF_ADDRESS])
    name = simmons_plus.app_name(info.name) if info is not None else None
    return {**data, CONF_BLE_DEVICE_NAME: name} if name else dict(data)


def _ibedflex_seed(
    models: Mapping[str, ibedflex.Model],
    _hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Preselect the type the app opens for the mattress's Bluetooth name."""
    from .bluetooth_transport import advertised_local_name

    # Home Assistant's own name can be an older or chosen one.
    if discovered and (name := advertised_local_name(discovered) or discovered.name):
        return {CONF_PRODUCT_TYPE: ibedflex.model_for(name, models), **data}
    return dict(data)


def _model_from_name_seed(
    rule: Callable[[str | None], str | None],
    models: Container[object],
    hass: HomeAssistant,
    data: Mapping[str, Any],
    discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Preselect the model the app opens for the bed's Bluetooth name."""
    from homeassistant.components import bluetooth

    from .bluetooth_transport import advertised_local_name

    if data.get(CONF_PRODUCT_TYPE) in models:
        return dict(data)
    info = discovered or bluetooth.async_last_service_info(hass, data[CONF_ADDRESS])
    model = info and (rule(info.name) or rule(advertised_local_name(info)))
    return {**data, CONF_PRODUCT_TYPE: model} if model else dict(data)


def _nowsleep_seed(
    bed_type: str,
    hass: HomeAssistant,
    data: Mapping[str, Any],
    discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Preselect the control box the advertisement shows."""
    from homeassistant.components import bluetooth

    from .bluetooth_transport import advertised_local_name
    from .detection import is_mac_like_name

    if data.get(CONF_PRODUCT_TYPE) in nowsleep.APPS[bed_type]:
        return dict(data)
    info = discovered or bluetooth.async_last_service_info(hass, data[CONF_ADDRESS])
    if info is None:
        return dict(data)
    # The apps read the advertised name first, as a renamed bed can have an old one cached.
    name = nowsleep.app_name(advertised_local_name(info), info.name)
    choice = nowsleep.CHOOSE[bed_type](
        # Home Assistant names a nameless bed after its address, which proves nothing.
        None if is_mac_like_name(name) else name, info.service_uuids or ()
    )
    return {**data, CONF_PRODUCT_TYPE: choice} if choice else dict(data)


def _smart_mattress_pro_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    from homeassistant.components import bluetooth

    from .codec.smart_mattress_pro import SERVICE

    name = data.get(CONF_BLE_DEVICE_NAME)
    address = data.get(CONF_ADDRESS)
    info = bluetooth.async_last_service_info(context.hass, address, connectable=True) if address else None
    if (
        not isinstance(address, str) or not isinstance(name, str) or not name.strip()
        or info is None or info.address.casefold() != address.casefold()
        or info.device.name != name or SERVICE not in {s.lower() for s in info.service_uuids}
    ):
        return {CONF_BLE_DEVICE_NAME: "smart_mattress_pro_receiver"}
    return {}


def _cnzxa_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .bluetooth_transport import advertised_local_name
    from .profiles.cnzxa import receiver

    address = data[CONF_ADDRESS]
    if not discovered or discovered.address.casefold() != address.casefold():
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    token = receiver(discovered.name, advertised_local_name(discovered)) if discovered else ""
    return {**data, CONF_BLE_DEVICE_NAME: token}


def _cnzxa_models(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.cnzxa import PROFILES, matches

    token = data.get(CONF_BLE_DEVICE_NAME)
    return {p.key: p.label for p in PROFILES.values() if not token or matches(p, token)}


def _intex_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .profiles.intex import identify

    address = data[CONF_ADDRESS]
    token = (
        identify(discovered)
        if discovered is not None and discovered.address.casefold() == address.casefold()
        else None
    )
    if token is None:
        latest = bluetooth.async_last_service_info(hass, address, connectable=True)
        token = identify(latest) if latest is not None else None
    return {**data, CONF_BLE_DEVICE_NAME: token or "", CONF_PRODUCT_TYPE: token}


def _intex_models(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.intex import PROFILES

    detected = data.get(CONF_BLE_DEVICE_NAME)
    return {
        token: f"{token} ({profile.screen.name.title()})"
        for token, profile in PROFILES.items() if not detected or detected == token
    }


def _king_care_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    address = data[CONF_ADDRESS]
    if discovered is None or discovered.address.casefold() != address.casefold():
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    model = (
        king_care.identify(discovered.name, discovered.manufacturer_data)
        if discovered is not None else None
    )
    return {**data, CONF_PRODUCT_TYPE: model} if model else dict(data)


def _sleepyq_lifts(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.sleepyq import LIFTS

    return {str(lift): label for lift, label in LIFTS.items()}


def _sleepyq_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    """Keep the Bluetooth name: it selects the protocol, zones and strengths."""
    from homeassistant.components import bluetooth

    address = data[CONF_ADDRESS]
    if discovered is None or discovered.address.casefold() != address.casefold():
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    name = discovered.name if discovered is not None else None
    return {**data, CONF_BLE_DEVICE_NAME: name} if name else dict(data)


def _sleepyq_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .codec.sleepyq import account
    from .profiles.sleepyq import CONF_ACCOUNT

    if not (number := data.get(CONF_ACCOUNT)):
        return {}
    try:
        account(number)
    except ValueError:
        return {CONF_ACCOUNT: "sleepyq_account"}
    return {}


def _sleepyq_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    lift = data.get(CONF_PRODUCT_TYPE)
    return {CONF_MOTOR_COUNT: 3 if lift == "split" else 2, CONF_DISABLE_ANGLE_SENSING: lift == "none"}


def _smart_air_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from .profiles.smart_air_bed import model

    if discovered is not None and discovered.address.casefold() == data[CONF_ADDRESS].casefold():
        if prefix := model(discovered.device.name):
            return {**data, CONF_PRODUCT_TYPE: prefix}
    return dict(data)


def _smart_air_models(_data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.smart_air_bed import MODELS

    return {prefix: prefix for prefix in MODELS}


def _smart_zone_models(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.smart_zone_bed import MODELS

    return {name: model.name for name, model in MODELS.items()}


def _tsi_rfp_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.tsi_rfp import receiver_confirmed

    if receiver_confirmed(data.get(CONF_ADDRESS), data.get(CONF_TSI_RFP_RECEIVER)):
        return {}
    return {CONF_TSI_RFP_RECEIVER: "tsi_rfp_confirmation_required"}


def _morpheus_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.morpheus import receiver_confirmed

    if receiver_confirmed(data.get(CONF_ADDRESS), data.get(CONF_MORPHEUS_RECEIVER)):
        return {}
    return {CONF_MORPHEUS_RECEIVER: "morpheus_confirmation_required"}


def _stareep_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None
) -> dict[str, Any]:
    model = stareep_app.model_from_name(discovered.name) if discovered is not None else None
    return {**data, CONF_PROTOCOL_VARIANT: model} if model else dict(data)


def _stareep_errors(data: Mapping[str, Any]) -> dict[str, str]:
    if stareep_app.receiver_confirmed(data.get(CONF_ADDRESS), data.get(CONF_STAREEP_RECEIVER)):
        return {}
    return {CONF_STAREEP_RECEIVER: "stareep_confirmation_required"}


def _stareep_selection(previous: Mapping[str, Any], answers: Mapping[str, Any]) -> dict[str, Any]:
    data = {**previous, **answers}
    if (
        data.get(CONF_PROTOCOL_VARIANT) == stareep_app.THERMAL_MODEL
        or data.get(CONF_STAREEP_APP_PROFILE) != stareep_106.VERSION_106
    ):
        data.pop(CONF_STAREEP_APP_PROFILE, None)
    return data


def _stareep_title(data: Mapping[str, Any]) -> str:
    version = (
        stareep_106.VERSION_106
        if data.get(CONF_STAREEP_APP_PROFILE) == stareep_106.VERSION_106
        else stareep_106.GLOBAL
    )
    app_name = stareep_106.APP_CHOICES[version]
    variant = data.get(CONF_PROTOCOL_VARIANT)
    if isinstance(variant, str) and (model := stareep_app.CHOICES.get(variant)) is not None:
        return f"{app_name}, {model}"
    return app_name


def _zinus_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.zinus import MODELS, receiver_confirmed

    errors = {}
    if data.get(CONF_PROTOCOL_VARIANT) not in MODELS:
        errors[CONF_PROTOCOL_VARIANT] = "zinus_model_required"
    if not receiver_confirmed(data.get(CONF_ADDRESS), data.get(CONF_ZINUS_RECEIVER)):
        errors[CONF_ZINUS_RECEIVER] = "zinus_confirmation_required"
    return errors


def _zinus_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.zinus import B800

    p2 = data.get(CONF_PROTOCOL_VARIANT) == B800
    return {CONF_MOTOR_COUNT: 4 if p2 else 2, CONF_HAS_LIGHT: not p2}


def _beyond_sleep_profile(bed_type: str) -> SetupProfile:
    def validate(data: Mapping[str, Any]) -> dict[str, str]:
        from .profiles.beyond_sleep import receiver_confirmed

        address = data.get(CONF_ADDRESS)
        if isinstance(address, str) and receiver_confirmed(data, address):
            return {}
        return {CONF_BEYOND_SLEEP_RECEIVER: "beyond_sleep_receiver"}

    return _asking(
        bed_type,
        questions=(Question(
            CONF_BEYOND_SLEEP_RECEIVER,
            lambda data: {data[CONF_ADDRESS]: "Yes, this is the device I selected in Beyond Sleep"},
        ),),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: bed_type == BED_TYPE_VIBRA_SONIC,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        validate=validate,
        imports=("profiles.beyond_sleep",),
    )


def _comfortbase_ore_settings(data: Mapping[str, Any]) -> Mapping[str, Any]:
    from .profiles.comfortbase_ore import MODELS

    key = data.get(CONF_PRODUCT_TYPE)
    model = MODELS.get(key) if isinstance(key, str) else None
    return {CONF_HAS_LIGHT: model.light} if model is not None else {}


def _jd_jingzao_layouts(_data: Mapping[str, Any]) -> Mapping[str, str]:
    from .profiles.keeson import JD_JINGZAO_LAYOUTS

    return JD_JINGZAO_LAYOUTS


def _jd_jingzao_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .bluetooth_freshness import has_fresh_advertisement_timestamp
    from .profiles.keeson import jd_jingzao_layout_for_name

    seeded = dict(data)
    address = data.get(CONF_ADDRESS)
    if not isinstance(address, str):
        return seeded
    if (
        discovered is None
        or discovered.address.casefold() != address.casefold()
        or not has_fresh_advertisement_timestamp(discovered)
    ):
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    name = seeded.get(CONF_BLE_DEVICE_NAME)
    if (
        discovered is not None
        and discovered.connectable
        and discovered.device.address.casefold() == address.casefold()
        and has_fresh_advertisement_timestamp(discovered)
    ):
        name = discovered.device.name
    if isinstance(name, str) and (layout := jd_jingzao_layout_for_name(name)) is not None:
        return {**seeded, CONF_BLE_DEVICE_NAME: name, CONF_PRODUCT_TYPE: layout}
    seeded.pop(CONF_BLE_DEVICE_NAME, None)
    return seeded


def _bryte_advertisement(
    hass: HomeAssistant, address: str, discovered: BluetoothServiceInfoBleak | None = None,
) -> BluetoothServiceInfoBleak | None:
    from homeassistant.components import bluetooth

    from .bluetooth_freshness import has_fresh_advertisement_timestamp

    def current(info: BluetoothServiceInfoBleak | None) -> bool:
        return bool(info and info.connectable and info.address.casefold() == address.casefold()
                    and has_fresh_advertisement_timestamp(info))

    if not current(discovered):
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    return discovered if current(discovered) else None


def _bryte_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    address = data.get(CONF_ADDRESS)
    seeded = dict(data)
    if not isinstance(address, str):
        return seeded
    if ((discovered := _bryte_advertisement(hass, address, discovered))
            and bryte.V4.service in (uuid.lower() for uuid in discovered.service_uuids or ())
            and (identity := bryte.advertised(discovered.service_data or {}))):
        seeded.update({CONF_PRODUCT_TYPE: identity.model, "bryte_serial": identity.serial})
    else:
        seeded.pop("bryte_serial", None)
    return seeded


def _bryte_sleep_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    """Refuse a mattress whose advertisement names another generation."""
    info = _bryte_advertisement(context.hass, data[CONF_ADDRESS])
    if info is None:
        return {}
    kind = bryte_sleep.advertised(info.service_data or {})
    other = bryte.V4.service in (uuid.lower() for uuid in info.service_uuids or ())
    if other or kind is not None and not bryte_sleep.supported(kind):
        return {"base": "bryte_sleep_session"}
    return {}


def _bryte_check(context: FlowContext, data: Mapping[str, Any]) -> dict[str, str]:
    from .const import DOMAIN
    from .pairing import iter_children

    serial = data.get("bryte_serial")
    if not serial or data.get(CONF_PRODUCT_TYPE) not in bryte.MODELS:
        return {"base": "bryte_receiver"}
    if any(
        serial in (config.get("bryte_serial") or "")
        for entry in context.hass.config_entries.async_entries(DOMAIN)
        if entry.entry_id != context.entry_id
        for config in (entry.data, *iter_children(entry.data))
    ):
        return {"base": "bryte_already_configured"}
    return {}


def _mattresspoint_seed(
    hass: HomeAssistant, data: Mapping[str, Any], discovered: BluetoothServiceInfoBleak | None,
) -> dict[str, Any]:
    from homeassistant.components import bluetooth

    from .bluetooth_freshness import has_fresh_advertisement_timestamp
    from .profiles.mattresspoint import advertised_box

    seeded = dict(data)
    address = data.get(CONF_ADDRESS)
    if not isinstance(address, str):
        return seeded
    if (
        discovered is None
        or discovered.address.casefold() != address.casefold()
        or not discovered.connectable
        or not has_fresh_advertisement_timestamp(discovered)
    ):
        discovered = bluetooth.async_last_service_info(hass, address, connectable=True)
    if (
        discovered is not None
        and discovered.address.casefold() == address.casefold()
        and discovered.connectable
        and has_fresh_advertisement_timestamp(discovered)
    ):
        if (box := advertised_box(discovered.manufacturer_data)) is not None:
            seeded[CONF_PROTOCOL_VARIANT] = box
    return seeded


def _jd_jingzao_errors(data: Mapping[str, Any]) -> dict[str, str]:
    errors = {}
    if not data.get(CONF_ADDRESS) or data.get(CONF_JD_JINGZAO_RECEIVER) != data[CONF_ADDRESS]:
        errors[CONF_JD_JINGZAO_RECEIVER] = "jd_jingzao_confirm_receiver"
    layout = data.get(CONF_PRODUCT_TYPE)
    if not isinstance(layout, str) or layout not in _jd_jingzao_layouts(data):
        errors[CONF_PRODUCT_TYPE] = "jd_jingzao_choose_layout"
    return errors


_AI_BED_V2_COMFORT: Final[FieldCondition] = {
    "field": CONF_PROTOCOL_VARIANT,
    "operator": ConditionOperator.IN,
    "value": list(V2_SHARED_MODELS),
}
_MPE_COMFORT: Final[FieldCondition] = {
    "field": CONF_PROTOCOL_VARIANT,
    "operator": ConditionOperator.IN,
    "value": list(MPE_COMFORT_MODELS),
}


def _adjustable_bed_layout_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    name = data.get(CONF_BLE_DEVICE_NAME)
    layout = adjustable_bed_app.layout_for_name(name, data.get(CONF_PRODUCT_TYPE))
    if data.get(CONF_PROTOCOL_VARIANT) == "adjustable_bed_okin":
        layout = "legacy"
    return {
        CONF_MOTOR_COUNT: 3 if layout == "legacy" else 2,
        CONF_HAS_MASSAGE: layout in ("legacy", "massage", "split"),
    }


def _sleep_spa_errors(data: Mapping[str, Any]) -> dict[str, str]:
    name = data.get(CONF_BLE_DEVICE_NAME, "")
    normalized = name.strip().upper() if isinstance(name, str) else ""
    if not sleep_spa.saved_receiver(normalized) and not normalized.startswith("SMARTBED"):
        return {CONF_BLE_DEVICE_NAME: "sleep_spa_saved_receiver"}
    if (
        data.get(CONF_PROTOCOL_VARIANT) == sleep_spa.HISTORICAL_VARIANT
        and not normalized.startswith(sleep_spa.HISTORICAL_PREFIXES)
    ):
        return {CONF_PROTOCOL_VARIANT: "sleep_spa_historical_receiver"}
    return {}


SETUP_PROFILES: Final[dict[str, SetupProfile]] = {
    **dict.fromkeys((BED_TYPE_REVERIE_REMOTE, BED_TYPE_SERTA_MOTION_SIGNATURE), SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
        },
    )),
    "bryte": SetupProfile(
        questions=(
            Question("bryte_license", default="",
                     validator=TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))),
            Question("bryte_registered", default=False),
            Question("bryte_developer", default=False),
            Question("bryte_environment", {"prod": "Production", "qa": "QA", "dev": "Development"}, "prod"),
        ),
        owns=dict.fromkeys(GENERIC_FIELDS, SET_BY_PROFILE),
        seed=_bryte_seed,
        check=_bryte_check,
    ),
    "bryte_sleep": SetupProfile(
        owns=dict.fromkeys(GENERIC_FIELDS, SET_BY_PROFILE), check=_bryte_sleep_check,
    ),
    "active_sleep": SetupProfile(
        questions=(Question("active_sleep_auth_id", default="",
            validator=TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))),),
        owns=dict.fromkeys(GENERIC_FIELDS - {CONF_DISABLE_ANGLE_SENSING}, SET_BY_PROFILE),
    ),
    "linak:iloom": SetupProfile(
        owns={CONF_PROTOCOL_VARIANT: "iloom", CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: ILOOM.refresh_ms},
        derive=lambda data: {
            CONF_IDLE_DISCONNECT_SECONDS: data.get(CONF_IDLE_DISCONNECT_SECONDS, ILOOM.idle_seconds),
        },
        title=lambda _data: "iloom bed control",
    ),
    "linak:tempur_relax": SetupProfile(
        owns={CONF_PROTOCOL_VARIANT: "tempur_relax",
              CONF_MOTOR_PULSE_COUNT: 10, CONF_MOTOR_PULSE_DELAY_MS: 100},
        title=lambda _data: "Tempur Relax Control",
    ),
    "linak:bed_control_6_2": SetupProfile(
        owns={CONF_PROTOCOL_VARIANT: "bed_control_6_2", CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(
            CONF_LINAK_SUPPORT_ENTRY, default="none", context_choices=_linak_support_choices, advanced=True,
        ),),
        check=_linak_support_check,
        title=lambda _data: "Bed Control 6.2",
    ),
    "linak:carpe_diem": SetupProfile(
        owns={CONF_PROTOCOL_VARIANT: "carpe_diem",
              CONF_MOTOR_PULSE_COUNT: 4, CONF_MOTOR_PULSE_DELAY_MS: 300},
        # Motor count and massage remain the generic user declarations.
        title=lambda _data: "Carpe Diem Beds",
    ),
    BED_TYPE_BETTERLIVING2: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, {"p1": "P1 control box", "p2": "P2 control box", "p3": "P3 control box"}),
            Question(CONF_PRODUCT_TYPE, {"2": "2 motors: back and feet", "3": "3 motors: back, feet and all sections"}),
        ),
        derive=lambda data: {CONF_MOTOR_COUNT: int(data[CONF_PRODUCT_TYPE]),
                             CONF_MOTOR_PULSE_DELAY_MS: 100 if data[CONF_PRODUCT_TYPE] == "2" else 200},
        title=lambda _data: "BetterLiving2",
    ),
    "myisense": SetupProfile(
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("myisense")),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True},
    ),
    BED_TYPE_EMMA_MOTION: SetupProfile(
        owns=_MATTRESS_ONLY, title=lambda _data: "Emma Motion mattress"
    ),
    BED_TYPE_SMATIC: SetupProfile(
        owns=_MATTRESS_ONLY, title=lambda _data: "S-Matic mattress"
    ),
    BED_TYPE_NEUMA: SetupProfile(
        questions=(Question(CONF_PRODUCT_TYPE, {"queen": "Queen", "king": "King"}),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1},
        title=lambda _data: "Neuma By Duroflex",
    ),
    BED_TYPE_TERALIFE: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1},
        title=lambda _data: "Teralife",
    ),
    BED_TYPE_TEC_MOON: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1},
        title=lambda _data: "TEC MOON / Shindo",
    ),
    "myisense_pump": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1},
    ),
    "ahb_mybed": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_DELAY_MS: 200},
        title=lambda _data: "AHB MyBed base",
    ),
    "ahb_mybed_pump": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1},
        title=lambda _data: "AHB MyBed mattress pump",
    ),
    BED_TYPE_ORTHO_WELL: SetupProfile(
        owns=_MATTRESS_ONLY, title=lambda _data: "Ortho-Well mattress",
    ),
    BED_TYPE_ORTHOWELL_SMART: SetupProfile(
        owns=_MATTRESS_ONLY,
        questions=(Question(CONF_PROTOCOL_VARIANT, orthowell.DIALECTS, REQUIRED),),
        seed=_orthowell_seed,
        check=_orthowell_check,
        title=lambda _data: "OrthoWell Smart mattress",
    ),
    "ormatek": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_PRODUCT_TYPE, {"new": "Techno Smart New", "lite": "Techno Smart Lite"}, "new"),
                   Question(CONF_PROTOCOL_VARIANT, {"okin15": "Bluetooth name starts with Okin", "okin24": "Bluetooth name starts with SmartBed"}, "okin15")),
        derive=lambda data: {CONF_HAS_MASSAGE: data.get(CONF_PRODUCT_TYPE, "new") == "new"},
        title=lambda _data: "OrmatekTechnoSmart",
    ),
    "solace:motion_flex": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_PROTOCOL_VARIANT: "motion_flex"},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        title=lambda _data: "Sealy MotionFlex",
    ),
    "solace:flexirest": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_PROTOCOL_VARIANT: "flexirest"},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        title=lambda _data: "Sealy FlexiRest",
    ),
    "solace:sophie": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_PROTOCOL_VARIANT: "sophie"},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        title=lambda _data: "Sophie",
    ),
    "solace:sleep_sophie": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_PROTOCOL_VARIANT: "sleep_sophie"},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        title=lambda _data: "Sleep Sophie",
    ),
    "dorsal": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _dorsal_routes, "cprn"),
            Question(CONF_PRODUCT_TYPE, default="", text=True,
                     when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN,
                           "value": ["restored", "roomi"]}),
        ),
        validate=_dorsal_errors, imports=("profiles.dorsal",),
    ),
    "berun": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 200},
        questions=(Question(CONF_PROTOCOL_VARIANT, {
            "v6": "Version 6: E6 / FFE5", "v7": "Version 7: ORE / 1000",
            "v8": "Version 8: Nordic (light unavailable)",
            "v9": "Version 9: Nordic",
        }, REQUIRED),),
        seed=_berun_seed, imports=("profiles.berun",),
    ),
    "nerum": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, {"p1": "P1: ORE / 1000", "p2": "P2: Okin / FFE5", "p3": "P3: Smartbed / Nordic"}, "p2"),
            Question(CONF_PRODUCT_TYPE, {"nerum": "Nerum: head and foot", "2": "2 motors with combined control", "3": "3 motors with head tilt", "4": "4 motors with head tilt and lumbar"}, "nerum"),
        ),
        seed=_nerum_seed,
        derive=lambda data: {CONF_MOTOR_COUNT: {"nerum": 2, "2": 2, "3": 3, "4": 4}.get(data.get(CONF_PRODUCT_TYPE, "nerum"), 2)},
        imports=("profiles.nerum",),
    ),
    "relax_motion": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PRODUCT_TYPE, default="", text=True), Question(CONF_PROTOCOL_VARIANT, _relax_motion_routes, "relax")),
        seed=_relax_motion_seed, normalize=_relax_motion_normalize, validate=_relax_motion_errors, derive=_relax_motion_settings, imports=("profiles.relax_motion",),
        title=lambda _data: "Relax Motion",
    ),
    "easyctrl": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE, CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto", CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PRODUCT_TYPE, _easyctrl_models, "", searchable=True),),
        seed=_easyctrl_seed,
        validate=lambda data: {} if str(data.get(CONF_PRODUCT_TYPE, "")) in _easyctrl_models(data) else {CONF_PRODUCT_TYPE: "easyctrl_model"},
        derive=_easyctrl_settings, imports=("profiles.easyctrl",),
    ),
    **{
        bed_type: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: SET_BY_PROFILE,
                CONF_HAS_MASSAGE: SET_BY_PROFILE,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: 100,
            },
            questions=(
                Question(
                    CONF_PROTOCOL_VARIANT,
                    relax_remote.choices(bed_type),
                    REQUIRED,
                    searchable=True,
                ),
            ),
            seed=partial(_relax_remote_seed, bed_type),
            derive=partial(_relax_remote_settings, bed_type),
        )
        for bed_type in relax_remote.MODELS
    },
    "cheerssleep": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE, CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto", CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PRODUCT_TYPE, _cheerssleep_models, "45", searchable=True),),
        seed=_cheerssleep_seed, validate=_cheerssleep_errors, derive=_cheerssleep_settings, imports=("beds.cheerssleep.catalog",),
    ),
    BED_TYPE_SEALY_SMART_LIFE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: sealy_smart_life.REFRESH_MS,
        },
        questions=(Question(CONF_BLE_DEVICE_NAME, text=True),),
        seed=_discovered_name_seed,
        validate=lambda data: (
            {} if sealy_smart_life.receiver_id(data.get(CONF_BLE_DEVICE_NAME)) is not None
            else {CONF_BLE_DEVICE_NAME: "sealy_smart_life_name"}
        ),
    ),
    BED_TYPE_ERGOMOTION_SYNC: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: sync_app.REPEAT_MS,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, _sync_choices, _sync_default),),
        seed=_sync_seed,
        normalize=_sync_normalize,
        validate=_sync_validate,
        derive=_sync_derive,
    ),
    BED_TYPE_AXIS: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, {
                key: f"{model.prefix} ({model.label})" for key, model in axis_app.MODELS.items()
            }),
            Question(CONF_BLE_DEVICE_NAME, default="", text=True),
        ),
        seed=_axis_seed,
        normalize=_axis_normalize,
        validate=_axis_validate,
        derive=_axis_derive,
    ),
    BED_TYPE_SLEEP_ASSIST_PRO: _SLEEP_ASSIST_PRO_SETUP,
    f"{BED_TYPE_SLEEP_ASSIST_PRO}:p3": replace(
        _SLEEP_ASSIST_PRO_SETUP,
        questions=(
            *_SLEEP_ASSIST_PRO_SETUP.questions,
            Question(sleep_assist_pro_app.CONF_RECORDING_SIDE, sleep_assist_pro_app.RECORDING_SIDES, "none"),
        ),
    ),
    BED_TYPE_WELLNESS_RETREAT: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: wellness_retreat.REFRESH_MS,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, wellness_retreat.LAYOUTS),
            Question(CONF_BLE_DEVICE_NAME, text=True),
        ),
        seed=_discovered_name_seed,
        validate=_wellness_retreat_validate,
        derive=lambda data: {CONF_MOTOR_COUNT: 3 if data.get(CONF_PRODUCT_TYPE) == "renew" else 2},
    ),
    BED_TYPE_SMART_LIFE_BASE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: smart_life_base.REFRESH_MS,
        },
        questions=(
            Question(CONF_BLE_DEVICE_NAME, default="", text=True),
            Question(
                sleep_assistant_app.CONF_SLEEP_ASSISTANT_SERIES,
                smart_life_base.SERIES.choices(),
                sleep_assistant_app.OTHER_SERIES,
            ),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_PRESETS, smart_life_base.PRESETS, [], multiple=True, when=_SLEEP_ASSISTANT_OTHER),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_CONTROLS, smart_life_base.CONTROLS, [], multiple=True, when=_SLEEP_ASSISTANT_OTHER),
            Question(CONF_HAS_LIGHT, default=False, when=_SLEEP_ASSISTANT_OTHER),
            Question(smart_life_base.CONF_SLEEP_LAYOUT, smart_life_base.SLEEP_LAYOUTS, "off"),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_PARAMETERS, default="", text=True, advanced=True),
        ),
        seed=_discovered_name_seed,
        validate=_smart_life_base_validate,
        derive=lambda data: {CONF_HAS_MASSAGE: bool(smart_life_base.selected(data).controls)},
    ),
    "sleep_assistant": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto"},
        questions=(
            Question(
                sleep_assistant_app.CONF_SLEEP_ASSISTANT_SERIES,
                sleep_assistant_app.SERIES.choices(),
                sleep_assistant_app.OTHER_SERIES,
            ),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_PRESETS, sleep_assistant_app.MODEL_KEYS, [], multiple=True, when=_SLEEP_ASSISTANT_OTHER),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_CONTROLS, sleep_assistant_app.MASSAGE_KEYS, [], multiple=True, when=_SLEEP_ASSISTANT_OTHER),
            Question(CONF_HAS_LIGHT, default=False, when=_SLEEP_ASSISTANT_OTHER),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_LIGHTING, {"none": "Standard", "sleep8": "Sleep8 RGB", "4193": "4193 RGB"}, "none", when=_SLEEP_ASSISTANT_OTHER),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_IDENTITY, default="", text=True, advanced=True),
            Question(sleep_assistant_app.CONF_SLEEP_ASSISTANT_PARAMETERS, default="", text=True, advanced=True),
        ),
        validate=_sleep_assistant_validate, derive=_sleep_assistant_derive,
    ),
    "onlysnore": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 150,
        },
        questions=(Question(CONF_PRODUCT_TYPE, _onlysnore_models, "unKnow", searchable=True),),
        seed=_onlysnore_seed,
    ),
    BED_TYPE_HEKA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: SET_BY_PROFILE,
            CONF_MOTOR_PULSE_COUNT: SET_BY_PROFILE,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, heka.CHOICES, REQUIRED),),
        seed=_heka_seed,
        derive=lambda data: {
            CONF_MOTOR_COUNT: len(heka.BASES.get(data.get(CONF_PROTOCOL_VARIANT), {})) or 2,
            CONF_HAS_MASSAGE: data.get(CONF_PROTOCOL_VARIANT) in ("l5", "l7"),
            CONF_DISABLE_ANGLE_SENSING: data.get(CONF_PROTOCOL_VARIANT) not in heka.BASES,
        },
    ),
    **{
        bed_type: SetupProfile(
            # Only the motor bed moves, so only it asks how long a tap moves it.
            owns={
                CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
                CONF_DISABLE_ANGLE_SENSING: SET_BY_PROFILE, CONF_MOTOR_PULSE_DELAY_MS: 100,
            },
            questions=(Question(CONF_PROTOCOL_VARIANT, zleep.CHOICES),),
            seed=partial(_zleep_seed, app),
            derive=lambda data: {
                CONF_HAS_MASSAGE: data.get(CONF_PROTOCOL_VARIANT) == "k1",
                CONF_DISABLE_ANGLE_SENSING: data.get(CONF_PROTOCOL_VARIANT) != "k1",
            },
            title=partial(_zleep_title, app),
        )
        for bed_type, app in zleep.APPS.items()
    },
    **{
        bed_type: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_COUNT: 1,
                CONF_MOTOR_PULSE_DELAY_MS: yzm_p1.ARROW_INTERVAL_MS,
            },
            questions=(
                Question(
                    CONF_PROTOCOL_VARIANT, yzm_p1.LDFY_LAYOUTS if profile.ldfy else yzm_p1.LAYOUTS,
                    profile.default_layout,
                ),
                *(
                    Question(key, yzm_p1.LIMIT_CHOICES, str(default), advanced=True)
                    for key, default in ((yzm_p1.HEAD_LIMIT, 20), (yzm_p1.FOOT_LIMIT, 18))
                    if profile.suffix_limits
                ),
            ),
        )
        for bed_type, profile in yzm_p1.APPS.items()
    },
    BED_TYPE_FITBED: SetupProfile(
        owns=_MATTRESS_ONLY,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, fitbed.TYPES, REQUIRED),
            Question(CONF_FITBED_EXTRAS, default=False),
        ),
        seed=_fitbed_seed,
    ),
    **{
        bed_type: SetupProfile(
            owns=_MATTRESS_ONLY,
            questions=(Question(CONF_PROTOCOL_VARIANT, glamour.choices(bed_type), REQUIRED),),
            seed=partial(_glamour_seed, app),
        )
        for bed_type, app in glamour.APPS.items()
    },
    BED_TYPE_SHUS: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_MOTOR_PULSE_COUNT: SET_BY_PROFILE,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
            CONF_PROTOCOL_VARIANT: "auto",
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, _shus_layouts),
            Question(CONF_SHUS_LIFT_LAYOUT, _shus_lifts, "none"),
            Question(
                CONF_DISABLE_ANGLE_SENSING, default=False, when=_SHUS_POSITION_LAYOUT,
                staged_when=_SHUS_POSITION_LAYOUT,
            ),
        ),
        normalize=_shus_normalize,
        derive=_shus_derive,
        imports=("profiles.shus",),
    ),
    "smart_sleep": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, SMART_SLEEP_CONTROLS, "p1"),
            Question(CONF_PRODUCT_TYPE, _smart_sleep_models, "0", searchable=True),
        ),
        normalize=_smart_sleep_normalize, seed=_smart_sleep_seed,
    ),
    "sealy_posturematic": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_COUNT: 10,
              CONF_MOTOR_PULSE_DELAY_MS: 300},
        questions=(Question(CONF_PRODUCT_TYPE, {
            "0": "Element", "1": "Ascent", "2": "Apex",
        }, "0"),),
        title=lambda _data: "Sealy Posturematic",
    ),
    "ar_connect": SetupProfile(
        seed=lambda _hass, data, info: {**data, **({CONF_PROTOCOL_VARIANT: "headboard"} if not data.get(CONF_PROTOCOL_VARIANT) and info is not None and "dosseret" in (info.name or "").lower() else {})},
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 400},
        questions=(Question(CONF_PROTOCOL_VARIANT, ar_connect_profiles.ROUTE_CHOICES, "native"),
                   Question(CONF_PRODUCT_TYPE, ar_connect_profiles.LAYOUT_CHOICES, "back_legs",
                            when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN, "value": ["native", "auto"]})),
        derive=lambda data: {CONF_MOTOR_COUNT: len(ar_connect_profiles.LAYOUTS.get(data.get(CONF_PRODUCT_TYPE, "back_legs"), ("back", "legs")))},
    ),
    "askona": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: False},
        questions=(Question(CONF_PROTOCOL_VARIANT, askona_profiles.MODEL_CHOICES, REQUIRED),),
        title=lambda _data: "Askona",
    ),
    "enso": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_COUNT: 10,
              CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PRODUCT_TYPE, {
            "2": "2 motors: back and feet", "3": "3 motors: back, feet and head",
            "4": "4 motors: back, feet, waist and lumbar",
        }, "2"),),
        derive=lambda data: {CONF_MOTOR_COUNT: int(data.get(CONF_PRODUCT_TYPE, "2"))},
        title=lambda _data: "Enso Remote",
    ),
    BED_TYPE_YAMADA: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_PROTOCOL_VARIANT, {"p1": "P1: E6 / ED", "p2": "P2: 05 / A5"}),),
        title=lambda _data: "アシステック / Yamada",
    ),
    BED_TYPE_LANGJUE: _langjue_setup_profile(langjue_app.COMFORT, "Comfort Smart Bed"),
    f"{BED_TYPE_LANGJUE}:{langjue_app.ALYA_VARIANT}": _langjue_setup_profile(
        langjue_app.ALYA, langjue_app.ALYA_LABEL,
    ),
    f"{BED_TYPE_LANGJUE}:{langjue_app.REST_ASSIST_VARIANT}": _langjue_setup_profile(
        langjue_app.REST_ASSIST, langjue_app.REST_ASSIST_LABEL,
    ),
    BED_TYPE_JALON_BED: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100,
              CONF_PROTOCOL_VARIANT: SET_BY_PROFILE},
        questions=(Question(CONF_PRODUCT_TYPE, {
            "20": "2 motors: back and feet", "30": "3 motors: headrest, back and feet",
            "31": "3 motors: waist, back and feet",
            "40": "4 motors: headrest, back, feet and waist",
        }, "40"),),
        derive=lambda data: {CONF_MOTOR_COUNT: {"20": 2, "30": 3, "31": 3, "40": 4}.get(
            data.get(CONF_PRODUCT_TYPE, "40"), 4)},
        title=lambda _data: "OkinComfortBed Ⅱ",
    ),
    **{
        key: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: profile.motor_count,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: ortho_app.REFRESH_MS,
                CONF_PROTOCOL_VARIANT: SET_BY_PROFILE,
            },
            derive=lambda _data: {CONF_HAS_LIGHT: True},
        )
        for key, profile in ortho_app.PROFILES.items()
    },
    **_BASE,
    BED_TYPE_ADJUSTABLE_BED: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, adjustable_bed_app.LAYOUT_CHOICES, "legacy"),
        ),
        derive=_adjustable_bed_layout_settings,
    ),
    "suta_king_koil": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 150},
    ),
    "truemotion": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 150},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        validate=_truemotion_errors, seed=_motion_bed_seed,
        imports=("profiles.truemotion",),
    ),
    "ai_bed": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 500},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, AI_BED_ROUTES, "305"),
            Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True),
            Question(CONF_HAS_MASSAGE, default=False, when=_AI_BED_V2_COMFORT),
            Question(CONF_HAS_LIGHT, default=False, when=_AI_BED_V2_COMFORT),
        ),
        derive=lambda data: (
            {} if data.get(CONF_PROTOCOL_VARIANT) in V2_SHARED_MODELS
            else {CONF_HAS_MASSAGE: False, CONF_HAS_LIGHT: False}
        ),
    ),
    BED_TYPE_JD_JINGZAO: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(
                CONF_JD_JINGZAO_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, I confirmed this receiver in the app"},
            ),
            Question(
                CONF_PRODUCT_TYPE, _jd_jingzao_layouts,
                when={"field": CONF_BLE_DEVICE_NAME, "operator": ConditionOperator.NOT_EXISTS},
            ),
        ),
        validate=_jd_jingzao_errors,
        seed=_jd_jingzao_seed,
        imports=("profiles.keeson",),
    ),
    BED_TYPE_MPE_V2: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_MPE_V2), lambda _data: REQUIRED),
            Question(CONF_HAS_MASSAGE, default=False, when=_MPE_COMFORT),
            Question(CONF_HAS_LIGHT, default=False, when=_MPE_COMFORT),
        ),
        derive=lambda data: (
            {} if data.get(CONF_PROTOCOL_VARIANT) in MPE_COMFORT_MODELS
            else {CONF_HAS_MASSAGE: False, CONF_HAS_LIGHT: False}
        ),
    ),
    "suta": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: SET_BY_PROFILE, CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE},
        questions=(Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True),),
        derive=_suta_derive,
        validate=_suta_errors, seed=_motion_bed_seed,
        imports=("profiles.suta",),
    ),
    "agingplace": _asking(
        "agingplace",
        owns={CONF_MOTOR_COUNT: 3, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 5, CONF_MOTOR_PULSE_DELAY_MS: 200, CONF_PROTOCOL_VARIANT: "auto"},
        questions=(
            Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_BLE_DEVICE_NAME, ""), text=True),
            Question(CONF_AGINGPLACE_BED_MODE, {"auto": "Automatic (recommended)", "0": "Single sensor", "1": "Two sensors", "2": "Single display"}, "auto", advanced=True),
            Question(CONF_AGINGPLACE_BED_SIDE, {0: "Left", 1: "Right", 2: "Selectable side"}, 0),
            Question(CONF_AGINGPLACE_SELECTED_SIDE, {0: "Left", 1: "Right"}, 0,
                     # The form submits the choice as text before it is coerced.
                     when={"field": CONF_AGINGPLACE_BED_SIDE, "operator": ConditionOperator.IN, "value": [2, "2"]}),
        ),
        seed=_motion_bed_seed,
        title=lambda _data: "Aging in Place / Dawn House",
    ),
    "ergo_wellness": _asking(
        "ergo_wellness",
        owns={
            CONF_MOTOR_COUNT: 4,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: ergo_wellness_app.TAP_MS // ergo_wellness_app.HOLD_MS,
            CONF_MOTOR_PULSE_DELAY_MS: ergo_wellness_app.HOLD_MS,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
        },
        questions=(
            Question(CONF_ERGO_WELLNESS_BED_ID, text=True),
            Question(CONF_ERGO_WELLNESS_TIMED_MODES, default=False),
            Question(CONF_ERGO_WELLNESS_DUAL_READINGS, default=False),
        ),
        check=_ergo_wellness_check,
        title=lambda _data: "Ergo Wellness",
    ),
    BED_TYPE_CUSTOMATIC_DEMO: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 4,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
        },
    ),
    BED_TYPE_RIZE_REMEDY_II: SetupProfile(
        owns={CONF_MOTOR_COUNT: 3, CONF_MOTOR_PULSE_DELAY_MS: 100,
              CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_PROTOCOL_VARIANT: VARIANT_AUTO},
    ),
    **_DECLARED,
    BED_TYPE_SYMPHONY: _asking(
        BED_TYPE_SYMPHONY,
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_PRODUCT_TYPE, _symphony_products, searchable=True), Question(CONF_PROTOCOL_VARIANT, _symphony_selectors), Question(CONF_SYMPHONY_SIDE, {"left": "Left", "right": "Right"}, "left")),
        derive=_symphony_settings, validate=_symphony_errors, seed=_symphony_seed,
        title=lambda _data: "Symphony Sleep Sense",
    ),
    BED_TYPE_JALON: _asking(
        BED_TYPE_JALON,
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300,
              CONF_PROTOCOL_VARIANT: SET_BY_PROFILE},
        questions=(Question(CONF_PRODUCT_TYPE, JALON_LAYOUTS, "0"),),
        derive=lambda data: {CONF_MOTOR_COUNT: {"0": 2, "10": 3, "11": 3, "2": 4}[data[CONF_PRODUCT_TYPE]]},
        seed=lambda _hass, data, discovered: {**data, **({CONF_BLE_DEVICE_NAME: discovered.device.name or discovered.name} if discovered else {})},
    ),
    # The handset table, chosen in the app, sets the layout and massage.
    BED_TYPE_FURNIMOVE: _asking(
        BED_TYPE_FURNIMOVE,
        owns={**_BASE[BED_TYPE_FURNIMOVE].owns, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_FURNIMOVE_REMOTE, _furnimove_handsets),),
        validate=_furnimove_errors,
        derive=_furnimove_table,
    ),
    # The remote code picks the buttons and presets; the motor count sizes them.
    # The Okin row's form is drawn for FurniMove, whose handset table sets
    # massage and angle sensing, so the remote route asks them here.
    BED_TYPE_OKIN_UUID: _asking(
        BED_TYPE_OKIN_UUID,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_OKIN_UUID), "auto"),
            Question(CONF_MOTOR_COUNT, _motor_counts(BED_TYPE_OKIN_UUID), 2),
            Question(CONF_HAS_MASSAGE, default=False),
            *_angle_sensing(BED_TYPE_OKIN_UUID),
        ),
    ),
    f"{BED_TYPE_KEESON}:{KEESON_VARIANT_COMFORTFURNITURE}": _asking(
        f"{BED_TYPE_KEESON}:{KEESON_VARIANT_COMFORTFURNITURE}",
        owns={CONF_MOTOR_COUNT: 4, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
    ),
    f"{BED_TYPE_KEESON}:{KEESON_VARIANT_CHEERS_REMOTE}": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
    ),
    f"{BED_TYPE_KEESON}:{KEESON_VARIANT_PURPLE_PREMIUM}": _asking(
        f"{BED_TYPE_KEESON}:{KEESON_VARIANT_PURPLE_PREMIUM}",
        owns={CONF_MOTOR_COUNT: 2, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_HAS_MASSAGE, default=False),),
    ),
    f"{BED_TYPE_KEESON}:{KEESON_VARIANT_PURPLE_PREMIUM_PLUS}": SetupProfile(
        owns={CONF_MOTOR_COUNT: 4, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True},
    ),
    # Member's Mark's MMKDT remote: back, legs and head tilt, and its massage keys.
    f"{BED_TYPE_KEESON}:{KEESON_VARIANT_MMKDT}": SetupProfile(
        owns={CONF_MOTOR_COUNT: 3, CONF_HAS_MASSAGE: True},
    ),
    **{
        f"{BED_TYPE_KEESON}:{variant}": SetupProfile(owns={CONF_MOTOR_COUNT: 4})
        for variant in ERGOMOTION_SYNC_CHOICES
    },
    f"{BED_TYPE_KEESON}:{KEESON_VARIANT_SIALIY}": _asking(
        f"{BED_TYPE_KEESON}:{KEESON_VARIANT_SIALIY}",
        owns={CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_MOTOR_COUNT, _APP_SCREENS, 2),),
    ),
    # The app's screen sets the motor count.
    **{
        f"{BED_TYPE_KEESON}:{variant}": _asking(
            f"{BED_TYPE_KEESON}:{variant}",
            questions=(Question(CONF_MOTOR_COUNT, _APP_SCREENS, 2),),
        )
        for variant in _SCREEN_VARIANTS
    },
    # The one older Keeson remote route with position reports. The family step
    # resets angle sensing to each route's default, so this route asks it.
    f"{BED_TYPE_KEESON}:{KEESON_VARIANT_ERGOMOTION}": _asking(
        f"{BED_TYPE_KEESON}:{KEESON_VARIANT_ERGOMOTION}",
        questions=_angle_sensing(BED_TYPE_KEESON, KEESON_VARIANT_ERGOMOTION),
    ),
    BED_TYPE_LP_COMFORT: _asking(
        BED_TYPE_LP_COMFORT,
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 4,
            CONF_MOTOR_PULSE_DELAY_MS: 250,
        },
    ),
    BED_TYPE_LEGGETT_GEN2: SetupProfile(
        questions=(Question(CONF_LEGGETT_GEN2_SPLIT_HEAD, default=False),),
        seed=_leggett_gen2_seed,
    ),
    # The legacy app's model code, protocol mode and confirmed characteristics.
    BED_TYPE_LEGGETT_LP_LEGACY: _asking(
        BED_TYPE_LEGGETT_LP_LEGACY,
        questions=(
            Question(CONF_LP_LEGACY_MODEL, _lp_legacy_codes),
            Question(CONF_LP_LEGACY_MODE, _LP_LEGACY_MODES),
            Question(CONF_LP_LEGACY_WRITE_UUID, text=True),
            Question(CONF_LP_LEGACY_READ_UUID, default="", text=True),
        ),
        normalize=_lp_legacy_normalize,
        validate=_lp_legacy_errors,
    ),
    # LP Control on its Richmat receiver asks the motors, massage and light, as
    # the app's own setup does.
    f"{BED_TYPE_LEGGETT_WILINKE}:{lp_control.VARIANT}": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(
            Question(CONF_PRODUCT_TYPE, {"auto": "Automatic", **lp_control.MOTOR_CHOICES}, "auto"),
            Question(CONF_HAS_MASSAGE, default=True),
            Question(CONF_HAS_LIGHT, default=True),
        ),
        derive=lambda data: {
            CONF_MOTOR_COUNT: len(lp_control.motors(str(data.get(CONF_PRODUCT_TYPE, ""))))
        },
        title=lambda _data: lp_control.LABEL,
    ),
    # The Vibradorm question's legacy setup asks the settings its old row showed:
    # a form drawn for a detected V-MAT Basic or app setup sets them itself.
    BED_TYPE_VIBRADORM: _asking(
        BED_TYPE_VIBRADORM,
        questions=(
            Question(CONF_MOTOR_COUNT, _motor_counts(BED_TYPE_VIBRADORM), 2),
            Question(CONF_HAS_MASSAGE, default=False),
            *_angle_sensing(BED_TYPE_VIBRADORM),
        ),
    ),
    # The Vibradorm family step picks the app; each app asks its own controls.
    f"{BED_TYPE_VIBRADORM_APP}@werkmeister": _asking(
        BED_TYPE_VIBRADORM_APP,
        questions=(
            Question(CONF_VIBRADORM_CONTROL_TYPE, VIBRADORM_WERKMEISTER_CONTROLS, "5"),
        ),
        normalize=_vibradorm_normalize,
        validate=_vibradorm_errors,
        derive=_vibradorm_profile,
        title=_vibradorm_title,
    ),
    f"{BED_TYPE_VIBRADORM_APP}@vmat": _asking(
        BED_TYPE_VIBRADORM_APP,
        questions=(Question(CONF_VIBRADORM_VMAT_REMOTE, _vmat_remotes),),
        normalize=_vibradorm_normalize,
        validate=_vibradorm_errors,
        derive=_vibradorm_profile,
        title=_vibradorm_title,
    ),
    f"{BED_TYPE_VIBRADORM_APP}@froli": _asking(
        BED_TYPE_VIBRADORM_APP,
        questions=(Question(CONF_VIBRADORM_VMAT_REMOTE, _vmat_remotes),),
        normalize=_vibradorm_normalize,
        validate=_vibradorm_errors,
        derive=_vibradorm_profile,
        title=_vibradorm_title,
    ),
    f"{BED_TYPE_VIBRADORM_APP}@riposa": _asking(
        BED_TYPE_VIBRADORM_APP,
        questions=(Question(CONF_VIBRADORM_VMAT_REMOTE, _vmat_remotes),),
        normalize=_vibradorm_normalize,
        validate=_vibradorm_errors,
        derive=_vibradorm_profile,
        title=_vibradorm_title,
    ),
    # Caresse Diamant asks the retained settings only for a restored setup.
    f"{BED_TYPE_VIBRADORM_APP}@caresse": _asking(
        BED_TYPE_VIBRADORM_APP,
        owns={
            key: value
            for key, value in _BASE[BED_TYPE_VIBRADORM_APP].owns.items()
            if key != CONF_HAS_MASSAGE
        },
        questions=(
            Question(CONF_VIBRADORM_RESTORED, default=False),
            Question(
                CONF_VIBRADORM_CONTROL_TYPE, VIBRADORM_RESTORED_CONTROLS, "2", when=_RESTORED
            ),
            *(
                Question(key, default=False, when=_RESTORED)
                for key in (
                    CONF_VIBRADORM_FLOOR_LIGHT,
                    CONF_VIBRADORM_RGB,
                    CONF_HAS_MASSAGE,
                    CONF_VIBRADORM_LIGHT_EXTENSION,
                )
            ),
            Question(
                CONF_VIBRADORM_FLOOR_DEFAULT,
                default=lambda data: 6 if data.get(CONF_VIBRADORM_LIGHT_EXTENSION) else 8,
                when=_RESTORED,
                # A fresh Caresse stores 6 itself; that is not a retained preference.
                staged_when=_RESTORED,
                validator=vol.All(int, vol.Range(min=1, max=8)),
            ),
        ),
        normalize=_vibradorm_normalize,
        validate=_vibradorm_errors,
        derive=_vibradorm_profile,
        title=_vibradorm_title,
    ),
    # The CBI and XT-Box products also ask the floor light level and timer.
    BED_TYPE_VMATBASIC: _asking(
        BED_TYPE_VMATBASIC,
        questions=(
            Question(CONF_VMATBASIC_PROFILE, VMATBASIC_PROFILES),
            Question(
                CONF_VMATBASIC_FLOOR_LEVEL,
                default=OPTIONAL,
                when=_FLOOR_PRODUCTS,
                validator=_WholeNumber(255),
            ),
            Question(
                CONF_VMATBASIC_FLOOR_MINUTES,
                default=0,
                when=_FLOOR_PRODUCTS,
                validator=_WholeNumber(1439),
            ),
        ),
        normalize=_vmatbasic_normalize,
        validate=_vmatbasic_errors,
        title=_vibradorm_title,
    ),
    # The app is the variant, chosen from the bed-type list. Its layout owns
    # every control and the app its own refresh; none reports positions.
    BED_TYPE_RICHMAT_CLASSIC_APPS: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, _classic_layouts, _classic_layout_default, searchable=True),
            # Base Remote shows some layouts under Left and Right tabs, also on
            # a bed whose two tabs move the same base.
            Question(
                CONF_BASEREMOTE_SINGLE_BASE,
                default=False,
                when=[
                    {"field": CONF_PROTOCOL_VARIANT, "value": "baseremote"},
                    {
                        "field": CONF_PRODUCT_TYPE,
                        "operator": ConditionOperator.IN,
                        "value": sorted(BASEREMOTE_SIDE_LAYOUTS),
                    },
                ],
            ),
            Question(
                CONF_RICHMAT_CLASSIC_THIRD_SERVICE,
                default=False,
                advanced=True,
                # Genesis Control always goes by the order of the bed's services.
                when={
                    "field": CONF_PROTOCOL_VARIANT,
                    "operator": ConditionOperator.NOT_EQ,
                    "value": "genesis",
                },
            ),
            Question(
                CONF_BLE_DEVICE_NAME,
                default=OPTIONAL,
                text=True,
                advanced=True,
                when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN, "value": ["dreamlab2", "tss_remote", "homezone", "innova2", *richmat_page_apps.APPS]},
            ),
        ),
        normalize=_classic_normalize,
        validate=_classic_errors,
        title=_classic_title,
        seed=_classic_seed,
    ),
    f"{BED_TYPE_RICHMAT_CLASSIC_APPS}:{svenson.APP}": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: svenson.DEFAULT_TICK_MS,
        },
        questions=(Question(CONF_PRODUCT_TYPE, _svenson_layout_choices, searchable=True),),
        validate=lambda data: (
            {} if data.get(CONF_PRODUCT_TYPE) in svenson.LAYOUTS
            else {CONF_PRODUCT_TYPE: "richmat_classic_layout"}
        ),
        title=_classic_title,
        seed=_svenson_seed,
    ),
    f"{BED_TYPE_RICHMAT_CLASSIC_APPS}:{richmat_blbm.APP}": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: richmat_blbm.TICK_MS,
        },
        questions=(Question(
            CONF_PRODUCT_TYPE, {key: layout.label for key, layout in richmat_blbm.LAYOUTS.items()},
        ),),
        validate=lambda data: (
            {} if data.get(CONF_PRODUCT_TYPE) in richmat_blbm.LAYOUTS
            else {CONF_PRODUCT_TYPE: "richmat_classic_layout"}
        ),
        title=_blbm_title,
    ),
    # The early apps read the layout from the Bluetooth name, or ask for it.
    **{
        f"{BED_TYPE_RICHMAT_CLASSIC_APPS}:{app}": SetupProfile(
            owns={
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: richmat_early.TICK_MS,
            },
            questions=(
                Question(
                    CONF_PRODUCT_TYPE, _early_layout_choices, _early_layout_default, searchable=True
                ),
            ),
            validate=_early_errors,
            title=_classic_title,
            seed=_svenson_seed,
        )
        for app in richmat_early.APPS
    },
    # The Jensen / Svane family step picks the app and bed, and the form before
    # it was drawn for Svane, which sets these itself. The JMC400 box asks for
    # its PIN (empty uses the default PIN) and the generic settings its old row
    # showed: its motors, whether massage motors are fitted, and whether to read
    # its position reports.
    BED_TYPE_JENSEN: _asking(
        BED_TYPE_JENSEN,
        questions=(
            Question(CONF_JENSEN_PIN, default="", text=True),
            Question(CONF_MOTOR_COUNT, _motor_counts(BED_TYPE_JENSEN), 2),
            Question(CONF_HAS_MASSAGE, default=False),
            Question(CONF_DISABLE_ANGLE_SENSING, default=False),
        ),
    ),
    # The Jensen app's LinOn profile has no massage and no position reports;
    # its motor count was the one generic setting its row needed.
    f"{BED_TYPE_SVANE}:{SVANE_VARIANT_JENSEN_LINON}": _asking(
        f"{BED_TYPE_SVANE}:{SVANE_VARIANT_JENSEN_LINON}",
        questions=(
            Question(CONF_MOTOR_COUNT, _motor_counts(BED_TYPE_SVANE), 2),
        ),
    ),
    # The Malouf family step picks the app. Its model sets the controls, and the
    # role and transport belong to the one physical receiver; neither the model
    # nor a retail name identifies the hardware, so the model has no default.
    **{
        f"{BED_TYPE_MALOUF_APP}@{app}": _asking(
            BED_TYPE_MALOUF_APP,
            owns=_MALOUF_APP_OWNS,
            title=_malouf_title,
            questions=(
                Question(CONF_MALOUF_APP_MODEL, _malouf_models),
                *_MALOUF_RECEIVER_QUESTIONS,
            ),
            normalize=_malouf_app_normalize,
            validate=_malouf_app_errors,
        )
        for app in MALOUF_APP_PROFILES
        if app != APP_PROFILE_DR_OZ
    },
    f"{BED_TYPE_MALOUF_APP}@{APP_PROFILE_DR_OZ}": _asking(
        BED_TYPE_MALOUF_APP,
        owns=_MALOUF_APP_OWNS,
        title=_malouf_title,
        questions=(
            Question(CONF_MALOUF_APP_MODEL, _malouf_models),
            Question(
                CONF_DR_OZ_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, Dr Oz Base controls this receiver"},
            ),
        ),
        validate=_dr_oz_errors,
    ),
    # An entry Configure switches in from another bed type answers the app
    # here too, with every app's models; the pair is checked on save.
    BED_TYPE_MALOUF_APP: _asking(
        BED_TYPE_MALOUF_APP,
        owns=_MALOUF_APP_OWNS,
        questions=(
            Question(
                CONF_MALOUF_APP_PROFILE,
                {key: label for key, label in MALOUF_APP_PROFILES.items() if key != APP_PROFILE_DR_OZ},
            ),
            Question(CONF_MALOUF_APP_MODEL, _every_malouf_model),
            *_MALOUF_RECEIVER_QUESTIONS,
        ),
        validate=_malouf_switch_in_errors,
        title=_malouf_title,
    ),
    # A receiver route's controls come from the physical remote, which neither
    # the protocol nor a retail name identifies.
    **{
        bed_type: _asking(
            bed_type,
            questions=(
                Question(CONF_MOTOR_COUNT, _motor_counts(bed_type), 2),
                Question(CONF_MALOUF_LAYOUT, MALOUF_LAYOUTS, MALOUF_LAYOUT_AUTO),
                Question(
                    CONF_MALOUF_MEMORY_SLOTS, MALOUF_MEMORY_SLOT_OPTIONS, MALOUF_MEMORY_SLOTS_AUTO
                ),
            ),
        )
        for bed_type in (BED_TYPE_MALOUF_NEW_OKIN, BED_TYPE_MALOUF_LEGACY_OKIN)
    },
    # SimplicityFrame sizes its motor controls from the count. The LOGICDATA
    # row's form is drawn for the apps, whose layout sets it.
    BED_TYPE_LOGICDATA: _asking(
        BED_TYPE_LOGICDATA,
        questions=(Question(CONF_MOTOR_COUNT, _motor_counts(BED_TYPE_LOGICDATA), 2),),
    ),
    # The Sleepy's family step picks the app or receiver. The app's control box
    # selector sets its routes; it belongs to one physical bed.
    BED_TYPE_SLEEPYS_ELITE_APP: _asking(
        BED_TYPE_SLEEPYS_ELITE_APP,
        questions=(Question(CONF_SLEEPYS_ELITE_SELECTOR, _SLEEPYS_SELECTORS),),
        seed=_sleepys_seed,
        derive=_sleepys_app_features,
        imports=("beds.sleepys.app",),
        title=_sleepys_title,
    ),
    # The BOX15 and BOX24 receivers size their motor controls from the count.
    **{
        bed_type: _asking(
            bed_type, questions=(Question(CONF_MOTOR_COUNT, _motor_counts(bed_type), 2),)
        )
        for bed_type in (BED_TYPE_SLEEPYS_BOX15, BED_TYPE_SLEEPYS_BOX24)
    },
    # BOX25 shows massage only when asked; Auto picks the packet dialect from the
    # receiver's Device Information. The Sleepy's row's form is drawn for the
    # app, which sets the motors and angle sensing, so BOX25 asks them too.
    BED_TYPE_SLEEPYS_BOX25: _asking(
        BED_TYPE_SLEEPYS_BOX25,
        questions=(
            Question(CONF_MOTOR_COUNT, _motor_counts(BED_TYPE_SLEEPYS_BOX25), 2),
            Question(CONF_HAS_MASSAGE, default=False),
            *_angle_sensing(BED_TYPE_SLEEPYS_BOX25),
            Question(
                CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_SLEEPYS_BOX25), "auto", advanced=True
            ),
        ),
    ),
    # The Reverie question confirms the receiver; the model the app shows sets
    # the controls of either one. Nothing detects the model, so the app's own
    # list and its explicit Other fallback are offered, never an automatic one.
    # Both receivers report positions; the family step resets angle sensing to
    # the confirmed receiver's default, so each asks it.
    **{
        bed_type: _asking(
            bed_type,
            questions=(
                Question(CONF_PROTOCOL_VARIANT, _reverie_models, "Other"),
                *_angle_sensing(bed_type),
            ),
        )
        for bed_type in (BED_TYPE_REVERIE, BED_TYPE_REVERIE_NIGHTSTAND)
    },
    BED_TYPE_SKYE_NIGHTSTAND: _asking(
        BED_TYPE_SKYE_NIGHTSTAND,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, skye_nightstand.CHOICES, skye_nightstand.DEFAULT),
            *_angle_sensing(BED_TYPE_SKYE_NIGHTSTAND),
        ),
    ),
    # Purple's app picks the module from the connected service, and its profile asks the base.
    BED_TYPE_PURPLE_POWERBASE: _asking(
        BED_TYPE_PURPLE_POWERBASE,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, purple_powerbase.BASE_CHOICES, purple_powerbase.DEFAULT_BASE),
            *_angle_sensing(BED_TYPE_PURPLE_POWERBASE),
        ),
    ),
    # The Richmat question picks RMControl or the remote controls. RMControl
    # names the exact product and the side the app commands; the remote code
    # picks a remote's buttons. Configure asks the same, so an entry can opt in
    # to RMControl or leave it. The packet dialect belongs to each receiver, as
    # every answer here does in a two-address pair.
    BED_TYPE_RICHMAT: _asking(
        BED_TYPE_RICHMAT,
        questions=(
            Question(CONF_RMCONTROL_PRODUCT, _rmcontrol_products, _rmcontrol_default),
            Question(CONF_RMCONTROL_SIDE, _RMCONTROL_SIDES, "left", when=_RMCONTROL_SIDE_CONDITIONS),
            Question(CONF_RICHMAT_REMOTE, _richmat_remotes, RICHMAT_REMOTE_AUTO, when=_NO_RMCONTROL),
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_RICHMAT), "auto", advanced=True),
        ),
        validate=_richmat_errors,
        seed=_rmcontrol_seed,
        imports=("beds.rmcontrol.products_2141",),
    ),
    BED_TYPE_BEST_MATTRESS_POWER: _asking(
        BED_TYPE_BEST_MATTRESS_POWER,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_BEST_MATTRESS_POWER), lambda _data: REQUIRED),
        ),
    ),
    # Each Richmat MH app's model sets its controls. Auto applies the app's name
    # rule to the raw Bluetooth name setup stores.
    **{
        bed_type: _asking(
            bed_type,
            questions=(Question(
                CONF_PROTOCOL_VARIANT,
                _routes(bed_type),
                (lambda _data: REQUIRED)
                if bed_type == BED_TYPE_POSH_LAVISH else "auto",
            ),),
            validate=_richmat_mh_errors,
            imports=("beds.richmat_mh.controller",),
        )
        for bed_type in RICHMAT_MH_BED_TYPES if bed_type != BED_TYPE_RICHMAT_THOMAS
    },
    BED_TYPE_RICHMAT_THOMAS: _asking(
        BED_TYPE_RICHMAT_THOMAS,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_RICHMAT_THOMAS),
                     _thomas_model_default, searchable=True),
            Question(thomas_app.MOTOR_GROUP, thomas_app.MOTOR_GROUPS, "single",
                     when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN,
                           "value": ["model_2i", "model_3i", "model_4i"]}),
        ),
        validate=_richmat_mh_errors,
        imports=("beds.richmat_mh.controller",),
    ),
    # A Fuzion entry controls one side; a standalone BAM/MCR entry exposes both,
    # so only Fuzion asks. Auto keeps the left side, as before. Both transports
    # report positions, and each asks angle sensing as Reverie does.
    BED_TYPE_SLEEP_NUMBER: _asking(
        BED_TYPE_SLEEP_NUMBER,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_SLEEP_NUMBER), "auto"),
            *_angle_sensing(BED_TYPE_SLEEP_NUMBER),
        ),
    ),
    BED_TYPE_SLEEP_NUMBER_MCR: _asking(
        BED_TYPE_SLEEP_NUMBER_MCR, questions=_angle_sensing(BED_TYPE_SLEEP_NUMBER_MCR)
    ),
    # The Limoss Remote app's bed or chair, its local light and massage choices
    # and reversals. The connected device supplies the key layout. The app's
    # artwork theme changes no control, so it is not asked; a saved one stays.
    BED_TYPE_LIMOSS_REMOTE: _asking(
        BED_TYPE_LIMOSS_REMOTE,
        owns={
            **{
                key: value
                for key, value in _BASE[BED_TYPE_LIMOSS_REMOTE].owns.items()
                if key != CONF_HAS_MASSAGE
            },
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, PRODUCT_TYPES),
            Question(CONF_HAS_LIGHT, default=HAS_LIGHT_DEFAULTS[BED_TYPE_LIMOSS_REMOTE]),
            Question(CONF_HAS_MASSAGE, default=False),
            *(Question(key, default=False) for key in CONF_REVERSE_MOTORS),
        ),
        validate=_limoss_remote_errors,
        derive=lambda _data: {CONF_MOTOR_PULSE_USER_SET: False},
        imports=("beds.limoss.remote",),
    ),
    BED_TYPE_RESTONIC: _asking(
        BED_TYPE_RESTONIC,
        questions=(Question(CONF_PRODUCT_TYPE, RESTONIC_LAYOUTS), Question(CONF_PROTOCOL_VARIANT, RESTONIC_BRANCHES)),
        derive=_restonic_settings,
    ),
    "konfurt": _asking("konfurt", questions=(Question(CONF_PROTOCOL_VARIANT, _routes("konfurt")),),
                        derive=_konfurt_settings),
    "softide": _asking(
        "softide", questions=(Question(CONF_PROTOCOL_VARIANT, softide_app.MODELS, "other"),
                              Question(CONF_PRODUCT_TYPE, softide_app.ROUTES, "primary"),
                              Question(softide_app.CONF_SENSORS, softide_app.SENSORS, "single"),
                              _EXACT_NAME, Question(softide_app.CONF_PREPARE, default=False, advanced=True)),
        derive=_softide_settings, validate=_softide_validate,
    ),
    "ergoguest": _asking(
        "ergoguest",
        questions=(Question(CONF_PRODUCT_TYPE, ergoguest_app.SENSORS, "remote_only"),),
    ),
    "ergosportive": _asking(
        "ergosportive",
        questions=(Question(CONF_PRODUCT_TYPE, ergosportive_app.SENSORS, "remote_only"),
                   Question(ergosportive_app.CONF_CONTROLS, ergosportive_app.CONTROLS,
                            list(ergosportive_app.DEFAULT_CONTROLS), multiple=True)),
        derive=_ergosportive_settings, validate=_ergosportive_validate,
    ),
    "kingkoil": _asking(
        "kingkoil",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("kingkoil")),),
        derive=_kingkoil_settings,
    ),
    BED_TYPE_DUNLOPILLO: _asking(BED_TYPE_DUNLOPILLO, questions=(Question(CONF_PROTOCOL_VARIANT, _dunlopillo_choices, "b2"),), derive=_dunlopillo_settings),
    BED_TYPE_DUNLOPILLO_OFFLINE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
    ),
    BED_TYPE_DYNASTY_BASE_A: _asking(
        BED_TYPE_DYNASTY_BASE_A,
        questions=(Question(CONF_PROTOCOL_VARIANT, _dynasty_base_a_choices),),
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE},
        derive=_dynasty_base_a_settings,
    ),
    BED_TYPE_JUNASLEEP: _asking(BED_TYPE_JUNASLEEP, questions=(Question(CONF_PROTOCOL_VARIANT, _junasleep_choices),), derive=_junasleep_settings),
    BED_TYPE_MOVITA: _asking(
        BED_TYPE_MOVITA,
        questions=(Question(CONF_PROTOCOL_VARIANT, _movita_choices),),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        derive=_movita_settings,
        imports=("profiles.movita",),
    ),
    BED_TYPE_MATTRESS1ST: _asking(
        BED_TYPE_MATTRESS1ST,
        questions=(Question(CONF_MATTRESS1ST_CONFIRMED_ADDRESS, text=True),),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        validate=_mattress1st_errors,
        imports=("profiles.mattress1st",),
    ),
    BED_TYPE_TITAN_ENSO: _address_qualified_keeson(
        BED_TYPE_TITAN_ENSO, CONF_TITAN_ENSO_CONFIRMED_ADDRESS, motor_count=3, has_massage=True,
    ),
    BED_TYPE_GARDAFLEX: _address_qualified_keeson(
        BED_TYPE_GARDAFLEX, CONF_GARDAFLEX_CONFIRMED_ADDRESS,
    ),
    BED_TYPE_HUGEL: _address_qualified_keeson(
        BED_TYPE_HUGEL, CONF_HUGEL_CONFIRMED_ADDRESS,
        motor_count=3, has_massage=True, pulse_delay_ms=hugel_app.REFRESH_MS,
    ),
    BED_TYPE_OKIN_COWAY: _address_qualified_keeson(
        BED_TYPE_OKIN_COWAY, CONF_OKIN_COWAY_CONFIRMED_ADDRESS, motor_count=3,
    ),
    BED_TYPE_LUFFABENZPRO3: _address_qualified_keeson(
        BED_TYPE_LUFFABENZPRO3, CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS, has_massage=True,
    ),
    BED_TYPE_TEMPUR_CHINA: _address_qualified_keeson(
        BED_TYPE_TEMPUR_CHINA, CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS,
    ),
    BED_TYPE_SHERWOOD: _address_qualified_keeson(
        BED_TYPE_SHERWOOD, CONF_SHERWOOD_CONFIRMED_ADDRESS,
    ),
    BED_TYPE_SMARTREST: _address_qualified_keeson(
        BED_TYPE_SMARTREST, CONF_SMARTREST_CONFIRMED_ADDRESS,
    ),
    BED_TYPE_SOFLIER: _asking(
        BED_TYPE_SOFLIER,
        questions=(Question(CONF_SOFLIER_RECEIVER_CONFIRMED, default=False),),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        validate=lambda data: (
            {} if data.get(CONF_SOFLIER_RECEIVER_CONFIRMED) is True
            else {CONF_SOFLIER_RECEIVER_CONFIRMED: "soflier_receiver_confirmation_required"}
        ),
    ),
    BED_TYPE_SOMOS: _asking(
        BED_TYPE_SOMOS,
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_SOMOS)),),
        derive=_somos_settings,
    ),
    **{
        bed_type: _okin_legacy_remote_questions(bed_type)
        for bed_type in OKIN_LEGACY_REMOTE_BED_TYPES
    },
    BED_TYPE_OKIN_REMOTE_BTS: _asking(
        BED_TYPE_OKIN_REMOTE_BTS,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, okin_remote_bts.LAYOUT_CHOICES, searchable=True),
            Question(
                CONF_OKIN_REMOTE_BTS_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: f"Yes, the app controls {data[CONF_ADDRESS]}"},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: okin_remote_bts.REFRESH_MS,
        },
        derive=lambda data: {CONF_MOTOR_COUNT: len(layout.axes)} if (
            layout := okin_remote_bts.LAYOUTS.get(data.get(CONF_PROTOCOL_VARIANT))
        ) else {},
        validate=lambda data: {} if data.get(CONF_OKIN_REMOTE_BTS_RECEIVER) == data.get(CONF_ADDRESS)
        and data.get(CONF_ADDRESS) else {CONF_OKIN_REMOTE_BTS_RECEIVER: "okin_remote_bts_receiver"},
    ),
    BED_TYPE_LATTOFLEX: _asking(
        BED_TYPE_LATTOFLEX,
        questions=(
            Question(
                CONF_LATTOFLEX_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, Lattoflex controls this receiver"},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        validate=_lattoflex_errors,
        imports=("profiles.lattoflex",),
    ),
    BED_TYPE_COMFORTBASE_ORE: _asking(
        BED_TYPE_COMFORTBASE_ORE,
        questions=(
            Question(
                CONF_COMFORTBASE_ORE_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, ComfortBase controls this receiver"},
            ),
            Question(CONF_PRODUCT_TYPE, _comfortbase_ore_models),
        ),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        validate=_comfortbase_ore_errors,
        derive=_comfortbase_ore_settings,
        imports=("profiles.comfortbase_ore",),
    ),
    BED_TYPE_AEROFLEX_BED: _asking(
        BED_TYPE_AEROFLEX_BED,
        questions=(
            Question(CONF_PRODUCT_TYPE, aeroflex_bed.LAYOUT_LABELS, searchable=True),
            Question(CONF_AEROFLEX_TRANSPORT, aeroflex_bed.ROUTE_LABELS),
            Question(
                CONF_AEROFLEX_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, Aeroflex Bed controls this receiver"},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: aeroflex_bed.REFRESH_MS,
        },
        derive=lambda data: {CONF_HAS_MASSAGE: data.get(CONF_PRODUCT_TYPE) in ("A3RM", "U3RM")},
        validate=_aeroflex_bed_errors,
        title=lambda _data: aeroflex_bed.NAME,
    ),
    BED_TYPE_STAGEHANDS: SetupProfile(
        questions=(
            Question(
                CONF_PROTOCOL_VARIANT,
                stagehands_app.MODEL_CHOICES,
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: 1,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: False,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 0,
        },
        seed=_stagehands_seed,
        title=lambda _data: stagehands_app.APP_NAME,
    ),
    BED_TYPE_SUTA_INTRETECH: _asking(
        BED_TYPE_SUTA_INTRETECH,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, suta_intretech_app.MODEL_CHOICES, VARIANT_AUTO),
            Question(CONF_SUTA_INTRETECH_PIN, default="", text=True),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
        seed=_discovered_name_seed,
        normalize=_suta_intretech_normalize,
        validate=_suta_intretech_errors,
        derive=_suta_intretech_settings,
        title=lambda _data: suta_intretech_app.APP_NAME,
    ),
    BED_TYPE_ZINUS: _asking(
        BED_TYPE_ZINUS,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_ZINUS)),
            Question(
                CONF_ZINUS_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, this is the receiver controlled by Zinus智能"},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 150,
        },
        validate=_zinus_errors,
        derive=_zinus_settings,
        imports=("profiles.zinus",),
    ),
    # The one-use registration is checked against the selected address by the flow.
    BED_TYPE_SMARTLIFE: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_MASSAGE_MATTRESS: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_GHOSTBED_TOPPER: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_FANGCHUIBO: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_KING_CARE: _asking(
        BED_TYPE_KING_CARE,
        questions=(Question(CONF_PRODUCT_TYPE, {k: m.label for k, m in king_care.MODELS.items()}),),
        seed=_king_care_seed,
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_SLEEPYQ: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: SET_BY_PROFILE,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
        questions=(
            Question(CONF_PRODUCT_TYPE, _sleepyq_lifts),
            Question("sleepyq_account", default="", clearable=True,
                     validator=TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))),
        ),
        seed=_sleepyq_seed, validate=_sleepyq_errors, derive=_sleepyq_settings,
        imports=("profiles.sleepyq",),
    ),
    BED_TYPE_AUTO_PILOT_2: _asking(
        BED_TYPE_AUTO_PILOT_2,
        questions=(
            Question(CONF_PRODUCT_TYPE, {**{k: k for k in auto_pilot_2.MODELS},
                "IoT-MatT": "IoT-MatT / IoT-Mattress", "other": "Other (status only)"}),
            Question(CONF_AUTO_PILOT_LAYOUT, auto_pilot_2.LAYOUTS),
        ),
        seed=_auto_pilot_seed,
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
    ),
    BED_TYPE_AIRELOOM_ADAPT: _asking(
        BED_TYPE_AIRELOOM_ADAPT,
        questions=(Question(CONF_PRODUCT_TYPE, {k: v.title for k, v in aireloom_adapt.LAYOUTS.items()}),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
    ),
    # The user code is asked for only when the mattress refuses the default one.
    **{
        BED_TYPE_IBEDFLEX if variant == VARIANT_AUTO else f"{BED_TYPE_IBEDFLEX}:{variant}": _asking(
            BED_TYPE_IBEDFLEX,
            questions=(
                Question(CONF_PRODUCT_TYPE, {k: v.title for k, v in app.models.items()}),
                Question(
                    ibedflex.CONF_LAYOUT, {k: v.title for k, v in ibedflex.LAYOUTS.items()}
                ),
            ),
            seed=partial(_ibedflex_seed, app.models),
            owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        )
        for variant, app in ibedflex.APPS.items()
    },
    BED_TYPE_AIRWAVY: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
    ),
    BED_TYPE_CHEERS_Z_SERIES: SetupProfile(
        questions=(
            Question(
                CONF_PRODUCT_TYPE,
                {key: remote.label for key, remote in cheers_z_series.REMOTES.items()},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        derive=lambda data: {
            CONF_MOTOR_COUNT: (
                remote := cheers_z_series.REMOTES[data[CONF_PRODUCT_TYPE]]
            ).motor_count,
            CONF_HAS_MASSAGE: remote.massage,
        },
        seed=partial(
            _model_from_name_seed, cheers_z_series.remote_from_name, cheers_z_series.REMOTES
        ),
    ),
    **{
        bed_type: SetupProfile(
            questions=(
                Question(CONF_PRODUCT_TYPE, {key: box.label for key, box in boxes.items()}),
            ),
            owns={
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
            },
            seed=partial(_nowsleep_seed, bed_type),
        )
        for bed_type, boxes in nowsleep.APPS.items()
    },
    BED_TYPE_SS_SLEEP: SetupProfile(
        questions=(
            Question(
                CONF_PRODUCT_TYPE, {key: model.label for key, model in ss_sleep.MODELS.items()}
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        derive=lambda data: {
            CONF_MOTOR_COUNT: (model := ss_sleep.MODELS[data[CONF_PRODUCT_TYPE]]).motor_count,
            CONF_HAS_MASSAGE: model.massage,
        },
        seed=partial(_model_from_name_seed, ss_sleep.model_from_name, ss_sleep.MODELS),
    ),
    BED_TYPE_INNOVA_SLEEP: SetupProfile(
        questions=(
            # The same key moves a different part on each type, so setup never guesses one.
            Question(
                CONF_PRODUCT_TYPE,
                {key: bed.label for key, bed in innova_sleep.BED_TYPES.items()},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        derive=lambda data: {
            CONF_MOTOR_COUNT: len(innova_sleep.BED_TYPES[data[CONF_PRODUCT_TYPE]].motors),
        },
    ),
    BED_TYPE_M_MOTION: SetupProfile(
        questions=(
            Question(CONF_PRODUCT_TYPE, {key: bed.label for key, bed in m_motion.LAYOUTS.items()}),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        derive=lambda data: {CONF_MOTOR_COUNT: int(data[CONF_PRODUCT_TYPE])},
    ),
    BED_TYPE_SWISS_SENSE: SetupProfile(owns={
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    }),
    BED_TYPE_OCTO_INTELLIGENT_HOME: SetupProfile(owns={
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    }),
    BED_TYPE_PMT: SetupProfile(
        questions=(
            Question(
                CONF_PRODUCT_TYPE,
                {key: layout.label for key, layout in pmt.LAYOUTS.items()},
                pmt.DEFAULT_LAYOUT,
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        derive=lambda data: {
            CONF_MOTOR_COUNT: pmt.LAYOUTS.get(
                str(data.get(CONF_PRODUCT_TYPE) or pmt.DEFAULT_LAYOUT),
                pmt.LAYOUTS[pmt.DEFAULT_LAYOUT],
            ).motor_count,
        },
    ),
    BED_TYPE_SMART_MATTRESS_PRO: SetupProfile(
        questions=(Question(CONF_BLE_DEVICE_NAME, text=True),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
        check=_smart_mattress_pro_check,
        imports=("codec.smart_mattress_pro",),
    ),
    BED_TYPE_CNZXA: _asking(
        BED_TYPE_CNZXA,
        questions=(Question(CONF_PRODUCT_TYPE, _cnzxa_models, REQUIRED, searchable=True),),
        owns={CONF_HAS_MASSAGE: False, CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
        derive=lambda data: {
            CONF_MOTOR_COUNT: 3 if data.get(CONF_PRODUCT_TYPE) in ("zxal", "zxap", "zxap2") else 2,
            CONF_DISABLE_ANGLE_SENSING: data.get(CONF_PRODUCT_TYPE) not in ("zxal", "zxap", "zxap2"),
        },
        seed=_cnzxa_seed,
        validate=lambda data: {} if (
            data.get(CONF_BLE_DEVICE_NAME) and data.get(CONF_PRODUCT_TYPE) in _cnzxa_models(data)
        ) else {CONF_PRODUCT_TYPE: "cnzxa_receiver"},
        imports=("profiles.cnzxa",),
    ),
    BED_TYPE_INTEX: _asking(
        BED_TYPE_INTEX,
        questions=(Question(CONF_PRODUCT_TYPE, _intex_models),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        seed=_intex_seed,
        validate=lambda data: {} if (
            data.get(CONF_PRODUCT_TYPE) in _intex_models(data)
            and data.get(CONF_PRODUCT_TYPE) == data.get(CONF_BLE_DEVICE_NAME)
        ) else {CONF_PRODUCT_TYPE: "intex_receiver"},
        imports=("profiles.intex",),
    ),
    BED_TYPE_SAATVA_SOLAIRE: SetupProfile(
        questions=(Question(CONF_PRODUCT_TYPE, {key: layout.label for key, layout in SOLAIRE_LAYOUTS.items()}),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_SMART_AIR_BED: _asking(
        BED_TYPE_SMART_AIR_BED,
        questions=(Question(CONF_PRODUCT_TYPE, _smart_air_models),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        seed=_smart_air_seed, imports=("profiles.smart_air_bed",),
    ),
    BED_TYPE_SMART_ZONE_BED: _asking(
        BED_TYPE_SMART_ZONE_BED,
        questions=(Question(CONF_PRODUCT_TYPE, _smart_zone_models),),
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        imports=("profiles.smart_zone_bed",),
    ),
    **{
        bed_type: _asking(
            bed_type,
            questions=(
                Question(CONF_PRODUCT_TYPE, moteck_tba3.LAYOUT_CHOICES, moteck_tba3.DEFAULT_LAYOUT),
                *_moteck_motor_questions(),
                *(
                    Question(key, default=False, when=_moteck_layouts(*layouts))
                    for key, layouts in zip(
                        CONF_REVERSE_MOTORS, (("2", "3"), ("2", "3"), ("3",)), strict=False,
                    )
                ),
            ),
            owns={
                CONF_MOTOR_COUNT: SET_BY_PROFILE,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
            },
            derive=lambda data, bed_type=bed_type: _moteck_tba3_settings(bed_type, data),
            normalize=_moteck_layout_settings,
        )
        for bed_type in MOTECK_TBA3_BED_TYPES
    },
    BED_TYPE_MOTECK_BED_CONTROL: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_DELAY_MS: moteck_bed_control.REFRESH_MS},
        questions=(Question(CONF_PRODUCT_TYPE, {
            key: remote.label for key, remote in moteck_bed_control.REMOTES.items()
        }, REQUIRED),),
        validate=lambda data: {} if data.get(CONF_PRODUCT_TYPE) in moteck_bed_control.REMOTES else {CONF_PRODUCT_TYPE: "invalid_product_type"},
        derive=_moteck_bed_control_settings, title=lambda _data: moteck_bed_control.APP_LABEL,
    ),
    BED_TYPE_MOTECK_TBA5: _asking(
        BED_TYPE_MOTECK_TBA5,
        questions=(
            Question(
                CONF_MOTOR_COUNT, moteck_tba5.LAYOUT_CHOICES, moteck_tba5.TBA5.default_motor_count,
            ),
        ),
        owns={
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: moteck_tba5.TBA5.refresh_ms,
        },
    ),
    BED_TYPE_AEROFLEX: _asking(
        BED_TYPE_AEROFLEX,
        questions=(
            Question(CONF_PRODUCT_TYPE, choices=aeroflex.layout_choices),
            Question(CONF_AEROFLEX_CONFIRMED_ADDRESS, text=True),
        ),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: aeroflex.REFRESH_MS,
        },
        validate=_aeroflex_errors,
    ),
    BED_TYPE_TSI_RFP: _asking(
        BED_TYPE_TSI_RFP,
        questions=(
            Question(
                CONF_TSI_RFP_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, TSI RFP controls this receiver"},
            ),
            Question(CONF_TSI_RFP_LAYOUT, tsi_rfp_app.LAYOUT_CHOICES, "auto"),
            Question(CONF_TSI_RFP_CHANNEL, {key: label for key, (label, _) in tsi_rfp_app.CHANNELS.items()}, "both"),
        ),
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        validate=_tsi_rfp_errors,
        imports=("profiles.tsi_rfp",),
    ),
    BED_TYPE_MORPHEUS: _asking(
        BED_TYPE_MORPHEUS,
        questions=(
            Question(
                CONF_MORPHEUS_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, Morpheus Bed controls this receiver"},
            ),
        ),
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
        validate=_morpheus_errors,
        imports=("profiles.morpheus",),
    ),
    BED_TYPE_BEYOND_SLEEP: _beyond_sleep_profile(BED_TYPE_BEYOND_SLEEP),
    BED_TYPE_VIBRA_SONIC: _beyond_sleep_profile(BED_TYPE_VIBRA_SONIC),
    BED_TYPE_BTVIBRO: SetupProfile(owns={
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_COUNT: 1,
        CONF_MOTOR_PULSE_DELAY_MS: 0,
    }),
    BED_TYPE_VIBRASONIC: SetupProfile(owns={
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: True,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_COUNT: 1,
        CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
    }),
    BED_TYPE_COMFORTBASE: _asking(
        BED_TYPE_COMFORTBASE,
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_COMFORTBASE)),),
        derive=_comfortbase_settings,
    ),
    # The app's layout is its route, asked on the app's one row.
    BED_TYPE_COMFORT_ENHANCEMENTS: _asking(
        BED_TYPE_COMFORT_ENHANCEMENTS,
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_COMFORT_ENHANCEMENTS)),),
    ),
    # MC3 has no massage page; the other layouts' controllers turn massage on.
    f"{BED_TYPE_COMFORT_ENHANCEMENTS}:mc3": _asking(
        BED_TYPE_COMFORT_ENHANCEMENTS,
        owns={**_BASE[BED_TYPE_COMFORT_ENHANCEMENTS].owns, CONF_HAS_MASSAGE: False},
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_COMFORT_ENHANCEMENTS)),),
    ),
    BED_TYPE_RONCO_MOTION: _asking(
        BED_TYPE_RONCO_MOTION,
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_RONCO_MOTION), searchable=True),),
    ),
    # The Casper Base app's product is its route, a long list searched by label.
    BED_TYPE_CASPER_BASE: _asking(
        BED_TYPE_CASPER_BASE,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_CASPER_BASE), searchable=True),
        ),
    ),
    BED_TYPE_LIKIMIO: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, LIKIMIO_CHOICES, LIKIMIO_ABM10),),
        derive=lambda data: {CONF_HAS_MASSAGE: data[CONF_PROTOCOL_VARIANT] == LIKIMIO_ABM10},
        title=lambda _data: "Likimio",
    ),
    BED_TYPE_XPBASE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: xpbase.TICK_MS,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, xpbase.CHOICES, REQUIRED),),
        seed=_xpbase_seed,
        title=lambda _data: "+XP BASE",
    ),
    BED_TYPE_NORDIC_ERGO: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, NORDIC_ERGO_CHOICES, REQUIRED),),
        derive=lambda data: {CONF_HAS_MASSAGE: data[CONF_PROTOCOL_VARIANT] == NORDIC_ERGO_AFEG300},
        title=lambda _data: "Nordic-Ergo",
    ),
    "muuegm": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, MUUEGM_CHOICES, lambda _data: REQUIRED),),
        derive=lambda data: {CONF_MOTOR_COUNT: 3 if data.get(CONF_PROTOCOL_VARIANT) == "NUPG400" else 2},
        title=lambda _data: "MUUEGM",
    ),
    # The app's product sets every control, so its one row asks it.
    BED_TYPE_FLEXX_LINK: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, FLEXX_LINK_CHOICES, REQUIRED),),
        derive=lambda data: {CONF_MOTOR_COUNT: 2 if data[CONF_PROTOCOL_VARIANT] == "S5RN" else 3},
        title=lambda _data: "FLEXX LINK",
    ),
    "flexx_motion": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, FLEXX_CHOICES, REQUIRED, searchable=True),),
        derive=lambda data: {
            CONF_MOTOR_COUNT: FLEXX_PROFILES[str(data[CONF_PROTOCOL_VARIANT])].motor_count,
            CONF_HAS_MASSAGE: any(a.action.startswith("Massage") for a in FLEXX_PROFILES[str(data[CONF_PROTOCOL_VARIANT])].controls),
        },
        title=lambda _data: "Flexx Motion",
    ),
    "awmotion": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, AWMOTION_CHOICES),),
        derive=lambda data: {CONF_MOTOR_COUNT: {"SN300": 2, "SN500": 4, "HC800": 3}[str(data[CONF_PROTOCOL_VARIANT])]},
        title=lambda _data: "AW MOTION",
    ),
    "dreamsense": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, DREAMSENSE_CHOICES, searchable=True),),
        derive=lambda data: {
            CONF_PRODUCT_TYPE: str(data[CONF_PROTOCOL_VARIANT]),
            CONF_HAS_MASSAGE: any(a.action.startswith("Massage") for a in DREAMSENSE_PROFILES[str(data[CONF_PROTOCOL_VARIANT])].controls),
        },
        title=lambda _data: "Dream Sense Bed",
    ),
    "saatva": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, SAATVA_CHOICES),),
        derive=lambda data: {
            CONF_HAS_MASSAGE: str(data.get(CONF_PROTOCOL_VARIANT, "")).startswith("bt3000"),
            CONF_PRODUCT_TYPE: SAATVA_LAYOUTS[str(data[CONF_PROTOCOL_VARIANT])],
        },
        title=lambda _data: "Saatva",
    ),
    "bobpowerbase": _asking(
        "bobpowerbase",
        questions=(Question(CONF_PROTOCOL_VARIANT, BOB_PROFILES),
                   Question(CONF_PRODUCT_TYPE, BOB_LAYOUTS, "standard")),
    ),
    "motionflex": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(
            CONF_PROTOCOL_VARIANT,
            lambda data: MOTIONFLEX_CHOICES
            if data.get(CONF_PROTOCOL_VARIANT) in ("sn300", "sn500", "hc800")
            else MOTIONFLEX_SERIES_CHOICES,
        ),),
        derive=lambda data: {
            CONF_MOTOR_COUNT: MOTIONFLEX_PRODUCTS[str(data[CONF_PROTOCOL_VARIANT])].motor_count,
            CONF_HAS_MASSAGE: MOTIONFLEX_PRODUCTS[str(data[CONF_PROTOCOL_VARIANT])].has_massage,
        },
        title=lambda _data: "MotionFlex",
    ),
    BED_TYPE_MLILY_CLASSIC: _asking(
        BED_TYPE_MLILY_CLASSIC,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, MLILY_CLASSIC_FACEPLATES, lambda _data: REQUIRED, searchable=True),
            Question(CONF_RICHMAT_CLASSIC_THIRD_SERVICE, default=False, advanced=True),
        ),
        validate=lambda data: (
            {} if data.get(CONF_PROTOCOL_VARIANT) in MLILY_CLASSIC_FACEPLATES
            else {CONF_PROTOCOL_VARIANT: "mlily_classic_faceplate"}
        ),
        seed=_mlily_classic_seed,
        derive=lambda data: {
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: MLILY_CLASSIC_PROFILES[str(data[CONF_PROTOCOL_VARIANT])].has_massage,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
    ),
    BED_TYPE_MLILY0: _asking(
        BED_TYPE_MLILY0,
        questions=(Question(CONF_PROTOCOL_VARIANT, MLILY0_PROFILES, searchable=True),),
        derive=_mlily0_settings,
    ),
    BED_TYPE_MLILY_REMOTE: _asking(
        BED_TYPE_MLILY_REMOTE,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, MLILY_REMOTE_PROFILES, searchable=True),
            Question(CONF_PRODUCT_TYPE, {"single": "Single bed", "double": "Double bed, separate sides"}, "single"),
        ),
        derive=_mlily_remote_settings,
    ),
    BED_TYPE_MLILY: _asking(
        BED_TYPE_MLILY,
        questions=(Question(CONF_PROTOCOL_VARIANT, MLILY_PROFILES, searchable=True),),
        seed=_mlily_seed,
    ),
    "majestichome": _asking(
        "majestichome",
        # A shared Richmat route cannot suggest this app's product.
        questions=(Question(CONF_PROTOCOL_VARIANT, MAJESTICHOME_PROFILES, lambda _data: REQUIRED),),
        derive=lambda data: {
            CONF_MOTOR_COUNT: 3 if data.get(CONF_PROTOCOL_VARIANT) == "JLRM" else 2,
            CONF_HAS_MASSAGE: data.get(CONF_PROTOCOL_VARIANT) in ("FARM", "JLRM"),
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        imports=("profiles.majestichome",),
    ),
    BED_TYPE_OKIMIKI: _asking(
        BED_TYPE_OKIMIKI,
        owns={**_BASE[BED_TYPE_OKIMIKI].owns, CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, OKIMIKI_PROFILES),),
    ),
    BED_TYPE_GALAXY: _asking(
        BED_TYPE_GALAXY,
        questions=(Question(CONF_PROTOCOL_VARIANT, GALAXY_PROFILES, searchable=True),),
        validate=_galaxy_errors,
        seed=_galaxy_seed,
    ),
    **{
        app: _asking(
            app,
            questions=(
                Question(
                    CONF_PROTOCOL_VARIANT, remote_app_choices(app), _remote_app_default, searchable=True
                ),
            ),
            seed=_remote_app_seed,
        )
        for app in RICHMAT_REMOTE_APPS
    },
    **{
        f"{BED_TYPE_CHEERS_SMART_BED}:{variant}": _asking(
            BED_TYPE_CHEERS_SMART_BED,
            owns={
                **_BASE[BED_TYPE_CHEERS_SMART_BED].owns,
                CONF_MOTOR_COUNT: 1,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
            },
            derive=lambda _data: {CONF_PRODUCT_TYPE: cheers_smart_bed_app.STORAGE_PLATFORM},
            title=lambda _data, label=label: label,
        )
        for variant, label in cheers_smart_bed_app.STORAGE_APPS.items()
    },
    BED_TYPE_CHEERS_SMART_BED: _asking(
        BED_TYPE_CHEERS_SMART_BED,
        owns={
            **_BASE[BED_TYPE_CHEERS_SMART_BED].owns,
            CONF_MOTOR_COUNT: 1,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(Question(CONF_PRODUCT_TYPE, cheers_smart_bed_app.MOVING_PARTS, REQUIRED),),
        title=lambda _data: cheers_smart_bed_app.APP_NAME,
    ),
    BED_TYPE_ALYA: _asking(
        BED_TYPE_ALYA,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, ALYA_LAYOUTS, searchable=True),
            Question(
                CONF_HAS_MASSAGE, default=True,
                when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN,
                      "value": ["bluetooth_2", "bluetooth_3", "bluetooth_4"]},
            ),
            Question(
                CONF_CB24_BED_SELECTION,
                {CB24_BED_SELECTION_DEFAULT: "Both", CB24_BED_SELECTION_A: "A (left)",
                 CB24_BED_SELECTION_B: "B (right)"},
                CB24_BED_SELECTION_A,
                when={"field": CONF_PROTOCOL_VARIANT, "value": "dacheng_5"},
            ),
        ),
        derive=lambda data: {
            CONF_MOTOR_COUNT: int(data.get(CONF_PROTOCOL_VARIANT, "bluetooth_2").rsplit("_", 1)[-1]),
            CONF_HAS_MASSAGE: data.get(CONF_HAS_MASSAGE, True)
            if data.get(CONF_PROTOCOL_VARIANT, "").startswith("bluetooth_") else True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
    ),
    BED_TYPE_GOODVIBE: _asking(
        BED_TYPE_GOODVIBE,
        questions=(Question(CONF_PROTOCOL_VARIANT, GOODVIBE_PROFILES, searchable=True),),
        seed=_goodvibe_seed,
    ),
    BED_TYPE_RICHMAT_APP_SLEEP: _asking(
        BED_TYPE_RICHMAT_APP_SLEEP,
        questions=(Question(CONF_PROTOCOL_VARIANT, RICHMAT_SLEEP_CHOICES),),
    ),
    BED_TYPE_GMMOTORS_302: _asking(
        BED_TYPE_GMMOTORS_302,
        questions=(
            Question(
                CONF_PROTOCOL_VARIANT,
                lambda data: gmmotors_302.choices(data.get(CONF_BLE_DEVICE_NAME)),
                default=lambda data: gmmotors_302.prefix_key(data.get(CONF_BLE_DEVICE_NAME)),
            ),
            Question(
                gmmotors_302.CODE, text=True,
                when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN,
                      "value": list(gmmotors_302.QR)},
            ),
            Question(
                gmmotors_302.CHILD,
                {key: f"{parent} · {key}" for parent, children in gmmotors_302.CHILDREN.items()
                 for key in children},
                default=OPTIONAL,
                when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN,
                      "value": list(gmmotors_302.QR)},
            ),
        ),
        seed=lambda _hass, data, discovered: (
            {**data, CONF_BLE_DEVICE_NAME: gmmotors_302.prefix_key(discovered.device.name)}
            if discovered else data
        ),
        normalize=_gmmotors_302_answers,
        validate=_gmmotors_302_validate,
    ),
    BED_TYPE_ENSO2: _asking(
        BED_TYPE_ENSO2,
        questions=(
            Question(
                CONF_PROTOCOL_VARIANT,
                lambda data: enso2_profiles.setup_choices(data.get(CONF_BLE_DEVICE_NAME)),
                default=lambda data: _enso2_suggested_layout(data.get(CONF_BLE_DEVICE_NAME)),
                searchable=True,
            ),
            Question(CONF_ENSO2_PROPERTY_FALLBACK, default=False, advanced=True),
        ),
        seed=lambda _hass, data, discovered: (
            {CONF_BLE_DEVICE_NAME: discovered.name, **data} if discovered else data
        ),
    ),
    BED_TYPE_AMINACH_CONTROL: _asking(
        BED_TYPE_AMINACH_CONTROL,
        owns={
            **dict.fromkeys(_APP_DEFINED, SET_BY_PROFILE),
            CONF_MOTOR_COUNT: 1,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
        },
    ),
    BED_TYPE_JEROME_ADJUSTABLE_BASE: _asking(
        BED_TYPE_JEROME_ADJUSTABLE_BASE,
        questions=(Question(CONF_PROTOCOL_VARIANT, jerome_app.PRODUCT_CHOICES, searchable=True),),
        derive=_jerome_motor_count,
    ),
    BED_TYPE_MYSIDE: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, MYSIDE_PRODUCTS),),
        derive=lambda data: {CONF_HAS_MASSAGE: MYSIDE_PROFILES[str(data[CONF_PROTOCOL_VARIANT])].coaxing},
        title=lambda _data: "My Side",
    ),
    BED_TYPE_RICHMAT_APP: _asking(
        BED_TYPE_RICHMAT_APP,
        questions=(Question(
            CONF_PROTOCOL_VARIANT, {GARVEE_VARIANT: GARVEE_LABEL, **RICHMAT_APP_PRODUCTS},
            searchable=True,
        ),),
    ),
    BED_TYPE_HJBED: _asking(
        BED_TYPE_HJBED,
        questions=(Question(CONF_PROTOCOL_VARIANT, HJBED_PROFILES, searchable=True),),
    ),
    "bedtech": _asking(
        "bedtech", questions=(Question(CONF_PROTOCOL_VARIANT, BEDTECH_VARIANTS),),
    ),
    **{
        f"bedtech:{model}": SetupProfile(
            owns={
                CONF_MOTOR_COUNT: 4 if model == "bt6500" else 2,
                CONF_HAS_MASSAGE: any(key.startswith("massage_") for key in profile.codes or {}),
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: 100,
            },
            questions=(Question(CONF_PROTOCOL_VARIANT, BEDTECH_VARIANTS),),
        )
        for model, profile in BEDTECH_APP_PROFILES.items()
    },
    "bedtech:bt9000": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 4,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, BEDTECH_VARIANTS),),
    ),
    # The product the Hush Base app shows sets every control; nothing detects it.
    "hush_base": _asking("hush_base", questions=(Question(CONF_PROTOCOL_VARIANT, _hush_products),)),
    "silksnow": _asking("silksnow", questions=(Question(CONF_PROTOCOL_VARIANT, _silksnow_products),)),
    "sinca_comfort": _asking(
        "sinca_comfort",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("sinca_comfort"), VARIANT_AUTO),
                   Question(CONF_PRODUCT_TYPE, _sinca_layouts, "two")),
        seed=_sinca_setup_seed, derive=_sinca_setup_settings, imports=("profiles.sinca_comfort",),
    ),
    "mline": _asking(
        "mline", questions=(Question(CONF_PROTOCOL_VARIANT, _mline_protocols, "auto"),
            Question(CONF_PRODUCT_TYPE, _mline_layouts, "two"),
            Question(CONF_HAS_MASSAGE, default=False),
            Question("mline_child_mode", default=False)),
        derive=_mline_settings, imports=("profiles.mline",),
    ),
    "meise_motion": _asking(
        "meise_motion",
        questions=(
            Question(CONF_PRODUCT_TYPE, _meise_motion_layouts),
            Question(
                CONF_HAS_LIGHT, default=False,
                when={"field": CONF_PRODUCT_TYPE, "operator": ConditionOperator.IN,
                      "value": ["two", "four", "lift"]},
            ),
            Question(CONF_HAS_MASSAGE, default=False),
            Question("mline_child_mode", default=False),
        ),
        derive=_meise_motion_settings, imports=("profiles.meise_motion",),
    ),
    "air_pedic": _asking(
        "air_pedic",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("air_pedic"), _air_pedic_route),),
        seed=_discovered_name_seed, derive=_air_pedic_settings, imports=("profiles.air_pedic",),
    ),
    "kingsdown": _asking(
        "kingsdown",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("kingsdown"), _kingsdown_device),),
        seed=_discovered_name_seed, derive=_kingsdown_settings, imports=("profiles.kingsdown",),
    ),
    "mianchong_sleep": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("mianchong_sleep")),),
        seed=_mianchong_seed, derive=_mianchong_settings, imports=("profiles.mianchong",),
        title=lambda data: "Mianchong Sleep " + (
            "air mattress" if data.get(CONF_PROTOCOL_VARIANT) == "air_mattress" else "bed base"
        ),
    ),
    "instant_comfort": _asking(
        "instant_comfort",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("instant_comfort")),),
        derive=_personal_comfort_settings, imports=("profiles.instant_comfort",),
    ),
    "instant_comfort:anm5": _asking(
        "instant_comfort",
        questions=(Question(CONF_PRODUCT_TYPE, {
            "two": "Two pressure channels", "four": "Four pressure channels (main and lumbar)"
        }),),
        derive=_personal_comfort_settings,
    ),
    **{f"instant_comfort:{route}": _asking(
        "instant_comfort", questions=(), derive=_personal_comfort_settings,
    ) for route in ("anm3", "ra")},
    **{f"instant_comfort:{route}": _asking(
        "instant_comfort",
        questions=(Question(CONF_PRODUCT_TYPE, _instant_comfort_models),),
        derive=_personal_comfort_settings, imports=("profiles.instant_comfort",),
    ) for route in ("malouf", "reverie_v1", "reverie_v2")},
    "personal_comfort": _asking(
        "personal_comfort",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("personal_comfort")),
                   Question(CONF_PRODUCT_TYPE, _personal_comfort_models,
                            when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN,
                                  "value": ["malouf", "reverie_v1", "reverie_v2"]})),
        derive=_personal_comfort_settings,
    ),
    "thrivesleep": _asking("thrivesleep", questions=(Question(CONF_PROTOCOL_VARIANT, _routes("thrivesleep")),), derive=_thrivesleep_settings),
    "super_colchones": _asking(
        "super_colchones",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("super_colchones")),),
        derive=_super_colchones_settings,
    ),
    "luuna": _asking(
        "luuna",
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes("luuna")),),
        derive=_luuna_settings,
    ),
    "luniosmart": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
            CONF_PROTOCOL_VARIANT: "auto",
        },
        title=lambda _data: "Lunio Smart+",
        imports=("profiles.luniosmart",),
    ),
    **{
        app: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: SET_BY_PROFILE,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_COUNT: SET_BY_PROFILE,
                CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
            },
            questions=(Question(CONF_PROTOCOL_VARIANT, _legacy_choices, _legacy_default),),
            validate=_legacy_errors,
            # The prefix names the layout, so a prefix change shows in the review.
            title=_legacy_title,
            imports=("profiles.richmat_legacy",),
        )
        for app in RICHMAT_LEGACY_BED_TYPES
    },
    "ergobq": _ergobq_setup(current=False),
    f"ergobq:{ERGOBQ_VARIANT_1_9}": _ergobq_setup(current=True),
    "sonicsleep": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
            CONF_PROTOCOL_VARIANT: "auto",
        },
        derive=lambda _data: {CONF_PRODUCT_TYPE: "one"},
        title=lambda _data: "SonicSleep",
        imports=("profiles.sonicsleep",),
    ),
    BED_TYPE_QMS_TRIMIX: _asking(
        BED_TYPE_QMS_TRIMIX,
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _qms_trimix_model_choices),
            Question(
                CONF_QMS_TRIMIX_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: data[CONF_ADDRESS]},
            ),
        ),
        validate=_qms_trimix_selection_errors,
        imports=("profiles.qms_trimix",),
    ),
    # The layout owns the motion controls; Auto reads it from the Bluetooth name.
    BED_TYPE_BEDSENSE: _asking(
        BED_TYPE_BEDSENSE,
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_BEDSENSE), "auto"),),
    ),
    # The exact catalog product sets the layout; the raw Bluetooth name suggests it.
    BED_TYPE_GMCONTROL: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: SET_BY_PROFILE,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, _gmcontrol_choices, _gmcontrol_default),),
        title=lambda data: f"GM Bed Control {data.get(CONF_PROTOCOL_VARIANT, '')}".strip(),
        imports=("profiles.gmcontrol",),
    ),
    BED_TYPE_GMMOTOR: _asking(
        BED_TYPE_GMMOTOR,
        owns={**_BASE[BED_TYPE_GMMOTOR].owns, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(
            Question(CONF_PRODUCT_TYPE, _gmmotor_products, _gmmotor_product_default),
            Question(CONF_GMMOTOR_SIDE, _GMMOTOR_SIDES, "left"),
        ),
        validate=_gmmotor_errors,
    ),
    # The app's product and the mesh room it joins; the advertisement suggests both.
    **{
        bed_type: _asking(
            bed_type,
            owns={**_BASE[bed_type].owns, CONF_MOTOR_COUNT: 3, CONF_HAS_MASSAGE: False,
                  CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
            questions=(
                Question(CONF_PRODUCT_TYPE, _comfy_products, 129),
                Question(CONF_KAIDI_ROOM_ID, default=REQUIRED,
                         validator=vol.All(vol.Coerce(int), _INT32_RANGE)),
                # The bed advertises it; the seed fills it in.
                Question(CONF_KAIDI_SOFA_ACU_NO, default=0,
                         validator=vol.All(vol.Coerce(int), vol.Range(min=0, max=65535)),
                         advanced=True),
            ),
            validate=_comfy_errors, seed=_comfy_seed, imports=("profiles.comfy",),
        ) for bed_type in (BED_TYPE_KOMFYD, BED_TYPE_COMFYDS)
    },
    BED_TYPE_KOMFYD_SEATING: _asking(
        BED_TYPE_KOMFYD_SEATING,
        owns={**_BASE[BED_TYPE_KOMFYD_SEATING].owns, CONF_MOTOR_COUNT: 3, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_KOMFYD_SEATING_CONFIGURED, default=False),),
        check=_komfyd_seating_errors,
        seed=_komfyd_seating_seed,
        imports=("profiles.komfyd_seating",),
    ),
    BED_TYPE_ISLEEP: _asking(
        BED_TYPE_ISLEEP,
        owns={
            **_BASE[BED_TYPE_ISLEEP].owns,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, _isleep_products, 129),
            Question(
                CONF_KAIDI_ROOM_ID, default=10000, validator=vol.All(vol.Coerce(int), _INT32_RANGE)
            ),
            Question(
                CONF_KAIDI_SOFA_ACU_NO,
                default=2,
                validator=vol.All(vol.Coerce(int), vol.Range(min=0, max=65535)),
                advanced=True,
            ),
        ),
        validate=_isleep_errors,
        derive=_isleep_layout,
        seed=_isleep_seed,
    ),
    BED_TYPE_RIZE: _asking(
        BED_TYPE_RIZE,
        owns={
            **_BASE[BED_TYPE_RIZE].owns,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, _rize_products, 129),
            Question(CONF_KAIDI_ROOM_ID, default=10000, validator=vol.All(vol.Coerce(int), _INT32_RANGE)),
            Question(CONF_KAIDI_SOFA_ACU_NO, default=2,
                     validator=vol.All(vol.Coerce(int), vol.Range(min=0, max=65535)),
                     advanced=True),
        ),
        validate=_rize_errors, derive=_rize_layout, seed=_rize_seed,
    ),
    # The app saves its model apart from the BLE driver the bed advertises.
    BED_TYPE_DOUBLESLEEP: _asking(
        BED_TYPE_DOUBLESLEEP,
        owns={
            **{
                key: value
                for key, value in _BASE[BED_TYPE_DOUBLESLEEP].owns.items()
                if key != CONF_PROTOCOL_VARIANT
            },
            # Controller-declared app actions own these controls.
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
        questions=(
            Question(
                CONF_PRODUCT_TYPE,
                _doublesleep_models,
                lambda data: str(data.get(CONF_PRODUCT_TYPE, "3")),
            ),
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_DOUBLESLEEP), "auto"),
        ),
        normalize=_doublesleep_normalize,
        validate=_doublesleep_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_doublesleep_seed,
    ),
    # The processor's app layout and the selectors the app recorded for it.
    BED_TYPE_SLEEPTRACKER: _asking(
        BED_TYPE_SLEEPTRACKER,
        owns={
            **_BASE[BED_TYPE_SLEEPTRACKER].owns,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, _sleeptracker_models, "unknown"),
            # The defaults suit one processor per bed; the rest is for split setups.
            Question(CONF_SLEEPTRACKER_UNIT, default=0, validator=_INT32, advanced=True),
            Question(
                CONF_SLEEPTRACKER_SNAPSHOT_SIDE,
                {0: "Left side", 1: "Right side", 2: "Whole bed", 3: "Other"},
                default=0,
                advanced=True,
            ),
            Question(CONF_SLEEPTRACKER_RESTRICTED, default=False, advanced=True),
            Question(
                CONF_SLEEPTRACKER_PROCESSOR_TYPE, default=0, validator=_INT32, advanced=True
            ),
        ),
        validate=_sleeptracker_errors,
        derive=_sleeptracker_layout,
    ),
    # The exact Bluetooth name identifies the app's model; a restored profile or a
    # retained layout is the user's explicit choice.
    BED_TYPE_MOTION_BED: _asking(
        BED_TYPE_MOTION_BED,
        owns={
            **_BASE[BED_TYPE_MOTION_BED].owns,
            # Named app controls own their capabilities.
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(
            Question(
                CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True
            ),
            Question(CONF_MOTION_BED_RESTORED, default=False),
            Question(CONF_MOTION_BED_PRESET, _motion_bed_presets, "auto"),
            Question(CONF_MOTION_BED_MOVEMENT, _motion_bed_movements, "auto"),
        ),
        normalize=_motion_bed_normalize,
        validate=_motion_bed_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_motion_bed_seed,
    ),
    BED_TYPE_PURELY_SLEEP: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, PURELY_SLEEP_PRODUCTS, lambda _data: REQUIRED,
                            searchable=True),),
    ),
    BED_TYPE_TOPCARE: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100,
              CONF_PROTOCOL_VARIANT: "auto"},
    ),
    **{
        app.key: SetupProfile(
            imports=("profiles.smart_base_layouts",),
            owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
                  CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: A8RM_TICK_MS,
                  CONF_PROTOCOL_VARIANT: "auto"},
            questions=(Question(
                CONF_PRODUCT_TYPE, lambda _data, app=app: smart_base_layout_choices(app),
                REQUIRED, searchable=True,
            ),),
            validate=lambda data, app=app: (
                {} if data.get(CONF_PRODUCT_TYPE) == app.product
                or smart_base_layout(app, data.get(CONF_PRODUCT_TYPE)) is not None
                else {CONF_PRODUCT_TYPE: app.product_error}
            ),
            derive=lambda data, app=app: (
                {CONF_MOTOR_COUNT: min(4, max(2, len(layout.motors))), CONF_HAS_MASSAGE: layout.massage}
                if (layout := smart_base_layout(app, data.get(CONF_PRODUCT_TYPE))) is not None
                else {}
            ),
            seed=_smart_base_seed if app is SMART_BASE_A8RM else _easy_rest_seed if app is EASY_REST_A8RM else None,
        )
        for app in (SMART_BASE_A8RM, BEDTECH_A8RM, EASY_REST_A8RM)
    },
    BED_TYPE_COMFORT_BED: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100,
              CONF_PROTOCOL_VARIANT: "auto"},
        derive=lambda _data: {CONF_PRODUCT_TYPE: "86"},
    ),
    BED_TYPE_AVOCADO_2: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PROTOCOL_VARIANT, avocado_2.PRODUCTS),),
        derive=lambda data: {CONF_MOTOR_COUNT: avocado_2.MOTORS[str(data[CONF_PROTOCOL_VARIANT])]},
    ),
    BED_TYPE_AVOCADO_PLUS: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: AVOCADO_PLUS.motor_repeat_ms,
            CONF_PROTOCOL_VARIANT: "auto",
        },
    ),
    BED_TYPE_ATLAS_LIFT: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: ATLAS_LIFT.motor_repeat_ms,
            CONF_PROTOCOL_VARIANT: "auto",
        },
    ),
    "meisemobell": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300},
        questions=(Question(CONF_PROTOCOL_VARIANT, {
            "15_22_15a": "15_22_15A",
            "24_xx_xx": "24_XX_XX",
        }, "15_22_15a"),),
        title=lambda _data: "Meisemobell / 마이저모벨",
    ),
    BED_TYPE_SUPERIOR_SLEEP: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, {"ss350": "SS350", "ss650": "SS650"}, "ss350"),
            Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True),
        ),
        title=lambda _data: "Superior sleep",
    ),
    BED_TYPE_RIZE_HOME: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, {
            "remedy_iii": "Remedy III", "contempo_iv": "Contempo IV",
        }, "remedy_iii"),),
        title=lambda _data: "Rize Home",
    ),
    BED_TYPE_OKIMATTMOTION: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: okimattmotion_app.REFRESH_MS,
        },
        questions=(Question(
            CONF_PRODUCT_TYPE, okimattmotion_app.LAYOUTS, okimattmotion_app.DEFAULT_LAYOUT,
        ),),
    ),
    **{
        bed_type: SetupProfile(
            owns={
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
                CONF_MOTOR_PULSE_DELAY_MS: profile.refresh_ms,
            },
            questions=(Question(CONF_MOTOR_COUNT, aminach_app.LAYOUT_CHOICES, profile.default_motor_count),),
        )
        for bed_type, profile in aminach_app.PROFILES.items()
    },
    "sven": SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 50,
              CONF_MOTOR_PULSE_COUNT: 1},
        questions=(Question(CONF_PROTOCOL_VARIANT, _sven_choices),),
        derive=_sven_settings,
    ),
    "roewa": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 80},
        questions=(Question(CONF_PROTOCOL_VARIANT, roewa_app.LAYOUTS, roewa_app.DEFAULT_LAYOUT),),
    ),
    "avek": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,  # Compatibility field; firmness buttons declare the controls.
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: 90,
        },
    ),
    BED_TYPE_M_FIRM_900: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    ),
    BED_TYPE_RIZE_AVIADA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    ),
    **dict.fromkeys((BED_TYPE_RIZE_CONTEMPO_III, BED_TYPE_JEROME_C3, BED_TYPE_IFIT_TRANSFORMER), SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    )),
    BED_TYPE_RIZE_CLARITY_II: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    ),
    BED_TYPE_POWER_BOB_ULTRA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    ),
    "ifit": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: 220,
        },
    ),
    **dict.fromkeys(OKIN_KEY_REMOTE_BED_TYPES, SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 90,
        },
    )),
    **dict.fromkeys(ATIVITA_BED_TYPES, SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
    )),
    BED_TYPE_SLEEP_AZ: SetupProfile(
        owns={**_MATTRESS_ONLY, CONF_HAS_MASSAGE: True, CONF_PROTOCOL_VARIANT: VARIANT_AUTO},
    ),
    BED_TYPE_OKIN_MOTIONBED: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,  # Compatibility field, not a physical actuator claim.
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    ),
    BED_TYPE_LACLOUD_PHARAOH: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
    ),
    BED_TYPE_SIMMONS_PLUS: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(
            Question(
                CONF_PRODUCT_TYPE,
                {key: remote.label for key, remote in simmons_plus.REMOTES.items()},
                lambda data: simmons_plus.remote_for_name(data.get(CONF_BLE_DEVICE_NAME)),
            ),
        ),
        seed=_simmons_plus_seed,
    ),
    f"{BED_TYPE_SIMMONS_PLUS}:{SIMMONS_PLUS_VARIANT_HK}": SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: SIMMONS_PLUS_VARIANT_HK,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        seed=_simmons_plus_seed,
        title=lambda _data: "SIMMONS HK app",
    ),
    BED_TYPE_SIMMONS_BLUE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,  # Compatibility field; the layout declares the controls.
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
        questions=(Question(CONF_PRODUCT_TYPE, _simmons_blue_layouts, "balance"),),
        imports=("profiles.simmons_blue",),
    ),
    BED_TYPE_AMADA: SetupProfile(
        owns={CONF_MOTOR_COUNT: 3, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto",
              CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PRODUCT_TYPE, {"a": "A", "ab": "AB (both app targets)", "b": "B"}),),
    ),
    BED_TYPE_N32_MOTION_BED: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    ),
    BED_TYPE_AMBIENT: _asking(
        BED_TYPE_AMBIENT,
        owns={
            **_BASE[BED_TYPE_AMBIENT].owns,
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, AMBIENT_LAYOUTS),),
        title=lambda _data: "M3 Ambient",
    ),
    BED_TYPE_PROGRESSIVE_SLEEP: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
        questions=(Question(CONF_PRODUCT_TYPE, _a80_models),),
        validate=lambda data: (
            {} if data.get(CONF_PRODUCT_TYPE) in jiecang_profiles.A80_MODELS
            else {CONF_PRODUCT_TYPE: "invalid_variant_for_bed_type"}
        ),
        derive=_a80_settings,
    ),
    BED_TYPE_AVANTI_MOTION: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_AVANTI_MOTION), lambda _data: REQUIRED),),
        derive=_avanti_settings,
    ),
    BED_TYPE_NEOMOTION: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_NEOMOTION), lambda _data: REQUIRED),
            Question(CONF_HAS_LIGHT, default=False),
            Question(CONF_HAS_MASSAGE, default=False),
            Question(CONF_JIECANG_APP_TRANSPORT, jiecang_profiles.NEOMOTION_TRANSPORT_CHOICES, "auto", advanced=True),
        ),
        derive=lambda data: {
            CONF_MOTOR_COUNT: jiecang_profiles.NEOMOTION_MOTOR_COUNTS.get(data.get(CONF_PROTOCOL_VARIANT), 2),
        },
    ),
    BED_TYPE_VITAPUR_RISEPRO: _jiecang_layout_app(BED_TYPE_VITAPUR_RISEPRO),
    BED_TYPE_DREAM_MOTION: _jiecang_layout_app(BED_TYPE_DREAM_MOTION),
    BED_TYPE_DREAM_COMFORT: _jiecang_layout_app(BED_TYPE_DREAM_COMFORT),
    BED_TYPE_SMART_BED_LEA: _jiecang_model_app(BED_TYPE_SMART_BED_LEA, jiecang_profiles.LEA_MODELS, 200),
    BED_TYPE_DREAM_RELAX: _jiecang_model_app(BED_TYPE_DREAM_RELAX, jiecang_profiles.DREAM_RELAX_MODELS, 100),
    BED_TYPE_DUROFLEX_WAVE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_DUROFLEX_WAVE), lambda _data: REQUIRED),
            Question(CONF_HAS_MASSAGE, default=False),
            Question(CONF_HAS_LIGHT, default=False),
        ),
        derive=lambda data: {
            CONF_MOTOR_COUNT: jiecang_profiles.DUROFLEX_LAYOUT_COUNTS.get(
                data.get(CONF_PROTOCOL_VARIANT), 2
            ),
        },
    ),
    BED_TYPE_DREAMOTION_SMART: SetupProfile(
        owns={CONF_MOTOR_COUNT: 4, CONF_HAS_MASSAGE: False,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto",
              CONF_MOTOR_PULSE_DELAY_MS: 300},
    ),
    BED_TYPE_VINDO: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
    ),
    BED_TYPE_LEVA: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(Question(CONF_PRODUCT_TYPE, _leva_models),
                   Question(CONF_PROTOCOL_VARIANT, _leva_receivers)),
        validate=_leva_errors, derive=_leva_settings,
        title=lambda _data: "Leva Bed Remote",
        imports=("profiles.leva",),
    ),
    BED_TYPE_CHEERS_SMART_BUTLER: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: cheers_smart_butler.TAP_MS,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, cheers_smart_butler.PRODUCTS, searchable=True),
            Question(CONF_CHEERS_SMART_BUTLER_RECEIVER, text=True),
        ),
        seed=_cheers_smart_butler_seed,
        validate=_cheers_smart_butler_errors,
        derive=lambda data: {CONF_MOTOR_COUNT: len(profile.motors)} if (
            profile := cheers_smart_butler.profile(data.get(CONF_PRODUCT_TYPE))
        ) is not None else {},
    ),
    **{
        bed_type: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: 2,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: profile.refresh_ms,
            },
            questions=(
                Question(softide_eebb.CONF_SOFTIDE_BED_SIDE, softide_eebb.SIDE_LABELS, "left"),
            ) if profile.side_selectable else (),
        )
        for bed_type, profile in softide_eebb.PROFILES.items()
    },
    BED_TYPE_SOFTIDE_335: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: softide_335.REFRESH_MS,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, softide_335.MODEL_CHOICES, softide_335.DEFAULT_MODEL, searchable=True),
            Question(CONF_PROTOCOL_VARIANT, softide_335.CHOICES),
            Question(CONF_BLE_DEVICE_NAME, text=True),
            Question(
                softide_335.CONF_YOGA, default=False,
                when={
                    "field": CONF_PRODUCT_TYPE,
                    "operator": ConditionOperator.EQ,
                    "value": softide_335.UNLISTED_MODEL,
                },
            ),
        ),
        validate=lambda data: (
            {} if (route := softide_335.route_for_name(data.get(CONF_BLE_DEVICE_NAME)))
            is not None and route == data.get(CONF_PROTOCOL_VARIANT)
            else {CONF_BLE_DEVICE_NAME: "softide_335_name_route"}
        ),
    ),
    BED_TYPE_VISPRING: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: vispring.REFRESH_MS,
        },
    ),
    BED_TYPE_SECRET_MOTIONBED: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: secret_motionbed.REFRESH_MS,
        },
        questions=(Question(CONF_SECRET_MOTIONBED_RECEIVER, text=True),),
        validate=lambda data: (
            {} if secret_motionbed.address_matches(
                data.get(CONF_ADDRESS), data.get(CONF_SECRET_MOTIONBED_RECEIVER),
            )
            else {CONF_SECRET_MOTIONBED_RECEIVER: "secret_motionbed_confirm_receiver"}
        ),
    ),
    BED_TYPE_MOBE_MOTIONBED: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: mobe_motionbed.REFRESH_MS,
        },
    ),
    BED_TYPE_MOK_PLANET: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    # The bed reports its motors and sides when it connects.
    BED_TYPE_SOFASIS_HOME: SetupProfile(
        owns={CONF_MOTOR_COUNT: 1, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_AUPING: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
    ),
    BED_TYPE_EMONS: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, emons.MODELS),
            Question(CONF_EMONS_CONFIRMED_ADDRESS, text=True),
        ),
        derive=lambda data: {CONF_MOTOR_COUNT: 2 if data.get(CONF_PROTOCOL_VARIANT) == "m2" else 3},
        validate=_emons_errors,
    ),
    **{
        bed_type: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: SET_BY_PROFILE,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_DELAY_MS: okin_gateway_apps.REFRESH_MS,
            },
            questions=(Question(CONF_PROTOCOL_VARIANT, okin_gateway_apps.LAYOUT_CHOICES[bed_type]),),
            derive=lambda data, layouts=app.layouts: {
                CONF_MOTOR_COUNT: len(layout.motors)
            } if (layout := layouts.get(data.get(CONF_PROTOCOL_VARIANT))) is not None else {},
        )
        for bed_type, app in okin_gateway_apps.PROFILES.items()
    },
    # The one gateway app with a single layout.
    BED_TYPE_RUF_BETTEN_MOTOR: SetupProfile(
        owns={
            CONF_PROTOCOL_VARIANT: "standard",
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: okin_gateway_apps.REFRESH_MS,
        },
    ),
    BED_TYPE_AI_MATTRESS: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        seed=_sensai_seed, validate=_ai_mattress_errors, imports=("profiles.ai_mattress",),
    ),
    BED_TYPE_SENSAI: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        seed=_sensai_seed, validate=_sensai_errors, imports=("profiles.sensai",),
    ),
    **{
        bed_type: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: motors,
                CONF_HAS_MASSAGE: True,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_COUNT: 1,
                CONF_MOTOR_PULSE_DELAY_MS: lowrider.TAP_MS,
                CONF_PROTOCOL_VARIANT: "auto",
            },
        )
        for bed_type, motors in (
            (BED_TYPE_LOWRIDER, 2), (BED_TYPE_KINGTRONIC, 3), (BED_TYPE_POWER_BOB_PLUS, 2),
        )
    },
    **{
        bed_type: SetupProfile(
            owns={
                CONF_MOTOR_COUNT: motors,
                CONF_HAS_MASSAGE: massage,
                CONF_DISABLE_ANGLE_SENSING: True,
                # A press starts the motor once; no command repeats.
                CONF_MOTOR_PULSE_COUNT: SET_BY_PROFILE,
                CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
                CONF_PROTOCOL_VARIANT: "auto",
            },
        )
        for bed_type, motors, massage in (
            (BED_TYPE_SLEEP_SMARTER, 2, True), (BED_TYPE_LENART_WALL_BED, 1, False),
        )
    },
    BED_TYPE_LUNA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: SET_BY_PROFILE,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, luna.CHOICES),),
        derive=lambda data: {CONF_DISABLE_ANGLE_SENSING: data.get(CONF_PROTOCOL_VARIANT) != luna.Route.AIDI},
    ),
    BED_TYPE_HASTENS: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_PROTOCOL_VARIANT, HASTENS_LAYOUTS),),
        validate=lambda data: (
            {} if data.get(CONF_PROTOCOL_VARIANT) in HASTENS_LAYOUTS
            else {CONF_PROTOCOL_VARIANT: "hastens_model_required"}
        ),
    ),
    BED_TYPE_DAUPHIN: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: dauphin.REFRESH_MS,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, dauphin.MODELS),
            Question(CONF_PROTOCOL_VARIANT, dauphin.ROUTES, lambda _data: None),
        ),
        derive=lambda data: (
            {CONF_MOTOR_COUNT: motors, CONF_HAS_MASSAGE: data.get(CONF_PRODUCT_TYPE) in dauphin.ACCESSORY_MODELS}
            if (motors := dauphin.MOTOR_COUNTS.get(data.get(CONF_PRODUCT_TYPE))) is not None else {}
        ),
    ),
    BED_TYPE_DEWERT_SMART_REMOTE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: dewert_smart_remote.REFRESH_MS,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, dewert_smart_remote.LAYOUT_CHOICES),
            Question(CONF_DEWERT_SMART_REMOTE_RECEIVER, text=True),
            Question(CONF_HAS_LAMP, default=True),
            Question(CONF_HAS_LIGHT, default=True),
        ),
        validate=lambda data: (
            {CONF_PROTOCOL_VARIANT: "invalid_variant_for_bed_type"}
            if data.get(CONF_PROTOCOL_VARIANT) not in dewert_smart_remote.LAYOUTS
            else {} if dewert_smart_remote.confirmed_receiver(
                data.get(CONF_ADDRESS), data.get(CONF_DEWERT_SMART_REMOTE_RECEIVER),
            )
            else {CONF_DEWERT_SMART_REMOTE_RECEIVER: "dewert_smart_remote_confirmation_required"}
        ),
        derive=lambda data: {
            CONF_MOTOR_COUNT: dewert_smart_remote.MOTOR_COUNTS[data[CONF_PROTOCOL_VARIANT]],
        } if data.get(CONF_PROTOCOL_VARIANT) in dewert_smart_remote.MOTOR_COUNTS else {},
    ),
    BED_TYPE_HILDING_ANDERS: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_HILDING_ANDERS_RECEIVER_ADDRESS, text=True),),
        validate=_hilding_anders_errors,
    ),
    BED_TYPE_SHUDA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: 200,
        },
    ),
    BED_TYPE_TALY: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2, CONF_DISABLE_ANGLE_SENSING: True,
            CONF_HAS_MASSAGE: False,
            CONF_PROTOCOL_VARIANT: SET_BY_PROFILE,
        },
        questions=(
            Question(CONF_BLE_DEVICE_NAME, text=True),
            Question(taly_app.CONF_TALY_PIN, default="", text=True, advanced=True),
        ),
        validate=lambda data: {
            **({CONF_BLE_DEVICE_NAME: "taly_invalid_name"}
               if taly_app.identify(data.get(CONF_BLE_DEVICE_NAME)) is None else {}),
            **({taly_app.CONF_TALY_PIN: "taly_invalid_pin"}
               if not taly_app.valid_pin(data.get(taly_app.CONF_TALY_PIN, "")) else {}),
        },
        derive=lambda data: {
            CONF_PROTOCOL_VARIANT: route[0].key
        } if (route := taly_app.identify(data.get(CONF_BLE_DEVICE_NAME))) else {},
        seed=_discovered_name_seed,
        title=lambda _data: "Taly Sleep",
    ),
    BED_TYPE_BEVMARKS: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 200},
        questions=(Question(CONF_PRODUCT_TYPE, _bevmarks_layouts, REQUIRED),),
        validate=lambda data: {} if data.get(CONF_PRODUCT_TYPE) in _bevmarks_layouts(data) else {CONF_PRODUCT_TYPE: "invalid_product_type"},
        derive=_bevmarks_settings, title=lambda _data: "Bevmarks",
        imports=("profiles.bevmarks",),
    ),
    **{
        bed_type: SetupProfile(
            owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
                  CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_COUNT: 1,
                  CONF_MOTOR_PULSE_DELAY_MS: 100},
            title=lambda _data, title=title: title,
        )
        for bed_type, title in (
            (BED_TYPE_MEDELI, "Medeli Smart Bed"),
            (BED_TYPE_LACE_SMART_BED, "Lace Smart Bed"),
        )
    },
    BED_TYPE_LEISI: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0},
        questions=(Question(CONF_PRODUCT_TYPE, _leisi_layouts, REQUIRED),),
        validate=lambda data: {} if data.get(CONF_PRODUCT_TYPE) in leisi.LAYOUTS else {CONF_PRODUCT_TYPE: "invalid_product_type"},
        seed=_leisi_seed, derive=_leisi_settings, title=lambda _data: "蕾丝智慧睡眠V8",
    ),
    BED_TYPE_BEDFLEX: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_COUNT: 1, CONF_MOTOR_PULSE_DELAY_MS: 0, CONF_PROTOCOL_VARIANT: "auto"},
        title=lambda _data: "BedFlex",
    ),
    BED_TYPE_DIAMOND_MATTRESS: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 150},
        questions=(Question(CONF_PRODUCT_TYPE, DIAMOND_MATTRESS_LAYOUTS, REQUIRED),),
        validate=lambda data: {} if data.get(CONF_PRODUCT_TYPE) in DIAMOND_MATTRESS_LAYOUTS else {CONF_PRODUCT_TYPE: "invalid_product_type"},
        derive=lambda data: {CONF_HAS_MASSAGE: data.get(CONF_PRODUCT_TYPE) == AF_DM05},
        title=lambda _data: "Diamond Mattress",
    ),
    BED_TYPE_GHOSTBED: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 200,
              CONF_PROTOCOL_VARIANT: "auto"},
        title=lambda _data: "GhostBed",
    ),
    BED_TYPE_FLEXISPOT: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True,
              CONF_MOTOR_PULSE_DELAY_MS: 200},
        questions=(Question(CONF_PRODUCT_TYPE, _flexispot_models, REQUIRED),),
        validate=lambda data: {} if data.get(CONF_PRODUCT_TYPE) in _flexispot_models(data) else {CONF_PRODUCT_TYPE: "invalid_product_type"},
        derive=_flexispot_settings, title=lambda _data: "Flexispot",
        imports=("profiles.flexispot",),
    ),
    BED_TYPE_LINX: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 3},
        questions=(Question(CONF_PRODUCT_TYPE, _linx_models, "quest"),
                   Question(CONF_PROTOCOL_VARIANT, _linx_transports, "a00a"),
                   Question(CONF_BLE_DEVICE_NAME, text=True)),
        validate=_linx_errors,
        derive=lambda data: {CONF_HAS_MASSAGE: data.get(CONF_PRODUCT_TYPE) == "quest"},
        seed=_discovered_name_seed, title=lambda _data: "Linx",
        imports=("profiles.linx",),
    ),
    BED_TYPE_SYMPHONY_SLEEP: SetupProfile(
        owns={CONF_MOTOR_COUNT: SET_BY_PROFILE, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300},
        questions=(Question(CONF_PRODUCT_TYPE, _symphony_sleep_choices),
                   Question(CONF_PROTOCOL_VARIANT, _symphony_sleep_transports)),
        validate=_symphony_sleep_errors, derive=_symphony_sleep_settings,
        title=lambda _data: "Symphony Sleep",
        imports=("profiles.symphony_sleep",),
    ),
    # Resident's single fixed screen owns its layout and refresh cadence.
    BED_TYPE_COMFORT_ENHANCEMENT3: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, CHOICES_WITH_CODE, REQUIRED),
            Question(REMOTE_CODE, default="", text=True,
                     when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.EQ, "value": "15"}),
        ),
        validate=_apex_errors, derive=_apex_derive,
        title=lambda _data: "Comfort Enhancement 3 / Comfort Plus3",
    ),
    BED_TYPE_ORMATEK_SMARTBED: SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: SET_BY_PROFILE,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 100},
        questions=(
            Question(CONF_PROTOCOL_VARIANT, ormatek_smartbed.CHOICES_WITH_CODE, REQUIRED),
            Question(ormatek_smartbed.REMOTE_CODE, default="", text=True,
                     when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.EQ,
                           "value": ormatek_smartbed.CODE_ENTRY}),
        ),
        validate=_ormatek_smartbed_errors, derive=_ormatek_smartbed_derive,
        title=lambda _data: "OrmatekSmartBed",
    ),
    BED_TYPE_RESIDENT: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: "auto",
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
    ),
    BED_TYPE_FLEXSTEEL_PULSE: SetupProfile(
        owns={
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _flexsteel_models, REQUIRED),
            Question(
                CONF_PRODUCT_TYPE, {"single": "Single seat", "loveseat": "Loveseat", "sofa": "Sofa"},
                "single",
                when={"field": CONF_PROTOCOL_VARIANT, "operator": ConditionOperator.IN,
                      "value": ["audio", "rush", "sofa_okin", "ashley", "ashley_s",
                                "dot_air", "yoga", "yoga_5", "kuka"]},
            ),
        ),
        seed=_flexsteel_seed,
        derive=_flexsteel_settings,
    ),
    BED_TYPE_CALMA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 4,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
    ),
    BED_TYPE_DANDY_HOME: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
        },
        questions=(
            Question(
                CONF_DANDY_HOME_CONFIRMED_ADDRESS,
                lambda data: {
                    "unconfirmed": "I haven’t confirmed this receiver",
                    data.get(CONF_ADDRESS) or "": "DANDY HOME already controls this receiver",
                },
                "unconfirmed",
            ),
        ),
        validate=_dandy_home_errors,
        imports=("profiles.dandy_home",),
    ),
    **{
        f"{BED_TYPE_SMARTOFFICE}:{variant}": SetupProfile(
            owns={
                CONF_MOTOR_COUNT: count,
                CONF_HAS_MASSAGE: False,
                CONF_DISABLE_ANGLE_SENSING: True,
                CONF_MOTOR_PULSE_COUNT: 1,
                CONF_MOTOR_PULSE_DELAY_MS: 100,
                CONF_PROTOCOL_VARIANT: variant,
            },
            questions=(Question(
                CONF_BLE_DEVICE_NAME, text=True,
                default=lambda data: data.get(CONF_ADDRESS, REQUIRED),
            ),) if variant == "shared" else (),
            seed=_discovered_name_seed,
            normalize=(
                lambda data, answers: {CONF_BLE_DEVICE_NAME: data.get(CONF_ADDRESS), **data, **answers}
            ) if variant == "shared" else None,
            validate=(
                lambda data: {}
                if isinstance(name := data.get(CONF_BLE_DEVICE_NAME), str) and name.strip()
                else {CONF_BLE_DEVICE_NAME: "smartoffice_target_required"}
            ) if variant == "shared" else None,
            title=lambda _data: "OKIN SmartOffice",
        )
        for variant, count in smartoffice.MOTOR_COUNTS.items()
    },
    BED_TYPE_EASY_REST: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_PROTOCOL_VARIANT: VARIANT_AUTO,
            CONF_MOTOR_PULSE_COUNT: 2,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        title=lambda _data: "Easy Rest",
    ),
    BED_TYPE_STAREEP: _asking(
        BED_TYPE_STAREEP,
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 1,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
        },
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_STAREEP), REQUIRED),
            Question(
                CONF_STAREEP_APP_PROFILE, stareep_106.APP_CHOICES, stareep_106.GLOBAL,
                when={
                    "field": CONF_PROTOCOL_VARIANT,
                    "operator": ConditionOperator.IN,
                    "value": [model for model in stareep_app.CHOICES if model != stareep_app.THERMAL_MODEL],
                },
            ),
            Question(
                CONF_STAREEP_RECEIVER,
                lambda data: {data[CONF_ADDRESS]: "Yes, this address controls one standalone bed in Stareep"},
                REQUIRED,
            ),
        ),
        seed=_stareep_seed,
        normalize=_stareep_selection,
        validate=_stareep_errors,
        title=_stareep_title,
        derive=lambda data: {
            CONF_MOTOR_COUNT: 4 if data.get(CONF_PROTOCOL_VARIANT) in stareep_app.FI_EXTRA_MOTORS else 2,
        },
    ),
    BED_TYPE_BANVILLE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: banville_app.REFRESH_MS,
        },
        questions=(Question(
            CONF_PROTOCOL_VARIANT, _routes(BED_TYPE_BANVILLE), REQUIRED,
        ),),
        derive=_banville_settings,
        title=lambda _data: "BANVILLE SMART CONTROL",
    ),
    BED_TYPE_HARLEQUIN: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
        questions=(Question(
            CONF_PROTOCOL_VARIANT,
            lambda _data: get_variants_for_bed_type(BED_TYPE_HARLEQUIN) or {},
            REQUIRED,
        ),),
    ),
    BED_TYPE_SLEEPTONE: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 3,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: sleeptone.TICK_MS,
        },
        questions=(Question(
            CONF_PROTOCOL_VARIANT, sleeptone.CHOICES,
            lambda data: sleeptone.route_for_name(data.get(CONF_BLE_DEVICE_NAME)) or REQUIRED,
        ),),
        derive=lambda _data: {CONF_HAS_LIGHT: True},
        seed=_sleeptone_seed,
        title=lambda _data: "Sleeptone S5000",
    ),
    BED_TYPE_SLEEPTIME: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,  # Generic fallback; these layouts declare their own axes.
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: 300,
        },
        questions=(Question(CONF_PROTOCOL_VARIANT, _sleeptime_selectors, _sleeptime_default),),
        seed=_sleeptime_seed,
        title=lambda _data: "Sleeptime Australia",
        imports=("profiles.sleeptime",),
    ),
    "mattresspoint": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_MOTOR_PULSE_DELAY_MS: 300},
        questions=(Question(CONF_PROTOCOL_VARIANT,
                            lambda _data: {"BOX2422": "BOX2422", "BOX2442": "BOX2442"},
                            lambda _data: vol.UNDEFINED),),
        seed=_mattresspoint_seed,
        title=lambda _data: "MattressPoint control box",
        imports=("profiles.mattresspoint",),
    ),
    "powersbedding": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto",
              CONF_MOTOR_PULSE_DELAY_MS: 100},
        title=lambda _data: "PowersBedding",
    ),
    "hestia_motion": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto",
              CONF_MOTOR_PULSE_DELAY_MS: 100},
        title=lambda _data: "Hestia Motion",
    ),
    "ultramatic_smart_bed": SetupProfile(
        owns={CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: True,
              CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: "auto",
              CONF_MOTOR_PULSE_DELAY_MS: 300},
        questions=(Question(CONF_CB24_BED_SELECTION, {0: "Both", 1: "Left", 2: "Right"}, 0),),
        title=lambda _data: "Ultramatic Smart Bed",
    ),
    # AdjustableM5X4's saved command selector and transport. A shared UART is
    # no app identity.
    BED_TYPE_STARCODE_ABM5_4: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
        },
        questions=(
            # Both follow the bed by default; they are for a bed that answers wrongly.
            Question(CONF_STARCODE_COMMAND_SELECTOR, _starcode_selectors, "none", advanced=True),
            Question(
                CONF_STARCODE_TRANSPORT_SELECTOR, _STARCODE_TRANSPORTS, "auto", advanced=True
            ),
        ),
        normalize=_starcode_app_normalize,
        validate=_starcode_app_errors,
        check=_starcode_app_check,
        seed=_discovered_name_seed,
        title=lambda _data: "AdjustableM5X4",
    ),
    # The bedding class the exact Bluetooth name selects, and the lifts it
    # drives; a lift is another config entry.
    BED_TYPE_STARCODE_M5X5: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: False,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
            CONF_PROTOCOL_VARIANT: SET_BY_PROFILE,
        },
        questions=(_EXACT_NAME, Question(CONF_STARCODE_M5X5_PROFILE, _STARCODE_CLASSES), _LIFTS),
        validate=_m5x5_errors,
        check=_lift_check,
        title=lambda _data: "AdjustableM5X5",
        imports=_LIFT_IMPORTS,
    ),
    BED_TYPE_STARCODE_M1X12: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: True,
            CONF_DISABLE_ANGLE_SENSING: False,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
            CONF_PROTOCOL_VARIANT: SET_BY_PROFILE,
        },
        questions=(_EXACT_NAME, Question(CONF_STARCODE_M1X12_PROFILE, _STARCODE_CLASSES), _LIFTS),
        validate=_m1x12_errors,
        check=_lift_check,
        derive=lambda _data: _NO_PULSE_CHOICE,
        title=lambda _data: "Adjustable Comfort M1X12",
        imports=_LIFT_IMPORTS,
    ),
    BED_TYPE_SLEEP_SPA: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_HAS_MASSAGE: SET_BY_PROFILE,
            CONF_MOTOR_PULSE_DELAY_MS: 100,
            CONF_DISABLE_ANGLE_SENSING: False,
        },
        questions=(
            _EXACT_NAME,
            Question(CONF_PRODUCT_TYPE, sleep_spa.PRODUCTS, REQUIRED),
            Question(CONF_PROTOCOL_VARIANT, sleep_spa.VARIANTS, "auto", advanced=True),
        ),
        validate=_sleep_spa_errors,
        derive=lambda data: {
            CONF_MOTOR_COUNT: sleep_spa.motor_count(
                sleep_spa.saved_receiver(data.get(CONF_BLE_DEVICE_NAME)), data[CONF_PRODUCT_TYPE],
            ),
            CONF_HAS_MASSAGE: bool(
                (receiver := sleep_spa.saved_receiver(data.get(CONF_BLE_DEVICE_NAME)))
                and (receiver.cb25 or receiver.value == "cb37_common" and data[CONF_PRODUCT_TYPE] == "s5000")
            ),
            CONF_BLE_DEVICE_NAME: data[CONF_BLE_DEVICE_NAME].strip(),
        },
        title=lambda data: (
            sleep_spa.HISTORICAL_LABEL
            if data.get(CONF_PROTOCOL_VARIANT) == sleep_spa.HISTORICAL_VARIANT
            else sleep_spa.CURRENT_LABEL
        ),
    ),
    # An ELEVATE may itself be the main of AdjustableM5X5 lifts.
    **{
        key: _asking(key, questions=(_LIFTS,), check=_lift_check, imports=_LIFT_IMPORTS)
        for key in (BED_TYPE_STAR_ELEVATE, f"{BED_TYPE_STAR_ELEVATE}:{STAR_ELEVATE_VARIANT_M1X12}")
    },
    # The app's bed or chair, its optional controls, reversals and the eight
    # memory names. Shared advertisements do not identify the app.
    BED_TYPE_CARESSE_LIMOSS: _limoss_keyboard("Caresse (Limoss)", CONF_REVERSE_MOTORS[:2]),
    # The two apps run beds alike. Their chair keys move different parts.
    BED_TYPE_STAWETT_REMOTE: _limoss_keyboard(
        "stawett Remote and PM Control", CONF_REVERSE_MOTORS,
        {"bed": "Bed", "chair": "Chair (stawett Remote)", "pm_control_chair": "Chair (PM Control)"},
    ),
    BED_TYPE_FSM_RELAX: SetupProfile(
        owns={
            CONF_MOTOR_COUNT: SET_BY_PROFILE,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_DELAY_MS: SET_BY_PROFILE,
            CONF_PROTOCOL_VARIANT: SET_BY_PROFILE,
        },
        questions=(
            Question(CONF_PRODUCT_TYPE, PRODUCT_TYPES, "chair"),
            Question(CONF_HAS_LIGHT, default=HAS_LIGHT_DEFAULTS[BED_TYPE_FSM_RELAX]),
            Question(CONF_HAS_MASSAGE, default=False),
            *(Question(key, default=False) for key in CONF_REVERSE_MOTORS),
            Question(CONF_FSM_RELAX_MEMORY_NAMES, default=[""] * 8, text=True, multiple=True),
        ),
        validate=partial(_limoss_keyboard_errors, error_key="fsm_relax_invalid"),
        title=lambda _data: "FSM Relax",
        imports=("beds.fsm_relax.controller",),
    ),
    # Each app's exact layout, chosen from its own list.
    **{
        bed_type: _app_layout_profile(bed_type)
        for bed_type in sorted(KEESON_LAYOUT_APP_BED_TYPES | {"ergomotion_4", "scott_living"})
    },
    # Standard OCTO Smart Control's PIN, and an explicit motor layout over the
    # advertised one. A route without an app step asks these in its final settings.
    BED_TYPE_COSYWORLD: _asking(
        BED_TYPE_COSYWORLD,
        questions=(Question(CONF_OCTO_PIN, default=DEFAULT_OCTO_PIN, text=True),),
        owns={**_BASE[BED_TYPE_COSYWORLD].owns, CONF_MOTOR_COUNT: 2, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True, CONF_PROTOCOL_VARIANT: VARIANT_AUTO, CONF_MOTOR_PULSE_DELAY_MS: COSYWORLD_PROFILE.refresh_ms},
        normalize=_octo_normalize,
        validate=_octo_errors,
        title=lambda _data: "Cosyworld Smart Control",
    ),
    BED_TYPE_OCTO: _asking(
        BED_TYPE_OCTO,
        questions=(
            Question(CONF_OCTO_PIN, default=DEFAULT_OCTO_PIN, text=True),
            Question(CONF_OCTO_MOTOR_COUNT_OVERRIDE, _OCTO_MOTOR_OVERRIDES, "auto"),
        ),
        normalize=_octo_normalize,
        validate=_octo_errors,
    ),
    "smartbed": _asking(
        "smartbed",
        owns={CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        # The receiver is asked with the answers that depend on it: the motor
        # counts it takes, and the side only a CB24AB receiver has.
        questions=(
            Question(CONF_PROTOCOL_VARIANT, _smartbed_receivers, VARIANT_AUTO),
            Question(CONF_MOTOR_COUNT, {2: "2", 3: "3", 4: "4", 5: "5"}, 2),
            Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True),
            Question(CONF_CB24_BED_SELECTION, _CB24_SIDES, CB24_BED_SELECTION_DEFAULT, when={"field": CONF_PROTOCOL_VARIANT, "value": "cb24_ab"}),
        ),
        derive=lambda _data: _NO_PULSE_CHOICE,
        title=lambda _data: "SmartBed",
        normalize=_smartbed_normalize,
        validate=_smartbed_errors,
    ),
    # The exact Bluetooth name selects MotoMotion's panel and its independent
    # feature flags; the app's own controls replace massage and angle sensing.
    "bedgear": _asking(
        "bedgear",
        owns={**_BASE["bedgear"].owns, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True),),
        validate=_bedgear_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_motion_bed_seed,
        title=lambda _data: "Bedgear",
    ),
    BED_TYPE_ADJUSTABLE_LIFT_BED: _asking(
        BED_TYPE_ADJUSTABLE_LIFT_BED,
        owns={
            **_BASE[BED_TYPE_ADJUSTABLE_LIFT_BED].owns,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(
            Question(CONF_ADJUSTABLE_LIFT_BED_RECEIVER, text=True),
            Question(CONF_BLE_DEVICE_NAME, text=True),
        ),
        imports=("profiles.adjustable_lift_bed",),
        validate=_adjustable_lift_bed_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
    ),
    BED_TYPE_ERGOBED: _asking(
        BED_TYPE_ERGOBED,
        owns={
            **_BASE[BED_TYPE_ERGOBED].owns,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        validate=_ergobed_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_ergobed_seed,
        title=lambda _data: "ErgoBed Control",
    ),
    BED_TYPE_VIVASLEEP: _asking(
        BED_TYPE_VIVASLEEP,
        owns={**_BASE[BED_TYPE_VIVASLEEP].owns, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        validate=_vivasleep_errors,
        imports=("profiles.vivasleep",),
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_ergobed_seed,
        title=lambda _data: "VivaSleep",
    ),
    BED_TYPE_HOLLYWOOD_DREAMS: _asking(
        BED_TYPE_HOLLYWOOD_DREAMS,
        owns={**_BASE[BED_TYPE_HOLLYWOOD_DREAMS].owns, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_BLE_DEVICE_NAME, default="", text=True),),
        validate=_hollywood_dreams_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_ergobed_seed,
        title=lambda _data: "Dreams by Hollywood",
    ),
    BED_TYPE_MOODBASE: _asking(
        BED_TYPE_MOODBASE,
        owns={**_BASE[BED_TYPE_MOODBASE].owns, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True),),
        validate=_moodbase_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_motion_bed_seed,
        title=lambda _data: "MoodBase",
    ),
    "l2motion": _asking(
        "l2motion",
        owns={**_BASE["l2motion"].owns, CONF_HAS_MASSAGE: False, CONF_DISABLE_ANGLE_SENSING: True},
        questions=(Question(CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True),),
        validate=_l2motion_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_motion_bed_seed,
        title=lambda _data: "L2 Motion",
    ),
    BED_TYPE_MOTOMOTION: _asking(
        BED_TYPE_MOTOMOTION,
        owns={
            **_BASE[BED_TYPE_MOTOMOTION].owns,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
        },
        questions=(
            Question(
                CONF_BLE_DEVICE_NAME, default=lambda data: data.get(CONF_NAME, ""), text=True
            ),
        ),
        validate=_motomotion_errors,
        derive=lambda _data: _NO_PULSE_CHOICE,
        seed=_motion_bed_seed,
        title=lambda _data: "MotoMotion",
    ),
}


def setup_profile(
    bed_type: str | None, variant: str | None = None, app: str | None = None
) -> SetupProfile | None:
    """Return the most specific declaration for a route, or None."""
    if not bed_type:
        return None
    keys = []
    if variant is not None and app is not None:
        keys.append(f"{bed_type}:{variant}@{app}")
    if variant is not None:
        keys.append(f"{bed_type}:{variant}")
    if app is not None:
        keys.append(f"{bed_type}@{app}")
    keys.append(bed_type)
    return next((SETUP_PROFILES[key] for key in keys if key in SETUP_PROFILES), None)


def setup_profile_for(data: Mapping[str, Any]) -> SetupProfile | None:
    """Return the declaration for staged or saved setup data."""
    from .profile_id import app_profile_key

    bed_type = data.get(CONF_BED_TYPE)
    if not isinstance(bed_type, str):
        return None
    variant = data.get(CONF_PROTOCOL_VARIANT)
    variant = variant if isinstance(variant, str) else None
    if bed_type == BED_TYPE_SLEEP_ASSIST_PRO:
        # The Bluetooth ID selects the receiver independently of the saved remote layout.
        variant = sleep_assist_pro_app.route_for_id(data.get(CONF_BLE_DEVICE_NAME))
    key = app_profile_key(bed_type, variant)
    app = data.get(key) if key is not None else None
    return setup_profile(bed_type, variant, app if isinstance(app, str) else None)


async def async_import_profile(hass: HomeAssistant, profile: SetupProfile | None) -> None:
    """Import the modules ``profile``'s callbacks read, off the event loop."""
    if profile is not None and profile.imports:
        await async_import_modules(hass, *profile.imports)


def profile_massage(data: Mapping[str, Any]) -> bool | None:
    """Return the massage a saved route's profile settles, or None if it leaves it open.

    This is the value setup and Configure save for the profile, from its fixed
    owned fields and what it derives from the saved answers. Data the profile
    cannot read, such as an unknown handset, settles nothing.
    """
    profile = setup_profile_for(data)
    if profile is None:
        return None
    try:
        massage = profile.settled(data).get(CONF_HAS_MASSAGE)
    except KeyError, ValueError:
        return None
    return massage if isinstance(massage, bool) else None


def owned_fields(bed_type: str | None, variant: str | None) -> frozenset[str]:
    """Return the generic fields no generic form shows for this route."""
    profile = setup_profile(bed_type, variant)
    return profile.hidden() if profile is not None else frozenset()
