"""Config flow for Adjustable Bed integration."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import dataclasses
import logging
import sys
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Mapping,
)
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Any, Final, Literal, cast

import voluptuous as vol
from homeassistant.components import bluetooth
from homeassistant.components.bluetooth import (
    BluetoothServiceInfoBleak,
)
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.config_entries import (
    SOURCE_IGNORE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithConfigEntry,
)
from homeassistant.const import CONF_ADDRESS, CONF_NAME
from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType, section
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.field_visibility import (
    ConditionOperator,
    ConditionValue,
    FieldCondition,
    is_field_visible,
)
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    Selector,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.helpers.translation import async_get_translations
from homeassistant.loader import IntegrationNotFound, async_get_integration
from homeassistant.setup import async_setup_component

from .adapter import (
    discover_services,
    find_service_info_by_address,
    get_discovered_service_info,
    read_ble_device_info,
)
from .address_lock import async_get_connect_lock
from .app_families import (
    APP_FAMILIES,
    CUSTOMATIC_FAMILY,
    FAMILY_ROW_SEPARATOR,
    FAMILY_STEP_ROUTES,
    GUIDED_FAMILIES,
    JENSEN_FAMILY,
    JIECANG_FAMILY,
    JORDANS_FAMILY,
    KEESON_FAMILY,
    LEGGETT_FAMILY,
    LIMOSS_FAMILY,
    LOGICDATA_FAMILY,
    MALOUF_FAMILY,
    OKIN_FAMILY,
    REMACRO_FAMILY,
    REMOVED,
    REVERIE_FAMILY,
    RICHMAT_FAMILY,
    SLEEP_NUMBER_FAMILY,
    SLEEPYS_FAMILY,
    SOLACE_FAMILY,
    STARCODE_FAMILY,
    VIBRADORM_FAMILY,
    Answer,
    AppFamily,
    Form,
    Then,
    Visit,
    answer_family,
    family_row_label,
    question_family,
    row_family,
    shown_row,
)
from .app_profiles import (
    foreign_settings,
    hidden_generic_fields,
    is_per_side_variant,
    per_side_profile,
)
from .bed_traits import (
    asks_massage,
    bed_traits,
    bed_type_has_position_feedback,
    connection_mode_is_fixed,
    default_connection_mode,
    passive_position_reconciliation_default_enabled,
    reads_positions,
    store_read_positions,
    supports_passive_position_reconciliation,
)
from .beds.homelink import setup as homelink
from .beds.ibedflex.code import CodeStatus, async_check_code
from .beds.kaidi.metadata import add_kaidi_entry_metadata, resolve_kaidi_advertisement
from .beds.linak.support import claimed_support_entries, support_selection_valid
from .beds.octo.auth import OctoPinStatus, async_verify_octo_pin
from .beds.proxy_write import close_proxy_link, proxy_disconnect_confirmation
from .beds.remacro.discovery import remacro_entry_problem, remacro_manufacturer_data
from .beds.remacro.protocol import add_remacro_model, app_for_variant
from .beds.richmat_classic.profiles import APP_NAMES as RICHMAT_CLASSIC_APP_NAMES
from .bluetooth_bond import (
    BondRemovalResult,
    BondSelectionStatus,
    LocalBondInventory,
    LocalBondRecord,
    async_read_local_bonds,
    async_remove_local_bond,
    select_local_bond,
)
from .bluetooth_freshness import (
    ADVERTISEMENT_WAIT_SECONDS,
    AdvertisementEvidence,
    FreshnessStatus,
    async_gate_connection,
    async_wait_for_advertisement,
)
from .bluetooth_transport import (
    ConnectionPath,
    FreshProxyBleakClient,
    PathPrediction,
    TransportClass,
    advertised_local_name,
    async_clear_proxy_gatt_cache,
    async_connection_paths,
    async_describe_actual,
    async_describe_prediction,
    async_last_advertised_local_name,
    async_last_advertised_name,
    async_path_for_source,
    async_predict_path,
    async_prepare_fresh_proxy_gatt,
    client_source,
    client_uses_esphome_proxy,
    esphome_backend,
    is_esphome_proxy_path,
    require_fresh_proxy_device,
    require_fresh_proxy_reconnect,
)
from .bond_verification import (
    CONF_BLE_BOND_CONTEXT,
    BondEvidence,
    BondOwner,
    BondVerificationStatus,
    async_verify_authenticated_access,
    async_verify_native_bond,
    bond_owner_from_entry,
    build_bond_context,
)
from .const import (
    ADAPTER_AUTO,
    ALYA_LAYOUTS,
    APP_PROFILE_DR_OZ,
    AUTOMATIC_LABEL,
    BED_TYPE_ADAPTIQ,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_AEROFLEX,
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_AIRELOOM_ADAPT,
    BED_TYPE_AIRELOOM_REMOTE,
    BED_TYPE_AIRWAVY,
    BED_TYPE_ALYA,
    BED_TYPE_AMBIENT,
    BED_TYPE_AMINACH,
    BED_TYPE_AMINACH_BASIC,
    BED_TYPE_AMINACH_CONTROL,
    BED_TYPE_ATLAS_LIFT,
    BED_TYPE_AUPING,
    BED_TYPE_AUTO_PILOT_2,
    BED_TYPE_AVANTI_MOTION,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_AXIS,
    BED_TYPE_BANVILLE,
    BED_TYPE_BEDSENSE,
    BED_TYPE_BEDTECH,
    BED_TYPE_BEST_MATTRESS_POWER,
    BED_TYPE_BETTERLIVING2,
    BED_TYPE_BEYOND_SLEEP,
    BED_TYPE_BEYOSA,
    BED_TYPE_BOBPOWERBASE,
    BED_TYPE_CALMA,
    BED_TYPE_CARESSE_LIMOSS,
    BED_TYPE_CHEERS_SMART_BED,
    BED_TYPE_CHEERS_SMART_BUTLER,
    BED_TYPE_CHEERS_Z_SERIES,
    BED_TYPE_CNZXA,
    BED_TYPE_COMFORT_BED,
    BED_TYPE_COMFORT_ENHANCEMENT3,
    BED_TYPE_COMFORTBASE_ORE,
    BED_TYPE_COMFYDS,
    BED_TYPE_COSYWORLD,
    BED_TYPE_CUSTOMATIC_CLARITY,
    BED_TYPE_CUSTOMATIC_JEROMES,
    BED_TYPE_CUSTOMATIC_REMEDY,
    BED_TYPE_DANDY_HOME,
    BED_TYPE_DAUPHIN,
    BED_TYPE_DEWERT_SMART_REMOTE,
    BED_TYPE_DIAGNOSTIC,
    BED_TYPE_DIAMOND_MATTRESS,
    BED_TYPE_DORSAL,
    BED_TYPE_DOUBLESLEEP,
    BED_TYPE_DREAM_COMFORT,
    BED_TYPE_DREAM_MOTION,
    BED_TYPE_DREAM_RELAX,
    BED_TYPE_DUNLOPILLO_OFFLINE,
    BED_TYPE_DUROFLEX_WAVE,
    BED_TYPE_EASY_REST,
    BED_TYPE_EASYCTRL,
    BED_TYPE_ELECTROBED,
    BED_TYPE_EMONS,
    BED_TYPE_ENSO2,
    BED_TYPE_ERGO_WELLNESS,
    BED_TYPE_ERGOBED,
    BED_TYPE_ERGOBQ,
    BED_TYPE_ERGOGUEST,
    BED_TYPE_ERGOMOTION_SYNC,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_FANGCHUIBO,
    BED_TYPE_FLEXSTEEL_PULSE,
    BED_TYPE_FLEXX_LINK,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_GALAXY,
    BED_TYPE_GHOSTBED_TOPPER,
    BED_TYPE_GMCONTROL,
    BED_TYPE_GMMOTOR,
    BED_TYPE_GMMOTORS_302,
    BED_TYPE_GOODVIBE,
    BED_TYPE_HARLEQUIN,
    BED_TYPE_HASTENS,
    BED_TYPE_HILDING_ANDERS,
    BED_TYPE_HJBED,
    BED_TYPE_HOLLYWOOD_DREAMS,
    BED_TYPE_HOMELINK,
    BED_TYPE_IBEDFLEX,
    BED_TYPE_ICTRL_B1,
    BED_TYPE_IFIT,
    BED_TYPE_IFIT_TRANSFORMER,
    BED_TYPE_INNOVA_SLEEP,
    BED_TYPE_INTEX,
    BED_TYPE_ISLEEP,
    BED_TYPE_JD_JINGZAO,
    BED_TYPE_JENSEN,
    BED_TYPE_JEROME_ADJUSTABLE_BASE,
    BED_TYPE_JEROME_C3,
    BED_TYPE_JIECANG_APP,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_KING_CARE,
    BED_TYPE_KINGTRONIC,
    BED_TYPE_KOMFYD,
    BED_TYPE_KOMFYD_SEATING,
    BED_TYPE_LACE_SMART_BED,
    BED_TYPE_LANGJUE,
    BED_TYPE_LATTOFLEX,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_LP_LEGACY,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LEGGETT_WILINKE,
    BED_TYPE_LEISI,
    BED_TYPE_LENART_WALL_BED,
    BED_TYPE_LEVA,
    BED_TYPE_LIKIMIO,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LINAK,
    BED_TYPE_LOGICDATA_AIR_PUMP,
    BED_TYPE_LOWRIDER,
    BED_TYPE_LP_COMFORT,
    BED_TYPE_LUFFABENZPRO3,
    BED_TYPE_LUNA,
    BED_TYPE_M_FIRM_900,
    BED_TYPE_M_MOTION,
    BED_TYPE_MALOUF_APP,
    BED_TYPE_MASSAGE_MATTRESS,
    BED_TYPE_MATTRESS1ST,
    BED_TYPE_MEDELI,
    BED_TYPE_MEMBERS_MARK,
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
    BED_TYPE_MOTIONFLEX,
    BED_TYPE_MOTOMOTION,
    BED_TYPE_MOTOSLEEP,
    BED_TYPE_MOVITA,
    BED_TYPE_MPE_V2,
    BED_TYPE_MYISENSE,
    BED_TYPE_MYISENSE_PUMP,
    BED_TYPE_MYSIDE,
    BED_TYPE_N32_MOTION_BED,
    BED_TYPE_NEOMOTION,
    BED_TYPE_NEUMA,
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_NOWSLEEP,
    BED_TYPE_OCTO,
    BED_TYPE_OKIMIKI,
    BED_TYPE_OKIN_7BYTE,
    BED_TYPE_OKIN_64BIT,
    BED_TYPE_OKIN_CB35,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_HANDLE,
    BED_TYPE_OKIN_NORDIC,
    BED_TYPE_OKIN_ORE,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_ORMATEK_SMARTBED,
    BED_TYPE_ORTHO_TITAN_10,
    BED_TYPE_PMT,
    BED_TYPE_POSH_LAVISH,
    BED_TYPE_POWER_BOB_PLUS,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_PURELY_SLEEP,
    BED_TYPE_PURPLE_POWERBASE,
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_QPLUS_APP,
    BED_TYPE_REMACRO,
    BED_TYPE_RESIDENT,
    BED_TYPE_RESTFUL,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_REVERIE_PAIRLINK,
    BED_TYPE_REVERIE_REMOTE,
    BED_TYPE_RICHMAT,
    BED_TYPE_RICHMAT_APP,
    BED_TYPE_RICHMAT_APP_SLEEP,
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    BED_TYPE_RICHMAT_EASY_REST,
    BED_TYPE_RICHMAT_THOMAS,
    BED_TYPE_RIZE,
    BED_TYPE_RIZE_AVIADA,
    BED_TYPE_RIZE_CLARITY_II,
    BED_TYPE_RIZE_CONTEMPO_III,
    BED_TYPE_RIZE_REMEDY_II,
    BED_TYPE_RONCO_MOTION,
    BED_TYPE_RUF_BETTEN,
    BED_TYPE_SAATVA_SOLAIRE,
    BED_TYPE_SEALY_SMART_LIFE,
    BED_TYPE_SECRET_MOTIONBED,
    BED_TYPE_SENSAI,
    BED_TYPE_SERTA_MOTION_SIGNATURE,
    BED_TYPE_SHERWOOD,
    BED_TYPE_SHUS,
    BED_TYPE_SIMMONS,
    BED_TYPE_SIMMONS_BLUE,
    BED_TYPE_SIMMONS_PLUS,
    BED_TYPE_SKYE_NIGHTSTAND,
    BED_TYPE_SLEEP_ASSIST_PRO,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPTIME,
    BED_TYPE_SLEEPTONE,
    BED_TYPE_SLEEPTRACKER,
    BED_TYPE_SLEEPYQ,
    BED_TYPE_SMART_AIR_BED,
    BED_TYPE_SMART_BED_LEA,
    BED_TYPE_SMART_MATTRESS_PRO,
    BED_TYPE_SMARTLIFE,
    BED_TYPE_SMARTOFFICE,
    BED_TYPE_SOFASIS_HOME,
    BED_TYPE_SOFTIDE_335,
    BED_TYPE_SOLACE,
    BED_TYPE_SS_SLEEP,
    BED_TYPE_STAGEHANDS,
    BED_TYPE_STARCODE_ABM5_4,
    BED_TYPE_STARCODE_M5X5,
    BED_TYPE_STAREEP,
    BED_TYPE_STAWETT_REMOTE,
    BED_TYPE_SUTA,
    BED_TYPE_SVANE,
    BED_TYPE_TEC_MOON,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_TITAN_ENSO,
    BED_TYPE_TRUEMOTION,
    BED_TYPE_TSI_RFP,
    BED_TYPE_VIBRADORM,
    BED_TYPE_VIBRADORM_APP,
    BED_TYPE_VIBRASONIC,
    BED_TYPE_VINDO,
    BED_TYPE_VISPRING,
    BED_TYPE_VITAPUR_RISEPRO,
    BED_TYPE_VIVASLEEP,
    BED_TYPE_VMATBASIC,
    BED_TYPE_WHALE_SLEEP,
    BED_TYPE_XPBASE,
    BED_TYPE_ZINUS,
    BED_TYPE_ZSERIES,
    BEYOND_SLEEP_BED_TYPES,
    CONF_ADJUSTABLE_LIFT_BED_RECEIVER,
    CONF_BACK_MAX_ANGLE,
    CONF_BED_TYPE,
    CONF_BLE_BOND_ATTEMPTED_SOURCE,
    CONF_BLE_BOND_ESTABLISHED,
    CONF_BLE_BOND_MARKER_UNRELIABLE,
    CONF_BLE_DEVICE_NAME,
    CONF_CHEERS_SMART_BUTLER_RECEIVER,
    CONF_COMFORTBASE_ORE_RECEIVER,
    CONF_CONNECTION_MODE,
    CONF_DANDY_HOME_CONFIRMED_ADDRESS,
    CONF_DEWERT_SMART_REMOTE_RECEIVER,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_DISABLE_DISCOVERY,
    CONF_EMONS_CONFIRMED_ADDRESS,
    CONF_ERGO_WELLNESS_BED_ID,
    CONF_FURNIMOVE_REMOTE,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_HASTENS_RECEIVER_ADDRESS,
    CONF_HILDING_ANDERS_RECEIVER_ADDRESS,
    CONF_IDLE_DISCONNECT_SECONDS,
    CONF_JD_JINGZAO_RECEIVER,
    CONF_JENSEN_PIN,
    CONF_JIECANG_APP_PROFILE,
    CONF_JIECANG_APP_TRANSPORT,
    CONF_KAIDI_RESOLVED_VARIANT,
    CONF_LATTOFLEX_RECEIVER,
    CONF_LEGGETT_APP_PROFILE,
    CONF_LEGGETT_GEN2_PRODUCT_ID,
    CONF_LEGGETT_GEN2_SPLIT_HEAD,
    CONF_LEGS_MAX_ANGLE,
    CONF_LIMOSS_REMOTE_STATE,
    CONF_LIMOSS_REMOTE_THEME,
    CONF_LINAK_LA10,
    CONF_LINAK_SUPPORT_ENTRY,
    CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS,
    CONF_MALOUF_APP_PROFILE,
    CONF_MORPHEUS_RECEIVER,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_MOTOR_PULSE_USER_SET,
    CONF_OCTO_MOTOR_COUNT_OVERRIDE,
    CONF_OCTO_PIN,
    CONF_OKIN_COWAY_CONFIRMED_ADDRESS,
    CONF_OKIN_GATEWAY_RECEIVER,
    CONF_OKIN_REMOTE_BTS_RECEIVER,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MODE,
    CONF_PAIRLINK_HOME_ID,
    CONF_PAIRLINK_HOST_SOURCE,
    CONF_PAIRLINK_PASSWORD_HEX,
    CONF_PAIRLINK_PASSWORD_TEXT,
    CONF_PAIRLINK_ROLE,
    CONF_PASSIVE_POSITION_RECONCILIATION,
    CONF_PREFERRED_ADAPTER,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_QMS_TRIMIX_RECEIVER,
    CONF_READ_POSITIONS,
    CONF_REVERSE_MOTORS,
    CONF_RICHMAT_CLASSIC_THIRD_SERVICE,
    CONF_RIZE_AVIADA_RECEIVER,
    CONF_RMCONTROL_PRODUCT,
    CONF_SECRET_MOTIONBED_RECEIVER,
    CONF_STARCODE_LIFT_ENTRIES,
    CONF_STARCODE_M1X12_PROFILE,
    CONF_STARCODE_M5X5_PROFILE,
    CONF_STARCODE_TRANSPORT_SELECTOR,
    CONF_STAREEP_APP_PROFILE,
    CONF_STAREEP_RECEIVER,
    CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS,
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
    CONNECTION_MODE_ALWAYS,
    CONNECTION_MODE_IDLE,
    CONNECTION_MODE_RELEASE,
    CONNECTION_SETTINGS,
    DEFAULT_BACK_MAX_ANGLE,
    DEFAULT_HAS_MASSAGE,
    DEFAULT_IDLE_DISCONNECT_SECONDS,
    DEFAULT_LEGS_MAX_ANGLE,
    DEFAULT_MOTOR_COUNT,
    DEFAULT_PROTOCOL_VARIANT,
    DOMAIN,
    DORSAL_ROOMI_S655_PLUS,
    IFLEX_RECEIVER_KEYS,
    JIECANG_DREAMOTION_108,
    JIECANG_MOTION_APPS,
    KEESON_LAYOUT_APP_BED_TYPES,
    KEESON_VARIANT_CHEERS_REMOTE,
    KEESON_VARIANT_OKIN,
    LEGGETT_APP_MOTOR_COUNTS,
    LEGGETT_APP_PROFILES,
    LINAK_VARIANT_BED_CONTROL_6_2,
    LOWRIDER_CODEC_BED_TYPES,
    MAX_IDLE_DISCONNECT_SECONDS,
    MOTECK_ADAPTER_BED_TYPES,
    MOTECK_TBA3_BED_TYPES,
    NAME_RULE_VARIANTS_BY_BED_TYPE,
    OCTO_VARIANT_STAR2,
    OKIN_BEDDING_APP_BED_TYPES,
    OKIN_CST_THREE_MOTOR_VARIANTS,
    OKIN_GATEWAY_APP_TYPES,
    OKIN_KEY_REMOTE_BED_TYPES,
    OKIN_LEGACY_REMOTE_BED_TYPES,
    OKIN_RECEIVER_PULSE_DEFAULTS,
    ORE_CHECKED_VARIANTS,
    ORTHO_APP_BED_TYPES,
    PAIR_MODE_SEPARATE_ADDRESS,
    PAIR_MODE_SINGLE_ADDRESS,
    PAIR_SIDES,
    PAIRLINK_ROLE_CENTRAL,
    PAIRLINK_ROLE_PERIPHERAL,
    PRODUCT_TYPES,
    PURPLE_SMART_BASE_CHOICES,
    PV20_BED_TYPES,
    RICHMAT_LEGACY_BED_TYPES,
    RICHMAT_MH_APPS,
    RICHMAT_MH_BED_TYPES,
    RICHMAT_REMOTE_APPS,
    RICHMAT_VARIANT_NORDIC,
    RICHMAT_VARIANT_WILINKE,
    RUNTIME_BOND_KEYS,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
    SOLACE_VARIANT_MOTION_FLEX,
    SOLACE_VARIANT_SLEEP_SOPHIE,
    SOLACE_VARIANT_SOPHIE,
    SOLACE_VARIANT_WOOSA,
    SONIC_RECEIVER_TYPES,
    STARCODE_APP_CONNECTION_TIMEOUT_SECONDS,
    STAREEP_APP_PROFILE_106,
    STRICT_IFLEX_RECEIVER_TYPES,
    SVANE_VARIANT_JENSEN_LINON,
    SVANE_VARIANTS,
    VARIANT_AUTO,
    VARIANT_REQUIRED_BED_TYPES,
    VIBRADORM_APP_CONFIG_KEYS,
    VIBRADORM_APP_ONBOARDING_TIMEOUT_SECONDS,
    VIBRADORM_APP_PROFILES,
    VIBRADORM_NORDIC_APPS,
    VIBRADORM_RESTORED_CONTROLS,
    VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS,
    VIBRADORM_WERKMEISTER_CONTROLS,
    VMATBASIC_CONFIG_KEYS,
    VMATBASIC_PROFILES,
    YZM_BED_TYPES,
    ZSERIES_PULSE_COUNT_RANGE,
    DetectionResult,
    get_motor_pulse_defaults,
    get_richmat_motor_count,
    grants_one_connection_per_pairing_window,
    requires_pairing,
    requires_pairing_after_service_discovery,
    uses_route_native_bond,
)
from .detection import (
    APP_VARIANT_CHOICES,
    CANDIDATE_LABELS,
    HIDDEN_APP_CHOICES,
    PRODUCT_QUESTION_BED_TYPES,
    PROTOCOL_ROUTES,
    RICHMAT_BLBM_APP_CANDIDATE,
    bed_type_choice,
    bed_type_label,
    detect_bed_type,
    detect_bed_type_detailed,
    detect_new_bed,
    detect_richmat_remote_from_name,
    get_bed_type_options,
    is_mac_like_name,
    resolve_bed_type_choice,
    suggested_app,
)
from .diagnostic_payloads import public_advertisement_records, scan_hints
from .discovery_hints import started_by_foreign_service_data
from .discovery_log import async_get_discovery_log
from .discovery_settings import (
    async_is_discovery_disabled,
    async_set_discovery_disabled,
)
from .errors import (
    BedNotConnectedError,
    HildingAndersResponseBackendError,
    SmartOfficeSlotUnavailable,
    SmartrestManagementBackendError,
)
from .fitting_apps import connected_service_uuids, fitting_app_choices
from .import_executor import async_import_modules
from .paired_devices import receiver_names
from .paired_registry import async_swap_sides
from .pairing import (
    KEY_SINGLE_ADDRESS_ORIGIN_ENTITY_UNIQUE_IDS,
    SPLIT_RETAINED_KEYS,
    aeroflex_pair_supported,
    build_pair_entry_data,
    build_single_address_pair_entry_data,
    can_swap_sides,
    effective_child_data,
    get_child,
    inheritable_child_fields,
    is_bed_control_6_2,
    is_paired,
    iter_children,
    name_after_swap,
    pair_layouts_match,
    pair_member_addresses,
    rebuild_pair_entry_data,
    rebuild_single_address_pair_entry_data,
    side_owned_profile_fields,
    side_setup,
    single_address_pairing_needs_proof,
    single_address_setup,
    standalone_only_app,
    supports_single_address_pairing,
    suta_pair_supported,
    truemotion_pair_supported,
    uses_suta_panels,
    vmatbasic_pair_supported,
    with_updated_child,
)
from .pairing_candidates import (
    CONF_PAIR_SELECTION,
    active_pairing_candidates,
    build_pair_selection_schema,
    selected_pair_ids,
)
from .position_estimate_flow import EstimatedPositionsFlowMixin
from .previous_setup import (
    PreviousSetup,
    async_previous_setup,
    async_remember_previous_setup,
    with_current_keys,
)
from .profile_id import resolve_profile_id, with_profile_ids
from .profile_migration import (
    SUGGESTED_CHOICE,
    SUGGESTED_VARIANT,
    ControlChanges,
    MigrationSnapshot,
    async_control_changes,
    async_staged_runtime,
    merged_control_changes,
    migration_options,
    reconfigure_family,
)
from .profiles import aeroflex as aeroflex_profile
from .profiles import cheers_smart_bed as cheers
from .profiles import (
    delavender,
    gmmotors_302,
    lp_control,
    relax_remote,
    richmat_blbm,
    sealy_smart_life,
    sleep_assist_pro,
    smartoffice,
    svenson,
)
from .profiles import ergoguest as ergoguest_app
from .profiles import ergomotion_sync as sync_app
from .profiles import langjue as langjue_app
from .profiles.axisdrive import is_axisdrive
from .profiles.bedtech import matches_gatt as bedtech_matches_gatt
from .profiles.harlequin import receiver_advertisement as harlequin_receiver_advertisement
from .profiles.ibedflex import CONF_USER_CODE as CONF_IBEDFLEX_USER_CODE
from .profiles.ibedflex import valid_code as valid_ibedflex_code
from .profiles.keeson_qualified import RECEIVERS as QUALIFIED_KEESON_RECEIVERS
from .profiles.luna import Route as LunaRoute
from .profiles.okin_nframe import hilding_anders_confirms_address
from .profiles.richmat import GARVEE_VARIANT
from .profiles.richmat_remote_apps import needs_hardware_pairing
from .profiles.smart_base import VERIFIED_APPS as VERIFIED_A8RM_APPS
from .profiles.stareep import S3_MODELS as STAREEP_S3_MODELS
from .profiles.tec_moon import CONF_TEC_MOON_UNIT_ID, TEC_MOON
from .runtime_data import loaded_runtime
from .setup_operation import (
    BluetoothOperationMixin,
    ConnectionLifetimePolicy,
    OperationOutcome,
    OperationResult,
    SetupAction,
)
from .setup_questions import (
    GENERIC_FIELDS,
    FlowContext,
    Question,
    SetupProfile,
    async_import_profile,
    setup_profile,
    setup_profile_for,
)
from .support_proxy_logs import capture_proxy_logs
from .unsupported import (
    PROXY_PAIRING_RECOVERY_URL,
    build_misidentified_issue_url,
    capture_device_info,
)
from .validators import (
    get_available_adapters,
    get_variants_for_bed_type,
    is_valid_mac_address,
    is_valid_octo_pin,
    is_valid_variant_for_bed_type,
    normalize_octo_pin,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.device import BLEDevice

    from .beds.base import BedController
    from .profiles.leva import LevaProfile

_LOGGER = logging.getLogger(__name__)

CONFIGURED_RETRY_PREFIX = "configured_retry::"

_MYISENSE_TYPES: Final = (BED_TYPE_MYISENSE, BED_TYPE_MYISENSE_PUMP)
_MEDELI_LACE_TYPES: Final = (BED_TYPE_MEDELI, BED_TYPE_LACE_SMART_BED)
_ROLE_CHECK_TYPES: Final = (
    BED_TYPE_MEMBERS_MARK,
    BED_TYPE_NEUMA,
    BED_TYPE_SLEEP_ASSIST_PRO,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SMART_MATTRESS_PRO,
    BED_TYPE_SMARTOFFICE,
    BED_TYPE_TEC_MOON,
    BED_TYPE_VISPRING,
    *_MYISENSE_TYPES,
)
_OKIN_5A_RECEIVER_KEYS: Final = {
    BED_TYPE_RIZE_AVIADA: CONF_RIZE_AVIADA_RECEIVER,
    **IFLEX_RECEIVER_KEYS,
}

# Minimum confidence for a detected bed type to be suggested in the app question.
# Below it, or when detection is ambiguous (shared-UUID guesses such as OKIN
# receivers), nothing is suggested and the user chooses.
_AUTO_DETECT_MIN_CONFIDENCE = 0.7
# Detection's confidence in a candidate only an app's scan name suggests.
_NAME_ONLY_CONFIDENCE = 0.3
# Explicit app candidates offered beside a confident match are hints, not ambiguity.
_EXPLICIT_APP_HINTS = frozenset(
    {
        "ahb_mybed",
        "ahb_mybed_pump",
        "ortho_well",
        "orthowell_smart",
        "air_pedic",
        "kingsdown",
        "mianchong_sleep",
        BED_TYPE_STAGEHANDS,
        "ar_connect",
        "bryte",
        "bryte_sleep",
        BED_TYPE_AMINACH_BASIC,
        BED_TYPE_AMINACH_CONTROL,
        BED_TYPE_AEROFLEX_BED,
        BED_TYPE_BEST_MATTRESS_POWER,
        BED_TYPE_DIAMOND_MATTRESS,
        BED_TYPE_DUNLOPILLO_OFFLINE,
        BED_TYPE_RUF_BETTEN,
        *MOTECK_ADAPTER_BED_TYPES,
        *ORTHO_APP_BED_TYPES,
        BED_TYPE_CALMA,
        BED_TYPE_CARESSE_LIMOSS,
        BED_TYPE_STAWETT_REMOTE,
        BED_TYPE_EMONS,
        BED_TYPE_CHEERS_SMART_BUTLER,
        BED_TYPE_REVERIE_REMOTE,
        BED_TYPE_SERTA_MOTION_SIGNATURE,
        BED_TYPE_PURPLE_POWERBASE,
        BED_TYPE_SKYE_NIGHTSTAND,
        BED_TYPE_IFIT,
        BED_TYPE_MOBE_MOTIONBED,
        BED_TYPE_SECRET_MOTIONBED,
        BED_TYPE_SEALY_SMART_LIFE,
        BED_TYPE_VISPRING,
        *VERIFIED_A8RM_APPS,
        BED_TYPE_MPE_V2,
        BED_TYPE_PURELY_SLEEP,
        BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS,
        BED_TYPE_DUROFLEX_WAVE,
        *JIECANG_MOTION_APPS,
        BED_TYPE_COSYWORLD, "aminach", "sven", "ergosportive", "roewa", "avek", "active_sleep","topcare", "ai_bed", "intellibed", BED_TYPE_RONCO_MOTION, BED_TYPE_COMFORT_BED, BED_TYPE_ATLAS_LIFT, BED_TYPE_DORSAL, BED_TYPE_ENSO2, BED_TYPE_ERGOBED, BED_TYPE_LIKIMIO, BED_TYPE_NORDIC_ERGO, BED_TYPE_XPBASE, BED_TYPE_MOODBASE, BED_TYPE_VIVASLEEP, BED_TYPE_HOLLYWOOD_DREAMS, "thrivesleep", "super_colchones", "dreamsense", "muuegm", "awmotion", "flexx_motion", "saatva", "bobpowerbase", BED_TYPE_COMFORT_ENHANCEMENT3, BED_TYPE_ORMATEK_SMARTBED, BED_TYPE_MYSIDE, BED_TYPE_RICHMAT_APP_SLEEP, BED_TYPE_RICHMAT_APP, BED_TYPE_RICHMAT_CLASSIC_APPS, BED_TYPE_MOTOMOTION, BED_TYPE_MLILY, BED_TYPE_MLILY0, BED_TYPE_MLILY_CLASSIC, BED_TYPE_GALAXY, *RICHMAT_REMOTE_APPS, BED_TYPE_GOODVIBE, BED_TYPE_HJBED, BED_TYPE_ESHINE_OKIN, BED_TYPE_ISLEEP, BED_TYPE_KOMFYD, BED_TYPE_COMFYDS, BED_TYPE_RIZE, BED_TYPE_STARCODE_ABM5_4, BED_TYPE_MOTION_BED, BED_TYPE_VMATBASIC, BED_TYPE_FURNIMOVE,
        BED_TYPE_GMCONTROL,
        BED_TYPE_GMMOTORS_302,
        BED_TYPE_GMMOTOR, BED_TYPE_OKIMIKI, BED_TYPE_SIMMONS_BLUE, "gmmotor_sleep_mm", "gmmotor_sleep_sxb", "sealy_posturematic", "instant_comfort", BED_TYPE_TRUEMOTION,
     BED_TYPE_JEROME_ADJUSTABLE_BASE, BED_TYPE_VINDO, BED_TYPE_AMBIENT, "silksnow", BED_TYPE_MOTIONFLEX,
     "customatic_demo", "jobs", "berun", "dynasty_base_a", "junasleep",
     "somos", "softide", "askona", "kingkoil", "suta_king_koil", "ghostbed",
     "flexispot", "sleep_assist_pro", "easyctrl", "ergo_wellness", "amada",
     "smart_base", BED_TYPE_EASY_REST, BED_TYPE_AEROFLEX, BED_TYPE_AXIS, BED_TYPE_ERGOMOTION_SYNC,
     BED_TYPE_CHEERS_SMART_BED, BED_TYPE_OKIN_REMOTE_BTS, BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES}
)


def _is_valid_rmcontrol_variant(product: object, variant: str) -> bool:
    """Validate the opt-in against the transports supported by its controller."""
    return not product or variant in (VARIANT_AUTO, RICHMAT_VARIANT_NORDIC, RICHMAT_VARIANT_WILINKE)


def _classify_connection_failure(err: BaseException) -> OperationOutcome:
    """Map a BLE failure to the outcome that produces the right advice.

    Beds allow one connection at a time and proxies have a fixed number of
    slots, so "someone else is using it" and "there was no room" are ordinary,
    recoverable situations with specific remedies. Telling a user their pairing
    failed when the bed's own remote is simply connected sends them to
    power-cycle hardware for no reason.
    """
    if isinstance(err, TimeoutError):
        return OperationOutcome.TIMEOUT
    message = str(err).lower()
    if "no backend with an available connection slot" in message or (
        "slot" in message and "available" in message
    ):
        return OperationOutcome.NO_CONNECTION_SLOTS
    if "in use" in message or "already connected" in message or "busy" in message:
        return OperationOutcome.CONNECTION_IN_USE
    if "timed out" in message or "timeout" in message:
        return OperationOutcome.TIMEOUT
    return OperationOutcome.CONNECTION_FAILED


async def _async_translation(hass: HomeAssistant, category: str, key: str, default: str) -> str:
    """Return a translated string from a flow catalogue, or an English default.

    ``category`` is ``config`` or ``options``: Home Assistant keeps them as
    separate namespaces, and the options flow cannot read config keys.
    """
    try:
        translations = await async_get_translations(hass, hass.config.language, category, {DOMAIN})
    except Exception:
        return default
    return translations.get(f"component.{DOMAIN}.{category}.{key}", default)


async def _async_selector_labels(hass: HomeAssistant, selector: str) -> dict[str, str]:
    """Return a translated selector's option labels by option value."""
    try:
        translations = await async_get_translations(
            hass, hass.config.language, "selector", {DOMAIN}
        )
    except Exception:
        return {}
    prefix = f"component.{DOMAIN}.selector.{selector}.options."
    return {
        key.removeprefix(prefix): label
        for key, label in translations.items()
        if key.startswith(prefix)
    }


# English fallbacks for the connection check's lines; the shipped text lives in
# strings.json under step.verify_connection.data_description.
_CHECK_FALLBACKS: Final[dict[str, str]] = {
    "check_emons_receiver": (
        "❌ Home Assistant could not verify the selected Emons receiver's advertised service and Bluetooth writer."
    ),
    "check_easy_rest_receiver": (
        "❌ The selected address could not be verified as an Easy Rest ER-800 receiver. "
        "Wake the bed, close the Easy Rest app, and select **Check again**."
    ),
    "check_unresolved": (
        "⚠️ The bed is advertising, but Home Assistant couldn't open a connection just "
        "now. Select **Check again**."
    ),
    "check_not_advertising": (
        "❌ The bed isn't advertising, so no connection was attempted. Wake it with its "
        "remote, or move it closer to a Bluetooth adapter or proxy, then select **Check again**."
    ),
    "check_not_found": "❌ The bed wasn't found. It may be out of range or asleep.",
    "check_found": "✅ Bed found over Bluetooth",
    "check_disconnect_failed": (
        "❌ Home Assistant connected to the bed but couldn't disconnect after the check. "
        "Wait for the connection to close, then try again."
    ),
    "check_not_connected": (
        "❌ Couldn't connect. Beds allow one connection at a time, so close the bed's app "
        "and put the remote down, or move the bed closer."
    ),
    "check_ergo_wellness_unverified": (
        "❌ Ergo Wellness requires a Bluetooth connection check before setup can finish. "
        "Wake the bed, close its app, then select **Check again**."
    ),
    "check_ergo_wellness_unresolved": (
        "⚠️ The bed is advertising, but Home Assistant couldn't open a Bluetooth "
        "connection to it. Select **Check again**."
    ),
    "check_smart_zone_bed_qualified": (
        "✅ The selected receiver has the required Bluetooth characteristics."
    ),
    "check_smart_zone_bed_unverified": (
        "❌ The Smart Zone Bed receiver could not be verified. Wake it, close the app, and check again."
    ),
    "check_tsi_rfp_qualified": (
        "✅ The receiver’s Bluetooth service has the required command and status channels."
    ),
    "check_tsi_rfp_unverified": (
        "❌ The TSI RFP receiver could not be verified. Wake it, close the app, and check again."
    ),
    "check_pairing_window": (
        "❌ The bed is advertising but did not accept the connection, which usually means "
        "it has not paired with this Bluetooth adapter. It pairs only during the first 3 "
        "minutes after power-on: unplug the bed for 60 seconds, plug it back in, then "
        "select **Check again** and finish setup within 3 minutes."
    ),
    "check_connected": "✅ Connected",
    "check_connected_via": "✅ Connected through {source}",
    "check_connected_via_proxy": "✅ Connected through Bluetooth proxy {source}",
    "check_no_commands": (
        "⚠️ The device connected but accepts no commands. It may not be your bed's "
        "controller. Check that you chose the right device."
    ),
    "check_mattresspoint_uart_missing": (
        "❌ The Bluetooth device lacks the write-without-response and status channels MattressPoint needs."
    ),
    "check_sleeptime_uart_missing": (
        "❌ The Bluetooth device lacks the write and status channels Sleeptime needs."
    ),
    "check_truemotion_transport_missing": (
        "⚠️ The receiver does not expose the trueMotion write and notification channels."
    ),
    "check_topcare_transport_missing": (
        "❌ TOP CARE needs exactly one supported Bluetooth service with its writable command characteristic."
    ),
    "check_comfort_bed_transport_missing": (
        "❌ Comfort Bed needs exactly one supported Bluetooth service with its writable "
        "command characteristic and a notification channel."
    ),
    "check_avocado_transport_missing": (
        "❌ Avocado needs a writable command channel. The original Avocado Plus app also requires notifications."
    ),
    "check_atlas_lift_transport_missing": (
        "❌ Atlas Lift needs exactly one supported Bluetooth service with its writable "
        "command characteristic."
    ),
    "check_nordic_ergo_transport_missing": (
        "❌ This Bluetooth receiver lacks the command characteristic Nordic-Ergo needs. "
        "Check the selected receiver or choose another app."
    ),
    "check_transport_missing": (
        "❌ The connection type chosen for this app isn't available on this bed. Choose "
        "Automatic, or another type."
    ),
    "check_transport_ok": "✅ The app's connection type is available",
    "check_device_info": "ℹ️ The bed reports: {details}",
    "check_positions": "✅ This bed type can report its position",
}


# English fallbacks for the pairing form's bond-state line. The shipped text
# lives in strings.json; these only apply if a translation is missing.
_BOND_STATE_FALLBACKS: Final[dict[str, str]] = {
    "bond_state_proxy": (
        "ℹ️ This bed will pair through a Bluetooth proxy, which keeps the bond "
        "itself. Home Assistant cannot read or remove a bond stored on a proxy, "
        "so it cannot tell you whether one already exists."
    ),
    "bond_state_unreadable": (
        "ℹ️ Home Assistant could not read the Bluetooth bonds on this host, so it "
        "cannot tell whether this bed is already paired."
    ),
    "bond_state_existing": (
        "✅ This Home Assistant host already has a Bluetooth bond for this bed. "
        "The actions below reflect whether the selected adapter can use it and "
        "whether it can be replaced safely."
    ),
    "bond_state_multiple": (
        "⚠️ More than one Bluetooth adapter on this host is bonded to this bed. "
        "Pairing again will use whichever adapter Home Assistant connects through."
    ),
    "bond_state_mismatched": (
        "ℹ️ This Home Assistant host has a Bluetooth bond for this bed, but on a "
        "different adapter from the one this connection will use. Bonds belong "
        "to one adapter, so that one cannot be used here. Pair again to create a "
        "bond on this adapter, or select the bonded adapter instead."
    ),
    "bond_state_route_uncertain": (
        "ℹ️ This Home Assistant host has a Bluetooth bond for this bed, but more "
        "than one adapter or proxy could take the connection, and Home Assistant "
        "chooses which when it connects. Setting up with the existing bond would "
        "assume a route it cannot guarantee, so pair again instead and let the "
        "connection record which transport really owns the bond."
    ),
    "bond_state_none": ("ℹ️ This Home Assistant host has no Bluetooth bond for this bed yet."),
}


# English fallbacks for the pairing result. The shipped text lives in
# strings.json; these only apply when a translation is missing.
_PAIRING_OUTCOME_FALLBACKS: Final[dict[str, str]] = {
    "native_verified_local": "A stored bond was confirmed on this Home Assistant adapter ({transport}).",
    "native_absent": (
        "❌ No stored bond was found for this bed on this Home Assistant adapter "
        "({transport}). Put the bed back into Bluetooth pairing mode and select "
        "**Try again**."
    ),
    "no_run": "❌ Pairing did not run. Select **Try again**.",
    "verified_local": (
        "✅ Paired, and the bond was confirmed. It is stored on this Home "
        "Assistant host ({transport})."
    ),
    "verified_proxy": (
        "✅ Paired, and the bond was confirmed. It is stored on the Bluetooth "
        "proxy {transport}, not on Home Assistant, so moving this bed to a "
        "different proxy will mean pairing again."
    ),
    "verified_unknown": (
        "✅ Paired, and the bond was confirmed. Home Assistant could not tell "
        "which adapter or proxy carried it, so it does not know where the bond "
        "is stored."
    ),
    "existing_verified_local": (
        "✅ The existing bond works. It is stored on this Home Assistant host "
        "({transport}), and setup will use it as it is."
    ),
    "existing_verified_proxy": (
        "✅ The existing bond works. It is stored on the Bluetooth proxy "
        "{transport}, so moving this bed to a different proxy will mean pairing "
        "again."
    ),
    "existing_verified_unknown": (
        "✅ The existing bond works, but Home Assistant could not tell which "
        "adapter or proxy carried the check, so it does not know where the bond "
        "is stored."
    ),
    "unproven": (
        "⚠️ Pairing completed, but this bed gives Home Assistant no way to "
        "confirm the bond. Setup will finish and record that pairing happened, "
        "so the first connection does not try to pair on top of it. If the bond "
        "did not really form, Home Assistant will raise a repair asking you to "
        "pair again."
    ),
    "not_advertising": (
        "❌ The bed is not advertising, so no connection was attempted. Put it "
        "into pairing mode or move it closer to an adapter or proxy, then select "
        "**Try again**."
    ),
    "route_mismatch": (
        "❌ Home Assistant connected through a different Bluetooth path. No new "
        "pairing was attempted. Check that the selected adapter or proxy can "
        "reach the bed, then select **Try again**."
    ),
    "auth_failed": (
        "❌ The bed connected, but the link is still unauthenticated, so the bond "
        "did not form. Put the bed back into pairing mode and select **Try "
        "again**."
    ),
    "auth_failed_proxy": (
        "❌ The bed connected through Bluetooth proxy **{transport}**, but "
        "authentication failed. Close the bed's phone app, put the bed back into "
        "Bluetooth pairing mode, and select **Try again** using the same proxy.\n\n"
        "If the same authentication error returns, saved pairing keys on the "
        "proxy may be stale. Follow the [step-by-step recovery guide]({recovery_url}). "
        "A normal wireless firmware update does not erase these keys. A full "
        "flash erase is a last resort: it removes the proxy's settings and ALL "
        "Bluetooth pairings, so save its configuration first."
    ),
    "inconclusive": (
        "⚠️ Home Assistant could not confirm the existing bond either way: the "
        "check timed out or the bed does not answer it. The bond may well be "
        "fine. You can try again, or pair from scratch if the bed does not "
        "respond afterwards."
    ),
    "unsupported": (
        "❌ This Bluetooth adapter or proxy cannot pair. ESPHome proxies need "
        "ESPHome 2024.3.0 or newer; otherwise pair through a Bluetooth adapter "
        "on the Home Assistant host."
    ),
    "removal_unconfirmed": (
        "⚠️ Home Assistant could not confirm what happened to the existing "
        "bond, so pairing was not attempted and the bond may still be in "
        "place. Check the host's Bluetooth settings, then select **Try "
        "again**."
    ),
    "removal_failed": (
        "❌ The existing bond could not be removed, so pairing was not attempted "
        "and the old bond is still in place. Try again, and use Remove the "
        "Bluetooth bond from the device's options if it persists."
    ),
    "in_use": (
        "❌ The bed's Bluetooth connection is already in use. Beds allow only one "
        "connection at a time, so close the manufacturer's app and put the "
        "physical remote down, then select **Try again**."
    ),
    "no_slots": (
        "❌ Every Bluetooth adapter and proxy that can reach this bed is out of "
        "free connections. Free one up, or add another proxy, then select **Try "
        "again**."
    ),
    "timed_out": (
        "❌ The bed stopped responding partway through. Put it back into pairing "
        "mode and select **Try again**."
    ),
    "cancelled": "❌ Pairing was cancelled.",
    "connection_failed": (
        "❌ Could not pair. Another app or the bed's own remote may be holding "
        "the bed's connection, or it may be out of range. Select **Try again**."
    ),
}


def _log_detached_replacement(task: asyncio.Task[OperationResult]) -> None:
    """Consume a bond replacement that outlived the flow that started it."""
    if task.cancelled():
        return
    if (err := task.exception()) is not None:
        _LOGGER.warning("Bond replacement failed after the flow closed: %s", err)
        return
    _LOGGER.info("Bond replacement finished after the flow closed: %s", task.result().outcome)


def _every_route_holds_bond(
    prediction: PathPrediction,
    inventory: LocalBondInventory,
    record: LocalBondRecord,
) -> bool:
    """Return True when every route that may ever connect holds ``record``.

    ``prediction.chosen`` is advisory by design: Home Assistant re-ranks every
    connectable scanner inside ``connect()``, so a route is only certain when
    there is nothing else it could pick. Certifying a bond persists a marker
    that suppresses ``pair=True`` without ever connecting, so betting on the
    prediction costs an ordinary bed a failed authentication and a retry, and a
    bed that grants one connection per pairing window its whole window.

    Every enumerated route counts, including one that cannot take a connection
    at this instant. ``can_connect`` is free-slot state and nothing more: a
    proxy that is out of slots now can have one free before the entry's first
    connection, and certifying against that snapshot is the same bet on a
    changing value. ``connectable`` is no better a filter, since the path
    enumeration itself falls back to the non-connectable view for proxies that
    misclassify a bed they can in fact reach.
    """
    if not prediction.paths:
        return False
    for path in prediction.paths:
        if path.transport is not TransportClass.LOCAL:
            return False
        selection = select_local_bond(
            inventory, owner_source=path.source, owner_adapter=path.adapter
        )
        if not selection.is_exact or selection.record != record:
            return False
    return True


def _matching_local_bond_route(
    prediction: PathPrediction,
    inventory: LocalBondInventory,
    record: LocalBondRecord,
) -> ConnectionPath | None:
    """Return one visible local route that owns ``record``.

    This is not a prediction that the route will win. It only supplies the
    source on which an existing bond can be checked. The verification path pins
    discovery to that source and still rejects the result if Home Assistant's
    eventual connection is re-routed elsewhere.
    """
    for path in prediction.paths:
        if path.transport is not TransportClass.LOCAL:
            continue
        selection = select_local_bond(
            inventory,
            owner_source=path.source,
            owner_adapter=path.adapter,
        )
        if selection.is_exact and selection.record == record:
            return path
    return None


class NotAdvertisingError(Exception):
    """Raised when a bed is not advertising, so no connection was attempted.

    Distinct from a pairing failure on purpose: the two need different advice,
    and conflating them is what sends users to re-seat a bond that was never the
    problem (issues #458 and #461).
    """

    def __init__(self, status: FreshnessStatus) -> None:
        """Record which kind of missing evidence stopped the attempt."""
        super().__init__(str(status))
        self.status = status


class BondRouteMismatchError(Exception):
    """Raised when existing-bond verification connects through another adapter."""


def _per_side_refusal(
    requested: tuple[str, str],
    sides: list[tuple[str | None, str | None]],
    changes: Mapping[str, Any],
) -> tuple[str, str] | None:
    """Return the field and app label a shared two-address pair edit may not change.

    A per-side app profile belongs to one physical bed, so the shared form may
    not move either side to, from or between such profiles, change a side's
    own variant, or overwrite a side's own app settings.
    """
    profiles = [requested, *sides]
    if any(bed_type != requested[0] for bed_type, _ in sides):
        for bed_type, variant in profiles:
            if profile := per_side_profile(bed_type, variant):
                return CONF_BED_TYPE, profile.label
    if CONF_PROTOCOL_VARIANT in changes:
        for bed_type, variant in profiles:
            if is_per_side_variant(bed_type, variant) and (
                profile := per_side_profile(bed_type, variant)
            ):
                return CONF_PROTOCOL_VARIANT, profile.label
    for bed_type, variant in profiles:
        profile = per_side_profile(bed_type, variant)
        if profile is not None and (changed := profile.keys.intersection(changes)):
            return min(changed), profile.label
    return None


def _setup_routes(bed_type: str | None) -> dict[str, str]:
    """Return the labelled routes a generic setup may choose for a bed type.

    App variants are their own bed-type entries, and a bed type whose app
    step asks for its own variant is left to that step.
    """
    if bed_type is None or bed_type in _APP_SETUP_STEPS:
        return {}
    return _labelled_routes(bed_type)


def _labelled_routes(bed_type: str) -> dict[str, str]:
    """Return a bed type's labelled routes, with the automatic one first."""
    variants = get_variants_for_bed_type(bed_type) or {}
    routes = {
        variant: label
        for variant, label in variants.items()
        if (bed_type, variant) not in APP_VARIANT_CHOICES
    }
    if routes and VARIANT_AUTO not in routes and is_valid_variant_for_bed_type(bed_type, VARIANT_AUTO):
        # The bed type accepts its automatic route without labelling it.
        routes = {VARIANT_AUTO: AUTOMATIC_LABEL, **routes}
    return routes


# A longer dropdown becomes a picker the user can search by label.
_DROPDOWN_ROWS: Final = 30


def _searchable(choices: Mapping[Any, str]) -> bool:
    """Return whether a list of text choices is long enough to search.

    The picker submits labels, so every label must name one choice.
    """
    return (
        len(choices) > _DROPDOWN_ROWS
        and all(isinstance(key, str) for key in choices)
        and len(set(choices.values())) == len(choices)
    )


def _choice_field(choices: Mapping[str, str]) -> Selector:
    """Return a dropdown of labelled choices, searchable when it is long."""
    options = [SelectOptionDict(value=key, label=label) for key, label in choices.items()]
    if _searchable(choices):
        return _SearchableSelect(options)
    return SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN))


def _shown(field: Selector, choice: str) -> object:
    """Return the value a choice field shows for a choice."""
    return field.shown(choice) if isinstance(field, _SearchableSelect) else choice


def _route_section(bed_type: str | None, default: str) -> section | None:
    """Return a collapsed Advanced section with a bed type's labelled routes."""
    routes = _setup_routes(bed_type)
    if len(routes) < 2:
        return None
    if default not in routes:
        default = VARIANT_AUTO if VARIANT_AUTO in routes else next(iter(routes))
    field = _choice_field(routes)
    return section(
        vol.Schema(
            {vol.Required(CONF_PROTOCOL_VARIANT, default=_shown(field, default)): field}
        ),
        {"collapsed": VARIANT_AUTO in routes},
    )


def _errors_on_shown_fields(
    errors: Mapping[str, str], schema: Mapping[Any, Any]
) -> dict[str, str]:
    """Move an error on a field the form does not show to the form's own error.

    Home Assistant draws an error only under a field it shows, so an error on a
    hidden one would leave Save redrawing the form with nothing to read.
    """
    shown = {str(marker) for marker in schema} | {"base"}
    moved = {key: error for key, error in errors.items() if key in shown}
    for key, error in errors.items():
        if key not in shown:
            moved.setdefault("base", error)
    return moved


def _variant_errors_to_base(errors: dict[str, str]) -> dict[str, str]:
    """Show a route error on a form that has no route field."""
    if (error := errors.pop(CONF_PROTOCOL_VARIANT, None)) is not None:
        errors.setdefault("base", error)
    return errors


def _bed_type_selector(
    default: str | None, *, show_saved_id: bool = False
) -> _SearchableSelect:
    """Return the bed-type selector, keeping a default the list does not offer."""
    options = [_with_family(option) for option in get_bed_type_options()]
    if show_saved_id:
        # The StarCode and Richmat apps and the Reverie and Sleep Number
        # receivers have no guided change, and another bed type reaches the
        # Jensen JMC400 route only here, so Configure lists each by its own
        # label; setup asks behind the family row. Configure lists the
        # protocol-named routes the same way.
        unguided = {
            BED_TYPE_BETTERLIVING2,
            *(
                answer.bed_type
                for family in (STARCODE_FAMILY, REVERIE_FAMILY, SLEEP_NUMBER_FAMILY)
                for answer in family.answers.values()
            ),
            *RICHMAT_MH_BED_TYPES,
            "luuna",
            "luniosmart",
            "sonicsleep",
            "majestichome",
            "suta",
            *RICHMAT_LEGACY_BED_TYPES,
            BED_TYPE_MLILY,
            *RICHMAT_REMOTE_APPS,
            BED_TYPE_OKIMIKI,
            BED_TYPE_MLILY_REMOTE,
            BED_TYPE_JENSEN,
            # Protocol-named routes are off the setup list but stay selectable.
            *PROTOCOL_ROUTES,
        }
        # The classic Richmat apps are app rows, each with the app's own label.
        unguided_apps = {
            bed_type_choice(BED_TYPE_RICHMAT_CLASSIC_APPS, app): APP_VARIANT_CHOICES[BED_TYPE_RICHMAT_CLASSIC_APPS, app]
            for app in RICHMAT_CLASSIC_APP_NAMES
        }
        options = sorted(
            [
                *(
                    option
                    for option in options
                    if option["value"] not in unguided and option["value"] not in unguided_apps
                ),
                *(
                    _with_family(SelectOptionDict(value=bed_type, label=bed_type_label(bed_type)))
                    for bed_type in unguided
                ),
                *(
                    _with_family(SelectOptionDict(value=value, label=label))
                    for value, label in unguided_apps.items()
                ),
            ],
            key=lambda option: option["label"].lower(),
        )
    family_row = shown_row(default, configure=show_saved_id) if default is not None else None
    if family_row is not None and default is not None:
        # The family row keeps the route it was drawn for; its step offers Keep.
        for option in options:
            if option["value"] == family_row:
                option["value"] = default
    if (
        default is not None
        and default not in {option["value"] for option in options}
    ):
        # Legacy aliases (e.g. dewertokin) and app types without an automatic
        # variant are not listed, but stay selectable for an existing choice.
        bed_type, variant = resolve_bed_type_choice(default)
        # A hidden app row keeps its own label, never its bed type's.
        label = _with_family(
            SelectOptionDict(
                value=default,
                label=(
                    APP_VARIANT_CHOICES[bed_type, variant]
                    if variant is not None
                    else bed_type_label(bed_type)
                ),
            )
        )["label"]
        options.insert(0, SelectOptionDict(value=default, label=label))
    # Configure still accepts a family's route by its ID, as a suggested profile
    # submits it; the picker itself shows only the family row.
    return _SearchableSelect(
        options, accepted=FAMILY_STEP_ROUTES | HIDDEN_APP_CHOICES if show_saved_id else ()
    )


# HA registers selectors with a decorator typed as returning type[Selector],
# so ty sees the concrete selector names as variables, not classes.
class _SearchableSelect(SelectSelector):  # ty: ignore[unsupported-base]
    """A long select users can search by label, showing labels only.

    Home Assistant 2026.11 filters a select only when it allows a custom value,
    and that picker shows the submitted value as its text. Each option's value
    is therefore its label; validation maps it back to the choice, and also
    accepts the choice itself. A custom value is never accepted.
    """

    def __init__(self, options: list[SelectOptionDict], *, accepted: Iterable[str] = ()) -> None:
        self._choices = {option["label"]: option["value"] for option in options}
        self._labels = {option["value"]: option["label"] for option in options}
        # Choices accepted by value without a row of their own.
        self._accepted = tuple(accepted)
        super().__init__(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=option["label"], label=option["label"])
                    for option in options
                ],
                mode=SelectSelectorMode.DROPDOWN,
                custom_value=True,
            )
        )

    def rows(self) -> Mapping[str, str]:
        """Return each row's submitted value (its label) and the choice it selects."""
        return dict(self._choices)

    def shown(self, choice: object) -> object:
        """Return the value the picker shows for a choice."""
        return self._labels.get(choice, choice) if isinstance(choice, str) else choice

    def __call__(self, data: Any) -> Any:
        # Home Assistant's selector typing does not declare __call__.
        listed: Any = SelectSelector(
            SelectSelectorConfig(options=[*self._choices, *self._labels, *self._accepted])
        )
        try:
            value = listed(cast(Any, super()).__call__(data))
        except vol.Invalid as err:
            # The frontend shows this as the translated error under the field,
            # not as every row the list has.
            raise vol.Invalid("choice_not_listed") from err
        return self._choices.get(value, value)


_APP_NOT_LISTED: Final = "not_listed"
# The brand list's one row for the Okin receivers named after their protocol.
_OKIN_RECEIVERS: Final = "okin_receivers"
# Its question's answers and the route each picks, alphabetical by their English
# label: the protocol routes, and the Keeson route's Okin 13 and 15 series receiver.
OKIN_RECEIVER_ROUTES: Final[dict[str, tuple[str, str | None]]] = {
    BED_TYPE_OKIN_HANDLE: (BED_TYPE_OKIN_HANDLE, None),
    BED_TYPE_OKIN_NORDIC: (BED_TYPE_OKIN_NORDIC, None),
    BED_TYPE_OKIN_7BYTE: (BED_TYPE_OKIN_7BYTE, None),
    "keeson_okin": (BED_TYPE_KEESON, KEESON_VARIANT_OKIN),
    BED_TYPE_OKIN_ORE: (BED_TYPE_OKIN_ORE, None),
    BED_TYPE_OKIN_64BIT: (BED_TYPE_OKIN_64BIT, None),
    BED_TYPE_OKIN_CB35: (BED_TYPE_OKIN_CB35, None),
}
_FAMILY_NOT_SURE: Final = "not_sure"
# A discovered bed's app question searches every app with this answer.
_ANOTHER_APP: Final = "another"
# Longer lists of a bed type's rows become a searchable picker.
_LIST_ROWS: Final = 12
# What belongs to one Bluetooth receiver: who it is, how it is reached, its
# PIN and what it has proven or reported. A change made for the other side of
# a combined bed never carries these over.
_RECEIVER_OWN_KEYS: Final = frozenset(
    {
        CONF_ADDRESS,
        CONF_NAME,
        CONF_BLE_DEVICE_NAME,
        *SPLIT_RETAINED_KEYS,
        CONF_OCTO_PIN,
        CONF_JENSEN_PIN,
        CONF_TEC_MOON_UNIT_ID,
        CONF_KAIDI_RESOLVED_VARIANT,
        CONF_LEGGETT_GEN2_PRODUCT_ID,
        CONF_LEGGETT_GEN2_SPLIT_HEAD,
        CONF_LIMOSS_REMOTE_STATE,
        "capabilities",
        *RUNTIME_BOND_KEYS,
    }
)
# Why a combined bed cannot make a change in place, in English; the step's
# translations name each one ``reason_<key>``.
_SPLIT_REASONS: Final = {
    "different_sides": (
        "The two sides of {name} run different apps or models, so they cannot change together."
    ),
    "standalone_only": "{app} only controls a bed that is set up on its own.",
    "each_receiver": (
        "{selection} asks you to confirm each Bluetooth receiver, which a combined bed cannot do."
    ),
    "needs_connection": (
        "{selection} reads what each bed offers once it is connected on its own, "
        "so a combined bed cannot change to it."
    ),
    "cannot_combine": "{selection} cannot run the two sides as one combined bed. {detail}",
    "no_sides": (
        "{selection} has no Left and Right controls on one Bluetooth receiver, "
        "or it must check the connected receiver before turning them on."
    ),
}


def _bed_type_rows(route: str) -> dict[str, str]:
    """Return a route's bed-type list rows, label to choice: its own and its apps'.

    A bed type that runs only as one of its apps offers just the apps.
    """
    bed_type, _variant = resolve_bed_type_choice(route)
    rows = {
        label: choice
        for label, choice in _bed_type_selector(route).rows().items()
        if resolve_bed_type_choice(choice)[0] == bed_type
    }
    if bed_type in VARIANT_REQUIRED_BED_TYPES and any(choice != bed_type for choice in rows.values()):
        rows = {label: choice for label, choice in rows.items() if choice != bed_type}
    return rows


def _default_setup_route(bed_type: str) -> str:
    """Return the route a new bed starts on when its row names none.

    A row that asks its app's product starts on none, so nothing is guessed.
    """
    if bed_type in (BED_TYPE_RICHMAT_THOMAS, BED_TYPE_POSH_LAVISH, BED_TYPE_ERGOMOTION_SYNC):
        return VARIANT_AUTO
    if bed_type in VARIANT_REQUIRED_BED_TYPES and bed_type not in PRODUCT_QUESTION_BED_TYPES:
        apps = [variant for app_bed_type, variant in APP_VARIANT_CHOICES if app_bed_type == bed_type]
        if apps:
            return apps[0]
    routes = _setup_routes(bed_type)
    return VARIANT_AUTO if VARIANT_AUTO in routes or not routes else next(iter(routes))


def _offer_another_app(schema: vol.Schema) -> vol.Schema:
    """Add "Another app or remote" to a family question's answers, before Keep."""
    fields = dict(schema.schema)
    for marker, selector in fields.items():
        if marker != "choice" or not isinstance(selector, SelectSelector):
            continue
        options = list(selector.config["options"])
        values = [option if isinstance(option, str) else option["value"] for option in options]
        if _ANOTHER_APP not in values:
            another: str | SelectOptionDict = (
                _ANOTHER_APP
                if all(isinstance(option, str) for option in options)
                else SelectOptionDict(
                    value=_ANOTHER_APP, label="Another app or remote: search every app"
                )
            )
            options.insert(values.index("keep") if "keep" in values else len(options), another)
            fields[marker] = SelectSelector(
                SelectSelectorConfig(**{**selector.config, "options": options})
            )
        return vol.Schema(fields)
    return schema


def _family_rows(
    detected: str | None = None, other_receivers: str = "Okin (other beds and remotes)"
) -> list[tuple[str, str]]:
    """Return the brand list's rows, as (choice, label), from the bed-type list.

    Every row of the bed-type list gives its brand's row: an app its family's
    question offers gives the family row, and any other row gives itself, named
    brand first. The protocol-named routes, which the app question does not
    list, share one row that asks which receiver it is. A ``detected`` route
    keeps its place under its family's row, as in the app question.
    """
    listed = {choice: label for label, choice in _bed_type_selector(detected).rows().items()}
    by_label = {label: choice for choice, label in listed.items()}

    def family_row(choice: str) -> str:
        # An app its family's question offers is reached through the family row.
        family = answer_family(*resolve_bed_type_choice(choice))
        if family is None:
            return choice
        if family.row in listed:
            return family.row
        # A detected route stands in for its family's row, under the row's label.
        return by_label.get(str(_bed_type_selector(family.row).shown(family.row)), choice)

    rows: dict[str, str] = {}
    for choice in listed:
        if resolve_bed_type_choice(choice)[0] == BED_TYPE_DIAGNOSTIC:
            continue
        row = family_row(choice)
        rows.setdefault(row, _brand_first(row, listed[row]))
    rows.setdefault(_OKIN_RECEIVERS, other_receivers)
    return sorted(rows.items(), key=lambda row: row[1].lower())


def _brand_first(choice: str, label: str) -> str:
    """Name a family row by its brand first, "<family>: <apps>", for the brand list.

    A detected route takes its family row's value, so the row is found by label.
    """
    family = row_family(choice) or next(
        (family for family in APP_FAMILIES if family_row_label(family.row) == label), None
    )
    if family is None:
        app, separator, name = label.rpartition(FAMILY_ROW_SEPARATOR)
        return f"{name}: {app}" if separator else label
    return f"{family.name}: {family.apps}"


def _family_name(info: BluetoothServiceInfoBleak, bed_type: str | None = None) -> str:
    """Name a discovered bed's family as its row in the bed-type list names it.

    ``bed_type`` is the route the flow offers, when it already has one.
    A family row reads "<Family>: <its apps>" and another row "<Name> (<apps or
    models>)", so the part before the colon or parenthesis names the family.
    """
    bed_type = bed_type or detect_bed_type(info) or BED_TYPE_DIAGNOSTIC
    if (family := _row_family(bed_type)) is not None:
        return family
    return bed_type_label(bed_type).split(" (", 1)[0]


def _rows_where(
    rows: Mapping[str, tuple[str | None, str]],
    test: Callable[[str | None, str], bool],
    operator: Literal["in", "not_in"] = "in",
    field: str = CONF_BED_TYPE,
) -> FieldCondition | None:
    """Return a condition on ``field`` for the rows that pass ``test``."""
    matching: list[ConditionValue] = [
        label for label, (bed_type, variant) in rows.items() if test(bed_type, variant)
    ]
    if not matching:
        return None
    return FieldCondition(field=field, operator=ConditionOperator(operator), value=matching)


def _shown_for(fields: Mapping[vol.Marker, Any], visible: FieldCondition) -> dict[vol.Marker, Any]:
    """Return the fields as native conditional fields shown only when ``visible`` holds.

    A field that already has a condition is shown only when both hold.
    """
    from homeassistant import data_entry_flow

    shown: dict[vol.Marker, Any] = {}
    for marker, validator in fields.items():
        condition: FieldCondition | list[FieldCondition] = visible
        if (existing := getattr(marker, "visible", None)) is not None:
            condition = [*(existing if isinstance(existing, list) else [existing]), visible]
        if not isinstance(marker, vol.Required | vol.Optional):
            raise TypeError(f"{marker.schema} is not a form field")
        marker_type = (
            data_entry_flow.Required
            if isinstance(marker, vol.Required)
            else data_entry_flow.Optional
        )
        shown[
            marker_type(
                marker.schema,
                default=marker.default,
                description=marker.description,
                visible=condition,
            )
        ] = validator
    return shown


def _condition_owned_generic_fields(
    schema: dict[vol.Marker, Any],
    rows: Mapping[str, tuple[str | None, str]],
    field: str = CONF_BED_TYPE,
    keep: Collection[str] = frozenset(),
) -> None:
    """Hide each generic field for the rows of ``field`` whose profile sets it itself.

    One form serves every row, so nothing redraws when another row is chosen.
    """
    for marker in tuple(schema):
        key = marker.schema
        if key not in GENERIC_FIELDS or key == field or key in keep:
            continue

        def owns(bed_type: str | None, variant: str, key: str = key) -> bool:
            return key in hidden_generic_fields(bed_type, variant)

        if all(owns(*profile) for profile in rows.values()):
            # Every row sets it, so no choice on this form can show it.
            del schema[marker]
            continue
        owners = _rows_where(rows, owns, "not_in", field)
        if owners is not None:
            schema.update(_shown_for({marker: schema.pop(marker)}, owners))


def _hide_owned_generic_fields(
    schema: dict[vol.Marker, Any],
    bed_type: str | None,
    variant: str | None,
    keep: Collection[str] = frozenset(),
) -> None:
    """Drop the generic fields the selected app profile sets itself, except ``keep``."""
    hidden = hidden_generic_fields(bed_type, variant)
    if CONF_DISABLE_ANGLE_SENSING in hidden:
        # The profile sets the stored value behind Read bed position.
        hidden = hidden | {CONF_READ_POSITIONS}
    hidden = hidden - set(keep)
    for marker in tuple(schema):
        if marker.schema in hidden:
            del schema[marker]


_LIMOSS_KEYBOARDS = {BED_TYPE_CARESSE_LIMOSS, BED_TYPE_STAWETT_REMOTE}
_LIMOSS_FEATURE_APPS = {BED_TYPE_LIMOSS_REMOTE, *_LIMOSS_KEYBOARDS}


def _limoss_remote_features_left(
    previous: Mapping[str, Any], staged: Mapping[str, Any]
) -> tuple[bool, bool] | None:
    """Return the accessories to keep when saving a change that turns one off."""
    app = previous.get(CONF_BED_TYPE)
    if app not in _LIMOSS_FEATURE_APPS:
        return None
    if app in _LIMOSS_KEYBOARDS and previous.get(CONF_PRODUCT_TYPE, "bed") != "bed":
        return None
    same_app = staged.get(CONF_BED_TYPE) == app
    if app in _LIMOSS_KEYBOARDS:
        same_app = same_app and staged.get(CONF_PRODUCT_TYPE, previous.get(CONF_PRODUCT_TYPE, "bed")) == "bed"
    light = same_app and bool(staged.get(CONF_HAS_LIGHT, False))
    massage = same_app and bool(staged.get(CONF_HAS_MASSAGE, False))
    if (previous.get(CONF_HAS_LIGHT, False) and not light) or (
        previous.get(CONF_HAS_MASSAGE, False) and not massage
    ):
        return light, massage
    return None


async def _async_turn_off_limoss_remote_features(
    runtime: object, light: bool, massage: bool, *, side: str | None = None
) -> bool:
    """Send the Limoss accessory OFF commands through the live runtime; True once done.

    ``side`` names one receiver of a separate-address pair. Its commands run
    through the pair, so they take the pair's command lanes like its entities.
    A cancelled, replaced or failed command returns False, so the caller keeps
    the saved setup.
    """
    from .beds.limoss.remote import apply_limoss_remote_features
    from .coordinator import AdjustableBedCoordinator
    from .paired_coordinator import PairedBedCoordinator

    pair = runtime if side is not None and isinstance(runtime, PairedBedCoordinator) else None
    receiver = pair.child_for_side(side) if pair is not None and side is not None else runtime
    if (side is not None and pair is None) or not isinstance(receiver, AdjustableBedCoordinator):
        return False
    completed = False

    async def disable_features(controller: BedController) -> None:
        nonlocal completed
        if receiver.bed_type in _LIMOSS_KEYBOARDS:
            await async_import_modules(receiver.hass, "beds.fsm_relax.caresse")
            from .beds.base import require_controller
            from .beds.fsm_relax.caresse import KeyboardController

            await require_controller(controller, KeyboardController).turn_off_features(light, massage)
        else:
            await apply_limoss_remote_features(controller, light, massage, persist=False)
        if receiver.cancel_command.is_set():
            raise asyncio.CancelledError
        completed = True

    try:
        if pair is not None and side is not None:
            await pair.async_execute_controller_command(
                disable_features, side=side, cancel_running=True
            )
        else:
            await receiver.async_execute_controller_command(disable_features, cancel_running=True)
        # Replaced scheduler tickets return normally without completing their
        # callback. They cannot commit a change.
        if not completed:
            raise RuntimeError("Limoss Remote OFF transaction was interrupted")
    except Exception:
        _LOGGER.warning("Unable to complete Limoss Remote feature OFF transaction", exc_info=True)
        return False
    return True


def _checked_family(migrating: AppFamily, staged: Mapping[str, Any]) -> AppFamily:
    """The family whose check a staged route needs.

    A LOGICDATA route reached from another family's change, as the Comfort Motion
    review suggests one, still needs its own link check.
    """
    if staged.get(CONF_BED_TYPE) in LOGICDATA_FAMILY.managed:
        return LOGICDATA_FAMILY
    if staged.get(CONF_BED_TYPE) == BED_TYPE_BEYOSA:
        return JIECANG_FAMILY
    return migrating


# Routes whose app is asked only by declared questions, on the generic step.
_DECLARED_QUESTION_ROUTES: Final = frozenset(
    {
        BED_TYPE_PURPLE_POWERBASE,
        BED_TYPE_SKYE_NIGHTSTAND,
        BED_TYPE_AXIS,
        BED_TYPE_SLEEP_ASSIST_PRO,
        BED_TYPE_ERGOMOTION_SYNC,
        BED_TYPE_JD_JINGZAO,
        BED_TYPE_COMFORTBASE_ORE,
        BED_TYPE_HILDING_ANDERS,
        BED_TYPE_DAUPHIN,
        BED_TYPE_MATTRESS1ST,
        BED_TYPE_LATTOFLEX,
        BED_TYPE_AIRELOOM_ADAPT,
        BED_TYPE_IBEDFLEX,
        BED_TYPE_AUTO_PILOT_2,
        BED_TYPE_CNZXA,
        BED_TYPE_INTEX,
        BED_TYPE_SLEEPYQ,
        BED_TYPE_KING_CARE,
        BED_TYPE_NEUMA,
        BED_TYPE_SLEEP_SPA,
        BED_TYPE_TEC_MOON,
        BED_TYPE_SMART_AIR_BED,
        BED_TYPE_SMART_MATTRESS_PRO,
        *PV20_BED_TYPES,
        BED_TYPE_TSI_RFP,
        BED_TYPE_MORPHEUS,
        BED_TYPE_ZINUS,
        BED_TYPE_ADJUSTABLE_LIFT_BED,
        BED_TYPE_AEROFLEX_BED,
        BED_TYPE_ADJUSTABLE_BED,
        *BEYOND_SLEEP_BED_TYPES,
        *MOTECK_ADAPTER_BED_TYPES,
        BED_TYPE_OKIN_REMOTE_BTS,
        *OKIN_LEGACY_REMOTE_BED_TYPES,
        # The app is its variant, chosen from the bed-type list.
        BED_TYPE_RICHMAT_CLASSIC_APPS,
        *KEESON_LAYOUT_APP_BED_TYPES,
        "ar_connect",
        "bryte",
        "askona",
        "amada",
        BED_TYPE_AMINACH,
        BED_TYPE_AMINACH_BASIC,
        "scott_living",
        "ergomotion_4",
        "relax_motion",
        "smartbed",
        # One row each asks the app's exact product.
        *PRODUCT_QUESTION_BED_TYPES,
        BED_TYPE_QMS_TRIMIX,
        # The layout is BedSense's own question.
        BED_TYPE_BEDSENSE,
        # Each app's own answers.
        BED_TYPE_DANDY_HOME,
        *QUALIFIED_KEESON_RECEIVERS,
        BED_TYPE_LANGJUE,
        BED_TYPE_CHEERS_SMART_BUTLER,
        BED_TYPE_CHEERS_Z_SERIES,
        BED_TYPE_NOWSLEEP,
        BED_TYPE_WHALE_SLEEP,
        BED_TYPE_SS_SLEEP,
        BED_TYPE_INNOVA_SLEEP,
        BED_TYPE_MOTECK_BED_CONTROL,
        BED_TYPE_M_MOTION,
        BED_TYPE_PMT,
        BED_TYPE_SIMMONS_PLUS,
        BED_TYPE_SECRET_MOTIONBED,
        BED_TYPE_SEALY_SMART_LIFE,
        BED_TYPE_COMFORT_ENHANCEMENT3,
        BED_TYPE_ORMATEK_SMARTBED,
        BED_TYPE_MOTION_BED,
        "ultramatic_smart_bed",
        BED_TYPE_DOUBLESLEEP,
        "symphony",
        BED_TYPE_SLEEPTRACKER,
        BED_TYPE_ISLEEP,
        BED_TYPE_KOMFYD,
        BED_TYPE_KOMFYD_SEATING,
        BED_TYPE_COMFYDS,
        BED_TYPE_RIZE,
        "rize_home",
        "superior_sleep",
        "meisemobell",
        BED_TYPE_GMMOTOR,
        BED_TYPE_GMMOTORS_302,
        BED_TYPE_MOTOMOTION,
        "bedgear",
        "l2motion",
        BED_TYPE_ERGOBED,
        BED_TYPE_MOODBASE,
        BED_TYPE_VIVASLEEP,
        BED_TYPE_HOLLYWOOD_DREAMS,
        "suta",
        BED_TYPE_TRUEMOTION,
        "hush_base",
        "silksnow",
        "luuna",
        "dorsal",
        "mline",
        "sinca_comfort",
        "berun",
        "nerum",
        BED_TYPE_CHEERS_SMART_BED,
        "cheerssleep",
        "easyctrl",
        "ergo_wellness",
        BED_TYPE_ERGOGUEST,
        BED_TYPE_LEGGETT_LP_LEGACY,
        *STARCODE_FAMILY.direct,
    }
)
# The step that asks a new bed's app: its family's question, else its declared questions.
_APP_SETUP_STEPS: Final[dict[str, str]] = {
    BED_TYPE_HOMELINK: "homelink",
    BED_TYPE_ERGOBQ: "profile_questions",
    **dict.fromkeys(_DECLARED_QUESTION_ROUTES, "profile_questions"),
    **{bed_type: family.step for family in APP_FAMILIES for bed_type in family.asks},
}


def _name_rule_setup_name(bed_type: str | None, name: str | None) -> dict[str, str]:
    """Keep the raw Bluetooth name an app name rule reads, never the display name."""
    if (
        bed_type not in NAME_RULE_VARIANTS_BY_BED_TYPE
        and bed_type not in (
            BED_TYPE_GMCONTROL, BED_TYPE_GMMOTOR, BED_TYPE_MOTOMOTION, BED_TYPE_MOTOSLEEP, "bedgear", "l2motion", BED_TYPE_MOODBASE,
            BED_TYPE_VIVASLEEP, BED_TYPE_HOLLYWOOD_DREAMS, "suta", BED_TYPE_TRUEMOTION, *RICHMAT_LEGACY_BED_TYPES,
            BED_TYPE_RICHMAT_THOMAS, BED_TYPE_ERGOGUEST, *YZM_BED_TYPES,
        )
    ) or name is None or is_mac_like_name(name):
        return {}
    return {CONF_BLE_DEVICE_NAME: name}


def _svane_fixed_settings(variant: str) -> dict[str, Any]:
    """Return the settings a Svane Remote profile fixes; Jensen LinOn fixes none."""
    if variant not in SVANE_VARIANTS:
        raise ValueError("Unknown Svane Remote profile")
    if variant == SVANE_VARIANT_JENSEN_LINON:
        return {}
    return {
        CONF_MOTOR_COUNT: 2,
        CONF_HAS_MASSAGE: False,
        CONF_DISABLE_ANGLE_SENSING: True,
        CONF_MOTOR_PULSE_USER_SET: False,
    }


def _motor_count_options(
    bed_type: str | None,
    protocol_variant: str = DEFAULT_PROTOCOL_VARIANT,
) -> list[int]:
    """Return motor counts supported by the selected protocol."""
    if bed_type == BED_TYPE_FLEXSTEEL_PULSE:
        from .profiles.flexsteel_pulse import MODELS

        model = MODELS.get(protocol_variant)
        return [1, 2, 3] if model is None or model.key.startswith("ashley") else [max(1, model.motors)]
    if bed_type == BED_TYPE_SMARTOFFICE:
        return [smartoffice.MOTOR_COUNTS.get(protocol_variant, DEFAULT_MOTOR_COUNT)]
    if bed_type == BED_TYPE_OKIN_REMOTE_BTS:
        from .profiles.okin_remote_bts import LAYOUTS

        layout = LAYOUTS.get(protocol_variant)
        return [len(layout.axes)] if layout is not None else [1, 2, 3, 4]
    if bed_type == "flexx_motion":
        from .profiles.flexx_motion import PROFILES as FLEXX_PROFILES

        profile = FLEXX_PROFILES.get(protocol_variant)
        return [profile.motor_count] if profile is not None else [2]
    if bed_type == BED_TYPE_ALYA:
        return [int(protocol_variant.rsplit("_", 1)[-1])] if protocol_variant in ALYA_LAYOUTS else [2]
    if bed_type == BED_TYPE_AMINACH_CONTROL:
        return [1]
    if bed_type == BED_TYPE_LEGGETT_WILINKE and protocol_variant == lp_control.VARIANT:
        return sorted({len(motors) for motors in lp_control.MOTORS.values()})
    if bed_type == BED_TYPE_BANVILLE:
        from .profiles.banville import PROFILES as BANVILLE_PROFILES

        profile = BANVILLE_PROFILES.get(protocol_variant)
        return [profile.motors] if profile is not None else [2]
    if bed_type == BED_TYPE_DEWERT_SMART_REMOTE:
        from .profiles.dewert_smart_remote import MOTOR_COUNTS

        return [MOTOR_COUNTS.get(protocol_variant, DEFAULT_MOTOR_COUNT)]
    if bed_type in MOTECK_TBA3_BED_TYPES:
        return [2, 3]
    if bed_type in {BED_TYPE_MOTECK_TBA5, BED_TYPE_PMT}:
        return [1, 2]
    if bed_type == BED_TYPE_ZINUS:
        from .profiles.zinus import B800

        return [4] if protocol_variant == B800 else [2]
    if bed_type in {BED_TYPE_AMINACH, BED_TYPE_AMINACH_BASIC, BED_TYPE_CHEERS_SMART_BUTLER, "relax_motion"}:
        return [1, 2, 3]
    if bed_type == BED_TYPE_BETTERLIVING2:
        return [2, 3]
    if bed_type == BED_TYPE_SVANE and protocol_variant != SVANE_VARIANT_JENSEN_LINON:
        return [2]
    if bed_type in {BED_TYPE_RESTFUL, BED_TYPE_RIZE_REMEDY_II}:
        return [3]
    if bed_type == BED_TYPE_STARCODE_M5X5:
        return [2]
    if bed_type == "ultramatic_smart_bed":
        return [2]  # Compatibility field; the app controls are declared explicitly.
    if bed_type in {
        BED_TYPE_OKIN_RF_ECO_BT, BED_TYPE_CHEERS_SMART_BED, BED_TYPE_ICTRL_B1,
        BED_TYPE_LENART_WALL_BED, BED_TYPE_SOFASIS_HOME, BED_TYPE_STAGEHANDS,
    }:
        return [1]
    if bed_type in {BED_TYPE_FURNIMOVE, BED_TYPE_M_MOTION}:
        return [1, 2, 3, 4]
    if bed_type == "cheerssleep":
        return [1, 2, 3, 4]  # The chosen page derives this count, including AS-100's lift.
    if bed_type == "smartbed":
        if protocol_variant in ("headboard126", "headboard265", "cb1221"):
            return [2]
        if protocol_variant in ("standard", "cb", "dacheng"):
            return [2, 3, 4]
        return [2, 3, 4, 5]
    if bed_type == "symphony":
        return [1, 2, 3, 4, 5]
    if bed_type in (BED_TYPE_DAUPHIN, BED_TYPE_LANGJUE):
        # Hidden and derived from the selected model, including five-motor layouts.
        return [2, 3, 4, 5]
    if bed_type in {
        *OKIN_BEDDING_APP_BED_TYPES,
        BED_TYPE_MINAMOTO,
        BED_TYPE_SIMMONS,
        BED_TYPE_VINDO,
        BED_TYPE_LOWRIDER,
        BED_TYPE_POWER_BOB_PLUS,
        BED_TYPE_CUSTOMATIC_CLARITY,
        BED_TYPE_CUSTOMATIC_JEROMES,
        # The bed reports its motors. The stored count is fixed and unused.
        BED_TYPE_AUPING,
        BED_TYPE_MOK_PLANET,  # One product, with back and legs.
        # These air mattresses have no motors. Keep the stored count fixed and unused.
        BED_TYPE_ADAPTIQ,
        BED_TYPE_AIRELOOM_ADAPT,
        BED_TYPE_IBEDFLEX,
        BED_TYPE_AIRWAVY,
        BED_TYPE_AUTO_PILOT_2,
        BED_TYPE_GHOSTBED_TOPPER,
        BED_TYPE_MASSAGE_MATTRESS,
        BED_TYPE_FANGCHUIBO,
        BED_TYPE_KING_CARE,
        BED_TYPE_LOGICDATA_AIR_PUMP,
    }:
        return [2]
    if bed_type in {BED_TYPE_CUSTOMATIC_REMEDY, BED_TYPE_KINGTRONIC, BED_TYPE_ADJUSTABLE_LUMBAR, BED_TYPE_ADJUSTABLE_BED, BED_TYPE_N32_MOTION_BED}:
        return [3]
    if bed_type in RICHMAT_MH_BED_TYPES:
        # The selected app model's catalog fixes the axes; the count is unused.
        return [2]
    if bed_type == BED_TYPE_OCTO and protocol_variant != OCTO_VARIANT_STAR2:
        return [1, 2, 3, 4]
    if bed_type == BED_TYPE_OKIN_CST:
        return [3] if protocol_variant in OKIN_CST_THREE_MOTOR_VARIANTS else [2]
    if bed_type == BED_TYPE_SOLACE and protocol_variant in (
        SOLACE_VARIANT_WOOSA, SOLACE_VARIANT_SOPHIE, SOLACE_VARIANT_SLEEP_SOPHIE,
        SOLACE_VARIANT_MOTION_FLEX,
    ):
        return [2]
    return [2, 3, 4]


def _is_valid_motor_count(
    bed_type: str | None,
    protocol_variant: str,
    motor_count: int,
) -> bool:
    """Return whether a motor count is valid for the selected protocol."""
    return motor_count in _motor_count_options(bed_type, protocol_variant)


def _richmat_mh_variant_error(
    bed_type: str | None, protocol_variant: str | None, name: str | None
) -> str | None:
    """Return a form error when the Richmat MH app could not resolve the model."""
    if bed_type not in RICHMAT_MH_APPS:
        return None
    from .beds.richmat_mh.controller import resolve_model

    name = None if is_mac_like_name(name) else name
    _model, problem = resolve_model(RICHMAT_MH_APPS[bed_type], protocol_variant, name)
    return f"richmat_mh_{problem}" if problem else None


def _invalid_pulse_count(bed_type: str | None, pulse_count: int) -> bool:
    """Keep these 100 ms app profiles within HA's 0.1-60 s press window."""
    low, high = ZSERIES_PULSE_COUNT_RANGE
    return bed_type in {BED_TYPE_ZSERIES, BED_TYPE_RIZE_REMEDY_II} and not low <= pulse_count <= high


def _normalize_fixed_motor_count(
    bed_type: str | None,
    protocol_variant: str,
    motor_count: int,
) -> int:
    """Replace a stale form value when the profile fixes the motor count."""
    options = _motor_count_options(bed_type, protocol_variant)
    return options[0] if len(options) == 1 else motor_count


def _default_motor_count(
    bed_type: str | None,
    device_name: str | None = None,
) -> int:
    """Return the default motor count, including the historical OCTO RTV fallback."""
    if bed_type in (BED_TYPE_AMINACH, BED_TYPE_AMINACH_BASIC):
        from .profiles.aminach import PROFILES

        return PROFILES[bed_type].default_motor_count
    if (
        bed_type == BED_TYPE_OCTO
        and device_name is not None
        and device_name.strip().lower().startswith("rtv")
    ):
        return 1
    if bed_type in {
        BED_TYPE_OKIN_CST, BED_TYPE_CUSTOMATIC_REMEDY, BED_TYPE_RESTFUL, BED_TYPE_RIZE_REMEDY_II
    }:
        return 3
    return DEFAULT_MOTOR_COUNT


def _shared_receiver_choice(result: DetectionResult) -> bool:
    alternatives = result.ambiguous_types or ()
    return (
        result.bed_type == BED_TYPE_SUTA and BED_TYPE_TRUEMOTION in alternatives
        or result.bed_type == BED_TYPE_LINAK and BED_TYPE_VINDO in alternatives
        or result.bed_type == BED_TYPE_OCTO and BED_TYPE_COSYWORLD in alternatives
        or result.bed_type == BED_TYPE_RICHMAT and BED_TYPE_AEROFLEX in alternatives
        or "app_hint:bedtech_bt9000" in result.signals and BED_TYPE_BEDTECH in alternatives
        or result.bed_type in (BED_TYPE_REVERIE, BED_TYPE_REVERIE_NIGHTSTAND)
        and BED_TYPE_PURPLE_POWERBASE in alternatives
    )


def _confident_auto_detect(result: DetectionResult) -> str | None:
    """Return the detected bed type only for a high-confidence, unambiguous match.

    An explicit app hint does not defeat a confident receiver or name route.
    Shared app transports stay below the threshold and require a choice.
    """
    if (
        result.bed_type is not None
        and result.confidence >= _AUTO_DETECT_MIN_CONFIDENCE
        and not (
            result.bed_type == BED_TYPE_OCTO
            and BED_TYPE_COSYWORLD in (result.ambiguous_types or ())
        )
        and not any(
            candidate not in _EXPLICIT_APP_HINTS for candidate in (result.ambiguous_types or ())
        )
    ):
        return result.bed_type
    return None


def _starcode_initial_transport(data: Mapping[str, Any], observed_name: str | None) -> str | None:
    """Resolve D from an explicit choice or original BLE identity, never a label."""
    from .beds.starcode.abm5_4_profiles import constructor_selector

    selected = data.get(CONF_STARCODE_TRANSPORT_SELECTOR)
    if isinstance(selected, str) and selected and selected != "auto":
        return selected
    original = data.get(CONF_BLE_DEVICE_NAME)
    if not isinstance(original, str) or not original:
        original = observed_name
    return constructor_selector(original) if isinstance(original, str) and original else None


def _starcode_setup_transport_present(client: BleakClient, selector: str) -> bool:
    """Require both selected app roles under their exact service UUID."""
    from .beds.starcode.abm5_4_profiles import TRANSPORTS

    transport = TRANSPORTS[selector]
    for service in client.services:
        if service.uuid.lower() == transport.service:
            roles = {char.uuid.lower() for char in service.characteristics}
            if {transport.write, transport.notify}.issubset(roles):
                return True
    return False


def starcode_live_transport_valid(hass: HomeAssistant, entry_id: str, selector: str) -> bool | None:
    """Check an entry's connected receiver without connecting or disturbing its link."""
    from bleak.exc import BleakError

    from .coordinator import AdjustableBedCoordinator

    runtime = loaded_runtime(hass, entry_id)
    if not isinstance(runtime, AdjustableBedCoordinator):
        return None
    client = runtime.client
    if client is None or client.is_connected is not True:
        return None
    try:
        if client.services is None:
            return None
        return _starcode_setup_transport_present(client, selector)
    except BleakError:
        # A just-connected client may not have completed GATT discovery.
        return None


def _sleep_assist_pro_receiver(data: Mapping[str, Any]) -> tuple[str, str, bool]:
    """Identify the requested GATT roles independently of the remote's buttons."""
    profile = sleep_assist_pro.selected(data)
    return data[CONF_ADDRESS].casefold(), profile.route, profile.indication


def _sleep_assist_pro_matches(client: BleakClient, data: Mapping[str, Any]) -> bool:
    """Require the selected receiver's write and notification roles on this link."""
    from bleak.exc import BleakError

    try:
        return (
            client.is_connected
            and client.address.casefold() == data[CONF_ADDRESS].casefold()
            and sleep_assist_pro.gatt_roles(client.services, sleep_assist_pro.selected(data)) is not None
        )
    except (BleakError, ValueError):
        return False


def sleep_assist_pro_live_match(
    hass: HomeAssistant, entry_id: str, data: Mapping[str, Any],
) -> bool | None:
    """Use the existing link when available, without disconnecting a working bed."""
    from .coordinator import AdjustableBedCoordinator

    runtime = loaded_runtime(hass, entry_id)
    if not isinstance(runtime, AdjustableBedCoordinator):
        return None
    client = runtime.client
    if client is None or not client.is_connected:
        return None
    return _sleep_assist_pro_matches(client, data)


def _limoss_remote_errors(data: dict[str, Any]) -> dict[str, str]:
    from .beds.limoss.remote import validate_limoss_remote_profile

    if data.get(CONF_PRODUCT_TYPE) not in PRODUCT_TYPES:
        return {CONF_PRODUCT_TYPE: "limoss_remote_product_required"}
    reverse = tuple(data.get(key, False) for key in CONF_REVERSE_MOTORS)
    try:
        validate_limoss_remote_profile(
            data[CONF_PRODUCT_TYPE],
            data.get(CONF_HAS_LIGHT, False),
            data.get(CONF_HAS_MASSAGE, False),
            (reverse[0], reverse[1], reverse[2], reverse[3]),
            data.get(CONF_LIMOSS_REMOTE_THEME),
        )
    except TypeError, ValueError:
        return {"base": "limoss_remote_invalid"}
    return {}


def _vibradorm_app_data(
    previous: Mapping[str, Any], submitted: Mapping[str, Any]
) -> dict[str, Any]:
    """Normalize explicit fresh defaults and clear incompatible retained state."""
    data = dict(previous)
    updates = dict(submitted)
    if CONF_VIBRADORM_APP_PROFILE in submitted and submitted[
        CONF_VIBRADORM_APP_PROFILE
    ] != previous.get(CONF_VIBRADORM_APP_PROFILE):
        for key in (*VIBRADORM_APP_CONFIG_KEYS - {CONF_VIBRADORM_APP_PROFILE}, CONF_HAS_MASSAGE):
            data.pop(key, None)
            updates.pop(key, None)
        data.pop(CONF_VIBRADORM_APP_METADATA, None)
        updates.pop(CONF_VIBRADORM_APP_METADATA, None)
    data.update(updates)
    app = data.get(CONF_VIBRADORM_APP_PROFILE)
    restored = data.get(CONF_VIBRADORM_RESTORED, False) if app == "caresse" else False
    data[CONF_VIBRADORM_RESTORED] = restored
    if app in VIBRADORM_NORDIC_APPS:
        from .beds.vibradorm.app_state import FRESH_FLOOR_DEFAULT
        from .profiles.vibradorm import app_remotes

        remotes = app_remotes(app)

        remote = data.get(CONF_VIBRADORM_VMAT_REMOTE)
        selected = remotes.get(remote) if isinstance(remote, str) else None
        if selected is not None:
            data[CONF_VIBRADORM_CONTROL_TYPE] = str(selected.control_type)
            for key, flag in (
                (CONF_VIBRADORM_FLOOR_LIGHT, selected.floor_light),
                (CONF_VIBRADORM_RGB, selected.rgb),
                (CONF_HAS_MASSAGE, selected.massage),
                (CONF_VIBRADORM_LIGHT_EXTENSION, selected.light_extension),
            ):
                data[key] = flag
            if data.get(CONF_VIBRADORM_VMAT_REMOTE) != previous.get(CONF_VIBRADORM_VMAT_REMOTE):
                data.pop(CONF_VIBRADORM_APP_METADATA, None)
                data[CONF_VIBRADORM_FLOOR_DEFAULT] = FRESH_FLOOR_DEFAULT
            else:
                data.setdefault(CONF_VIBRADORM_FLOOR_DEFAULT, FRESH_FLOOR_DEFAULT)
        return data
    data.pop(CONF_VIBRADORM_VMAT_REMOTE, None)
    if not restored:
        data[CONF_VIBRADORM_CONTROL_TYPE] = (
            data.get(CONF_VIBRADORM_CONTROL_TYPE, "5") if app == "werkmeister" else "2"
        )
        data[CONF_VIBRADORM_FLOOR_LIGHT] = app == "werkmeister"
        for key in (CONF_VIBRADORM_RGB, CONF_HAS_MASSAGE, CONF_VIBRADORM_LIGHT_EXTENSION):
            data[key] = False
        data[CONF_VIBRADORM_FLOOR_DEFAULT] = 6
    else:
        if (
            not previous.get(CONF_VIBRADORM_RESTORED, False)
            and CONF_VIBRADORM_FLOOR_DEFAULT not in submitted
        ):
            # The fresh profile's hidden default is not a retained preference,
            # but a level answered on the same form is.
            data.pop(CONF_VIBRADORM_FLOOR_DEFAULT, None)
        data.setdefault(CONF_VIBRADORM_CONTROL_TYPE, "2")
        for key in (
            CONF_VIBRADORM_FLOOR_LIGHT,
            CONF_VIBRADORM_RGB,
            CONF_HAS_MASSAGE,
            CONF_VIBRADORM_LIGHT_EXTENSION,
        ):
            data.setdefault(key, False)
        data.setdefault(
            CONF_VIBRADORM_FLOOR_DEFAULT, 6 if data[CONF_VIBRADORM_LIGHT_EXTENSION] else 8
        )
    return data


def _vibradorm_app_errors(data: Mapping[str, Any]) -> dict[str, str]:
    """Validate the controller's immutable profile before making any BLE request."""
    from .profiles.vibradorm import validate_vibradorm_app_profile

    if data.get(CONF_VIBRADORM_APP_PROFILE) not in VIBRADORM_APP_PROFILES:
        return {CONF_VIBRADORM_APP_PROFILE: "vibradorm_app_required"}
    stored_control = data.get(CONF_VIBRADORM_CONTROL_TYPE)
    if isinstance(stored_control, bool) or not isinstance(stored_control, (int, str)):
        return {CONF_VIBRADORM_CONTROL_TYPE: "vibradorm_app_invalid"}
    if data[CONF_VIBRADORM_APP_PROFILE] in VIBRADORM_NORDIC_APPS:
        from .profiles.vibradorm import app_remotes

        if data.get(CONF_VIBRADORM_VMAT_REMOTE) not in app_remotes(data[CONF_VIBRADORM_APP_PROFILE]):
            return {CONF_VIBRADORM_VMAT_REMOTE: "vibradorm_app_invalid"}
    choices = (
        VIBRADORM_WERKMEISTER_CONTROLS
        if data[CONF_VIBRADORM_APP_PROFILE] == "werkmeister"
        else VIBRADORM_RESTORED_CONTROLS
    )
    if data[CONF_VIBRADORM_APP_PROFILE] not in VIBRADORM_NORDIC_APPS and stored_control not in choices:
        return {CONF_VIBRADORM_CONTROL_TYPE: "vibradorm_app_invalid"}
    floor_default = data.get(CONF_VIBRADORM_FLOOR_DEFAULT)
    if (
        isinstance(floor_default, bool)
        or not isinstance(floor_default, int)
        or not 1 <= floor_default <= 8
    ):
        return {CONF_VIBRADORM_FLOOR_DEFAULT: "vibradorm_app_invalid"}
    try:
        validate_vibradorm_app_profile(
            data[CONF_VIBRADORM_APP_PROFILE],
            "other" if stored_control == "other" else int(stored_control),
            restored=data.get(CONF_VIBRADORM_RESTORED, False),
            floor_light=data.get(CONF_VIBRADORM_FLOOR_LIGHT),
            rgb=data.get(CONF_VIBRADORM_RGB, False),
            massage=data.get(CONF_HAS_MASSAGE, False),
            light_extension=data.get(CONF_VIBRADORM_LIGHT_EXTENSION, False),
            remote=data.get(CONF_VIBRADORM_VMAT_REMOTE),
        )
    except TypeError, ValueError:
        return {"base": "vibradorm_app_invalid"}
    return {}


def _vmatbasic_data(previous: Mapping[str, Any], submitted: Mapping[str, Any]) -> dict[str, Any]:
    data = dict(previous)
    if CONF_VMATBASIC_PROFILE in submitted and submitted[CONF_VMATBASIC_PROFILE] != previous.get(
        CONF_VMATBASIC_PROFILE
    ):
        # The old product's settings go; the ones answered for the new one stay.
        for key in VMATBASIC_CONFIG_KEYS - {CONF_VMATBASIC_PROFILE}:
            data.pop(key, None)
    data.update(submitted)
    if data.get(CONF_VMATBASIC_PROFILE) == "basic":
        for key in VMATBASIC_CONFIG_KEYS - {CONF_VMATBASIC_PROFILE}:
            data.pop(key, None)
    data.update(
        {
            CONF_MOTOR_COUNT: 2,
            CONF_HAS_MASSAGE: False,
            CONF_DISABLE_ANGLE_SENSING: True,
            CONF_MOTOR_PULSE_COUNT: 34,
            CONF_MOTOR_PULSE_DELAY_MS: 30,
            CONF_MOTOR_PULSE_USER_SET: False,
        }
    )
    return data


def _vmatbasic_errors(data: Mapping[str, Any]) -> dict[str, str]:
    from .profiles.vmatbasic import integer

    profile = data.get(CONF_VMATBASIC_PROFILE)
    if not isinstance(profile, str) or profile not in VMATBASIC_PROFILES:
        return {CONF_VMATBASIC_PROFILE: "vmatbasic_required"}
    for key, minimum, maximum in (
        (
            CONF_VMATBASIC_FLOOR_LEVEL,
            1 if profile == "xtbox" else 0,
            6 if profile == "xtbox" else 255,
        ),
        (CONF_VMATBASIC_FLOOR_MINUTES, 0, 255 if profile == "xtbox" else 1439),
    ):
        if key in data:
            try:
                integer(data[key], minimum, maximum)
            except ValueError:
                return {key: "vmatbasic_invalid"}
    return {}


def _show_profile_fields(
    schema: dict[vol.Marker, Any],
    bed_type: str | None,
    variant: str | None,
    rows: Mapping[str, tuple[str | None, str]] | None = None,
    field: str = CONF_BED_TYPE,
    keep: Collection[str] = frozenset(),
) -> None:
    """Fit a generic form to the selected profile.

    Configure offers Svane's app profiles by name rather than every variant
    slug; setup asks them in the Jensen / Svane family step. A form with a
    bed-type or route choice (``field``) hides each generic field for the rows
    whose profile sets it itself; a form for one profile drops them. Fields in
    ``keep`` are the profile's own questions and stay as they are.
    """
    if bed_type == BED_TYPE_SVANE and (rows is None or field != CONF_BED_TYPE):
        if variant not in SVANE_VARIANTS:
            variant = VARIANT_AUTO
        for marker in tuple(schema):
            if marker.schema == CONF_PROTOCOL_VARIANT:
                del schema[marker]
        schema[vol.Optional(CONF_PROTOCOL_VARIANT, default=variant)] = vol.In(SVANE_VARIANTS)
    if rows is not None:
        if field != CONF_BED_TYPE and CONF_PROTOCOL_VARIANT in hidden_generic_fields(
            bed_type, variant
        ):
            # A route field cannot hide itself; the profile owns the route.
            _hide_owned_generic_fields(schema, bed_type, variant, keep)
        _condition_owned_generic_fields(schema, rows, field, keep)
    else:
        _hide_owned_generic_fields(schema, bed_type, variant, keep)


def _keeson_route_label(bed_type: str, variant: str | None) -> str:
    """Label one exact Keeson answer: its app row, or its bed type or route."""
    if variant is None:
        return bed_type_label(bed_type)
    if (bed_type, variant) in APP_VARIANT_CHOICES:
        return APP_VARIANT_CHOICES[bed_type, variant]
    return (get_variants_for_bed_type(bed_type) or {}).get(variant, variant)


# The settings _apply_route_defaults replaces for a newly chosen route.
_ROUTE_DEFAULT_KEYS: Final = (
    CONF_PROTOCOL_VARIANT,
    CONF_MOTOR_COUNT,
    CONF_MOTOR_PULSE_COUNT,
    CONF_MOTOR_PULSE_DELAY_MS,
    CONF_MOTOR_PULSE_USER_SET,
    CONF_DISABLE_ANGLE_SENSING,
)


def _okin_receiver_cadence(data: dict[str, Any], bed_type: str, variant: str | None) -> None:
    """Give an Okin 13 or 15 series receiver the cadence it had as the okin_ffe bed type.

    Only a new bed started on that route calls this, as the setup answer and
    detection that used to choose that bed type start it. Keeson's own remote
    question keeps the route's default.
    """
    if (bed_type, variant) == (BED_TYPE_KEESON, KEESON_VARIANT_OKIN):
        data[CONF_MOTOR_PULSE_COUNT], data[CONF_MOTOR_PULSE_DELAY_MS] = (
            OKIN_RECEIVER_PULSE_DEFAULTS
        )


def _apply_route_defaults(data: dict[str, Any], bed_type: str, variant: str | None) -> None:
    """Give a newly chosen route the defaults Configure gives a bed-type change."""
    data[CONF_BED_TYPE] = bed_type
    variants = get_variants_for_bed_type(bed_type)
    if variant is None and variants and not is_valid_variant_for_bed_type(bed_type, VARIANT_AUTO):
        # A model question that suggests its own answer (from the Bluetooth name,
        # say) decides it for the new route; the previous route's answer does not.
        profile = setup_profile_for({CONF_BED_TYPE: bed_type})
        question = next(
            (q for q in profile.questions if q.key == CONF_PROTOCOL_VARIANT), None
        ) if profile is not None else None
        if question is not None and callable(question.default):
            staged = {key: value for key, value in data.items() if key != CONF_PROTOCOL_VARIANT}
            suggested = question.default(staged)
            variant = suggested if isinstance(suggested, str) and suggested in variants else None
            if variant is None:
                data.pop(CONF_PROTOCOL_VARIANT, None)
                variants = {}
    if variant is None and variants:
        variant = (
            VARIANT_AUTO
            if is_valid_variant_for_bed_type(bed_type, VARIANT_AUTO)
            else next(iter(variants))
        )
    if variant is None:
        data.pop(CONF_PROTOCOL_VARIANT, None)
    else:
        data[CONF_PROTOCOL_VARIANT] = variant
    route_variant = variant or VARIANT_AUTO
    motor_counts = _motor_count_options(bed_type, route_variant)
    if data.get(CONF_MOTOR_COUNT) not in motor_counts:
        data[CONF_MOTOR_COUNT] = motor_counts[0]
    pulse_count, pulse_delay = get_motor_pulse_defaults(bed_type, route_variant)
    data[CONF_MOTOR_PULSE_COUNT] = pulse_count
    data[CONF_MOTOR_PULSE_DELAY_MS] = pulse_delay
    data[CONF_MOTOR_PULSE_USER_SET] = False
    # A new route reads its position exactly when it reports one.
    data.pop(CONF_DISABLE_ANGLE_SENSING, None)


def _configure_questions(
    data: Mapping[str, Any], saved_bed_type: object = None
) -> SetupProfile | None:
    """Return the declared questions Configure asks.

    An entry already on a managed family changes its route only through the
    guided change, so Configure leaves the family's route questions out. An
    entry switching in from another bed type still answers them here.
    """
    from .setup_questions import setup_profile_for

    # Sealy's receiver identity is saved only by a verified Reconfigure flow.
    if _is_dr_oz(data) or data.get(CONF_BED_TYPE) in (
        BED_TYPE_QMS_TRIMIX, BED_TYPE_ADJUSTABLE_LIFT_BED,
        BED_TYPE_JD_JINGZAO, BED_TYPE_COMFORTBASE_ORE, BED_TYPE_LATTOFLEX,
        BED_TYPE_LUFFABENZPRO3, BED_TYPE_OKIN_COWAY, BED_TYPE_MLILY_CLASSIC, BED_TYPE_SEALY_SMART_LIFE,
        BED_TYPE_AEROFLEX_BED, BED_TYPE_TEMPUR_CHINA, BED_TYPE_PMT, BED_TYPE_SIMMONS_PLUS,
        # Setup and Reconfigure identify the Gen2 receiver before offering split head.
        BED_TYPE_LEGGETT_GEN2,
        # Only Setup and Reconfigure qualify the mattress name and writer.
        BED_TYPE_SMART_MATTRESS_PRO,
        # Setup and Reconfigure check the status channel an ErgoGuest sleep page needs.
        BED_TYPE_ERGOGUEST,
    ):
        return None
    profile = setup_profile_for(data)
    if profile is None or not profile.questions:
        return None
    if richmat_blbm.is_route(data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT)):
        # Reconfigure checks and reviews any change into or out of the restored layout.
        if data.get(CONF_PRODUCT_TYPE) == richmat_blbm.RESTORED_LAYOUT:
            return dataclasses.replace(profile, questions=())
        choices = {
            key: layout.label for key, layout in richmat_blbm.LAYOUTS.items()
            if key != richmat_blbm.RESTORED_LAYOUT
        }
        return dataclasses.replace(
            profile,
            questions=(Question(CONF_PRODUCT_TYPE, choices),),
            validate=lambda candidate: (
                {} if candidate.get(CONF_PRODUCT_TYPE) in choices
                else {CONF_PRODUCT_TYPE: "richmat_classic_layout"}
            ),
        )
    saved = data.get(CONF_BED_TYPE) if saved_bed_type is None else saved_bed_type
    family = next(
        (
            family
            for family in GUIDED_FAMILIES
            if data.get(CONF_BED_TYPE) in family.managed and saved in family.managed
        ),
        None,
    )
    route_keys = set(family.route_keys) if family is not None else set()
    if data.get(CONF_BED_TYPE) == BED_TYPE_STAREEP:
        route_keys.add(CONF_STAREEP_APP_PROFILE)
    return dataclasses.replace(
        profile,
        questions=tuple(q for q in profile.questions if q.key not in route_keys),
    )


def _condition_fields(profile: SetupProfile) -> frozenset[str]:
    """Return the questions whose answers decide whether others are shown."""
    return frozenset(
        field for question in profile.questions for field in question.condition_fields()
    )


def _form_key(question: Question) -> str:
    """Return the form field a question is asked as.

    Profiles store "Disable angle sensing", but every form asks the positive
    "Read bed position", so its answer is inverted on the way in and out.
    """
    return CONF_READ_POSITIONS if question.key == CONF_DISABLE_ANGLE_SENSING else question.key


def _question_field(
    question: Question,
    data: Mapping[str, Any],
    context: FlowContext,
    *,
    visible: FieldCondition | list[FieldCondition] | None = None,
    drivers: Collection[str] = (),
) -> tuple[vol.Marker, Any]:
    """Return one declared question's form marker and validator.

    ``visible`` is the condition that renders as a native conditional field;
    the caller has already settled any other.
    """
    from homeassistant import data_entry_flow

    from .setup_questions import OPTIONAL, REQUIRED

    default = question.default_for(data, context)
    if question.key == CONF_DISABLE_ANGLE_SENSING and isinstance(default, bool):
        # Asked as the positive "Read bed position"; stored as before.
        default = not default
    marker_type = (
        data_entry_flow.Required if default is REQUIRED else data_entry_flow.Optional
    )
    if question.clearable and question.validator is not None:
        # A default would put the old value back when the user empties the field.
        return (
            data_entry_flow.Optional(
                _form_key(question), description={"suggested_value": default},
                visible=visible or None,
            ),
            question.validator,
        )
    options = question.options(data, context)
    picker = (
        _SearchableSelect(
            [SelectOptionDict(value=str(key), label=label) for key, label in options.items()]
        )
        if options
        and not question.multiple
        and (question.searchable or _searchable(options))
        # The picker submits labels, but conditions compare values, so a
        # question other fields depend on stays a dropdown that keeps them.
        and question.key not in drivers
        else None
    )
    marker = marker_type(
        _form_key(question),
        default=(
            vol.UNDEFINED
            if default in (REQUIRED, OPTIONAL)
            else picker.shown(default)
            if picker is not None
            else default
        ),
        visible=visible or None,
    )
    if picker is not None:
        return marker, picker
    if question.multiple:
        if options is None:
            return marker, TextSelector(TextSelectorConfig(multiple=True))
        return marker, SelectSelector(
            SelectSelectorConfig(
                options=[
                    SelectOptionDict(value=str(key), label=label) for key, label in options.items()
                ],
                multiple=True,
                mode=SelectSelectorMode.DROPDOWN,
            )
        )
    if question.validator is not None:
        return marker, question.validator
    if question.text:
        return marker, str
    if options is None:
        return marker, bool
    if all(isinstance(key, int) for key in options):
        # The frontend returns a select's value as text.
        return marker, vol.All(vol.Coerce(int), vol.In(dict(options)))
    return marker, vol.In(dict(options))


def _profile_question_schema(
    profile: SetupProfile,
    data: Mapping[str, Any],
    context: FlowContext,
    *,
    advanced_section: bool = True,
    skip: Collection[str] = (),
    errors: Mapping[str, str] | None = None,
) -> dict[vol.Marker, Any]:
    """Render a profile's questions, its advanced ones in a collapsed section.

    Questions in ``skip`` are not asked; a condition on one is settled by the
    saved setup. The section opens when an error names one of its questions,
    so it shows.
    """
    schema: dict[vol.Marker, Any] = {}
    advanced: dict[vol.Marker, Any] = {}
    shown = {question.key for question in profile.questions} - set(skip)
    drivers = _condition_fields(profile)
    for question in profile.questions:
        if question.key in skip:
            continue
        # A condition on an answer this form does not ask, such as a route
        # Configure leaves to the guided change or an app chosen in an earlier
        # step, is settled by the saved setup. The rest render natively.
        conditions = question.conditions()
        settled = [c for c in conditions if c["field"] not in shown]
        if settled and not is_field_visible(settled, data):
            continue
        marker, validator = _question_field(
            question,
            data,
            context,
            visible=[c for c in conditions if c["field"] in shown] if settled else question.when,
            drivers=drivers,
        )
        (advanced if question.advanced and advanced_section else schema)[marker] = validator
    if advanced:
        named = {marker.schema for marker in advanced} & set(errors or ())
        schema[vol.Optional("advanced")] = section(
            vol.Schema(advanced), {"collapsed": not named}
        )
    return schema


def _profile_answers(
    profile: SetupProfile,
    user_input: Mapping[str, Any],
    data: Mapping[str, Any],
    context: FlowContext,
) -> dict[str, Any]:
    """Return the submitted answers, flattening the Advanced section.

    An untouched Advanced section submits nothing, so its questions keep their
    staged or declared default.
    """
    from .setup_questions import OPTIONAL, REQUIRED

    submitted = {**user_input, **(user_input.get("advanced") or {})}
    answers = {}
    for question in profile.questions:
        if not question.asked({**data, **submitted}):
            # A hidden question is neither required nor saved.
            continue
        if (key := _form_key(question)) in submitted:
            _marker, validator = _question_field(
                question, data, context, drivers=_condition_fields(profile)
            )
            try:
                # The schema coerces a select's text; a direct call gets the same.
                answer = validator(submitted[key])
            except vol.Invalid:
                answer = submitted[key]
            answers[question.key] = (
                not answer if key != question.key and isinstance(answer, bool) else answer
            )
        elif user_input and question.clearable:
            answers[question.key] = ""
        elif user_input and (default := question.default_for(data, context)) not in (
            REQUIRED,
            OPTIONAL,
        ):
            answers[question.key] = default
    return answers


# The one movement timing a user may tune: how many times a tap repeats its
# command (#510). The repeat delay stays each bed's own.
_PULSE_FIELDS: Final = (CONF_MOTOR_PULSE_COUNT,)
# Beds whose taps never read that count, so the field would change nothing.
# Paramount sets its tap length with its own setting; the others time each
# press from their app's own tables.
TAP_COUNT_UNUSED: Final = frozenset(
    {
        BED_TYPE_ADJUSTABLE_LIFT_BED,
        BED_TYPE_DEWERT_SMART_REMOTE,
        BED_TYPE_HASTENS,
        BED_TYPE_HILDING_ANDERS,
        BED_TYPE_AUPING,
        BED_TYPE_LEISI,
        *_MEDELI_LACE_TYPES,
        BED_TYPE_SOFASIS_HOME,
        BED_TYPE_MOK_PLANET,
        BED_TYPE_EMONS,
        BED_TYPE_ADAPTIQ,
        BED_TYPE_AIRELOOM_ADAPT,
        BED_TYPE_IBEDFLEX,
        BED_TYPE_AIRWAVY,
        BED_TYPE_AUTO_PILOT_2,
        BED_TYPE_GHOSTBED_TOPPER,
        BED_TYPE_MASSAGE_MATTRESS,
        BED_TYPE_SLEEPYQ,
        BED_TYPE_FANGCHUIBO,
        BED_TYPE_KING_CARE,
        "paramount",
        BED_TYPE_GOODVIBE,
        BED_TYPE_GALAXY,
        *RICHMAT_REMOTE_APPS,
        BED_TYPE_MLILY,
        BED_TYPE_BOBPOWERBASE,
        BED_TYPE_MOTOMOTION,
        BED_TYPE_PURPLE_POWERBASE,
        BED_TYPE_SKYE_NIGHTSTAND,
        BED_TYPE_REVERIE,
        "smartbed",
    }
)
_PULSE_COUNT_RANGE: Final = (1, 100)
_ANGLE_LIMITS: Final[dict[str, float]] = {
    CONF_BACK_MAX_ANGLE: DEFAULT_BACK_MAX_ANGLE,
    CONF_LEGS_MAX_ANGLE: DEFAULT_LEGS_MAX_ANGLE,
}
_TEXT: Final = TextSelector(TextSelectorConfig())
_CONNECTION_MODE_SELECTOR: Final = SelectSelector(
    SelectSelectorConfig(
        options=[CONNECTION_MODE_RELEASE, CONNECTION_MODE_IDLE, CONNECTION_MODE_ALWAYS],
        translation_key="connection_mode",
        mode=SelectSelectorMode.LIST,
    )
)
_IDLE_SECONDS_SELECTOR: Final = NumberSelector(
    NumberSelectorConfig(
        min=1,
        max=MAX_IDLE_DISCONNECT_SECONDS,
        step=1,
        mode=NumberSelectorMode.BOX,
        unit_of_measurement="s",
    )
)


def _pulse_count_selector(bed_type: str, saved: object) -> Selector:
    """Return Movement per tap's field, keeping room for a larger saved or default count."""
    high = _PULSE_COUNT_RANGE[1]
    if bed_type in {BED_TYPE_ZSERIES, BED_TYPE_RIZE_REMEDY_II}:
        # These apps' 100 ms taps have their own, longer range.
        high = ZSERIES_PULSE_COUNT_RANGE[1]
    if isinstance(saved, int) and saved > high:
        high = saved
    return NumberSelector(
        NumberSelectorConfig(min=_PULSE_COUNT_RANGE[0], max=high, step=1, mode=NumberSelectorMode.BOX)
    )


def _connection_fields(
    data: Mapping[str, Any], bed_type: str, variant: str
) -> dict[vol.Marker, Any]:
    """Return the connection mode and its idle seconds, shown only for that mode.

    A bed that holds its link whatever the mode says gets neither.
    """
    if connection_mode_is_fixed(bed_type, variant):
        return {}
    from homeassistant import data_entry_flow

    mode = data.get(CONF_CONNECTION_MODE)
    if mode not in (CONNECTION_MODE_RELEASE, CONNECTION_MODE_IDLE, CONNECTION_MODE_ALWAYS):
        mode = default_connection_mode(bed_type, variant)
    seconds = data.get(CONF_IDLE_DISCONNECT_SECONDS, DEFAULT_IDLE_DISCONNECT_SECONDS)
    if not isinstance(seconds, int) or not 1 <= seconds <= MAX_IDLE_DISCONNECT_SECONDS:
        seconds = DEFAULT_IDLE_DISCONNECT_SECONDS
    return {
        vol.Optional(CONF_CONNECTION_MODE, default=mode): _CONNECTION_MODE_SELECTOR,
        data_entry_flow.Optional(
            CONF_IDLE_DISCONNECT_SECONDS,
            default=seconds,
            visible=FieldCondition(
                field=CONF_CONNECTION_MODE,
                operator=ConditionOperator("in"),
                value=[CONNECTION_MODE_IDLE],
            ),
        ): _IDLE_SECONDS_SELECTOR,
    }


def _unused_generic_fields(
    bed_type: str, variant: str | None, data: Mapping[str, Any]
) -> set[str]:
    """Return the generic settings a route ignores or sets itself, which no form shows."""
    unused: set[str] = set()
    if bed_type in TAP_COUNT_UNUSED:
        unused.add(CONF_MOTOR_PULSE_COUNT)
    if not asks_massage(bed_type):
        unused.add(CONF_HAS_MASSAGE)
    if len(_motor_count_options(bed_type, variant or VARIANT_AUTO)) < 2:
        # The route fixes its motor count.
        unused.add(CONF_MOTOR_COUNT)
    fixed = bed_traits(bed_type, variant).max_angles
    if "back" in fixed:
        unused.add(CONF_BACK_MAX_ANGLE)
    if "legs" in fixed:
        unused.add(CONF_LEGS_MAX_ANGLE)
    if CONF_DISABLE_ANGLE_SENSING in hidden_generic_fields(bed_type, variant) or (
        bed_type == BED_TYPE_QPLUS_APP and data.get(CONF_PRODUCT_TYPE) == "MX"
    ):
        unused.add(CONF_READ_POSITIONS)
    return unused


def _settings_fields(
    hass: HomeAssistant,
    data: Mapping[str, Any],
    bed_type: str,
    variant: str,
    keys: Iterable[str],
    defaults: Mapping[str, Any] | None = None,
) -> dict[vol.Marker, Any]:
    """Return the generic settings fields ``keys`` for a route, in that order.

    Each shows its saved value, else the caller's default, else the route's own:
    its movement per tap, its connection mode and so on. ``CONF_CONNECTION_MODE``
    adds its idle seconds too.
    """
    adapters = get_available_adapters(hass)
    route_defaults: dict[str, Any] = {
        CONF_NAME: "Adjustable Bed",
        CONF_MOTOR_COUNT: DEFAULT_MOTOR_COUNT,
        CONF_HAS_MASSAGE: DEFAULT_HAS_MASSAGE,
        CONF_PASSIVE_POSITION_RECONCILIATION: passive_position_reconciliation_default_enabled(
            bed_type
        ),
        CONF_PREFERRED_ADAPTER: ADAPTER_AUTO,
        CONF_MOTOR_PULSE_COUNT: get_motor_pulse_defaults(bed_type, variant)[0],
        **_ANGLE_LIMITS,
        **(defaults or {}),
    }
    validators: dict[str, Any] = {
        CONF_NAME: str,
        CONF_MOTOR_COUNT: vol.All(vol.Coerce(int), vol.In(_motor_count_options(bed_type, variant))),
        CONF_PREFERRED_ADAPTER: vol.In(adapters),
        CONF_MOTOR_PULSE_COUNT: _pulse_count_selector(
            bed_type, data.get(CONF_MOTOR_PULSE_COUNT, route_defaults[CONF_MOTOR_PULSE_COUNT])
        ),
        **dict.fromkeys(_ANGLE_LIMITS, _TEXT),
    }
    fields: dict[vol.Marker, Any] = {}
    for key in keys:
        if key == CONF_CONNECTION_MODE:
            fields.update(_connection_fields(data, bed_type, variant))
            continue
        if key == CONF_READ_POSITIONS:
            default = defaults.get(key) if defaults and key in defaults else reads_positions(
                {CONF_BED_TYPE: bed_type, CONF_PROTOCOL_VARIANT: variant, **data}
            )
            fields[vol.Optional(key, default=bool(default))] = bool
            continue
        default = data.get(key, route_defaults[key])
        if key == CONF_PREFERRED_ADAPTER and default not in adapters:
            # A stored adapter that has gone falls back to automatic.
            default = ADAPTER_AUTO
        elif key in _ANGLE_LIMITS:
            default = str(default)
        fields[vol.Optional(key, default=default)] = validators.get(key, bool)
    return fields


def _parse_settings(
    submitted: Mapping[str, Any], bed_type: str, pulse_defaults: tuple[int, int]
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return the submitted generic settings as stored values, and errors by field.

    Movement per tap and the angle limits become numbers (a blank field takes
    its default), the connection mode keeps its idle seconds, and Read bed
    position stays a form value for ``store_read_positions``. Only the fields
    submitted are returned.
    """
    values: dict[str, Any] = {}
    errors: dict[str, str] = {}
    if CONF_MOTOR_PULSE_COUNT in submitted:
        raw = submitted[CONF_MOTOR_PULSE_COUNT]
        try:
            count = int(float(raw)) if raw not in (None, "") else pulse_defaults[0]
        except ValueError, TypeError:
            errors[CONF_MOTOR_PULSE_COUNT] = "invalid_number"
        else:
            values[CONF_MOTOR_PULSE_COUNT] = count
            if _invalid_pulse_count(bed_type, count):
                # The profile's own range names the limits.
                errors[CONF_MOTOR_PULSE_COUNT] = "invalid_pulse_count_range"
            elif count < _PULSE_COUNT_RANGE[0]:
                # The field bounds the rest; a larger count saved earlier stays valid.
                errors[CONF_MOTOR_PULSE_COUNT] = "invalid_movement_per_tap"
    elif _invalid_pulse_count(bed_type, pulse_defaults[0]):
        errors[CONF_MOTOR_PULSE_COUNT] = "invalid_pulse_count_range"
    if CONF_IDLE_DISCONNECT_SECONDS in submitted:
        try:
            seconds = int(float(submitted[CONF_IDLE_DISCONNECT_SECONDS]))
        except ValueError, TypeError:
            errors[CONF_IDLE_DISCONNECT_SECONDS] = "invalid_idle_seconds"
        else:
            if 1 <= seconds <= MAX_IDLE_DISCONNECT_SECONDS:
                values[CONF_IDLE_DISCONNECT_SECONDS] = seconds
            else:
                errors[CONF_IDLE_DISCONNECT_SECONDS] = "invalid_idle_seconds"
    for key, default in _ANGLE_LIMITS.items():
        if key not in submitted:
            continue
        try:
            values[key] = float(submitted[key] or default)
        except ValueError, TypeError:
            errors[key] = "invalid_angle"
            continue
        if not 0 < values[key] <= 180:
            errors[key] = "invalid_angle"
    return values, errors


def _final_settings_questions(bed_type: str, variant: str | None) -> SetupProfile | None:
    """Return the declared questions a route without an app step asks in its final settings."""
    if bed_type in _APP_SETUP_STEPS:
        return None
    profile = setup_profile(bed_type, variant)
    return profile if profile is not None and profile.questions else None


# Short, single-attempt timeout for the optional setup-time connection probe.
# Keep this small so a failing probe (e.g. the phone app holding the bed's single
# BLE connection) never makes setup feel slow. Generic device information is
# best-effort; standard Octo additionally requires verified PIN access.
_PROBE_TIMEOUT_SECONDS = 15.0

_OCTO_PIN_MESSAGES: Final[dict[OctoPinStatus, str]] = {
    OctoPinStatus.ACCEPTED: "The bed accepted the PIN. Submit to finish setup.",
    OctoPinStatus.NOT_REQUIRED: "This bed does not require a PIN. Submit to finish setup.",
    OctoPinStatus.REQUIRED: "The bed requires a PIN. Enter it below and submit to check again.",
    OctoPinStatus.REJECTED: "The bed rejected the PIN. Correct it below and submit to check again.",
    OctoPinStatus.INCONCLUSIVE: (
        "The PIN could not be checked. This does not mean the PIN is wrong. Wake the bed, "
        "close other apps connected to it and choose **Check again**, or choose **Finish "
        "setup anyway**. If the PIN turns out to be wrong, the bed ignores commands until "
        "you correct it under **Configure**."
    ),
}

# How long the setup probe waits for the bed to advertise before reporting it as
# absent. Deliberately shorter than the pairing wait: someone who just put a bed
# into pairing mode is standing at the bed and expects to wait, while someone
# finishing a setup form is not, and the result step offers Retry either way.
_PROBE_ADVERTISEMENT_WAIT_SECONDS = 10.0


def _row_family(choice: str) -> str | None:
    """Return the family of a bed-type list row: the family its journey asks.

    An answer of a family's question belongs to it, such as a classic Richmat
    app or AdjustableM5X5, though its own bed type opens only its own step.
    """
    bed_type, variant = resolve_bed_type_choice(choice)
    family = answer_family(bed_type, variant) or question_family(bed_type)
    return family.name if family is not None else None


def _with_family(option: SelectOptionDict) -> SelectOptionDict:
    """Label a family member's row "<app> · <family>"; a family row already is.

    Configure lists a family row's own route by its own label, as a member.
    """
    if option["label"] == family_row_label(option["value"]) or (
        family := _row_family(option["value"])
    ) is None:
        return option
    app = option["label"].removesuffix(f" ({family})")
    return SelectOptionDict(value=option["value"], label=f"{app}{FAMILY_ROW_SEPARATOR}{family}")


def _motor_layout(
    controller: BedController | None, motor_count: Any
) -> dict[str, Any] | None:
    """Return the generic motor layout combined controls need on both sides.

    None while it is unknown: no capability controller, or an Octo bed that
    has not reported its motors.
    """
    from .beds.octo.runtime import octo_controller

    if controller is None:
        return None
    octo = octo_controller(controller)
    if octo is not None:
        motor_count = octo.effective_motor_count
        if motor_count is None:
            return None
    return {
        "motor_count": int(motor_count),
        "motor_keys": sorted(spec.key for spec in controller.motor_control_specs),
        "discrete_motor_control": controller.has_discrete_motor_control,
        "supports_motor_control": controller.supports_motor_control,
    }


def _is_dreamotion_108(data: Mapping[str, Any]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_JIECANG_APP
        and data.get(CONF_JIECANG_APP_PROFILE) == JIECANG_DREAMOTION_108
    )


def _is_dr_oz(data: Mapping[str, Any]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_MALOUF_APP
        and data.get(CONF_MALOUF_APP_PROFILE) == APP_PROFILE_DR_OZ
    )


def _is_garvee(data: Mapping[str, Any]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_RICHMAT_APP
        and data.get(CONF_PROTOCOL_VARIANT) == GARVEE_VARIANT
    )


def _is_checked_ore(data: Mapping[str, Any]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_KEESON
        and data.get(CONF_PROTOCOL_VARIANT) in ORE_CHECKED_VARIANTS
    )


def _is_purple_smart_base(data: Mapping[str, Any]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_KEESON
        and data.get(CONF_PROTOCOL_VARIANT) in PURPLE_SMART_BASE_CHOICES
    )


def _skips_setup_connection_probe(bed_type: str | None) -> bool:
    """Return True when setup should avoid a redundant Gen2 connection cycle.

    LP Comfort Connect must establish its first bond during the short pairing
    window. After the explicit pairing attempt, skip the optional read-only probe
    and let ``async_setup_entry`` make the meaningful bonded connection directly.
    The automatic Leggett & Platt setup may turn out to be that bed.
    """
    return bed_type in (BED_TYPE_LEGGETT_GEN2, BED_TYPE_LEGGETT_PLATT)


@dataclass
class CapabilityReport:
    """Result of setup-time connection and optional application PIN checks."""

    device_found: bool = False
    connected: bool = False
    source: str | None = None
    rssi: int | None = None
    via_proxy: bool = False
    service_count: int = 0
    writable_count: int = 0
    bedtech_transport_valid: bool | None = None
    yzm_p1_receiver_valid: bool | None = None
    manufacturer: str | None = None
    model: str | None = None
    position_feedback: bool = False
    error: str | None = None
    aminach_control_route_valid: bool = False
    # The connect was aborted before a link came up, as a bed outside its
    # pairing window does to an adapter it has not paired with.
    connection_aborted: bool = False
    octo_pin_status: OctoPinStatus | None = None
    ibedflex_code_status: CodeStatus | None = None
    leva_receiver_valid: bool | None = None
    hastens_receiver_valid: bool | None = None
    aeroflex_receiver_valid: bool = False
    mattress1st_receiver_valid: bool = False
    mattress1st_bounded_release: bool | None = None
    okin_gateway_receiver_valid: bool = False
    iflex_verified_bed_type: str | None = None
    iflex_receiver_error: str | None = None
    alya_transport_valid: bool | None = None
    gmmotors_302_mismatch: str | None = None
    starcode_transport_valid: bool | None = None
    truemotion_transport_valid: bool | None = None
    avocado_transport_valid: bool | None = None
    jerome_writer_valid: bool | None = None
    avocado_refresh_incomplete: bool = False
    atlas_lift_transport_valid: bool | None = None
    topcare_transport_valid: bool | None = None
    comfort_bed_transport_valid: bool | None = None
    flex_remote_receiver_valid: bool | None = None
    flexx_transport_valid: bool | None = None
    cheers_smart_bed_writer_valid: bool | None = None
    nordic_ergo_transport_valid: bool | None = None
    langjue_receiver_valid: bool | None = None
    movita_transport_valid: bool | None = None
    mlily_classic_transport_valid: bool = False
    qualified_keeson_receiver_valid: bool | None = None
    purple_receiver_valid: bool | None = None
    purple_verified_receiver: tuple[str, str] | None = None
    smartrest_backend_error: SmartrestManagementBackendError | None = None
    a8rm_receiver_verified: bool = False
    ergoguest_transport_valid: bool | None = None
    mattresspoint_uart_valid: bool | None = None
    gmcontrol_writer_valid: bool | None = None
    richmat_blbm_receiver_verified: bool = False
    richmat_blbm_receiver_error: str | None = None
    sleeptime_uart_valid: bool | None = None
    sleeptone_gatt_valid: bool | None = None
    calma_uart_valid: bool | None = None
    dandy_home_writer_valid: bool | None = None
    electrobed_transport_valid: bool | None = None
    qms_trimix_receiver_valid: bool = False
    softide_335_receiver_valid: bool = False
    medeli_lace_motor_count: int | None = None
    lattoflex_axis_mask: int | None = None
    comfortbase_ore_receiver_valid: bool = False
    jd_jingzao_receiver_valid: bool = False
    jd_jingzao_error: str | None = None
    mpe_v2_receiver_valid: bool | None = None
    duroflex_receiver_valid: bool | None = None
    easy_rest_receiver_valid: bool = False
    hilding_anders_receiver_valid: bool = False
    dauphin_receiver_valid: bool = False
    dauphin_receiver_error: str | None = None
    hilding_anders_receiver_error: str | None = None
    emons_receiver_valid: bool = False
    emons_receiver_problem: str | None = None
    banville_receiver_valid: bool | None = None
    harlequin_receiver_valid: bool | None = None
    stareep_receiver: tuple[str, str] | None = None
    stareep_version_106: bool = False
    stareep_base: bool = True
    beyond_sleep_receiver_valid: bool = False
    ambient_transport_valid: bool | None = None
    garvee_receiver_valid: bool | None = None
    vindo_transport_valid: bool | None = None
    sven_transport_valid: bool | None = None
    easyctrl_transport_valid: bool | None = None
    roewa_profile_valid: bool | None = None
    konfurt_transport_valid: bool | None = None
    kingkoil_transport_valid: bool | None = None
    scott_living_transport_valid: bool | None = None
    ortho_falcon_transport_valid: bool | None = None
    ortho_titan_10_address: str | None = None
    starcode_transport_selector: str | None = None
    starcode_ble_device_name: str | None = None
    dorsal_endpoint_error: str | None = None
    ergo_wellness_error: str | None = None
    dr_oz_error: str | None = None
    smartlife_verified: bool = False
    smart_air_key: str | None = None
    smart_zone_bed_error: str | None = None
    lp_comfort_product: int | None = None
    lp_comfort_light_preview: bool = False
    moteck_tba5_error: str | None = None
    cheers_smart_butler_gatt_valid: bool = False
    secret_motionbed_gatt_valid: bool | None = None
    dewert_smart_remote_receiver_valid: bool = False
    sealy_smart_life_receiver: str | None = None
    tsi_rfp_receiver_error: str | None = None
    morpheus_receiver_valid: bool = False
    motion_receiver_error: str | None = None
    axis_receiver_error: str | None = None
    axis_verified_receiver: tuple[str, str | None] | None = None
    # Address, layout and name from the BLE link whose writer was checked.
    sync_verified_receiver: tuple[str, str | None, str | None] | None = None
    sync_remote_mismatch: str | None = None
    # Which path the probe expected to take, and which one it really took. They
    # can differ: Home Assistant re-ranks every scanner when it connects, so a
    # prediction is never a promise (issue #456).
    predicted_path: ConnectionPath | None = None
    actual_path: ConnectionPath | None = None
    # Set when the bed had not advertised recently enough to be worth calling
    # establish_connection on at all (issue #458).
    freshness: FreshnessStatus | None = None
    disconnect_failed: bool = False


class AdjustableBedConfigFlow(BluetoothOperationMixin, ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Adjustable Bed."""

    # v4 introduces the paired-bed schema (Dual Bed 4.0). The v3->v4 migration is
    # a strict no-op for non-paired entries; see async_migrate_entry. Minor
    # version 2 stores v4.0.2 aliases and per-app keys under one name. Minor
    # version 3 marks older entries for the one-time app profile review. v5
    # stores the profile id each entry runs (profile_id.py); setup derives it
    # for new entries. Minor version 2 drops the obsolete keys in
    # V5_2_OBSOLETE_KEYS; minor version 3 turns Massage off on layouts
    # whose profile has no massage; minor version 5 stores each Octo setup's
    # motor layout as its override; minor version 14 saves the ergomotion,
    # okin_ffe and comfort_motion bed types as the routes that ran them.
    VERSION = 5
    MINOR_VERSION = 14

    @staticmethod
    def _mark_ble_bond_established(entry_data: dict[str, Any]) -> dict[str, Any]:
        """Persist that the bed already has a BLE bond."""
        return {
            **entry_data,
            CONF_BLE_BOND_ESTABLISHED: True,
        }

    def _create_entry_for_existing_bond(self, record: LocalBondRecord) -> ConfigFlowResult:
        """Create an entry after the user confirms the adapter is already bonded."""
        assert self._manual_data is not None
        assert record.has_bond
        _LOGGER.info(
            "User confirmed an existing BLE bond for %s via adapter %s",
            self._manual_data.get(CONF_ADDRESS),
            self._manual_data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO),
        )
        entry_data = self._mark_ble_bond_established(self._manual_data)
        entry_data[CONF_BLE_BOND_CONTEXT] = build_bond_context(
            BondEvidence(
                status=BondVerificationStatus.VERIFIED,
                owner=BondOwner(
                    transport=TransportClass.LOCAL,
                    source=record.adapter_address,
                    adapter=record.adapter_path.rsplit("/", 1)[-1] or None,
                ),
                operation="existing_bluez_bond",
                observed_at=datetime.now(UTC).isoformat(),
            )
        )
        return self.async_create_entry(
            title=self._manual_data.get(CONF_NAME, "Adjustable Bed"),
            data=entry_data,
        )

    async def _async_app_setup_step(
        self,
        entry_data: dict[str, Any],
        *,
        pairing_step: Literal["bluetooth_pairing", "manual_pairing"],
    ) -> ConfigFlowResult | None:
        """Continue with the step that collects the selected app's own settings."""
        bed_type = entry_data.get(CONF_BED_TYPE)
        if not isinstance(bed_type, str) or (step := _APP_SETUP_STEPS.get(bed_type)) is None:
            return None
        self._manual_data = entry_data
        self._route_pairing_from_discovery = pairing_step == "bluetooth_pairing"
        if step == "profile_questions":
            return await self._async_continue_route()
        return await getattr(self, f"async_step_{step}")()

    async def _async_keep_detected(
        self, step_id: str, resume: Callable[[], Awaitable[ConfigFlowResult]]
    ) -> ConfigFlowResult:
        """Say what Keep sets up on a new bed before setup continues."""
        self._keep_detected = (step_id, resume)
        return await self.async_step_keep_detected()

    async def async_step_keep_detected(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain the kept route's generic controls, its pairing, and the way to an app."""
        assert self._manual_data is not None
        from .profile_review import route_label

        data = self._manual_data

        async def text(key: str, default: str) -> str:
            return await _async_translation(
                self.hass, "config", f"step.keep_detected.data_description.{key}", default
            )

        pairing = ""
        if requires_pairing(data[CONF_BED_TYPE], data.get(CONF_PROTOCOL_VARIANT)):
            pairing = " " + await text("pairing", "It requires Bluetooth pairing.")
        later = await text(
            "later",
            "To choose your app later, open **Reconfigure** from this entry's three-dot menu.",
        )
        return self.async_show_menu(
            step_id="keep_detected",
            menu_options=["keep_back", "keep_continue"],
            description_placeholders={
                "name": data.get(CONF_NAME) or data[CONF_ADDRESS],
                "route": route_label(data),
                "pairing": pairing,
                "later": later,
            },
        )

    async def async_step_keep_back(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Return to the app question Keep was chosen on."""
        assert self._keep_detected is not None
        step_id, _resume = self._keep_detected
        self._keep_detected = None
        return await getattr(self, f"async_step_{step_id}")()

    async def async_step_keep_continue(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Continue setup with the kept route."""
        assert self._keep_detected is not None
        _step_id, resume = self._keep_detected
        self._keep_detected = None
        return await resume()

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Stage a guided app or layout change without changing the working entry."""
        entry = self._get_reconfigure_entry()
        if entry.data.get(CONF_BED_TYPE) == BED_TYPE_HOMELINK:
            return self.async_abort(reason="homelink_new_entry")
        if self._migration is None and (reason := self._stage_reconfigure(entry)) is not None:
            return await self._async_show_split(reason)
        self._previous_setup = await async_previous_setup(self.hass, entry)
        # A repair's review goes straight to the question it opened this for.
        if self._previous_setup is not None and SUGGESTED_CHOICE not in self.context:
            current, previous = self._migration_review_labels(self._previous_receiver_setup(), previous=True)
            return self.async_show_menu(
                step_id="reconfigure",
                menu_options=["reconfigure_switch_back", "reconfigure_choose"],
                description_placeholders={
                    "name": entry.title,
                    "current": current,
                    "previous": previous,
                },
            )
        return await self.async_step_reconfigure_choose()

    def _stage_reconfigure(self, entry: ConfigEntry) -> str | None:
        """Snapshot the entry and stage a copy of the receiver being changed.

        A combined bed changes both sides together, from the left one's setup.
        Returns why it cannot: its sides run different apps or models.
        """
        refusal: str | None = None
        if not is_paired(entry.data):
            self._migration = MigrationSnapshot.of(entry)
        elif entry.data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS:
            self._migration = MigrationSnapshot.of_receiver(
                entry, single_address_setup(entry.data), entry.options
            )
        else:
            self._pair_saved = {
                side: side_setup(entry.data, side, entry.options)
                for side in PAIR_SIDES
                if get_child(entry.data, side) is not None
            }
            if (
                len(self._pair_saved) == len(PAIR_SIDES)
                and len({resolve_profile_id(setup) for setup in self._pair_saved.values()}) == 1
            ):
                self._migration = MigrationSnapshot.of_receiver(
                    entry, self._pair_saved[SIDE_LEFT], side=SIDE_LEFT
                )
            else:
                self._migration = MigrationSnapshot.of(entry)
                refusal = "different_sides"
        family = reconfigure_family(self._migration.data)
        suggested = self.context.get(SUGGESTED_CHOICE)
        if (
            family is not None
            and isinstance(suggested, str)
            and resolve_bed_type_choice(suggested)[0] not in family.managed | family.asks
        ):
            # A repair suggests an app outside the family, which its question
            # cannot offer; the full bed-type list can.
            family = None
        self._migration_family = family
        self._manual_data = self._migration.staged(entry.title)
        return refusal

    @property
    def _pair_mode(self) -> str | None:
        """Return how the bed being changed is combined, or None for one bed."""
        if self._migration is None or self._migration.entry is None:
            return None
        return self._migration.entry[0].get(CONF_PAIR_MODE)

    async def async_step_reconfigure_choose(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the bed's family question, or offer the apps made for beds like it."""
        family = self._migration_family
        if family is None:
            return await self.async_step_reconfigure_fit()
        # The family question also offers every other bed type and app.
        self._another_app_step = family.step
        return await getattr(self, f"async_step_{family.step}")(user_input)

    def _previous_receiver_setup(self, side: str = SIDE_LEFT) -> dict[str, Any]:
        """Return a receiver's previous setup with its current connection settings."""
        assert self._previous_setup is not None and self._migration is not None
        data, options = self._previous_setup["data"], self._previous_setup["options"]
        if self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS:
            return with_current_keys(side_setup(data, side, options), self._pair_saved[side])
        ran = single_address_setup(data) if self._pair_mode is not None else data
        previous = {**ran, **migration_options(ran, options)}
        # The bed ran the route in data; an options copy never ran.
        for key in (CONF_BED_TYPE, CONF_PROTOCOL_VARIANT):
            if key in ran:
                previous[key] = ran[key]
            else:
                previous.pop(key, None)
        current = {**self._migration.saved_setup, CONF_BED_TYPE: self._migration.data[CONF_BED_TYPE]}
        return with_current_keys(previous, current)

    async def async_step_reconfigure_switch_back(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Stage the setup the bed ran before its last change, with its saved answers.

        It passes the same pairing, check and review a newly chosen setup does.
        """
        assert self._previous_setup is not None and self._migration is not None
        previous = self._previous_receiver_setup()
        bed_type = previous[CONF_BED_TYPE]
        if BED_TYPE_SLEEP_ASSIST_PRO in (bed_type, self._migration.data.get(CONF_BED_TYPE)):
            if previous.get(CONF_ADDRESS) != self._migration.data.get(CONF_ADDRESS):
                return self.async_abort(reason="migration_verification_required")
            if bed_type == BED_TYPE_SLEEP_ASSIST_PRO:
                profile = setup_profile_for(previous)
                assert profile is not None
                if profile.errors(previous, FlowContext(self.hass)):
                    return self.async_abort(reason="migration_verification_required")
        self._switching_back = True
        self._manual_data = previous
        self._manual_data.setdefault(CONF_NAME, self._get_reconfigure_entry().title)
        if self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS:
            self._switch_back_right = self._previous_receiver_setup(SIDE_RIGHT)
        # The destination's own family checks its link before the review.
        self._migration_family = next(
            (family for family in GUIDED_FAMILIES if bed_type in family.managed | family.asks),
            None,
        )
        self._migration_verified = False
        self._migration_preview = {}
        return await self._async_finish_family_route()

    def _fitting_rows(self) -> dict[str, str]:
        """Return the rows, choice to label, of apps made for beds like the one changed.

        Only rows the full list offers: a route behind a family row gives that
        row, whose question then asks the app.
        """
        if self._fit_rows is not None:
            return self._fit_rows
        assert self._migration is not None
        # The bed runs the route in data; an options copy never ran.
        saved = self._migration.data
        saved_variant = saved.get(CONF_PROTOCOL_VARIANT)
        current = bed_type_choice(
            saved[CONF_BED_TYPE], saved_variant if isinstance(saved_variant, str) else None
        )
        picker = _bed_type_selector(current, show_saved_id=True)
        listed = set(picker.rows().values())
        rows: dict[str, str] = {}
        runtime = self._migration_runtime()
        # One receiver with Left and Right controls holds the link itself.
        receiver = getattr(runtime, "inner", runtime)
        for choice in fitting_app_choices(self.hass, saved, connected_service_uuids(receiver)):
            if choice not in listed:
                family = answer_family(*resolve_bed_type_choice(choice)) or question_family(
                    resolve_bed_type_choice(choice)[0]
                )
                if family is None or family.row not in listed:
                    continue
                choice = family.row
            if choice != current:
                rows.setdefault(choice, str(picker.shown(choice)))
        self._fit_rows = rows
        return rows

    async def async_step_reconfigure_fit(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the apps made for beds like this one before the full list.

        The bed's Bluetooth name and services narrow the apps worth trying.
        They never prove one works, so the answer is still the user's.
        """
        assert self._manual_data is not None and self._migration is not None
        # A repair has already named the apps to consider.
        rows = {} if SUGGESTED_CHOICE in self.context else self._fitting_rows()
        choice = (user_input or {}).get("choice")
        if not rows or choice == _ANOTHER_APP:
            return await self.async_step_reconfigure_bed_type()
        if choice == "keep":
            return await self.async_step_migration_keep()
        errors: dict[str, str] = {}
        if isinstance(choice, str) and choice in rows:
            bed_type, variant = resolve_bed_type_choice(choice)
            if (error := self._reconfigure_choice_error(bed_type, variant)) is None:
                return await self._async_reconfigure_chosen(bed_type, variant)
            errors["choice"] = error
        options = [
            *(SelectOptionDict(value=value, label=label) for value, label in rows.items()),
            SelectOptionDict(value=_ANOTHER_APP, label="Another app or remote: search every app"),
            SelectOptionDict(value="keep", label="Keep the current setup"),
        ]
        return self.async_show_form(
            step_id="reconfigure_fit",
            data_schema=vol.Schema(
                {
                    vol.Required("choice"): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.LIST
                            if len(options) <= _LIST_ROWS
                            else SelectSelectorMode.DROPDOWN,
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "current": self._migration_selection_label(self._migration.data)
            },
        )

    def _reconfigure_choice_error(self, bed_type: str, variant: str | None) -> str | None:
        """Return why this bed cannot change to a chosen app, as an error key."""
        assert self._manual_data is not None
        data = self._manual_data
        if bed_type == BED_TYPE_HOMELINK:
            return "homelink_new_entry"
        if bed_type == BED_TYPE_LINAK and variant == LINAK_VARIANT_BED_CONTROL_6_2:
            return self._remacro_variant_error(
                bed_type, variant, data[CONF_ADDRESS], saved_la10=data.get(CONF_LINAK_LA10) is True,
            )
        # An app that does not list the bed's model would only trade its
        # controls for the fallback ones.
        if bed_type == BED_TYPE_REMACRO and variant is not None:
            problem, _ = remacro_entry_problem(
                {**data, CONF_PROTOCOL_VARIANT: variant},
                remacro_manufacturer_data(self.hass, data[CONF_ADDRESS]),
            )
            if problem == "not_in_app":
                return "remacro_model_not_in_app"
        # A route without questions has no form of its own to refuse the bed on.
        profile = setup_profile_for({**data, CONF_BED_TYPE: bed_type, CONF_PROTOCOL_VARIANT: variant})
        if profile is not None and not profile.questions and profile.check is not None:
            return next(iter(profile.check(FlowContext(self.hass), data).values()), None)
        return None

    def _bed_control_reconfigure_error(self, setup: Mapping[str, Any]) -> str | None:
        if not is_bed_control_6_2(setup):
            return None
        return self._remacro_variant_error(
            BED_TYPE_LINAK, LINAK_VARIANT_BED_CONTROL_6_2, setup[CONF_ADDRESS],
            saved_la10=setup.get(CONF_LINAK_LA10) is True,
        )

    async def _async_reconfigure_chosen(
        self, bed_type: str, variant: str | None
    ) -> ConfigFlowResult:
        """Stage a chosen bed type or app, then ask its route and its own questions."""
        if (
            self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS
            and (app := standalone_only_app(bed_type)) is not None
        ):
            # Said before the app's own questions, which would lead nowhere.
            return await self._async_show_split("standalone_only", {"app": app})
        # Their unqualified row is its own app choice, even on an entry using another variant.
        if variant is None and bed_type in (
            BED_TYPE_ADAPTIQ, BED_TYPE_ERGOBQ, BED_TYPE_SMARTLIFE, BED_TYPE_SIMMONS_PLUS,
            BED_TYPE_SLEEP_SPA,
        ):
            variant = VARIANT_AUTO
        hint = self.context.get(SUGGESTED_VARIANT)
        if variant is None and isinstance(hint, str) and bed_type == self.context.get(
            SUGGESTED_CHOICE
        ):
            # The repair's route: the variant the bed's advertisement names.
            self._select_family_route(bed_type, hint)
            return await self._async_reconfigure_continue(exact=True)
        self._select_family_route(bed_type, variant)
        if bed_type == BED_TYPE_ERGOMOTION_SYNC:
            assert self._manual_data is not None and self._migration is not None
            profile = setup_profile_for(self._manual_data)
            assert profile is not None and profile.seed is not None
            self._manual_data = profile.seed(self.hass, self._manual_data, self._discovery_info)
            if variant is None and sync_app.is_released_dock_mancini(
                self._migration.data, self._manual_data.get(CONF_BLE_DEVICE_NAME)
            ):
                self._manual_data[CONF_PROTOCOL_VARIANT] = "mancini"
            return await self._async_reconfigure_continue(exact=True)
        if bed_type in YZM_BED_TYPES:
            # The app's questions already offer its layout and receiver limits.
            return await self._async_reconfigure_continue(exact=True)
        if bed_type == "instant_comfort" or (variant is None and len(_setup_routes(bed_type)) >= 2):
            return await self.async_step_reconfigure_route()
        return await self._async_reconfigure_continue(exact=variant is not None)

    async def async_step_reconfigure_bed_type(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose any bed type or app for an entry no guided family asks about.

        The answer runs the same questions and checks a new bed would, on a
        staged copy, and the change is saved only after its review.
        """
        assert self._manual_data is not None
        data = self._manual_data
        saved_variant = data.get(CONF_PROTOCOL_VARIANT)
        current = bed_type_choice(
            data[CONF_BED_TYPE], saved_variant if isinstance(saved_variant, str) else None
        )
        suggested = self.context.get(SUGGESTED_CHOICE)
        shown = suggested if isinstance(suggested, str) else current
        # The list keeps a default it does not offer, such as a route behind a
        # family row.
        picker = _bed_type_selector(shown, show_saved_id=True)
        errors: dict[str, str] = {}
        if user_input is not None:
            bed_type, variant = resolve_bed_type_choice(picker(user_input[CONF_BED_TYPE]))
            if (error := self._reconfigure_choice_error(bed_type, variant)) is None:
                return await self._async_reconfigure_chosen(bed_type, variant)
            errors[CONF_BED_TYPE] = error
        return self.async_show_form(
            step_id="reconfigure_bed_type",
            data_schema=vol.Schema(
                {vol.Required(CONF_BED_TYPE, default=picker.shown(shown)): picker}
            ),
            errors=errors,
            description_placeholders={"current": self._migration_selection_label(data)},
        )

    async def async_step_reconfigure_route(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose the route of a bed type with several, as new-bed setup offers."""
        assert self._manual_data is not None
        data = self._manual_data
        bed_type: str = data[CONF_BED_TYPE]
        routes = _labelled_routes(bed_type) if bed_type == "instant_comfort" else _setup_routes(bed_type)
        current = data.get(CONF_PROTOCOL_VARIANT)
        if current not in routes:
            current = next(iter(routes))
        if user_input is not None and user_input.get(CONF_PROTOCOL_VARIANT) in routes:
            chosen = user_input[CONF_PROTOCOL_VARIANT]
            error = (
                self._reconfigure_choice_error(bed_type, chosen)
                if bed_type == BED_TYPE_LINAK and chosen == LINAK_VARIANT_BED_CONTROL_6_2 else None
            )
            if error is None:
                if chosen != (data.get(CONF_PROTOCOL_VARIANT) or VARIANT_AUTO):
                    # The saved route, even unsaved as auto, keeps its settings.
                    self._select_family_route(bed_type, chosen)
                return await self._async_reconfigure_continue(exact=True)
        else:
            error = None
        field = _choice_field(routes)
        return self.async_show_form(
            step_id="reconfigure_route",
            data_schema=vol.Schema(
                {vol.Required(CONF_PROTOCOL_VARIANT, default=_shown(field, current)): field}
            ),
            errors={"base": error} if error else None,
            description_placeholders={"bed_type": bed_type_label(bed_type)},
        )

    async def _async_reconfigure_continue(self, *, exact: bool) -> ConfigFlowResult:
        """Ask the staged route's own questions, then pair, check and review it.

        A family's own row asks the family's question; an app row or a route
        already names the exact route, as it does at setup. The destination's
        family check and an Octo PIN check run before the review.
        """
        assert self._manual_data is not None
        bed_type = self._manual_data[CONF_BED_TYPE]
        if is_bed_control_6_2(self._manual_data):
            if error := self._bed_control_reconfigure_error(self._manual_data):
                return self.async_abort(reason=error)
            self._manual_data = self._maybe_add_advertisement_metadata(self._manual_data)
        # The destination's own family checks its link before the review.
        self._migration_family = next(
            (family for family in GUIDED_FAMILIES if bed_type in family.managed | family.asks),
            None,
        )
        if exact or bed_type in ORTHO_APP_BED_TYPES or any(
            bed_type in family.asks and bed_type != family.row for family in APP_FAMILIES
        ):
            return await self._async_continue_route()
        if app_step := await self._async_app_setup_step(
            self._manual_data, pairing_step="manual_pairing"
        ):
            return app_step
        return await self._async_finish_family_route()

    async def _async_show_split(
        self, reason: str, placeholders: Mapping[str, str] | None = None
    ) -> ConfigFlowResult:
        """Say why a combined bed cannot make this change in place, and offer to separate it."""
        self._split_reason = (reason, dict(placeholders or {}))
        return await self.async_step_migration_split()

    async def async_step_migration_split(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Split only after explicit consent, using the existing registry transaction."""
        entry = self._get_reconfigure_entry()
        if user_input is not None and user_input.get("confirm"):
            if not self._migration_unchanged():
                return self.async_abort(reason="migration_entry_changed")

            async def split() -> None:
                from . import async_unpair_entry

                try:
                    await async_unpair_entry(self.hass, entry)
                except Exception:
                    _LOGGER.exception("Could not split config entry %s", entry.entry_id)

            self.hass.async_create_task(split(), f"adjustable_bed_unpair_{entry.entry_id}")
            return self.async_abort(reason="migration_pair_split_started")
        reason, placeholders = self._split_reason
        return self.async_show_form(
            step_id="migration_split",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            description_placeholders={
                "name": entry.title,
                "reason": (
                    await _async_translation(
                        self.hass,
                        "config",
                        f"step.migration_split.data_description.reason_{reason}",
                        _SPLIT_REASONS[reason],
                    )
                ).format(name=entry.title, **placeholders),
            },
        )

    async def async_step_migration_keep(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Leave the saved entry untouched and record the explicit Keep."""
        if not self._migration_unchanged():
            return self.async_abort(reason="migration_entry_changed")
        from .profile_recommendations import async_keep_reviewed_profile
        from .profile_review import async_keep_current_profile

        entry = self._get_reconfigure_entry()
        async_keep_current_profile(self.hass, entry)
        await async_keep_reviewed_profile(self.hass, entry, self.flow_id)
        return self.async_abort(reason="migration_kept")

    async def async_step_vibradorm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose by app or keep the historical setup, never infer a profile."""
        return await self._async_family_step(VIBRADORM_FAMILY, user_input)

    async def _async_abort_unchanged(self) -> ConfigFlowResult:
        """End a change that resolves to the saved setup, settling a review that opened it.

        Choosing the current setup again answers a suggestion as Keep would.
        """
        from .const import CONF_PROFILE_REVIEW_PENDING
        from .profile_recommendations import (
            async_complete_profile_review,
            async_confirm_profile_review,
        )
        from .profile_review import async_keep_current_profile

        entry = self._get_reconfigure_entry()
        if CONF_PROFILE_REVIEW_PENDING in entry.data and self._migration_unchanged():
            # The upgrade review that opened this is answered too.
            async_keep_current_profile(self.hass, entry)
        await async_confirm_profile_review(
            self.hass, entry, self.flow_id, {**entry.data, **migration_options(entry.data, entry.options)}
        )
        async_complete_profile_review(self.hass, entry, self.flow_id)
        return self.async_abort(reason="migration_unchanged")

    def _migration_unchanged(self) -> bool:
        return self._migration is not None and self._migration.matches(
            self._get_reconfigure_entry()
        )

    @property
    def _migration_requires_check(self) -> bool:
        staged = self._pending_entry if self._pending_entry is not None else self._manual_data
        if staged is not None and svenson.is_route(
            staged.get(CONF_BED_TYPE), staged.get(CONF_PROTOCOL_VARIANT),
        ):
            return True
        if staged is not None and richmat_blbm.is_route(
            staged.get(CONF_BED_TYPE), staged.get(CONF_PROTOCOL_VARIANT),
        ):
            return True
        if staged is not None and cheers.is_five_star(
            staged.get(CONF_BED_TYPE), staged.get(CONF_PROTOCOL_VARIANT)
        ):
            return True
        if staged is not None and (_is_checked_ore(staged) or _is_purple_smart_base(staged)):
            return True
        if staged is not None and staged.get(CONF_BED_TYPE) in (
            BED_TYPE_AMBIENT, BED_TYPE_BANVILLE, BED_TYPE_BEDTECH, *VERIFIED_A8RM_APPS, *SONIC_RECEIVER_TYPES,
            BED_TYPE_BEYOSA, BED_TYPE_CALMA, BED_TYPE_DORSAL, *YZM_BED_TYPES,
            BED_TYPE_QMS_TRIMIX, BED_TYPE_ADJUSTABLE_LIFT_BED, BED_TYPE_COMFORTBASE_ORE, BED_TYPE_DANDY_HOME,
            BED_TYPE_DAUPHIN, BED_TYPE_DUNLOPILLO_OFFLINE,
            BED_TYPE_DUROFLEX_WAVE, BED_TYPE_EASY_REST, BED_TYPE_ELECTROBED, *JIECANG_MOTION_APPS,
            BED_TYPE_EMONS, BED_TYPE_LATTOFLEX, BED_TYPE_MORPHEUS, BED_TYPE_SMARTLIFE, BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES, BED_TYPE_STAREEP,
            BED_TYPE_TSI_RFP, BED_TYPE_ZINUS, *OKIN_LEGACY_REMOTE_BED_TYPES, BED_TYPE_DEWERT_SMART_REMOTE,
            BED_TYPE_AEROFLEX_BED, BED_TYPE_LP_COMFORT, *MOTECK_ADAPTER_BED_TYPES, BED_TYPE_OKIN_REMOTE_BTS, BED_TYPE_SEALY_SMART_LIFE, *_ROLE_CHECK_TYPES,
            BED_TYPE_ERGOGUEST, BED_TYPE_ERGO_WELLNESS, BED_TYPE_ERGOMOTION_SYNC, BED_TYPE_HARLEQUIN,
            BED_TYPE_HASTENS, BED_TYPE_HILDING_ANDERS, *OKIN_GATEWAY_APP_TYPES,
            BED_TYPE_JD_JINGZAO, BED_TYPE_LANGJUE, BED_TYPE_MATTRESS1ST, *_MEDELI_LACE_TYPES, BED_TYPE_MLILY_CLASSIC, BED_TYPE_MOVITA, BED_TYPE_MPE_V2,
            *_OKIN_5A_RECEIVER_KEYS, *QUALIFIED_KEESON_RECEIVERS, *ORTHO_APP_BED_TYPES,
            BED_TYPE_FLEXX_LINK, "easyctrl", "ergosportive", "kingkoil", "konfurt", "scott_living", "flexx_motion",
        ):
            return True
        if self._migration_family is None:
            return False
        return _checked_family(self._migration_family, staged or {}).requires_check(staged or {})

    def _migration_endpoint_check(self, client: BleakClient, data: dict[str, Any]) -> None:
        """Run the staged route's family check on the candidate link."""
        self._migration_preview = {}
        if data.get(CONF_BED_TYPE) == BED_TYPE_SLEEP_ASSIST_PRO:
            if not _sleep_assist_pro_matches(client, data):
                if self._migration is None:
                    self._sleep_assist_disproved.add(_sleep_assist_pro_receiver(data))
                raise BedNotConnectedError("sleep_assist_pro_receiver")
            if self._migration is None:
                self._sleep_assist_disproved.discard(_sleep_assist_pro_receiver(data))
            return
        if richmat_blbm.is_route(data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT)):
            from .beds.richmat_blbm import select_link

            select_link(client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_SMART_MATTRESS_PRO:
            from .beds.smart_mattress_pro.controller import select_channels

            select_channels(client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_SMARTOFFICE:
            from .beds.smartoffice import resolve_receiver

            resolve_receiver(
                self.hass, data[CONF_ADDRESS], client,
                data.get(CONF_PROTOCOL_VARIANT, ""), data.get(CONF_BLE_DEVICE_NAME, ""),
            )
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX_BED:
            from .beds.richmat.aeroflex import select_receiver
            from .bluetooth_transport import async_last_advertised_local_name

            select_receiver(client, data, async_last_advertised_local_name(self.hass, data[CONF_ADDRESS]))
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_VIBRASONIC:
            from .beds.vibrasonic import select_receiver

            select_receiver(self.hass, client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) in BEYOND_SLEEP_BED_TYPES:
            from .beds.beyond_sleep import select_receiver

            select_receiver(
                client, data[CONF_ADDRESS], data, base=data[CONF_BED_TYPE] == BED_TYPE_BEYOND_SLEEP,
            )
            return
        if is_axisdrive(data):
            from .beds.richmat_classic.axisdrive import select_axisdrive

            select_axisdrive(
                client, address=data[CONF_ADDRESS],
                third_service=data.get(CONF_RICHMAT_CLASSIC_THIRD_SERVICE) is True,
            )
            return
        if _is_checked_ore(data):
            if data[CONF_PROTOCOL_VARIANT] == KEESON_VARIANT_CHEERS_REMOTE:
                from .beds.keeson.cheers_remote import select_writer
            else:
                from .beds.keeson.sialiy import select_writer

            select_writer(client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_ZINUS:
            from .beds.zinus import verify_receiver

            verify_receiver(client, data)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_NEUMA:
            from .beds.neuma import verify_receiver

            address = data[CONF_ADDRESS]
            info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
            verify_receiver(client, address, info)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_MEMBERS_MARK:
            from .beds.keeson.members_mark import require_receiver

            require_receiver(client)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_SLEEP_SPA:
            from .beds.sleep_spa.transport import (
                receiver_advertisement,
                require_gatt_roles,
                require_receiver,
            )
            from .profiles.sleep_spa import HISTORICAL_VARIANT

            address = data[CONF_ADDRESS]
            observed, manufacturer = receiver_advertisement(self.hass, address)
            if observed is None:
                device = bluetooth.async_ble_device_from_address(
                    self.hass, address, connectable=True
                )
                observed = device.name if device is not None else None
            receiver = require_receiver(
                data.get(CONF_BLE_DEVICE_NAME),
                observed,
                manufacturer,
                historical=data.get(CONF_PROTOCOL_VARIANT) == HISTORICAL_VARIANT,
            )
            require_gatt_roles(client, receiver)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_TEC_MOON:
            from .beds.tec_moon import select_link

            select_link(client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) in _MYISENSE_TYPES:
            from .beds.myisense.session import validate_roles

            if not client.is_connected or client.address.casefold() != data[CONF_ADDRESS].casefold():
                raise BedNotConnectedError("myisense_roles")
            validate_roles(client, pump=data[CONF_BED_TYPE] == BED_TYPE_MYISENSE_PUMP)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_VISPRING:
            from .beds.vispring import select_roles

            select_roles(client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_MLILY_CLASSIC:
            from .beds.mlily_classic.transport import select_link

            select_link(client, third_service=data.get(CONF_RICHMAT_CLASSIC_THIRD_SERVICE) is True)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_OKIN_REMOTE_BTS:
            from .beds.okin_remote_bts import select_roles

            if data.get(CONF_OKIN_REMOTE_BTS_RECEIVER) != data[CONF_ADDRESS]:
                raise BedNotConnectedError("okin_remote_bts_receiver")
            select_roles(client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) in OKIN_LEGACY_REMOTE_BED_TYPES:
            from .beds.okin_legacy_remotes import verify_receiver

            verify_receiver(client, data[CONF_ADDRESS], data)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_CALMA:
            from .beds.uart_roles import gatt_roles

            if gatt_roles(client.services) is None:
                raise BedNotConnectedError("calma_gatt")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_DUNLOPILLO_OFFLINE:
            from .beds.furnimove.dunlopillo import select_roles

            select_roles(client, data[CONF_ADDRESS])
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_ELECTROBED:
            from .beds.electrobed import select_link

            select_link(client)
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_MOVITA:
            from bleak.exc import BleakError

            from .profiles.movita import resolve_roles

            if not client.is_connected:
                raise BleakError("Movita receiver disconnected before GATT verification")
            resolve_roles(client.services)
            return

        if data.get(CONF_BED_TYPE) == BED_TYPE_FLEXX_LINK:
            from .beds.dreamsense.flexx_link import select_link

            select_link(client, data.get(CONF_PROTOCOL_VARIANT))
            return

        if data.get(CONF_BED_TYPE) == BED_TYPE_NORDIC_ERGO:
            from .beds.dreamsense.nordic_ergo import NordicErgoController

            NordicErgoController.select_link(client, 0, data[CONF_PROTOCOL_VARIANT])
            return

        if data.get(CONF_BED_TYPE) == BED_TYPE_XPBASE:
            from .beds.dreamsense.xpbase import XPBaseController

            XPBaseController.select_link(client, 0, data[CONF_PROTOCOL_VARIANT])
            return

        if data.get(CONF_BED_TYPE) == "flexx_motion":
            from .beds.dreamsense.flexx_motion import select_link as select_flexx_link

            select_flexx_link(client)
            return

        if data.get(CONF_BED_TYPE) == "easyctrl":
            from .beds.easyctrl.transport import select_link as select_easyctrl_link

            select_easyctrl_link(client)
            return
        if data.get(CONF_BED_TYPE) == "scott_living":
            from .beds.scott_living import select_roles

            select_roles(client)
            return

        if data.get(CONF_BED_TYPE) == "konfurt":
            from .beds.keeson.konfurt import select_link as select_konfurt_link

            select_konfurt_link(client)
        if data.get(CONF_BED_TYPE) == "ergosportive":
            from .beds.keeson.ergosportive import select_link as select_ergosportive_link

            select_ergosportive_link(client)
            return
        if data.get(CONF_BED_TYPE) == "kingkoil":
            from .beds.keeson.kingkoil import select_link

            select_link(client)
            return
        if _is_dr_oz(data):
            assert MALOUF_FAMILY.endpoint_check is not None
            self._migration_preview = dict(MALOUF_FAMILY.endpoint_check(self.hass, client, data))
            return
        if (
            self._migration_family is None and data.get(CONF_BED_TYPE) != BED_TYPE_BEYOSA
            and not _is_dreamotion_108(data)
        ):
            return
        check = _checked_family(self._migration_family or JIECANG_FAMILY, data).endpoint_check
        if check is not None:
            # The confirm step lists the controls of what the check resolved.
            self._migration_preview = dict(check(self.hass, client, data))

    async def _async_import_endpoint_check(self, data: Mapping[str, Any]) -> None:
        """Import what the staged route's family check reads, off the event loop."""
        if richmat_blbm.is_route(data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT)):
            await async_import_modules(self.hass, "beds.richmat_blbm")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_SMART_MATTRESS_PRO:
            await async_import_modules(self.hass, "beds.smart_mattress_pro.controller")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_SMARTOFFICE:
            await async_import_modules(self.hass, "beds.smartoffice")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX_BED:
            await async_import_modules(self.hass, "beds.richmat.aeroflex")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_VIBRASONIC:
            await async_import_modules(self.hass, "beds.vibrasonic")
            return
        if data.get(CONF_BED_TYPE) in BEYOND_SLEEP_BED_TYPES:
            await async_import_modules(self.hass, "beds.beyond_sleep")
            return
        if is_axisdrive(data):
            await async_import_modules(self.hass, "beds.richmat_classic.axisdrive")
            return
        if _is_checked_ore(data):
            # Imports the SIALIY module it extends as well.
            await async_import_modules(self.hass, "beds.keeson.cheers_remote")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_ZINUS:
            await async_import_modules(self.hass, "beds.zinus")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_NEUMA:
            await async_import_modules(self.hass, "beds.neuma")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_MEMBERS_MARK:
            await async_import_modules(self.hass, "beds.keeson.members_mark")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_SLEEP_SPA:
            await async_import_modules(self.hass, "beds.sleep_spa.transport")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_TEC_MOON:
            await async_import_modules(self.hass, "beds.tec_moon")
            return
        if data.get(CONF_BED_TYPE) in _MYISENSE_TYPES:
            await async_import_modules(self.hass, "beds.myisense.session")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_VISPRING:
            await async_import_modules(self.hass, "beds.vispring")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_MLILY_CLASSIC:
            await async_import_modules(self.hass, "beds.mlily_classic.transport")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_OKIN_REMOTE_BTS:
            await async_import_modules(self.hass, "beds.okin_remote_bts")
        if data.get(CONF_BED_TYPE) in OKIN_LEGACY_REMOTE_BED_TYPES:
            await async_import_modules(self.hass, "beds.okin_legacy_remotes")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_BEYOSA:
            await async_import_modules(self.hass, "beds.jiecang.beyosa")
            return
        if _is_dreamotion_108(data):
            await async_import_modules(self.hass, "beds.jiecang.app")
            return
        if data.get(CONF_BED_TYPE) == BED_TYPE_CALMA:
            await async_import_modules(self.hass, "beds.uart_roles")
        if data.get(CONF_BED_TYPE) == BED_TYPE_DANDY_HOME:
            await async_import_modules(self.hass, "beds.dandy_home")
        if data.get(CONF_BED_TYPE) == BED_TYPE_DUNLOPILLO_OFFLINE:
            await async_import_modules(self.hass, "beds.furnimove.dunlopillo")
        if data.get(CONF_BED_TYPE) == BED_TYPE_ELECTROBED:
            await async_import_modules(self.hass, "beds.electrobed")
        if data.get(CONF_BED_TYPE) == BED_TYPE_FLEXX_LINK:
            await async_import_modules(self.hass, "beds.dreamsense.flexx_link")
        if data.get(CONF_BED_TYPE) == BED_TYPE_NORDIC_ERGO:
            await async_import_modules(self.hass, "beds.dreamsense.nordic_ergo")
        if data.get(CONF_BED_TYPE) == BED_TYPE_XPBASE:
            await async_import_modules(self.hass, "beds.dreamsense.xpbase")
        if data.get(CONF_BED_TYPE) == "flexx_motion":
            await async_import_modules(self.hass, "beds.dreamsense.flexx_motion")
        if data.get(CONF_BED_TYPE) == "easyctrl":
            await async_import_modules(self.hass, "beds.easyctrl.transport")
        if data.get(CONF_BED_TYPE) == "scott_living":
            await async_import_modules(self.hass, "beds.scott_living")
        if data.get(CONF_BED_TYPE) == "konfurt":
            await async_import_modules(self.hass, "beds.keeson.konfurt")
        if data.get(CONF_BED_TYPE) == "ergosportive":
            await async_import_modules(self.hass, "beds.keeson.ergosportive")
        if data.get(CONF_BED_TYPE) == "kingkoil":
            await async_import_modules(self.hass, "beds.keeson.kingkoil")
        if _is_dr_oz(data):
            await async_import_modules(self.hass, *MALOUF_FAMILY.check_imports)
        elif self._migration_family is not None:
            await async_import_modules(
                self.hass, *_checked_family(self._migration_family, data).check_imports
            )

    def _migration_probe_check(self) -> Callable[[BleakClient], None] | None:
        """Return the profile endpoint check for a migration or mandatory setup probe."""
        if self._pending_entry is None or (
            self._migration is None
            and self._pending_entry.get(CONF_BED_TYPE) not in (
                BED_TYPE_AEROFLEX_BED, BED_TYPE_BEYOSA, *SONIC_RECEIVER_TYPES, BED_TYPE_MLILY_CLASSIC, BED_TYPE_ZINUS,
                BED_TYPE_OKIN_REMOTE_BTS, *_ROLE_CHECK_TYPES, *OKIN_LEGACY_REMOTE_BED_TYPES,
            )
            and not _is_dr_oz(self._pending_entry)
            and not is_axisdrive(self._pending_entry)
            and not _is_checked_ore(self._pending_entry)
            and not _is_dreamotion_108(self._pending_entry)
            and not richmat_blbm.is_route(
                self._pending_entry.get(CONF_BED_TYPE), self._pending_entry.get(CONF_PROTOCOL_VARIANT),
            )
        ):
            return None
        data = self._pending_entry
        return lambda client: self._migration_endpoint_check(client, data)

    def _requires_medeli_lace_proxy_teardown(self, staged: Mapping[str, Any] | None) -> bool:
        """Use verified teardown when either side of the change uses these apps."""
        return (
            self._migration is not None and self._migration.data.get(CONF_BED_TYPE) in _MEDELI_LACE_TYPES
        ) or (staged is not None and staged.get(CONF_BED_TYPE) in _MEDELI_LACE_TYPES)

    @contextlib.asynccontextmanager
    async def _migration_transport_operation(
        self, *, staged: Mapping[str, Any] | None = None,
    ) -> AsyncGenerator[None]:
        """Release the old runtime under its normal locks for one validation task."""
        staged = staged or self._pending_entry or self._manual_data
        with contextlib.ExitStack() as observations:
            if staged is not None and staged.get(CONF_BED_TYPE) == BED_TYPE_SMARTOFFICE:
                from .beds.smartoffice_discovery import observe_receiver

                observations.callback(observe_receiver(self.hass, staged[CONF_ADDRESS]))
            verify_proxy = self._requires_medeli_lace_proxy_teardown(staged)
            if verify_proxy and staged is not None:
                lock = async_get_connect_lock(self.hass, staged[CONF_ADDRESS])
                retained = lock.retained_setup_client
                if retained is not None or lock.proxy_disconnect_pending:
                    # A previous flow may still own the address. The normal
                    # migration lock rejects either kind of outstanding link.
                    if self._operation is not None:
                        self.async_report_action(SetupAction.DISCONNECTING)
                    try:
                        if retained is not None:
                            await lock.async_release_setup_client(expected_client=retained)
                        if lock.proxy_disconnect_pending:
                            await lock.async_confirm_proxy_disconnect()
                    except Exception as err:
                        raise BedNotConnectedError("setup_connection_still_connected") from err
                    if lock.retained_setup_client is not None or lock.proxy_disconnect_pending:
                        raise BedNotConnectedError("setup_connection_still_connected")
            if self._migration is None:
                yield
                return
            from .coordinator import AdjustableBedCoordinator
            from .paired_coordinator import SingleAddressPairedCoordinator

            runtime = self._migration_runtime()
            if isinstance(runtime, AdjustableBedCoordinator | SingleAddressPairedCoordinator):
                gate = (
                    runtime.async_transport_operation("profile_migration", proxy_disconnect_timeout=_PROBE_TIMEOUT_SECONDS)
                    if verify_proxy
                    else runtime.async_transport_operation("profile_migration")
                )
                async with gate:
                    yield
            else:
                assert self._manual_data is not None
                async with async_get_connect_lock(self.hass, self._manual_data[CONF_ADDRESS]):
                    yield

    def _migration_runtime(self) -> object:
        """Return the loaded runtime of the receiver being changed, if any.

        One side of a separate-address pair is its own coordinator.
        """
        from .paired_coordinator import PairedBedCoordinator

        runtime = loaded_runtime(self.hass, self._get_reconfigure_entry().entry_id)
        side = self._migration.side if self._migration is not None else None
        if side is not None and isinstance(runtime, PairedBedCoordinator):
            return runtime.child_for_side(side)
        return runtime

    def _migration_selection_label(self, data: Mapping[str, Any]) -> str:
        """Name a route by its profile's title, which names the app and its selection."""
        from .profile_review import route_label

        profile = setup_profile_for(data)
        if profile is not None and profile.title is not None:
            return profile.title(data)
        return route_label(data)

    def _migration_review_labels(
        self, staged: Mapping[str, Any], *, previous: bool = False,
    ) -> tuple[str, str]:
        """Name each receiver for a paired change involving the Richmat iPhone app."""
        assert self._migration is not None
        saved = self._migration.data
        if self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS and (
            richmat_blbm.is_route(saved.get(CONF_BED_TYPE), saved.get(CONF_PROTOCOL_VARIANT))
            or richmat_blbm.is_route(staged.get(CONF_BED_TYPE), staged.get(CONF_PROTOCOL_VARIANT))
        ):
            def labels(setups: Mapping[str, Mapping[str, Any]]) -> str:
                return " / ".join(
                    f"{side.title()} ({self._migration_selection_label(setups[side])})"
                    for side in PAIR_SIDES
                )

            setups = (
                {SIDE_LEFT: staged, SIDE_RIGHT: self._previous_receiver_setup(SIDE_RIGHT)}
                if previous else self._pair_staged
            )
            return labels(self._pair_saved), labels(setups)
        return self._migration_selection_label(saved), self._migration_selection_label(staged)

    async def _async_show_migration_confirm(
        self, errors: dict[str, str] | None = None
    ) -> ConfigFlowResult:
        """Review the staged change: added, removed, reinterpreted and referenced controls."""
        assert self._pending_entry is not None
        entry = self._get_reconfigure_entry()
        changes = await self._async_migration_control_changes(entry)

        async def text(key: str, default: str) -> str:
            return await _async_translation(
                self.hass, "config", f"step.migration_confirm.data_description.{key}", default
            )

        none = await text("summary_none", "None")

        def bullets(items: tuple[str, ...]) -> str:
            return "\n".join(f"- {item}" for item in items) if items else none

        if changes.known:
            renamed = await text("summary_reinterpreted", "{old} becomes {new}")
            summary = (
                await text(
                    "summary_known",
                    "**Added:**\n{added}\n\n**Removed:**\n{removed}\n\n"
                    "**Changes meaning:**\n{reinterpreted}\n\n"
                    "**Unchanged:** {unchanged} controls keep their entity IDs.",
                )
            ).format(
                added=bullets(changes.added),
                removed=bullets(changes.removed),
                reinterpreted=bullets(
                    tuple(renamed.format(old=old, new=new) for old, new in changes.reinterpreted)
                ),
                unchanged=changes.unchanged,
            )
        else:
            summary = await text(
                "summary_unknown",
                "The new controls are known only after the bed connects. "
                "Controls the new setup does not support are removed.",
            )
        if changes.references:
            references = await text(
                "summary_references",
                "**Automations and scripts that use removed controls:**\n{references}",
            )
            summary += "\n\n" + references.format(references=bullets(changes.references))
        if self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS:
            summary += "\n\n" + await text(
                "summary_both_sides",
                "Both sides change together. Controls for both sides at once follow "
                "what the two sides share.",
            )
        elif self._pair_mode == PAIR_MODE_SINGLE_ADDRESS:
            summary += "\n\n" + await text(
                "summary_sides_kept",
                "The Left, Right and Both controls stay and follow these changes.",
            )
        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ERGOGUEST:
            summary += "\n\n" + await self._ergoguest_receiver_note()
        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AUPING:
            summary += "\n\n" + await self._auping_note()
        if (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MOTECK_BED_CONTROL
            and entry.data.get(CONF_BED_TYPE) != BED_TYPE_MOTECK_BED_CONTROL
        ):
            summary += "\n\n" + await self._moteck_bed_control_note()
        if needs_hardware_pairing(self._pending_entry):
            summary += "\n\n" + await self._richmat_pairing_note()
        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MATTRESS1ST:
            result = self.operation.result
            report = result.payload if result is not None else None
            if isinstance(report, CapabilityReport) and report.mattress1st_bounded_release is False:
                summary += "\n\n" + str(BedNotConnectedError("mattress1st_bounded_release_required"))
        current, selection = self._migration_review_labels(self._pending_entry)
        return self.async_show_form(
            step_id="migration_confirm",
            # Apply and Keep are two equal answers, and neither is preselected.
            data_schema=vol.Schema(
                {
                    vol.Required("action"): SelectSelector(
                        SelectSelectorConfig(
                            options=["apply", "keep"],
                            translation_key="migration_confirm_action",
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "name": entry.title,
                # The bed runs the route in data; an options copy never ran.
                "current": current,
                "selection": selection,
                "summary": summary,
            },
        )

    async def async_step_migration_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Commit the staged selection only against the unchanged snapshot."""
        if (user_input or {}).get("action") == "keep":
            return await self.async_step_migration_keep()
        result = self.operation.result
        report = result.payload if result is not None else None
        if self._pending_entry is None or (
            self._migration_requires_check and not self._migration_verified
        ) or (
            _is_purple_smart_base(self._pending_entry)
            and not self._purple_probe_verified(self._pending_entry)
        ) or (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SEALY_SMART_LIFE
            and not self._sealy_smart_life_verified(self._pending_entry)
        ) or (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ERGOMOTION_SYNC
            and not self._sync_probe_verified(self._pending_entry)
        ) or (
            self._pending_entry.get(CONF_BED_TYPE) == "roewa"
            and isinstance(report, CapabilityReport)
            and report.roewa_profile_valid is False
        ):
            return self.async_abort(reason="migration_verification_required")
        if not self._migration_unchanged():
            return self.async_abort(reason="migration_entry_changed")
        if (
            (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_VINDO
                or svenson.is_route(
                    self._pending_entry.get(CONF_BED_TYPE), self._pending_entry.get(CONF_PROTOCOL_VARIANT),
                )
            )
            and async_get_connect_lock(
                self.hass, self._pending_entry[CONF_ADDRESS]
            ).retained_setup_client is not None
        ):
            self._migration_verified = False
            return await self.async_step_verify_connection()
        if user_input is None or user_input.get("action") != "apply":
            return await self._async_show_migration_confirm()
        assert self._migration is not None
        entry = self._get_reconfigure_entry()
        from .const import CONF_PROFILE_REVIEW_PENDING

        data = dict(self._pending_entry)
        data.pop(CONF_PROFILE_REVIEW_PENDING, None)
        options = migration_options(data, migration_options(self._migration.data, entry.options))
        if (
            self._pair_mode is None
            and data[CONF_BED_TYPE] == self._migration.data.get(CONF_BED_TYPE) == BED_TYPE_LEGGETT_GEN2
            and CONF_NAME not in self._migration.data
            and CONF_NAME not in self._migration.options
        ):
            # The wizard's title fallback is for display. Keep this layout change
            # from also changing an older entry's configured name.
            data.pop(CONF_NAME, None)
        for key in (
            *VIBRADORM_APP_CONFIG_KEYS,
            *VMATBASIC_CONFIG_KEYS,
            *hidden_generic_fields(data[CONF_BED_TYPE], data.get(CONF_PROTOCOL_VARIANT)),
            CONF_BED_TYPE,
            CONF_PROTOCOL_VARIANT,
        ):
            options.pop(key, None)
        if BED_TYPE_MLILY_CLASSIC in (data[CONF_BED_TYPE], self._migration.data.get(CONF_BED_TYPE)):
            # Keep runtime on the fallback choice that the staged check used.
            options.pop(CONF_RICHMAT_CLASSIC_THIRD_SERVICE, None)
        if self._switching_back:
            # The setup switched back to was staged from its own options, so
            # an option saved since must not shadow what was reviewed.
            options = {
                key: value for key, value in options.items() if key in data and data[key] == value
            }
        # Each receiver's saved and staged setup: one, or both sides of a pair.
        if self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS:
            receivers = [
                (side, self._pair_saved[side], self._pair_staged[side]) for side in PAIR_SIDES
            ]
            unchanged = self._pair_setups_unchanged()
        else:
            # The staged copy carries the saved route's profile id; derive the new one.
            data = with_profile_ids(data, options)
            receivers = [
                (None, self._migration.saved_setup, {**data, **options})
            ]
            unchanged = receivers[0][1] == receivers[0][2] and self._migration.runs_route_of(data)
        if unchanged:
            # The answer resolves to the saved route: nothing to migrate.
            return await self._async_abort_unchanged()
        if data.get(CONF_BED_TYPE) == BED_TYPE_SLEEP_ASSIST_PRO and sleep_assist_pro_live_match(
            self.hass, entry.entry_id, data
        ) is False:
            return self.async_abort(reason="migration_verification_required")
        for side, saved, staged in receivers:
            if (
                (saved.get(CONF_BED_TYPE) in _MEDELI_LACE_TYPES or staged.get(CONF_BED_TYPE) in _MEDELI_LACE_TYPES)
                and async_get_connect_lock(self.hass, staged[CONF_ADDRESS]).proxy_disconnect_pending
            ):
                return self.async_abort(reason="setup_connection_still_connected")
            kept = _limoss_remote_features_left(saved, staged)
            if kept is not None and not await _async_turn_off_limoss_remote_features(
                loaded_runtime(self.hass, entry.entry_id), *kept, side=side
            ):
                # Leaving enabled Limoss Remote features needs their OFF commands;
                # the saved setup stays until they succeed.
                return await self._async_show_migration_confirm(
                    errors={"base": "limoss_remote_feature_update_failed"}
                )
            if kept is not None and not self._migration_unchanged():
                # Another save landed while the OFF commands ran; never overwrite it.
                return self.async_abort(reason="migration_entry_changed")
        if data.get(CONF_BED_TYPE) == BED_TYPE_HARLEQUIN and not self._harlequin_probe_valid(
            data, report if isinstance(report, CapabilityReport) else None
        ):
            self._migration_verified = False
            return await self.async_step_verify_connection()
        if data.get(CONF_BED_TYPE) == BED_TYPE_STAREEP and not self._stareep_probe_valid(data, report):
            self._migration_verified = False
            return await self.async_step_verify_connection()
        if self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS:
            data, options = rebuild_pair_entry_data(
                entry.data, options, self._pair_staged, self._pair_layouts
            )
            data.pop(CONF_PROFILE_REVIEW_PENDING, None)
            data = with_profile_ids(data, options)
        elif self._pair_mode == PAIR_MODE_SINGLE_ADDRESS:
            data = with_profile_ids(
                rebuild_single_address_pair_entry_data(entry.data, data), options
            )
        staged_supports: set[str] = set()
        for _side, _saved, staged in receivers:
            if error := self._bed_control_reconfigure_error(staged):
                return self.async_abort(reason=error)
            if staged.get(CONF_BED_TYPE) == BED_TYPE_KOMFYD_SEATING:
                profile = setup_profile_for(staged)
                if profile is None or profile.errors(staged, FlowContext(self.hass)):
                    return await self._async_show_migration_confirm(
                        errors={"base": "komfyd_seating_receiver"}
                    )
            if not support_selection_valid(self.hass, staged, entry.entry_id):
                return self.async_abort(reason="linak_support_unavailable")
            if is_bed_control_6_2(staged) and isinstance(support := staged.get(CONF_LINAK_SUPPORT_ENTRY), str) and support != "none":
                if support in staged_supports:
                    return self.async_abort(reason="linak_support_unavailable")
                staged_supports.add(support)
        for _side, _saved, staged in receivers:
            self._record_selected_app_intent(dict(staged))
        current, selection = self._migration_review_labels(receivers[0][2])
        if self._pair_mode is None and data[CONF_BED_TYPE] == BED_TYPE_LEGGETT_GEN2:
            profile = setup_profile_for(data)
            assert profile is not None and profile.seed is not None
            latest = profile.seed(self.hass, data, self._discovery_info)
            if latest.get(CONF_LEGGETT_GEN2_PRODUCT_ID) != data.get(CONF_LEGGETT_GEN2_PRODUCT_ID):
                self._manual_data = latest
                return await self.async_step_profile_questions()
        self.hass.config_entries.async_update_entry(entry, data=data, options=options)
        # The setup this change leaves is what Reconfigure switches back to.
        try:
            await async_remember_previous_setup(
                self.hass,
                entry.entry_id,
                *(self._migration.entry or (self._migration.data, self._migration.options)),
            )
        except OSError:
            # The change is saved; only the way back is lost.
            _LOGGER.warning(
                "Could not remember the previous setup of %s", entry.title, exc_info=True
            )
        # The applied screen names the new setup and the way back.
        result = self.async_abort(
            reason="migration_applied",
            description_placeholders={
                "name": entry.title,
                "selection": selection,
                "current": current,
            },
        )
        from .profile_recommendations import (
            async_complete_profile_review,
            async_confirm_profile_review,
        )
        from .profile_review import async_clear_profile_review_issue

        async_clear_profile_review_issue(self.hass, entry.entry_id)
        # A profile recommendation that opened this change is answered by it.
        await async_confirm_profile_review(self.hass, entry, self.flow_id, {**data, **options})
        async_complete_profile_review(self.hass, entry, self.flow_id)
        if entry.state in (ConfigEntryState.SETUP_ERROR, ConfigEntryState.SETUP_RETRY):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return result

    def _staged_right_side(self, left: Mapping[str, Any]) -> dict[str, Any]:
        """Return the right side's setup once the left one's change is applied to it.

        A new route gives the right side the left side's whole setup, as
        reviewed: its defaults and answers replace settings of the route it
        leaves. A change within one route sets or removes on the right what it
        set or removed on the left. What belongs to one receiver stays its own.
        """
        if self._switch_back_right is not None:
            return dict(self._switch_back_right)
        saved_left, saved_right = self._pair_saved[SIDE_LEFT], self._pair_saved[SIDE_RIGHT]
        receiver_keys = _RECEIVER_OWN_KEYS
        right_receiver_keys = _RECEIVER_OWN_KEYS
        if left.get(CONF_BED_TYPE) == BED_TYPE_ERGOBQ:
            profile = per_side_profile(BED_TYPE_ERGOBQ, left.get(CONF_PROTOCOL_VARIANT))
            assert profile is not None
            receiver_keys |= profile.keys
            if saved_right.get(CONF_BED_TYPE) == BED_TYPE_ERGOBQ:
                right_receiver_keys = receiver_keys
        if richmat_blbm.is_route(left.get(CONF_BED_TYPE), left.get(CONF_PROTOCOL_VARIANT)):
            receiver_keys |= {CONF_PRODUCT_TYPE}
            if richmat_blbm.is_route(saved_right.get(CONF_BED_TYPE), saved_right.get(CONF_PROTOCOL_VARIANT)):
                right_receiver_keys = receiver_keys
        if resolve_profile_id(left) != resolve_profile_id(saved_left):
            right = {
                **{
                    key: copy.deepcopy(value)
                    for key, value in left.items()
                    if key not in receiver_keys
                },
                **{key: value for key, value in saved_right.items() if key in right_receiver_keys},
            }
        else:
            right = dict(saved_right)
            for key in (saved_left.keys() | left.keys()) - receiver_keys:
                if key not in left:
                    right.pop(key, None)
                elif key not in saved_left or saved_left[key] != left[key]:
                    right[key] = copy.deepcopy(left[key])
        if left.get(CONF_BED_TYPE) == BED_TYPE_LANGJUE:
            self._stage_langjue_right_layout(right, saved_right)
        if left.get(CONF_BED_TYPE) in relax_remote.MODELS:
            self._stage_relax_remote_right_model(right, saved_right)
        if left.get(CONF_BED_TYPE) == BED_TYPE_ERGOMOTION_SYNC:
            profile = setup_profile_for(right)
            assert profile is not None and profile.seed is not None
            right = profile.seed(self.hass, right, None)
        if is_bed_control_6_2(left):
            for key in (CONF_LINAK_LA10, CONF_LINAK_SUPPORT_ENTRY, CONF_MOTOR_COUNT, CONF_HAS_MASSAGE):
                right.pop(key, None)
                if key in saved_right:
                    right[key] = saved_right[key]
            right = self._maybe_add_advertisement_metadata(right)
        return right

    def _stage_relax_remote_right_model(
        self, right: dict[str, Any], saved: Mapping[str, Any]
    ) -> None:
        """Use the right receiver's saved or advertised model, never the left one's."""
        bed_type = right[CONF_BED_TYPE]
        variant = saved.get(CONF_PROTOCOL_VARIANT) if saved.get(CONF_BED_TYPE) == bed_type else None
        if relax_remote.model(bed_type, variant) is None:
            info = bluetooth.async_last_service_info(
                self.hass, saved[CONF_ADDRESS], connectable=False
            )
            variant = str(relax_remote.advertised(info.manufacturer_data)) if info else None
        right.pop(CONF_PROTOCOL_VARIANT, None)
        if relax_remote.model(bed_type, variant) is not None:
            right[CONF_PROTOCOL_VARIANT] = variant
            profile = setup_profile(bed_type)
            assert profile is not None
            right.update(profile.settled(right))

    def _stage_langjue_right_layout(
        self, right: dict[str, Any], saved: Mapping[str, Any],
    ) -> None:
        """Resolve the right receiver's model and features from its own evidence."""
        code = saved.get(CONF_PRODUCT_TYPE) if saved.get(CONF_BED_TYPE) == BED_TYPE_LANGJUE else None
        if code in (langjue_app.HEAD_FOOT, langjue_app.PRESETS_ONLY) and (
            resolve_profile_id(right) == resolve_profile_id(saved)
        ):
            # A fallback is the answer for this receiver in this app's setup.
            for key in (CONF_PRODUCT_TYPE, CONF_MOTOR_COUNT, CONF_HAS_LIGHT, CONF_HAS_MASSAGE):
                right.pop(key, None)
                if key in saved:
                    right[key] = saved[key]
            return
        if code not in langjue_app.CATALOG:
            info = bluetooth.async_last_service_info(self.hass, saved[CONF_ADDRESS], connectable=False)
            name = info.name if info is not None else saved.get(CONF_BLE_DEVICE_NAME)
            code = langjue_app.model_from_name(name)
        if (layout := langjue_app.CATALOG.get(code)) is None:
            right.pop(CONF_PRODUCT_TYPE, None)
        else:
            right.update({CONF_PRODUCT_TYPE: code, **layout.settings})

    def _resolves_to_saved_setup(self, staged: Mapping[str, Any]) -> bool:
        """Return True when a staged setup changes no receiver of the entry.

        A pair that asks each receiver's layout keeps going until both have answered.
        """
        assert self._migration is not None
        if self._migration.side == SIDE_RIGHT or not self._migration.is_unchanged_by(staged):
            return False
        if self._migration.side != SIDE_LEFT:
            return True
        right = self._pair_staged.get(SIDE_RIGHT) or self._staged_right_side(staged)
        return self._migration.for_receiver(
            self._pair_saved[SIDE_RIGHT], SIDE_RIGHT
        ).is_unchanged_by(right)

    def _pair_setups_unchanged(self) -> bool:
        """Compare both receivers after both setups are staged."""
        assert self._migration is not None
        return all(
            self._migration.for_receiver(self._pair_saved[side], side).is_unchanged_by(
                self._pair_staged[side]
            )
            for side in PAIR_SIDES
        )

    async def _async_pair_refusal(
        self, staged: Mapping[str, Any]
    ) -> tuple[str, dict[str, str]] | None:
        """Return why a combined bed cannot run a staged setup, as a split reason.

        A separate-address pair follows the rules that combine two beds, for
        the staged left side and the right side that follows it. A
        single-address pair keeps its Left and Right controls only where the
        staged setup has them without a check on the connected receiver.
        """
        assert self._migration is not None
        entry = self._get_reconfigure_entry()
        bed_type = staged.get(CONF_BED_TYPE)
        variant = staged.get(CONF_PROTOCOL_VARIANT)
        names = {"selection": self._migration_selection_label(staged)}
        if self._pair_mode == PAIR_MODE_SINGLE_ADDRESS:
            if single_address_pairing_needs_proof(
                bed_type,
                variant,
                address=staged.get(CONF_ADDRESS),
                capabilities=staged.get("capabilities"),
            ) or not (
                supports_single_address_pairing(
                    bed_type,
                    variant,
                    resolved_variant=staged.get(CONF_KAIDI_RESOLVED_VARIANT),
                    capabilities=staged.get("capabilities"),
                    product_type=staged.get(CONF_PRODUCT_TYPE),
                    ble_device_name=staged.get(CONF_BLE_DEVICE_NAME),
                    address=staged.get(CONF_ADDRESS),
                )
            ):
                return "no_sides", names
            async with async_staged_runtime(self.hass, entry, staged) as runtime:
                controller = runtime.capability_controller if runtime is not None else None
                if controller is not None and not controller.supports_single_address_pairing:
                    return "no_sides", names
            return None
        if (app := standalone_only_app(bed_type)) is not None:
            return "standalone_only", {"app": app}
        if (
            bed_type == BED_TYPE_ERGOBQ
            and self._migration.side == SIDE_LEFT
            and self._switch_back_right is None
        ):
            # Compatibility depends on both answers. The right receiver has not
            # selected its model or derived its own motor count yet.
            return None
        left = self._pair_staged.get(SIDE_LEFT, staged)
        right = (
            staged if self._migration.side == SIDE_RIGHT
            else self._pair_staged.get(SIDE_RIGHT) or self._staged_right_side(left)
        )
        if (
            bed_type == BED_TYPE_LANGJUE
            and self._switch_back_right is None
            and right.get(CONF_PRODUCT_TYPE) is None
        ):
            return "each_receiver", names
        if bed_type in relax_remote.MODELS and CONF_PROTOCOL_VARIANT not in right:
            return "each_receiver", names
        if bed_type == BED_TYPE_ERGOMOTION_SYNC:
            saved = self._pair_saved[SIDE_RIGHT]
            right_variant = right.get(CONF_PROTOCOL_VARIANT)
            right_name = right.get(CONF_BLE_DEVICE_NAME)
            if (
                right_variant not in sync_app.route_choices(right_name)
                and resolve_profile_id(right) != resolve_profile_id(saved)
                and not (right_variant == "mancini" and sync_app.is_released_dock_mancini(saved, right_name))
            ):
                return "each_receiver", names
        setups = {SIDE_LEFT: left, SIDE_RIGHT: right}
        addresses = {str(setup.get(CONF_ADDRESS, "")).upper() for setup in setups.values()}
        if self._switch_back_right is None and any(
            isinstance(value, str) and value.upper() in addresses
            for setup in setups.values()
            for key, value in setup.items()
            if key != CONF_ADDRESS
            and value != self._pair_saved[SIDE_LEFT].get(key)
            and value != self._pair_saved[SIDE_RIGHT].get(key)
        ):
            # The app's own question confirmed one receiver by its address.
            return "each_receiver", names
        if bed_type in {BED_TYPE_OCTO, BED_TYPE_COSYWORLD} and not (
            bed_type == BED_TYPE_OCTO and variant == OCTO_VARIANT_STAR2
        ):
            # A standard Octo side is minted from what the connected bed reported.
            return "needs_connection", names
        error: str | None = None
        if left.get(CONF_BED_TYPE) != right.get(CONF_BED_TYPE):
            error = "mismatched_bed_types"
        elif is_bed_control_6_2(left) != is_bed_control_6_2(right):
            error = "linak_bed_control_pair"
        elif problem := self._bed_control_reconfigure_error(right):
            error = problem
        elif is_bed_control_6_2(left):
            # Independent live section masks govern each new 6.2 group.
            self._pair_layouts = {}
        elif bed_type == BED_TYPE_VMATBASIC and not vmatbasic_pair_supported(left, right):
            error = "vmatbasic_link_profile"
        elif bed_type == BED_TYPE_AEROFLEX and not aeroflex_pair_supported(left, right):
            error = "aeroflex_pair"
        elif bed_type == BED_TYPE_TRUEMOTION and not truemotion_pair_supported(left, right):
            error = "truemotion_pair"
        else:
            layouts: dict[str, dict[str, Any] | None] = {}
            for side, setup in setups.items():
                async with async_staged_runtime(self.hass, entry, setup) as runtime:
                    controller = runtime.capability_controller if runtime is not None else None
                    layouts[side] = (
                        _motor_layout(controller, setup.get(CONF_MOTOR_COUNT, DEFAULT_MOTOR_COUNT))
                        # A controller that reads its motors from the connected
                        # receiver has not done so here.
                        if controller is not None
                        and controller.controller_entity_discovery_complete
                        else None
                    )
            left_layout, right_layout = layouts[SIDE_LEFT], layouts[SIDE_RIGHT]
            if left_layout is None or right_layout is None:
                # Known only once connected, and never inferred from the same
                # choice on both sides: combining two beds requires it too.
                return "needs_connection", names
            if not (
                pair_layouts_match(bed_type, left_layout, right_layout)
                or suta_pair_supported(left, right)
            ):
                error = "mismatched_motor_layouts"
            self._pair_layouts = layouts
        if error is None:
            try:
                build_pair_entry_data(left, right, name=entry.title)
            except (ValueError, HomeAssistantError) as err:
                return "cannot_combine", {**names, "detail": str(err)}
            return None
        return "cannot_combine", {
            **names,
            "detail": await self._get_config_translation(f"error.{error}", ""),
        }

    async def _async_continue_pair(self, data: dict[str, Any]) -> ConfigFlowResult | None:
        """Continue a combined bed's change once one receiver's setup has passed.

        The left side hands over to the right one, which is paired and checked
        the same way. None once every receiver has passed and the review is next.
        """
        assert self._migration is not None
        if self._pair_mode is None:
            return None
        side = self._migration.side
        if side is not None:
            self._pair_staged[side] = data
            self._pair_previews[side] = dict(self._migration_preview)
        if (refusal := await self._async_pair_refusal(data)) is not None:
            return await self._async_show_split(*refusal)
        if side != SIDE_LEFT:
            return None
        self._migration = self._migration.for_receiver(self._pair_saved[SIDE_RIGHT], SIDE_RIGHT)
        self._manual_data = self._pair_staged.get(SIDE_RIGHT) or self._staged_right_side(data)
        self._pending_entry = None
        self._pending_title = None
        # The right receiver's pairing and check start from nothing.
        self._operation = None
        self._migration_verified = False
        self._migration_endpoints_checked = False
        self._migration_preview = {}
        self._migration_failed_from = None
        self._verify_form_shown = False
        self._pin_form_shown = False
        self._recheck_answers = False
        self._asking = None
        self._narrowing = None
        self._another_app_step = None
        self._pairing_remove_record = None
        self._pairing_origin_step = None
        self._pairing_result_shown = False
        self._pairing_mode = "new"
        self._pairing_verify_source = None
        self._pairing_retry_source = None
        self._pairing_verify_record = None
        self._pairing_route_certain = False
        if self._switch_back_right is None and (
            data.get(CONF_BED_TYPE) == BED_TYPE_ERGOBQ
            or richmat_blbm.is_route(data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT))
        ):
            self._discovery_info = bluetooth.async_last_service_info(
                self.hass, self._manual_data[CONF_ADDRESS], connectable=False,
            )
            if SIDE_RIGHT not in self._pair_staged:
                return await self._async_continue_route()
        return await self._async_finish_family_route()

    async def _async_migration_control_changes(self, entry: ConfigEntry) -> ControlChanges:
        """Compare the saved controls with the staged ones, for each receiver changed."""
        assert self._pending_entry is not None and self._migration is not None
        staged = {**self._pending_entry, **self._migration_preview}
        if self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS:
            pair_id = entry.data[CONF_PAIR_ID]

            def combined(unique_id: str) -> tuple[str, ...]:
                # The parent's control for both sides: the side's key, then "_both".
                _address, separator, key = unique_id.partition("_")
                return (f"{pair_id}_{key}_{SIDE_BOTH}",) if separator else ()

            first = await async_control_changes(
                self.hass,
                entry,
                {**self._pair_staged[SIDE_LEFT], **self._pair_previews.get(SIDE_LEFT, {})},
                current=self._pair_saved[SIDE_LEFT],
                copies=combined,
            )
            return merged_control_changes(
                first,
                await async_control_changes(
                    self.hass,
                    entry,
                    staged,
                    current=self._pair_saved[SIDE_RIGHT],
                    copies=combined,
                ),
            )
        if self._pair_mode == PAIR_MODE_SINGLE_ADDRESS:
            return await async_control_changes(
                self.hass,
                entry,
                staged,
                current=self._migration.saved_setup,
                # Each side, and both together, have their own copy of the control.
                copies=lambda unique_id: tuple(
                    f"{unique_id}_{side}" for side in (*PAIR_SIDES, SIDE_BOTH)
                ),
            )
        return await async_control_changes(self.hass, entry, staged)

    async def async_step_logicdata_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which LOGICDATA app runs the bed, and for Sleep Smart the bed base or pump."""
        return await self._async_family_step(LOGICDATA_FAMILY, user_input)

    async def async_step_jiecang_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app or remote controls the bed; never infer it from the bed's name."""
        return await self._async_family_step(JIECANG_FAMILY, user_input)

    async def _async_finish_family_route(self) -> ConfigFlowResult:
        """Continue a route chosen in a family step: a new bed's settings, pairing, the check."""
        if self._final_settings_pending:
            return await self._async_new_bed_settings("route")
        assert self._manual_data is not None
        data = self._manual_data
        if self._migration is not None and (error := self._bed_control_reconfigure_error(data)):
            return self.async_abort(reason=error)
        if self._migration is not None and data[CONF_BED_TYPE] != self._migration.data.get(
            CONF_BED_TYPE
        ):
            # The previous bed type's own settings must not steer pairing, the
            # check or the saved entry, such as a VMAT app's bond and timeout.
            AdjustableBedOptionsFlow._remove_irrelevant_bed_settings(
                data, data[CONF_BED_TYPE]
            )
        if (
            self._pair_mode == PAIR_MODE_SEPARATE_ADDRESS
            and self._switch_back_right is None
            and SIDE_RIGHT not in self._pair_staged
            and richmat_blbm.is_route(data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT))
        ):
            # Ask about both layouts before deciding whether there is anything to check.
            assert self._migration is not None
            if self._migration.side == SIDE_LEFT:
                self._pair_staged[SIDE_LEFT] = data
                self._migration = self._migration.for_receiver(self._pair_saved[SIDE_RIGHT], SIDE_RIGHT)
                self._manual_data = self._staged_right_side(data)
                return await self._async_continue_route()
            self._pair_staged[SIDE_RIGHT] = data
            if self._pair_setups_unchanged():
                return await self._async_abort_unchanged()
            self._migration = self._migration.for_receiver(self._pair_saved[SIDE_LEFT], SIDE_LEFT)
            self._manual_data = data = self._pair_staged[SIDE_LEFT]
        if (
            self._pair_mode is not None
            and self._migration is not None
            and self._migration.side != SIDE_RIGHT
            and not self._resolves_to_saved_setup(data)
            # Before any pairing or check: a combined bed that cannot run the
            # staged setup is told so, and nothing is spent on its receivers.
            and (refusal := await self._async_pair_refusal(data)) is not None
        ):
            return await self._async_show_split(*refusal)
        if (
            self._migration is not None
            and data[CONF_BED_TYPE] == self._migration.data.get(CONF_BED_TYPE) == BED_TYPE_ADAPTIQ
            and data[CONF_ADDRESS] == self._migration.data.get(CONF_ADDRESS)
        ):
            # Both models use the same receiver and native bond. Its proof or
            # source-scoped proxy marker belongs to the staged copy already.
            if self._resolves_to_saved_setup(data):
                return await self._async_abort_unchanged()
            return await self._async_create_selected_app_entry(
                title=data.get(CONF_NAME, "Adjustable Bed"), data=data
            )
        if self._migration is not None and grants_one_connection_per_pairing_window(
            data[CONF_BED_TYPE], data.get(CONF_PROTOCOL_VARIANT)
        ):
            # Pairing would spend the one connection the box grants per window,
            # so the entry's first connection bonds after the change, as at setup.
            return await self._async_create_selected_app_entry(
                title=data.get(CONF_NAME, "Adjustable Bed"), data=data
            )
        if requires_pairing(data[CONF_BED_TYPE], data.get(CONF_PROTOCOL_VARIANT)):
            return await (
                self.async_step_bluetooth_pairing()
                if self._route_pairing_from_discovery
                else self.async_step_manual_pairing()
            )
        return await self._finish_with_verify(data, data.get(CONF_NAME, "Adjustable Bed"))

    async def async_step_okin_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app or remote controls an Okin receiver; its GATT cannot tell."""
        return await self._async_family_step(OKIN_FAMILY, user_input)

    async def async_step_keeson_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app or remote runs a Keeson bed; shared names cannot tell."""
        return await self._async_family_step(KEESON_FAMILY, user_input)

    def _select_family_route(self, bed_type: str, variant: str | None) -> None:
        """Stage one family route, with Configure's defaults when it changes.

        An answer without a variant on the staged bed type keeps the staged
        route, so choosing it again keeps the settings the form collected.
        """
        assert self._manual_data is not None
        data = self._manual_data
        self._migration_verified = False
        self._migration_preview = {}
        if bed_type == data[CONF_BED_TYPE] == BED_TYPE_ADAPTIQ:
            # The model only changes the visible zones on the same receiver.
            if variant is not None and variant != (data.get(CONF_PROTOCOL_VARIANT) or VARIANT_AUTO):
                data[CONF_PROTOCOL_VARIANT] = variant
            return
        if bed_type == BED_TYPE_QMS_TRIMIX and data[CONF_BED_TYPE] != bed_type:
            data.pop(CONF_QMS_TRIMIX_RECEIVER, None)
        if bed_type == BED_TYPE_COMFORTBASE_ORE and data[CONF_BED_TYPE] != bed_type:
            data.pop(CONF_PRODUCT_TYPE, None)
            data.pop(CONF_COMFORTBASE_ORE_RECEIVER, None)
        if bed_type != data[CONF_BED_TYPE] and BED_TYPE_LATTOFLEX in (bed_type, data[CONF_BED_TYPE]):
            data.pop(CONF_LATTOFLEX_RECEIVER, None)
        if bed_type == BED_TYPE_JD_JINGZAO and data[CONF_BED_TYPE] != bed_type:
            data.pop(CONF_PRODUCT_TYPE, None)
            data.pop(CONF_JD_JINGZAO_RECEIVER, None)
        if bed_type in ("relax_motion", *VERIFIED_A8RM_APPS) and data[CONF_BED_TYPE] != bed_type:
            data.pop(CONF_PRODUCT_TYPE, None)
        switching_mlily_classic = (
            bed_type != data[CONF_BED_TYPE]
            and BED_TYPE_MLILY_CLASSIC in (bed_type, data[CONF_BED_TYPE])
        )
        if switching_mlily_classic:
            # A fallback enabled for another app cannot qualify this route.
            data.pop(CONF_RICHMAT_CLASSIC_THIRD_SERVICE, None)
        langjue_settings = (CONF_PRODUCT_TYPE, CONF_HAS_LIGHT, CONF_HAS_MASSAGE)
        if bed_type == BED_TYPE_LANGJUE and variant is None:
            variant = VARIANT_AUTO
        entering_langjue = bed_type == BED_TYPE_LANGJUE and (
            data[CONF_BED_TYPE] != bed_type
            or langjue_app.selected_profile(variant) is not langjue_app.selected_profile(
                data.get(CONF_PROTOCOL_VARIANT)
            )
        )
        if entering_langjue:
            for key in langjue_settings:
                data.pop(key, None)
        if bed_type == BED_TYPE_IBEDFLEX and variant is None:
            variant = VARIANT_AUTO
        # The same type name can mean other tubes in another of its apps.
        switching_ibedflex = bed_type == data[CONF_BED_TYPE] == BED_TYPE_IBEDFLEX and variant != (
            data.get(CONF_PROTOCOL_VARIANT) or VARIANT_AUTO
        )
        if switching_ibedflex:
            data.pop(CONF_PRODUCT_TYPE, None)
        if self._migration is not None:
            # Options win over data, as for the running entry.
            saved = self._migration.saved_setup
            saved_variant = saved.get(CONF_PROTOCOL_VARIANT)
            # Routes whose answers name "auto" explicitly: no saved variant is auto.
            if saved_variant is None and bed_type in (
                BED_TYPE_ERGOBQ, BED_TYPE_IBEDFLEX, BED_TYPE_LANGJUE, BED_TYPE_LEGGETT_WILINKE, BED_TYPE_SIMMONS_PLUS,
                BED_TYPE_SMARTLIFE,
            ):
                saved_variant = VARIANT_AUTO
            if bed_type == saved.get(CONF_BED_TYPE) and variant in (
                None,
                saved_variant,
            ):
                # Back on the saved route: the generic settings another route's
                # defaults replaced come back, such as Movement per tap. App
                # settings stay as the family's answer left them.
                data[CONF_BED_TYPE] = bed_type
                if bed_type == "relax_motion" and CONF_PRODUCT_TYPE in saved:
                    data[CONF_PRODUCT_TYPE] = saved[CONF_PRODUCT_TYPE]
                restore = (
                    (*_ROUTE_DEFAULT_KEYS, *langjue_settings)
                    if entering_langjue else _ROUTE_DEFAULT_KEYS
                )
                if switching_ibedflex:
                    restore = (*restore, CONF_PRODUCT_TYPE)
                if switching_mlily_classic:
                    restore = (*restore, CONF_RICHMAT_CLASSIC_THIRD_SERVICE)
                for key in restore:
                    if key in saved:
                        data[key] = copy.deepcopy(saved[key])
                    else:
                        data.pop(key, None)
                return
        if bed_type == data[CONF_BED_TYPE] and variant in (None, data.get(CONF_PROTOCOL_VARIANT)):
            return
        _apply_route_defaults(data, bed_type, variant)

    async def async_step_keeson_app(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Expand a grouped answer into its exact app or route."""
        assert self._narrowing is not None
        family, grouped = self._narrowing
        # Purple, Base and JSON are plain routes, not app rows, so key every
        # answer by its own bed type and variant.
        routes = {
            f"{answer.bed_type}:{answer.variant}" if answer.variant else answer.bed_type: answer
            for answer in grouped.group
        }
        choice = (user_input or {}).get("choice")
        if isinstance(choice, str) and choice in routes:
            return await self._async_stage_answer(family, self._visit(family), routes[choice])
        return self.async_show_form(
            step_id="keeson_app",
            data_schema=vol.Schema(
                {
                    vol.Required("choice"): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(
                                    value=key, label=_keeson_route_label(answer.bed_type, answer.variant)
                                )
                                for key, answer in routes.items()
                            ],
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_solace_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app runs a QMS-named bed; several apps share those names."""
        return await self._async_family_step(SOLACE_FAMILY, user_input)

    async def async_step_solace_woosa(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Say what Woosa Sleep controls differ before choosing it."""
        if user_input is not None:
            woosa = dataclasses.replace(SOLACE_FAMILY.answers["woosa"], step=None)
            return await self._async_stage_answer(SOLACE_FAMILY, self._visit(SOLACE_FAMILY), woosa)
        return self.async_show_form(step_id="solace_woosa", data_schema=vol.Schema({}))

    async def async_step_leggett_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which L&P app or remote runs the bed; each app has its own layout."""
        return await self._async_family_step(LEGGETT_FAMILY, user_input)

    async def async_step_jensen_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app and bed a Jensen or Svane controller runs."""
        return await self._async_family_step(JENSEN_FAMILY, user_input)

    async def async_step_sleepys_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app or receiver runs a Sleepy's Elite bed; never infer it from the bed."""
        return await self._async_family_step(SLEEPYS_FAMILY, user_input)

    async def async_step_customatic_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which Customatic app runs the bed, and for Z-Series the model."""
        return await self._async_family_step(CUSTOMATIC_FAMILY, user_input)

    async def async_step_jordans_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which Jordan's app runs the bed."""
        return await self._async_family_step(JORDANS_FAMILY, user_input)

    async def async_step_starcode_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which StarCode app runs the bed, then that app's own settings."""
        return await self._async_family_step(STARCODE_FAMILY, user_input)

    async def async_step_reverie_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the Reverie receiver from the service the bed advertises."""
        return await self._async_family_step(REVERIE_FAMILY, user_input)

    async def async_step_sleep_number_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm the Sleep Number transport from the service the bed advertises."""
        return await self._async_family_step(SLEEP_NUMBER_FAMILY, user_input)

    async def async_step_richmat_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which Richmat app or remote runs the bed; shared names and services cannot tell."""
        return await self._async_family_step(RICHMAT_FAMILY, user_input)

    async def async_step_remacro_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which store app runs a Remacro bed, offering the apps that list its model."""
        return await self._async_family_step(REMACRO_FAMILY, user_input)

    async def async_step_limoss_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app runs a Limoss receiver, or keep its generic controls."""
        return await self._async_family_step(LIMOSS_FAMILY, user_input)

    async def _async_family_step(
        self, family: AppFamily, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Ask a family's question from its declaration (``app_families.py``).

        A discovered bed's question also offers every other app. A route the
        question already settled continues; Keep keeps the saved or detected
        route; an answer stages its route and the settings it names.
        """
        shown, self._jiecang_choices = self._jiecang_choices, None
        if (another := await self._async_another_app(user_input)) is not None:
            return another
        visit = self._visit(family)
        if family.settled(visit):
            return await self._async_continue_route()
        offered = family.offered(visit)
        if (
            family is RICHMAT_FAMILY
            and not visit.guided
            and self._another_app_step == family.step
            and visit.discovery is not None
            and RICHMAT_BLBM_APP_CANDIDATE not in detect_new_bed(visit.discovery).signals
        ):
            offered.pop(richmat_blbm.APP, None)
        # A redraw can add new matches, but a name-only advertisement must not
        # invalidate app choices already displayed for this receiver.
        address = str(visit.data.get(CONF_ADDRESS, "")).upper()
        if family is JIECANG_FAMILY and shown and shown[0] == address:
            for key, answer in shown[1].items():
                if answer.then is Then.OWN_STEP:
                    offered.setdefault(key, answer)
            if "keep" in offered:
                offered["keep"] = offered.pop("keep")
        choice = (user_input or {}).get("choice")
        if choice is None:
            choice = family.preselect(visit)
        if isinstance(choice, str) and (answer := offered.get(choice)) is not None:
            if answer.keep:
                if visit.guided:
                    return await self.async_step_migration_keep()
                return await self._async_keep_detected(
                    family.step,
                    self._async_finish_family_route
                    if family.keep_then is Then.FINISH
                    else self._async_continue_route,
                )
            if answer.step is not None:
                self._narrowing = (family, answer)
                return await getattr(self, f"async_step_{answer.step}")()
            return await self._async_stage_answer(family, visit, answer)
        keys = list(offered)
        if family.form is Form.KEYS and len(keys) > _LIST_ROWS:
            # A long list of peer apps reads alphabetically; Keep stays last. A
            # labelled question keeps its order: a discovered Okin CST bed's
            # own products come before the other Okin routes (#573).
            labels = await _async_selector_labels(self.hass, f"{family.step}_choice")
            keys.sort(key=lambda key: (offered[key].keep, labels.get(key, key).casefold()))
        options: list[str] | list[SelectOptionDict] = (
            keys
            if family.form is Form.KEYS
            else [
                SelectOptionDict(
                    value=key,
                    label=offered[key].label or (family.keep_label if offered[key].keep else key),
                )
                for key in keys
            ]
        )
        selector = SelectSelector(
            SelectSelectorConfig(options=options, mode=SelectSelectorMode.DROPDOWN)
            if family.form is Form.DROPDOWN
            else SelectSelectorConfig(
                options=options,
                translation_key=f"{family.step}_choice",
                mode=SelectSelectorMode.LIST,
            )
        )
        marker = (
            vol.Required("choice", default=family.suggest(visit))
            if family.suggest is not None
            else vol.Required("choice")
        )
        if family is JIECANG_FAMILY and address:
            self._jiecang_choices = (address, offered)
        return self.async_show_form(
            step_id=family.step,
            data_schema=vol.Schema({marker: selector}),
            description_placeholders=(
                family.placeholders(visit) if family.placeholders is not None else None
            ),
        )

    def _visit(self, family: AppFamily) -> Visit:
        """Return what the family's question knows now, recording where it started."""
        assert self._manual_data is not None
        first = family.step not in self._family_incoming
        return Visit(
            hass=self.hass,
            family=family,
            data=self._manual_data,
            incoming=self._incoming(family.step),
            first=first,
            guided=self._migration is not None,
            guiding=self._migration_family is family,
            saved=self._migration.data if self._migration is not None else None,
            discovery=self._discovery_info,
        )

    async def _async_stage_answer(
        self, family: AppFamily, visit: Visit, answer: Answer
    ) -> ConfigFlowResult:
        """Stage an answer's route and settings, ask its own questions, then continue."""
        assert self._manual_data is not None
        data = self._manual_data
        changed = family.changes_route(data, answer)
        if changed:
            for key in family.clears:
                data.pop(key, None)
        if answer.keeps_settings:
            self._migration_verified = False
            self._migration_preview = {}
            data[CONF_BED_TYPE] = answer.bed_type
            if answer.variant is not None:
                data[CONF_PROTOCOL_VARIANT] = answer.variant
        else:
            self._select_family_route(answer.bed_type, answer.variant)
        if changed and family.clears_other_profiles:
            # A new app starts without the old one's own settings, as in Configure.
            AdjustableBedOptionsFlow._remove_irrelevant_bed_settings(data, answer.bed_type)
        for key, value in answer.data.items():
            if value is REMOVED:
                data.pop(key, None)
                continue
            data[key] = value
            if key in GENERIC_FIELDS:
                self._journey_set.add(key)
        if (ask := answer.ask) is None:
            return await self._async_then(family, answer)

        async def answered(answers: Mapping[str, Any]) -> ConfigFlowResult:
            assert self._manual_data is not None
            if CONF_PROTOCOL_VARIANT in answers:
                self._select_family_route(answer.bed_type, answers[CONF_PROTOCOL_VARIANT])
            asked = {key: value for key, value in answers.items() if key != CONF_PROTOCOL_VARIANT}
            self._manual_data.update(asked)
            self._journey_set.update(asked.keys() & GENERIC_FIELDS)
            self._manual_data.update(ask.settled(self._manual_data))
            return await self._async_then(family, answer)

        return await self._async_ask(ask, answered)

    async def _async_then(self, family: AppFamily, answer: Answer) -> ConfigFlowResult:
        """Continue after an answer: its route's questions, its own app question, or finish."""
        assert self._manual_data is not None
        if answer.then is Then.FINISH:
            return await self._async_finish_family_route()
        if answer.then is Then.OWN_STEP:
            step = _APP_SETUP_STEPS.get(self._manual_data[CONF_BED_TYPE])
            if step is not None and step != family.step:
                return await getattr(self, f"async_step_{step}")()
        return await self._async_continue_route()

    async def _async_continue_route(self) -> ConfigFlowResult:
        """Ask the staged route's declared questions, if it has any, then finish it."""
        assert self._manual_data is not None
        profile = setup_profile_for(self._manual_data)
        if profile is not None and profile.questions:
            return await self.async_step_profile_questions()
        if profile is not None:
            await async_import_profile(self.hass, profile)
            if profile.seed is not None:
                self._manual_data = profile.seed(
                    self.hass, self._manual_data, self._discovery_info
                )
            self._manual_data.update(profile.settled(self._manual_data))
        return await self._async_finish_family_route()

    async def async_step_profile_questions(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask the staged profile's declared questions, then finish its route."""
        from .setup_questions import setup_profile_for

        assert self._manual_data is not None
        data = self._manual_data
        asking = self._asking
        profile = asking[0] if asking is not None else setup_profile_for(data)
        assert profile is not None and profile.questions
        gen2_setup = asking is None and data.get(CONF_BED_TYPE) == BED_TYPE_LEGGETT_GEN2
        if gen2_setup and self._pair_mode is not None:
            return await self._async_finish_family_route()
        await async_import_profile(self.hass, profile)
        displayed_product = data.get(CONF_LEGGETT_GEN2_PRODUCT_ID)
        if profile.seed is not None:
            # Relax Motion's older page reads a different advertisement byte.
            # Apply the submitted page before suggesting its numeric identity.
            seed_data = data
            if data.get(CONF_BED_TYPE) == "relax_motion" and user_input is not None:
                from .setup_questions import relax_motion_seed_input
                seed_data = relax_motion_seed_input(data, user_input, self._discovery_info)
            self._manual_data = data = profile.seed(self.hass, seed_data, self._discovery_info)
            if asking is None and data.get(CONF_BED_TYPE) == BED_TYPE_SLEEP_ASSIST_PRO:
                profile = setup_profile_for(data) or profile
        if gen2_setup:
            from .beds.leggett.gen2_profiles import configured_split_head_product

            if configured_split_head_product(data) is None:
                return await self._async_finish_family_route()
            if displayed_product != data.get(CONF_LEGGETT_GEN2_PRODUCT_ID):
                # A submitted answer belongs to the product shown on the form.
                user_input = None
        context = FlowContext(self.hass, verifiable=self._verification_possible())
        if data.get(CONF_BED_TYPE) == "relax_motion" and user_input is not None:
            user_input = {**user_input, CONF_PRODUCT_TYPE: data.get(CONF_PRODUCT_TYPE)}
        answers = _profile_answers(profile, user_input or {}, data, context)
        candidate = profile.staged(data, answers)
        confirmation_key = {
            BED_TYPE_QMS_TRIMIX: CONF_QMS_TRIMIX_RECEIVER,
            BED_TYPE_ADJUSTABLE_LIFT_BED: CONF_ADJUSTABLE_LIFT_BED_RECEIVER,
            BED_TYPE_EMONS: CONF_EMONS_CONFIRMED_ADDRESS,
            BED_TYPE_CHEERS_SMART_BUTLER: CONF_CHEERS_SMART_BUTLER_RECEIVER,
            BED_TYPE_SECRET_MOTIONBED: CONF_SECRET_MOTIONBED_RECEIVER,
            BED_TYPE_DEWERT_SMART_REMOTE: CONF_DEWERT_SMART_REMOTE_RECEIVER,
            BED_TYPE_HILDING_ANDERS: CONF_HILDING_ANDERS_RECEIVER_ADDRESS,
            BED_TYPE_LUFFABENZPRO3: CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS,
            BED_TYPE_OKIN_COWAY: CONF_OKIN_COWAY_CONFIRMED_ADDRESS,
            BED_TYPE_MORPHEUS: CONF_MORPHEUS_RECEIVER,
            BED_TYPE_STAREEP: CONF_STAREEP_RECEIVER,
            BED_TYPE_TEMPUR_CHINA: CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS,
        }.get(data.get(CONF_BED_TYPE))
        if confirmation_key is not None and (user_input is None or confirmation_key not in user_input):
            candidate.pop(confirmation_key, None)
        errors = profile.errors(candidate, context) if user_input is not None else {}
        if user_input is not None and not errors and asking is not None:
            self._asking = None
            return await asking[1](answers)
        if user_input is not None and not errors:
            # What normalizing dropped stays dropped.
            # An answer that picks the route settles what that route's profile owns.
            self._manual_data = {
                **candidate,
                **(setup_profile_for(candidate) or profile).settled(candidate),
            }
            next_profile = setup_profile_for(self._manual_data)
            if next_profile is not profile and next_profile is not None and next_profile.questions and (
                data.get(CONF_BED_TYPE) == "instant_comfort"
                or (
                    data.get(CONF_BED_TYPE) == BED_TYPE_SLEEP_ASSIST_PRO
                    and len(next_profile.questions) > len(profile.questions)
                )
            ):
                # The chosen route has questions the previous form could not ask.
                return await self.async_step_profile_questions()
            if self._recheck_answers:
                # Answers that corrected a failed connection check are checked again.
                self._recheck_answers = False
                self._verify_form_shown = False
                self._pending_entry = self._manual_data
                self._async_start_probe_operation()
            return await self._async_finish_family_route()
        return self._show_profile_questions(profile, candidate, errors)

    def _show_profile_questions(
        self, profile: SetupProfile, data: Mapping[str, Any], errors: dict[str, str]
    ) -> ConfigFlowResult:
        title = profile.title(data) if profile.title else bed_type_label(data[CONF_BED_TYPE])
        if (
            (
                data.get(CONF_BED_TYPE) == BED_TYPE_ERGOBQ
                or richmat_blbm.is_route(data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT))
            )
            and self._migration is not None
            and self._migration.side is not None
        ):
            title = f"{title} ({self._migration.side.title()}, {data[CONF_ADDRESS]})"
        return self.async_show_form(
            step_id="profile_questions",
            data_schema=vol.Schema(
                _profile_question_schema(profile, data, FlowContext(self.hass), errors=errors)
            ),
            errors=errors,
            description_placeholders={"profile": title},
        )

    async def async_step_malouf_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app or receiver runs a Malouf or Lucid bed; never infer it from the bed."""
        return await self._async_family_step(MALOUF_FAMILY, user_input)

    @staticmethod
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Get the options flow for this handler."""
        if config_entry.data.get(CONF_BED_TYPE) == BED_TYPE_HOMELINK:
            return homelink.ScenesFlow()
        return AdjustableBedOptionsFlow(config_entry)

    def __init__(self) -> None:
        """Initialize the config flow."""
        self._scan_error: str | None = None
        self._discovery_info: BluetoothServiceInfoBleak | None = None
        self._air_strong: set[str] = set()
        self._discovered_devices: dict[str, BluetoothServiceInfoBleak] = {}
        self._all_ble_devices: dict[str, BluetoothServiceInfoBleak] = {}
        self._manual_data: dict[str, Any] | None = None
        self._smartlife_confirmation: tuple[str, str] | None = None
        self._hastens_confirmation: tuple[str, str] | None = None
        self._okin_gateway_confirmation: str | None = None
        self._iflex_confirmation: tuple[str, str] | None = None
        # A family route that needs pairing pairs from discovery, not manual entry.
        self._route_pairing_from_discovery = False
        # The declared questions are open again to correct a failed connection check.
        self._recheck_answers = False
        # A family answer's own questions, asked on the generic step, and what
        # applies their answers; None asks the staged profile's questions.
        self._asking: (
            tuple[SetupProfile, Callable[[Mapping[str, Any]], Awaitable[ConfigFlowResult]]] | None
        ) = None
        # Guided change of an existing entry (profile_migration).
        self._migration: MigrationSnapshot | None = None
        self._migration_family: AppFamily | None = None
        self._migration_verified = False
        self._migration_endpoints_checked = False
        # The route each family question started from, by its step.
        self._family_incoming: dict[str, tuple[str, str]] = {}
        self._jiecang_choices: tuple[str, dict[str, Answer]] | None = None
        # The family and answer a narrowing step, such as keeson_app, expands.
        self._narrowing: tuple[AppFamily, Answer] | None = None
        # What the connection check resolved for the staged route, for the
        # confirm step's control list only.
        self._migration_preview: dict[str, Any] = {}
        # A separate-address pair changes both sides together: each side's
        # saved setup, then its staged setup, check result and motor layout
        # once its turn has passed.
        self._pair_saved: dict[str, dict[str, Any]] = {}
        self._pair_staged: dict[str, dict[str, Any]] = {}
        self._pair_previews: dict[str, dict[str, Any]] = {}
        self._pair_layouts: dict[str, dict[str, Any] | None] = {}
        # Why a combined bed must be separated before this change, and what
        # the reason names.
        self._split_reason: tuple[str, dict[str, str]] = ("different_sides", {})
        # The setup Reconfigure can switch back to, whether this change does,
        # and that setup's right side.
        self._previous_setup: PreviousSetup | None = None
        self._switching_back = False
        self._switch_back_right: dict[str, Any] | None = None
        # The apps made for beds like this one, as the question first showed them.
        self._fit_rows: dict[str, str] | None = None
        # The bed-type row the app question or the brand list chose.
        self._selected_bed_type: str | None = None
        # The step that continues once the app is chosen, when the device came first.
        self._app_after_device: Literal["device", "manual_entry"] | None = None
        self._selected_protocol_variant: str | None = None
        # For disambiguation UI when BLE detection is ambiguous
        self._disambiguation_types: list[str] | None = None
        self._disambiguated_bed_type: str | None = None
        self._retrying_devices: dict[str, tuple[ConfigEntry, BluetoothServiceInfoBleak | None]] = {}
        # Carries the finalized entry across the optional verify_connection step
        self._pending_entry: dict[str, Any] | None = None
        self._pending_title: str | None = None
        # A new bed's journey: how the device was found, then its app's
        # questions, then its final settings (#676 direction A).
        self._new_bed_origin: Literal["discovered", "picked", "typed"] = "discovered"
        self._typed_address: str | None = None
        self._final_settings_pending = False
        self._final_settings_then: Literal["route", "verify"] = "route"
        # Generic fields a family or app step asked or set itself, outside a
        # declared question; the final settings leave them alone.
        self._journey_set: set[str] = set()
        # The family question a discovered bed opened, which offers every other app.
        self._another_app_step: str | None = None
        # The route a discovered bed's family settled without asking, to confirm.
        self._unasked_route: str | None = None
        # True once the verify_connection form has actually been rendered, so a
        # replayed submission from the previous form cannot be read as a
        # confirmation of a result the user never saw.
        self._verify_form_shown: bool = False
        self._axis_receiver_errors: dict[str, str] = {}
        self._avocado_disproved_addresses: set[tuple[str, str]] = set()
        self._yzm_p1_disproved_addresses: set[tuple[str, str]] = set()
        self._jerome_disproved_addresses: set[str] = set()
        self._easyctrl_disproved_addresses: set[str] = set()
        self._gmcontrol_disproved_addresses: set[str] = set()
        self._sleep_assist_disproved: set[tuple[str, str, bool]] = set()
        self._blbm_receiver_errors: dict[str, str] = {}
        self._ortho_falcon_disproved_addresses: set[str] = set()
        self._pin_form_shown: bool = False
        # The result step whose guided-change check failed; the failure form
        # hands its Try again or Keep back to it.
        self._migration_failed_from: Literal["verify_connection", "pairing_result"] | None = None
        # The family step a new bed's Keep came from, and how setup continues.
        self._keep_detected: tuple[str, Callable[[], Awaitable[ConfigFlowResult]]] | None = None
        # Set when the user chose to replace an existing host bond rather than
        # pair on top of it.
        self._pairing_remove_record: LocalBondRecord | None = None
        # Which pairing form to return to on Retry, and whether the pairing
        # result form has actually been rendered (see async_step_pairing_result).
        self._pairing_origin_step: str | None = None
        self._pairing_result_shown: bool = False
        # Which pairing operation the user asked for: a new bond, proving an
        # existing one, or replacing one.
        self._pairing_mode: str = "new"
        # The adapter that owns the bond being verified, so the check runs on the
        # route that can actually authenticate, and the record it belongs to.
        self._pairing_verify_source: str | None = None
        # An authentication failure on a proxy pins the next pairing attempt
        # to that source, even when the configured adapter is Automatic.
        self._pairing_retry_source: str | None = None
        self._pairing_verify_record: LocalBondRecord | None = None
        # True only when every route that could take the connection holds the
        # record being verified, which is what makes asserting it without
        # connecting sound (see _every_route_holds_bond).
        self._pairing_route_certain: bool = False
        # Octo capability snapshots captured per single-entry as the user connects
        # each side, so a one-link Octo pair can be captured SEQUENTIALLY across
        # resubmissions of the pair step (connect left, disconnect, connect right)
        # — the flow instance persists, so a side captured while live stays
        # available after it disconnects.
        self._captured_octo_snapshots: dict[str, dict[str, Any]] = {}
        _LOGGER.debug("AdjustableBedConfigFlow initialized")

    def _set_device_title_placeholders(self, name: str | None, address: str) -> None:
        """Identify the selected device in the flow title."""
        self.context["title_placeholders"] = {
            "name": name or "Unknown",
            "address": address.upper(),
        }

    def _prepare_disambiguation(self, detection_result: DetectionResult) -> bool:
        """Prepare the focused bed-type chooser for an ambiguous detection.

        Every uncertain match asks here, even with one candidate, because the
        chooser says the device may not be a bed. A new bed is offered current
        routes, never a compatibility ID. The detected type leads when its own
        evidence ranks it above a name-only candidate; otherwise every
        candidate is equally likely and the list is alphabetical.
        """
        self._disambiguation_types = None
        self._disambiguated_bed_type = None

        bed_type = detection_result.bed_type
        # The receiver can be known while its app remains ambiguous.
        shared_receiver_choice = _shared_receiver_choice(detection_result)
        if bed_type is None or (detection_result.confidence >= 0.7 and not shared_receiver_choice):
            return False

        candidates: list[str] = []
        for candidate in (bed_type, *(detection_result.ambiguous_types or ())):
            if candidate in VIBRADORM_FAMILY.asks:
                candidate = BED_TYPE_VIBRADORM
            if candidate not in candidates:
                candidates.append(candidate)
        lead = candidates[:1] if detection_result.confidence > _NAME_ONLY_CONFIDENCE else []
        self._disambiguation_types = [
            *lead,
            *sorted(candidates[len(lead) :], key=lambda key: bed_type_label(key).lower()),
        ]
        return True

    async def _get_config_translation(self, key: str, default: str) -> str:
        """Return a config-flow translation with a safe English fallback."""
        return await _async_translation(self.hass, "config", key, default)

    async def _async_transport_note(
        self,
        address: str,
        preferred_adapter: str | None,
        bed_type: str | None = None,
        protocol_variant: str | None = None,
    ) -> str:
        """Describe the Bluetooth path setup will most likely take.

        Recomputed on every render of the form rather than captured once when
        the flow started: which adapters and proxies can see a bed changes from
        moment to moment, and showing a path that has since disappeared is worse
        than showing none.
        """
        try:
            prediction = async_predict_path(self.hass, address, preferred_adapter)
            return await async_describe_prediction(
                self.hass,
                prediction,
                pairing_required=bool(bed_type and requires_pairing(bed_type, protocol_variant)),
            )
        except Exception:
            _LOGGER.debug("Could not describe the connection path for %s", address, exc_info=True)
            return ""

    async def _get_pairing_instructions(
        self, bed_type: str | None, protocol_variant: str | None = None
    ) -> str:
        """Return pairing instructions tailored to the selected bed type."""
        if bed_type == BED_TYPE_SLEEP_NUMBER:
            return await self._get_config_translation(
                "step.bluetooth_pairing.data_description.pairing_instructions_sleep_number",
                "1. Put your bed in pairing mode (hold the side pairing button until the blue light blinks)\n"
                "2. Choose **Pair now**, then select **Submit**.",
            )
        if bed_type == BED_TYPE_LEGGETT_GEN2:
            # LP Comfort Connect pairing steps, from the LP Control app's
            # pairing_mode_instructions_gen2 / settings_pair_another_phone_msg.
            return await self._get_config_translation(
                "step.bluetooth_pairing.data_description.pairing_instructions_leggett_gen2",
                "1. Unplug your bed's power cord and remove any batteries from the power supply.\n"
                "2. Plug the bed back in. Wait for a small chime and a pulsing blue light "
                "under the bed.\n"
                "3. While the light is pulsing, promptly choose **Pair now** and select **Submit**.",
            )
        if bed_type in {
            BED_TYPE_OKIN_UUID,
            BED_TYPE_OKIN_CST,
            BED_TYPE_OKIN_RF_ECO_BT,
            BED_TYPE_LEGGETT_OKIN,
            # Their guides send the user to the same OKIN pairing mode.
            BED_TYPE_OKIN_64BIT,
            BED_TYPE_RESIDENT,
        }:
            return await self._get_config_translation(
                "step.bluetooth_pairing.data_description.pairing_instructions_okin",
                "1. Put the OKIN base into Bluetooth pairing mode by power-cycling the control box: "
                "unplug it for ~30 seconds, then plug it back in. The status light blinks blue, then turns "
                "green after ~20 seconds. (Some models instead use the under-bed lamp/light button - hold it "
                "until the light blinks blue.) There is no separate Bluetooth pairing button; any Pair/Learn "
                "button on the box only syncs the RF remote.\n"
                "2. While the light is active, choose **Pair now** and select **Submit**.",
            )
        return await self._get_config_translation(
            "step.bluetooth_pairing.data_description.pairing_instructions_generic",
            # No documented procedure for these beds, so none is invented here.
            "1. Put the bed into Bluetooth pairing mode as its manual describes.\n"
            "2. Choose **Pair now**, then select **Submit**.",
        )

    def _get_octo_split_setup_note(
        self,
        *,
        address: str,
        name: str | None,
        bed_type: str | None,
    ) -> str | None:
        """Return setup guidance for split Octo beds with one controller per side."""
        if bed_type != BED_TYPE_OCTO or not name:
            return None

        normalized_name = name.strip().lower()
        if not normalized_name:
            return None

        normalized_address = address.upper()
        candidates: list[BluetoothServiceInfoBleak] = []
        seen_addresses: set[str] = set()
        for device_map in (self._discovered_devices, self._all_ble_devices):
            for candidate in device_map.values():
                candidate_address = candidate.address.upper()
                if candidate_address in seen_addresses:
                    continue
                seen_addresses.add(candidate_address)
                candidates.append(candidate)

        if not candidates:
            candidates = get_discovered_service_info(
                self.hass,
                include_non_connectable=True,
            )

        matching_addresses: set[str] = set()
        for candidate in candidates:
            if candidate.address.upper() == normalized_address:
                continue
            if (candidate.name or "").strip().lower() != normalized_name:
                continue
            if detect_bed_type(candidate) != BED_TYPE_OCTO:
                continue
            matching_addresses.add(candidate.address.upper())

        if not matching_addresses:
            return None

        device_count = len(matching_addresses)
        device_word = "device" if device_count == 1 else "devices"
        verb = "is" if device_count == 1 else "are"
        return (
            f"{device_count} other Octo {device_word} named {name} {verb} visible. "
            "Split Octo beds often expose one BLE address per side, so add the other address "
            "as a second Adjustable Bed device if this one only moves one side. "
            "'Back + Legs Up' only affects the currently connected controller."
        )

    def _maybe_add_advertisement_metadata(
        self,
        entry_data: dict[str, Any],
        *,
        manufacturer_data: dict[int, bytes] | None = None,
    ) -> dict[str, Any]:
        """Cache the app selectors that can change after discovery."""
        if (
            entry_data.get(CONF_BED_TYPE) == BED_TYPE_LINAK
            and entry_data.get(CONF_PROTOCOL_VARIANT) == LINAK_VARIANT_BED_CONTROL_6_2
        ):
            from .codec.linak import ArtifactParseError, BedControlProduct
            from .profiles.linak import bed_control_product

            info = bluetooth.async_last_service_info(self.hass, entry_data[CONF_ADDRESS], connectable=True)
            data = manufacturer_data if manufacturer_data is not None else info.manufacturer_data if info else None
            try:
                if bed_control_product(data) is BedControlProduct.LA10:
                    return {**entry_data, CONF_LINAK_LA10: True}
            except ArtifactParseError:
                pass
            return entry_data
        if entry_data.get(CONF_BED_TYPE) == BED_TYPE_REMACRO:
            return add_remacro_model(
                entry_data,
                remacro_manufacturer_data(self.hass, entry_data[CONF_ADDRESS], manufacturer_data),
            )
        if entry_data.get(CONF_BED_TYPE) != BED_TYPE_KAIDI:
            return entry_data

        advertisement = resolve_kaidi_advertisement(
            self.hass,
            entry_data[CONF_ADDRESS],
            manufacturer_data=manufacturer_data,
        )
        return add_kaidi_entry_metadata(entry_data, advertisement)

    def _remacro_variant_error(
        self,
        bed_type: str | None,
        protocol_variant: str,
        address: str,
        manufacturer_data: dict[int, bytes] | None = None,
        *,
        saved_la10: bool = False,
    ) -> str | None:
        """Return a form error when the chosen app does not list the bed's model."""
        if bed_type == BED_TYPE_LINAK and protocol_variant == LINAK_VARIANT_BED_CONTROL_6_2:
            from .codec.linak import ArtifactParseError, BedControlProduct
            from .profiles.linak import bed_control_product

            info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
            data = manufacturer_data if manufacturer_data is not None else info.manufacturer_data if info else None
            try:
                if bed_control_product(data, allow_unpaired_la10=saved_la10) is not BedControlProduct.FILTERED:
                    return None
            except ArtifactParseError:
                pass
            return "linak_bed_control_product_not_in_app"
        if bed_type == BED_TYPE_LINAK and protocol_variant == "tempur_relax":
            from .profiles.linak import tempur_advertisement_allowed

            info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
            data = manufacturer_data if manufacturer_data is not None else info.manufacturer_data if info else None
            return None if tempur_advertisement_allowed(data) else "tempur_product_not_in_app"
        if bed_type != BED_TYPE_REMACRO:
            return None
        problem, _ = remacro_entry_problem(
            {CONF_PROTOCOL_VARIANT: protocol_variant},
            remacro_manufacturer_data(self.hass, address, manufacturer_data),
        )
        return "remacro_model_not_in_app" if problem == "not_in_app" else None

    async def _async_abort_diagnostic_browser(
        self,
        *,
        address: str,
        name: str | None,
        source: str | None,
        connectable: bool | None,
    ) -> ConfigFlowResult:
        """Finish the BLE browser flow without creating a config entry."""
        if connectable is None:
            connectable_text = ""
        else:
            key = "connectable" if connectable else "not_connectable_note"
            connectable_text = await self._get_config_translation(
                f"step.diagnostic.data.{key}",
                "Home Assistant can connect to it."
                if connectable
                else "The adapter or proxy that found it cannot connect to it.",
            )
        return self.async_abort(
            reason="diagnostic_browser_ready",
            description_placeholders={
                "name": name
                or await self._get_config_translation("step.diagnostic.data.unknown_name", "Unnamed"),
                "address": address,
                "source": source or "-",
                "connectable": connectable_text,
            },
        )

    def _configured_entries_by_address(self) -> dict[str, ConfigEntry]:
        """Return active entries keyed by normalized Bluetooth address.

        Paired entries (Dual Bed 4.0) have a synthetic ``pair_<id>`` unique_id, so
        they are additionally indexed by each member MAC. Otherwise re-discovery
        of an absorbed side would slip past the dedup and create a duplicate
        standalone entry. Single-bed entries have no members, so they are
        unaffected.

        Ignored discovery placeholders must remain selectable in a user-started
        flow. Home Assistant replaces the ignored entry when that flow creates
        the real entry; treating it as configured here made the bed disappear
        from both device pickers and led users to an unhelpful duplicate error.
        """
        configured: dict[str, ConfigEntry] = {}
        for entry in self.hass.config_entries.async_entries(DOMAIN):
            if entry.source == SOURCE_IGNORE:
                continue
            candidate = entry.unique_id or entry.data.get(CONF_ADDRESS)
            if isinstance(candidate, str):
                configured[candidate.upper()] = entry
            for member in pair_member_addresses(entry.data):
                configured[member] = entry
        return configured

    def _octo_capability_snapshot(self, entry: ConfigEntry) -> dict | None:
        """Capability snapshot for a single Octo entry — its LIVE controller's, or
        the one cached earlier this flow, or None (not Octo / never connected).

        Octo discovers its capabilities post-connect, and a one-link Octo only ever
        has ONE side connected at a time, so we cache each side's snapshot the
        moment it is live and fall back to that cache when it later disconnects.
        That lets the user capture both sides SEQUENTIALLY (connect left, disconnect,
        connect right) across resubmissions of the pair step instead of needing both
        connected at once — which the single-connection profile is designed to avoid.
        """
        if entry.data.get(CONF_BED_TYPE) not in {BED_TYPE_OCTO, BED_TYPE_COSYWORLD}:
            return None
        coordinator = loaded_runtime(self.hass, entry.entry_id)
        snapshot_fn = getattr(getattr(coordinator, "controller", None), "capability_snapshot", None)
        live = snapshot_fn() if callable(snapshot_fn) else None
        if isinstance(live, dict):
            # Copy before caching/returning so later controller or builder mutation
            # can't change the cached sequential snapshot.
            snapshot = dict(live)
            self._captured_octo_snapshots[entry.entry_id] = snapshot
            return dict(snapshot)
        cached = self._captured_octo_snapshots.get(entry.entry_id)
        if isinstance(cached, dict):
            return dict(cached)
        # Older paired snapshots predate capability records. Keep their saved
        # fields available for offline setup, while OctoController treats them
        # as non-authoritative until current complete discovery arrives.
        capabilities = entry.data.get("capabilities")
        legacy = capabilities.get(entry.data[CONF_BED_TYPE]) if isinstance(capabilities, Mapping) else None
        return dict(legacy) if isinstance(legacy, Mapping) else None

    def _offline_safe_bed_type(self, entry: ConfigEntry) -> str | None:
        """Return the bed type pairing compares."""
        return entry.data.get(CONF_BED_TYPE)

    def _resolved_pair_side_data(self, entry: ConfigEntry) -> dict[str, Any]:
        """Return the merged ``data`` and ``options`` a pair child is built from.

        Options (e.g. customized angle limits, which the coordinator reads before
        data) are merged in so they survive the original being absorbed.
        """
        return {**entry.data, **dict(entry.options)}

    def _is_octo_star2(self, entry: ConfigEntry) -> bool:
        """Whether ``entry`` is an Octo Remote Star2 bed — a different protocol with
        FIXED capabilities and no PIN/snapshot, so it is statically offline-safe
        (unlike standard Octo, which needs a live capability snapshot)."""
        return (
            entry.data.get(CONF_BED_TYPE) == BED_TYPE_OCTO
            and entry.data.get(CONF_PROTOCOL_VARIANT) == OCTO_VARIANT_STAR2
        )

    def _is_octo_one_motor_lift(self, entry: ConfigEntry) -> bool:
        """Return whether an OCTO entry uses the standalone one-motor lift layout."""
        if entry.data.get(CONF_BED_TYPE) not in {BED_TYPE_OCTO, BED_TYPE_COSYWORLD}:
            return False
        data = {**entry.data, **dict(entry.options)}
        override = data.get(CONF_OCTO_MOTOR_COUNT_OVERRIDE)
        if entry.data.get(CONF_BED_TYPE) == BED_TYPE_OCTO and override not in (None, "auto"):
            return override == "1" or override == 1
        snapshot = self._octo_capability_snapshot(entry)
        discovered_count = snapshot.get("discovered_motor_count") if snapshot else None
        if type(discovered_count) is int and 1 <= discovered_count <= 4:
            return discovered_count == 1
        records = snapshot.get("capability_records") if snapshot else None
        motor_record = (
            records.get("1", records.get("000001")) if isinstance(records, dict) else None
        )
        characteristic = (
            motor_record.get("characteristic") if isinstance(motor_record, dict) else None
        )
        if isinstance(characteristic, list) and characteristic:
            return characteristic[0] == 1
        return False

    async def _pair_layout_snapshot(self, entry: ConfigEntry) -> dict[str, Any] | None:
        """Capture the side's generic motor layout from its capability controller.

        Prefer the loaded controller, otherwise mint the protocol's supported
        client-free capability controller. If neither is available, the layout is
        unknown and pairing is blocked rather than inferred from another protocol.
        The persisted snapshot keeps the decision auditable after absorption.
        """
        from .coordinator import AdjustableBedCoordinator

        coordinator = loaded_runtime(self.hass, entry.entry_id)
        if not isinstance(coordinator, AdjustableBedCoordinator):
            coordinator = await AdjustableBedCoordinator.async_create(self.hass, entry)
        if coordinator.capability_controller is None:
            await coordinator.async_prime_offline_controller()
        return _motor_layout(
            coordinator.capability_controller,
            entry.options.get(
                CONF_MOTOR_COUNT,
                entry.data.get(CONF_MOTOR_COUNT, DEFAULT_MOTOR_COUNT),
            ),
        )

    def _is_absorbed_pair_member(self, address: str) -> bool:
        """Whether ``address`` is already a side of an existing paired bed."""
        member = address.upper()
        return any(
            member in pair_member_addresses(entry.data)
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        )

    def _async_abort_retrying_entry(self, address: str) -> ConfigFlowResult:
        """Explain how to recover when the bed is already stuck retrying setup."""
        entry, info = self._retrying_devices[address]
        display_name = entry.title or (info.name if info is not None else None) or "Unknown"
        return self.async_abort(
            reason="configured_retrying",
            description_placeholders={
                "name": display_name,
                "address": address,
            },
        )

    def _retrying_display_name(
        self,
        entry: ConfigEntry,
        info: BluetoothServiceInfoBleak | None,
    ) -> str:
        """Return the most helpful name for a retrying config entry."""
        return entry.title or (info.name if info is not None else None) or "Unknown"

    async def _get_retrying_option_suffix(self) -> str:
        """Return the localized selector hint for retrying configured beds."""
        return await self._get_config_translation(
            "abort.configured_retrying_suffix",
            "[already configured, setup retry]",
        )

    def _format_retrying_option_label(
        self,
        address: str,
        entry: ConfigEntry,
        info: BluetoothServiceInfoBleak | None,
        *,
        suffix: str,
    ) -> str:
        """Format the selector label for a retrying configured bed."""
        return f"{self._retrying_display_name(entry, info)} ({address}) {suffix}"

    def _select_discovery(self, info: BluetoothServiceInfoBleak) -> None:
        from .profiles.smart_air_bed import observe

        self._discovery_info = info
        self._set_device_title_placeholders(info.name, info.address)
        observe(info, self._air_strong)

    async def async_step_bluetooth(
        self, discovery_info: BluetoothServiceInfoBleak
    ) -> ConfigFlowResult:
        """Handle the bluetooth discovery step."""
        # Respect the user's global opt-out: suppress automatic discovery cards
        # entirely (no flow, no Repairs issue, no discovery-log entry). Manual
        # "Add Integration" is unaffected and still lists nearby devices.
        if await async_is_discovery_disabled(self.hass):
            _LOGGER.debug(
                "Ignoring discovered device %s - automatic discovery is disabled",
                discovery_info.address,
            )
            return self.async_abort(reason="discovery_disabled")

        _LOGGER.debug(
            "Bluetooth discovery triggered for device: %s (name: %s, RSSI: %s)",
            discovery_info.address,
            discovery_info.name,
            discovery_info.rssi,
        )
        _LOGGER.debug("Discovery info details:")
        _LOGGER.debug("  Address: %s", discovery_info.address)
        _LOGGER.debug("  Name: %s", discovery_info.name)
        _LOGGER.debug("  Service UUIDs: %s", discovery_info.service_uuids)
        _LOGGER.debug(
            "  Manufacturer IDs: %s", list(public_advertisement_records(discovery_info))
        )
        _LOGGER.debug("  Service data UUIDs: %s", list(discovery_info.service_data or {}))

        # Normalize address to uppercase to prevent duplicates from case mismatches
        # between Bluetooth discovery (may be lowercase) and manual entry (normalized)
        await self.async_set_unique_id(discovery_info.address.upper())
        self._abort_if_unique_id_configured()

        # Don't re-offer a side already absorbed into a paired bed: its MAC is a
        # pair member, not the paired entry's (synthetic) unique_id, so the abort
        # above won't catch it.
        if self._is_absorbed_pair_member(discovery_info.address):
            return self.async_abort(reason="already_configured")

        # Use detailed detection to get confidence and ambiguity info
        detection_result = detect_new_bed(discovery_info)
        bed_type = detection_result.bed_type
        if bed_type is not None and started_by_foreign_service_data(discovery_info, bed_type):
            # Any maker's record passes that matcher, so it offers only its own app.
            bed_type = None

        if bed_type is None:
            # Devices that match our broad Bluetooth manifest matchers but aren't
            # recognised as a bed are silently ignored. We deliberately do NOT
            # raise a Repairs issue here: most matches are unrelated BLE devices
            # (the manifest matches generic manufacturer IDs / name prefixes), so
            # nagging the user about every passing speaker, sensor or phone would
            # be noise. Discovery simply aborts; users add unsupported beds via
            # the manual flow, which offers a support bundle.
            _LOGGER.debug(
                "Device %s is not a supported bed type, aborting",
                discovery_info.address,
            )
            return self.async_abort(reason="not_supported")

        # First-time setup can fail before any entry exists. Load the domain
        # so the support action and its download route are already available.
        await async_setup_component(self.hass, DOMAIN, {})

        _LOGGER.info(
            "Detected supported bed: %s at %s (name: %s) with confidence %.1f",
            bed_type,
            discovery_info.address,
            discovery_info.name,
            detection_result.confidence,
        )

        # Persist a compact record of this auto-detection so misidentified devices
        # can be diagnosed and reported later. Without this the signals behind a
        # false positive are lost once the discovery card is dismissed (HA only
        # persists the bare MAC for devices the user explicitly ignores).
        device_info = capture_device_info(discovery_info, bed_type=bed_type)
        try:
            await async_get_discovery_log(self.hass).async_record(
                address=device_info.address,
                name=device_info.name,
                service_uuids=device_info.service_uuids,
                manufacturer_data=device_info.manufacturer_data,
                bed_type=bed_type,
                confidence=detection_result.confidence,
                signals=detection_result.signals,
            )
        except Exception as err:
            _LOGGER.warning(
                "Failed to record auto-detection for %s: %s",
                device_info.address,
                err,
            )

        self._select_discovery(discovery_info)

        # Check if disambiguation is needed (low confidence with alternatives)
        if self._prepare_disambiguation(detection_result):
            _LOGGER.debug(
                "Ambiguous detection for %s - showing disambiguation UI with options: %s",
                discovery_info.address,
                self._disambiguation_types,
            )
            return await self.async_step_bluetooth_disambiguate()

        return await self.async_step_bluetooth_confirm()

    async def async_step_bluetooth_disambiguate(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which candidate app runs a device whose detection is uncertain.

        Shows the candidates detection found, in ``_prepare_disambiguation``'s
        order, instead of every app. The device may not be a bed, and every
        app stays one choice away.
        """
        assert self._discovery_info is not None
        assert self._disambiguation_types is not None

        if self._is_absorbed_pair_member(self._discovery_info.address):
            return self.async_abort(reason="already_configured")

        if user_input is not None:
            selected = user_input.get("bed_type_choice")
            if selected == "show_all":
                # Every app, with this device's journey after it.
                _LOGGER.debug("User chose to search every app")
                return await self._async_search_every_app()
            self._disambiguated_bed_type = selected
            _LOGGER.debug("User disambiguated bed type to: %s", selected)
            return await self.async_step_bluetooth_confirm()

        from .profile_review import route_label

        # Build options for disambiguation - only the detected candidates
        detection = detect_new_bed(self._discovery_info)
        options: list[SelectOptionDict] = []
        for bed_type in self._disambiguation_types:
            # The detected bed type keeps the variant its advertisement names.
            variant = detection.variant if bed_type == detection.bed_type else None
            display_name = CANDIDATE_LABELS.get(bed_type) or route_label(
                {CONF_BED_TYPE: bed_type, CONF_PROTOCOL_VARIANT: variant}
            )
            if bed_type == BED_TYPE_RICHMAT_CLASSIC_APPS and RICHMAT_BLBM_APP_CANDIDATE in detection.signals:
                display_name = f"{richmat_blbm.NAME} / {display_name}"
            options.append(SelectOptionDict(value=bed_type, label=display_name))

        # Every app stays one choice away, with a translated label
        show_all_label = await self._get_config_translation(
            "step.bluetooth_disambiguate.data.show_all_option",
            "Another app or remote: search every app",
        )
        options.append(SelectOptionDict(value="show_all", label=show_all_label))

        return self.async_show_form(
            step_id="bluetooth_disambiguate",
            data_schema=vol.Schema(
                {
                    vol.Required("bed_type_choice"): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
            description_placeholders={
                "name": self._discovery_info.name or "Unknown",
                "address": self._discovery_info.address.upper(),
            },
        )

    async def async_step_bluetooth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which app runs a discovered bed, from its detected family's apps (A3).

        A route whose family asks which app runs it asks that question, with
        another app one answer away. Otherwise this step lists the detected bed
        type's own rows, and it also confirms a route a family settled from the
        receiver without asking.
        """
        assert self._discovery_info is not None

        # The bed may have joined a pair while this discovery was awaiting input.
        if self._is_absorbed_pair_member(self._discovery_info.address):
            return self.async_abort(reason="already_configured")

        self._new_bed_origin = "discovered"
        staged = self._unasked_route
        detection = detect_new_bed(self._discovery_info)
        detected = self._disambiguated_bed_type or detection.bed_type
        # The variant the advertisement names belongs to its own bed type only.
        detected_variant = detection.variant if detected == detection.bed_type else None
        if user_input is None and staged is None:
            if self._disambiguated_bed_type is None and self._prepare_disambiguation(detection):
                return await self.async_step_bluetooth_disambiguate()
            if detected is None:
                return await self._async_search_every_app()
            if (family := question_family(detected)) is not None:
                # The family's question is this bed's app question.
                question = family.step
                self._another_app_step = question
                result = await self._async_start_new_bed(detected, detected_variant)
                if result.get("type") is not FlowResultType.FORM or result.get("step_id") == question:
                    return result
                # The family settled the route from the receiver without
                # asking, so confirm it before its own questions.
                assert self._manual_data is not None
                staged = self._unasked_route = bed_type_choice(
                    self._manual_data[CONF_BED_TYPE], self._manual_data.get(CONF_PROTOCOL_VARIANT)
                )
                self._another_app_step = None
                self._final_settings_pending = False
        office = (
            bed_type_choice(BED_TYPE_SMARTOFFICE, detected_variant)
            if detected == BED_TYPE_SMARTOFFICE and detected_variant in smartoffice.OFFICE_MODELS
            else None
        )
        route = staged or office or detected or BED_TYPE_DIAGNOSTIC
        if staged is None and detected in (BED_TYPE_ADAPTIQ, BED_TYPE_ERGOBQ):
            route = bed_type_choice(detected, detected_variant)
        another = await self._get_config_translation(
            "step.bluetooth_confirm.data.another", "Another app or remote: search every app"
        )
        app_rows = _bed_type_rows(route)
        if RICHMAT_BLBM_APP_CANDIDATE not in detection.signals:
            # A shared Classic family candidate can suggest other apps on its own.
            blbm_choice = bed_type_choice(BED_TYPE_RICHMAT_CLASSIC_APPS, richmat_blbm.APP)
            app_rows = {label: choice for label, choice in app_rows.items() if choice != blbm_choice}
        options = [
            *(
                SelectOptionDict(value=choice, label=label)
                for label, choice in app_rows.items()
                if office is None or choice != bed_type_choice(BED_TYPE_SMARTOFFICE, smartoffice.SHARED)
            ),
            SelectOptionDict(value=_ANOTHER_APP, label=another),
        ]
        picker: Any = (
            _SearchableSelect(options)
            if len(options) > _LIST_ROWS
            else SelectSelector(SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST))
        )
        if user_input is not None:
            choice = picker(user_input[CONF_BED_TYPE])
            if choice == _ANOTHER_APP:
                return await self._async_search_every_app()
            self._unasked_route = None
            bed_type, variant = resolve_bed_type_choice(choice)
            return await self._async_start_new_bed(bed_type, variant)
        if route not in {option["value"] for option in options} or (
            office is None and resolve_bed_type_choice(route)[0] in VARIANT_REQUIRED_BED_TYPES
            and len(options) > 2
        ):
            # A bed type that runs only as one of its apps suggests none of them.
            route = None
        default = picker.shown(route) if isinstance(picker, _SearchableSelect) else route
        marker = (
            vol.Required(CONF_BED_TYPE, default=default)
            if default is not None
            else vol.Required(CONF_BED_TYPE)
        )
        return self.async_show_form(
            step_id="bluetooth_confirm",
            data_schema=vol.Schema({marker: picker}),
            description_placeholders={
                "name": self._discovery_info.name or "Unknown",
                "address": self._discovery_info.address.upper(),
                "family": _family_name(self._discovery_info, detected),
            },
        )

    def _reset_family_state(self) -> None:
        """Forget the route each family question started from, for a new journey."""
        if self._iflex_confirmation is not None and self._iflex_confirmation[0] == BED_TYPE_RIZE_AVIADA:
            self._iflex_confirmation = None
        self._family_incoming.clear()
        self._jiecang_choices = None
        self._narrowing = None
        self._asking = None

    async def _async_ask(
        self,
        questions: SetupProfile,
        then: Callable[[Mapping[str, Any]], Awaitable[ConfigFlowResult]],
    ) -> ConfigFlowResult:
        """Ask a family answer's own questions on the generic step; ``then`` applies them."""
        self._asking = (questions, then)
        return await self.async_step_profile_questions()

    def _incoming(self, step_id: str) -> tuple[str, str]:
        """Return the route a family question started from, recorded on its first visit."""
        assert self._manual_data is not None
        return self._family_incoming.setdefault(
            step_id,
            (
                self._manual_data[CONF_BED_TYPE],
                self._manual_data.get(CONF_PROTOCOL_VARIANT) or VARIANT_AUTO,
            ),
        )

    async def _async_another_app(
        self, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult | None:
        """Search every app when a family question's answer asks for another one."""
        answer = (user_input or {}).get("choice")
        if self._another_app_step is None or answer != _ANOTHER_APP:
            return None
        if self._migration is not None:
            # Reconfigure leaves the family for the full bed-type list.
            self._another_app_step = None
            self._migration_family = None
            return await self.async_step_reconfigure_bed_type()
        return await self._async_search_every_app()

    async def _async_search_every_app(self) -> ConfigFlowResult:
        """Ask the app question for this bed, when its family's list does not name its app."""
        self._another_app_step = None
        self._unasked_route = None
        self._final_settings_pending = False
        self._manual_data = None
        self._reset_family_state()
        self._selected_bed_type = None
        self._selected_protocol_variant = None
        self._app_after_device = "device"
        return await self.async_step_select_app()

    def _seed_new_bed(self, bed_type: str, variant: str | None) -> dict[str, Any]:
        """Return a new bed's entry before its app's questions: the device and its route."""
        info = self._discovery_info
        address = info.address.upper() if info is not None else self._typed_address
        assert address is not None
        data: dict[str, Any] = {
            CONF_ADDRESS: address,
            CONF_NAME: (info.name if info is not None else None) or "Adjustable Bed",
            CONF_BED_TYPE: bed_type,
            CONF_PROTOCOL_VARIANT: variant or _default_setup_route(bed_type),
            # Home Assistant chooses the path for every new bed: the scanner
            # that happened to list a picked one is no preference.
            CONF_PREFERRED_ADAPTER: ADAPTER_AUTO,
        }
        if bed_type == BED_TYPE_SMART_MATTRESS_PRO:
            # Its peripheral name is the owner's hardware code.
            data[CONF_NAME] = "Smart Mattress Pro"
        if bed_type == BED_TYPE_SOLACE and info is not None and info.name:
            data[CONF_BLE_DEVICE_NAME] = info.name
        _okin_receiver_cadence(data, bed_type, variant)
        if info is not None:
            packet_name = advertised_local_name(info) if bed_type == BED_TYPE_MOTOSLEEP else None
            name = packet_name if isinstance(packet_name, str) and packet_name else info.name
            data.update(_name_rule_setup_name(bed_type, name))
        elif bed_type in RICHMAT_MH_APPS and (
            seen := bluetooth.async_last_service_info(self.hass, address, connectable=False)
        ):
            # The app's name rule reads the raw advertised name.
            data.update(_name_rule_setup_name(bed_type, seen.name))
        return data

    async def _async_previous_probe_released(self, address: str) -> bool:
        """A changed app or missing scanner can bypass the next probe's cleanup."""
        if self._retained_operation_address == address and self._retained_client_is_live():
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_PROBE_TIMEOUT_SECONDS):
                    await self._async_release_client()
            if self._retained_client_is_live():
                return False
        # An earlier flow can still own this address after its form has closed.
        return async_get_connect_lock(self.hass, address).retained_setup_client is None

    async def _async_start_new_bed(self, bed_type: str, variant: str | None) -> ConfigFlowResult:
        """Stage a new bed's route, ask its app's questions, then its final settings."""
        data = self._seed_new_bed(bed_type, variant)
        previous = self._pending_entry
        if (
            previous is not None
            and (
                previous.get(CONF_BED_TYPE) == BED_TYPE_SLEEPTONE
                or svenson.is_route(previous.get(CONF_BED_TYPE), previous.get(CONF_PROTOCOL_VARIANT))
            )
            and not await self._async_previous_probe_released(data[CONF_ADDRESS])
        ):
            self._app_after_device = "device"
            return await self.async_step_select_app(errors={"base": "svenson_probe_release"})

        self._reset_family_state()
        self._journey_set = set()
        self._final_settings_pending = True
        pairing_step: Literal["bluetooth_pairing", "manual_pairing"] = (
            "bluetooth_pairing" if self._new_bed_origin == "discovered" else "manual_pairing"
        )
        if app_step := await self._async_app_setup_step(data, pairing_step=pairing_step):
            return app_step
        self._manual_data = data
        self._route_pairing_from_discovery = pairing_step == "bluetooth_pairing"
        return await self._async_finish_family_route()

    async def _async_new_bed_settings(self, then: Literal["route", "verify"]) -> ConfigFlowResult:
        """Ask a new bed's final settings once its app is settled, then continue with ``then``."""
        self._final_settings_then = then
        self._another_app_step = None
        return await self.async_step_finish_settings()

    @callback
    def async_show_form(
        self,
        *,
        step_id: str | None = None,
        data_schema: vol.Schema | None = None,
        errors: dict[str, str] | None = None,
        description_placeholders: Mapping[str, str] | None = None,
        last_step: bool | None = None,
        preview: str | None = None,
    ) -> ConfigFlowResult:
        """Show a form; a discovered bed's family question also offers every other app."""
        if step_id is not None and step_id == self._another_app_step and data_schema is not None:
            data_schema = _offer_another_app(data_schema)
        return super().async_show_form(
            step_id=step_id,
            data_schema=data_schema,
            errors=errors,
            description_placeholders=description_placeholders,
            last_step=last_step,
            preview=preview,
        )

    async def async_step_finish_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask a new bed's own settings once its app and route are settled (A6).

        Fields the route's profile sets or asks itself are not shown, and timing
        is collapsed under Advanced connection and timing.
        """
        assert self._manual_data is not None
        data = self._manual_data
        bed_type: str = data[CONF_BED_TYPE]
        variant: str = data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO)
        from .coordinator import AdjustableBedCoordinator

        # The motor count default and the profile's questions read the route's tables.
        await AdjustableBedCoordinator.async_import_tables(self.hass, data)
        await async_import_profile(self.hass, _final_settings_questions(bed_type, variant))
        info = self._discovery_info
        signals = detect_bed_type_detailed(info).signals if info is not None else None
        hidden = {
            *hidden_generic_fields(bed_type, variant),
            *_unused_generic_fields(bed_type, variant, data),
            *self._journey_set,
        }
        routes = (
            {}
            if (bed_type, variant) in APP_VARIANT_CHOICES or CONF_PROTOCOL_VARIANT in hidden
            else _setup_routes(bed_type)
        )
        errors: dict[str, str] = {}
        if user_input is not None:
            submitted = {**user_input, **(user_input.get("timing") or {})}
            chosen = (user_input.get("advanced") or {}).get(CONF_PROTOCOL_VARIANT)
            drawn = variant
            if len(routes) >= 2 and chosen in routes:
                variant = chosen
            if bed_type == BED_TYPE_LINAK and variant in {"tempur_relax", LINAK_VARIANT_BED_CONTROL_6_2}:
                await async_import_modules(self.hass, "codec.linak", "profiles.linak")
            entry, errors = self._new_bed_entry(submitted, variant, hidden, signals, drawn)
            if not errors:
                self._final_settings_pending = False
                self._manual_data = entry
                if self._operation is not None:
                    # A probe an app step began shows the final name and adapter.
                    self._pending_entry = entry
                    self._async_start_probe_operation()
                if self._final_settings_then == "verify":
                    return await self._finish_with_verify(entry, entry[CONF_NAME])
                return await self._async_finish_family_route()
        return self.async_show_form(
            step_id="finish_settings",
            data_schema=vol.Schema(
                self._new_bed_settings_schema(bed_type, variant, hidden, routes, signals)
            ),
            errors=_variant_errors_to_base(errors),
            description_placeholders=await self._new_bed_settings_notes(user_input),
        )

    def _new_bed_settings_schema(
        self,
        bed_type: str,
        variant: str,
        hidden: Collection[str],
        routes: Mapping[str, str],
        signals: list[str] | None,
    ) -> dict[vol.Marker, Any]:
        """Return the final settings form for the staged route."""
        assert self._manual_data is not None
        data = self._manual_data
        defaults = {
            CONF_MOTOR_COUNT: self._new_bed_motor_count(bed_type),
            # Positions are read unless the user turns them off.
            CONF_READ_POSITIONS: True,
            CONF_MOTOR_PULSE_COUNT: get_motor_pulse_defaults(bed_type, variant, signals)[0],
        }

        def fields(*keys: str) -> dict[vol.Marker, Any]:
            return _settings_fields(
                self.hass, data, bed_type, variant, [k for k in keys if k not in hidden], defaults
            )

        schema = fields(CONF_NAME, CONF_MOTOR_COUNT, CONF_HAS_MASSAGE)
        if any(bed_type_has_position_feedback(bed_type, route) for route in (variant, *routes)):
            schema.update(fields(CONF_READ_POSITIONS))
        if (questions := _final_settings_questions(bed_type, variant)) is not None:
            schema.update(
                _profile_question_schema(
                    questions, data, FlowContext(self.hass), advanced_section=False
                )
            )
        schema.update(fields(CONF_PREFERRED_ADAPTER, CONF_CONNECTION_MODE))
        if len(routes) >= 2 and (advanced := _route_section(bed_type, variant)) is not None:
            schema[vol.Optional("advanced")] = advanced
        if timing := fields(*_PULSE_FIELDS):
            schema[vol.Optional("timing")] = section(vol.Schema(timing), {"collapsed": True})
        return schema

    def _detected_richmat_remote(self) -> str | None:
        """Return the Richmat remote code the advertisement or the name shows."""
        if self._discovery_info is None:
            return None
        return detect_bed_type_detailed(
            self._discovery_info
        ).detected_remote or detect_richmat_remote_from_name(self._discovery_info.name)

    def _new_bed_motor_count(self, bed_type: str) -> int:
        """Return a new bed's default motor count, from its remote where it shows one."""
        if bed_type == BED_TYPE_RICHMAT and (remote := self._detected_richmat_remote()):
            from .beds.richmat.features import get_richmat_features

            return get_richmat_motor_count(get_richmat_features(remote))
        name = self._discovery_info.name if self._discovery_info is not None else None
        return _default_motor_count(bed_type, name)

    def _new_bed_entry(
        self,
        user_input: Mapping[str, Any],
        variant: str,
        hidden: Collection[str],
        signals: list[str] | None,
        drawn_variant: str,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        """Return the new bed's entry from its staged route and final settings, and errors.

        The form was drawn for ``drawn_variant``; a timing value left as drawn
        follows a route chosen in its Advanced section instead.
        """
        assert self._manual_data is not None
        data = self._manual_data
        bed_type: str = data[CONF_BED_TYPE]
        # Generic settings exclude fields the profile owns or asks itself.
        submitted = {key: value for key, value in user_input.items() if key not in hidden}
        pulse_defaults = get_motor_pulse_defaults(bed_type, variant, signals)
        drawn = get_motor_pulse_defaults(bed_type, drawn_variant, signals)
        shown_pulse = data.get(CONF_MOTOR_PULSE_COUNT, drawn[0])
        # Left as drawn: the staged value, or the chosen route's own default.
        answered = submitted.get(CONF_MOTOR_PULSE_COUNT) not in (None, "") and str(
            submitted[CONF_MOTOR_PULSE_COUNT]
        ) not in (str(shown_pulse), f"{shown_pulse}.0")
        same_route = variant == drawn_variant
        parsed, errors = _parse_settings(
            {
                **({CONF_MOTOR_PULSE_COUNT: shown_pulse} if same_route else {}),
                **(
                    {CONF_MOTOR_PULSE_COUNT: submitted[CONF_MOTOR_PULSE_COUNT]}
                    if answered
                    else {}
                ),
                **(
                    {CONF_IDLE_DISCONNECT_SECONDS: submitted[CONF_IDLE_DISCONNECT_SECONDS]}
                    if CONF_IDLE_DISCONNECT_SECONDS in submitted
                    else {}
                ),
            },
            bed_type,
            pulse_defaults,
        )
        pulse = {
            CONF_MOTOR_PULSE_COUNT: parsed.get(CONF_MOTOR_PULSE_COUNT, pulse_defaults[0]),
            CONF_MOTOR_PULSE_DELAY_MS: (
                data.get(CONF_MOTOR_PULSE_DELAY_MS, pulse_defaults[1])
                if same_route
                else pulse_defaults[1]
            ),
        }
        # A count the form did not show is the route's to set; the app or its
        # name may still settle it at runtime, as for an Octo RTV.
        shown_count = (
            self._new_bed_motor_count(bed_type) if CONF_MOTOR_COUNT not in hidden else DEFAULT_MOTOR_COUNT
        )
        motor_count = _normalize_fixed_motor_count(
            bed_type,
            variant,
            int(submitted.get(CONF_MOTOR_COUNT, data.get(CONF_MOTOR_COUNT, shown_count))),
        )
        if not _is_valid_motor_count(bed_type, variant, motor_count):
            errors[CONF_MOTOR_COUNT] = "invalid_motor_count_for_bed_type"
        if not is_valid_variant_for_bed_type(bed_type, variant):
            errors[CONF_PROTOCOL_VARIANT] = "invalid_variant_for_bed_type"
        info = self._discovery_info
        manufacturer_data = info.manufacturer_data if info is not None else None
        if variant_error := self._remacro_variant_error(
            bed_type, variant, data[CONF_ADDRESS], manufacturer_data
        ):
            errors[CONF_PROTOCOL_VARIANT] = variant_error
        entry: dict[str, Any] = {
            **data,
            CONF_NAME: submitted.get(CONF_NAME) or data.get(CONF_NAME, "Adjustable Bed"),
            CONF_MOTOR_COUNT: motor_count,
            CONF_HAS_MASSAGE: submitted.get(
                CONF_HAS_MASSAGE, data.get(CONF_HAS_MASSAGE, DEFAULT_HAS_MASSAGE)
            ),
            CONF_PREFERRED_ADAPTER: submitted.get(
                CONF_PREFERRED_ADAPTER, data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO)
            ),
            **pulse,
            # The user saw these, so a protocol migration must not treat them as
            # generated defaults, unless a route the app chose set them. Timing
            # the user changed is theirs.
            CONF_MOTOR_PULSE_USER_SET: answered or data.get(CONF_MOTOR_PULSE_USER_SET, True),
        }
        if not connection_mode_is_fixed(bed_type, variant):
            entry[CONF_CONNECTION_MODE] = submitted.get(
                CONF_CONNECTION_MODE,
                data.get(CONF_CONNECTION_MODE, default_connection_mode(bed_type, variant)),
            )
            entry[CONF_IDLE_DISCONNECT_SECONDS] = parsed.get(
                CONF_IDLE_DISCONNECT_SECONDS,
                data.get(CONF_IDLE_DISCONNECT_SECONDS, DEFAULT_IDLE_DISCONNECT_SECONDS),
            )
        if CONF_PROTOCOL_VARIANT in data or variant != data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO):
            entry[CONF_PROTOCOL_VARIANT] = variant
        if (questions := _final_settings_questions(bed_type, variant)) is not None:
            context = FlowContext(self.hass)
            entry = questions.staged(entry, _profile_answers(questions, user_input, entry, context))
            errors.update(questions.errors(entry, context))
            if not errors:
                entry.update(questions.settled(entry))
        elif (profile := setup_profile_for(entry)) is not None and not profile.questions:
            # A fixed app still owns its defaults when it has no questions to ask.
            if profile.check is not None:
                errors.update(profile.check(FlowContext(self.hass), entry))
            entry.update(profile.settled(entry))
        read = submitted.get(CONF_READ_POSITIONS)
        store_read_positions(
            entry,
            bool(read)
            if isinstance(read, bool) and bed_type_has_position_feedback(bed_type, variant)
            else None,
        )
        entry = self._maybe_add_advertisement_metadata(entry, manufacturer_data=manufacturer_data)
        _LOGGER.info(
            "New bed: address=%s, type=%s, variant=%s, motors=%s, adapter=%s",
            entry[CONF_ADDRESS],
            bed_type,
            entry.get(CONF_PROTOCOL_VARIANT),
            motor_count,
            entry[CONF_PREFERRED_ADAPTER],
        )
        return entry, errors

    async def _ergoguest_receiver_note(self) -> str:
        return await self._get_config_translation(
            "step.finish_settings.data_description.ergoguest_receiver",
            "Continue only if you already know this receiver works with ErgoGuest and you have permission to control it.",
        )

    async def _auping_note(self) -> str:
        return await self._get_config_translation(
            "step.finish_settings.data_description.auping_smart_base",
            "Choose this only for Auping's **Smart Base** remote. The Regular and Royal remotes use Wi-Fi and do not work here. If the bed does not connect, press the connect button on the back of the remote for one second and try again.",
        )

    async def _moteck_bed_control_note(self) -> str:
        return await self._get_config_translation(
            "step.finish_settings.data_description.moteck_bed_control_pairing",
            "Before you continue, hold **Settings** and **Flashlight** on the remote together for 3 seconds to put the bed in pairing mode.",
        )

    async def _richmat_pairing_note(self) -> str:
        return await self._get_config_translation(
            "step.finish_settings.data_description.richmat_hardware_pairing",
            "Pair this bed's remote, control box and Bluetooth module with each other first.",
        )

    async def _new_bed_settings_notes(
        self, user_input: Mapping[str, Any] | None
    ) -> dict[str, str]:
        """Return the final settings form's notes: the route, its transport and checks."""
        assert self._manual_data is not None
        data = self._manual_data
        bed_type: str = data[CONF_BED_TYPE]
        variant = data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO)
        address: str = data[CONF_ADDRESS]
        info = self._discovery_info
        notes = {
            "name": data.get(CONF_NAME, "Adjustable Bed"),
            "address": address,
            "profile": APP_VARIANT_CHOICES.get((bed_type, variant)) or bed_type_label(bed_type),
            "transport": await self._async_transport_note(
                address,
                (user_input or {}).get(
                    CONF_PREFERRED_ADAPTER, data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO)
                ),
                bed_type,
                variant,
            ),
            "setup_note": "",
            "report_note": "",
        }
        octo_split_note = self._get_octo_split_setup_note(
            address=address, name=info.name if info is not None else None, bed_type=bed_type
        )
        if octo_split_note is not None:
            notes["setup_note"] = f"\n\n{octo_split_note}"
        if bed_type == BED_TYPE_ERGOGUEST:
            notes["setup_note"] = "\n\n" + await self._ergoguest_receiver_note()
        if bed_type == BED_TYPE_AUPING:
            notes["setup_note"] = "\n\n" + await self._auping_note()
        if bed_type == BED_TYPE_MOTECK_BED_CONTROL:
            notes["setup_note"] = "\n\n" + await self._moteck_bed_control_note()
        if needs_hardware_pairing(data):
            notes["setup_note"] = "\n\n" + await self._richmat_pairing_note()
        if info is not None and self._new_bed_origin == "discovered":
            # A one-click "this isn't my bed" report. The issue is public, so
            # build_misidentified_issue_url keeps only the address prefix.
            detection = detect_bed_type_detailed(info)
            try:
                integration = await async_get_integration(self.hass, DOMAIN)
                version = str(integration.version) if integration.version else None
            except IntegrationNotFound:
                version = None
            url = build_misidentified_issue_url(
                capture_device_info(info, bed_type=bed_type),
                detection.bed_type,
                detection.confidence,
                detection.signals,
                integration_version=version,
                ha_version=HA_VERSION,
            )
            report = await self._get_config_translation(
                "step.finish_settings.data_description.report_misidentified",
                "Wrong device, or not a bed? [Report a misidentified device]({url})",
            )
            notes["report_note"] = "\n\n" + report.format(url=url)
        return notes

    _homelink_request: homelink.Request | None = None
    _homelink_register = False

    @callback
    def async_remove(self) -> None:
        super().async_remove()
        if self._homelink_request is not None:
            homelink.release(self.hass, self.flow_id)

    async def async_step_homelink(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._manual_data is not None
        mac = self._manual_data[CONF_ADDRESS]
        if not (sources := homelink.adapters(self.hass)):
            return self.async_abort(reason="homelink_adapter")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                request = await homelink.reserve(self.hass, self.flow_id, mac, user_input)
            except ValueError:
                errors["base"] = "homelink_invalid"
            else:
                self._homelink_request = request
                if request.did is not None:
                    return await self.async_step_homelink_register()
                self.async_begin_operation(address=mac, action=SetupAction.READING_CAPABILITIES)
                return await self.async_step_homelink_progress()
        return self.async_show_form(
            step_id="homelink",
            data_schema=homelink.setup_schema(sources),
            description_placeholders={"address": mac},
            errors=errors,
        )

    async def async_step_homelink_register(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        assert self._homelink_request is not None
        target = self._homelink_request.target
        if user_input is not None:
            if user_input["register"] is not True:
                return self.async_abort(reason="homelink_cancelled")
            self._homelink_register = True
            self.async_begin_operation(address=target.mac, action=SetupAction.LOCATING)
            return await self.async_step_homelink_progress()
        return self.async_show_form(
            step_id="homelink_register",
            data_schema=vol.Schema({vol.Required("register", default=False): bool}),
            description_placeholders={"address": target.mac, "number": str(target.address)},
        )

    async def async_step_homelink_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        request = self._homelink_request
        assert request is not None
        return await self.async_run_operation_step(
            step_id="homelink_progress",
            worker=lambda: homelink.verify(self.hass, request, register=self._homelink_register),
            next_step_id="homelink_result",
        )

    async def async_step_homelink_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        result = self.operation.result
        if result is None or not result.succeeded:
            return self.async_abort(reason="homelink_failed")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="HomeLink bed", data=with_profile_ids(result.payload))

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Handle the user step to pick discovered device or manual entry."""
        await async_setup_component(self.hass, DOMAIN, {})
        _LOGGER.debug("async_step_user called with input: %s", user_input)

        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            if address == "scan":
                self._scan_error = None
                self.async_begin_operation(action=SetupAction.LOCATING)
                return await self.async_step_scan()
            if address.startswith(CONFIGURED_RETRY_PREFIX):
                return self._async_abort_retrying_entry(
                    address.removeprefix(CONFIGURED_RETRY_PREFIX)
                )
            if address == "manual":
                _LOGGER.debug("User chose to pick any Bluetooth device")
                # The device comes first here; the app question follows it.
                self._selected_bed_type = None
                self._selected_protocol_variant = None
                return await self.async_step_manual()
            if address == "select_by_app":
                _LOGGER.debug("User chose to set up by app or remote")
                self._selected_bed_type = None
                self._selected_protocol_variant = None
                self._app_after_device = None
                return await self.async_step_select_app()
            if address == "diagnostic":
                _LOGGER.debug("User selected diagnostic mode")
                return await self.async_step_diagnostic()
            if address == "pair_beds":
                _LOGGER.debug("User selected combine two beds")
                return await self.async_step_pair_beds()
            if address == "discovery":
                return await self.async_step_discovery_settings()

            _LOGGER.info("User selected device: %s", address)
            # Normalize address to uppercase to match Bluetooth discovery
            await self.async_set_unique_id(address.upper())
            self._abort_if_unique_id_configured()
            if self._is_absorbed_pair_member(address):
                return self.async_abort(reason="already_configured")

            self._select_discovery(self._discovered_devices[address])
            return await self.async_step_bluetooth_confirm()

        # Discover devices
        _LOGGER.debug("Scanning for BLE devices...")
        self._air_strong.clear()
        self._discovered_devices.clear()  # Clear stale devices from previous scans

        # Log Bluetooth scanner status
        try:
            from homeassistant.components.bluetooth import async_scanner_count

            scanner_count = async_scanner_count(self.hass, connectable=True)
            _LOGGER.debug(
                "Bluetooth scanners available (connectable): %d",
                scanner_count,
            )
        except Exception as err:
            _LOGGER.debug("Could not get scanner count: %s", err)

        # Include non-connectable records as a fallback because some Bluetooth
        # proxies have been observed to misclassify connectable beds.
        all_discovered = get_discovered_service_info(
            self.hass,
            include_non_connectable=True,
        )
        _LOGGER.debug(
            "Total BLE devices visible: %d",
            len(all_discovered),
        )

        # Convert to upper-case for case-insensitive comparison
        configured_entries = self._configured_entries_by_address()
        self._retrying_devices.clear()
        for discovery_info in all_discovered:
            normalized_address = discovery_info.address.upper()
            configured_entry = configured_entries.get(normalized_address)
            if configured_entry is not None:
                if configured_entry.state == ConfigEntryState.SETUP_RETRY:
                    self._retrying_devices[normalized_address] = (configured_entry, discovery_info)
                else:
                    _LOGGER.debug(
                        "Skipping already configured device: %s",
                        discovery_info.address,
                    )
                continue
            if normalized_address in self._retrying_devices:
                _LOGGER.debug(
                    "Skipping duplicate retrying device snapshot: %s",
                    discovery_info.address,
                )
                continue
            bed_type = detect_bed_type(discovery_info)
            if bed_type is not None:
                _LOGGER.info(
                    "Found %s bed: %s (name: %s, RSSI: %s)",
                    bed_type,
                    discovery_info.address,
                    discovery_info.name,
                    discovery_info.rssi,
                )
                self._discovered_devices[discovery_info.address] = discovery_info

        _LOGGER.info(
            "BLE scan complete: found %d supported bed(s)",
            len(self._discovered_devices),
        )

        # Sort discovered beds: named devices first (alphabetically), then MAC-only/unnamed
        sorted_beds = sorted(
            self._discovered_devices.items(),
            key=lambda x: (is_mac_like_name(x[1].name), (x[1].name or "").lower()),
        )
        sorted_retrying_devices = sorted(
            self._retrying_devices.items(),
            key=lambda item: (
                is_mac_like_name(self._retrying_display_name(item[1][0], item[1][1])),
                self._retrying_display_name(item[1][0], item[1][1]).lower(),
            ),
        )

        retrying_suffix = await self._get_retrying_option_suffix()

        # Discovered beds come first, named with their family; the fixed choices
        # are translated through the selector's translation key.
        options = [
            SelectOptionDict(
                value=address,
                label=f"{info.name or 'Unknown'} ({address}) · {_family_name(info)}",
            )
            for address, info in sorted_beds
        ]
        options += [
            SelectOptionDict(
                value=f"{CONFIGURED_RETRY_PREFIX}{address}",
                label=self._format_retrying_option_label(
                    address, entry, info, suffix=retrying_suffix
                ),
            )
            for address, (entry, info) in sorted_retrying_devices
        ]
        options += [
            SelectOptionDict(value=key, label=key)
            for key in ("select_by_app", "scan", "manual", "diagnostic")
        ]
        if len(self._pairable_single_entries()) >= 2:
            options.append(SelectOptionDict(value="pair_beds", label="pair_beds"))
        options.append(SelectOptionDict(value="discovery", label="discovery"))

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            translation_key="setup_start",
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            errors={"base": self._scan_error} if self._scan_error else {},
        )

    async def async_step_select_app(
        self, user_input: dict[str, Any] | None = None, *, errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Ask which app or remote controls the bed, from the bed-type list itself.

        A row picked here is the bed-type row the later form shows, so an app's
        row answers its family question and a family row still asks it.
        """
        not_listed = await self._get_config_translation(
            "step.select_app.data.not_listed", "My app isn't listed, or I don't know"
        )
        # A device picked first suggests its confidently detected route, and its
        # family row keeps that route, as the generic form's list does.
        detected = self._detected_route()
        rows = _bed_type_selector(detected).rows()
        picker = _SearchableSelect(
            [
                *(SelectOptionDict(value=choice, label=label) for label, choice in rows.items()),
                SelectOptionDict(value=_APP_NOT_LISTED, label=not_listed),
            ]
        )
        if user_input is not None:
            choice = picker(user_input[CONF_BED_TYPE])
            if choice == _APP_NOT_LISTED:
                return await self.async_step_select_family()
            bed_type, variant = resolve_bed_type_choice(choice)
            self._selected_bed_type = bed_type
            self._selected_protocol_variant = self._variant_for_app_choice(bed_type, variant)
            return await self._async_after_app_choice()
        picked = self._discovery_info if self._app_after_device == "device" else None
        suggested = suggested_app(picked) if picked is not None else None
        default_choice = (
            bed_type_choice(detected, self._detected_variant(detected))
            if detected in (BED_TYPE_ADAPTIQ, BED_TYPE_ERGOBQ) else detected
        )
        marker = (
            vol.Required(CONF_BED_TYPE, default=picker.shown(default_choice))
            if detected is not None
            else vol.Required(
                CONF_BED_TYPE,
                description={"suggested_value": picker.shown(suggested)} if suggested else None,
            )
        )
        return self.async_show_form(
            step_id="select_app",
            data_schema=vol.Schema({marker: picker}),
            errors=errors,
        )

    async def _async_after_app_choice(self) -> ConfigFlowResult:
        """Continue with the device, or with the device already picked first."""
        step, self._app_after_device = self._app_after_device, None
        if step == "device":
            assert self._selected_bed_type is not None
            return await self._async_start_new_bed(
                self._selected_bed_type, self._selected_protocol_variant
            )
        if step == "manual_entry":
            return await self.async_step_manual_entry()
        return await self.async_step_manual()

    async def async_step_discovery_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Turn automatic discovery of new beds on or off for the whole integration.

        Home Assistant has no per-integration switch for this, and it belongs to
        no single bed, so it lives where beds are added.
        """
        if user_input is not None:
            await async_set_discovery_disabled(self.hass, not user_input["discover_new_beds"])
            return self.async_abort(reason="discovery_saved")
        return self.async_show_form(
            step_id="discovery_settings",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        "discover_new_beds",
                        default=not await async_is_discovery_disabled(self.hass),
                    ): bool
                }
            ),
        )

    async def async_step_scan(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Run an explicit discovery sweep behind the existing progress view."""

        async def scan() -> OperationResult:
            try:
                await bluetooth.async_request_active_scan(self.hass)
            except Exception:
                _LOGGER.debug("Active Bluetooth scan unavailable", exc_info=True)
                self._scan_error = "scan_failed"
                return OperationResult(outcome=OperationOutcome.CONNECTION_FAILED)
            return OperationResult(outcome=OperationOutcome.SUCCESS)

        return await self.async_run_operation_step(
            step_id="scan",
            worker=scan,
            next_step_id="scan_result",
        )

    async def async_step_scan_result(
        self,
        user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Refresh selection without replaying the input that started the scan."""
        return await self.async_step_user()

    def _pairable_single_entries(self) -> list[ConfigEntry]:
        """Configured single-bed entries that could be combined into a pair.

        Excludes any standalone entry whose MAC is already a member of an
        existing pair (a stale/imported duplicate) — combining it again would
        create a second pair sharing the same child {address}_{key} unique IDs.
        """
        # Only fully-loaded beds are returned: a bed still in SETUP_RETRY or
        # failed initial setup has not registered its entities yet, so later
        # compatibility checks cannot safely inspect its capabilities.
        return active_pairing_candidates(self.hass)

    async def async_step_pair_beds(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Combine two existing single-bed entries into one paired (Dual Bed) device.

        Conversion is ADDITIVE: one paired entry is created and the two originals
        are absorbed. Per-side entities keep their {address}_{key} unique_ids and
        their device keeps its (DOMAIN, MAC) identifier, so the pair's setup
        re-homes each original's registry rows in place (history/customizations
        preserved) and only then removes the original entry. The originals stay
        loaded and controllable until that handoff, so a failed pair setup never
        leaves the user without a bed.
        """
        entries = self._pairable_single_entries()
        if len(entries) < 2:
            return self.async_abort(reason="not_enough_beds")

        by_id = {entry.entry_id: entry for entry in entries}
        errors: dict[str, str] = {}

        if user_input is not None:
            selected_ids = selected_pair_ids(user_input)
            left = by_id.get(selected_ids[0]) if selected_ids is not None else None
            right = by_id.get(selected_ids[1]) if selected_ids is not None else None
            left_layout = await self._pair_layout_snapshot(left) if left is not None else None
            right_layout = await self._pair_layout_snapshot(right) if right is not None else None
            left_6_2 = left is not None and is_bed_control_6_2(left.data)
            right_6_2 = right is not None and is_bed_control_6_2(right.data)
            if left is None or right is None:
                errors["base"] = "pair_bed_missing"
            elif left.entry_id == right.entry_id:
                errors[CONF_PAIR_SELECTION] = "same_device"
            elif (left.data.get(CONF_ADDRESS) or "").upper() == (
                right.data.get(CONF_ADDRESS) or ""
            ).upper():
                # Two distinct entries for the same MAC would build children with
                # identical addresses and so collide on {address}_{key} unique IDs.
                errors[CONF_PAIR_SELECTION] = "same_address"
            elif self._offline_safe_bed_type(left) != self._offline_safe_bed_type(right):
                errors["base"] = "mismatched_bed_types"
            elif left_6_2 != right_6_2:
                errors["base"] = "linak_bed_control_pair"
            elif self._offline_safe_bed_type(
                left
            ) == BED_TYPE_VMATBASIC and not vmatbasic_pair_supported(left.data, right.data):
                errors["base"] = "vmatbasic_link_profile"
            elif self._offline_safe_bed_type(left) in {BED_TYPE_OCTO, BED_TYPE_COSYWORLD} and (
                self._is_octo_one_motor_lift(left) or self._is_octo_one_motor_lift(right)
            ):
                # One-motor Standard OCTO entries are standalone TV/bed lifts,
                # not bed sides. Reject even two matching lifts so the generic
                # layout-equality gate cannot turn them into a paired bed.
                errors["base"] = "octo_tv_lift_pairing_unsupported"
            elif self._offline_safe_bed_type(left) in {BED_TYPE_OCTO, BED_TYPE_COSYWORLD} and (
                (not self._is_octo_star2(left) and self._octo_capability_snapshot(left) is None)
                or (
                    not self._is_octo_star2(right) and self._octo_capability_snapshot(right) is None
                )
            ):
                # An OFFLINE Standard Octo side mints its light/RGBW/memory/synchro
                # entities from a capability snapshot captured here from the live bed
                # — so each STANDARD Octo bed must be connected at pairing for its
                # snapshot to exist. Star2 has fixed caps and needs no snapshot.
                errors["base"] = "octo_pairing_needs_connection"
            elif self._offline_safe_bed_type(left) == BED_TYPE_AEROFLEX and not aeroflex_pair_supported(
                left.data, right.data,
            ):
                errors["base"] = "aeroflex_pair"
            elif not left_6_2 and (left_layout is None or right_layout is None):
                errors["base"] = "pairing_needs_capabilities"
            elif self._offline_safe_bed_type(left) == BED_TYPE_TRUEMOTION and not truemotion_pair_supported(
                left.data, right.data,
            ):
                errors["base"] = "truemotion_pair"
            elif uses_suta_panels(left.data, right.data) and not suta_pair_supported(left.data, right.data):
                errors["base"] = "suta_pair"
            elif not left_6_2 and left_layout is not None and right_layout is not None and not (
                pair_layouts_match(self._offline_safe_bed_type(left), left_layout, right_layout)
                or suta_pair_supported(left.data, right.data)
            ):
                errors["base"] = "mismatched_motor_layouts"
            else:
                name = user_input.get(CONF_NAME) or f"{left.title} + {right.title}"
                # Merge each side's options (e.g. customized angle limits, which the
                # coordinator reads before data) into its descriptor so they aren't
                # lost when the original is absorbed. Each side's (entry_id,
                # unique_id) is recorded as provenance so the pair's setup can find
                # and re-home the original entry's registry rows in place.
                pair_data = build_pair_entry_data(
                    self._resolved_pair_side_data(left),
                    self._resolved_pair_side_data(right),
                    name=name,
                    left_octo_snapshot=self._octo_capability_snapshot(left),
                    right_octo_snapshot=self._octo_capability_snapshot(right),
                    left_layout_snapshot=left_layout,
                    right_layout_snapshot=right_layout,
                    left_origin=(left.entry_id, left.unique_id),
                    right_origin=(right.entry_id, right.unique_id),
                    left_origin_title=left.title,
                    right_origin_title=right.title,
                    left_origin_source=left.source,
                    right_origin_source=right.source,
                    left_origin_data=left.data,
                    right_origin_data=right.data,
                    left_origin_options=left.options,
                    right_origin_options=right.options,
                )
                await self.async_set_unique_id(pair_data[CONF_PAIR_ID])
                self._abort_if_unique_id_configured()
                if {left.entry_id, right.entry_id} & claimed_support_entries(self.hass):
                    return self.async_abort(reason="linak_support_in_use")
                # Do NOT remove the originals here. They stay loaded (so the user
                # keeps two working beds) until the pair entry's setup re-homes
                # their entity/device registry rows onto the pair and removes them
                # — a history-preserving handoff. Removing them now (the old path)
                # tore down their registry rows and let the paired platforms
                # recreate fresh ones, resetting per-side history/customizations.
                # The pair's unique_id (pair_<hash>) never collides with the
                # originals' MAC unique_ids, so create can proceed while they live.
                # See _async_rehome_absorbed_singles in __init__.py.
                _LOGGER.info(
                    "Combining %s + %s into paired bed %s (originals re-homed at setup)",
                    left.title,
                    right.title,
                    name,
                )
                return self.async_create_entry(title=name, data=pair_data)

        return self.async_show_form(
            step_id="pair_beds",
            data_schema=build_pair_selection_schema(entries),
            errors=errors,
        )

    async def async_step_select_family(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which brand is on the bed, when the app is not listed or not known.

        Each row is a bed-type list row: a family row names its apps and asks
        the family's question, and a brand without one names its own app or bed.
        """
        not_sure = await self._get_config_translation(
            "step.select_family.data.not_sure",
            "Not sure, or not listed",
        )
        # A device picked first keeps its confidently detected route.
        detected = self._detected_route()
        other_receivers = await self._get_config_translation(
            "step.select_family.data.okin_receivers", "Okin (other beds and remotes)"
        )
        picker = _SearchableSelect(
            [
                *(
                    SelectOptionDict(value=choice, label=label)
                    for choice, label in _family_rows(detected, other_receivers)
                ),
                SelectOptionDict(value=_FAMILY_NOT_SURE, label=not_sure),
            ],
            # A protocol route submitted by its ID still selects it.
            accepted=PROTOCOL_ROUTES,
        )
        if user_input is not None:
            choice = picker(user_input[CONF_BED_TYPE])
            if choice == _FAMILY_NOT_SURE:
                return await self.async_step_not_sure()
            if choice == _OKIN_RECEIVERS:
                return await self.async_step_okin_receiver()
            bed_type, variant = resolve_bed_type_choice(choice)
            self._selected_bed_type = bed_type
            self._selected_protocol_variant = self._variant_for_app_choice(bed_type, variant)
            return await self._async_after_app_choice()
        return self.async_show_form(
            step_id="select_family",
            data_schema=vol.Schema({vol.Required(CONF_BED_TYPE): picker}),
        )

    def _variant_for_app_choice(self, bed_type: str, variant: str | None) -> str | None:
        if bed_type in (BED_TYPE_ADAPTIQ, BED_TYPE_ERGOBQ):
            # The plain rows also name a specific model, independent of the detected one.
            return variant
        return variant or self._detected_variant(bed_type)

    def _detected_route(self) -> str | None:
        """Return a device picked first's confidently detected route, if any."""
        if self._app_after_device != "device" or self._discovery_info is None:
            return None
        return _confident_auto_detect(detect_bed_type_detailed(self._discovery_info))

    def _detected_variant(self, bed_type: str) -> str | None:
        """Return the variant of ``bed_type`` a picked device's advertisement names.

        It goes only with the detected route, such as an Ergomotion remote's.
        """
        if bed_type != self._detected_route():
            return None
        assert self._discovery_info is not None
        return detect_bed_type_detailed(self._discovery_info).variant

    async def async_step_not_sure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the detected controls before diagnostics, when the device was detected."""
        detected = self._detected_route()
        if detected is None:
            self._app_after_device = None
            return await self.async_step_diagnostic()
        choice = bed_type_choice(detected, self._detected_variant(detected))
        return self.async_show_menu(
            step_id="not_sure",
            menu_options=["not_sure_detected", "diagnostic"],
            description_placeholders={
                "detected": str(_bed_type_selector(choice).shown(choice))
            },
        )

    async def async_step_not_sure_detected(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set the device up with the controls detection chose for it."""
        detected = self._detected_route()
        if detected is None:
            return await self.async_step_diagnostic()
        self._selected_bed_type = detected
        self._selected_protocol_variant = self._detected_variant(detected)
        return await self._async_after_app_choice()

    async def async_step_okin_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which Okin receiver it is, by the beds and remotes it came with."""
        if user_input is not None:
            if user_input["choice"] == _FAMILY_NOT_SURE:
                return await self.async_step_not_sure()
            self._selected_bed_type, self._selected_protocol_variant = OKIN_RECEIVER_ROUTES[
                user_input["choice"]
            ]
            return await self._async_after_app_choice()
        return self.async_show_form(
            step_id="okin_receiver",
            data_schema=vol.Schema(
                {
                    vol.Required("choice"): SelectSelector(
                        SelectSelectorConfig(
                            options=[*OKIN_RECEIVER_ROUTES, _FAMILY_NOT_SURE],
                            translation_key="okin_receiver_choice",
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
        )

    async def async_step_manual(
        self,
        user_input: dict[str, Any] | None = None,
        *,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Handle manual bed selection - show all BLE devices.

        Lists ALL visible BLE devices (not just recognized beds) so users can
        select from available devices or enter an address manually.
        """
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            if address.startswith(CONFIGURED_RETRY_PREFIX):
                return self._async_abort_retrying_entry(
                    address.removeprefix(CONFIGURED_RETRY_PREFIX)
                )
            if address == "manual_entry":
                _LOGGER.debug("User selected manual address entry")
                if self._selected_bed_type is None:
                    self._app_after_device = "manual_entry"
                    return await self.async_step_select_app()
                return await self.async_step_manual_entry(errors=errors)

            _LOGGER.info("User selected device for manual setup: %s", address)
            # Normalize address to uppercase to match Bluetooth discovery
            await self.async_set_unique_id(address.upper())
            self._abort_if_unique_id_configured()
            if self._is_absorbed_pair_member(address):
                return self.async_abort(reason="already_configured")

            self._select_discovery(self._all_ble_devices[address])
            self._new_bed_origin = "picked"
            if self._selected_bed_type is None:
                # Pick any Bluetooth device: the app question follows the device.
                self._app_after_device = "device"
                return await self.async_step_select_app()
            return await self._async_start_new_bed(
                self._selected_bed_type, self._selected_protocol_variant
            )

        # Get ALL BLE devices (not just beds)
        _LOGGER.debug("Scanning for ALL BLE devices for manual selection...")

        all_discovered = get_discovered_service_info(
            self.hass,
            include_non_connectable=True,
        )
        _LOGGER.debug(
            "Total BLE devices visible for manual selection: %d",
            len(all_discovered),
        )

        configured_entries = self._configured_entries_by_address()
        self._all_ble_devices = {}
        self._air_strong.clear()
        self._retrying_devices.clear()
        for discovery_info in all_discovered:
            normalized_address = discovery_info.address.upper()
            configured_entry = configured_entries.get(normalized_address)
            if configured_entry is not None:
                if configured_entry.state == ConfigEntryState.SETUP_RETRY:
                    self._retrying_devices[normalized_address] = (configured_entry, discovery_info)
                continue

            self._all_ble_devices[discovery_info.address] = discovery_info

        _LOGGER.info(
            "Manual selection: found %d unconfigured BLE devices",
            len(self._all_ble_devices),
        )

        if not self._all_ble_devices and not self._retrying_devices:
            _LOGGER.info("No BLE devices found in either scanner view, showing manual entry form")
            if self._selected_bed_type is None:
                # Nothing to pick, so the address is typed after the app question.
                self._app_after_device = "manual_entry"
                return await self.async_step_select_app()
            return await self.async_step_manual_entry(errors=errors)

        # Sort devices: named devices first (alphabetically), then MAC-only/unnamed
        sorted_devices = sorted(
            self._all_ble_devices.items(),
            key=lambda x: (is_mac_like_name(x[1].name), (x[1].name or "").lower()),
        )
        sorted_retrying_devices = sorted(
            self._retrying_devices.items(),
            key=lambda item: (
                is_mac_like_name(self._retrying_display_name(item[1][0], item[1][1])),
                self._retrying_display_name(item[1][0], item[1][1]).lower(),
            ),
        )
        retrying_suffix = await self._get_retrying_option_suffix()
        devices = await self._async_device_rows("manual", sorted_devices)
        for address, (entry, info) in sorted_retrying_devices:
            devices.append(
                SelectOptionDict(
                    value=f"{CONFIGURED_RETRY_PREFIX}{address}",
                    label=self._format_retrying_option_label(
                        address,
                        entry,
                        info,
                        suffix=retrying_suffix,
                    ),
                )
            )
        devices.append(
            SelectOptionDict(
                value="manual_entry",
                label=await self._get_config_translation(
                    "step.manual.data.manual_entry", "Enter the address yourself"
                ),
            )
        )

        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): _SearchableSelect(devices)}),
            errors=errors,
        )

    async def _async_device_rows(
        self, step_id: str, devices: Iterable[tuple[str, BluetoothServiceInfoBleak]]
    ) -> list[SelectOptionDict]:
        """Return a device list's rows: detected beds first, named with their family."""
        unknown = await self._get_config_translation(f"step.{step_id}.data.unknown_name", "Unnamed")
        not_connectable = await self._get_config_translation(
            f"step.{step_id}.data.not_connectable", "cannot connect"
        )
        rows: list[tuple[bool, SelectOptionDict]] = []
        for address, info in devices:
            label = f"{info.name or unknown} ({address})"
            if (bed_type := detect_bed_type(info)) is not None:
                label += f" · {_family_name(info, bed_type)}"
            if step_id == "diagnostic":
                for hint in scan_hints(info).values():
                    label += f" · {hint['app_candidate']}?"
            if getattr(info, "connectable", True) is False:
                label += f" ({not_connectable})"
            rows.append((bed_type is None, SelectOptionDict(value=address, label=label)))
        # Stable: each group keeps the order it was given in.
        return [row for _later, row in sorted(rows, key=lambda row: row[0])]

    async def async_step_manual_entry(
        self,
        user_input: dict[str, Any] | None = None,
        *,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Ask the address of a bed that is not in range, once its app is chosen."""
        if self._selected_bed_type is None:
            self._app_after_device = "manual_entry"
            return await self.async_step_select_app()
        errors = dict(errors or {})
        if user_input is not None:
            address = user_input[CONF_ADDRESS].strip().upper().replace("-", ":")
            if not is_valid_mac_address(address):
                errors["base"] = "invalid_mac_address"
            else:
                retrying_entry = self._configured_entries_by_address().get(address)
                if (
                    retrying_entry is not None
                    and retrying_entry.state == ConfigEntryState.SETUP_RETRY
                ):
                    self._retrying_devices[address] = (retrying_entry, None)
                    return self._async_abort_retrying_entry(address)
                await self.async_set_unique_id(address)
                self._abort_if_unique_id_configured()
                if self._is_absorbed_pair_member(address):
                    return self.async_abort(reason="already_configured")
                self._set_device_title_placeholders(None, address)
                self._discovery_info = None
                self._typed_address = address
                self._new_bed_origin = "typed"
                return await self._async_start_new_bed(
                    self._selected_bed_type, self._selected_protocol_variant
                )
        return self.async_show_form(
            step_id="manual_entry",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): str}),
            errors=errors,
        )

    async def _async_pairing_step(
        self,
        step_id: str,
        user_input: dict[str, Any] | None,
        *,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Offer the pairing actions that actually apply to this bed's state.

        The old form offered "Pair Now" and "Skip (already paired)". Skip was
        ambiguous in both directions: it asserted a bond nothing had checked
        for, and it gave no way to replace one that had gone stale. The choices
        here are computed from what the host's BlueZ actually reports and from
        which transport would own the bond (issue #461).
        """
        assert self._manual_data is not None
        if (
            self._migration is not None
            and user_input is None
            and self._resolves_to_saved_setup(self._manual_data)
        ):
            # A label that resolves to the saved route never migrates anything.
            return await self._async_abort_unchanged()
        address = self._manual_data.get(CONF_ADDRESS, "")
        bed_type = self._manual_data.get(CONF_BED_TYPE)
        variant = self._manual_data.get(CONF_PROTOCOL_VARIANT)

        errors = dict(errors or {})
        inventory = await async_read_local_bonds(address)
        prediction = async_predict_path(
            self.hass, address, self._manual_data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO)
        )
        existing = inventory.sole_bond
        # A proxy keeps its own bond store that the host cannot read. A proxy
        # winning the prediction does not, however, erase a visible host route
        # whose exact bond can be checked by connecting through that source.
        chosen_over_proxy = (
            prediction.chosen is not None and prediction.chosen.transport is TransportClass.PROXY
        )
        # "Not a proxy" is not the same as "provably the host". An unknown or
        # absent path cannot show that the bond BlueZ is holding is the one this
        # bed will actually use, so it is not offered as usable.
        proven_local = (
            prediction.chosen is not None and prediction.chosen.transport is TransportClass.LOCAL
        )
        # A bond belongs to one adapter, so the only usable one is the bond the
        # chosen route itself holds. On a multi-adapter host, hci0's bond says
        # nothing about a connection going out over hci1.
        existing_selection = (
            select_local_bond(
                inventory,
                owner_source=prediction.chosen.source,
                owner_adapter=prediction.chosen.adapter,
            )
            if proven_local and prediction.chosen is not None
            else None
        )
        chosen_uses_existing = (
            existing is not None
            and not chosen_over_proxy
            and existing_selection is not None
            and existing_selection.is_exact
            and existing_selection.record == existing
        )
        matching_local_route = (
            _matching_local_bond_route(prediction, inventory, existing)
            if existing is not None
            else None
        )
        # Replacement is the destructive action, and it is only meaningful when
        # a pairing attempt follows it. A bed that grants one connection per
        # pairing window defers bonding to its first connection, so replacing
        # here would remove a bond and pair nothing.
        defers_pairing = grants_one_connection_per_pairing_window(bed_type or "", variant)
        can_replace_existing = chosen_uses_existing and not defers_pairing
        # Certifying means persisting the bond marker without connecting, so it
        # rests entirely on the predicted route, and a prediction is advisory by
        # design. It is only honest when no other route could win and turn the
        # assertion false.
        can_certify_existing = existing is not None and _every_route_holds_bond(
            prediction, inventory, existing
        )
        # Verifying does not need that guarantee: it connects and records the
        # route it actually took, so a wrong prediction shows up as a failed
        # check rather than a false marker. A bed granting one connection per
        # pairing window cannot verify at all, though - spending the window is
        # the one thing this action exists to avoid - so for it the action would
        # be exactly the assertion above, and it is offered only when certain.
        can_offer_existing = existing is not None and (
            (not defers_pairing and matching_local_route is not None) or can_certify_existing
        )

        if user_input is not None:
            action = user_input.get("action")
            # Recorded for every action, so Retry returns to the form the user
            # actually came from rather than the discovery one.
            self._pairing_origin_step = step_id
            if action == "use_existing_bond" and can_offer_existing:
                # BlueZ saying "paired" is not the same as the bed accepting an
                # authenticated write, and a stale record looks identical to a
                # good one. Prove it over the air before claiming it is usable
                # (issue #461).
                self._pairing_mode = "verify_existing"
                # Only a bed that cannot be verified falls back to asserting the
                # record, and it may do so only over a certain route.
                self._pairing_route_certain = can_certify_existing
                self._pairing_remove_record = None
                # Verify on the adapter that holds the bond, not on whichever
                # one happens to have the strongest signal. BlueZ does not
                # always publish an adapter address; the route was matched to
                # this record above, so its source names the same adapter.
                self._pairing_verify_source = (existing.adapter_address if existing else None) or (
                    matching_local_route.source if matching_local_route is not None else None
                )
                self._pairing_verify_record = existing
                return await self._async_start_pairing_operation(address, prediction)
            if action == "remove_bond_and_pair" and can_replace_existing and existing is not None:
                # Destroying a bond gets its own confirmation naming the exact
                # record, rather than happening as a side effect of picking an
                # option from a list.
                self._pairing_remove_record = existing
                return await self.async_step_pairing_replace_confirm()
            if action in ("pair_now", "retry"):
                self._pairing_mode = "new"
                self._pairing_remove_record = None
                self._pairing_verify_source = None
                self._pairing_verify_record = None
                self._pairing_route_certain = False
                return await self._async_start_pairing_operation(address, prediction)

        options = ["pair_now"]
        if can_offer_existing:
            options.append("use_existing_bond")
        if can_replace_existing:
            options.append("remove_bond_and_pair")
        default_action = "use_existing_bond" if can_offer_existing else "pair_now"

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {
                    vol.Required("action", default=default_action): SelectSelector(
                        SelectSelectorConfig(
                            options=options,
                            mode=SelectSelectorMode.LIST,
                            translation_key="pairing_action",
                        )
                    ),
                }
            ),
            errors=errors,
            description_placeholders={
                "name": self._manual_data.get(CONF_NAME, "Unknown"),
                "pairing_instructions": await self._get_pairing_instructions(bed_type, variant),
                "transport": await self._async_transport_note(
                    address,
                    self._manual_data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO),
                    bed_type,
                    variant,
                ),
                "bond_state": await self._async_bond_state_note(
                    inventory,
                    chosen_over_proxy and matching_local_route is None,
                    matching_local_route is not None,
                    route_uncertain=(matching_local_route is not None and not can_offer_existing),
                ),
            },
        )

    async def _async_bond_state_note(
        self,
        inventory: LocalBondInventory,
        over_proxy: bool,
        can_use_existing: bool,
        *,
        route_uncertain: bool = False,
    ) -> str:
        """Say what is already known about this bed's bond, if anything.

        Looked up rather than written inline: this is the central status on an
        otherwise translated form, and building it in Python left Norwegian
        users reading English exactly where it mattered most.
        """
        if over_proxy:
            key = "bond_state_proxy"
        elif not inventory.readable:
            key = "bond_state_unreadable"
        elif len(inventory.bonded_records) > 1:
            key = "bond_state_multiple"
        elif route_uncertain:
            # The bond is identified and sits on a route that could be used; it
            # just is not the only route, so it cannot be asserted up front.
            # Checked before the plain "there is a bond" note, because both are
            # true here and only this one says why the action is missing.
            key = "bond_state_route_uncertain"
        elif can_use_existing:
            key = "bond_state_existing"
        elif inventory.bonded_records:
            # A bond exists, just not one this route can use. Saying "no bond"
            # would be false, and it invites pairing again alongside a bond that
            # is sitting right there.
            key = "bond_state_mismatched"
        else:
            key = "bond_state_none"
        return await self._get_config_translation(
            f"step.bluetooth_pairing.data_description.{key}", _BOND_STATE_FALLBACKS[key]
        )

    async def async_step_bluetooth_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle Bluetooth pairing for beds that require it."""
        return await self._async_pairing_step("bluetooth_pairing", user_input)

    async def async_step_manual_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle Bluetooth pairing for manually selected beds that require it."""
        return await self._async_pairing_step("manual_pairing", user_input)

    async def _async_start_pairing_operation(
        self, address: str, prediction: PathPrediction
    ) -> ConfigFlowResult:
        """Begin a pairing operation, unless this bed must not spend a link."""
        assert self._manual_data is not None
        if self._pairing_mode == "verify_existing" and self._pairing_verify_record is not None:
            # A bed that grants one connection per pairing window must not spend
            # it proving a bond BlueZ already reports. Deferring without the
            # markers would be worse than not offering the action at all: the
            # coordinator would ask to pair on the one connection it gets, which
            # is exactly what picking "use the existing bond" was avoiding.
            #
            # That reasoning only holds while the route is certain. Asserting a
            # bond that the transport actually chosen does not hold suppresses
            # pair=True on a link that is not authenticated, and this is the one
            # bed that cannot spend another connection recovering from it. When
            # the route is in doubt, fall through and let the coordinator pair
            # on its first connection instead: requesting a bond that already
            # exists costs nothing, and skipping one that does not costs the bed.
            if grants_one_connection_per_pairing_window(
                self._manual_data.get(CONF_BED_TYPE) or "",
                self._manual_data.get(CONF_PROTOCOL_VARIANT),
            ):
                if self._pairing_route_certain:
                    return self._create_entry_for_existing_bond(self._pairing_verify_record)
                _LOGGER.info(
                    "Not certifying the existing bond for %s: more than one route could "
                    "take the connection, so the first coordinator connection will pair",
                    self._manual_data.get(CONF_ADDRESS),
                )
        deferred = self._async_deferred_pairing_entry()
        if deferred is not None:
            return deferred
        name = self._manual_data.get(CONF_NAME) or address
        self._pairing_result_shown = False
        self.async_begin_operation(
            name=name,
            address=address,
            prediction=prediction,
            action=SetupAction.LOCATING,
            policy=ConnectionLifetimePolicy.ORDINARY,
            placeholders={"name": name, "address": address},
        )
        return await self.async_step_pairing_progress()

    async def async_step_pairing_replace_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm replacing an existing bond before anything is destroyed.

        #461 requires the replace action to route through confirmation. Naming
        the exact adapter matters: on a host with more than one, "remove the
        bond" is ambiguous until it says which. A setup dialog has no Back, so
        keeping the bond is the menu's other answer rather than closing it.
        """
        assert self._manual_data is not None
        record = self._pairing_remove_record
        if record is None:
            return await self._async_pairing_step(
                self._pairing_origin_step or "bluetooth_pairing", None
            )
        return self.async_show_menu(
            step_id="pairing_replace_confirm",
            menu_options=["pairing_replace_bond", "pairing_keep_bond"],
            description_placeholders={
                "name": self._manual_data.get(CONF_NAME, "Unknown"),
                "transport": record.adapter_address or record.adapter_path,
            },
        )

    async def async_step_pairing_replace_bond(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Replace the bond the confirmation named, if it is still that bond."""
        assert self._manual_data is not None
        record = self._pairing_remove_record
        origin = self._pairing_origin_step or "bluetooth_pairing"
        address = self._manual_data.get(CONF_ADDRESS, "")
        current = await async_read_local_bonds(address)
        current_record = current.sole_bond
        if record is None or current_record is None or not current_record.is_same_bond_as(record):
            # The confirmation named one exact BlueZ record. If it changed
            # while the dialog was open, never apply that stale approval to
            # whatever now occupies the same deterministic object path.
            # Identity, not equality: a bed that merely reconnects flips
            # ``connected``/``trusted`` and is still the approved bond.
            self._pairing_remove_record = None
            return await self._async_pairing_step(origin, None)
        self._pairing_mode = "replace_local"
        # A previous proxy retry must not route the replacement away from
        # the host bond the user just approved removing.
        self._pairing_retry_source = None
        self._pairing_origin_step = origin
        return await self._async_start_pairing_operation(
            address,
            async_predict_path(
                self.hass,
                address,
                self._manual_data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO),
            ),
        )

    async def async_step_pairing_keep_bond(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Keep the existing bond and continue with it, as the pairing form offers."""
        self._pairing_remove_record = None
        # The pairing form re-reads the bond and offers "use it" only while it
        # still can; otherwise it shows its choices again.
        return await self._async_pairing_step(
            self._pairing_origin_step or "bluetooth_pairing", {"action": "use_existing_bond"}
        )

    def _async_deferred_pairing_entry(self) -> ConfigFlowResult | None:
        """Create the entry now for beds that must not spend a connection.

        LP Comfort Connect grants roughly one usable BLE connection per power
        cycle. Pairing here would open, bond and then close the connection the
        box will not grant again, leaving ``async_setup_entry`` with nothing to
        connect to (issue #385). Let the coordinator's first connection do
        connect -> discover -> bond -> stay connected instead.

        Checked before any operation starts, so ``KEEP_FIRST_LINK`` is enforced
        ahead of anything that could open a link rather than inside it.
        """
        assert self._manual_data is not None
        if not grants_one_connection_per_pairing_window(
            self._manual_data.get(CONF_BED_TYPE) or "",
            self._manual_data.get(CONF_PROTOCOL_VARIANT),
        ):
            return None
        _LOGGER.info(
            "Deferring the BLE bond for %s to the first coordinator connection: "
            "this bed grants one connection per pairing window",
            self._manual_data.get(CONF_ADDRESS),
        )
        return self.async_create_entry(
            title=self._manual_data.get(CONF_NAME, "Adjustable Bed"),
            data=self._manual_data,
        )

    async def _async_pairing_worker(self) -> OperationResult:
        if self._migration is None:
            return await self._async_pairing_worker_reserved()
        assert self._manual_data is not None
        self._migration_endpoints_checked = False
        try:
            async with self._migration_transport_operation(staged=self._manual_data):
                result = await self._async_pairing_worker_reserved()
        except BedNotConnectedError as err:
            if err.translation_key != "setup_connection_still_connected":
                raise
            self._migration_verified = False
            return OperationResult(outcome=OperationOutcome.CONNECTION_FAILED, detail=err.translation_key)
        self._migration_verified = (
            result.succeeded
            and self._migration_endpoints_checked
            and async_get_connect_lock(
                self.hass, self._manual_data[CONF_ADDRESS]
            ).retained_setup_client
            is None
        )
        if result.succeeded and not self._migration_verified:
            return OperationResult(outcome=OperationOutcome.CONNECTION_FAILED)
        return result

    async def _async_pairing_worker_reserved(self) -> OperationResult:
        """Run the pairing operation the user chose, and verify the result.

        Three modes share this worker because they share almost everything: the
        freshness gate, the connect, the strict verification and the cleanup.
        They differ only in whether a bond is removed first and whether one is
        requested at all.

        Returns a typed outcome rather than a bare bool so the result step can
        give advice that fits what actually happened. A bed that never answered
        a scan and a bed whose link stayed unauthenticated need different advice,
        and #461 forbids presenting the first as a pairing failure.
        """
        assert self._manual_data is not None
        address = self._manual_data.get(CONF_ADDRESS)
        mode = self._pairing_mode

        if mode == "replace_local" and self._pairing_remove_record is not None:
            # Prove the bed is reachable *before* destroying its bond. Removing
            # first would leave a sleeping bed with no bond and no way to make a
            # new one until someone walks over to it.
            self.async_report_action(SetupAction.LOCATING)
            preferred_adapter = self._manual_data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO)
            source = (
                preferred_adapter
                if preferred_adapter and preferred_adapter != ADAPTER_AUTO
                else None
            )
            evidence, _device = await async_wait_for_advertisement(
                self.hass,
                address or "",
                source=source,
                wait_timeout=ADVERTISEMENT_WAIT_SECONDS,
                on_progress=self.async_report_progress,
            )
            if not evidence.is_fresh or _device is None:
                # A current advertisement does not guarantee a usable BLEDevice:
                # resolution can fail during scanner churn. Removing the bond on
                # that basis would leave the bed unbonded and unreachable.
                _LOGGER.info(
                    "Not replacing the bond for %s: the bed is not reachable (%s)",
                    address,
                    evidence.status,
                )
                return OperationResult(
                    outcome=OperationOutcome.NOT_ADVERTISING,
                    detail=(
                        str(evidence.status) if not evidence.is_fresh else "device_not_resolved"
                    ),
                )

            # From here the bed's bond is about to stop existing, so removal and
            # its replacement become one unit that a cancelled flow cannot cut in
            # half. Closing the progress dialog between RemoveDevice and the new
            # bond would otherwise leave the bed unpaired and unusable until
            # someone ran setup again.
            record = self._pairing_remove_record
            self._pairing_remove_record = None
            task = self.hass.async_create_task(
                self._async_replace_bond(address, record, _device),
                "adjustable_bed_bond_replacement",
            )
            try:
                return await asyncio.shield(task)
            except asyncio.CancelledError:
                # The shielded task keeps running to completion; make sure its
                # outcome is consumed so it cannot surface later as a
                # never-retrieved exception.
                task.add_done_callback(_log_detached_replacement)
                raise

        return await self._async_pair_and_classify(address, mode)

    async def _async_replace_bond(
        self,
        address: str | None,
        record: LocalBondRecord,
        device: BLEDevice | None = None,
    ) -> OperationResult:
        """Remove one host bond and immediately pair a replacement.

        Run as a shielded unit (see ``_async_pairing_worker``): between the
        removal and the new bond the bed has no bond at all, and that window must
        not be left open by a flow the user walked away from.

        ``device`` is the one the reachability gate already resolved. Resolving
        again after the removal would let a moment of scanner churn return None
        and abort the transaction with the old bond gone and no replacement.
        """
        if not address:
            return OperationResult(
                outcome=OperationOutcome.CONNECTION_FAILED,
                detail="missing_address",
            )
        async with async_get_connect_lock(self.hass, address):
            current = await async_read_local_bonds(address)
            # Three different things can make this re-read disagree with the
            # confirmation, and only one of them is "the bond is still there".
            if not current.readable:
                # A failed or timed-out read proves nothing either way. Nothing
                # was removed, so say the state could not be confirmed rather
                # than assert the old bond survived.
                _LOGGER.warning(
                    "Not replacing the bond for %s: the host's bonds could not be read (%s)",
                    address,
                    current.status,
                )
                return OperationResult(
                    outcome=OperationOutcome.UNPAIR_UNCONFIRMED,
                    detail="bond_unreadable_before_removal",
                )
            current_record = current.sole_bond
            # Identity, not equality: ``connected``/``trusted`` change on their
            # own between the confirmation and this worker, and a bed that just
            # reconnected is still the bond the user approved removing.
            if current_record is None or not current_record.is_same_bond_as(record):
                if current.bonded_records:
                    _LOGGER.warning(
                        "Not replacing the bond for %s: the confirmed BlueZ record changed",
                        address,
                    )
                    return OperationResult(
                        outcome=OperationOutcome.UNPAIR_FAILED,
                        detail="bond_changed_before_removal",
                    )
                # Readable and empty: something else already removed the bond,
                # so the destructive half of this transaction has nothing left to
                # do. Refusing here would deny the pairing the user asked for
                # over a record that is already gone.
                _LOGGER.info(
                    "The bond for %s was already gone; pairing without removing anything",
                    address,
                )
                return await self._async_pair_and_classify(address, "replace_local", device)
            self.async_report_action(SetupAction.UNPAIRING)
            removal = await async_remove_local_bond(record)
            if not removal.succeeded:
                _LOGGER.warning(
                    "Not pairing %s: the existing bond could not be removed (%s)",
                    address,
                    removal.error,
                )
                return OperationResult(
                    outcome=(
                        OperationOutcome.UNPAIR_UNCONFIRMED
                        if removal.is_unconfirmed
                        else OperationOutcome.UNPAIR_FAILED
                    ),
                    detail=removal.error or str(removal.status),
                )
            # _attempt_pairing() re-enters this task-owned address lock, keeping
            # every other connector out from before removal through disconnect.
            return await self._async_pair_and_classify(address, "replace_local", device)

    async def _async_pair_and_classify(
        self, address: str | None, mode: str, device: BLEDevice | None = None
    ) -> OperationResult:
        """Connect, bond if asked, verify, and turn all of it into one outcome."""
        try:
            evidence = await self._attempt_pairing(
                address,
                request_bond=mode != "verify_existing",
                track_for_flow_cleanup=mode != "replace_local",
                device=device,
            )
        except BondRouteMismatchError as err:
            _LOGGER.info("Pairing route mismatch for %s: %s", address, err)
            return OperationResult(
                outcome=(
                    OperationOutcome.BOND_VERIFICATION_INCONCLUSIVE
                    if mode == "verify_existing"
                    else OperationOutcome.ROUTE_MISMATCH
                ),
                detail=str(err),
            )
        except NotAdvertisingError as err:
            _LOGGER.info("Not pairing %s: %s", address, err.status)
            return OperationResult(outcome=OperationOutcome.NOT_ADVERTISING, detail=str(err.status))
        except (NotImplementedError, TypeError) as err:
            # NotImplementedError: ESPHome < 2024.3.0 doesn't support pairing
            # TypeError: older bleak-retry-connector doesn't have pair kwarg
            _LOGGER.warning("Pairing not supported: %s", err)
            return OperationResult(
                outcome=OperationOutcome.PAIRING_NOT_SUPPORTED,
                detail=str(err) or err.__class__.__name__,
            )
        except Exception as err:
            _LOGGER.warning("Pairing failed for %s: %s", address, err)
            return OperationResult(
                outcome=_classify_connection_failure(err),
                detail=str(err) or err.__class__.__name__,
            )

        if (
            evidence.status is BondVerificationStatus.AUTH_FAILED
            or evidence.proves_native_bond_absent
        ):
            # Authentication failure or exact host absence contradicts a
            # successful bond, even when the pairing RPC returned normally.
            return OperationResult(
                outcome=OperationOutcome.BOND_VERIFICATION_FAILED,
                detail=evidence.error,
                payload=evidence,
            )
        route_native = (
            self._manual_data is not None
            and uses_route_native_bond(
                self._manual_data.get(CONF_BED_TYPE), self._manual_data.get(CONF_PROTOCOL_VARIANT)
            )
        )
        if not evidence.proves_bond and (
            mode == "verify_existing"
            or route_native and evidence.owner.transport is not TransportClass.PROXY
        ):
            # Native host startup also requires exact stored-bond proof.
            # An unreadable inventory cannot establish a host pairing attempt.
            return OperationResult(
                outcome=OperationOutcome.BOND_VERIFICATION_INCONCLUSIVE,
                detail=str(evidence.status),
                payload=evidence,
            )
        return OperationResult(outcome=OperationOutcome.SUCCESS, payload=evidence)

    async def async_step_pairing_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pair behind a live progress view instead of freezing the form.

        Pairing is the slowest thing setup does - it waits for the bed to
        advertise, connects, bonds and then verifies - so it is exactly the
        operation #457 means when it says no attempt may leave the previous form
        apparently frozen.
        """
        assert self._manual_data is not None
        return await self.async_run_operation_step(
            # A guided change shows its own checklist: nothing is saved yet.
            step_id="migration_pairing" if self._migration is not None else "pairing_progress",
            worker=self._async_pairing_worker,
            next_step_id="pairing_result",
            description_placeholders=self._migration_check_placeholders(self._manual_data),
        )

    async def async_step_migration_pairing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pair and check a guided change's staged route behind its checklist."""
        return await self.async_step_pairing_progress(user_input)

    async def async_step_pairing_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Acknowledge what pairing achieved, and let the user act on it.

        Like ``verify_connection``, this accepts input only once it has rendered
        its own form: the flow manager replays the caller's original input
        through its progress-done loop, and that must never be read as
        confirmation of a result the user has not seen.
        """
        assert self._manual_data is not None
        result = self.operation.result
        if (
            self._migration is not None
            and self._pairing_result_shown
            and (user_input or {}).get("action") == "keep"
        ):
            return await self.async_step_migration_keep()
        evidence = result.payload if result is not None else None
        succeeded = result is not None and result.succeeded
        native_bond_required = self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
        native_bond_verified = isinstance(evidence, BondEvidence) and evidence.proves_bond
        if native_bond_required:
            succeeded = succeeded and native_bond_verified
            if user_input is not None and user_input.get("action") != "retry" and not succeeded:
                user_input = None
        if self._migration is not None:
            succeeded = succeeded and self._migration_verified
            if user_input is not None and user_input.get("action") != "retry" and not succeeded:
                user_input = None

        if user_input is not None and self._pairing_result_shown:
            if user_input.get("action") == "retry":
                if (
                    isinstance(evidence, BondEvidence)
                    and evidence.status is BondVerificationStatus.AUTH_FAILED
                    and evidence.owner.transport is TransportClass.PROXY
                ):
                    self._pairing_retry_source = evidence.owner.source
                self._pairing_result_shown = False
                return await self._async_pairing_step(
                    self._pairing_origin_step or "bluetooth_pairing", None
                )
            entry_data = dict(self._manual_data)
            if isinstance(evidence, BondEvidence) and evidence.proves_bond:
                # A positively verified bond writes the marker *and* records
                # which transport owns it, so a later bond removal knows where
                # to look.
                entry_data = self._mark_ble_bond_established(entry_data)
                entry_data[CONF_BLE_BOND_CONTEXT] = build_bond_context(evidence)
                entry_data.pop(CONF_BLE_BOND_ATTEMPTED_SOURCE, None)
            elif succeeded and self._pairing_mode != "verify_existing":
                # A bond was asked for and nothing contradicted it, but this
                # protocol has no authentication-gated read to prove it with.
                # Record that pairing happened, without provenance: the marker
                # keeps the coordinator from immediately re-pairing a bed that
                # just paired, which over a proxy can return auth error 82 and
                # wedge the connection, while the missing context means this
                # cannot later authorize removing a host bond.
                #
                # The marker is scoped to the route that made the attempt. It is
                # only credible there: automatic routing can put the first real
                # connection on another adapter or proxy that was never bonded,
                # and an unscoped marker would suppress pair=True on that link
                # and turn a good setup into an authentication failure. Without
                # a known route there is nothing to scope it to, so nothing is
                # recorded and the bed simply pairs again on first connect.
                attempted_source = (
                    evidence.owner.source if isinstance(evidence, BondEvidence) else None
                )
                if attempted_source:
                    entry_data = self._mark_ble_bond_established(entry_data)
                    entry_data[CONF_BLE_BOND_ATTEMPTED_SOURCE] = attempted_source
                entry_data.pop(CONF_BLE_BOND_CONTEXT, None)
            return await self._async_create_selected_app_entry(
                title=self._manual_data.get(CONF_NAME, "Adjustable Bed"),
                data=entry_data,
            )

        self._pairing_result_shown = True
        if self._migration is not None and not succeeded:
            return await self._async_show_migration_failure(
                "pairing_result",
                await self._async_pairing_outcome_note(result, evidence),
                {"base": "vmat_bond_required"}
                if native_bond_required and not native_bond_verified
                else None,
            )
        schema: dict[vol.Marker, Any] = {}
        if not succeeded:
            schema[vol.Required("action", default="retry")] = SelectSelector(
                SelectSelectorConfig(
                    options=["retry"] if native_bond_required else ["retry", "finish"],
                    mode=SelectSelectorMode.LIST,
                    translation_key="pairing_result_action",
                )
            )
        return self.async_show_form(
            step_id="pairing_result",
            data_schema=vol.Schema(schema),
            errors={"base": "vmat_bond_required"}
            if native_bond_required and not native_bond_verified
            else {},
            description_placeholders={
                "name": self._manual_data.get(CONF_NAME, "Unknown"),
                "outcome": await self._async_pairing_outcome_note(result, evidence),
            },
        )

    async def _async_pairing_outcome_note(
        self, result: OperationResult | None, evidence: Any
    ) -> str:
        """Describe what the operation achieved, in the user's language."""
        if result is None:
            return await self._pairing_text("no_run")
        if result.detail == "setup_connection_still_connected":
            return await _async_translation(
                self.hass, "exceptions", f"{result.detail}.message",
                str(BedNotConnectedError(result.detail)),
            )

        if (
            result.outcome is OperationOutcome.BOND_VERIFICATION_FAILED
            and isinstance(evidence, BondEvidence)
            and evidence.proves_native_bond_absent
        ):
            where = evidence.owner.source or evidence.owner.adapter or "unknown"
            return (await self._pairing_text("native_absent")).format(transport=where)

        if (
            result.outcome is OperationOutcome.BOND_VERIFICATION_FAILED
            and isinstance(evidence, BondEvidence)
            and evidence.status is BondVerificationStatus.AUTH_FAILED
            and evidence.owner.transport is TransportClass.PROXY
        ):
            path = async_path_for_source(self.hass, evidence.owner.source)
            transport = evidence.owner.source or "ESPHome proxy"
            if path is not None and path.display_name != transport:
                transport = f"{path.display_name} ({transport})"
            return (await self._pairing_text("auth_failed_proxy")).format(
                transport=transport,
                recovery_url=PROXY_PAIRING_RECOVERY_URL,
            )

        if result.succeeded and isinstance(evidence, BondEvidence):
            if not evidence.proves_bond:
                # Nothing contradicted the pairing, but nothing proved it either.
                return await self._pairing_text("unproven")
            owner = evidence.owner
            where = owner.source or str(owner.transport)
            if evidence.status is BondVerificationStatus.NATIVE_OS_STATE:
                return (await self._pairing_text("native_verified_local")).format(transport=where)
            if owner.transport is TransportClass.PROXY:
                key = "verified_proxy"
            elif owner.transport is TransportClass.LOCAL:
                key = "verified_local"
            else:
                # A verified read whose route could not be identified. Saying
                # "stored on this host" would contradict the evidence and
                # mislead about where a later bond removal has to happen.
                key = "verified_unknown"
            if self._pairing_mode == "verify_existing":
                key = f"existing_{key}"
            return (await self._pairing_text(key)).format(transport=where)

        keys = {
            OperationOutcome.NOT_ADVERTISING: "not_advertising",
            OperationOutcome.ROUTE_MISMATCH: "route_mismatch",
            OperationOutcome.BOND_VERIFICATION_FAILED: "auth_failed",
            OperationOutcome.BOND_VERIFICATION_INCONCLUSIVE: "inconclusive",
            OperationOutcome.PAIRING_NOT_SUPPORTED: "unsupported",
            OperationOutcome.UNPAIR_FAILED: "removal_failed",
            OperationOutcome.UNPAIR_UNCONFIRMED: "removal_unconfirmed",
            OperationOutcome.CONNECTION_IN_USE: "in_use",
            OperationOutcome.NO_CONNECTION_SLOTS: "no_slots",
            OperationOutcome.TIMEOUT: "timed_out",
            OperationOutcome.CANCELLED: "cancelled",
        }
        return await self._pairing_text(keys.get(result.outcome, "connection_failed"))

    async def _pairing_text(self, key: str) -> str:
        """Return one pairing-result message, translated."""
        return await _async_translation(
            self.hass,
            "config",
            f"step.pairing_result.data_description.outcome_{key}",
            _PAIRING_OUTCOME_FALLBACKS[key],
        )

    async def _attempt_pairing(
        self,
        address: str | None,
        *,
        request_bond: bool = True,
        track_for_flow_cleanup: bool = True,
        device: BLEDevice | None = None,
    ) -> BondEvidence:
        """Pair using the protocol's required connection ordering, and verify it.

        Returns the evidence gathered, which is what the caller must judge: a
        connection is not a bond, and ``client.pair()`` returning is not a bond
        either. Only an authentication-gated operation that succeeded proves one
        (issue #461).

        Shielded bond replacement owns its client within the detached task, so
        flow cleanup must not disconnect it while the replacement is still
        running. Ordinary attempts are tracked so cancelling their flow closes
        the connection promptly.

        The bed must have advertised recently before anything is attempted.
        Without that check a bed that is asleep or unplugged still looks present
        in Home Assistant's history, and the attempt burns its whole connection
        timeout producing a failure that reads like a pairing problem (#458).

        Raises:
            NotImplementedError: the Bluetooth backend does not support pairing.
            NotAdvertisingError: the bed is not currently advertising.
        """
        if not address:
            raise ValueError("No address provided for pairing")

        preferred_adapter = ADAPTER_AUTO
        if self._manual_data:
            preferred_adapter = self._manual_data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO)
        if request_bond and self._pairing_retry_source:
            preferred_adapter = self._pairing_retry_source

        async with capture_proxy_logs(self.hass, address, preferred_adapter, retain=True):
            evidence = await self._attempt_pairing_with_capture(
                address,
                request_bond=request_bond,
                track_for_flow_cleanup=track_for_flow_cleanup,
                device=device,
                preferred_adapter=preferred_adapter,
            )
            cleared_source = evidence.owner.source if evidence.gatt_cache_cleared else None
            if cleared_source:
                # The failure may only have been the proxy's stale handles, which
                # the verifier has just dropped (issue #660). Verify the existing
                # bond on rediscovered handles first: re-pairing a bonded ESPHome
                # device can fail with error 82 or wedge the proxy. Both retries
                # are pinned to that proxy, as the manual proxy retry is, so a
                # reroute cannot judge or pair a different one.
                _LOGGER.info("Verifying %s once with rediscovered GATT services", address)
                saved_sources = (self._pairing_verify_source, self._pairing_retry_source)
                self._pairing_verify_source = cleared_source
                try:
                    try:
                        evidence = await self._attempt_pairing_with_capture(
                            address,
                            request_bond=False,
                            track_for_flow_cleanup=track_for_flow_cleanup,
                            device=None,
                            preferred_adapter=cleared_source,
                        )
                    except BondRouteMismatchError as err:
                        # HA reranks routes on connect, so one reroute away from
                        # the cleared proxy earns a second, final verification.
                        _LOGGER.info("Stale-cache verification for %s rerouted: %s", address, err)
                        evidence = await self._attempt_pairing_with_capture(
                            address,
                            request_bond=False,
                            track_for_flow_cleanup=track_for_flow_cleanup,
                            device=None,
                            preferred_adapter=cleared_source,
                        )
                    # Only a definite failure justifies pairing over a bond that
                    # may still be intact; an inconclusive read proves nothing.
                    if request_bond and evidence.status is BondVerificationStatus.AUTH_FAILED:
                        self._pairing_retry_source = cleared_source
                        evidence = await self._attempt_pairing_with_capture(
                            address,
                            request_bond=True,
                            track_for_flow_cleanup=track_for_flow_cleanup,
                            device=None,
                            preferred_adapter=cleared_source,
                        )
                finally:
                    self._pairing_verify_source, self._pairing_retry_source = saved_sources
            return evidence

    async def _attempt_pairing_with_capture(
        self,
        address: str,
        *,
        request_bond: bool,
        track_for_flow_cleanup: bool,
        device: BLEDevice | None,
        preferred_adapter: str,
    ) -> BondEvidence:
        """Run freshness, connection and Auth checks under one retained trace."""
        from bleak import BleakClient
        from bleak_retry_connector import establish_connection

        _LOGGER.info(
            "Attempting to pair with %s (preferred adapter: %s)...",
            address,
            preferred_adapter,
        )

        prediction = async_predict_path(self.hass, address, preferred_adapter)
        pinned = bool(preferred_adapter and preferred_adapter != ADAPTER_AUTO)
        # Pairing writes a bond, and a bond belongs to whichever transport made
        # it, so a pinned adapter is honoured by pinning the source below rather
        # than by silently pairing over a stronger one. Whether that source can
        # reach the bed is decided by the freshness lookup, not by the
        # prediction: async_predict_path only enumerates connectable scanners,
        # and some ESPHome proxies file a perfectly connectable bed under
        # non-connectable, so refusing here would block pairing over exactly the
        # proxy that Automatic mode uses happily.
        source = preferred_adapter if pinned else None
        if request_bond and self._pairing_retry_source:
            source = self._pairing_retry_source
        if not request_bond and self._pairing_verify_source:
            # Verifying an existing bond has to happen on the adapter that holds
            # it. A stronger but unbonded adapter would answer with an
            # authentication failure and steer the user into replacing a bond
            # that works.
            source = self._pairing_verify_source
        if device is None:
            # Someone who just put a bed into pairing mode is standing at the bed
            # and expects to wait, so this wait is longer than the setup probe's.
            evidence, device = await async_wait_for_advertisement(
                self.hass,
                address,
                source=source,
                wait_timeout=ADVERTISEMENT_WAIT_SECONDS,
                on_progress=self.async_report_progress,
            )
            if not evidence.is_fresh or device is None:
                raise NotAdvertisingError(evidence.status)
            source = evidence.source

        bed_type = self._manual_data.get(CONF_BED_TYPE) if self._manual_data else None
        protocol_variant = (
            self._manual_data.get(CONF_PROTOCOL_VARIANT) if self._manual_data else None
        )
        route_native = uses_route_native_bond(bed_type, protocol_variant)
        pair_after_service_discovery = bool(
            request_bond
            and (
                route_native
                or self._pairing_retry_source
                or (
                    bed_type
                    and requires_pairing_after_service_discovery(bed_type, protocol_variant)
                )
            )
        )

        # LP Control and Sleep Number discover GATT, then ask Android to
        # create the bond. BlueZ's pair=True path calls Device1.Pair instead of
        # making the app's ordinary unbonded GATT connection first.
        # Hold the address lock for the whole client lifetime, not just the
        # connect: the disconnect below must not land in the middle of another
        # caller's connect attempt, where bleak's cleanup can abort it. Keeping
        # it all in this one task is also required, because the lock is
        # reentrant per task rather than per caller.
        native_app_profile = (
            bed_type == BED_TYPE_VIBRADORM_APP
            and self._manual_data is not None
            and self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
        )
        froli = bool(
            bed_type == BED_TYPE_VIBRADORM_APP and self._manual_data is not None
            and self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) == "froli"
        )
        if self._migration is not None and self._manual_data is not None:
            await self._async_import_endpoint_check(self._manual_data)
        if bed_type == BED_TYPE_VIBRADORM_APP:
            # vmat_setup imports the app module.
            await async_import_modules(self.hass, "beds.vibradorm.vmat_setup")
            if self._manual_data is not None and self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) == "froli":
                await async_import_modules(self.hass, "beds.vibradorm.froli_setup")
        connect_lock = async_get_connect_lock(self.hass, address)
        retained = connect_lock.retained_setup_client
        if retained is not None:
            if froli or connect_lock.retained_setup_requires_native_teardown:
                await async_import_modules(self.hass, "beds.vibradorm.froli_setup")
                from .beds.vibradorm.froli_setup import (
                    FROLI_CLEANUP_WAIT_SECONDS,
                    async_wait_froli_native,
                )

                release_details: dict[str, Any] = {}
                release_deadline = asyncio.get_running_loop().time() + FROLI_CLEANUP_WAIT_SECONDS

                async def disconnect_retained(client: BleakClient) -> None:
                    try:
                        await async_wait_froli_native(
                            client.disconnect(), release_details, deadline=release_deadline,
                        )
                    finally:
                        pending_release = release_details.pop("froli_native_operation", None)
                        if pending_release is not None:
                            if not pending_release.done():
                                connect_lock.retain_setup_operation(client, pending_release)
                            else:
                                with contextlib.suppress(Exception, asyncio.CancelledError):
                                    pending_release.result()

                try:
                    # Queuing for admission is cancellable; only the native
                    # Disconnect issued under the address lock is retained.
                    async with asyncio.timeout_at(release_deadline):
                        await connect_lock.async_release_setup_client(
                            expected_client=retained, disconnect=disconnect_retained,
                        )
                except Exception:
                    _LOGGER.debug("Retained Froli setup client was not released", exc_info=True)
            else:
                with contextlib.suppress(Exception):
                    await connect_lock.async_release_setup_client()
        async with connect_lock, contextlib.AsyncExitStack() as budget:
            onboarding_deadline: float | None = None
            if bed_type == BED_TYPE_VIBRADORM_APP and request_bond:
                onboarding_deadline = asyncio.get_running_loop().time() + (
                    VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS
                    if self._manual_data is not None
                    and self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
                    else VIBRADORM_APP_ONBOARDING_TIMEOUT_SECONDS
                )
                await budget.enter_async_context(asyncio.timeout_at(onboarding_deadline))
            self.async_report_action(SetupAction.CONNECTING)
            connect_kwargs: dict[str, Any] = {
                "use_services_cache": not (
                    pair_after_service_discovery
                    or bed_type in (
                        BED_TYPE_DUNLOPILLO_OFFLINE, BED_TYPE_FURNIMOVE, BED_TYPE_MOVITA,
                        *ORTHO_APP_BED_TYPES,
                    )
                ),
            }
            if request_bond and not pair_after_service_discovery:
                # Passed only when a bond is wanted. Older bleak-retry-connector
                # versions have no pair keyword at all, and sending pair=False
                # there raises the TypeError this reports as "pairing not
                # supported" - for a mode that never needed pairing support.
                connect_kwargs["pair"] = True
            client_class = BleakClient
            if bed_type == BED_TYPE_SMARTOFFICE and self._manual_data is not None:
                from .beds.smartoffice_discovery import SmartOfficeBleakClient, async_select_route

                route = await async_select_route(
                    self.hass, address, protocol_variant or "",
                    self._manual_data.get(CONF_BLE_DEVICE_NAME, ""), preferred_adapter,
                )
                if route is not None:
                    client_class = SmartOfficeBleakClient
                    device = route.require_device()
                    connect_kwargs["smartoffice_route"] = route
            client = await establish_connection(
                client_class,
                device,
                address,
                max_attempts=1,
                timeout=(
                    STARCODE_APP_CONNECTION_TIMEOUT_SECONDS
                    if bed_type == BED_TYPE_STARCODE_ABM5_4
                    else 5.0
                    if request_bond
                    and self._manual_data is not None
                    and self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
                    else CONNECTION_SETTINGS.connection_timeout
                ),
                **connect_kwargs,
            )
            if track_for_flow_cleanup and not froli:
                self.async_track_client(client)
            # Froli's captured transaction closes or transfers this client in
            # its own finally. Generic flow cleanup must not also disconnect it.
            app_setup_started = False
            froli_operations: dict[str, Any] = {}
            try:
                # The routed transport is only knowable now, and it decides who
                # owns any bond this attempt creates.
                # Ownership has to come from the route actually taken. A
                # prediction is explicitly not a guarantee, and recording one as
                # the bond owner could persist "local" for a bond stored on a
                # proxy, later authorizing removal of an unrelated host bond.
                actual_source = client_source(client)
                path = async_path_for_source(self.hass, actual_source) if actual_source else None
                self.async_report_path(path or prediction.chosen)
                if route_native and (
                    path is None
                    or path.transport not in (TransportClass.LOCAL, TransportClass.PROXY)
                ):
                    raise BondRouteMismatchError("The actual Bluetooth route could not be classified")
                if (
                    not request_bond
                    and self._pairing_verify_source
                    and (
                        actual_source is None
                        or actual_source.upper() != self._pairing_verify_source.upper()
                    )
                ):
                    raise BondRouteMismatchError(
                        "connected through "
                        f"{actual_source or 'an unknown adapter'}, expected "
                        f"{self._pairing_verify_source}"
                    )
                if (
                    request_bond
                    and self._pairing_retry_source
                    and actual_source != self._pairing_retry_source
                ):
                    raise BondRouteMismatchError(
                        "connected through "
                        f"{actual_source or 'an unknown adapter'}, expected "
                        f"{self._pairing_retry_source}"
                    )

                native_existing: BondEvidence | None = None
                if self._migration is not None:
                    assert self._manual_data is not None
                    self._migration_endpoint_check(client, self._manual_data)
                    self._migration_endpoints_checked = True
                if native_app_profile:
                    from .beds.vibradorm.vmat_setup import validate_vmat_roles
                    from .profiles.vibradorm import get_app_remote

                    assert self._manual_data is not None
                    remote = get_app_remote(
                        self._manual_data[CONF_VIBRADORM_APP_PROFILE],
                        self._manual_data[CONF_VIBRADORM_VMAT_REMOTE],
                    )
                    validate_vmat_roles(client, basic=remote.control_type == 2)
                if bed_type == BED_TYPE_VIBRADORM_APP:
                    native_existing = await async_verify_native_bond(
                        address, path=path, operation="vibradorm_existing_native_bond"
                    )
                pair_error: Exception | None = None
                if pair_after_service_discovery and not (
                    native_existing is not None and native_existing.proves_bond
                ):
                    if bed_type == BED_TYPE_VIBRADORM_APP:
                        from .beds.vibradorm.app import (
                            VibradormAppMetadataProgress,
                            async_prepare_vibradorm_app_pairing,
                        )

                        assert self._manual_data is not None
                        assert onboarding_deadline is not None
                        stored_control = self._manual_data[CONF_VIBRADORM_CONTROL_TYPE]

                        def retain_metadata(delta: VibradormAppMetadataProgress) -> None:
                            assert self._manual_data is not None
                            cached = self._manual_data.get(CONF_VIBRADORM_APP_METADATA)
                            retained: dict[str, str | None] = {}
                            if isinstance(cached, dict):
                                retained = {
                                    key: value
                                    for key, value in cached.items()
                                    if key
                                    in (
                                        "model",
                                        "firmware",
                                        "software",
                                        "main_firmware_article",
                                        "xmc_status",
                                        "opmode",
                                        "device_name",
                                        "revision_id",
                                        "revision_string",
                                        "variant",
                                    )
                                    and (
                                        isinstance(value, str)
                                        or key == "main_firmware_article"
                                        and value is None
                                    )
                                }
                            retained.update(
                                (field, value)
                                for field, value in delta.items()
                                if isinstance(value, str)
                            )
                            self._manual_data[CONF_VIBRADORM_APP_METADATA] = retained

                        app_setup_started = self._manual_data[CONF_VIBRADORM_APP_PROFILE] in VIBRADORM_NORDIC_APPS
                        metadata = await async_prepare_vibradorm_app_pairing(
                            client,
                            self._manual_data[CONF_VIBRADORM_APP_PROFILE],
                            "other" if stored_control == "other" else int(stored_control),
                            deadline=onboarding_deadline,
                            metadata_progress=retain_metadata,
                            remote=self._manual_data.get(CONF_VIBRADORM_VMAT_REMOTE),
                            native_operations=froli_operations,
                        )
                        completed: VibradormAppMetadataProgress = {
                            "model": metadata.model,
                            "firmware": metadata.firmware,
                            "software": metadata.software,
                        }
                        if metadata.main_firmware_article is not None:
                            completed["main_firmware_article"] = metadata.main_firmware_article
                        retain_metadata(completed)
                    _LOGGER.info(
                        "Connected to %s and discovered services; creating the BLE bond now",
                        address,
                    )
                    self.async_report_action(SetupAction.PAIRING)
                    try:
                        if froli:
                            from .beds.vibradorm.froli_setup import async_wait_froli_native

                            assert onboarding_deadline is not None
                            await async_wait_froli_native(
                                client.pair(), froli_operations, deadline=onboarding_deadline,
                            )
                        else:
                            paired = await client.pair()
                            if route_native and paired is False:
                                raise ConnectionError("Native Bluetooth pairing was refused")
                    except NotImplementedError, TypeError:
                        # The backend cannot pair at all; an unauthenticated
                        # read would misreport this as stale proxy keys.
                        raise
                    except Exception as err:
                        if froli and froli_operations.get("froli_native_operation") is not None:
                            raise  # Native pairing is still pending, so verification cannot follow it.
                        pair_error = err
                        _LOGGER.warning(
                            "Pairing %s raised (%s); verifying whether a bond was made",
                            address,
                            err,
                        )
                    else:
                        _LOGGER.info(
                            "BLE backend pairing completed for %s via %s; verifying Auth next",
                            address,
                            actual_source,
                        )

                self.async_report_action(SetupAction.VERIFYING_BOND)
                if bed_type == BED_TYPE_VIBRADORM_APP or route_native:
                    evidence = await async_verify_native_bond(
                        address,
                        path=path,
                        operation="setup_native_pairing"
                        if request_bond
                        else "verify_existing_native_bond",
                    )
                else:
                    evidence = await async_verify_authenticated_access(
                        client,
                        bed_type=bed_type,
                        protocol_variant=protocol_variant,
                        path=path,
                        operation=("setup_pairing" if request_bond else "verify_existing_bond"),
                    )
                if (
                    pair_after_service_discovery
                    and pair_error is not None
                    and not evidence.proves_native_bond_absent
                    and evidence.status
                    not in (
                        BondVerificationStatus.VERIFIED,
                        BondVerificationStatus.NATIVE_OS_STATE,
                        BondVerificationStatus.AUTH_FAILED,
                    )
                ):
                    raise pair_error
                _LOGGER.info(
                    "Bond verification result for %s via %s: status=%s reason=%s; disconnecting setup probe",
                    address,
                    actual_source,
                    evidence.status,
                    evidence.error or "none",
                )
                return evidence
            finally:
                self.async_report_action(SetupAction.DISCONNECTING)
                if froli:
                    from .beds.vibradorm.froli_setup import async_finish_froli_setup

                    await async_finish_froli_setup(
                        client, froli_operations, lock=connect_lock, close_owed=app_setup_started,
                        logger=_LOGGER,
                    )
                else:
                    try:
                        if (
                            bed_type == BED_TYPE_VIBRADORM_APP
                            and app_setup_started
                            and self._manual_data is not None
                            and self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
                            and client.is_connected
                        ):
                            if self._manual_data.get(CONF_VIBRADORM_APP_PROFILE) == "froli":
                                from .beds.vibradorm.froli_setup import (
                                    async_close_froli_setup as close_setup,
                                )
                            else:
                                from .beds.vibradorm.vmat_setup import (
                                    async_close_vmat_setup as close_setup,
                                )

                            try:
                                await close_setup(client)
                            except Exception:
                                _LOGGER.debug("VMAT setup close failed", exc_info=True)
                    finally:
                        pending_failure = sys.exception()
                        try:
                            await client.disconnect()
                        except Exception:
                            if (
                                (native_app_profile or self._migration is not None)
                                and client.is_connected
                                and pending_failure is None
                            ):
                                raise
                            _LOGGER.debug("Disconnect after pairing %s failed", address, exc_info=True)
                        else:
                            if (
                                native_app_profile or self._migration is not None
                            ) and client.is_connected:
                                if pending_failure is None:
                                    raise ConnectionError("The setup connection did not disconnect")
                            elif track_for_flow_cleanup:
                                # Only clear the client registered by this attempt.
                                self.async_track_client(None)
                        finally:
                            if (
                                native_app_profile or self._migration is not None
                            ) and client.is_connected:
                                # Replacement owns its task until terminal cleanup; only
                                # then transfer a surviving native link to flow/HA ownership.
                                self.async_retain_failed_setup_client(client, address)
                            elif (
                                native_app_profile or self._migration is not None
                            ) and track_for_flow_cleanup:
                                self.async_track_client(None)

    def _verification_possible(self) -> bool:
        """Return True only when a connectable scanner exists to probe through.

        Flows that allow setup without a probe can skip verification in this case.
        """
        try:
            from homeassistant.components.bluetooth import async_scanner_count

            return async_scanner_count(self.hass, connectable=True) > 0
        except Exception:
            return False

    def _axis_requires_verification(self, data: Mapping[str, Any]) -> bool:
        address = data.get(CONF_ADDRESS)
        return bool(data.get(CONF_BLE_DEVICE_NAME)) or (
            isinstance(address, str) and address.upper() in self._axis_receiver_errors
        )

    def _axis_probe_verified(self, data: Mapping[str, Any]) -> bool:
        """Require a completed peer and GATT check for this receiver selection."""
        operation = self._operation
        result = operation.result if operation is not None else None
        report = result.payload if result is not None else None
        selection = data.get(CONF_ADDRESS), data.get(CONF_BLE_DEVICE_NAME)
        return (
            data is self._pending_entry
            and result is not None
            and result.succeeded
            and isinstance(report, CapabilityReport)
            and report.axis_verified_receiver == selection
        )

    def _sync_probe_verified(self, data: Mapping[str, Any]) -> bool:
        """Require an exact writer check for the pending Sync receiver and layout."""
        operation = self._operation
        result = operation.result if operation is not None else None
        report = result.payload if result is not None else None
        return (
            data is self._pending_entry
            and result is not None
            and result.succeeded
            and isinstance(report, CapabilityReport)
            and report.sync_verified_receiver is not None
            and report.sync_verified_receiver[:2] == (data.get(CONF_ADDRESS), data.get(CONF_PROTOCOL_VARIANT))
        )

    def _purple_probe_verified(self, data: Mapping[str, Any]) -> bool:
        operation = self._operation
        result = operation.result if operation is not None else None
        report = result.payload if result is not None else None
        address, variant = data.get(CONF_ADDRESS), data.get(CONF_PROTOCOL_VARIANT)
        return (
            isinstance(address, str) and isinstance(variant, str)
            and operation is not None and operation.address == address
            and result is not None and result.succeeded
            and isinstance(report, CapabilityReport) and report.connected
            and report.purple_receiver_valid is True
            and report.purple_verified_receiver == (address, variant)
            and async_get_connect_lock(self.hass, address).retained_setup_client is None
        )

    async def _async_create_selected_app_entry(
        self, *, title: str, data: dict[str, Any]
    ) -> ConfigFlowResult:
        """Retain first-selection intent only in this running Home Assistant session."""
        if _is_purple_smart_base(data) and not self._purple_probe_verified(data):
            return await self._finish_with_verify(data, title)
        bed_type = data.get(CONF_BED_TYPE)
        if (
            bed_type in (BED_TYPE_SLEEPTONE, *_MEDELI_LACE_TYPES)
            and (
                (
                    bed_type in _MEDELI_LACE_TYPES
                    and async_get_connect_lock(self.hass, data[CONF_ADDRESS]).proxy_disconnect_pending
                )
                or not await self._async_previous_probe_released(data[CONF_ADDRESS])
            )
        ):
            return self.async_abort(reason="setup_connection_still_connected")
        if data.get(CONF_BED_TYPE) == BED_TYPE_DEWERT_SMART_REMOTE:
            operation = self._operation
            result = operation.result if operation is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(result.payload, CapabilityReport)
                or not result.payload.dewert_smart_remote_receiver_valid
            ):
                return self.async_abort(reason="dewert_smart_remote_receiver_mismatch")
        if data.get(CONF_BED_TYPE) == BED_TYPE_SMARTLIFE:
            result = self._operation.result if self._operation is not None else None
            if (
                self._smartlife_confirmation != (data.get(CONF_ADDRESS), data.get(CONF_PRODUCT_TYPE))
                or data is not self._pending_entry or self._operation is None
                or self._operation.address != data[CONF_ADDRESS] or result is None
                or not result.succeeded or not isinstance(result.payload, CapabilityReport)
                or not result.payload.smartlife_verified
            ):
                return self.async_abort(reason="smartlife_receiver")
        if data.get(CONF_BED_TYPE) == BED_TYPE_SEALY_SMART_LIFE and not self._sealy_smart_life_verified(data):
            return self.async_abort(reason="sealy_smart_life_gatt")
        if data.get(CONF_BED_TYPE) == BED_TYPE_ORTHO_TITAN_10 and not (
            data is self._pending_entry and self._ortho_titan_10_verified()
        ):
            self._operation = None
            return await self._finish_with_verify(data, title)
        if data.get(CONF_BED_TYPE) in (BED_TYPE_QMS_TRIMIX, BED_TYPE_SOFTIDE_335):
            is_softide_335 = data[CONF_BED_TYPE] == BED_TYPE_SOFTIDE_335
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not (report.softide_335_receiver_valid if is_softide_335 else report.qms_trimix_receiver_valid)
            ):
                return self.async_abort(
                    reason="softide_335_receiver_mismatch" if is_softide_335 else "qms_trimix_receiver"
                )
        if data.get(CONF_BED_TYPE) == BED_TYPE_AMINACH_CONTROL:
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.aminach_control_route_valid
            ):
                return self.async_abort(reason="aminach_control_verification_required")
        if data.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX_BED and (
            self._pending_entry != data or (result := self.operation.result) is None
            or not result.succeeded
        ):
            return self.async_abort(reason="aeroflex_verification_required")
        if data.get(CONF_BED_TYPE) in (*MOTECK_ADAPTER_BED_TYPES, BED_TYPE_ADJUSTABLE_LIFT_BED):
            operation = self._operation
            result = operation.result if operation is not None else None
            if self._pending_entry != data or result is None or not result.succeeded:
                return self.async_abort(reason=(
                    "moteck_adapter_verification_required"
                    if data[CONF_BED_TYPE] in MOTECK_ADAPTER_BED_TYPES
                    else f"{data[CONF_BED_TYPE]}_verification_required"
                ))
        if _is_dr_oz(data) and (
            self._pending_entry != data or (result := self.operation.result) is None
            or not result.succeeded
        ):
            return self.async_abort(reason="dr_oz_verification_required")
        if data.get(CONF_BED_TYPE) in (BED_TYPE_VISPRING, BED_TYPE_NEUMA, BED_TYPE_TEC_MOON) and (
            data is not self._pending_entry or self._operation is None
            or self._operation.address != data.get(CONF_ADDRESS)
            or self._operation.result is None or not self._operation.result.succeeded
        ):
            self._operation = None
            return await self._finish_with_verify(data, title)
        if data.get(CONF_BED_TYPE) == BED_TYPE_BEYOSA and (
            self._pending_entry != data or (result := self.operation.result) is None
            or not result.succeeded
        ):
            return self.async_abort(reason="beyosa_verification_required")
        if data.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX:
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.aeroflex_receiver_valid
            ):
                return self.async_abort(reason="aeroflex_receiver")
        if data.get(CONF_BED_TYPE) == BED_TYPE_MATTRESS1ST:
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.mattress1st_receiver_valid
            ):
                return self.async_abort(reason="mattress1st_receiver")
        bed_type = data.get(CONF_BED_TYPE)
        if bed_type == BED_TYPE_MORPHEUS:
            operation = self._operation
            result = operation.result if operation is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(result.payload, CapabilityReport)
                or not result.payload.morpheus_receiver_valid
            ):
                return self.async_abort(reason="morpheus_receiver")
        if (
            bed_type == BED_TYPE_AXIS
            and self._axis_requires_verification(data)
            and not self._axis_probe_verified(data)
        ):
            self._operation = None
            return await self._finish_with_verify(data, title)
        if bed_type == BED_TYPE_ERGOMOTION_SYNC and not self._sync_probe_verified(data):
            self._operation = None
            return await self._finish_with_verify(data, title)
        if bed_type in (*SONIC_RECEIVER_TYPES, BED_TYPE_HARLEQUIN) and data is not self._pending_entry:
            self._operation = None
            return await self._finish_with_verify(data, title)
        if bed_type == BED_TYPE_STAREEP:
            result = self._operation.result if self._operation is not None else None
            if data is not self._pending_entry:
                self._operation = None
                return await self._finish_with_verify(data, title)
            if result is None or not result.succeeded or not self._stareep_probe_valid(data, result.payload):
                return self.async_abort(reason="stareep_verification_required")
            if self._migration is not None and self._resolves_to_saved_setup(data):
                return await self._async_abort_unchanged()
        if bed_type == BED_TYPE_MLILY_CLASSIC:
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.mlily_classic_transport_valid
            ):
                return await self._finish_with_verify(data, title)
        if bed_type in _OKIN_5A_RECEIVER_KEYS:
            key = _OKIN_5A_RECEIVER_KEYS[bed_type]
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            address = data.get(CONF_ADDRESS)
            if (
                data is not self._pending_entry
                or not isinstance(address, str)
                or (bed_type, address) != self._iflex_confirmation
                or operation is None
                or operation.address != address
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or report.iflex_verified_bed_type != bed_type
            ):
                return self.async_abort(reason=key)
            data[key] = address.upper()
        if data.get(CONF_BED_TYPE) in OKIN_GATEWAY_APP_TYPES:
            from .profiles.okin_gateway_apps import receiver_confirmation

            result = self.operation.result
            report = result.payload if result is not None else None
            confirmation = receiver_confirmation(
                data[CONF_BED_TYPE], data[CONF_PROTOCOL_VARIANT], data[CONF_ADDRESS]
            )
            if (
                data is not self._pending_entry
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.okin_gateway_receiver_valid
                or self.operation.address != data[CONF_ADDRESS]
                or self._okin_gateway_confirmation != confirmation
            ):
                return self.async_abort(reason="okin_gateway_receiver")
            data[CONF_OKIN_GATEWAY_RECEIVER] = confirmation
        if data.get(CONF_BED_TYPE) == BED_TYPE_HASTENS:
            result = self.operation.result
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or report.hastens_receiver_valid is not True
                or self._hastens_confirmation != (data[CONF_ADDRESS], data[CONF_PROTOCOL_VARIANT])
            ):
                return self.async_abort(reason="hastens_receiver_mismatch")
            data[CONF_HASTENS_RECEIVER_ADDRESS] = data[CONF_ADDRESS].upper()
        if data.get(CONF_BED_TYPE) == BED_TYPE_EMONS:
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.emons_receiver_valid
            ):
                return self.async_abort(reason="emons_receiver")
        if data.get(CONF_BED_TYPE) == BED_TYPE_HILDING_ANDERS:
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            address = data.get(CONF_ADDRESS)
            if (
                data is not self._pending_entry
                or not isinstance(address, str)
                or not hilding_anders_confirms_address(data, address)
                or operation is None
                or operation.address != address
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.hilding_anders_receiver_valid
            ):
                return self.async_abort(reason="hilding_anders_receiver")
        if svenson.is_route(data.get(CONF_BED_TYPE), data.get(CONF_PROTOCOL_VARIANT)):
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                data is not self._pending_entry
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or report.sven_transport_valid is not True
                or async_get_connect_lock(self.hass, operation.address).retained_setup_client is not None
            ):
                return await self._finish_with_verify(data, title)
        if bed_type == BED_TYPE_DAUPHIN:
            from .profiles import dauphin

            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            address = data.get(CONF_ADDRESS)
            if (
                data is not self._pending_entry
                or not isinstance(address, str)
                or data.get(CONF_PRODUCT_TYPE) not in dauphin.LAYOUTS
                or data.get(CONF_PROTOCOL_VARIANT) not in dauphin.ROUTES
                or operation is None
                or operation.address != address
                or result is None
                or not result.succeeded
                or not isinstance(report, CapabilityReport)
                or not report.dauphin_receiver_valid
            ):
                return self.async_abort(reason="dauphin_receiver")
        if data.get(CONF_BED_TYPE) == BED_TYPE_EASY_REST:
            operation = self._operation
            result = operation.result if operation is not None else None
            report = result.payload if result is not None else None
            if (
                self._pending_entry is not data
                or operation is None
                or operation.address != data.get(CONF_ADDRESS)
                or not isinstance(report, CapabilityReport)
                or not report.easy_rest_receiver_valid
            ):
                return await self._finish_with_verify(data, title)
        if self._migration is not None:
            if self._migration_requires_check and not self._migration_verified:
                return self.async_abort(reason="migration_verification_required")
            if (
                not self._migration_verified
                and self._requires_medeli_lace_proxy_teardown(data)
                and (
                    async_get_connect_lock(self.hass, data[CONF_ADDRESS]).proxy_disconnect_pending
                    or client_uses_esphome_proxy(getattr(self._migration_runtime(), "client", None))
                )
            ):
                # Some routes can be staged without a probe. Release the old
                # proxy link without opening an extra connection to the new route.
                try:
                    async with self._migration_transport_operation(staged=data):
                        pass
                except BedNotConnectedError as err:
                    if err.translation_key != "setup_connection_still_connected":
                        raise
                    return self.async_abort(reason=err.translation_key)
            data = dict(data)
            if data.get(CONF_BED_TYPE) != self._migration.data.get(CONF_BED_TYPE):
                # The running bed type's own settings must not steer the final
                # one, such as a VMAT app's connection timeout.
                AdjustableBedOptionsFlow._remove_irrelevant_bed_settings(
                    data, data[CONF_BED_TYPE]
                )
            self._pending_entry = data
            if (pair_step := await self._async_continue_pair(data)) is not None:
                return pair_step
            return await self._async_show_migration_confirm()
        if not support_selection_valid(self.hass, data):
            return self.async_abort(reason="linak_support_unavailable")
        self._record_selected_app_intent(data)
        if data.get(CONF_BED_TYPE) == BED_TYPE_SVANE:
            data.update(_svane_fixed_settings(data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO)))
        return self.async_create_entry(title=title, data=data)

    def _record_selected_app_intent(self, data: dict[str, Any]) -> None:
        """Apply process-local app intent only once the saved selection is accepted."""
        if data.get(CONF_BED_TYPE) == BED_TYPE_VIBRADORM_APP:
            from .beds.vibradorm.app_state import (
                clear_vibradorm_app_session_intent,
                mark_vibradorm_app_selection,
            )

            if (
                data.get(CONF_VIBRADORM_RESTORED, False)
                or data.get(CONF_VIBRADORM_APP_PROFILE) in VIBRADORM_NORDIC_APPS
            ):
                clear_vibradorm_app_session_intent(self.hass, data[CONF_ADDRESS])
            else:
                control = data[CONF_VIBRADORM_CONTROL_TYPE]
                mark_vibradorm_app_selection(
                    self.hass,
                    data[CONF_ADDRESS],
                    app_profile=data[CONF_VIBRADORM_APP_PROFILE],
                    control_type="other" if control == "other" else int(control),
                    remembered_floor_default=data.get(CONF_VIBRADORM_FLOOR_DEFAULT, 6),
                )

    async def _finish_with_verify(self, entry_data: dict[str, Any], title: str) -> ConfigFlowResult:
        """Stash the finalized entry and route through the verify_connection step.

        Skips the verify step (creating the entry directly) when no connectable
        scanner is available to probe through, or for one-connection pairing-window
        beds whose single connection must be left for setup (issue #385). Standard
        Octo must verify PIN requirements even when no scanner is available yet.
        """
        if entry_data.get(CONF_BED_TYPE) == BED_TYPE_SVANE:
            entry_data.update(
                _svane_fixed_settings(entry_data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO))
            )
        if entry_data.get(CONF_BED_TYPE) == BED_TYPE_OKIN_RF_ECO_BT:
            from .beds.furnimove.repair import CONF_STAIRCASE_LAYOUT_CONFIRMED

            entry_data[CONF_STAIRCASE_LAYOUT_CONFIRMED] = True
            entry_data[CONF_MOTOR_COUNT] = 1
        if entry_data.get(CONF_BED_TYPE) == BED_TYPE_FURNIMOVE:
            from .beds.furnimove.profiles import FURNIMOVE_PROFILES

            if entry_data.get(CONF_FURNIMOVE_REMOTE) not in FURNIMOVE_PROFILES:
                self._manual_data = entry_data
                self._manual_data[CONF_NAME] = title
                return await self.async_step_profile_questions()
        if self._final_settings_pending:
            # An app step that finishes by itself still asks the bed's settings first.
            self._manual_data = entry_data
            return await self._async_new_bed_settings("verify")
        address = entry_data.get(CONF_ADDRESS)
        dandy_home = entry_data.get(CONF_BED_TYPE) == BED_TYPE_DANDY_HOME
        if dandy_home:
            await async_import_modules(self.hass, "profiles.dandy_home")
            from .profiles.dandy_home import confirmed_address

            if not confirmed_address(address, entry_data.get(CONF_DANDY_HOME_CONFIRMED_ADDRESS)):
                return self.async_abort(reason="dandy_home_confirmation_required")
        okin_gateway = entry_data.get(CONF_BED_TYPE) in OKIN_GATEWAY_APP_TYPES
        if okin_gateway:
            from .profiles.okin_gateway_apps import receiver_confirmation

            variant = entry_data.get(CONF_PROTOCOL_VARIANT)
            if (
                not isinstance(address, str)
                or not is_valid_mac_address(address)
                or not isinstance(variant, str)
                or not is_valid_variant_for_bed_type(entry_data[CONF_BED_TYPE], variant)
            ):
                return self.async_abort(reason="okin_gateway_receiver")
            if self._okin_gateway_confirmation != receiver_confirmation(
                entry_data[CONF_BED_TYPE], variant, address
            ):
                self._manual_data = entry_data
                self._pending_title = title
                return await self.async_step_okin_gateway_confirm()
        if entry_data.get(CONF_BED_TYPE) == BED_TYPE_SMARTLIFE and self._smartlife_confirmation != (
            address, entry_data.get(CONF_PRODUCT_TYPE)
        ):
            self._manual_data = entry_data
            self._pending_title = title
            return await self.async_step_smartlife_register()
        hastens = entry_data.get(CONF_BED_TYPE) == BED_TYPE_HASTENS
        if hastens and self._hastens_confirmation != (address, entry_data.get(CONF_PROTOCOL_VARIANT)):
            self._manual_data = entry_data
            self._pending_title = title
            return await self.async_step_hastens_confirm()
        bed_type = entry_data.get(CONF_BED_TYPE)
        emons = bed_type == BED_TYPE_EMONS
        iflex = bed_type in _OKIN_5A_RECEIVER_KEYS
        if iflex and (address is None or (bed_type, address) != self._iflex_confirmation):
            self._manual_data = entry_data
            self._pending_title = title
            return await self._async_confirm_iflex_receiver(bed_type, None)
        is_svenson = svenson.is_route(bed_type, entry_data.get(CONF_PROTOCOL_VARIANT))
        is_five_star = cheers.is_five_star(bed_type, entry_data.get(CONF_PROTOCOL_VARIANT))
        is_purple = _is_purple_smart_base(entry_data)
        needs_live_check = (
            is_svenson or is_five_star or is_purple or dandy_home or okin_gateway or hastens or emons or iflex
            or _is_dr_oz(entry_data) or _is_garvee(entry_data) or _is_checked_ore(entry_data)
            or _is_dreamotion_108(entry_data)
        ) or (
            entry_data.get(CONF_BED_TYPE) == BED_TYPE_OCTO
            and entry_data.get(CONF_PROTOCOL_VARIANT) != OCTO_VARIANT_STAR2
        ) or entry_data.get(CONF_PROTOCOL_VARIANT) == DORSAL_ROOMI_S655_PLUS or (
            entry_data.get(CONF_BED_TYPE) in (
                *VERIFIED_A8RM_APPS, *SONIC_RECEIVER_TYPES, BED_TYPE_QMS_TRIMIX,
                BED_TYPE_AMINACH_CONTROL, BED_TYPE_BANVILLE, BED_TYPE_BEYOSA,
                BED_TYPE_DEWERT_SMART_REMOTE, *LOWRIDER_CODEC_BED_TYPES, BED_TYPE_LUNA, BED_TYPE_AI_MATTRESS, BED_TYPE_SENSAI,
                BED_TYPE_COMFORTBASE_ORE, BED_TYPE_DAUPHIN, BED_TYPE_DUROFLEX_WAVE, *JIECANG_MOTION_APPS,
                BED_TYPE_HILDING_ANDERS,
                BED_TYPE_EASY_REST, BED_TYPE_ERGO_WELLNESS, BED_TYPE_ERGOMOTION_SYNC, BED_TYPE_HARLEQUIN,
                BED_TYPE_JD_JINGZAO,
                BED_TYPE_LATTOFLEX, BED_TYPE_MATTRESS1ST, *_MEDELI_LACE_TYPES, BED_TYPE_MLILY_CLASSIC, BED_TYPE_MOVITA, BED_TYPE_MPE_V2,
                BED_TYPE_AEROFLEX, *OKIN_KEY_REMOTE_BED_TYPES, BED_TYPE_FLEXX_LINK,
                BED_TYPE_MORPHEUS, BED_TYPE_ORTHO_TITAN_10, BED_TYPE_SMARTLIFE, BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES, BED_TYPE_STAREEP, BED_TYPE_TSI_RFP,
                BED_TYPE_ZINUS,
                BED_TYPE_ADJUSTABLE_LIFT_BED, BED_TYPE_AEROFLEX_BED, BED_TYPE_CHEERS_SMART_BUTLER, BED_TYPE_LP_COMFORT, *MOTECK_ADAPTER_BED_TYPES, BED_TYPE_SECRET_MOTIONBED,
                BED_TYPE_SOFTIDE_335, *_ROLE_CHECK_TYPES,
                BED_TYPE_OKIN_REMOTE_BTS,
                BED_TYPE_SEALY_SMART_LIFE,
                *OKIN_LEGACY_REMOTE_BED_TYPES,
                *QUALIFIED_KEESON_RECEIVERS,
            )
        ) or (
            entry_data.get(CONF_BED_TYPE) in (BED_TYPE_AMBIENT, "roewa", BED_TYPE_SLEEPTONE)
            and self._verification_possible()
        ) or (
            bed_type == BED_TYPE_AXIS
            and (self._axis_requires_verification(entry_data) or self._verification_possible())
        ) or (
            bed_type in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS)
            and isinstance(address, str)
            and (bed_type, address.upper()) in self._avocado_disproved_addresses
        ) or (
            bed_type in YZM_BED_TYPES
            and isinstance(address, str)
            and (bed_type, address.upper()) in self._yzm_p1_disproved_addresses
        ) or (
            bed_type == BED_TYPE_JEROME_ADJUSTABLE_BASE
            and isinstance(address, str)
            and address.upper() in self._jerome_disproved_addresses
        ) or (
            entry_data.get(CONF_BED_TYPE) == BED_TYPE_EASYCTRL
            and isinstance(address, str)
            and address.upper() in self._easyctrl_disproved_addresses
        ) or (
            bed_type == BED_TYPE_GMCONTROL
            and isinstance(address, str)
            and address.upper() in self._gmcontrol_disproved_addresses
        ) or (
            richmat_blbm.is_route(bed_type, entry_data.get(CONF_PROTOCOL_VARIANT))
            and isinstance(address, str)
            and address.upper() in self._blbm_receiver_errors
        ) or (
            entry_data.get(CONF_BED_TYPE) in ORTHO_APP_BED_TYPES
            and isinstance(address, str)
            and address.upper() in self._ortho_falcon_disproved_addresses
        )
        if (
            not (
                okin_gateway or hastens or emons or iflex
                # Its motor base can have been added or removed, which only the bed knows.
                or bed_type == BED_TYPE_STAREEP
                and entry_data.get(CONF_PROTOCOL_VARIANT) in STAREEP_S3_MODELS
            )
            and self._migration is not None
            and self._resolves_to_saved_setup(entry_data)
        ):
            return await self._async_abort_unchanged()
        if bed_type == BED_TYPE_SLEEP_ASSIST_PRO:
            if self._migration is None:
                # Losing the adapter after Change app must not bypass a live rejection.
                needs_live_check = _sleep_assist_pro_receiver(entry_data) in self._sleep_assist_disproved
            else:
                matches = sleep_assist_pro_live_match(
                    self.hass, self._get_reconfigure_entry().entry_id, entry_data
                )
                if matches is False:
                    return self.async_abort(reason="migration_verification_required")
                if matches:
                    self._migration_verified = True
                    return await self._async_create_selected_app_entry(title=title, data=entry_data)
        if (
            self._migration is not None
            and not self._migration_requires_check
            and not needs_live_check
            # These profiles check the selected transport on the live link.
            and entry_data.get(CONF_BED_TYPE) not in (BED_TYPE_LEVA, BED_TYPE_STARCODE_ABM5_4)
            and not (
                entry_data.get(CONF_BED_TYPE) == BED_TYPE_VINDO and self._verification_possible()
            )
        ):
            return await self._async_create_selected_app_entry(title=title, data=entry_data)
        if not dandy_home and (
            (self._migration is None and not needs_live_check and not self._verification_possible())
            or _skips_setup_connection_probe(entry_data.get(CONF_BED_TYPE))
        ):
            return await self._async_create_selected_app_entry(title=title, data=entry_data)
        if is_purple or (
            is_svenson or is_five_star
            or bed_type in (
                BED_TYPE_AEROFLEX, BED_TYPE_AEROFLEX_BED, BED_TYPE_AXIS, BED_TYPE_ERGOMOTION_SYNC,
                BED_TYPE_MLILY_CLASSIC, BED_TYPE_ORTHO_TITAN_10,
            )
        ) and entry_data is not self._pending_entry:
            self._operation = None
        self._pending_entry = entry_data
        self._pending_title = title
        self._pin_form_shown = False
        if entry_data.get(CONF_BED_TYPE) == BED_TYPE_EASY_REST:
            self._async_start_probe_operation()
        return await self.async_step_setup_progress()

    async def async_step_okin_gateway_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirm stock-app control of this particular receiver and layout."""
        from .profiles.okin_gateway_apps import PROFILES, receiver_confirmation

        data = self._manual_data
        if data is None:
            return self.async_abort(reason="okin_gateway_receiver")
        app = PROFILES.get(data.get(CONF_BED_TYPE))
        address, variant = data.get(CONF_ADDRESS), data.get(CONF_PROTOCOL_VARIANT)
        if (
            app is None or not isinstance(address, str) or not is_valid_mac_address(address)
            or not isinstance(variant, str) or variant not in app.layouts
        ):
            return self.async_abort(reason="okin_gateway_receiver")
        if user_input is not None and user_input.get("confirm") is True:
            self._okin_gateway_confirmation = receiver_confirmation(
                data[CONF_BED_TYPE], variant, address
            )
            self._operation = None
            return await self._finish_with_verify(
                data, self._pending_title or data.get(CONF_NAME, "Adjustable Bed")
            )
        return self.async_show_form(
            step_id="okin_gateway_confirm",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            errors={"confirm": "okin_gateway_confirmation_required"} if user_input is not None else {},
            description_placeholders={
                "address": address, "app": app.name, "layout": app.layouts[variant].label,
            },
            last_step=False,
        )

    async def async_step_smartlife_register(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Use the registration once. The display name is never a matching signal."""
        from .profiles.smartlife import APPS, registration

        assert self._manual_data is not None
        data = self._manual_data
        address = data[CONF_ADDRESS]
        variant = data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO)
        errors = {}
        if user_input is not None:
            info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
            if info is None:
                info = self._discovery_info
            profile = None
            if info is not None and info.address.upper() == address.upper():
                name = advertised_local_name(info)
                if name is None:
                    name = info.device.name
                profile = registration(user_input["registration"], name, variant)
            if profile is None:
                errors["registration"] = "smartlife_registration"
            elif user_input.get("confirm") is not True:
                errors["confirm"] = "smartlife_confirm"
            else:
                self._smartlife_confirmation = (address, profile.key)
                data[CONF_PRODUCT_TYPE] = profile.key
                self._operation = None
                return await self._finish_with_verify(data, self._pending_title or data[CONF_NAME])
        return self.async_show_form(
            step_id="smartlife_register",
            data_schema=vol.Schema({
                vol.Required("registration"): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                vol.Required("confirm", default=False): bool,
            }),
            errors=errors, description_placeholders={
                "address": address, "app": APPS.get(variant, "KingKoil Smartlife"),
            }, last_step=False,
        )

    async def async_step_hastens_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirm the exact selected receiver already works with the stock app."""
        assert self._manual_data is not None
        data = self._manual_data
        address, model = data.get(CONF_ADDRESS), data.get(CONF_PROTOCOL_VARIANT)
        if (
            data.get(CONF_BED_TYPE) != BED_TYPE_HASTENS
            or not isinstance(address, str)
            or not is_valid_mac_address(address)
            or not isinstance(model, str)
            or not is_valid_variant_for_bed_type(BED_TYPE_HASTENS, model)
        ):
            return self.async_abort(reason="hastens_receiver_mismatch")
        if user_input is not None and user_input.get("confirm") is True:
            self._hastens_confirmation = (address, model)
            self._operation = None
            return await self._finish_with_verify(
                data, self._pending_title or data.get(CONF_NAME, "Adjustable Bed")
            )
        return self.async_show_form(
            step_id="hastens_confirm",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            errors={"confirm": "hastens_confirmation_required"} if user_input is not None else {},
            description_placeholders={"address": address, "model": model},
            last_step=False,
        )

    async def async_step_m_firm_900_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._async_confirm_iflex_receiver(BED_TYPE_M_FIRM_900, user_input)

    async def async_step_rize_contempo_iii_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._async_confirm_iflex_receiver(BED_TYPE_RIZE_CONTEMPO_III, user_input)

    async def async_step_rize_aviada_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Confirm that the chosen address belongs to the Aviada 2.5 app."""
        return await self._async_confirm_iflex_receiver(BED_TYPE_RIZE_AVIADA, user_input)

    async def async_step_rize_clarity_ii_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._async_confirm_iflex_receiver(BED_TYPE_RIZE_CLARITY_II, user_input)

    async def async_step_jerome_c3_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._async_confirm_iflex_receiver(BED_TYPE_JEROME_C3, user_input)

    async def async_step_power_bob_ultra_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._async_confirm_iflex_receiver(BED_TYPE_POWER_BOB_ULTRA, user_input)

    async def async_step_ifit_transformer_confirm(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self._async_confirm_iflex_receiver(BED_TYPE_IFIT_TRANSFORMER, user_input)

    async def _async_confirm_iflex_receiver(
        self, bed_type: str, user_input: dict[str, Any] | None,
    ) -> ConfigFlowResult:
        """Bind owner confirmation to the selected address and app."""
        data = self._manual_data
        address = data.get(CONF_ADDRESS) if data else None
        if (
            data is None
            or data.get(CONF_BED_TYPE) != bed_type
            or not isinstance(address, str)
            or not is_valid_mac_address(address)
        ):
            return self.async_abort(reason=_OKIN_5A_RECEIVER_KEYS[bed_type])
        if user_input is not None and user_input.get("confirm") is True:
            self._iflex_confirmation = (bed_type, address)
            self._operation = None
            return await self._finish_with_verify(
                data, self._pending_title or data.get(CONF_NAME, "Adjustable Bed")
            )
        step_id = f"{bed_type}_confirm"
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            errors={"confirm": step_id} if user_input is not None else {},
            description_placeholders={"address": address},
            last_step=False,
        )

    def _async_start_probe_operation(self) -> None:
        """Prepare the shared operation state for a capability probe."""
        assert self._pending_entry is not None
        address = self._pending_entry[CONF_ADDRESS]
        preferred = self._pending_entry.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO)
        self.async_begin_operation(
            name=self._pending_entry.get(CONF_NAME) or address,
            address=address,
            prediction=async_predict_path(self.hass, address, preferred),
            action=SetupAction.LOCATING,
            policy=ConnectionLifetimePolicy.ORDINARY,
            placeholders={
                "name": self._pending_entry.get(CONF_NAME) or address,
                "address": address,
            },
        )

    async def _async_probe_worker(self) -> OperationResult:
        assert self._pending_entry is not None
        try:
            async with self._migration_transport_operation():
                result = await self._async_probe_worker_reserved()
        except BedNotConnectedError as err:
            if err.translation_key != "setup_connection_still_connected":
                raise
            self._migration_verified = False
            return OperationResult(
                outcome=OperationOutcome.CONNECTION_FAILED,
                detail="setup_connection_still_connected",
                payload=CapabilityReport(disconnect_failed=True),
            )
        if self._migration is not None:
            self._migration_verified = result.succeeded
        return result

    async def _async_probe_worker_reserved(self) -> OperationResult:
        """Run the capability probe as a tracked background operation.

        Everything the client touches happens in this one task: the per-address
        connect lock is reentrant per ``asyncio.Task``, so splitting the connect
        and the disconnect across tasks would deadlock rather than re-enter.
        """
        assert self._pending_entry is not None
        pending = self._pending_entry
        starcode_transport = (
            _starcode_initial_transport(
                self._pending_entry,
                self._discovery_info.name if self._discovery_info is not None else None,
            )
            if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_STARCODE_ABM5_4
            else None
        )
        await self._async_import_endpoint_check(self._pending_entry)
        leva_profile = None
        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_LEVA:
            await async_import_modules(self.hass, "beds.leva")
            from .profiles.leva import selected_profile

            leva_profile = selected_profile(
                self._pending_entry.get(CONF_PRODUCT_TYPE),
                self._pending_entry.get(CONF_PROTOCOL_VARIANT),
            )
        receiver = QUALIFIED_KEESON_RECEIVERS.get(self._pending_entry.get(CONF_BED_TYPE, ""))
        report = await self._probe_capabilities(
            self._pending_entry[CONF_ADDRESS],
            self._pending_entry.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO),
            self._pending_entry.get(CONF_BED_TYPE),
            self._pending_entry.get(CONF_PROTOCOL_VARIANT),
            reporter=self.async_report_action,
            wait_progress=self.async_report_progress,
            path_reporter=self.async_report_path,
            client_tracker=self.async_track_client,
            product_type=self._pending_entry.get(CONF_PRODUCT_TYPE),
            **(
                {"sensai_name": self._pending_entry.get(CONF_BLE_DEVICE_NAME)}
                if self._pending_entry.get(CONF_BED_TYPE) in (BED_TYPE_AI_MATTRESS, BED_TYPE_SENSAI) else {}
            ),
            smartoffice_target=self._pending_entry.get(CONF_BLE_DEVICE_NAME, ""),
            **(
                {"sealy_smart_life_name": self._pending_entry.get(CONF_BLE_DEVICE_NAME)}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SEALY_SMART_LIFE else {}
            ),
            octo_pin=self._pending_entry.get(CONF_OCTO_PIN, ""),
            **(
                {"ibedflex_code": self._pending_entry.get(CONF_IBEDFLEX_USER_CODE)}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_IBEDFLEX else {}
            ),
            starcode_transport_selector=starcode_transport,
            neomotion_transport=(
                self._pending_entry.get(CONF_JIECANG_APP_TRANSPORT, "auto")
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_NEOMOTION else "auto"
            ),
            leva_profile=leva_profile,
            ergo_wellness_bed_id=self._pending_entry.get(CONF_ERGO_WELLNESS_BED_ID),
            qualified_keeson_confirmed=receiver is not None and receiver.is_confirmed(
                self._pending_entry, self._pending_entry[CONF_ADDRESS],
            ),
            **(
                {"comfortbase_ore_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_COMFORTBASE_ORE else {}
            ),
            **(
                {"lattoflex_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_LATTOFLEX else {}
            ),
            **(
                {"cheers_smart_butler_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_CHEERS_SMART_BUTLER else {}
            ),
            migration_check=self._migration_probe_check(),
            require_fresh_gatt=(
                _is_dr_oz(self._pending_entry)
                or self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX_BED
                or is_axisdrive(self._pending_entry)
                or (
                    self._migration is not None
                    and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_BEDTECH
                )
            ),
            svenson_layout=self._pending_entry.get(CONF_PRODUCT_TYPE),
            **(
                {"softide_335_name": self._pending_entry.get(CONF_BLE_DEVICE_NAME)}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SOFTIDE_335 else {}
            ),
            **(
                {"axis_device_id": self._pending_entry.get(CONF_BLE_DEVICE_NAME)}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AXIS else {}
            ),
            **(
                {"aeroflex_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX else {}
            ),
            **(
                {"adjustable_lift_bed_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ADJUSTABLE_LIFT_BED else {}
            ),
            **(
                {"qms_trimix_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_QMS_TRIMIX else {}
            ),
            **(
                {"emons_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_EMONS else {}
            ),
            **(
                {"hilding_anders_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_HILDING_ANDERS else {}
            ),
            **(
                {"jd_jingzao_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_JD_JINGZAO else {}
            ),
            **(
                {"smart_zone_model": self._pending_entry.get(CONF_PRODUCT_TYPE)}
                if self._pending_entry.get(CONF_BED_TYPE) in (BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES) else {}
            ),
            **(
                {"tsi_rfp_confirmed_address": self._pending_entry.get(CONF_TSI_RFP_RECEIVER)}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_TSI_RFP else {}
            ),
            **(
                {"morpheus_confirmed_address": self._pending_entry.get(CONF_MORPHEUS_RECEIVER)}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MORPHEUS else {}
            ),
            **(
                {
                    "stareep_confirmed_address": self._pending_entry.get(CONF_STAREEP_RECEIVER),
                    "stareep_app_profile": self._pending_entry.get(CONF_STAREEP_APP_PROFILE),
                }
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_STAREEP else {}
            ),
            **(
                {"mattress1st_selection": self._pending_entry}
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MATTRESS1ST else {}
            ),
        )
        if report.connected and report.medeli_lace_motor_count is not None:
            pending[CONF_MOTOR_COUNT] = report.medeli_lace_motor_count
        if report.connected and report.lattoflex_axis_mask is not None:
            capabilities = dict(self._pending_entry.get("capabilities") or {})
            capabilities[BED_TYPE_LATTOFLEX] = {"axis_mask": report.lattoflex_axis_mask}
            self._pending_entry["capabilities"] = capabilities
        if self._stareep_probe_valid(self._pending_entry, report):
            capabilities = dict(self._pending_entry.get("capabilities") or {})
            # Only a mattress without a motor base needs a note of its own.
            capabilities.pop(BED_TYPE_STAREEP, None)
            if not report.stareep_base:
                capabilities[BED_TYPE_STAREEP] = {"base": False}
            self._pending_entry.pop("capabilities", None)
            if capabilities:
                self._pending_entry["capabilities"] = capabilities
        if report.connected and report.smart_air_key is not None:
            self._pending_entry[CONF_BLE_DEVICE_NAME] = report.smart_air_key
        if report.connected and report.lp_comfort_product is not None:
            self._pending_entry[CONF_PRODUCT_TYPE] = report.lp_comfort_product
            capabilities = dict(self._pending_entry.get("capabilities") or {})
            capabilities[BED_TYPE_LP_COMFORT] = {"light_preview": report.lp_comfort_light_preview}
            self._pending_entry["capabilities"] = capabilities
        if report.starcode_transport_selector is not None:
            self._pending_entry[CONF_STARCODE_TRANSPORT_SELECTOR] = (
                report.starcode_transport_selector
            )
        if report.starcode_ble_device_name:
            self._pending_entry.setdefault(CONF_BLE_DEVICE_NAME, report.starcode_ble_device_name)
        if report.freshness is FreshnessStatus.DEVICE_UNRESOLVED:
            outcome = OperationOutcome.DEVICE_UNRESOLVED
        elif report.freshness is not None and report.freshness is not FreshnessStatus.FRESH:
            outcome = OperationOutcome.NOT_ADVERTISING
        elif (
            not report.connected
            or report.purple_receiver_valid is False
            or (self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX and not report.aeroflex_receiver_valid)
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_STAREEP
                and not self._stareep_probe_valid(self._pending_entry, report)
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AXIS
                and report.axis_verified_receiver is None
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ERGOMOTION_SYNC
                and (report.sync_verified_receiver is None or report.disconnect_failed)
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) in SONIC_RECEIVER_TYPES
                and not report.beyond_sleep_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_LP_COMFORT
                and report.lp_comfort_product is None
            )
            or (self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SMARTLIFE and not report.smartlife_verified)
            or (self._pending_entry.get(CONF_BED_TYPE) in (*LOWRIDER_CODEC_BED_TYPES, BED_TYPE_TSI_RFP) and report.writable_count != 1)
            or (self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MORPHEUS and not report.morpheus_receiver_valid)
            or (self._pending_entry.get(CONF_BED_TYPE) in MOTECK_ADAPTER_BED_TYPES and report.writable_count != 1)
            or (
                self._pending_entry.get(CONF_BED_TYPE) in OKIN_GATEWAY_APP_TYPES
                and not report.okin_gateway_receiver_valid
            )
            or report.roewa_profile_valid is False
            or (
                (iflex_bed_type := self._pending_entry.get(CONF_BED_TYPE)) in _OKIN_5A_RECEIVER_KEYS
                and report.iflex_verified_bed_type != iflex_bed_type
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MATTRESS1ST
                and not report.mattress1st_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_HASTENS
                and report.hastens_receiver_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_EMONS
                and not report.emons_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_HILDING_ANDERS
                and not report.hilding_anders_receiver_valid
            )
            or (
                svenson.is_route(
                    self._pending_entry.get(CONF_BED_TYPE), self._pending_entry.get(CONF_PROTOCOL_VARIANT),
                )
                and report.sven_transport_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DAUPHIN
                and not report.dauphin_receiver_valid
            )
            or report.leva_receiver_valid is False
            or report.alya_transport_valid is False
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_CHEERS_SMART_BUTLER
                and not report.cheers_smart_butler_gatt_valid
            )
            or report.secret_motionbed_gatt_valid is False
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DEWERT_SMART_REMOTE
                and not report.dewert_smart_remote_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SEALY_SMART_LIFE
                and report.sealy_smart_life_receiver is None
            )
            or report.starcode_transport_valid is False
            or report.avocado_transport_valid is False
            or report.jerome_writer_valid is False
            or report.avocado_refresh_incomplete
            or report.truemotion_transport_valid is False
            or ((report.atlas_lift_transport_valid is False or report.topcare_transport_valid is False) or report.comfort_bed_transport_valid is False or report.flexx_transport_valid is False)
            or report.cheers_smart_bed_writer_valid is False
            or report.nordic_ergo_transport_valid is False
            or report.langjue_receiver_valid is False
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MOVITA
                and report.movita_transport_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MLILY_CLASSIC
                and not report.mlily_classic_transport_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) in QUALIFIED_KEESON_RECEIVERS
                and report.qualified_keeson_receiver_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) in VERIFIED_A8RM_APPS
                and not report.a8rm_receiver_verified
            )
            or report.ergoguest_transport_valid is False
            or (
                self._migration is not None
                and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ERGOGUEST
                and report.ergoguest_transport_valid is not True
            )
            or report.ortho_falcon_transport_valid is False
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ORTHO_TITAN_10
                and report.ortho_titan_10_address != self._pending_entry[CONF_ADDRESS]
            )
            or (
                self._migration is not None
                and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_LANGJUE
                and report.langjue_receiver_valid is not True
            )
            or report.easyctrl_transport_valid is False
            or report.mattresspoint_uart_valid is False
            or report.gmcontrol_writer_valid is False
            or report.bedtech_transport_valid is False
            or report.yzm_p1_receiver_valid is False
            or (
                self._migration is not None
                and self._pending_entry.get(CONF_BED_TYPE) in YZM_BED_TYPES
                and report.yzm_p1_receiver_valid is not True
            )
            or (
                self._migration is not None
                and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_BEDTECH
                and report.bedtech_transport_valid is not True
            )
            or report.sleeptime_uart_valid is False
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SLEEPTONE
                and report.sleeptone_gatt_valid is not True
            )
            or report.calma_uart_valid is False
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DANDY_HOME
                and report.dandy_home_writer_valid is not True
            )
            or report.electrobed_transport_valid is False
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SOFTIDE_335
                and not report.softide_335_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_QMS_TRIMIX
                and not report.qms_trimix_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_COMFORTBASE_ORE
                and not report.comfortbase_ore_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_LATTOFLEX
                and report.lattoflex_axis_mask is None
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_JD_JINGZAO
                and not report.jd_jingzao_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MPE_V2
                and report.mpe_v2_receiver_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DUROFLEX_WAVE
                and report.duroflex_receiver_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) in JIECANG_MOTION_APPS
                and (not report.connected or report.writable_count != 1)
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_EASY_REST
                and not report.easy_rest_receiver_valid
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_BANVILLE
                and report.banville_receiver_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_HARLEQUIN
                and report.harlequin_receiver_valid is not True
            )
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AMBIENT
                and report.ambient_transport_valid is not True
            )
            or (_is_garvee(self._pending_entry) and not report.garvee_receiver_valid)
            or report.vindo_transport_valid is False
            or (
                # Reconfigure saves an AdjustableM5X4 only on a transport the
                # live link proved; an unresolved one fails the check.
                self._migration is not None
                and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_STARCODE_ABM5_4
                and report.starcode_transport_valid is not True
            )
        ):
            outcome = OperationOutcome.CONNECTION_FAILED
        elif report.octo_pin_status is OctoPinStatus.INCONCLUSIVE:
            outcome = OperationOutcome.PIN_VERIFICATION_INCONCLUSIVE
        elif (
            report.octo_pin_status in (OctoPinStatus.REQUIRED, OctoPinStatus.REJECTED)
            or report.ibedflex_code_status is CodeStatus.REFUSED
        ):
            outcome = OperationOutcome.AUTHENTICATION_FAILED
        else:
            outcome = OperationOutcome.SUCCESS
            if (verified := report.sync_verified_receiver) is not None:
                address, variant, name = verified
                if (
                    pending is self._pending_entry
                    and (address, variant) == (pending.get(CONF_ADDRESS), pending.get(CONF_PROTOCOL_VARIANT))
                    and name is not None and sync_app.receiver_prefix(name) is not None
                ):
                    saved = self._migration.data if self._migration is not None else {}
                    legacy_dock = sync_app.is_released_dock_mancini(saved, name)
                    retained_remote = (
                        saved.get(CONF_BED_TYPE) == BED_TYPE_ERGOMOTION_SYNC
                        and saved.get(CONF_PROTOCOL_VARIANT) == variant
                    ) or (legacy_dock and variant == "mancini")
                    initialize_name = (
                        self._migration is None
                        or sync_app.receiver_prefix(pending.get(CONF_BLE_DEVICE_NAME)) is None
                    )
                    if initialize_name and variant not in sync_app.route_choices(name) and not retained_remote:
                        report.sync_remote_mismatch = name
                        outcome = OperationOutcome.CONNECTION_FAILED
                    elif initialize_name or legacy_dock:
                        pending[CONF_BLE_DEVICE_NAME] = name
        return OperationResult(
            outcome=outcome,
            detail=report.error,
            path=report.actual_path or report.predicted_path,
            payload=report,
        )

    async def async_step_setup_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Run connection and PIN checks behind a live progress view.

        Without this the form the user just submitted sits there frozen for as
        long as the BLE stack takes, which is indistinguishable from a hang
        (issue #457).
        """
        assert self._pending_entry is not None
        if self._operation is None:
            self._async_start_probe_operation()
        return await self.async_run_operation_step(
            # A guided change shows its own checklist: nothing is saved yet.
            step_id="migration_check" if self._migration is not None else "setup_progress",
            worker=self._async_probe_worker,
            next_step_id=(
                "verify_octo_pin"
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_OCTO
                and self._pending_entry.get(CONF_PROTOCOL_VARIANT) != OCTO_VARIANT_STAR2
                else "verify_ibedflex_code"
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_IBEDFLEX
                else "verify_connection"
            ),
            description_placeholders=self._migration_check_placeholders(self._pending_entry),
        )

    async def async_step_migration_check(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Check a guided change's staged route behind its checklist."""
        return await self.async_step_setup_progress(user_input)

    def _migration_check_placeholders(self, staged: Mapping[str, Any]) -> dict[str, str]:
        """Name the staged route on a guided change's check screens."""
        if self._migration is None:
            return {}
        return {"selection": self._migration_selection_label(staged)}

    async def _async_show_migration_failure(
        self,
        origin: Literal["verify_connection", "pairing_result"],
        detail: str,
        errors: dict[str, str] | None = None,
    ) -> ConfigFlowResult:
        """Say that a failed guided-change check saved nothing, then offer Try again or Keep."""
        staged = self._pending_entry if origin == "verify_connection" else self._manual_data
        assert staged is not None
        self._migration_failed_from = origin
        return self.async_show_form(
            step_id="migration_check_failed",
            data_schema=vol.Schema(
                {
                    vol.Required("action", default="retry"): SelectSelector(
                        SelectSelectorConfig(
                            options=["retry", "keep"],
                            translation_key="migration_check_action",
                            mode=SelectSelectorMode.LIST,
                        )
                    )
                }
            ),
            errors=errors or {},
            description_placeholders={
                "name": staged.get(CONF_NAME) or staged[CONF_ADDRESS],
                "detail": detail,
            },
        )

    async def async_step_migration_check_failed(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Hand Try again or Keep back to the result step whose check failed."""
        if self._migration_failed_from == "pairing_result":
            return await self.async_step_pairing_result(user_input)
        return await self.async_step_verify_connection(user_input)

    async def _migration_probe_failure(self, report: CapabilityReport | None) -> str:
        """Explain why a guided change's connection check did not pass."""
        assert self._pending_entry is not None
        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ERGOMOTION_SYNC and report is not None:
            return report.error or await self._format_capabilities(report)
        if report is not None and report.richmat_blbm_receiver_error is not None:
            return await self._format_capabilities(report)
        if report is not None and report.smartrest_backend_error is not None:
            return await self._smartrest_backend_failure(report.smartrest_backend_error)
        if report is not None and (key := report.hilding_anders_receiver_error) is not None:
            return await _async_translation(
                self.hass, "exceptions", f"{key}.message", report.error or "",
            )
        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_JD_JINGZAO:
            return await self._jd_jingzao_failure_reason(report)
        if (
            self._pending_entry.get(CONF_BED_TYPE) in (
                *OKIN_KEY_REMOTE_BED_TYPES, BED_TYPE_MORPHEUS, BED_TYPE_SMARTLIFE, BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES, BED_TYPE_TSI_RFP,
            )
            and report is not None
        ):
            return await self._format_capabilities(report)
        if (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_RIZE_AVIADA
            and report is not None
            and (error := report.iflex_receiver_error) is not None
        ):
            return await _async_translation(
                self.hass, "exceptions", f"{error}.message", report.error or ""
            )
        if report is not None and report.error and _is_dr_oz(self._pending_entry):
            return await self._dr_oz_probe_error(report)
        if report is not None and report.moteck_tba5_error is not None:
            return await self._format_capabilities(report)
        if report is not None and report.error and (
            report.ergoguest_transport_valid is False
            or report.bedtech_transport_valid is False
            or report.yzm_p1_receiver_valid is False
            or report.sleeptone_gatt_valid is False
            or self._pending_entry.get(CONF_BED_TYPE) in (
                BED_TYPE_QMS_TRIMIX, BED_TYPE_ADJUSTABLE_LIFT_BED,
                BED_TYPE_COMFORTBASE_ORE, BED_TYPE_LATTOFLEX, BED_TYPE_LUFFABENZPRO3, BED_TYPE_OKIN_COWAY,
                BED_TYPE_MLILY_CLASSIC, BED_TYPE_SEALY_SMART_LIFE, BED_TYPE_SHERWOOD, BED_TYPE_TEMPUR_CHINA,
                *VERIFIED_A8RM_APPS,
                BED_TYPE_OKIN_REMOTE_BTS, *OKIN_LEGACY_REMOTE_BED_TYPES, *_ROLE_CHECK_TYPES,
            )
            and report.freshness is FreshnessStatus.FRESH
        ):
            return report.error
        if report is not None and report.freshness is FreshnessStatus.DEVICE_UNRESOLVED:
            key, default = (
                "unresolved",
                "**{name}** is advertising, but Home Assistant couldn't open a connection "
                "to it just now. This is usually momentary.",
            )
        elif report is not None and report.freshness not in (None, FreshnessStatus.FRESH):
            key, default = (
                "not_advertising",
                "**{name}** hasn't advertised recently, so no connection was attempted. "
                "Wake it with its remote, or move it closer to an adapter or proxy.",
            )
        else:
            key, default = (
                "failed",
                "The check couldn't confirm that **{name}** works with **{selection}**: "
                "the connection failed, or the receiver doesn't offer what "
                "{selection} needs.",
            )
        text = await _async_translation(
            self.hass,
            "config",
            f"step.migration_check_failed.data_description.reason_{key}",
            default,
        )
        return text.format(
            name=self._pending_entry.get(CONF_NAME) or self._pending_entry[CONF_ADDRESS],
            selection=self._migration_selection_label(self._pending_entry),
        )

    async def _smartrest_backend_failure(self, error: SmartrestManagementBackendError) -> str:
        return await _async_translation(
            self.hass, "exceptions", f"{error.translation_key}.message", str(error)
        )

    async def _jd_jingzao_failure_reason(self, report: CapabilityReport | None) -> str:
        """Explain why the required receiver check could not finish."""
        from .errors import BedNotConnectedError

        if report is not None and (error := report.jd_jingzao_error) is not None:
            return await _async_translation(
                self.hass, "exceptions", f"{error}.message", str(BedNotConnectedError(error))
            )
        freshness = report.freshness if report is not None else None
        if freshness is FreshnessStatus.DEVICE_UNRESOLVED:
            key = "receiver_unreachable"
            fallback = "The receiver is advertising, but Home Assistant couldn't open a Bluetooth connection."
        elif freshness not in (None, FreshnessStatus.FRESH):
            key = "receiver_not_advertising"
            fallback = "Wake the bed with its remote, or move it closer to a Bluetooth adapter or proxy."
        else:
            key = "receiver_connection_failed"
            fallback = "Home Assistant couldn't verify the selected receiver. Close the bed's app and make sure the receiver is in Bluetooth range."
        return await self._get_config_translation(
            f"step.retry_jd_jingzao_receiver.data_description.{key}", fallback
        )

    async def _probe_capabilities(
        self,
        address: str,
        preferred_adapter: str | None,
        bed_type: str | None,
        protocol_variant: str | None = None,
        *,
        reporter: Callable[[SetupAction], None] | None = None,
        wait_progress: Callable[[float], None] | None = None,
        path_reporter: Callable[[ConnectionPath | None], None] | None = None,
        client_tracker: Callable[[BleakClient | None], None] | None = None,
        octo_pin: str = "",
        ibedflex_code: str | None = None,
        starcode_transport_selector: str | None = None,
        leva_profile: LevaProfile | None = None,
        ergo_wellness_bed_id: str | None = None,
        qualified_keeson_confirmed: bool = False,
        hilding_anders_selection: Mapping[str, object] | None = None,
        migration_check: Callable[[BleakClient], None] | None = None,
        require_fresh_gatt: bool = False,
        product_type: object = None,
        jd_jingzao_selection: Mapping[str, Any] | None = None,
        comfortbase_ore_selection: Mapping[str, object] | None = None,
        qms_trimix_selection: Mapping[str, object] | None = None,
        softide_335_name: object = None,
        adjustable_lift_bed_selection: Mapping[str, object] | None = None,
        lattoflex_selection: Mapping[str, object] | None = None,
        axis_device_id: object = None,
        emons_selection: Mapping[str, Any] | None = None,
        smart_zone_model: object = None,
        tsi_rfp_confirmed_address: object = None,
        morpheus_confirmed_address: object = None,
        neomotion_transport: str = "auto",
        aeroflex_selection: Mapping[str, object] | None = None,
        stareep_confirmed_address: object = None,
        stareep_app_profile: object = None,
        mattress1st_selection: Mapping[str, Any] | None = None,
        sensai_name: object = None,
        smartoffice_target: str = "",
        sealy_smart_life_name: object = None,
        svenson_layout: str | None = None,
        cheers_smart_butler_selection: Mapping[str, object] | None = None,
    ) -> CapabilityReport:
        """Connect once and report device information and Octo PIN acceptance.

        This never moves the bed. It selects an adapter,
        establishes a connection, discovers GATT services, and reads the standard
        Device Information service, then checks application PIN access for Octo.
        It always disconnects in ``finally`` so the
        coordinator can take the bed's single BLE connection afterwards, and it
        never raises: any failure is captured in ``report.error`` so setup stays
        non-blocking.

        Before connecting it checks that the bed has actually advertised
        recently. Without that check a bed that is asleep or unplugged still
        looks present in Home Assistant's history, and the probe burns its whole
        timeout producing a failure that reads like a pairing problem (#458).

        ``reporter`` receives the current phase so a progress view can name what
        is happening. ``wait_progress`` drives the numeric bar, and is passed
        only to the advertisement wait: that is the one step whose duration is
        known in advance, so it is the only one where a percentage is honest.
        ``path_reporter`` is called the moment the routed transport is known, so
        the progress view can name it while the probe is still running.
        ``client_tracker`` is handed the live client so a cancelled flow can
        still close it: the disconnect below is an ordinary await and can be
        interrupted, and a link left open holds the bed's only connection.
        """
        from bleak import BleakClient
        from bleak.exc import BleakError
        from bleak_retry_connector import (
            BleakAbortedError,
            BleakOutOfConnectionSlotsError,
            establish_connection,
        )

        from .errors import BedNotConnectedError

        def _report(action: SetupAction) -> None:
            if reporter is not None:
                reporter(action)

        has_position_feedback = bed_type_has_position_feedback(bed_type, protocol_variant)
        report = CapabilityReport(position_feedback=has_position_feedback)
        is_qms_trimix = bed_type == BED_TYPE_QMS_TRIMIX
        is_softide_335 = bed_type == BED_TYPE_SOFTIDE_335
        is_adjustable_lift_bed = bed_type == BED_TYPE_ADJUSTABLE_LIFT_BED
        is_lattoflex = bed_type == BED_TYPE_LATTOFLEX
        is_luna = bed_type == BED_TYPE_LUNA
        is_comfortbase_ore = bed_type == BED_TYPE_COMFORTBASE_ORE
        is_jingzao = bed_type == BED_TYPE_JD_JINGZAO
        iflex_bed_type = bed_type or ""
        iflex_receiver = _OKIN_5A_RECEIVER_KEYS.get(iflex_bed_type)
        strict_iflex = iflex_bed_type in STRICT_IFLEX_RECEIVER_TYPES
        is_rize_aviada = bed_type == BED_TYPE_RIZE_AVIADA
        strict_receiver = strict_iflex or is_rize_aviada
        is_hilding_anders = bed_type == BED_TYPE_HILDING_ANDERS
        is_dauphin = bed_type == BED_TYPE_DAUPHIN
        is_mattress1st = bed_type == BED_TYPE_MATTRESS1ST
        is_blbm = richmat_blbm.is_route(bed_type, protocol_variant)
        is_titan_10 = bed_type == BED_TYPE_ORTHO_TITAN_10
        is_okin_key_remote = bed_type in OKIN_KEY_REMOTE_BED_TYPES
        aireloom = bed_type == BED_TYPE_AIRELOOM_REMOTE
        is_aeroflex = bed_type == BED_TYPE_AEROFLEX
        is_smartlife = bed_type == BED_TYPE_SMARTLIFE
        is_smart_air = bed_type == BED_TYPE_SMART_AIR_BED
        is_pv20 = bed_type in PV20_BED_TYPES
        pump = None
        is_tsi_rfp = bed_type == BED_TYPE_TSI_RFP
        is_morpheus = bed_type == BED_TYPE_MORPHEUS
        is_stareep = bed_type == BED_TYPE_STAREEP
        is_zinus = bed_type == BED_TYPE_ZINUS
        is_checked_ore = bed_type == BED_TYPE_KEESON and protocol_variant in ORE_CHECKED_VARIANTS
        purple_variant = protocol_variant if (
            bed_type == BED_TYPE_KEESON and protocol_variant is not None
            and protocol_variant in PURPLE_SMART_BASE_CHOICES
        ) else None
        if purple_variant is not None:
            report.purple_receiver_valid = False
        require_fresh_gatt = require_fresh_gatt or is_checked_ore or is_luna or is_blbm or bed_type in (
            BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS, *LOWRIDER_CODEC_BED_TYPES, BED_TYPE_AI_MATTRESS, BED_TYPE_SENSAI,
        )
        is_moteck_adapter = bed_type in MOTECK_ADAPTER_BED_TYPES
        is_cheers_smart_butler = bed_type == BED_TYPE_CHEERS_SMART_BUTLER
        is_motion_app = bed_type in JIECANG_MOTION_APPS
        motion_module = JIECANG_MOTION_APPS.get(bed_type or "", "")
        motion_address_error = f"{motion_module}_address"
        is_garvee = bed_type == BED_TYPE_RICHMAT_APP and protocol_variant == GARVEE_VARIANT
        is_lp_comfort = bed_type == BED_TYPE_LP_COMFORT
        is_okin_gateway = bed_type in OKIN_GATEWAY_APP_TYPES
        is_medeli_lace = bed_type in _MEDELI_LACE_TYPES
        is_svenson = svenson.is_route(bed_type, protocol_variant)
        is_five_star = cheers.is_five_star(bed_type, protocol_variant)
        five_star_add = is_five_star and not self._switching_back
        if is_five_star:
            report.cheers_smart_bed_writer_valid = False
        a8rm_app = VERIFIED_A8RM_APPS.get(bed_type)
        receiver = QUALIFIED_KEESON_RECEIVERS.get(bed_type or "")
        must_release_client = (
            migration_check is not None or a8rm_app is not None or is_jingzao or is_comfortbase_ore or iflex_receiver or is_svenson
            or is_hilding_anders
            or is_dauphin
            or is_lattoflex
            or is_qms_trimix
            or is_softide_335
            or is_adjustable_lift_bed
            or is_mattress1st
            or is_titan_10
            or is_aeroflex
            or is_smartlife
            or is_pv20
            or is_smart_air
            or is_tsi_rfp
            or is_morpheus
            or is_stareep
            or is_okin_key_remote
            or is_motion_app
            or bed_type == BED_TYPE_DEWERT_SMART_REMOTE
            or receiver is not None
            or purple_variant is not None
            or is_moteck_adapter
            or is_cheers_smart_butler
            or is_five_star
            or is_garvee
            or is_lp_comfort
            or is_okin_gateway
            or is_medeli_lace
            or bed_type in (
                BED_TYPE_AMINACH_CONTROL,
                BED_TYPE_BANVILLE,
                BED_TYPE_DUROFLEX_WAVE,
                BED_TYPE_EASY_REST,
                BED_TYPE_EMONS,
                BED_TYPE_ERGOMOTION_SYNC,
                BED_TYPE_FLEXX_LINK,
                *LOWRIDER_CODEC_BED_TYPES,
                BED_TYPE_MPE_V2,
                BED_TYPE_AI_MATTRESS,
                BED_TYPE_SENSAI,
                BED_TYPE_SLEEPTONE,
            )
        )
        if is_cheers_smart_butler:
            await async_import_modules(self.hass, "beds.cheers_smart_butler.transport")
            from .beds.cheers_smart_butler.transport import (
                require_selection as require_cheers_selection,
            )

            try:
                require_cheers_selection(address, cheers_smart_butler_selection or {})
            except BedNotConnectedError as error:
                report.error = str(error)
                return report
        if is_qms_trimix:
            await async_import_modules(self.hass, "beds.qms_trimix")
            from .beds.qms_trimix import require_selection as require_qms_trimix_selection

            try:
                require_qms_trimix_selection(qms_trimix_selection or {}, address)
            except BedNotConnectedError as error:
                report.error = str(error)
                return report
        lift_bed_name = None
        if is_adjustable_lift_bed:
            await async_import_modules(self.hass, "beds.bedgear.adjustable_lift_bed")
            from .profiles.adjustable_lift_bed import selected_name

            lift_bed_name = selected_name(adjustable_lift_bed_selection or {}, address)
            if lift_bed_name is None:
                report.error = str(BedNotConnectedError("adjustable_lift_bed_receiver"))
                return report
        if bed_type == BED_TYPE_AI_MATTRESS:
            await async_import_modules(self.hass, "beds.ai_mattress.transport")
        if bed_type == BED_TYPE_SENSAI:
            await async_import_modules(self.hass, "beds.sensai.transport")
        if is_luna:
            await async_import_modules(self.hass, "beds.luna.transport")
        if is_lattoflex:
            await async_import_modules(self.hass, "beds.vibradorm.lattoflex")
        softide_335_transport = None
        if is_softide_335:
            await async_import_modules(self.hass, "beds.sleep_assistant.softide_335_link")
            from .beds.sleep_assistant import softide_335_link as softide_335_transport
        if is_comfortbase_ore:
            await async_import_modules(self.hass, "beds.hestia.comfortbase_ore")
        if is_zinus and migration_check is None:
            report.error = str(BedNotConnectedError("zinus_receiver"))
            return report
        if is_okin_key_remote:
            await async_import_modules(self.hass, "beds.flex_remote.controller")
        if is_motion_app:
            await async_import_modules(self.hass, f"beds.jiecang.{motion_module}")
        if is_aeroflex and (
            not aeroflex_profile.valid_layout(aeroflex_selection or {})
            or not aeroflex_profile.confirmed_address(aeroflex_selection or {}, address)
        ):
            report.error = await _async_translation(
                self.hass, "exceptions", "aeroflex_receiver.message", "Confirm the selected Aeroflex receiver."
            )
            return report
        if is_smartlife:
            await async_import_modules(self.hass, "beds.smartlife.controller")
        if is_smart_air:
            await async_import_modules(self.hass, "beds.smart_air_bed.link")
        elif is_pv20:
            await async_import_modules(self.hass, "beds.smart_zone_bed")
        if is_tsi_rfp:
            await async_import_modules(self.hass, "beds.tsi_rfp")
            from .profiles.tsi_rfp import receiver_confirmed

            if not receiver_confirmed(address, tsi_rfp_confirmed_address):
                report.tsi_rfp_receiver_error = "tsi_rfp_receiver"
                return report
        if is_morpheus:
            await async_import_modules(self.hass, "beds.morpheus")
            from .profiles.morpheus import receiver_confirmed as morpheus_receiver_confirmed

            if not morpheus_receiver_confirmed(address, morpheus_confirmed_address):
                report.error = str(BedNotConnectedError("morpheus_receiver"))
                return report
        if is_stareep:
            from .profiles.stareep import receiver_confirmed

            if not receiver_confirmed(address, stareep_confirmed_address):
                report.error = await _async_translation(
                    self.hass, "exceptions", "stareep_model.message", "Confirm the Stareep receiver.",
                )
                return report
            await async_import_modules(self.hass, "beds.stareep.controller")
        if is_jingzao:
            await async_import_modules(self.hass, "beds.keeson.jd_jingzao")
            from .beds.keeson.jd_jingzao import validate_selection

            try:
                validate_selection(jd_jingzao_selection or {}, address)
            except BedNotConnectedError as error:
                report.jd_jingzao_error = error.translation_key
                report.error = str(error)
                return report
        if receiver is not None:
            report.qualified_keeson_receiver_valid = False
        if bed_type == BED_TYPE_STARCODE_ABM5_4:
            report.starcode_transport_selector = starcode_transport_selector

        prediction = async_predict_path(self.hass, address, preferred_adapter)
        report.predicted_path = prediction.chosen

        _report(SetupAction.LOCATING)
        is_power_bob = bed_type == BED_TYPE_POWER_BOB_ULTRA
        is_m_firm_900 = bed_type == BED_TYPE_M_FIRM_900
        route_kwargs: dict[str, Any] = {}
        lift_bed_gate = None
        mattress_gate = None
        if bed_type == BED_TYPE_AI_MATTRESS:
            from .beds.ai_mattress.transport import gate_receiver as gate_mattress

            mattress_gate = partial(gate_mattress, self.hass, address, sensai_name, preferred_adapter)
            route_kwargs["gate"] = mattress_gate
        if lift_bed_name is not None:
            from .beds.bedgear.adjustable_lift_bed import gate_receiver

            lift_bed_gate = partial(gate_receiver, self.hass, address, lift_bed_name, preferred_adapter)
            route_kwargs["gate"] = lift_bed_gate
        if is_m_firm_900:
            await async_import_modules(self.hass, "beds.rize_contempo_iii")
            from .beds.rize_contempo_iii import matches_iflex_name

            route_kwargs["raw_name_matches"] = matches_iflex_name
        source = (
            preferred_adapter
            if preferred_adapter
            and preferred_adapter != ADAPTER_AUTO
            and (is_m_firm_900 or is_power_bob or prediction.preferred_available)
            else None
        )
        power_bob_route = None
        tba5_routing = None
        probe_client_class = BleakClient
        if is_power_bob:
            await async_import_modules(self.hass, "beds.power_bob_ultra_connection")
            from .beds.power_bob_ultra_connection import PowerBobBleakClient, select_power_bob_route

            probe_client_class = PowerBobBleakClient
        elif is_moteck_adapter:
            await async_import_modules(self.hass, "beds.moteck_tba5.connection")
            from .beds.moteck_tba5.connection import MoteckTba5BleakClient, MoteckTba5Routing

            probe_client_class = MoteckTba5BleakClient
            tba5_routing = MoteckTba5Routing(self.hass, address, preferred_adapter)

        def power_bob_gate(
            excluded: set[str] | None = None,
        ) -> tuple[AdvertisementEvidence, BLEDevice | None]:
            nonlocal power_bob_route
            route = select_power_bob_route(self.hass, address, source, excluded=excluded)
            if route is None:
                status = FreshnessStatus.SOURCE_UNAVAILABLE if source else FreshnessStatus.MISSING
                return AdvertisementEvidence(status, source=source), None
            power_bob_route = route
            packet = route.packet
            selected = route.source
            return AdvertisementEvidence(
                FreshnessStatus.FRESH,
                age_seconds=packet.age_seconds,
                rssi=packet.rssi,
                source=selected,
                path=async_path_for_source(self.hass, selected, rssi=packet.rssi),
            ), packet.device

        def iflex_full_sources() -> set[str]:
            return {
                path.source for path in async_connection_paths(self.hass, address)
                if not path.can_connect
            }

        def iflex_alternative(excluded: set[str]) -> tuple[AdvertisementEvidence, BLEDevice | None]:
            if is_power_bob:
                return power_bob_gate(excluded)
            return async_gate_connection(
                self.hass, address, exclude_sources=excluded, **route_kwargs,
            )

        if is_smart_air:
            from .profiles import smart_air_bed

            saved = self._get_reconfigure_entry().data.get(CONF_ADDRESS, "") if self.source == "reconfigure" else ""

            def pump_gate() -> tuple[AdvertisementEvidence, BLEDevice | None]:
                packet, pump = async_gate_connection(self.hass, address, source=source, max_age=smart_air_bed.MAX_AGE)
                if not packet.is_fresh or pump is None:
                    return packet, None
                if not smart_air_bed.in_range(address, packet.rssi, saved=saved, strong=self._air_strong):
                    return dataclasses.replace(packet, status=FreshnessStatus.RSSI_INVALID), None
                return packet, pump

            route_kwargs["gate"] = pump_gate
        elif is_power_bob:
            route_kwargs["gate"] = power_bob_gate
        elif tba5_routing is not None:
            route_kwargs["gate"] = tba5_routing.gate
        elif softide_335_transport is not None:
            route_kwargs["gate"] = lambda: softide_335_transport.gate_receiver(
                self.hass, address, protocol_variant or "", softide_335_name, preferred_adapter,
            )
        if wait_progress is not None:
            # Give a bed that is merely between advertising intervals, or that
            # the user is walking over to wake, a chance before refusing.
            evidence, device = await async_wait_for_advertisement(
                self.hass,
                address,
                source=source,
                wait_timeout=_PROBE_ADVERTISEMENT_WAIT_SECONDS,
                on_progress=wait_progress,
                **route_kwargs,
            )
        elif is_power_bob:
            evidence, device = power_bob_gate()
        elif tba5_routing is not None:
            evidence, device = tba5_routing.gate()
        elif is_softide_335 or is_smart_air or bed_type == BED_TYPE_AI_MATTRESS:
            evidence, device = route_kwargs["gate"]()
        elif lift_bed_gate is not None:
            evidence, device = lift_bed_gate()
        else:
            evidence, device = async_gate_connection(
                self.hass, address, source=source, **route_kwargs,
            )
        auto_iflex = source is None and (is_m_firm_900 or is_power_bob)
        if auto_iflex and device is not None:
            full_sources = iflex_full_sources()
            if evidence.source in full_sources:
                alternate, available = iflex_alternative(full_sources)
                if available is not None:
                    evidence, device = alternate, available
        if bed_type == BED_TYPE_STARCODE_ABM5_4:
            from .beds.starcode.abm5_4_profiles import constructor_selector

            if device is not None and isinstance(device.name, str) and device.name:
                report.starcode_ble_device_name = device.name
                if report.starcode_transport_selector is None:
                    report.starcode_transport_selector = constructor_selector(device.name)
        report.freshness = evidence.status
        report.rssi = evidence.rssi
        if not evidence.is_fresh or device is None:
            # The gate reports an unresolvable device as its own status, so the
            # error key distinguishes "the bed is silent" from "we briefly lost
            # the handle to a bed that is advertising fine".
            report.error = evidence.error_key
            if is_adjustable_lift_bed:
                report.error = str(BedNotConnectedError("adjustable_lift_bed_receiver"))
            elif bed_type == BED_TYPE_AI_MATTRESS:
                report.error = str(BedNotConnectedError("ai_mattress_receiver"))
            _LOGGER.debug("Skipping the capability probe for %s: %s", address, evidence.status)
            return report
        if bed_type == BED_TYPE_SMART_MATTRESS_PRO and (
            self._pending_entry is None or migration_check is None
            or device.address.casefold() != address.casefold()
            or not device.name or device.name != self._pending_entry.get(CONF_BLE_DEVICE_NAME)
        ):
            report.error = str(BedNotConnectedError("smart_mattress_pro_gatt"))
            return report
        if is_smartlife and device.address.casefold() != address.casefold():
            return report
        if bed_type == BED_TYPE_TEC_MOON:
            if (error := TEC_MOON.refusal(async_last_advertised_name(self.hass, address))) is not None:
                report.error = await _async_translation(
                    self.hass, "exceptions", f"{error}.message", str(BedNotConnectedError(error)),
                )
                return report
        if bed_type == BED_TYPE_GMMOTORS_302:
            if device.address.casefold() != address.casefold():
                report.gmmotors_302_mismatch = ""
                return report
            if not gmmotors_302.matches_layout(device.name, protocol_variant or ""):
                report.gmmotors_302_mismatch = gmmotors_302.prefix_key(device.name)
                return report
        if is_smart_air:
            from .profiles import smart_air_bed

            if (
                device.address.casefold() != address.casefold() or not isinstance(smart_zone_model, str)
                or smart_air_bed.model(device.name) != smart_zone_model
            ):
                report.smart_zone_bed_error = "smart_air_bed_receiver"
                return report
        elif is_pv20:
            from .profiles import smart_zone_bed as pv20

            if bed_type == BED_TYPE_SAATVA_SOLAIRE:
                pump = pv20.SOLAIRE
                matches = (
                    isinstance(smart_zone_model, str) and smart_zone_model in pv20.SOLAIRE_LAYOUTS
                    and pv20.solaire_name(device.name)
                )
            else:
                pump = pv20.SMART_ZONE
                model = pv20.MODELS.get(smart_zone_model) if isinstance(smart_zone_model, str) else None
                matches = model is not None and model.accepts_name(device.name)
            if not matches or device.address.casefold() != address.casefold():
                report.smart_zone_bed_error = pump.receiver_error
                return report
        if is_power_bob and power_bob_route is None:
            report.error = "not_advertising"
            return report
        probe_options: dict[str, Any] = (
            {"power_bob_route": power_bob_route} if power_bob_route is not None else {}
        )
        if bed_type == BED_TYPE_AI_MATTRESS:
            from .beds.ai_mattress.transport import MattressBleakClient

            probe_client_class = MattressBleakClient
            probe_options["source"] = evidence.source
            report.predicted_path = evidence.path
        if tba5_routing is not None:
            probe_options["tba5_routing"] = tba5_routing
            report.predicted_path = evidence.path
        if is_titan_10 and device.address.casefold() != address.casefold():
            report.ortho_falcon_transport_valid = False
            report.error = str(BedNotConnectedError("ortho_titan_10_address"))
            return report

        report.device_found = True
        report.source = evidence.source or (prediction.chosen.source if prediction.chosen else None)
        report.via_proxy = bool(
            evidence.path is not None and evidence.path.transport is TransportClass.PROXY
        )
        calma_requires_revision = False
        if bed_type == BED_TYPE_CALMA:
            from .profiles.calma import alternate_receiver, receiver_name

            info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
            advertised_name = advertised_local_name(info) or (info.name if info else None)
            if route := alternate_receiver(receiver_name(advertised_name, device.name)):
                calma_requires_revision = route.needs_revision

        client: BleakClient | None = None
        confirm_probe_proxy = None
        m_firm_scanner = None
        lift_bed_route = None
        # Hold the address lock until the probe has fully released the client,
        # so its disconnect cannot abort a connect attempt started elsewhere.
        # Everything for this client's lifetime stays in this one task: the
        # address lock is reentrant per task, so a helper task would block
        # rather than re-enter.
        try:
            softide_335_route = None
            if softide_335_transport is not None:
                softide_335_route = softide_335_transport.ScannerRoute.require(
                    self.hass, address, protocol_variant or "", softide_335_name, evidence.source,
                )
                probe_client_class = softide_335_transport.Softide335BleakClient
                probe_options["softide_335_route"] = softide_335_route
                report.predicted_path = evidence.path
            connect_lock = async_get_connect_lock(self.hass, address)
            if is_moteck_adapter and connect_lock.proxy_disconnect_pending:
                await connect_lock.async_confirm_proxy_disconnect()
            if is_svenson and connect_lock.retained_setup_client is not None:
                try:
                    await connect_lock.async_release_setup_client()
                except Exception as err:
                    raise BedNotConnectedError("svenson_probe_release") from err
                if connect_lock.retained_setup_client is not None:
                    raise BedNotConnectedError("svenson_probe_release")
            async with connect_lock:
                try:
                    if is_five_star and (
                        device.address.upper() != address.upper()
                        or (five_star_add and not cheers.five_star_name(device.name))
                    ):
                        raise BedNotConnectedError("cheers_five_star_receiver")
                    if five_star_add:
                        await asyncio.sleep(cheers.ADD_CONNECT_MS / 1000)
                    if is_aeroflex:
                        await async_import_modules(self.hass, "beds.richmat.aeroflex_app")
                        from .beds.richmat.aeroflex_app import require_name

                        if device.address.upper() != address.upper():
                            raise BedNotConnectedError("aeroflex_receiver")
                        require_name(device.name)
                    if bed_type == BED_TYPE_HARLEQUIN:
                        report.harlequin_receiver_valid = False
                        if harlequin_receiver_advertisement(self.hass, address, protocol_variant) is None:
                            raise BedNotConnectedError("harlequin_receiver_mismatch")
                    if a8rm_app is not None:
                        await async_import_modules(self.hass, "beds.richmat.smart_base")
                        from .beds.richmat.smart_base import require_receiver

                        require_receiver(self.hass, address, a8rm_app, product_type)
                        if device.address.upper() != address.upper():
                            raise BedNotConnectedError(a8rm_app.receiver_error)
                    if iflex_receiver is not None:
                        if is_rize_aviada:
                            await async_import_modules(self.hass, "beds.rize_aviada")
                            from .beds.rize_aviada import (
                                require_receiver as require_aviada_receiver,
                            )

                            require_aviada_receiver(self.hass, address, source=source)
                        else:
                            await async_import_modules(self.hass, "beds.rize_contempo_iii")
                            from .beds.rize_contempo_iii import require_receiver

                            require_receiver(
                                self.hass, address, bed_type=iflex_bed_type, source=evidence.source,
                            )
                        if device.address.upper() != address.upper():
                            raise BedNotConnectedError(iflex_receiver)
                        if is_m_firm_900:
                            if evidence.source is None:
                                raise BedNotConnectedError(iflex_receiver)
                            await async_import_modules(self.hass, "beds.m_firm_900")
                            from .beds.m_firm_900 import MFirm900BleakClient

                            probe_client_class = MFirm900BleakClient
                            probe_options = {"hass": self.hass, "source": evidence.source}
                    if receiver is not None:
                        receiver.require_confirmation(qualified_keeson_confirmed)
                        receiver.require_candidate(self.hass, address)
                        if receiver.strict_path and device.address.upper() != address.upper():
                            raise BedNotConnectedError
                    if is_comfortbase_ore:
                        from .beds.hestia.comfortbase_ore import require_peer, require_selection

                        require_selection(comfortbase_ore_selection or {}, address)
                        require_peer(address, device.address)
                    if is_motion_app and device.address.casefold() != address.casefold():
                        raise BedNotConnectedError(motion_address_error)
                    if (is_tsi_rfp or is_zinus) and device.address.casefold() != address.casefold():
                        raise BedNotConnectedError("zinus_receiver" if is_zinus else "tsi_rfp_receiver")
                    if bed_type == BED_TYPE_EMONS:
                        await async_import_modules(self.hass, "beds.emons")
                        from .beds.emons import require_selection as require_emons_selection

                        require_emons_selection(emons_selection or {}, address, protocol_variant)
                        if device.address.upper() != address.upper():
                            raise BedNotConnectedError("emons_receiver")
                    if is_hilding_anders and (
                        not hilding_anders_confirms_address(hilding_anders_selection or {}, address)
                        or device.address.upper() != address.upper()
                    ):
                        raise BedNotConnectedError("hilding_anders_receiver")
                    if is_mattress1st:
                        await async_import_modules(self.hass, "beds.reverie.mattress1st")
                        from .beds.reverie import mattress1st

                        mattress1st.require_confirmation(mattress1st_selection or {}, address)
                        mattress1st.require_name(self.hass, address, evidence.source)
                        if device.address.upper() != address.upper():
                            raise BedNotConnectedError(mattress1st.RECEIVER_ERROR)
                    if is_lattoflex:
                        from .beds.vibradorm.lattoflex import (
                            require_receiver as require_lattoflex_receiver,
                        )

                        require_lattoflex_receiver(lattoflex_selection or {}, address, device.address)
                    if lift_bed_name is not None:
                        from .beds.bedgear.adjustable_lift_bed import (
                            LiftBedBleakClient,
                            LiftBedRoute,
                        )

                        lift_bed_route = LiftBedRoute.require(self.hass, address, lift_bed_name, evidence.source)
                        probe_client_class = LiftBedBleakClient
                        probe_options["lift_bed_route"] = lift_bed_route
                        report.predicted_path = evidence.path
                    _report(SetupAction.CONNECTING)
                    smartoffice_excluded: set[str] = set()
                    smartoffice_source: str | None = None

                    async def connect_probe(candidate: BLEDevice) -> BleakClient:
                        nonlocal smartoffice_source
                        client_class = probe_client_class
                        smartoffice_options: dict[str, Any] = {}
                        if bed_type == BED_TYPE_SMARTOFFICE:
                            from .beds.smartoffice_discovery import (
                                SmartOfficeBleakClient,
                                async_select_route,
                            )

                            route = await async_select_route(
                                self.hass, address, protocol_variant or "", smartoffice_target, preferred_adapter,
                                excluded=smartoffice_excluded,
                            )
                            if route is not None:
                                client_class = SmartOfficeBleakClient
                                candidate = route.require_device()
                                smartoffice_options["smartoffice_route"] = route
                                smartoffice_source = route.scanner.source
                                report.predicted_path = async_path_for_source(self.hass, smartoffice_source, rssi=route.rssi)
                        jerome_timeout = (
                            bed_traits(bed_type, protocol_variant).connection_timeout
                            if bed_type == BED_TYPE_JEROME_ADJUSTABLE_BASE else None
                        )
                        attempt = establish_connection(
                            client_class,
                            candidate,
                            address,
                            max_attempts=1,
                            timeout=(
                                STARCODE_APP_CONNECTION_TIMEOUT_SECONDS
                                if bed_type == BED_TYPE_STARCODE_ABM5_4
                                else jerome_timeout or _PROBE_TIMEOUT_SECONDS
                            ),
                            use_services_cache=not (
                                require_fresh_gatt or is_svenson or is_moteck_adapter or is_five_star
                                or is_cheers_smart_butler or is_garvee or is_lp_comfort
                            ) and bed_type not in (
                                BED_TYPE_AEROFLEX, BED_TYPE_AMINACH_CONTROL, BED_TYPE_AXIS, BED_TYPE_SOFTIDE_335,
                                "topcare", BED_TYPE_QMS_TRIMIX, BED_TYPE_ADJUSTABLE_LIFT_BED,
                                BED_TYPE_AMBIENT, BED_TYPE_ATLAS_LIFT, BED_TYPE_BANVILLE, BED_TYPE_CALMA,
                                *VERIFIED_A8RM_APPS, *SONIC_RECEIVER_TYPES, BED_TYPE_BEYOSA,
                                BED_TYPE_COMFORT_BED, *YZM_BED_TYPES,
                                BED_TYPE_DEWERT_SMART_REMOTE,
                                BED_TYPE_COMFORTBASE_ORE, BED_TYPE_DANDY_HOME, BED_TYPE_DAUPHIN,
                                BED_TYPE_DUNLOPILLO_OFFLINE, BED_TYPE_DUROFLEX_WAVE, BED_TYPE_EASY_REST, BED_TYPE_ELECTROBED,
                                BED_TYPE_EMONS, *OKIN_KEY_REMOTE_BED_TYPES, BED_TYPE_FLEXX_LINK, *JIECANG_MOTION_APPS,
                                BED_TYPE_FURNIMOVE, BED_TYPE_HARLEQUIN, BED_TYPE_HASTENS, BED_TYPE_HILDING_ANDERS, BED_TYPE_JD_JINGZAO, BED_TYPE_LATTOFLEX,
                                BED_TYPE_MATTRESS1ST, BED_TYPE_MLILY_CLASSIC, BED_TYPE_MOVITA, BED_TYPE_MPE_V2, BED_TYPE_SHUS, *_OKIN_5A_RECEIVER_KEYS,
                                BED_TYPE_OKIN_REMOTE_BTS, *OKIN_LEGACY_REMOTE_BED_TYPES,
                                *QUALIFIED_KEESON_RECEIVERS, *ORTHO_APP_BED_TYPES,
                                *OKIN_GATEWAY_APP_TYPES, BED_TYPE_MORPHEUS, BED_TYPE_SMARTLIFE, BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES, BED_TYPE_STAREEP, BED_TYPE_TSI_RFP, BED_TYPE_VINDO,
                                BED_TYPE_SEALY_SMART_LIFE, *_MEDELI_LACE_TYPES,
                                *_ROLE_CHECK_TYPES, BED_TYPE_ZINUS,
                            ),
                            **probe_options,
                            **smartoffice_options,
                        )
                        if jerome_timeout is None:
                            return await attempt
                        # The connector supplies a backend timeout of its own.
                        async with asyncio.timeout(jerome_timeout):
                            return await attempt

                    # A slot can disappear on the first connection or after
                    # clearing a proxy cache. Allow one other qualified scanner.
                    for attempt in range(2):
                        try:
                            client = await connect_probe(device)
                            if client_tracker is not None:
                                client_tracker(client)
                            if is_medeli_lace and (proxy := esphome_backend(client)) is not None:
                                confirm_probe_proxy = proxy_disconnect_confirmation(
                                    client, proxy,
                                    error_key="setup_connection_still_connected",
                                    timeout=_PROBE_TIMEOUT_SECONDS,
                                )
                            if mattress_gate is not None and (
                                cleared := await async_prepare_fresh_proxy_gatt(
                                    client, evidence.path, expected_peer=address, expected_source=evidence.source,
                                )
                            ) is not None:
                                previous = client
                                await previous.disconnect()
                                if previous.is_connected:
                                    raise BedNotConnectedError("fresh_gatt_proxy_cache")
                                client = None
                                if client_tracker is not None:
                                    client_tracker(None)
                                client = await connect_probe(device)
                                if client_tracker is not None:
                                    client_tracker(client)
                                require_fresh_proxy_reconnect(client, previous, cleared, expected_peer=address)
                            break
                        except (BleakOutOfConnectionSlotsError, SmartOfficeSlotUnavailable) as error:
                            if attempt or client is not None:
                                raise
                            rejected_source = error.source if isinstance(error, SmartOfficeSlotUnavailable) else smartoffice_source
                            if rejected_source is not None:
                                smartoffice_excluded.add(rejected_source)
                                continue
                            if evidence.source is None:
                                raise
                            if mattress_gate is not None:
                                alternate, available = mattress_gate(excluded={evidence.source})
                                report.predicted_path = alternate.path
                            elif auto_iflex:
                                alternate, available = iflex_alternative(iflex_full_sources() | {evidence.source})
                            else:
                                raise
                            if available is None or alternate.source is None:
                                raise
                            evidence, device = alternate, available
                            report.source, report.rssi = alternate.source, alternate.rssi
                            report.via_proxy = (
                                alternate.path is not None and alternate.path.transport is TransportClass.PROXY
                            )
                            if power_bob_route is not None:
                                probe_options["power_bob_route"] = power_bob_route
                            else:
                                probe_options["source"] = alternate.source
                    assert client is not None
                    report.connected = bool(client.is_connected)
                    if lift_bed_route is not None:
                        lift_bed_route.require_connected(client)
                    if power_bob_route is not None:
                        power_bob_route.require_connected(self.hass, client)
                    if strict_receiver and client.address.upper() != address.upper():
                        raise BedNotConnectedError(_OKIN_5A_RECEIVER_KEYS[iflex_bed_type])
                    if is_qms_trimix and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("qms_trimix_receiver")
                    if is_okin_gateway and client.address.upper() != address.upper():
                        raise BedNotConnectedError("okin_gateway_receiver")
                    if is_m_firm_900:
                        from .beds.rize_contempo_iii import require_m_firm_900_scanner

                        m_firm_scanner = require_m_firm_900_scanner(
                            self.hass, address, client, source=source,
                        )
                    if a8rm_app is not None and client.address.upper() != address.upper():
                        raise BedNotConnectedError(a8rm_app.receiver_error)
                    if bed_type == BED_TYPE_DUROFLEX_WAVE and client.address.casefold() != address.casefold():
                        report.error = str(BedNotConnectedError("duroflex_address"))
                        report.duroflex_receiver_valid = False
                        return report
                    # Record the real path straight after the connect, before
                    # anything else can fail: it is the only moment the routed
                    # source is known for *this* attempt.
                    actual_source = client_source(client)
                    if actual_source:
                        report.source = actual_source
                        report.actual_path = async_path_for_source(
                            self.hass,
                            actual_source,
                            # Only carry the measured signal over when the same
                            # scanner measured it.
                            rssi=(evidence.rssi if actual_source == evidence.source else None),
                        )
                        if report.actual_path is not None:
                            report.via_proxy = report.actual_path.transport is TransportClass.PROXY
                        if path_reporter is not None:
                            path_reporter(report.actual_path)
                    if is_comfortbase_ore and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("comfortbase_ore_peer")
                    if is_jingzao and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("jd_jingzao_address")
                    if receiver is not None:
                        receiver.require_peer(client, address)
                        if receiver.strict_path:
                            receiver.require_route(client, evidence.source)
                    if bed_type == BED_TYPE_EMONS and client.address.upper() != address.upper():
                        raise BedNotConnectedError("emons_receiver")
                    if is_hilding_anders and client.address.upper() != address.upper():
                        raise BedNotConnectedError("hilding_anders_receiver")
                    if is_mattress1st:
                        from .beds.reverie.mattress1st import require_selected_route

                        require_selected_route(client, evidence.source)
                        if not report.connected or client.address.upper() != address.upper():
                            raise BedNotConnectedError("mattress1st_receiver")
                    if is_titan_10 and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("ortho_titan_10_address")
                    if is_motion_app and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError(motion_address_error)
                    if (is_tsi_rfp or is_zinus) and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("zinus_receiver" if is_zinus else "tsi_rfp_receiver")
                    if bed_type == BED_TYPE_AEROFLEX_BED and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("aeroflex_peer")
                    axis_module = None
                    if bed_type == BED_TYPE_AXIS:
                        await async_import_modules(self.hass, "beds.keeson.axis")
                        from .beds.keeson import axis as axis_module

                        # Reject a known mismatch before touching the proxy's cache.
                        axis_module.require_transport(
                            self.hass, client, address, axis_device_id, allow_unknown_name=True,
                        )
                    if is_svenson and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("svenson_receiver")
                    if is_blbm:
                        if not client.is_connected:
                            raise BedNotConnectedError()
                        if client.address.casefold() != address.casefold():
                            raise BedNotConnectedError(richmat_blbm.RECEIVER_ERROR)
                    if is_cheers_smart_butler and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("cheers_smart_butler_gatt")
                    if bed_type == BED_TYPE_DEWERT_SMART_REMOTE and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError("dewert_smart_remote_receiver_mismatch")
                    if is_okin_key_remote and client.address.casefold() != address.casefold():
                        raise BedNotConnectedError(
                            "aireloom_key_channel" if aireloom else "flex_remote_key_channel"
                        )
                    softide_335_peer = None
                    if softide_335_route is not None and softide_335_transport is not None:
                        softide_335_route.require_connected(client)
                        softide_335_peer = softide_335_transport.require_peer(client, address)
                    verify_okin_peer = None
                    if bed_type == BED_TYPE_OKIN_REMOTE_BTS:
                        await async_import_modules(self.hass, "beds.okin_remote_bts")
                        from .beds.okin_remote_bts import require_peer as verify_okin_peer

                        verify_okin_peer(client, address)
                    if bed_type == BED_TYPE_DUNLOPILLO_OFFLINE:
                        await async_import_modules(self.hass, "beds.furnimove.dunlopillo")
                        from .beds.furnimove.dunlopillo import (
                            require_peer as require_dunlopillo_peer,
                        )

                        require_dunlopillo_peer(client, address)
                    if bed_type in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS):
                        # The first link may have stale handles. Confirm only the refreshed link.
                        report.avocado_refresh_incomplete = True
                        report.connected = False
                    if mattress_gate is None and (require_fresh_gatt or is_zinus or is_okin_key_remote or is_svenson or bed_type in (
                        BED_TYPE_ADJUSTABLE_LIFT_BED, BED_TYPE_AMINACH_CONTROL, BED_TYPE_AXIS,
                        BED_TYPE_BEYOSA, BED_TYPE_CHEERS_SMART_BUTLER, BED_TYPE_DEWERT_SMART_REMOTE,
                        BED_TYPE_DUNLOPILLO_OFFLINE, BED_TYPE_EMONS, BED_TYPE_HILDING_ANDERS,
                        BED_TYPE_MATTRESS1ST, BED_TYPE_MORPHEUS, BED_TYPE_OKIN_REMOTE_BTS, BED_TYPE_ORTHO_TITAN_10,
                        BED_TYPE_SMARTLIFE, BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES, BED_TYPE_SOFTIDE_335, BED_TYPE_STAREEP, BED_TYPE_TSI_RFP, *_ROLE_CHECK_TYPES,
                    )) and (
                        proxy_source := await async_prepare_fresh_proxy_gatt(
                            client,
                            report.actual_path or (
                                evidence.path
                                if (actual_source is None and not is_cheers_smart_butler) or is_okin_key_remote
                                else None
                            ),
                            expected_peer=address if is_okin_key_remote or is_blbm else None,
                            expected_source=evidence.source if is_okin_key_remote else None,
                        )
                    ) is not None:
                        if is_blbm:
                            # Keep setup blocked until the refreshed table passes the receiver check.
                            report.richmat_blbm_receiver_error = "fresh_gatt_proxy_cache"
                            device = require_fresh_proxy_device(self.hass, address, proxy_source)
                        if bed_type == BED_TYPE_AXIS:
                            # Keep setup blocked until fresh roles and identity are verified.
                            report.axis_receiver_error = "fresh_gatt_proxy_cache"
                            device = require_fresh_proxy_device(self.hass, address, proxy_source)
                        previous = client
                        await previous.disconnect()
                        if previous.is_connected:
                            raise BedNotConnectedError("fresh_gatt_proxy_cache")
                        if is_blbm:
                            client = None
                            if client_tracker is not None:
                                client_tracker(None)
                            client = await establish_connection(
                                FreshProxyBleakClient, device, address, max_attempts=1,
                                timeout=_PROBE_TIMEOUT_SECONDS, use_services_cache=False, source=proxy_source,
                            )
                        elif softide_335_route is not None or lift_bed_route is not None:
                            client = await connect_probe(device)
                        else:
                            client = await establish_connection(
                                BleakClient, device, address, max_attempts=1,
                                timeout=_PROBE_TIMEOUT_SECONDS, use_services_cache=False,
                            )
                        if client_tracker is not None:
                            client_tracker(client)
                        if is_mattress1st:
                            from .beds.reverie.mattress1st import require_selected_route

                            require_selected_route(client, proxy_source)
                        if verify_okin_peer is not None:
                            verify_okin_peer(client, address)
                        require_fresh_proxy_reconnect(
                            client, previous, proxy_source,
                            expected_peer=address if is_okin_key_remote or is_blbm else None,
                        )
                        if is_cheers_smart_butler and client.address.casefold() != address.casefold():
                            raise BedNotConnectedError("cheers_smart_butler_gatt")
                        if softide_335_route is not None and softide_335_transport is not None:
                            softide_335_route.require_connected(client)
                            softide_335_transport.require_proxy_peer(client, address, softide_335_peer)
                        if lift_bed_route is not None:
                            lift_bed_route.require_connected(client)
                        if is_titan_10 and client.address.casefold() != address.casefold():
                            raise BedNotConnectedError("ortho_titan_10_address")
                    if report.avocado_refresh_incomplete:
                        report.connected = bool(client.is_connected)
                        report.avocado_refresh_incomplete = False
                    if bed_type in (
                        *VERIFIED_A8RM_APPS, BED_TYPE_QMS_TRIMIX, BED_TYPE_COMFORTBASE_ORE,
                        BED_TYPE_DANDY_HOME, BED_TYPE_DUROFLEX_WAVE, BED_TYPE_EASY_REST, *JIECANG_MOTION_APPS,
                        BED_TYPE_HASTENS, BED_TYPE_JD_JINGZAO, BED_TYPE_LATTOFLEX, *MOTECK_ADAPTER_BED_TYPES,
                        BED_TYPE_MOVITA, BED_TYPE_MPE_V2, *OKIN_LEGACY_REMOTE_BED_TYPES,
                        *_OKIN_5A_RECEIVER_KEYS, *QUALIFIED_KEESON_RECEIVERS,
                        *OKIN_GATEWAY_APP_TYPES,
                    ) and (
                        client_uses_esphome_proxy(client)
                        or is_esphome_proxy_path(
                            report.actual_path or (
                                evidence.path if receiver is not None and receiver.strict_path else None
                            )
                        )
                        or (
                            strict_iflex and actual_source is None
                            and is_esphome_proxy_path(evidence.path)
                        )
                    ):
                        # ESPHome can reuse an old table regardless of the
                        # connector flag. Clear it on the admitted link, then
                        # require a new connection through the same proxy.
                        if is_jingzao:
                            report.jd_jingzao_error = "jd_jingzao_proxy_cache"
                        if m_firm_scanner is not None:
                            from .beds.rize_contempo_iii import require_m_firm_900_scanner

                            require_m_firm_900_scanner(
                                self.hass, address, client, expected_scanner=m_firm_scanner,
                            )
                        if not actual_source or not await async_clear_proxy_gatt_cache(
                            client, report.actual_path, require_device_clear=True,
                        ):
                            report.error = "Could not refresh the Bluetooth proxy's GATT services"
                            return report
                        if is_jingzao:
                            report.jd_jingzao_error = "jd_jingzao_proxy_reconnect"
                        previous = client
                        await client.disconnect()
                        if client.is_connected:
                            report.error = "Could not release the Bluetooth proxy connection"
                            return report
                        client = None
                        report.connected = False
                        if client_tracker is not None:
                            client_tracker(None)
                        if m_firm_scanner is not None:
                            from .beds.m_firm_900 import require_m_firm_900_device

                            device = require_m_firm_900_device(
                                self.hass, address, actual_source, expected_scanner=m_firm_scanner,
                            )
                            probe_options["source"] = actual_source
                            probe_options["expected_scanner"] = m_firm_scanner
                        client = await establish_connection(
                            probe_client_class,
                            device,
                            address,
                            max_attempts=1,
                            timeout=_PROBE_TIMEOUT_SECONDS,
                            use_services_cache=False,
                            **probe_options,
                        )
                        if client_tracker is not None:
                            client_tracker(client)
                        if m_firm_scanner is not None:
                            from .beds.rize_contempo_iii import require_m_firm_900_scanner

                            require_m_firm_900_scanner(
                                self.hass, address, client, expected_scanner=m_firm_scanner,
                            )
                        if strict_receiver or (receiver is not None and receiver.strict_path):
                            require_fresh_proxy_reconnect(client, previous, actual_source)
                        elif (
                            client_source(client) != actual_source
                            or not client_uses_esphome_proxy(client)
                        ):
                            report.error = "Bluetooth routed through a different proxy during verification"
                            return report
                        if power_bob_route is not None:
                            power_bob_route.require_connected(self.hass, client)
                        report.connected = bool(client.is_connected)
                        if not report.connected:
                            return report
                        if is_jingzao:
                            report.jd_jingzao_error = None
                    if receiver is not None:
                        _report(SetupAction.DISCOVERING_SERVICES)
                        if bed_type == BED_TYPE_TITAN_ENSO:
                            receiver.require_candidate(self.hass, address)
                        receiver.resolve_roles(client, address)
                        report.writable_count = 1
                        report.qualified_keeson_receiver_valid = True
                        return report
                    _report(SetupAction.DISCOVERING_SERVICES)
                    if purple_variant is not None:
                        await async_import_modules(self.hass, "beds.keeson.purple_smart_base")
                        from .beds.keeson.purple_smart_base import receiver_roles

                        receiver_roles(self.hass, client, purple_variant, address, device.name)
                        report.purple_receiver_valid = True
                        report.purple_verified_receiver = (address, purple_variant)
                        report.writable_count = 1
                        return report
                    if softide_335_transport is not None:
                        softide_335_transport.qualify(
                            self.hass, client, address, protocol_variant or "", softide_335_name,
                        )
                        report.softide_335_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_ERGOMOTION_SYNC:
                        await async_import_modules(self.hass, "beds.ergomotion_sync")
                        from .beds.ergomotion_sync import resolve_link, resolve_receiver_name

                        name = resolve_receiver_name(self.hass, client, address, device.name)
                        resolve_link(client, sync_app.transport_for_name(name))
                        report.sync_verified_receiver = (address, protocol_variant, name)
                        report.writable_count = 1
                        return report
                    if axis_module is not None:
                        transport = axis_module.require_transport(self.hass, client, address, axis_device_id)
                        axis_module.require_link(client, transport)
                        report.axis_receiver_error = None
                        report.axis_verified_receiver = (
                            address, axis_device_id if isinstance(axis_device_id, str) else None,
                        )
                        report.writable_count = 1
                        return report
                    if lift_bed_name is not None:
                        from .beds.bedgear.adjustable_lift_bed import select_link

                        link = select_link(self.hass, client, address, lift_bed_name)
                        async with asyncio.timeout(_PROBE_TIMEOUT_SECONDS):
                            await client.start_notify(link.write, lambda _char, _data: None)
                            await client.stop_notify(link.write)
                        report.connected = client.is_connected
                        report.writable_count = 1
                        return report
                    if is_garvee:
                        await async_import_modules(self.hass, "beds.richmat_app.garvee")
                        from .beds.richmat_app.garvee import receiver_link

                        report.garvee_receiver_valid = False
                        link = receiver_link(client)
                        try:
                            await client.start_notify(link.rx, lambda _sender, _data: None)
                            await client.stop_notify(link.rx)
                        except BleakError as err:
                            raise BedNotConnectedError("garvee_receiver_mismatch") from err
                        report.writable_count = 1
                        report.garvee_receiver_valid = True
                        return report
                    if is_qms_trimix:
                        from .beds.qms_trimix import select_roles

                        select_roles(client, address)
                        report.qms_trimix_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if is_hilding_anders:
                        await async_import_modules(self.hass, "beds.hilding_anders")
                        from .beds.hilding_anders import resolve_writer

                        resolve_writer(client, address)
                        report.hilding_anders_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if is_smartlife:
                        from .beds.smartlife.link import endpoints

                        endpoints(client, address, protocol_variant)
                        report.smartlife_verified = True
                        report.writable_count = 1
                        return report
                    if is_smart_air:
                        from .beds.smart_air_bed.link import resolve
                        from .profiles import smart_air_bed

                        resolve(client, address)
                        if not device.name or smart_air_bed.model(device.name) != smart_zone_model:
                            raise BedNotConnectedError("smart_air_bed_receiver")
                        report.smart_air_key = smart_air_bed.receiver_key(device.name)
                        report.writable_count = 1
                        return report
                    if pump is not None:
                        from .beds.smart_zone_bed import select_roles

                        select_roles(client, address, pump)
                        report.writable_count = 1
                        return report
                    if is_moteck_adapter:
                        await async_import_modules(self.hass, "beds.moteck_tba5.controller")
                        from .beds.moteck_tba5.controller import probe_receiver

                        await probe_receiver(
                            self.hass, client, address, once=bed_type in MOTECK_TBA3_BED_TYPES,
                        )
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_AI_MATTRESS:
                        from .beds.ai_mattress.transport import fresh_selection
                        from .beds.ai_mattress.transport import receiver as mattress_receiver

                        if device.name != sensai_name:
                            raise BedNotConnectedError("ai_mattress_receiver")
                        fresh_selection(self.hass, address, client, device.name)
                        mattress_receiver(client, address)
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_SENSAI:
                        from .beds.sensai.transport import resolve_receiver

                        if not device.name or device.name != sensai_name:
                            raise BedNotConnectedError("sensai_receiver")
                        resolve_receiver(client, address)
                        report.writable_count = 1
                        return report
                    if bed_type in LOWRIDER_CODEC_BED_TYPES:
                        await async_import_modules(self.hass, "beds.key_remote")
                        from .beds.key_remote import check_receiver

                        names = (device.name, async_last_advertised_local_name(self.hass, address))
                        check_receiver(
                            bed_type, client, address,
                            [name for name in names if name and name.casefold() != address.casefold()],
                        )
                        report.writable_count = 1
                        return report
                    if is_luna:
                        from .beds.luna.transport import resolve_link

                        if protocol_variant not in LunaRoute or client.address.casefold() != address.casefold():
                            raise BedNotConnectedError("luna_receiver")
                        resolve_link(client, LunaRoute(protocol_variant), lambda: client.is_connected)
                        report.writable_count = 1
                        return report
                    if is_okin_key_remote:
                        from .beds.flex_remote.controller import select_key_channel

                        try:
                            select_key_channel(client, address, aireloom=aireloom)
                        except BedNotConnectedError as err:
                            report.flex_remote_receiver_valid = False
                            report.connected = False
                            report.error = str(err)
                        else:
                            report.flex_remote_receiver_valid = True
                            report.writable_count = 1
                        return report
                    if is_motion_app:
                        if bed_type == BED_TYPE_AVANTI_MOTION:
                            from .beds.jiecang.avanti import select_avanti_receiver

                            select_avanti_receiver(client, address)
                        elif bed_type == BED_TYPE_VITAPUR_RISEPRO:
                            from .beds.jiecang.vitapur import (
                                select_receiver as select_vitapur_receiver,
                            )

                            select_vitapur_receiver(client, address)
                        elif bed_type == BED_TYPE_DREAM_COMFORT:
                            from .beds.jiecang.dream_comfort import (
                                select_receiver as select_dream_comfort_receiver,
                            )

                            select_dream_comfort_receiver(client, address)
                        elif bed_type == BED_TYPE_DREAM_MOTION:
                            from .beds.jiecang.dream_motion import (
                                select_receiver as select_dream_motion_receiver,
                            )

                            select_dream_motion_receiver(client, address)
                        elif bed_type == BED_TYPE_DREAM_RELAX:
                            from .beds.jiecang.dream_relax import (
                                select_receiver as select_dream_relax_receiver,
                            )

                            select_dream_relax_receiver(client, address)
                        elif bed_type == BED_TYPE_SMART_BED_LEA:
                            from .beds.jiecang.lea import select_receiver as select_lea_receiver

                            select_lea_receiver(client, address)
                        else:
                            from .beds.jiecang.neomotion import select_receiver

                            select_receiver(client, address, neomotion_transport)
                        report.writable_count = 1
                        return report
                    if is_aeroflex:
                        from .beds.richmat.aeroflex_app import resolve_writer

                        resolve_writer(client, address)
                        report.aeroflex_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if is_dauphin:
                        await async_import_modules(self.hass, "beds.dauphin")
                        from .beds.dauphin import probe_receiver

                        await probe_receiver(
                            client, address, protocol_variant, device.name,
                            async_last_advertised_local_name(self.hass, address),
                        )
                        report.dauphin_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if is_tsi_rfp:
                        from .beds.tsi_rfp import qualify_receiver

                        qualify_receiver(client, address)
                        report.writable_count = 1
                        return report
                    if bed_type in _MEDELI_LACE_TYPES:
                        await async_import_modules(self.hass, "beds.medeli_lace.link")
                        from .beds.medeli_lace.link import probe_layout
                        from .profiles.medeli_lace import PROFILES as MEDELI_LACE_PROFILES

                        _report(SetupAction.READING_CAPABILITIES)
                        report.medeli_lace_motor_count = await probe_layout(
                            client, address, MEDELI_LACE_PROFILES[bed_type],
                        )
                        report.writable_count = 1
                        return report
                    if is_morpheus:
                        from .beds.morpheus import qualify_receiver as qualify_morpheus_receiver

                        _, notify = qualify_morpheus_receiver(client, address, morpheus_confirmed_address)
                        async with asyncio.timeout(_PROBE_TIMEOUT_SECONDS):
                            await client.start_notify(notify, lambda _char, _data: None)
                            await client.stop_notify(notify)
                        report.connected = bool(client.is_connected)
                        report.morpheus_receiver_valid = report.connected
                        report.writable_count = 1
                        return report
                    if is_stareep:
                        from .beds.stareep.controller import probe_receiver

                        _report(SetupAction.READING_CAPABILITIES)
                        version_106 = stareep_app_profile == STAREEP_APP_PROFILE_106
                        report.stareep_base = await probe_receiver(
                            client, address, protocol_variant, version_106=version_106
                        )
                        assert protocol_variant is not None  # The probe rejects an unspecified model.
                        report.stareep_receiver = (address.upper(), protocol_variant)
                        report.stareep_version_106 = version_106
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_DUNLOPILLO_OFFLINE:
                        from .beds.furnimove.dunlopillo import select_roles

                        select_roles(client, address)
                        report.writable_count = 1
                        return report
                    if is_lattoflex:
                        from .beds.vibradorm.lattoflex import probe_receiver

                        _report(SetupAction.READING_CAPABILITIES)
                        report.lattoflex_axis_mask = await probe_receiver(
                            client, address, lattoflex_selection or {},
                        )
                        report.writable_count = 1
                        return report
                    if is_comfortbase_ore:
                        from .beds.hestia.comfortbase_ore import select_link

                        select_link(client, address, comfortbase_ore_selection or {})
                        report.comfortbase_ore_receiver_valid = True
                        report.writable_count = 1
                        return report

                    if is_mattress1st:
                        from .beds.reverie.mattress1st import (
                            require_name,
                            select_control,
                            supports_bounded_release,
                        )

                        require_name(self.hass, address, client_source(client))
                        control = select_control(client, address)
                        report.mattress1st_bounded_release = supports_bounded_release(client, control)
                        report.mattress1st_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if iflex_receiver is not None:
                        if is_rize_aviada:
                            from .beds.rize_aviada import select_write_role as select_aviada_writer

                            select_aviada_writer(self.hass, client, address)
                        else:
                            from .beds.rize_contempo_iii import require_receiver, select_write_role

                            if strict_iflex and power_bob_route is None:
                                require_receiver(
                                    self.hass, address, bed_type=iflex_bed_type,
                                    client=client,
                                )
                            select_write_role(client, address, bed_type=iflex_bed_type)
                        report.iflex_verified_bed_type = iflex_bed_type
                        report.writable_count = 1
                        return report
                    if is_jingzao:
                        from .beds.keeson.jd_jingzao import select_link

                        select_link(client, address, jd_jingzao_selection or {})
                        report.jd_jingzao_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_DEWERT_SMART_REMOTE:
                        await async_import_modules(self.hass, "beds.dewert_smart_remote")
                        from .beds.dewert_smart_remote import qualify_receiver

                        qualify_receiver(client, address, is_current=lambda: True)
                        report.dewert_smart_remote_receiver_valid = True
                        report.writable_count = 1
                        return report
                    services_discovered = await discover_services(client, address)
                    if bed_type in YZM_BED_TYPES:
                        await async_import_modules(self.hass, "beds.yzm_p1.transport")
                        from .beds.yzm_p1.transport import select_roles
                        from .profiles import yzm_p1

                        try:
                            receiver = yzm_p1.receiver(self.hass, bed_type, address, device_name=device.name)
                            if not services_discovered or receiver is None:
                                raise BedNotConnectedError("yzm_p1_receiver")
                            select_roles(client, receiver.endpoint)
                        except BedNotConnectedError as error:
                            report.yzm_p1_receiver_valid = False
                            report.error = str(error)
                        else:
                            report.yzm_p1_receiver_valid = True
                            report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_SEALY_SMART_LIFE:
                        await async_import_modules(self.hass, "beds.sealy_smart_life")
                        from .beds.sealy_smart_life import select_link

                        receiver_name = sealy_smart_life.receiver_id(sealy_smart_life_name)
                        select_link(client, address, receiver_name)
                        report.sealy_smart_life_receiver = receiver_name
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_DUROFLEX_WAVE:
                        await async_import_modules(self.hass, "beds.jiecang.duroflex")
                        from .beds.jiecang.duroflex import select_receiver

                        try:
                            select_receiver(client, address, protocol_variant)
                        except BedNotConnectedError as error:
                            report.error = str(error)
                            report.duroflex_receiver_valid = False
                        else:
                            report.duroflex_receiver_valid = True
                            report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_MPE_V2:
                        await async_import_modules(self.hass, "beds.ai_bed.mpe_v2")
                        from .beds.ai_bed.mpe_v2 import select_receiver

                        try:
                            select_receiver(client, address, protocol_variant)
                        except BedNotConnectedError as error:
                            report.error = str(error)
                            report.mpe_v2_receiver_valid = False
                        else:
                            report.mpe_v2_receiver_valid = True
                            report.writable_count = 1
                        return report
                    if a8rm_app is not None:
                        from .beds.richmat.smart_base import require_receiver, select_link

                        if not services_discovered:
                            raise BedNotConnectedError(a8rm_app.gatt_error)
                        require_receiver(self.hass, address, a8rm_app, product_type)
                        select_link(client, a8rm_app, address=address)
                        report.a8rm_receiver_verified = True
                        report.service_count = len(list(client.services))
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_CHEERS_SMART_BED:
                        await async_import_modules(self.hass, "beds.cheers_smart_bed")
                        from .beds.cheers_smart_bed import initialize_selection
                        from .beds.cheers_smart_bed import resolve_writer as resolve_cheers_writer

                        if is_five_star:
                            delay = cheers.SAVED_INITIALIZE_MS
                            if five_star_add:
                                delay = cheers.ADD_INITIALIZE_MS
                                # Existing selections take the place of the app's saved list.
                                if not any(
                                    cheers.is_five_star(item.get(CONF_BED_TYPE), item.get(CONF_PROTOCOL_VARIANT))
                                    for entry in self.hass.config_entries.async_entries(DOMAIN)
                                    for item in iter_children(entry.data) or [entry.data]
                                ):
                                    delay += cheers.MISSING_HISTORY_MS
                            await initialize_selection(client, address, delay_ms=delay)
                        else:
                            try:
                                resolve_cheers_writer(client, address)
                            except BedNotConnectedError:
                                report.cheers_smart_bed_writer_valid = False
                                raise
                        report.cheers_smart_bed_writer_valid = True
                        report.writable_count = 1
                        return report
                    if is_cheers_smart_butler:
                        from .beds.cheers_smart_butler.transport import qualify_receiver

                        if not services_discovered:
                            raise BedNotConnectedError("cheers_smart_butler_gatt")
                        names = (
                            device.name,
                            async_last_advertised_local_name(self.hass, address),
                        )
                        qualify_receiver(
                            client, address, cheers_smart_butler_selection or {},
                            tuple(name for name in names if name),
                        )
                        report.cheers_smart_butler_gatt_valid = True
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_SECRET_MOTIONBED:
                        await async_import_modules(self.hass, "beds.secret_motionbed")
                        from .beds.secret_motionbed import require_roles

                        try:
                            if client.address.casefold() != address.casefold():
                                raise BedNotConnectedError("secret_motionbed_gatt")
                            require_roles(client)
                        except (BedNotConnectedError, BleakError) as err:
                            report.secret_motionbed_gatt_valid = False
                            report.error = str(err)
                        else:
                            report.secret_motionbed_gatt_valid = True
                            report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_EMONS:
                        from .beds.emons import require_advertisement, resolve_writer

                        _report(SetupAction.DISCOVERING_SERVICES)
                        resolve_writer(client, address)
                        require_advertisement(self.hass, address)
                        report.writable_count = 1
                        report.emons_receiver_valid = True
                        return report
                    if is_lp_comfort:
                        await async_import_modules(self.hass, "beds.leggett.lp_comfort")
                        from .beds.leggett.lp_comfort import resolve_link

                        advertisement = bluetooth.async_last_service_info(
                            self.hass, address, connectable=True,
                        )
                        link = resolve_link(
                            client,
                            address,
                            device.name,
                            advertisement.manufacturer_data if advertisement is not None else None,
                        )
                        async with asyncio.timeout(_PROBE_TIMEOUT_SECONDS):
                            await client.start_notify(link.ack, lambda _char, _data: None)
                            await client.start_notify(link.state, lambda _char, _data: None)
                        report.service_count = len(list(client.services))
                        report.writable_count = 1
                        if client.is_connected:
                            report.lp_comfort_product = link.product
                            report.lp_comfort_light_preview = link.light_preview
                        return report
                    if bed_type == BED_TYPE_EASY_REST:
                        await async_import_modules(self.hass, "beds.easy_rest")
                        from .beds.easy_rest import resolve_receiver

                        link = resolve_receiver(self.hass, address, client)
                        await client.start_notify(link.notify, lambda _sender, _data: None)
                        if not client.is_connected:
                            raise BedNotConnectedError("easy_rest_receiver")
                        report.writable_count = 1
                        report.easy_rest_receiver_valid = True
                        return report
                    if bed_type == BED_TYPE_HARLEQUIN:
                        await async_import_modules(self.hass, "beds.uart_roles")
                        from .beds.uart_roles import gatt_roles

                        roles = gatt_roles(client.services) if report.connected else None
                        if (
                            roles is None
                            or harlequin_receiver_advertisement(self.hass, address, protocol_variant) is None
                        ):
                            raise BedNotConnectedError("harlequin_receiver_mismatch")
                        _, notify = roles
                        report.writable_count = 1
                        async with asyncio.timeout(_PROBE_TIMEOUT_SECONDS):
                            await client.start_notify(notify, lambda _char, _data: None)
                            await client.stop_notify(notify)
                        if migration_check is not None:
                            migration_check(client)
                        report.connected = bool(client.is_connected)
                        if not report.connected or harlequin_receiver_advertisement(
                            self.hass, address, protocol_variant
                        ) is None:
                            raise BedNotConnectedError("harlequin_receiver_mismatch")
                        report.harlequin_receiver_valid = True
                        return report
                    if bed_type == BED_TYPE_BANVILLE:
                        await async_import_modules(self.hass, "beds.banville")
                        from .beds.banville import validate_receiver
                        from .beds.uart_roles import gatt_roles

                        report.banville_receiver_valid = False
                        info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
                        validate_receiver(protocol_variant, device.name or advertised_local_name(info))
                        roles = gatt_roles(client.services)
                        if client.address.casefold() != address.casefold() or roles is None:
                            raise BedNotConnectedError("banville_receiver_mismatch")
                        _, notify = roles
                        async with asyncio.timeout(_PROBE_TIMEOUT_SECONDS):
                            await client.start_notify(notify, lambda _sender, _data: None)
                            await client.stop_notify(notify)
                        if migration_check is not None:
                            migration_check(client)
                        report.connected = bool(client.is_connected)
                        report.banville_receiver_valid = report.connected
                        report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_DORSAL:
                        await async_import_modules(self.hass, "beds.dorsal.transport")
                        from .beds.dorsal.transport import select_link, validate_name

                        try:
                            validate_name(
                                self.hass, address, protocol_variant, device.name,
                            )
                            select_link(client, protocol_variant)
                        except HomeAssistantError as error:
                            report.dorsal_endpoint_error = (
                                error.translation_key or "dorsal_receiver_unavailable"
                            )
                            raise
                    if bed_type == BED_TYPE_RESTFUL and migration_check is None:
                        await async_import_modules(self.hass, "beds.serenity.controller")
                        from .beds.serenity.controller import require_app_roles

                        require_app_roles(client, "restful")
                    if bed_type == BED_TYPE_CALMA and report.connected and client.is_connected:
                        await async_import_modules(self.hass, "beds.uart_roles")
                        from .beds.uart_roles import device_info_characteristic, gatt_roles

                        if (service_table := client.services) and len(list(service_table)):
                            revision = device_info_characteristic(service_table, "software_revision")
                            report.calma_uart_valid = gatt_roles(service_table) is not None and (
                                not calma_requires_revision
                                or (revision is not None and "read" in revision.properties)
                            )
                            if not report.calma_uart_valid:
                                report.error = str(BedNotConnectedError("calma_gatt"))
                                return report
                    if bed_type == BED_TYPE_DANDY_HOME:
                        await async_import_modules(self.hass, "beds.dandy_home")
                        from .beds.dandy_home import select_writer

                        if report.connected:
                            try:
                                select_writer(client, address)
                            except BedNotConnectedError as err:
                                report.dandy_home_writer_valid = False
                                report.error = str(err)
                            else:
                                report.dandy_home_writer_valid = True
                                report.service_count = len(list(client.services))
                                report.writable_count = 1
                        return report
                    if bed_type == BED_TYPE_ERGO_WELLNESS:
                        await async_import_modules(self.hass, "beds.keeson.ergo_wellness")
                        from .beds.keeson.ergo_wellness import async_check_access
                        from .errors import failed
                        from .profiles import ergo_wellness

                        bed_id = ergo_wellness.known_bed_id(ergo_wellness_bed_id)
                        if bed_id is None:
                            raise failed("ergo_wellness_bed_id")
                        observed_name = async_last_advertised_local_name(self.hass, address)
                        if not ergo_wellness.matches_id(bed_id, observed_name):
                            raise failed("ergo_wellness_name_mismatch")
                        _report(SetupAction.READING_CAPABILITIES)
                        await async_check_access(client, bed_id)
                        report.service_count = len(list(client.services))
                        report.writable_count = 1  # The probe admitted one command characteristic.
                        return report
                    if migration_check is not None:
                        migration_check(client)
                        if is_blbm:
                            report.richmat_blbm_receiver_verified = True
                            report.richmat_blbm_receiver_error = None
                        if bed_type in SONIC_RECEIVER_TYPES:
                            report.beyond_sleep_receiver_valid = True
                            report.service_count = len(list(client.services))
                            report.writable_count = 1
                            return report
                        if bed_type == BED_TYPE_TEC_MOON:
                            from .beds.tec_moon import claim_unit

                            assert self._pending_entry is not None
                            _report(SetupAction.READING_CAPABILITIES)
                            self._pending_entry[CONF_TEC_MOON_UNIT_ID] = await claim_unit(
                                client, address, self._pending_entry.get(CONF_TEC_MOON_UNIT_ID)
                            )
                        if is_checked_ore:
                            report.writable_count = 1
                            return report
                        if bed_type == BED_TYPE_MLILY_CLASSIC:
                            report.mlily_classic_transport_valid = True
                            report.writable_count = 1
                            return report
                        if bed_type in (
                            BED_TYPE_AEROFLEX_BED, BED_TYPE_OKIN_REMOTE_BTS, *OKIN_LEGACY_REMOTE_BED_TYPES, *_ROLE_CHECK_TYPES, BED_TYPE_ZINUS,
                        ):
                            report.service_count = len(list(client.services))
                            report.writable_count = 3 if bed_type == BED_TYPE_MYISENSE_PUMP else 1
                            return report
                    service_table = client.services
                    services = list(service_table) if service_table else []
                    report.service_count = len(services)
                    writable = 0
                    for service in services:
                        for char in service.characteristics:
                            if (
                                "write" in char.properties
                                or "write-without-response" in char.properties
                            ):
                                writable += 1
                    report.writable_count = writable
                    if bed_type == BED_TYPE_JEROME_ADJUSTABLE_BASE and report.connected:
                        await async_import_modules(self.hass, "beds.richmat.transport")
                        from .beds.richmat.transport import select_app_link
                        from .profiles.jerome_adjustable_base import TRANSPORTS

                        try:
                            select_app_link(client, TRANSPORTS)
                        except ValueError:
                            report.jerome_writer_valid = False
                            report.writable_count = 0
                            report.error = await _async_translation(
                                self.hass, "exceptions", "jerome_gatt_route.message",
                                str(BedNotConnectedError("jerome_gatt_route")),
                            )
                            return report
                        report.jerome_writer_valid = True
                        report.writable_count = 1
                    if bed_type == BED_TYPE_BEDTECH:
                        report.bedtech_transport_valid = bedtech_matches_gatt(
                            services, protocol_variant
                        )
                        if not report.bedtech_transport_valid:
                            error = BedNotConnectedError("bedtech_transport_mismatch")
                            report.error = await _async_translation(
                                self.hass, "exceptions",
                                "bedtech_transport_mismatch.message", str(error),
                            )
                            return report
                    if bed_type == BED_TYPE_GMCONTROL:
                        await async_import_modules(self.hass, "beds.richmat_legacy.gmcontrol")
                        from .beds.richmat_legacy.gmcontrol import select_writer as gmcontrol_writer

                        try:
                            gmcontrol_writer(client)
                        except BedNotConnectedError as err:
                            report.gmcontrol_writer_valid = False
                            report.error = str(err)
                        else:
                            report.gmcontrol_writer_valid = True
                        return report
                    if bed_type == BED_TYPE_ELECTROBED and migration_check is None:
                        await async_import_modules(self.hass, "beds.electrobed")
                        from .beds.electrobed import select_link as select_electrobed_link

                        if client.is_connected:
                            try:
                                select_electrobed_link(client)
                            except BedNotConnectedError as err:
                                report.electrobed_transport_valid = False
                                report.error = str(err)
                            else:
                                report.electrobed_transport_valid = True
                        return report
                    if bed_type == BED_TYPE_ERGOGUEST:
                        await async_import_modules(self.hass, "beds.keeson.ergoguest")
                        from .beds.keeson.ergoguest import select_link

                        if not client.is_connected:
                            report.connected = False
                            return report
                        try:
                            select_link(
                                client,
                                address,
                                sleep=bool(ergoguest_app.sensor_layout(product_type).channels),
                            )
                        except BedNotConnectedError as err:
                            report.ergoguest_transport_valid = False
                            report.error = str(err)
                        else:
                            report.ergoguest_transport_valid = True
                            report.writable_count = 1
                        return report
                    if is_okin_gateway:
                        await async_import_modules(self.hass, "beds.okin_gateway_apps")
                        from .beds.okin_gateway_apps import select_roles as select_gateway_roles
                        from .profiles.okin_gateway_apps import PROFILES as GATEWAY_APPS

                        select_gateway_roles(client, address, GATEWAY_APPS[bed_type])
                        report.okin_gateway_receiver_valid = True
                        report.writable_count = 1
                        return report
                    if bed_type in ORTHO_APP_BED_TYPES:
                        await async_import_modules(self.hass, "beds.ortho_falcon.controller")
                        from .beds.ortho_falcon.controller import select_roles

                        report.connected = bool(client.is_connected)
                        if not report.connected:
                            return report
                        try:
                            select_roles(client, address=address if is_titan_10 else None)
                        except BedNotConnectedError as error:
                            report.ortho_falcon_transport_valid = False
                            report.error = str(error)
                        else:
                            report.ortho_falcon_transport_valid = True
                            if is_titan_10:
                                report.writable_count = 1
                                report.ortho_titan_10_address = address
                        return report
                    if bed_type == BED_TYPE_HASTENS:
                        await async_import_modules(self.hass, "beds.hastens")
                        from .beds.hastens import qualify_receiver

                        report.hastens_receiver_valid = False
                        await qualify_receiver(
                            client, address, protocol_variant, is_current=lambda: client.is_connected,
                        )
                        report.model = protocol_variant
                        report.hastens_receiver_valid = True
                        return report
                    if bed_type == BED_TYPE_FLEXX_LINK:
                        await async_import_modules(self.hass, "beds.dreamsense.flexx_link")
                        from .beds.dreamsense.flexx_link import select_link as select_link_route

                        report.flexx_transport_valid = False
                        select_link_route(client, protocol_variant)
                        report.flexx_transport_valid = True
                        return report
                    if bed_type == BED_TYPE_NORDIC_ERGO:
                        await async_import_modules(self.hass, "beds.dreamsense.nordic_ergo")
                        from .beds.dreamsense.nordic_ergo import NordicErgoController

                        report.nordic_ergo_transport_valid = False
                        NordicErgoController.select_link(client, 0, protocol_variant or VARIANT_AUTO)
                        report.nordic_ergo_transport_valid = True
                        return report
                    if bed_type == BED_TYPE_XPBASE:
                        await async_import_modules(self.hass, "beds.dreamsense.xpbase")
                        from .beds.dreamsense.xpbase import XPBaseController

                        report.flexx_transport_valid = False
                        XPBaseController.select_link(client, 0, protocol_variant or VARIANT_AUTO)
                        report.flexx_transport_valid = True
                        return report
                    if bed_type == "flexx_motion":
                        await async_import_modules(self.hass, "beds.dreamsense.flexx_motion")
                        from .beds.dreamsense.flexx_motion import select_link as select_flexx_link

                        report.flexx_transport_valid = False
                        select_flexx_link(client)
                        report.flexx_transport_valid = True
                        return report
                    if bed_type == "easyctrl":
                        await async_import_modules(self.hass, "beds.easyctrl.transport")
                        from .beds.easyctrl.transport import select_link as select_easyctrl_link

                        report.easyctrl_transport_valid = False
                        select_easyctrl_link(client)
                        report.easyctrl_transport_valid = True
                        return report
                    if bed_type == "roewa":
                        await async_import_modules(self.hass, "beds.roewa.transport")
                        from .beds.roewa.transport import read_identity, select_link

                        report.roewa_profile_valid = False
                        link = select_link(client)
                        _, report.model = await read_identity(
                            link, is_current=lambda: client is not None and client.is_connected,
                        )
                        report.manufacturer = "RÖWA"
                        report.roewa_profile_valid = True
                        return report
                    if bed_type == "scott_living":
                        await async_import_modules(self.hass, "beds.scott_living")
                        from .beds.scott_living import select_roles

                        report.scott_living_transport_valid = False
                        select_roles(client)
                        report.scott_living_transport_valid = True
                        return report
                    if is_svenson:
                        await async_import_modules(self.hass, "beds.richmat.svenson")
                        from .beds.richmat.svenson import select_link as select_svenson_link

                        report.sven_transport_valid = False
                        info = bluetooth.async_last_service_info(self.hass, address, connectable=True)
                        name = advertised_local_name(info) or device.name
                        if svenson_layout not in svenson.layouts_for_name(name):
                            raise BedNotConnectedError("svenson_receiver")
                        select_svenson_link(client, address)
                        report.sven_transport_valid = True
                        return report
                    if bed_type == "sven":
                        await async_import_modules(self.hass, "beds.richmat.sven")
                        from .beds.richmat.sven import select_link as select_sven_link

                        report.sven_transport_valid = False
                        select_sven_link(client)
                        report.sven_transport_valid = True
                        return report
                    if bed_type == "konfurt":
                        await async_import_modules(self.hass, "beds.keeson.konfurt")
                        from .beds.keeson.konfurt import select_link as select_konfurt_link

                        report.konfurt_transport_valid = False
                        select_konfurt_link(client)
                        report.konfurt_transport_valid = True
                        return report
                    if bed_type == "ergosportive":
                        await async_import_modules(self.hass, "beds.keeson.ergosportive")
                        from .beds.keeson.ergosportive import (
                            select_link as select_ergosportive_link,
                        )

                        select_ergosportive_link(client)
                        return report
                    if bed_type == "kingkoil":
                        await async_import_modules(self.hass, "beds.keeson.kingkoil")
                        from .beds.keeson.kingkoil import select_link

                        report.kingkoil_transport_valid = False
                        select_link(client)
                        report.kingkoil_transport_valid = True
                        return report
                    if bed_type == BED_TYPE_COMFORT_BED and report.connected:
                        await async_import_modules(self.hass, "beds.comfort_bed.controller")
                        from .beds.comfort_bed.controller import select_link as select_comfort_link

                        try:
                            select_comfort_link(client)
                        except HomeAssistantError as error:
                            report.comfort_bed_transport_valid = False
                            report.error = str(error)
                        else:
                            report.comfort_bed_transport_valid = True
                        return report
                    if bed_type in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS) and report.connected:
                        await async_import_modules(self.hass, "beds.richmat.avocado_plus")
                        from .beds.richmat.avocado_plus import select_link as select_avocado_link

                        if not client.is_connected:
                            report.connected = False
                            return report
                        try:
                            select_avocado_link(client, avocado_2=bed_type == BED_TYPE_AVOCADO_2)
                        except HomeAssistantError as error:
                            report.avocado_transport_valid = False
                            report.error = str(error)
                        else:
                            report.avocado_transport_valid = True
                        return report
                    if bed_type == BED_TYPE_ATLAS_LIFT and report.connected:
                        await async_import_modules(self.hass, "beds.richmat.atlas_lift")
                        from .beds.richmat.atlas_lift import select_link as select_atlas_lift_link

                        if not client.is_connected:
                            report.connected = False
                            return report
                        try:
                            select_atlas_lift_link(client)
                        except HomeAssistantError as error:
                            report.atlas_lift_transport_valid = False
                            report.error = str(error)
                        else:
                            report.atlas_lift_transport_valid = True
                        return report
                    if bed_type == "mattresspoint":
                        if report.connected and services:
                            await async_import_modules(self.hass, "beds.uart_roles")
                            from .beds.uart_roles import gatt_roles

                            report.mattresspoint_uart_valid = gatt_roles(service_table) is not None
                            if not report.mattresspoint_uart_valid:
                                report.error = str(BedNotConnectedError("mattresspoint_gatt"))
                        return report
                    if bed_type == "topcare" and report.connected:
                        await async_import_modules(self.hass, "beds.richmat.topcare")
                        from .beds.richmat.topcare import select_link as select_topcare_link

                        if not client.is_connected:
                            report.connected = False
                            return report
                        try:
                            select_topcare_link(client)
                        except HomeAssistantError as error:
                            report.topcare_transport_valid = False
                            report.error = str(error)
                        else:
                            report.topcare_transport_valid = True
                        return report
                    if bed_type == BED_TYPE_SLEEPTONE:
                        if report.connected:
                            from .profiles.sleeptone import gatt_roles as sleeptone_roles

                            report.sleeptone_gatt_valid = (
                                bool(services)
                                and sleeptone_roles(service_table, protocol_variant) is not None
                            )
                            if not report.sleeptone_gatt_valid:
                                report.error = str(BedNotConnectedError("sleeptone_gatt"))
                        return report
                    if bed_type == BED_TYPE_SLEEPTIME:
                        if report.connected and services:
                            await async_import_modules(self.hass, "beds.sleeptime.transport")
                            from .beds.sleeptime.transport import gatt_roles

                            report.sleeptime_uart_valid = gatt_roles(service_table) is not None
                            if not report.sleeptime_uart_valid:
                                report.error = str(BedNotConnectedError("sleeptime_gatt"))
                        return report
                    if bed_type == BED_TYPE_ALYA:
                        await async_import_modules(self.hass, "beds.alya.protocol", "profiles.alya")
                        from .beds.alya.protocol import require_roles
                        from .profiles.alya import PROFILES as ALYA_PROFILES

                        selected = ALYA_PROFILES.get(protocol_variant or "")
                        try:
                            if selected is None:
                                raise ValueError("Choose an explicit Alya layout")
                            require_roles(client, selected.protocol)
                            report.alya_transport_valid = True
                        except ValueError as err:
                            report.alya_transport_valid = False
                            report.error = str(err)
                    if bed_type == BED_TYPE_STARCODE_ABM5_4:
                        selected_transport = report.starcode_transport_selector
                        if selected_transport is not None:
                            report.starcode_transport_valid = _starcode_setup_transport_present(
                                client, selected_transport
                            )
                            if not report.starcode_transport_valid:
                                report.error = f"Selected app transport {selected_transport} is missing required GATT roles"
                    if bed_type == BED_TYPE_MOVITA:
                        from .profiles.movita import resolve_roles

                        report.connected = bool(client.is_connected)
                        if not report.connected:
                            return report
                        try:
                            resolve_roles(client.services)
                        except BleakError as err:
                            report.movita_transport_valid = False
                            report.error = str(err)
                            return report
                        report.movita_transport_valid = True
                    if bed_type == BED_TYPE_LANGJUE:
                        await async_import_modules(self.hass, "beds.langjue")
                        from .beds.langjue import resolve_gatt

                        try:
                            resolve_gatt(client, langjue_app.selected_profile(protocol_variant))
                        except ConnectionError:
                            report.langjue_receiver_valid = False
                            return report
                        report.langjue_receiver_valid = True
                    if bed_type == BED_TYPE_TRUEMOTION:
                        from .profiles.truemotion import gatt_roles

                        report.truemotion_transport_valid = gatt_roles(client.services) is not None
                    if bed_type == BED_TYPE_AMBIENT:
                        await async_import_modules(self.hass, "beds.ambient.transport")
                        from .beds.ambient.transport import resolve_gatt

                        if not client.is_connected:
                            return report
                        try:
                            resolve_gatt(client.services)
                        except BleakError as err:
                            report.ambient_transport_valid = False
                            report.error = str(err)
                        else:
                            report.ambient_transport_valid = True
                        return report
                    if bed_type == BED_TYPE_VINDO:
                        if client.is_connected and service_table is not None:
                            await async_import_modules(self.hass, "beds.vindo")
                            from .beds.vindo import validate_gatt

                            try:
                                validate_gatt(service_table)
                            except BleakError as err:
                                report.vindo_transport_valid = False
                                report.error = str(err)
                            else:
                                report.vindo_transport_valid = True
                        return report
                    if leva_profile is not None:
                        from .beds.leva import resolve_gatt

                        try:
                            resolve_gatt(client, leva_profile, device.name or "")
                        except BedNotConnectedError as err:
                            report.leva_receiver_valid = False
                            report.error = str(err)
                        else:
                            report.leva_receiver_valid = True
                        return report
                    if bed_type == BED_TYPE_BEYOSA:
                        return report
                    if bed_type == BED_TYPE_AMINACH_CONTROL:
                        await async_import_modules(self.hass, "beds.richmat.aminach_control")
                        from .beds.richmat.aminach_control import (
                            select_gatt as select_aminach_control_gatt,
                        )

                        select_aminach_control_gatt(client)
                        report.aminach_control_route_valid = True
                        return report
                    if bed_type == BED_TYPE_SHUS:
                        await async_import_modules(self.hass, "beds.shus.controller")
                        from .beds.shus.controller import select_gatt

                        select_gatt(client, address)
                        return report
                    _report(SetupAction.READING_CAPABILITIES)
                    report.manufacturer, report.model = await read_ble_device_info(client, address)
                    if bed_type == BED_TYPE_OCTO:
                        _report(SetupAction.VERIFYING_PIN)
                        report.octo_pin_status = await async_verify_octo_pin(
                            client, octo_pin, protocol_variant
                        )
                    if bed_type == BED_TYPE_IBEDFLEX:
                        _report(SetupAction.VERIFYING_PIN)
                        report.ibedflex_code_status = await async_check_code(
                            client, address, ibedflex_code
                        )
                except SmartrestManagementBackendError as err:
                    report.smartrest_backend_error = err
                    raise
                except BedNotConnectedError as err:
                    if is_blbm and err.translation_key in (richmat_blbm.RECEIVER_ERROR, "fresh_gatt_proxy_cache"):
                        report.richmat_blbm_receiver_error = err.translation_key
                    raise
                finally:
                    if confirm_probe_proxy is not None:
                        _report(SetupAction.DISCONNECTING)
                        try:
                            await close_proxy_link(
                                connect_lock, confirm_probe_proxy,
                                error_key="setup_connection_still_connected",
                            )
                        except Exception as err:
                            report.disconnect_failed = True
                            raise BedNotConnectedError("setup_connection_still_connected") from err
                        finally:
                            # The address lock owns any unresolved proxy teardown.
                            if client_tracker is not None:
                                client_tracker(None)
                    elif client is not None:
                        _report(SetupAction.DISCONNECTING)
                        try:
                            await client.disconnect()
                        except Exception as err:
                            if must_release_client and client.is_connected:
                                if is_svenson:
                                    raise BedNotConnectedError("svenson_probe_release") from err
                                raise
                        else:
                            # Only cleared once the link is really closed, so a
                            # cancellation during the disconnect still leaves
                            # the cleanup something to retry.
                            if must_release_client and client.is_connected:
                                if is_svenson:
                                    raise BedNotConnectedError("svenson_probe_release")
                                raise ConnectionError(
                                    "The validation connection could not be released"
                                )
                            if client_tracker is not None:
                                client_tracker(None)
                        finally:
                            if a8rm_app is not None and client.is_connected:
                                report.a8rm_receiver_verified = False
                                report.error = str(BedNotConnectedError())
                            if must_release_client and client.is_connected:
                                report.disconnect_failed = True
                                self.async_retain_failed_setup_client(client, address)
        except Exception as err:
            if bed_type == BED_TYPE_ERGOMOTION_SYNC:
                report.connected = False
            if purple_variant is not None:
                report.connected = False
                report.purple_receiver_valid = False
                report.purple_verified_receiver = None
            if is_okin_key_remote:
                report.flex_remote_receiver_valid = (
                    False if isinstance(err, BedNotConnectedError)
                    and err.translation_key in {"flex_remote_key_channel", "aireloom_key_channel"}
                    else None
                )
                report.connected = False
            if is_svenson:
                report.sven_transport_valid = False
                report.connected = False
            if is_dauphin:
                report.dauphin_receiver_valid = False
                if isinstance(err, BedNotConnectedError):
                    report.dauphin_receiver_error = err.translation_key
            if bed_type == BED_TYPE_FLEXX_LINK:
                report.flexx_transport_valid = False
                report.connected = False
            if is_hilding_anders:
                report.hilding_anders_receiver_valid = False
                report.connected = False
                if isinstance(err, HildingAndersResponseBackendError):
                    report.hilding_anders_receiver_error = err.translation_key
            if is_titan_10:
                report.ortho_falcon_transport_valid = False
                report.ortho_titan_10_address = None
                report.connected = False
            if bed_type == BED_TYPE_EASY_REST:
                report.easy_rest_receiver_valid = False
                report.connected = False
            if bed_type == BED_TYPE_EMONS:
                report.emons_receiver_valid = False
                report.connected = False
            if is_smartlife:
                report.connected = report.smartlife_verified = False
            if is_pv20 or is_smart_air:
                report.connected = False
                if isinstance(err, BedNotConnectedError):
                    report.smart_zone_bed_error = err.translation_key
            if is_moteck_adapter:
                report.connected = False
                if isinstance(err, BedNotConnectedError):
                    report.moteck_tba5_error = err.translation_key
            if is_motion_app:
                report.connected = False
                if isinstance(err, BedNotConnectedError):
                    report.motion_receiver_error = err.translation_key
            if is_aeroflex:
                report.aeroflex_receiver_valid = False
                report.connected = False
            if is_garvee:
                report.connected = False
                if report.garvee_receiver_valid is not None:
                    report.garvee_receiver_valid = False
            if is_tsi_rfp:
                report.connected = False
                if isinstance(err, BedNotConnectedError):
                    report.tsi_rfp_receiver_error = err.translation_key
            if is_morpheus:
                report.connected = False
                report.morpheus_receiver_valid = False
            if is_stareep or bed_type in (BED_TYPE_AI_MATTRESS, BED_TYPE_SENSAI):
                report.connected = False
            if bed_type == BED_TYPE_AXIS:
                report.connected = False
                if isinstance(err, BedNotConnectedError) and err.translation_key in {
                    "axis_device_id_mismatch", "axis_gatt_roles", "fresh_gatt_proxy_cache",
                }:
                    report.axis_receiver_error = err.translation_key
            if is_mattress1st:
                report.mattress1st_receiver_valid = False
            if is_softide_335 or is_qms_trimix or is_adjustable_lift_bed or is_lattoflex or iflex_receiver or is_mattress1st or is_cheers_smart_butler or migration_check is not None or bed_type in (
                BED_TYPE_DEWERT_SMART_REMOTE, *_MEDELI_LACE_TYPES,
                BED_TYPE_AMBIENT, BED_TYPE_CHEERS_SMART_BED, BED_TYPE_COMFORTBASE_ORE, BED_TYPE_DORSAL,
                BED_TYPE_DUNLOPILLO_OFFLINE, BED_TYPE_DUROFLEX_WAVE, BED_TYPE_ERGO_WELLNESS, BED_TYPE_HASTENS,
                *OKIN_GATEWAY_APP_TYPES,
                BED_TYPE_JD_JINGZAO, BED_TYPE_LANGJUE, *LOWRIDER_CODEC_BED_TYPES, BED_TYPE_MPE_V2, BED_TYPE_RESTFUL,
                BED_TYPE_AMINACH_CONTROL, BED_TYPE_SEALY_SMART_LIFE, BED_TYPE_SHUS,
                *QUALIFIED_KEESON_RECEIVERS, BED_TYPE_VINDO, "ergosportive", "kingkoil", "konfurt", "roewa",
            ):
                report.connected = False
            if receiver is not None:
                report.qualified_keeson_receiver_valid = False
            if bed_type == BED_TYPE_ERGO_WELLNESS and (
                isinstance(err, HomeAssistantError) and err.translation_domain == DOMAIN
            ):
                report.ergo_wellness_error = err.translation_key
            if is_jingzao and isinstance(err, BedNotConnectedError):
                report.jd_jingzao_error = err.translation_key
            if require_fresh_gatt and bed_type == BED_TYPE_MALOUF_APP and isinstance(err, BedNotConnectedError):
                report.dr_oz_error = err.translation_key
            if (
                iflex_receiver
                and isinstance(err, BedNotConnectedError)
                and (is_rize_aviada or err.translation_key == f"{bed_type}_native_backend")
            ):
                report.iflex_receiver_error = err.translation_key
            report.error = str(report.smartrest_backend_error or err) or err.__class__.__name__
            if bed_type == BED_TYPE_SLEEPTONE and self._retained_client_is_live():
                # A matching endpoint pair cannot be used while setup still owns the link.
                report.connected = False
                report.sleeptone_gatt_valid = None
                report.error = "setup_connection_still_connected"
            if (
                (
                    is_checked_ore
                    or is_aeroflex
                    or is_lattoflex
                    or is_stareep
                    or is_zinus
                    or bed_type in (
                        BED_TYPE_AEROFLEX_BED,
                        BED_TYPE_AXIS,
                        BED_TYPE_BANVILLE,
                        BED_TYPE_CHEERS_SMART_BED,
                        BED_TYPE_ERGOMOTION_SYNC,
                        *_MEDELI_LACE_TYPES,
                        *LOWRIDER_CODEC_BED_TYPES,
                        BED_TYPE_LUFFABENZPRO3,
                        BED_TYPE_OKIN_COWAY,
                        BED_TYPE_MLILY_CLASSIC,
                        BED_TYPE_OKIN_REMOTE_BTS,
                        BED_TYPE_SHERWOOD,
                        BED_TYPE_SLEEP_ASSIST_PRO,
                        BED_TYPE_SLEEP_SPA,
                        BED_TYPE_TEC_MOON,
                        *OKIN_LEGACY_REMOTE_BED_TYPES,
                    )
                )
                and isinstance(err, BedNotConnectedError)
                and err.translation_key
            ):
                report.error = await _async_translation(
                    self.hass, "exceptions", f"{err.translation_key}.message", report.error,
                )
            if bed_type == BED_TYPE_EMONS and isinstance(err, BedNotConnectedError) and err.translation_key:
                report.emons_receiver_problem = report.error = await _async_translation(
                    self.hass, "exceptions", f"{err.translation_key}.message", report.error,
                )
            report.connection_aborted = isinstance(err, BleakAbortedError)
            _LOGGER.debug("Capability probe for %s failed: %s", address, err)

        return report

    async def _dr_oz_probe_error(self, report: CapabilityReport) -> str:
        error = report.error or ""
        if report.dr_oz_error:
            return await _async_translation(
                self.hass, "exceptions", f"{report.dr_oz_error}.message", error
            )
        return error

    def _pending_pairing_window_closed(self, report: CapabilityReport) -> bool:
        """Return whether a bed that pairs only after power-on advertised but refused the check."""
        assert self._pending_entry is not None
        return (
            report.freshness in (None, FreshnessStatus.FRESH)
            and report.device_found
            and not report.connected
            and report.connection_aborted
            and bed_traits(
                self._pending_entry.get(CONF_BED_TYPE),
                self._pending_entry.get(CONF_PROTOCOL_VARIANT),
            ).pairing_window_at_power_on
        )

    async def _format_capabilities(self, report: CapabilityReport) -> str:
        """Build the ✅/❌/⚠️/ℹ️ checklist shown in verify_connection."""

        if (key := report.richmat_blbm_receiver_error) is not None:
            return await _async_translation(
                self.hass, "exceptions", f"{key}.message", str(BedNotConnectedError(key)),
            )

        async def line(key: str, **values: str) -> str:
            text = await self._get_config_translation(
                f"step.verify_connection.data_description.{key}", _CHECK_FALLBACKS[key]
            )
            return text.format(**values) if values else text

        if self._pending_entry is not None and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SMARTLIFE:
            if report.smartlife_verified and report.connected:
                return await line("check_smart_zone_bed_qualified")
            return await _async_translation(self.hass, "exceptions", "smartlife_receiver.message", str(BedNotConnectedError("smartlife_receiver")))

        if self._pending_entry is not None and self._pending_entry.get(CONF_BED_TYPE) in (BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES):
            if report.connected and report.writable_count == 1:
                return await line("check_smart_zone_bed_qualified")
            if report.freshness not in (None, FreshnessStatus.FRESH, FreshnessStatus.DEVICE_UNRESOLVED):
                return await line("check_not_advertising")
            if (reason := report.smart_zone_bed_error) is not None:
                return await _async_translation(self.hass, "exceptions", f"{reason}.message", reason)
            if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_SAATVA_SOLAIRE:
                return await _async_translation(
                    self.hass, "exceptions", "solaire_receiver.message", str(BedNotConnectedError("solaire_receiver")),
                )
            if self._pending_entry[CONF_BED_TYPE] == BED_TYPE_SMART_AIR_BED:
                return await _async_translation(
                    self.hass, "exceptions", "smart_air_bed_receiver.message", str(BedNotConnectedError("smart_air_bed_receiver"))
                )
            return await line("check_smart_zone_bed_unverified")

        if report.avocado_refresh_incomplete:
            return await _async_translation(
                self.hass, "exceptions", "fresh_gatt_proxy_cache.message",
                str(BedNotConnectedError("fresh_gatt_proxy_cache")),
            )
        if report.moteck_tba5_error is not None:
            return await _async_translation(
                self.hass, "exceptions", f"{report.moteck_tba5_error}.message", report.error or ""
            )
        if report.garvee_receiver_valid is False:
            return await _async_translation(
                self.hass, "exceptions", "garvee_receiver_mismatch.message",
                str(BedNotConnectedError("garvee_receiver_mismatch")),
            )
        if self._pending_entry is not None and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_TSI_RFP:
            if report.connected and report.writable_count == 1:
                return await line("check_tsi_rfp_qualified")
            if report.freshness not in (None, FreshnessStatus.FRESH, FreshnessStatus.DEVICE_UNRESOLVED):
                return await line("check_not_advertising")
            if (reason := report.tsi_rfp_receiver_error) is not None:
                return await _async_translation(self.hass, "exceptions", f"{reason}.message", reason)
            return await line("check_tsi_rfp_unverified")

        if (
            self._pending_entry is not None
            and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ERGO_WELLNESS
            and not report.connected
        ):
            if report.ergo_wellness_error and report.error:
                reason = await _async_translation(
                    self.hass, "exceptions", f"{report.ergo_wellness_error}.message", report.error
                )
                return f"❌ {reason}"
            if report.freshness is FreshnessStatus.DEVICE_UNRESOLVED:
                return await line("check_ergo_wellness_unresolved")
            if report.freshness is not None and report.freshness is not FreshnessStatus.FRESH:
                return await line("check_not_advertising")
            return await line("check_ergo_wellness_unverified")

        if (
            self._pending_entry is not None
            and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_EASY_REST
            and not report.easy_rest_receiver_valid
        ):
            return await line("check_easy_rest_receiver")
        if report.flex_remote_receiver_valid is False:
            key = (
                "aireloom_key_channel"
                if self._pending_entry and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_AIRELOOM_REMOTE
                else "flex_remote_key_channel"
            )
            return "❌ " + await _async_translation(
                self.hass, "exceptions", f"{key}.message", str(BedNotConnectedError(key)),
            )
        if report.motion_receiver_error is not None:
            key = report.motion_receiver_error
            return "❌ " + await _async_translation(
                self.hass, "exceptions", f"{key}.message", str(BedNotConnectedError(key)),
            )
        if report.emons_receiver_problem is not None:
            return f"❌ {report.emons_receiver_problem}"
        if (
            self._pending_entry is not None
            and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MORPHEUS
            and report.freshness is FreshnessStatus.FRESH
            and report.error
            and not report.morpheus_receiver_valid
        ):
            return f"❌ {report.error}"
        if (
            self._pending_entry is not None
            and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ADJUSTABLE_LIFT_BED
            and not report.connected
            and report.error
        ):
            return f"❌ {report.error}"
        if report.disconnect_failed:
            return await line("check_disconnect_failed")
        if report.freshness is FreshnessStatus.DEVICE_UNRESOLVED:
            # The bed answered a scan, so "wake it up" would be wrong advice.
            return await line("check_unresolved")
        if report.freshness is not None and report.freshness is not FreshnessStatus.FRESH:
            # Distinguished from a failed connection on purpose: the bed never
            # answered a scan, so the bond or adapter is not the problem (#458).
            return await line("check_not_advertising")
        if not report.device_found:
            return await line("check_not_found")
        if (
            self._pending_entry is not None
            and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DAUPHIN
            and not report.dauphin_receiver_valid
        ):
            key = report.dauphin_receiver_error or "dauphin_receiver"
            return "❌ " + await _async_translation(
                self.hass, "exceptions", f"{key}.message", str(BedNotConnectedError(key)),
            )
        if (
            self._pending_entry is not None
            and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_HILDING_ANDERS
            and not report.hilding_anders_receiver_valid
        ):
            key = report.hilding_anders_receiver_error or "hilding_anders_receiver"
            return "❌ " + await _async_translation(
                self.hass, "exceptions", f"{key}.message", str(BedNotConnectedError(key)),
            )

        lines = [await line("check_found")]
        if not report.connected:
            lines.append(
                await line(
                    "check_pairing_window"
                    if self._pending_pairing_window_closed(report)
                    else "check_not_connected"
                )
            )
            if report.error and (
                report.dorsal_endpoint_error is not None
                or report.cheers_smart_bed_writer_valid is False
                or report.easyctrl_transport_valid is False
                or report.roewa_profile_valid is False
                or report.harlequin_receiver_valid is False
                or report.banville_receiver_valid is False
                or report.hastens_receiver_valid is False
                or (
                    self._pending_entry is not None
                    and self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DEWERT_SMART_REMOTE
                )
            ):
                lines.append(report.error)
            return "\n".join(lines)

        if report.actual_path is not None:
            lines.append(
                "✅ "
                + await async_describe_actual(self.hass, report.actual_path, report.predicted_path)
            )
        elif report.source:
            key = "check_connected_via_proxy" if report.via_proxy else "check_connected_via"
            lines.append(await line(key, source=report.source))
        else:
            lines.append(await line("check_connected"))

        if report.banville_receiver_valid is False and report.error:
            lines.append(report.error)

        if report.bedtech_transport_valid is False and report.error:
            lines.append(f"❌ {report.error}")

        if report.harlequin_receiver_valid is False and report.error:
            lines.append(report.error)

        # Beds are controlled by writing commands, so a device that accepts none
        # cannot be this bed's controller (often the probe reached another device).
        if not report.writable_count:
            lines.append(await line("check_no_commands"))
        if report.mattress1st_bounded_release is False:
            lines.append(str(BedNotConnectedError("mattress1st_bounded_release_required")))

        if report.mattresspoint_uart_valid is False:
            lines.append(await line("check_mattresspoint_uart_missing"))
        if report.sleeptone_gatt_valid is False and report.error:
            lines.append(f"❌ {report.error}")
        if report.sleeptime_uart_valid is False:
            lines.append(await line("check_sleeptime_uart_missing"))
        if report.movita_transport_valid is False:
            lines.append(await line("check_transport_missing"))
        if (
            self._pending_entry is not None
            and self._pending_entry.get(CONF_BED_TYPE) in OKIN_GATEWAY_APP_TYPES
            and not report.okin_gateway_receiver_valid
        ):
            lines.append(await line("check_transport_missing"))
        if report.ortho_falcon_transport_valid is False and report.error:
            lines.append(f"❌ {report.error}")
        if (
            report.mpe_v2_receiver_valid is False or report.duroflex_receiver_valid is False
        ) and report.error:
            lines.append(f"❌ {report.error}")
        if report.truemotion_transport_valid is False:
            lines.append(await line("check_truemotion_transport_missing"))
        if report.avocado_transport_valid is False:
            lines.append(await line("check_avocado_transport_missing"))
        if report.jerome_writer_valid is False and report.error:
            lines.append(f"❌ {report.error}")
        if report.topcare_transport_valid is False:
            lines.append(await line("check_topcare_transport_missing"))
        if report.gmcontrol_writer_valid is False and report.error:
            lines.append(f"❌ {report.error}")
        if report.yzm_p1_receiver_valid is False and report.error:
            lines.append(f"❌ {report.error}")
        if report.sven_transport_valid is False:
            lines.append(await line("check_transport_missing"))
        if report.atlas_lift_transport_valid is False:
            lines.append(await line("check_atlas_lift_transport_missing"))
        if report.comfort_bed_transport_valid is False:
            lines.append(await line("check_comfort_bed_transport_missing"))
        if self._pending_entry is not None and (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MLILY_CLASSIC
            and not report.mlily_classic_transport_valid
            and report.error
        ):
            lines.append(f"❌ {report.error}")
        if report.nordic_ergo_transport_valid is False:
            lines.append(await line("check_nordic_ergo_transport_missing"))
        if report.flexx_transport_valid is False:
            lines.append(await line("check_transport_missing"))
        if report.alya_transport_valid is False:
            lines.append(await line("check_transport_missing"))
        if self._pending_entry is not None and (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_EMONS and not report.emons_receiver_valid
        ):
            lines.append(await line("check_emons_receiver"))
        if report.starcode_transport_valid is False:
            lines.append(await line("check_transport_missing"))
        elif (
            report.starcode_transport_valid is True
            or report.roewa_profile_valid is True
            or report.hastens_receiver_valid is True
            or report.hilding_anders_receiver_valid
            or report.okin_gateway_receiver_valid
            or report.garvee_receiver_valid
            or report.emons_receiver_valid
            or report.leva_receiver_valid is True
            or report.mlily_classic_transport_valid
            or report.sven_transport_valid is True
            or report.avocado_transport_valid is True
            or report.jerome_writer_valid is True
            or report.atlas_lift_transport_valid is True
            or report.topcare_transport_valid is True
            or report.comfort_bed_transport_valid is True
            or report.flexx_transport_valid is True
            or report.nordic_ergo_transport_valid is True
            or report.qualified_keeson_receiver_valid is True
        ):
            lines.append(await line("check_transport_ok"))

        if details := " · ".join(part for part in (report.manufacturer, report.model) if part):
            lines.append(await line("check_device_info", details=details))

        # Many bed types never report their position; that is normal, not a warning.
        if report.position_feedback:
            lines.append(await line("check_positions"))

        return "\n".join(lines)

    def _sealy_smart_life_verified(self, data: Mapping[str, Any]) -> bool:
        """Require proof for the address and receiver name that will be saved."""
        operation = self._operation
        result = operation.result if operation is not None else None
        report = result.payload if result is not None else None
        receiver = sealy_smart_life.receiver_id(data.get(CONF_BLE_DEVICE_NAME))
        return (
            operation is not None
            and operation.address == data.get(CONF_ADDRESS)
            and result is not None
            and result.succeeded
            and isinstance(report, CapabilityReport)
            and receiver is not None
            and report.sealy_smart_life_receiver == receiver
        )

    def _ortho_titan_10_verified(self) -> bool:
        """Require a successful probe for the exact staged address."""
        operation = self._operation
        result = operation.result if operation is not None else None
        report = result.payload if result is not None else None
        return (
            self._pending_entry is not None
            and operation is not None
            and operation.address == self._pending_entry.get(CONF_ADDRESS)
            and result is not None
            and result.succeeded
            and isinstance(report, CapabilityReport)
            and report.ortho_titan_10_address == operation.address
        )

    def _harlequin_probe_valid(
        self, data: Mapping[str, Any], report: CapabilityReport | None,
    ) -> bool:
        """Invalidate a successful probe if the receiver changed before saving."""
        if report is None or report.harlequin_receiver_valid is not True:
            return False
        if harlequin_receiver_advertisement(
            self.hass, data[CONF_ADDRESS], data.get(CONF_PROTOCOL_VARIANT)
        ) is not None:
            return True
        report.harlequin_receiver_valid = False
        report.error = str(BedNotConnectedError("harlequin_receiver_mismatch"))
        return False

    @staticmethod
    def _stareep_probe_valid(data: Mapping[str, Any], report: object) -> bool:
        address = data.get(CONF_ADDRESS)
        return (
            isinstance(report, CapabilityReport) and report.connected
            and isinstance(address, str)
            and report.stareep_receiver == (address.upper(), data.get(CONF_PROTOCOL_VARIANT))
            and report.stareep_version_106 == (
                data.get(CONF_STAREEP_APP_PROFILE) == STAREEP_APP_PROFILE_106
            )
        )

    async def async_step_verify_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show the capability checklist produced by the setup_progress step.

        This is a result step: the probe itself ran as a background task behind
        a progress view, so this only renders what it found. A live mismatch or
        a required check without a successful probe blocks setup. When the bed was not
        advertising the form also offers Retry,
        which re-runs the check in place, so the user can go wake the bed
        without losing everything they already filled in (#458).

        It creates an entry only from input submitted against *this* form.
        ``FlowManager.async_configure`` re-passes the caller's original
        ``user_input`` on every iteration of its progress-done loop, so a
        duplicated submission of the previous form arriving just as the probe
        finishes would otherwise be replayed here and read as confirmation -
        creating an entry the user never saw a result for. S655 Plus requires
        a completed receiver check because reconnects use the saved address.
        """
        assert self._pending_entry is not None

        result = self.operation.result
        probe = result.payload if result is not None else None
        report = probe if isinstance(probe, CapabilityReport) else None
        if report is None:
            # A retained link can block a retry before its probe produces a report.
            report = CapabilityReport(
                freshness=FreshnessStatus.MISSING,
                disconnect_failed=(
                    result is not None and result.detail == "setup_connection_still_connected"
                ),
            )

        address = self._pending_entry.get(CONF_ADDRESS)
        bed_type = self._pending_entry.get(CONF_BED_TYPE)
        release_error = None
        if (
            result is not None
            and result.detail == "setup_connection_still_connected"
            and (
                bed_type == BED_TYPE_SLEEPTONE
                or self._requires_medeli_lace_proxy_teardown(self._pending_entry)
            )
        ):
            release_error = await _async_translation(
                self.hass, "exceptions", f"{result.detail}.message",
                str(BedNotConnectedError(result.detail)),
            )
        medeli_lace_link_open = False
        if bed_type in _MEDELI_LACE_TYPES and isinstance(address, str):
            lock = async_get_connect_lock(self.hass, address)
            medeli_lace_link_open = lock.proxy_disconnect_pending or lock.retained_setup_client is not None
        medeli_lace_unverified = bed_type in _MEDELI_LACE_TYPES and (
            result is None or not result.succeeded or report.medeli_lace_motor_count is None
            or medeli_lace_link_open
        )
        harlequin_unverified = (
            bed_type == BED_TYPE_HARLEQUIN
            and not self._harlequin_probe_valid(self._pending_entry, report)
        )
        if harlequin_unverified:
            self._migration_verified = False
        axis_error = None
        axis_unverified = False
        if bed_type == BED_TYPE_AXIS and isinstance(address, str):
            axis_address = address.upper()
            axis_verified = self._axis_probe_verified(self._pending_entry)
            if report.axis_receiver_error == "fresh_gatt_proxy_cache":
                self._axis_receiver_errors.setdefault(axis_address, report.axis_receiver_error)
            elif report.axis_receiver_error is not None:
                self._axis_receiver_errors[axis_address] = report.axis_receiver_error
            elif axis_verified:
                self._axis_receiver_errors.pop(axis_address, None)
            # A transient failure on retry cannot undo a live rejection.
            axis_error = self._axis_receiver_errors.get(axis_address)
            axis_unverified = self._axis_requires_verification(self._pending_entry) and not axis_verified
        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_GMCONTROL and isinstance(address, str):
            address = address.upper()
            if report.gmcontrol_writer_valid is False:
                self._gmcontrol_disproved_addresses.add(address)
            elif report.gmcontrol_writer_valid is True:
                self._gmcontrol_disproved_addresses.discard(address)
            elif address in self._gmcontrol_disproved_addresses:
                # A timeout cannot turn an incompatible writer into a valid one.
                report.gmcontrol_writer_valid = False

        if (
            richmat_blbm.is_route(bed_type, self._pending_entry.get(CONF_PROTOCOL_VARIANT))
            and isinstance(address, str)
        ):
            receiver_address = address.upper()
            if (key := report.richmat_blbm_receiver_error) is not None:
                self._blbm_receiver_errors[receiver_address] = key
            elif report.richmat_blbm_receiver_verified and result is not None and result.succeeded:
                self._blbm_receiver_errors.pop(receiver_address, None)
            # An inconclusive retry cannot undo a live receiver check failure.
            report.richmat_blbm_receiver_error = self._blbm_receiver_errors.get(receiver_address)

        if bed_type in (BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS) and isinstance(address, str):
            receiver = (bed_type, address.upper())
            if report.avocado_transport_valid is False:
                self._avocado_disproved_addresses.add(receiver)
            elif report.avocado_transport_valid is True:
                self._avocado_disproved_addresses.discard(receiver)
            elif receiver in self._avocado_disproved_addresses:
                report.avocado_transport_valid = False

        if (
            self._migration is None
            and bed_type in YZM_BED_TYPES
            and isinstance(address, str)
        ):
            receiver = (bed_type, address.upper())
            if report.yzm_p1_receiver_valid is False:
                self._yzm_p1_disproved_addresses.add(receiver)
            elif report.yzm_p1_receiver_valid is True:
                self._yzm_p1_disproved_addresses.discard(receiver)
            elif receiver in self._yzm_p1_disproved_addresses:
                # An inconclusive retry cannot undo an earlier live mismatch.
                report.yzm_p1_receiver_valid = False

        if bed_type == BED_TYPE_JEROME_ADJUSTABLE_BASE and isinstance(address, str):
            address = address.upper()
            if report.jerome_writer_valid is False:
                self._jerome_disproved_addresses.add(address)
            elif report.jerome_writer_valid is True:
                self._jerome_disproved_addresses.discard(address)
            elif address in self._jerome_disproved_addresses:
                report.jerome_writer_valid = False

        if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_EASYCTRL and isinstance(address, str):
            address = address.upper()
            if report.easyctrl_transport_valid is False:
                self._easyctrl_disproved_addresses.add(address)
            elif report.easyctrl_transport_valid is True:
                self._easyctrl_disproved_addresses.discard(address)
            elif address in self._easyctrl_disproved_addresses:
                # An inconclusive retry cannot undo an earlier live mismatch.
                report.easyctrl_transport_valid = False

        if (
            self._pending_entry.get(CONF_BED_TYPE) in ORTHO_APP_BED_TYPES
            and isinstance(address, str)
        ):
            address = address.upper()
            if report.ortho_falcon_transport_valid is False:
                self._ortho_falcon_disproved_addresses.add(address)
            elif report.ortho_falcon_transport_valid is True:
                self._ortho_falcon_disproved_addresses.discard(address)
            elif address in self._ortho_falcon_disproved_addresses:
                report.ortho_falcon_transport_valid = False

        roomi_unverified = (
            self._pending_entry.get(CONF_PROTOCOL_VARIANT) == DORSAL_ROOMI_S655_PLUS
            and not report.connected
        )

        if (prefix := report.gmmotors_302_mismatch) is not None:
            if prefix not in gmmotors_302.PREFIXES or self._discovery_info is not None:
                return self.async_abort(reason="gmmotors_302_receiver_mismatch")
            # A manual address can reveal its remote for the first time during verification.
            self._verify_form_shown = False
            self._manual_data = {**self._pending_entry, CONF_BLE_DEVICE_NAME: prefix}
            self._manual_data.pop(CONF_PROTOCOL_VARIANT, None)
            self._recheck_answers = True
            profile = setup_profile_for(self._manual_data)
            assert profile is not None
            return self._show_profile_questions(
                profile, self._manual_data, {CONF_PROTOCOL_VARIANT: "invalid_variant_for_bed_type"}
            )

        if (name := report.sync_remote_mismatch) is not None:
            self._verify_form_shown = False
            self._manual_data = {**self._pending_entry, CONF_BLE_DEVICE_NAME: name}
            self._manual_data.pop(CONF_PROTOCOL_VARIANT, None)
            self._recheck_answers = True
            profile = setup_profile_for(self._manual_data)
            assert profile is not None
            return self._show_profile_questions(
                profile, self._manual_data, {CONF_PROTOCOL_VARIANT: "ergomotion_sync_select_remote"}
            )

        if report.alya_transport_valid is False:
            self._verify_form_shown = False
            self._manual_data = dict(self._pending_entry)
            self._recheck_answers = True
            profile = setup_profile_for(self._manual_data)
            assert profile is not None
            return self._show_profile_questions(profile, self._manual_data, {CONF_PROTOCOL_VARIANT: "alya_layout_invalid"})

        if (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_CHEERS_SMART_BUTLER
            and not report.cheers_smart_butler_gatt_valid
        ):
            return self.async_abort(reason="cheers_smart_butler_gatt")

        if report.secret_motionbed_gatt_valid is False:
            return self.async_abort(reason="secret_motionbed_gatt")

        if (
            bed_type == BED_TYPE_SEALY_SMART_LIFE
            and self._migration is None
            and not self._sealy_smart_life_verified(self._pending_entry)
        ):
            return self.async_abort(reason="sealy_smart_life_gatt")

        if report.calma_uart_valid is False:
            return self.async_abort(reason="calma_receiver_mismatch")

        if report.dandy_home_writer_valid is False:
            return self.async_abort(reason="dandy_home_receiver_mismatch")

        if report.electrobed_transport_valid is False:
            return self.async_abort(reason="electrobed_receiver_mismatch")

        if report.ergoguest_transport_valid is False and self._migration is None:
            return self.async_abort(reason="ergoguest_receiver_mismatch")

        if report.ambient_transport_valid is False:
            return self.async_abort(reason="ambient_receiver_mismatch")

        if report.vindo_transport_valid is False:
            return self.async_abort(reason="vindo_receiver_mismatch")

        if report.leva_receiver_valid is False:
            self._verify_form_shown = False
            self._manual_data = dict(self._pending_entry)
            self._recheck_answers = True
            profile = setup_profile_for(self._manual_data)
            assert profile is not None
            return self._show_profile_questions(
                profile, self._manual_data, {CONF_PROTOCOL_VARIANT: "leva_receiver_mismatch"}
            )

        if self._migration is not None:
            selecting_vindo = self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_VINDO
            retained_vindo_link = selecting_vindo and async_get_connect_lock(
                self.hass, self._pending_entry[CONF_ADDRESS]
            ).retained_setup_client is not None
            # Optional Vindö verification can proceed if the probe was
            # unreachable after releasing the old link.
            allow_unreachable_vindo = (
                selecting_vindo
                and not self._migration_requires_check
                and isinstance(probe, CapabilityReport)
                and release_error is None
            )
            if (
                report.roewa_profile_valid is not False
                and not retained_vindo_link
                and not axis_unverified
                and not medeli_lace_unverified
                and (
                    not _is_purple_smart_base(self._pending_entry)
                    or self._purple_probe_verified(self._pending_entry)
                )
                and (self._migration_verified or allow_unreachable_vindo)
            ):
                return await self._async_create_selected_app_entry(
                    title=self._pending_title
                    or self._pending_entry.get(CONF_NAME, "Adjustable Bed"),
                    data=self._pending_entry,
                )
            if (
                user_input is not None
                and self._verify_form_shown
                and user_input.get("action") == "keep"
            ):
                return await self.async_step_migration_keep()
            if (
                user_input is not None
                and self._verify_form_shown
                and user_input.get("action") == "retry"
            ):
                self._verify_form_shown = False
                self._async_start_probe_operation()
                return await self.async_step_setup_progress()
            self._verify_form_shown = True
            return await self._async_show_migration_failure(
                "verify_connection",
                release_error or await self._migration_probe_failure(
                    probe if isinstance(probe, CapabilityReport) else None
                ),
            )

        if report.langjue_receiver_valid is False:
            self._verify_form_shown = False
            self._selected_bed_type = BED_TYPE_LANGJUE
            self._selected_protocol_variant = self._pending_entry.get(CONF_PROTOCOL_VARIANT)
            self._operation = None
            self._pending_entry = None
            self._pending_title = None
            return await self.async_step_manual(errors={"base": "langjue_receiver_mismatch"})

        submitted = user_input if self._verify_form_shown else None
        if report.dorsal_endpoint_error is not None and (
            roomi_unverified or (submitted is not None and submitted.get("action") != "retry")
        ):
            self._verify_form_shown = False
            self._manual_data = dict(self._pending_entry)
            self._recheck_answers = True
            profile = setup_profile_for(self._manual_data)
            assert profile is not None
            return self._show_profile_questions(
                profile, self._manual_data, {CONF_PROTOCOL_VARIANT: report.dorsal_endpoint_error}
            )

        ergo_wellness_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ERGO_WELLNESS and not report.connected
        )
        movita_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MOVITA
            and (not report.connected or report.movita_transport_valid is not True)
        )
        qualified_keeson_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) in QUALIFIED_KEESON_RECEIVERS
            and (not report.connected or report.qualified_keeson_receiver_valid is not True)
        )
        purple_unverified = (
            _is_purple_smart_base(self._pending_entry)
            and not self._purple_probe_verified(self._pending_entry)
        )
        flexx_link_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_FLEXX_LINK
            and (not report.connected or report.flexx_transport_valid is not True)
        )
        mpe_v2_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MPE_V2
            and (report.mpe_v2_receiver_valid is not True or not report.connected)
        )
        dandy_home_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DANDY_HOME
            and report.dandy_home_writer_valid is not True
        )
        duroflex_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_DUROFLEX_WAVE
            and (report.duroflex_receiver_valid is not True or not report.connected)
        )
        beyosa_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_BEYOSA
            and (result is None or not result.succeeded)
        )
        easy_rest_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_EASY_REST
            and not report.easy_rest_receiver_valid
        )
        a8rm_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) in VERIFIED_A8RM_APPS
            and (not report.connected or not report.a8rm_receiver_verified)
        )
        qms_trimix_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_QMS_TRIMIX
            and (not report.connected or not report.qms_trimix_receiver_valid)
        )
        softide_335_unverified = bed_type == BED_TYPE_SOFTIDE_335 and (
            result is None or not result.succeeded or not report.softide_335_receiver_valid
        )
        comfortbase_ore_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_COMFORTBASE_ORE
            and (not report.connected or not report.comfortbase_ore_receiver_valid)
        )
        lattoflex_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_LATTOFLEX
            and (not report.connected or report.lattoflex_axis_mask is None)
        )
        jingzao_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_JD_JINGZAO
            and (not report.connected or not report.jd_jingzao_receiver_valid)
        )
        legacy_remote_unverified = bed_type in (BED_TYPE_OKIN_REMOTE_BTS, *OKIN_LEGACY_REMOTE_BED_TYPES) and not report.connected
        # A new Sleep Assist entry can be saved before the bed wakes up.
        # An offline retry cannot clear a mismatch seen on a live link.
        offline_sleep_assist = (
            bed_type == BED_TYPE_SLEEP_ASSIST_PRO
            and self._migration is None
            and isinstance(probe, CapabilityReport)
            and report.freshness not in (None, FreshnessStatus.FRESH)
            and _sleep_assist_pro_receiver(self._pending_entry) not in self._sleep_assist_disproved
        )
        roles_unverified = (
            (bed_type in _ROLE_CHECK_TYPES or _is_dreamotion_108(self._pending_entry))
            and (result is None or not result.succeeded)
            and not offline_sleep_assist
        )
        emons_unverified = bed_type == BED_TYPE_EMONS and not report.emons_receiver_valid
        mlily_classic_unverified = bed_type == BED_TYPE_MLILY_CLASSIC and (
            result is None or not result.succeeded or not report.mlily_classic_transport_valid
        )
        iflex_unverified = (
            bed_type in _OKIN_5A_RECEIVER_KEYS
            and (not report.connected or report.iflex_verified_bed_type != bed_type)
        )
        mattress1st_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_MATTRESS1ST
            and (not report.connected or not report.mattress1st_receiver_valid)
        )
        titan_10_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_ORTHO_TITAN_10
            and not self._ortho_titan_10_verified()
        )
        zinus_unverified = bed_type == BED_TYPE_ZINUS and (result is None or not result.succeeded)
        motion_unverified = bed_type in JIECANG_MOTION_APPS and (
            not report.connected or report.writable_count != 1
        )
        aeroflex_unverified = bed_type == BED_TYPE_AEROFLEX and (
            result is None or not result.succeeded or not report.aeroflex_receiver_valid
        )
        smart_zone_unverified = bed_type in (BED_TYPE_SMART_AIR_BED, *PV20_BED_TYPES) and (
            not report.connected or report.writable_count != 1
        )
        tsi_rfp_unverified = bed_type == BED_TYPE_TSI_RFP and (
            not report.connected or report.writable_count != 1
        )
        stareep_unverified = bed_type == BED_TYPE_STAREEP and not self._stareep_probe_valid(self._pending_entry, report)
        okin_gateway_unverified = (
            self._pending_entry.get(CONF_BED_TYPE) in OKIN_GATEWAY_APP_TYPES
            and (not report.connected or not report.okin_gateway_receiver_valid)
        )
        dr_oz_unverified = _is_dr_oz(self._pending_entry) and (result is None or not result.succeeded)
        checked_ore_unverified = _is_checked_ore(self._pending_entry) and (result is None or not result.succeeded)
        aminach_control_unverified = bed_type == BED_TYPE_AMINACH_CONTROL and (
            result is None or not result.succeeded or not report.aminach_control_route_valid
        )
        aeroflex_bed_unverified = bed_type == BED_TYPE_AEROFLEX_BED and (
            result is None or not result.succeeded
        )
        sync_unverified = (
            bed_type == BED_TYPE_ERGOMOTION_SYNC
            and not self._sync_probe_verified(self._pending_entry)
        )
        transport_mismatch = (
            sync_unverified
            or report.yzm_p1_receiver_valid is False
            or report.richmat_blbm_receiver_error is not None
            or medeli_lace_unverified
            or (
                cheers.is_five_star(bed_type, self._pending_entry.get(CONF_PROTOCOL_VARIANT))
                and (result is None or not result.succeeded or report.cheers_smart_bed_writer_valid is not True)
            )
            or (bed_type == BED_TYPE_DUNLOPILLO_OFFLINE and report.writable_count != 1)
            or aeroflex_bed_unverified or aminach_control_unverified or axis_unverified or qms_trimix_unverified or mattress1st_unverified or okin_gateway_unverified
            or iflex_unverified or emons_unverified or softide_335_unverified
            or dr_oz_unverified or checked_ore_unverified or beyosa_unverified or easy_rest_unverified or a8rm_unverified
            or comfortbase_ore_unverified or dandy_home_unverified or lattoflex_unverified
            or legacy_remote_unverified or roles_unverified
            or duroflex_unverified
            or jingzao_unverified or qualified_keeson_unverified or purple_unverified
            or ergo_wellness_unverified or movita_unverified or mpe_v2_unverified or titan_10_unverified
            or mlily_classic_unverified
            or aeroflex_unverified
            or (bed_type in (*LOWRIDER_CODEC_BED_TYPES, BED_TYPE_LUNA, BED_TYPE_AI_MATTRESS, BED_TYPE_SENSAI) and (not report.connected or report.writable_count != 1))
            or (bed_type == BED_TYPE_SMARTLIFE and (result is None or not result.succeeded or not report.smartlife_verified))
            or smart_zone_unverified
            or tsi_rfp_unverified or motion_unverified
            or (bed_type == BED_TYPE_MORPHEUS and not report.morpheus_receiver_valid)
            or (bed_type == BED_TYPE_SLEEPTONE and report.sleeptone_gatt_valid is None)
            or (bed_type == BED_TYPE_ADJUSTABLE_LIFT_BED and (result is None or not result.succeeded))
            or (
                bed_type in SONIC_RECEIVER_TYPES
                and (result is None or not result.succeeded or not report.beyond_sleep_receiver_valid)
            )
            or flexx_link_unverified
            or stareep_unverified
            or zinus_unverified
            or (bed_type in OKIN_KEY_REMOTE_BED_TYPES and report.flex_remote_receiver_valid is not True)
            or (bed_type == BED_TYPE_LP_COMFORT and report.lp_comfort_product is None)
            or (bed_type in MOTECK_ADAPTER_BED_TYPES and (result is None or not result.succeeded))
            or (_is_garvee(self._pending_entry) and not report.garvee_receiver_valid)
            or (bed_type == BED_TYPE_DAUPHIN and not report.dauphin_receiver_valid)
            or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_HILDING_ANDERS
                and not report.hilding_anders_receiver_valid
            )
            or harlequin_unverified
            or (bed_type == BED_TYPE_BANVILLE and report.banville_receiver_valid is not True)
            or (
                svenson.is_route(bed_type, self._pending_entry.get(CONF_PROTOCOL_VARIANT))
                and (result is None or not result.succeeded or report.sven_transport_valid is not True)
            )
            or (bed_type == BED_TYPE_DEWERT_SMART_REMOTE and not report.dewert_smart_remote_receiver_valid)
            or roomi_unverified
        ) or report.avocado_refresh_incomplete or any(valid is False for valid in (
            report.gmcontrol_writer_valid,
            report.bedtech_transport_valid,
            report.cheers_smart_bed_writer_valid,
            report.sven_transport_valid,
            report.easyctrl_transport_valid,
            report.roewa_profile_valid,
            report.konfurt_transport_valid,
            report.avocado_transport_valid,
            report.jerome_writer_valid,
            report.atlas_lift_transport_valid,
            report.topcare_transport_valid,
            report.comfort_bed_transport_valid,
            report.flexx_transport_valid,
            report.nordic_ergo_transport_valid,
            report.kingkoil_transport_valid,
            report.scott_living_transport_valid,
            report.ortho_falcon_transport_valid,
        )) or (
            self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_HASTENS
            and report.hastens_receiver_valid is not True
        )
        if user_input is not None and self._verify_form_shown:
            if user_input.get("action") == "retry":
                self._verify_form_shown = False
                self._async_start_probe_operation()
                return await self.async_step_setup_progress()
            if axis_unverified and user_input.get("action") == "change_receiver":
                self._verify_form_shown = False
                self._operation = None
                self._selected_bed_type = BED_TYPE_AXIS
                self._selected_protocol_variant = self._pending_entry.get(CONF_PROTOCOL_VARIANT)
                self._pending_entry = self._pending_title = None
                self._discovery_info = None
                self._typed_address = None
                return await self.async_step_manual()
            if transport_mismatch and not medeli_lace_link_open and user_input.get("action") == "change_app":
                self._verify_form_shown = False
                self._operation = None
                if self._discovery_info is None:
                    self._typed_address = self._pending_entry[CONF_ADDRESS]
                return await self._async_search_every_app()
        if (
            user_input is not None
            and self._verify_form_shown
            and not transport_mismatch
        ):
            if report.mattresspoint_uart_valid is False:
                self._verify_form_shown = False
                self._manual_data = dict(self._pending_entry)
                self._recheck_answers = True
                profile = setup_profile_for(self._manual_data)
                assert profile is not None
                return self._show_profile_questions(
                    profile, self._manual_data, {CONF_PROTOCOL_VARIANT: "mattresspoint_gatt"}
                )
            if report.sleeptime_uart_valid is False or report.sleeptone_gatt_valid is False:
                error = "sleeptone_gatt" if report.sleeptone_gatt_valid is False else "sleeptime_gatt"
                self._verify_form_shown = False
                self._manual_data = dict(self._pending_entry)
                self._recheck_answers = True
                profile = setup_profile_for(self._manual_data)
                assert profile is not None
                return self._show_profile_questions(
                    profile, self._manual_data, {CONF_PROTOCOL_VARIANT: error}
                )
            if report.truemotion_transport_valid is False:
                self._verify_form_shown = False
                self._manual_data = dict(self._pending_entry)
                self._recheck_answers = True
                profile = setup_profile_for(self._manual_data)
                assert profile is not None
                return self._show_profile_questions(
                    profile, self._manual_data, {CONF_BLE_DEVICE_NAME: "truemotion_gatt"},
                )
            if report.starcode_transport_valid is False or (
                self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_STARCODE_ABM5_4
                and not self._pending_entry.get(CONF_STARCODE_TRANSPORT_SELECTOR)
            ):
                self._verify_form_shown = False
                self._manual_data = dict(self._pending_entry)
                self._recheck_answers = True
                profile = setup_profile_for(self._manual_data)
                assert profile is not None
                return self._show_profile_questions(
                    profile,
                    self._manual_data,
                    {CONF_STARCODE_TRANSPORT_SELECTOR: "starcode_app_invalid"},
                )
            return await self._async_create_selected_app_entry(
                title=self._pending_title
                or self._pending_entry.get(CONF_NAME, "Adjustable Bed"),
                data=self._pending_entry,
            )

        schema: dict[vol.Marker, Any] = {}
        if transport_mismatch:
            actions = ["retry"] if medeli_lace_link_open else ["retry", "change_app"]
            if axis_unverified:
                actions.insert(1, "change_receiver")
            schema[vol.Required("action", default="retry")] = SelectSelector(
                SelectSelectorConfig(
                    options=actions,
                    mode=SelectSelectorMode.LIST,
                    translation_key="verify_action",
                )
            )
        elif (
            report.freshness is not None and report.freshness is not FreshnessStatus.FRESH
        ) or self._pending_pairing_window_closed(report):
            schema[vol.Required("action", default="finish")] = SelectSelector(
                SelectSelectorConfig(
                    options=["finish", "retry"],
                    mode=SelectSelectorMode.LIST,
                    translation_key="verify_action",
                )
            )

        self._verify_form_shown = True
        step_id = "verify_connection"
        if ergo_wellness_unverified:
            step_id = "retry_ergo_wellness"
        elif movita_unverified:
            step_id = "retry_movita_receiver"
        elif report.smartrest_backend_error is not None:
            step_id = "retry_smartrest_backend"
        elif qualified_keeson_unverified:
            step_id = f"retry_{self._pending_entry[CONF_BED_TYPE]}_receiver"
        elif beyosa_unverified:
            step_id = "retry_beyosa_receiver"
        elif mlily_classic_unverified:
            step_id = "retry_mlily_classic_receiver"
        elif a8rm_unverified:
            step_id = (
                "retry_richmat_easy_rest_receiver"
                if self._pending_entry.get(CONF_BED_TYPE) == BED_TYPE_RICHMAT_EASY_REST
                else "retry_bedtech_receiver"
            )
        elif qms_trimix_unverified:
            step_id = "retry_qms_trimix_receiver"
        elif lattoflex_unverified:
            step_id = "retry_lattoflex_receiver"
        elif comfortbase_ore_unverified:
            step_id = "retry_comfortbase_ore_receiver"
        elif jingzao_unverified:
            step_id = "retry_jd_jingzao_receiver"
        elif iflex_unverified:
            step_id = f"retry_{bed_type}_receiver"
        elif mattress1st_unverified:
            step_id = "retry_mattress1st_receiver"
        elif roomi_unverified:
            step_id = "retry_roomi_receiver"
        capabilities = ""
        if release_error:
            capabilities = release_error
        elif sync_unverified and report.error:
            capabilities = report.error
        elif medeli_lace_unverified:
            capabilities = (
                await self._format_capabilities(report)
                if report.disconnect_failed or not report.error else report.error
            )
        elif axis_error is not None:
            capabilities = await _async_translation(
                self.hass, "exceptions", f"{axis_error}.message", report.error or "",
            )
        elif dr_oz_unverified and report.error and report.freshness is FreshnessStatus.FRESH:
            capabilities = await self._dr_oz_probe_error(report)
        elif checked_ore_unverified and report.error:
            capabilities = report.error
        elif report.smartrest_backend_error is not None:
            capabilities = await self._smartrest_backend_failure(report.smartrest_backend_error)
        elif qualified_keeson_unverified and self._pending_entry[CONF_BED_TYPE] == BED_TYPE_TITAN_ENSO:
            capabilities = report.error or await self._format_capabilities(report)
        elif roles_unverified and report.freshness is not FreshnessStatus.FRESH:
            capabilities = await self._format_capabilities(report)
        elif (
            aeroflex_bed_unverified or qms_trimix_unverified or a8rm_unverified or comfortbase_ore_unverified
            or lattoflex_unverified or legacy_remote_unverified or roles_unverified
        ):
            if report.freshness is FreshnessStatus.FRESH:
                capabilities = report.error or ""
        elif (
            qualified_keeson_unverified
            and self._pending_entry.get(CONF_BED_TYPE) in (BED_TYPE_LUFFABENZPRO3, BED_TYPE_OKIN_COWAY, BED_TYPE_SHERWOOD, BED_TYPE_TEMPUR_CHINA)
            and report.freshness is FreshnessStatus.FRESH
            and report.error
        ):
            capabilities = report.error
        elif jingzao_unverified:
            capabilities = await self._jd_jingzao_failure_reason(report)
        elif purple_unverified:
            capabilities = report.error or await self._format_capabilities(report)
        elif iflex_unverified:
            if (error := report.iflex_receiver_error) is not None:
                capabilities = await _async_translation(
                    self.hass, "exceptions", f"{error}.message", report.error or ""
                )
        elif aeroflex_unverified or mattress1st_unverified or stareep_unverified:
            capabilities = report.error or ""
        elif softide_335_unverified:
            capabilities = report.error or await self._format_capabilities(report)
        elif not movita_unverified or report.movita_transport_valid is False:
            capabilities = await self._format_capabilities(report)
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(schema),
            description_placeholders={
                "name": self._pending_entry.get(CONF_NAME) or self._pending_entry[CONF_ADDRESS],
                "capabilities": capabilities,
            },
        )

    async def async_step_retry_ergo_wellness(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry or change the app when Ergo Wellness did not pass its required check."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_beyosa_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required Beyosa endpoint check, or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_mlily_classic_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry or choose another app after the required MLILY transport check."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_movita_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the required Movita receiver check, or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_titan_enso_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry verification or choose a different app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_gardaflex_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the required Gardaflex receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_hugel_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the required Hugel receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_okin_coway_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry verification or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_luffabenzpro3_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry verification or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_soflier_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the required Soflier receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_sherwood_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the Sherwood Bedding receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_tempur_china_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_smartrest_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required Smartrest receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_smartrest_backend(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the check after changing Bluetooth adapters or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_bedtech_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry verification or choose a different app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_richmat_easy_rest_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the Easy Rest receiver check, or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_qms_trimix_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry or change the app after the required receiver check."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_lattoflex_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the required Lattoflex receiver check."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_comfortbase_ore_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required ComfortBase receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_mattress1st_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the read-only Mattress1st receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_m_firm_900_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required M-Firm 900 receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_rize_contempo_iii_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required Rize receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_rize_aviada_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the Aviada receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_rize_clarity_ii_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required Rize receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_jerome_c3_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required Jerome's C3 receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_power_bob_ultra_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_ifit_transformer_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_jd_jingzao_receiver(
        self, user_input: dict[str, Any] | None = None,
    ) -> ConfigFlowResult:
        """Retry the required receiver check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_retry_roomi_receiver(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Retry the required Roomi connection check or choose another app."""
        return await self.async_step_verify_connection(user_input)

    async def async_step_verify_octo_pin(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Finish after PIN acceptance, or let the user correct and retry.

        A check that could not reach a verdict (a sleeping or out-of-range bed)
        also offers to finish without it; a PIN the bed refused blocks setup.
        """
        assert self._pending_entry is not None
        result = self.operation.result
        report = result.payload if result is not None else None
        status = (
            report.octo_pin_status
            if isinstance(report, CapabilityReport) and report.octo_pin_status is not None
            else OctoPinStatus.INCONCLUSIVE
        )
        errors: dict[str, str] = {}
        if user_input is not None and self._pin_form_shown:
            title = self._pending_title or self._pending_entry.get(CONF_NAME, "Adjustable Bed")
            if status.allows_setup:
                if self._migration is not None:
                    # Reconfigure saves only after its review is applied.
                    return await self._async_create_selected_app_entry(
                        title=title, data=self._pending_entry
                    )
                return self.async_create_entry(title=title, data=self._pending_entry)
            pin = normalize_octo_pin(user_input.get(CONF_OCTO_PIN, ""))
            finish = (
                status is OctoPinStatus.INCONCLUSIVE and user_input.get("action") == "finish"
            )
            if not is_valid_octo_pin(pin):
                errors[CONF_OCTO_PIN] = "invalid_pin"
            elif finish:
                self._pending_entry[CONF_OCTO_PIN] = pin
                if self._migration is not None:
                    return await self._async_create_selected_app_entry(
                        title=title, data=self._pending_entry
                    )
                return self.async_create_entry(title=title, data=self._pending_entry)
            else:
                self._pending_entry[CONF_OCTO_PIN] = pin
                self._pin_form_shown = False
                self._async_start_probe_operation()
                return await self.async_step_setup_progress()

        schema: dict[vol.Marker, Any] = {}
        if not status.allows_setup:
            errors.setdefault("base", f"octo_pin_{status.value}")
            # A suggestion, not a default: a PIN the user clears must stay cleared.
            schema[
                vol.Optional(
                    CONF_OCTO_PIN,
                    description={"suggested_value": self._pending_entry.get(CONF_OCTO_PIN, "")},
                )
            ] = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))
        if status is OctoPinStatus.INCONCLUSIVE:
            schema[vol.Required("action", default="retry")] = SelectSelector(
                SelectSelectorConfig(
                    options=["retry", "finish"],
                    mode=SelectSelectorMode.LIST,
                    translation_key="verify_action",
                )
            )
        self._pin_form_shown = True
        return self.async_show_form(
            step_id="verify_octo_pin",
            data_schema=vol.Schema(schema),
            errors=errors,
            description_placeholders={
                "name": self._pending_title or self._pending_entry.get(CONF_NAME, "Adjustable Bed"),
                "result": await _async_translation(
                    self.hass,
                    "config",
                    f"step.verify_octo_pin.data_description.outcome_{status.value}",
                    _OCTO_PIN_MESSAGES[status],
                ),
            },
        )

    async def async_step_verify_ibedflex_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the user code only when the mattress refuses the default one."""
        assert self._pending_entry is not None
        result = self.operation.result
        report = result.payload if result is not None else None
        if (
            not isinstance(report, CapabilityReport)
            or report.ibedflex_code_status is not CodeStatus.REFUSED
        ):
            return await self.async_step_verify_connection()
        # A code of the user's own was refused, not just the default.
        errors = {"base": "ibedflex_code"} if CONF_IBEDFLEX_USER_CODE in self._pending_entry else {}
        if user_input is not None and self._pin_form_shown:
            code = user_input.get(CONF_IBEDFLEX_USER_CODE)
            if valid_ibedflex_code(code):
                self._pending_entry[CONF_IBEDFLEX_USER_CODE] = code
                self._pin_form_shown = False
                self._async_start_probe_operation()
                return await self.async_step_setup_progress()
            errors = {CONF_IBEDFLEX_USER_CODE: "invalid_pin"}
        self._pin_form_shown = True
        return self.async_show_form(
            step_id="verify_ibedflex_code",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_IBEDFLEX_USER_CODE): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    )
                }
            ),
            errors=errors,
            description_placeholders={
                "name": self._pending_title or self._pending_entry.get(CONF_NAME, "Adjustable Bed"),
            },
        )

    async def async_step_diagnostic(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle unsupported BLE device browsing."""
        if user_input is not None:
            address = user_input[CONF_ADDRESS]
            if address == "manual":
                _LOGGER.debug("User selected manual entry for BLE browser")
                return await self.async_step_diagnostic_manual()

            _LOGGER.info("User selected device from BLE browser: %s", address)
            discovery_info = self._all_ble_devices[address]
            return await self._async_abort_diagnostic_browser(
                address=discovery_info.address.upper(),
                name=discovery_info.name,
                source=getattr(discovery_info, "source", None),
                connectable=getattr(discovery_info, "connectable", None),
            )

        _LOGGER.debug("Scanning for all BLE devices for browser mode...")

        all_discovered = get_discovered_service_info(
            self.hass,
            include_non_connectable=True,
        )
        _LOGGER.debug(
            "Total BLE devices visible for browser mode: %d",
            len(all_discovered),
        )

        # Filter out already configured devices
        current_addresses = {addr.upper() for addr in self._async_current_ids() if addr is not None}

        self._all_ble_devices = {}
        for discovery_info in all_discovered:
            if discovery_info.address.upper() in current_addresses:
                continue
            # A second scanner may only have a cached name. Keep the first matching scan.
            previous = self._all_ble_devices.get(discovery_info.address)
            if previous is None or not delavender.candidate_name(previous):
                self._all_ble_devices[discovery_info.address] = discovery_info

        _LOGGER.info(
            "BLE browser: found %d unconfigured BLE devices",
            len(self._all_ble_devices),
        )

        if not self._all_ble_devices:
            _LOGGER.info("No BLE devices found in either scanner view, showing manual entry form")
            return await self.async_step_diagnostic_manual()

        # Sort devices: named devices first (alphabetically), then MAC-only/unnamed
        sorted_devices = sorted(
            self._all_ble_devices.items(),
            key=lambda x: (is_mac_like_name(x[1].name), (x[1].name or "").lower()),
        )
        devices = await self._async_device_rows("diagnostic", sorted_devices)
        devices.append(
            SelectOptionDict(
                value="manual",
                label=await self._get_config_translation(
                    "step.diagnostic.data.manual", "Enter the address yourself"
                ),
            )
        )

        return self.async_show_form(
            step_id="diagnostic",
            data_schema=vol.Schema({vol.Required(CONF_ADDRESS): _SearchableSelect(devices)}),
        )

    async def async_step_diagnostic_manual(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle manual MAC address entry for BLE browser mode."""
        errors: dict[str, str] = {}

        if user_input is not None:
            address = user_input[CONF_ADDRESS].upper().replace("-", ":")

            if not is_valid_mac_address(address):
                errors["base"] = "invalid_mac_address"
            else:
                service_info, connectable = find_service_info_by_address(
                    self.hass,
                    address,
                    allow_non_connectable=True,
                )
                return await self._async_abort_diagnostic_browser(
                    address=address,
                    name=user_input.get(CONF_NAME) or getattr(service_info, "name", None),
                    source=getattr(service_info, "source", None),
                    connectable=connectable if service_info is not None else None,
                )

        return self.async_show_form(
            step_id="diagnostic_manual",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): str,
                    vol.Optional(CONF_NAME): str,
                }
            ),
            errors=errors,
        )


def _shown_option_values(schema_dict: dict[Any, Any]) -> dict[str, Any]:
    """Return the default value each field in the options form showed, validated
    the SAME way ``user_input`` was.

    HA validates submitted input against this schema before handing it back, so
    a raw default of ``"10"`` would mis-compare against the coerced ``10``.
    Validating an empty input through the same schema coerces the defaults
    identically, so the paired-options save can tell which fields the user really
    changed (and not clobber per-side values with mistyped "changes").
    """
    try:
        shown = cast("dict[str, Any]", vol.Schema(schema_dict)({}))
        # Match the options handler's conversion from the string-valued select,
        # and its resolution of an app entry to the plain bed type.
        if CONF_MOTOR_COUNT in shown:
            shown[CONF_MOTOR_COUNT] = int(shown[CONF_MOTOR_COUNT])
        if isinstance(shown.get(CONF_BED_TYPE), str):
            shown[CONF_BED_TYPE] = resolve_bed_type_choice(shown[CONF_BED_TYPE])[0]
        return shown
    except vol.Invalid:
        return {}


# What the Pairlink settings helpers import; pairlink_runtime loads cryptography.
_PAIRLINK_SETTINGS_MODULES: Final = ("beds.reverie.pairlink_profile", "beds.reverie.pairlink_runtime")


def _pairlink_settings_schema(
    hass: HomeAssistant,
    current_data: Mapping[str, Any],
) -> dict[vol.Marker, Any]:
    """Build private, per-target Pairlink role and credential fields."""
    local_sources: list[SelectOptionDict] = []
    try:
        from .beds.reverie.pairlink_profile import pairlink_host_adapter_inventory

        local_sources = [
            {"value": item.source, "label": f"{item.source} ({item.adapter})"}
            for item in pairlink_host_adapter_inventory(hass)
            if item.transport == "local" and item.active
        ]
    except Exception:
        local_sources = []

    current_source = current_data.get(CONF_PAIRLINK_HOST_SOURCE)
    if isinstance(current_source, str) and current_source and all(
        option["value"] != current_source for option in local_sources
    ):
        # Its help text says a saved adapter that is not active now stays listed.
        local_sources.append({"value": current_source, "label": current_source})
    source_selector: Any = (
        SelectSelector(
            SelectSelectorConfig(options=local_sources, mode=SelectSelectorMode.DROPDOWN)
        )
        if local_sources
        else TextSelector(TextSelectorConfig())
    )
    return {
        vol.Optional(
            CONF_PAIRLINK_ROLE,
            default=current_data.get(CONF_PAIRLINK_ROLE, PAIRLINK_ROLE_CENTRAL),
        ): SelectSelector(
            SelectSelectorConfig(
                options=[PAIRLINK_ROLE_CENTRAL, PAIRLINK_ROLE_PERIPHERAL],
                translation_key="pairlink_role",
                mode=SelectSelectorMode.LIST,
            )
        ),
        vol.Optional(
            CONF_PAIRLINK_HOST_SOURCE,
            default=current_source or "",
        ): source_selector,
        vol.Optional(
            CONF_PAIRLINK_HOME_ID,
            default=(
                ""
                if current_data.get(CONF_PAIRLINK_HOME_ID) is None
                else str(current_data[CONF_PAIRLINK_HOME_ID])
            ),
        ): TextSelector(TextSelectorConfig()),
        vol.Optional(
            CONF_PAIRLINK_PASSWORD_TEXT,
            default=current_data.get(CONF_PAIRLINK_PASSWORD_TEXT, "1122"),
        ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        vol.Optional(
            CONF_PAIRLINK_PASSWORD_HEX,
            default=current_data.get(CONF_PAIRLINK_PASSWORD_HEX, ""),
        ): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
    }


def _validate_pairlink_option_values(
    hass: HomeAssistant,
    current_data: Mapping[str, Any],
    values: dict[str, Any],
) -> dict[str, str]:
    """Validate only explicit Pairlink inputs and current selected-source evidence."""
    from .beds.reverie.pairlink_profile import (
        pairlink_host_adapter_inventory,
    )
    from .beds.reverie.pairlink_runtime import encode_pairlink_password, normalize_home_id

    errors: dict[str, str] = {}
    role = values.get(
        CONF_PAIRLINK_ROLE,
        current_data.get(CONF_PAIRLINK_ROLE, PAIRLINK_ROLE_CENTRAL),
    )
    if role not in (PAIRLINK_ROLE_CENTRAL, PAIRLINK_ROLE_PERIPHERAL):
        errors[CONF_PAIRLINK_ROLE] = "invalid_pairlink_role"
    else:
        values[CONF_PAIRLINK_ROLE] = role

    if role == PAIRLINK_ROLE_PERIPHERAL:
        source = values.get(CONF_PAIRLINK_HOST_SOURCE, current_data.get(CONF_PAIRLINK_HOST_SOURCE))
        inventory = pairlink_host_adapter_inventory(hass)
        matches = [
            item
            for item in inventory
            if item.source == source and item.transport == "local" and item.active
        ]
        if not isinstance(source, str) or not source or len(matches) != 1:
            errors[CONF_PAIRLINK_HOST_SOURCE] = "pairlink_local_source_unavailable"
        else:
            values[CONF_PAIRLINK_HOST_SOURCE] = source

    raw_home_id = values.get(CONF_PAIRLINK_HOME_ID, current_data.get(CONF_PAIRLINK_HOME_ID))
    home_id: int | None = None
    if raw_home_id not in (None, ""):
        try:
            parsed_home_id = (
                int(raw_home_id.strip(), 10) if isinstance(raw_home_id, str) else raw_home_id
            )
            if isinstance(parsed_home_id, bool) or not isinstance(parsed_home_id, int):
                raise TypeError("Pairlink HomeID must be an integer")
            home_id = parsed_home_id
            normalize_home_id(home_id)
        except (TypeError, ValueError):
            errors[CONF_PAIRLINK_HOME_ID] = "invalid_pairlink_home_id"
        else:
            values[CONF_PAIRLINK_HOME_ID] = home_id
    else:
        values[CONF_PAIRLINK_HOME_ID] = None

    # A blank value preserves caller-context provenance: runtime prefers the
    # current advertisement and uses the source-known 5566 default only when
    # that caller supplies no HomeID.

    password_text = values.get(
        CONF_PAIRLINK_PASSWORD_TEXT,
        current_data.get(CONF_PAIRLINK_PASSWORD_TEXT, "1122"),
    )
    password_hex = values.get(
        CONF_PAIRLINK_PASSWORD_HEX,
        current_data.get(CONF_PAIRLINK_PASSWORD_HEX),
    )
    if password_hex == "":
        password_hex = None
    try:
        encode_pairlink_password(
            password_text=password_text,
            password_hex=password_hex,
        )
    except (TypeError, ValueError):
        errors[CONF_PAIRLINK_PASSWORD_HEX if password_hex is not None else CONF_PAIRLINK_PASSWORD_TEXT] = (
            "invalid_pairlink_password"
        )
    else:
        values[CONF_PAIRLINK_PASSWORD_TEXT] = password_text
        values[CONF_PAIRLINK_PASSWORD_HEX] = password_hex
    return errors


class AdjustableBedOptionsFlow(
    EstimatedPositionsFlowMixin, BluetoothOperationMixin, OptionsFlowWithConfigEntry
):
    """Handle Adjustable Bed options."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize the options flow."""
        super().__init__(config_entry)
        self._pending_data: dict[str, Any] = {}
        self._pending_changed_data: dict[str, Any] = {}
        # The exact BlueZ record the user confirmed removing, captured at the
        # confirmation step so the removal cannot drift onto a different one.
        self._bond_removal_record: LocalBondRecord | None = None
        # True once the bond-removal result form has been drawn, and once its
        # state update has been applied. Both guard against Home Assistant
        # replaying the confirmation's input into the result step.
        self._bond_removal_result_shown: bool = False
        self._bond_removal_state_applied: bool = False
        # A separate-address pair has one bond per child. The side selection is
        # held for the whole confirmation/removal transaction so every lookup,
        # lock and persistence write targets the same address.
        self._bond_removal_side: str | None = None
        # Casper/Hush side support depends on the GATT service the bed exposes,
        # which is only known while connected. ``None`` means not checked yet.
        self._side_transport_supported: bool | None = None
        self._side_transport_probe_failed: bool = False

    def _remember_pending_changes(
        self,
        schema_dict: dict[Any, Any],
        user_input: dict[str, Any],
    ) -> None:
        """Preserve user edits that triggered a dependent-field rebuild."""
        shown = _shown_option_values(schema_dict)
        self._pending_changed_data.update(
            {
                key: value
                for key, value in user_input.items()
                if key != CONF_DISABLE_DISCOVERY and key in shown and shown[key] != value
            }
        )

    @staticmethod
    def _variant_for_bed_type(bed_type: str, data: dict[str, Any]) -> str:
        """Return a valid variant while rebuilding the form for a new bed type."""
        variants = get_variants_for_bed_type(bed_type)
        if not variants:
            return DEFAULT_PROTOCOL_VARIANT

        requested_variant = data.get(CONF_PROTOCOL_VARIANT, DEFAULT_PROTOCOL_VARIANT)
        # A profile may offer a setup route, such as entering a remote code,
        # that it validates and converts to a concrete variant on save.
        if (profile := setup_profile_for({**data, CONF_BED_TYPE: bed_type})) is not None:
            for question in profile.questions:
                if question.key == CONF_PROTOCOL_VARIANT and question.context_choices is None:
                    choices = question.options(data)
                    if choices is not None and isinstance(requested_variant, str) and requested_variant in choices:
                        return requested_variant
        if isinstance(requested_variant, str) and requested_variant in variants:
            return requested_variant
        if VARIANT_AUTO in variants:
            return VARIANT_AUTO
        return next(iter(variants))


    @staticmethod
    def _remove_irrelevant_bed_settings(data: dict[str, Any], bed_type: str) -> None:
        """Drop settings that belong only to the previously selected protocol.

        Every setting another bed type's profiles own goes (``app_profiles``);
        the rest follow the route's capabilities.
        """
        for key in foreign_settings(bed_type):
            data.pop(key, None)
        if bed_type == BED_TYPE_REVERIE_PAIRLINK:
            for key in (CONF_PAIRLINK_HOST_SOURCE, CONF_PAIRLINK_HOME_ID, CONF_PAIRLINK_PASSWORD_HEX):
                if data.get(key) in (None, ""):
                    data.pop(key, None)
        if not get_variants_for_bed_type(bed_type):
            data.pop(CONF_PROTOCOL_VARIANT, None)
        if bed_type != BED_TYPE_LEGGETT_OKIN:
            data.pop(CONF_LEGGETT_APP_PROFILE, None)
        if not supports_passive_position_reconciliation(bed_type):
            data.pop(CONF_PASSIVE_POSITION_RECONCILIATION, None)
        traits = bed_traits(bed_type)
        if traits.percentage_positions or not traits.position_feedback:
            data.pop(CONF_BACK_MAX_ANGLE, None)
            data.pop(CONF_LEGS_MAX_ANGLE, None)

    def _apply_bed_type_change_cleanup(
        self,
        new_data: dict[str, Any],
        bed_type: str,
        requested_variant: str,
    ) -> None:
        """Drop settings the newly saved protocol must not inherit (in place).

        A paired bed keeps its own copy of these settings per side, so the child
        descriptors are cleaned against their own bed type too - otherwise a
        protocol-specific leftover would survive on a side and win over the
        parent value.
        """
        # This preference is integration-wide. Remove any legacy per-entry
        # copy while saving unrelated options so it cannot become a second
        # source of truth.
        new_data.pop(CONF_DISABLE_DISCOVERY, None)
        previous_bed_type = self.config_entry.data.get(CONF_BED_TYPE)
        if not isinstance(previous_bed_type, str):
            previous_bed_type = BED_TYPE_DIAGNOSTIC
        previous_variant = self.config_entry.data.get(
            CONF_PROTOCOL_VARIANT,
            DEFAULT_PROTOCOL_VARIANT,
        )
        # These markers describe the old protocol's authentication requirements
        # and must not steer pairing for the new one. That includes the recorded
        # owner: leaving stale proxy provenance behind would keep blocking the
        # bond removal after the new protocol has established a perfectly
        # ordinary local bond.
        drop_bond_marker = requires_pairing(
            previous_bed_type, previous_variant
        ) != requires_pairing(
            bed_type,
            requested_variant,
        )
        if drop_bond_marker:
            new_data.pop(CONF_BLE_BOND_ESTABLISHED, None)
            new_data.pop(CONF_BLE_BOND_MARKER_UNRELIABLE, None)
            new_data.pop(CONF_BLE_BOND_CONTEXT, None)
        self._remove_irrelevant_bed_settings(new_data, bed_type)

        children = iter_children(new_data)
        if not children:
            return
        cleaned: list[dict[str, Any]] = []
        for child in children:
            child_data = dict(child)
            if drop_bond_marker:
                child_data.pop(CONF_BLE_BOND_ESTABLISHED, None)
                child_data.pop(CONF_BLE_BOND_MARKER_UNRELIABLE, None)
                child_data.pop(CONF_BLE_BOND_CONTEXT, None)
            child_bed_type = child_data.get(CONF_BED_TYPE)
            self._remove_irrelevant_bed_settings(
                child_data,
                child_bed_type if isinstance(child_bed_type, str) else bed_type,
            )
            cleaned.append(child_data)
        new_data[CONF_PAIR_CHILDREN] = cleaned

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Offer the settings form alongside the pairing and Bluetooth actions.

        Always a menu rather than going straight to the form, because removing a
        Bluetooth bond has to live somewhere a user can find it, and it must be
        clearly separate from deleting the config entry (issue #455). The
        paired-bed actions share the same menu; which one is offered depends on
        how this entry is paired.
        """
        menu_options = ["settings"]
        data = self.config_entry.data
        await async_import_profile(self.hass, setup_profile_for(data))
        if is_paired(data):
            if data.get(CONF_PAIR_MODE) == PAIR_MODE_SEPARATE_ADDRESS:
                menu_options.extend(["left_settings", "right_settings"])
            if can_swap_sides(data, self.config_entry.options):
                menu_options.append("swap_sides")
            menu_options.append(
                "revert_sides" if data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS else "unpair"
            )
        elif supports_single_address_pairing(
            data.get(CONF_BED_TYPE),
            data.get(CONF_PROTOCOL_VARIANT),
            resolved_variant=data.get(CONF_KAIDI_RESOLVED_VARIANT),
            capabilities=data.get("capabilities"),
            product_type=data.get(CONF_PRODUCT_TYPE),
            ble_device_name=data.get(CONF_BLE_DEVICE_NAME),
            address=data.get(CONF_ADDRESS),
        ):
            menu_options.append("pair_sides")
        menu_options.extend(self.estimate_menu_options())
        # A bed that never pairs has no bond to remove, unless one was recorded.
        may_hold_bond = any(
            side.get(CONF_BLE_BOND_ESTABLISHED)
            or side.get(CONF_BLE_BOND_CONTEXT)
            or requires_pairing(
                side.get(CONF_BED_TYPE) or data.get(CONF_BED_TYPE) or "",
                side.get(CONF_PROTOCOL_VARIANT, data.get(CONF_PROTOCOL_VARIANT)),
            )
            for side in (data, *iter_children(data))
        )
        if may_hold_bond and (
            data.get(CONF_ADDRESS)
            or (
                data.get(CONF_PAIR_MODE) == PAIR_MODE_SEPARATE_ADDRESS
                and bool(iter_children(data))
            )
        ):
            menu_options.append("remove_bond")
        return self.async_show_menu(step_id="init", menu_options=menu_options)

    def _keep_saved_route(self, new_data: dict[str, Any]) -> None:
        """Keep the saved route, even an unsaved automatic one: Reconfigure changes it."""
        saved = self.config_entry.data
        if CONF_PROTOCOL_VARIANT in saved:
            new_data[CONF_PROTOCOL_VARIANT] = saved[CONF_PROTOCOL_VARIANT]
        else:
            new_data.pop(CONF_PROTOCOL_VARIANT, None)

    def _async_flow_manager(self) -> Any:
        """Options flows are driven by their own manager, not the config one."""
        return self.hass.config_entries.options

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the options."""
        return await self._async_options_form(user_input, step_id="settings")

    async def async_step_left_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_receiver_settings(SIDE_LEFT, user_input)

    async def async_step_right_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._async_receiver_settings(SIDE_RIGHT, user_input)

    async def _async_receiver_settings(
        self, side: str, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult:
        """Edit one physical receiver without changing its partner or profile."""
        data = self.config_entry.data
        child = get_child(data, side)
        if data.get(CONF_PAIR_MODE) != PAIR_MODE_SEPARATE_ADDRESS or child is None:
            return self.async_abort(reason="pair_side_not_found")
        current = effective_child_data(data, side, self.config_entry.options)
        bed_type = current.get(CONF_BED_TYPE, BED_TYPE_DIAGNOSTIC)
        variant = current.get(CONF_PROTOCOL_VARIANT, DEFAULT_PROTOCOL_VARIANT)
        pulse_defaults = get_motor_pulse_defaults(bed_type, variant)
        adapters = get_available_adapters(self.hass)
        schema = _settings_fields(
            self.hass,
            current,
            bed_type,
            variant,
            [
                key
                for key in (CONF_PREFERRED_ADAPTER, CONF_CONNECTION_MODE, *_PULSE_FIELDS)
                if key not in _unused_generic_fields(bed_type, variant, current)
            ],
        )
        if bed_type == BED_TYPE_REVERIE_PAIRLINK:
            await async_import_modules(self.hass, *_PAIRLINK_SETTINGS_MODULES)
            schema.update(_pairlink_settings_schema(self.hass, current))
        _hide_owned_generic_fields(schema, bed_type, variant)
        # This receiver's own profile questions; the pair's shared form cannot
        # ask them, because each side may run another profile.
        questions = _configure_questions(current)
        await async_import_profile(self.hass, questions)
        context = FlowContext(self.hass, self.config_entry.entry_id)
        if questions is not None:
            # The route changes in Reconfigure, after the pair is separated.
            schema.update(
                _profile_question_schema(
                    questions,
                    current,
                    context,
                    advanced_section=False,
                    skip={CONF_PROTOCOL_VARIANT},
                )
            )
        errors: dict[str, str] = {}
        if user_input is not None:
            changes = dict(user_input)
            if bed_type == BED_TYPE_SEALY_SMART_LIFE:
                changes.pop(CONF_BLE_DEVICE_NAME, None)
            if richmat_blbm.is_route(bed_type, variant):
                # The declared question below is the only path to changing this layout.
                changes.pop(CONF_PRODUCT_TYPE, None)
            # Settings this receiver's answers no longer allow leave it.
            stale: frozenset[str] = frozenset()
            if bed_type == BED_TYPE_REVERIE_PAIRLINK:
                errors.update(
                    _validate_pairlink_option_values(
                        self.hass,
                        current,
                        changes,
                    )
                )
            parsed, pulse_errors = _parse_settings(changes, bed_type, pulse_defaults)
            changes.update(parsed)
            errors.update(pulse_errors)
            if not errors:
                shown = _shown_option_values(schema)
                changes = {key: value for key, value in changes.items() if shown.get(key) != value}
                if (
                    CONF_PREFERRED_ADAPTER in user_input
                    and current.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO) not in adapters
                ):
                    # A gone adapter showed as automatic; save that, not the stale one.
                    changes[CONF_PREFERRED_ADAPTER] = user_input[CONF_PREFERRED_ADAPTER]
                if changes.keys() & {CONF_MOTOR_PULSE_COUNT, CONF_MOTOR_PULSE_DELAY_MS}:
                    changes[CONF_MOTOR_PULSE_USER_SET] = True
                if questions is not None:
                    # Answers are stored under their own keys, never their form's.
                    asked = {
                        key
                        for question in questions.questions
                        for key in (question.key, _form_key(question))
                    }
                    changes = {key: value for key, value in changes.items() if key not in asked}
                    before = {**current, **changes}
                    answers = _profile_answers(questions, user_input, current, context)
                    answers.pop(CONF_PROTOCOL_VARIANT, None)
                    app_data = questions.staged(before, answers)
                    errors.update(questions.errors(app_data, context))
                    # A profile derives its settled values only from answers its
                    # checks accepted, as setup and single-entry Configure do.
                    if not errors:
                        # The answers, what normalizing corrected and the profile's
                        # own settled values belong to this receiver only.
                        changes.update(
                            {
                                key: value
                                for key, value in app_data.items()
                                if before.get(key) != value
                            }
                        )
                        changes.update(questions.settled(app_data))
                        stale = frozenset(current) - frozenset(app_data)
            if not errors:
                staged = {
                    key: value
                    for key, value in {**current, **changes}.items()
                    if key not in stale
                }
                kept = _limoss_remote_features_left(current, staged)
                if kept is not None:
                    # Light or massage turned off on this receiver: its OFF
                    # commands run first, and a failure keeps the saved setup.
                    if await _async_turn_off_limoss_remote_features(
                        loaded_runtime(self.hass, self.config_entry.entry_id),
                        *kept,
                        side=side,
                    ):
                        # Keep anything saved while the commands ran.
                        data = self.config_entry.data
                    else:
                        errors["base"] = "limoss_remote_feature_update_failed"
            if not errors:
                # Move shared overrides into both receivers before changing
                # one side, keeping unrelated entry-level options intact.
                options = inheritable_child_fields(self.config_entry.options)
                for receiver_side in PAIR_SIDES:
                    if options and (receiver := get_child(data, receiver_side)) is not None:
                        # Only what the receiver reads: never a setting its own
                        # profile owns, such as its route.
                        owned = side_owned_profile_fields(receiver)
                        data = with_updated_child(
                            data,
                            receiver_side,
                            {key: value for key, value in options.items() if key not in owned},
                        )
                self.hass.config_entries.async_update_entry(
                    self.config_entry,
                    data=with_updated_child(data, side, changes, remove=stale),
                )
                return self.async_create_entry(
                    title="",
                    data={
                        key: value
                        for key, value in self.config_entry.options.items()
                        if key not in options
                    },
                )
        return self.async_show_form(
            step_id=f"{side}_settings",
            data_schema=vol.Schema(schema),
            errors=_errors_on_shown_fields(errors, schema),
            description_placeholders={"name": child.get(CONF_NAME, side.title())},
        )

    async def async_step_unpair(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm splitting a paired bed back into two entries."""
        return await self._async_unpair_form(user_input, step_id="unpair")

    async def async_step_revert_sides(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm reverting a single-address paired surface."""
        return await self._async_unpair_form(user_input, step_id="revert_sides")

    async def _async_unpair_form(
        self, user_input: dict[str, Any] | None, *, step_id: str
    ) -> ConfigFlowResult:
        """Run the deferred reversible unpair transaction."""
        if user_input is not None and user_input.get("confirm"):
            entry_id = self.config_entry.entry_id

            async def finish_unpair() -> None:
                from . import async_unpair_entry

                entry = self.hass.config_entries.async_get_entry(entry_id)
                if entry is None:
                    return
                try:
                    await async_unpair_entry(self.hass, entry)
                except Exception:
                    _LOGGER.exception("Could not unpair config entry %s", entry_id)

            # The options flow belongs to the entry being removed. Schedule the
            # transaction after returning the flow result so HA never tears down
            # an entry while its own options flow is still executing.
            self.hass.async_create_task(finish_unpair(), f"adjustable_bed_unpair_{entry_id}")
            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
        )

    def _close_other_dialogs(self) -> None:
        """Close every other open dialog of this entry.

        One opened before a swap still means the old sides, so it would save to
        the wrong receiver, or swap the sides straight back.
        """
        entry_id = self.config_entry.entry_id
        entries = self.hass.config_entries
        for flow in entries.options.async_progress_by_handler(entry_id):
            if flow["flow_id"] != self.flow_id:
                entries.options.async_abort(flow["flow_id"])
        for flow in entries.flow.async_progress_by_handler(
            DOMAIN, match_context={"entry_id": entry_id}
        ):
            entries.flow.async_abort(flow["flow_id"])
        issues = ir.async_get(self.hass)
        # Home Assistant 2026.11 types this as optional.
        if (repairs := repairs_flow_manager(self.hass)) is None:
            return
        for flow in repairs.async_progress_by_handler(DOMAIN):
            issue = issues.async_get_issue(DOMAIN, flow["context"]["issue_id"])
            if issue is not None and issue.config_entry_id == entry_id:
                repairs.async_abort(flow["flow_id"])

    async def async_step_swap_sides(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm making the left receiver the right one, and the reverse."""
        entry = self.config_entry
        if user_input is not None and user_input.get("confirm"):

            async def finish_swap() -> None:
                try:
                    await async_swap_sides(self.hass, entry)
                except Exception:
                    _LOGGER.exception("Could not swap the sides of %s", entry.entry_id)

            self._close_other_dialogs()
            # The swap unloads the entry this flow belongs to, so it runs once
            # the flow has finished. The options stay as they are.
            self.hass.async_create_task(
                finish_swap(), f"adjustable_bed_swap_sides_{entry.entry_id}"
            )
            return self.async_create_entry(title="", data=dict(entry.options))

        names = receiver_names(self.hass, entry)
        return self.async_show_form(
            step_id="swap_sides",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
            description_placeholders={
                "left": names[SIDE_LEFT],
                "right": names[SIDE_RIGHT],
                "new_left": name_after_swap(names[SIDE_RIGHT], SIDE_RIGHT),
                "new_right": name_after_swap(names[SIDE_LEFT], SIDE_LEFT),
            },
        )

    async def async_step_pair_sides(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Enable the reversible left/right/both surface on one BLE address."""
        runtime = loaded_runtime(self.hass, self.config_entry.entry_id)
        from .coordinator import AdjustableBedCoordinator

        controller = (
            runtime.capability_controller if isinstance(runtime, AdjustableBedCoordinator) else None
        )
        needs_transport_proof = single_address_pairing_needs_proof(
            self.config_entry.data.get(CONF_BED_TYPE),
            self.config_entry.data.get(CONF_PROTOCOL_VARIANT),
            address=self.config_entry.data.get(CONF_ADDRESS),
            capabilities=self.config_entry.data.get("capabilities"),
        )
        transport_not_connected = False
        if needs_transport_proof and self._side_transport_supported is None:
            if runtime is not None and runtime.is_connected and controller is not None:
                self._side_transport_supported = bool(
                    controller.supports_single_address_pairing
                )
            elif runtime is None or (self._side_transport_probe_failed and user_input is None):
                transport_not_connected = True
            else:
                # These beds usually hand their connection back a second after
                # each command, so connect on demand instead of asking the user
                # to catch a live connection.
                self._side_transport_probe_failed = False
                self.async_begin_operation(
                    name=self.config_entry.title,
                    action=SetupAction.CONNECTING,
                    placeholders={"name": self.config_entry.title},
                )
                return await self.async_step_pair_sides_probe()
        motomotion_unsupported = self.config_entry.data.get(CONF_BED_TYPE) == BED_TYPE_MOTOMOTION and not supports_single_address_pairing(BED_TYPE_MOTOMOTION, ble_device_name=self.config_entry.data.get(CONF_BLE_DEVICE_NAME))
        if (
            motomotion_unsupported
            or transport_not_connected
            or self._side_transport_supported is False
            or (
                not needs_transport_proof
                and controller is not None
                and not controller.supports_single_address_pairing
            )
        ):
            return self.async_show_form(
                step_id="pair_sides",
                data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
                errors={
                    "base": (
                        "casper_pairing_needs_connection"
                        if transport_not_connected
                        else "single_address_pairing_unsupported"
                    )
                },
            )

        if user_input is not None and user_input.get("confirm"):
            entry_id = self.config_entry.entry_id

            async def finish_pair_sides() -> None:
                entry = self.hass.config_entries.async_get_entry(entry_id)
                if entry is None or is_paired(entry.data):
                    return
                original_data = dict(entry.data)
                original_options = dict(entry.options)
                registry = er.async_get(self.hass)
                origin_unique_ids = [
                    row.unique_id
                    for row in er.async_entries_for_config_entry(registry, entry.entry_id)
                ]
                paired_data = build_single_address_pair_entry_data(
                    original_data,
                    name=entry.title,
                    transport_proven=self._side_transport_supported is True,
                    origin_entry_id=entry.entry_id,
                    origin_unique_id=entry.unique_id,
                    origin_title=entry.title,
                    origin_source=entry.source,
                    origin_options=original_options,
                )
                paired_data[KEY_SINGLE_ADDRESS_ORIGIN_ENTITY_UNIQUE_IDS] = origin_unique_ids
                try:
                    if not await self.hass.config_entries.async_unload(entry.entry_id):
                        raise RuntimeError("could not unload entry")
                    self.hass.config_entries.async_update_entry(entry, data=paired_data)
                    if not await self.hass.config_entries.async_setup(entry.entry_id):
                        raise RuntimeError("paired entry setup failed")
                except Exception:
                    self.hass.config_entries.async_update_entry(
                        entry,
                        data=original_data,
                        options=original_options,
                    )
                    with contextlib.suppress(Exception):
                        await self.hass.config_entries.async_setup(entry.entry_id)
                    _LOGGER.exception("Could not enable paired sides for config entry %s", entry_id)

            self.hass.async_create_task(
                finish_pair_sides(), f"adjustable_bed_pair_sides_{entry_id}"
            )
            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id="pair_sides",
            data_schema=vol.Schema({vol.Required("confirm", default=False): bool}),
        )

    async def async_step_pair_sides_probe(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Connect to a Casper/Hush bed to learn whether it has a side byte."""
        return await self.async_run_operation_step(
            step_id="pair_sides_probe",
            worker=self._async_side_transport_worker,
            next_step_id="pair_sides",
        )

    async def _async_side_transport_worker(self) -> OperationResult:
        """Read side support from the live controller during one command."""
        from .coordinator import AdjustableBedCoordinator

        runtime = loaded_runtime(self.hass, self.config_entry.entry_id)
        supported: bool | None = None

        async def probe(controller: BedController) -> None:
            nonlocal supported
            supported = bool(controller.supports_single_address_pairing)

        try:
            # Side detection runs on one standalone bed; a pair has no such probe.
            if isinstance(runtime, AdjustableBedCoordinator):
                await runtime.async_execute_controller_command(
                    probe,
                    cancel_running=False,
                    resource="configuration",
                    read_positions_after_operation=False,
                )
        except Exception as err:
            _LOGGER.debug("Side support check for %s failed: %s", self.config_entry.title, err)
        if supported is None:
            # A command preempted during preparation returns without running.
            self._side_transport_probe_failed = True
            return OperationResult(outcome=OperationOutcome.CONNECTION_FAILED)
        self._side_transport_supported = supported
        return OperationResult(outcome=OperationOutcome.SUCCESS)

    async def _async_options_form(
        self,
        user_input: dict[str, Any] | None,
        *,
        step_id: str,
    ) -> ConfigFlowResult:
        """Show and save the normal options form."""
        # Get current values from config entry
        current_data: dict[str, Any] = dict(self.config_entry.data)
        separate_address_pair = (
            is_paired(current_data) and current_data.get(CONF_PAIR_MODE) != PAIR_MODE_SINGLE_ADDRESS
        )
        position_readers: dict[str, dict[str, Any]] = {}
        if separate_address_pair:
            # Per-side settings (motor count, massage, adapter, angle limits)
            # live in the child descriptors, not parent data. Show the first
            # side's real values so the form isn't generic defaults; on save,
            # only the keys the user actually changed propagate (see below), so
            # untouched values can't clobber the other side's per-side settings.
            first_child = next(iter(iter_children(current_data)), None)
            if first_child is not None:
                current_data = {**current_data, **first_child}
            for side in PAIR_SIDES:
                if get_child(self.config_entry.data, side) is None:
                    continue
                side_data = effective_child_data(self.config_entry.data, side, self.config_entry.options)
                side_type = side_data.get(CONF_BED_TYPE) or BED_TYPE_DIAGNOSTIC
                side_variant = self._variant_for_bed_type(side_type, side_data)
                if bed_type_has_position_feedback(side_type, side_variant) and (
                    CONF_READ_POSITIONS not in _unused_generic_fields(side_type, side_variant, side_data)
                ):
                    position_readers[side] = side_data
        # Pending values preserve edits while the form is rebuilt to show the
        # fields that belong to a newly selected bed type. They are applied last
        # so a pending edit wins over the stored (or per-side) value it replaces.
        if CONF_VMATBASIC_PROFILE in self._pending_data and self._pending_data[
            CONF_VMATBASIC_PROFILE
        ] != current_data.get(CONF_VMATBASIC_PROFILE):
            for key in VMATBASIC_CONFIG_KEYS - {CONF_VMATBASIC_PROFILE}:
                current_data.pop(key, None)
        current_data = {**current_data, **self._pending_data}
        bed_type: str = current_data.get(CONF_BED_TYPE) or BED_TYPE_DIAGNOSTIC
        # A rebuild for a newly selected bed type asks that profile's questions.
        await async_import_profile(
            self.hass, setup_profile_for({**current_data, CONF_BED_TYPE: bed_type})
        )

        variants = get_variants_for_bed_type(bed_type)
        form_variant = self._variant_for_bed_type(bed_type, current_data)
        has_position_feedback = bed_type_has_position_feedback(bed_type, form_variant)
        motor_count_options = _motor_count_options(bed_type, form_variant)
        try:
            form_motor_count = int(current_data.get(CONF_MOTOR_COUNT, DEFAULT_MOTOR_COUNT))
        except TypeError, ValueError:
            form_motor_count = DEFAULT_MOTOR_COUNT
        if form_motor_count not in motor_count_options:
            form_motor_count = _default_motor_count(
                bed_type,
                current_data.get(CONF_NAME),
            )
            if form_motor_count not in motor_count_options:
                form_motor_count = motor_count_options[0]

        adapters = get_available_adapters(self.hass)
        context = FlowContext(self.hass, self.config_entry.entry_id)
        # The bed type and route change only through Reconfigure; this form
        # shows the settings the saved route reads.
        unused = _unused_generic_fields(bed_type, form_variant, current_data)
        if bed_type == BED_TYPE_LEGGETT_OKIN and current_data.get(CONF_LEGGETT_APP_PROFILE):
            # The saved Leggett app fixes the motor count.
            unused.add(CONF_MOTOR_COUNT)

        def fields(*keys: str) -> dict[vol.Marker, Any]:
            return _settings_fields(
                self.hass,
                {**current_data, CONF_MOTOR_COUNT: form_motor_count},
                bed_type,
                form_variant,
                [key for key in keys if key not in unused],
            )

        schema_dict: dict[vol.Marker, Any] = fields(CONF_MOTOR_COUNT, CONF_HAS_MASSAGE)
        if position_readers:
            # Use the first receiver that offers the field as the shared default.
            default_read = reads_positions(next(iter(position_readers.values())))
            schema_dict[vol.Optional(CONF_READ_POSITIONS, default=default_read)] = bool
        elif not separate_address_pair and has_position_feedback:
            schema_dict.update(fields(CONF_READ_POSITIONS))
        if supports_passive_position_reconciliation(bed_type):
            schema_dict.update(fields(CONF_PASSIVE_POSITION_RECONCILIATION))
        schema_dict.update(fields(CONF_PREFERRED_ADAPTER, CONF_CONNECTION_MODE, *_PULSE_FIELDS))

        if bed_type == BED_TYPE_REVERIE_PAIRLINK and not separate_address_pair:
            await async_import_modules(self.hass, *_PAIRLINK_SETTINGS_MODULES)
            schema_dict.update(_pairlink_settings_schema(self.hass, current_data))

        # An app's own fields may ask a generic field its route sets, so the
        # generic ones it owns wait until those fields are in.
        held = {
            marker: schema_dict.pop(marker)
            for marker in tuple(schema_dict)
            if marker.schema in hidden_generic_fields(bed_type, form_variant)
        }
        # A two-address pair's shared form never shows one side's app settings.
        # The declared questions this form asks, which keep their fields.
        question_keys: set[str] = set()
        # The Leggett app is chosen in Reconfigure's guided change.
        if not separate_address_pair and bed_type != BED_TYPE_LEGGETT_OKIN:
            if (
                questions := _configure_questions(
                    {**current_data, CONF_BED_TYPE: bed_type},
                    self.config_entry.data.get(CONF_BED_TYPE),
                )
            ) is not None:
                # The route, such as a Reverie model or Rize product, changes in
                # Reconfigure, which reviews it first.
                rendered = _profile_question_schema(
                    questions,
                    current_data,
                    context,
                    advanced_section=False,
                    skip={CONF_PROTOCOL_VARIANT},
                )
                schema_dict.update(rendered)
                question_keys = {marker.schema for marker in rendered}

        asked = (
            {marker.schema for marker in schema_dict} & {marker.schema for marker in held}
        ) | question_keys
        if position_readers:
            asked.add(CONF_READ_POSITIONS)
        schema_dict.update(
            {marker: validator for marker, validator in held.items() if marker.schema not in asked}
        )
        _show_profile_fields(schema_dict, bed_type, form_variant, keep=asked)
        if bed_type == BED_TYPE_SVANE:
            # Svane's app profile is a route too, chosen in Reconfigure.
            for marker in tuple(schema_dict):
                if marker.schema == CONF_PROTOCOL_VARIANT:
                    del schema_dict[marker]

        # Angle limits apply to beds that report angles, not percentages.
        reports_percentages = any(
            bed_traits(bed_type, variant).percentage_positions for variant in (None, form_variant)
        )
        if has_position_feedback and not reports_percentages:
            schema_dict.update(fields(*_ANGLE_LIMITS))

        if user_input is not None:
            # Only fields this form shows are saved: the bed type, route and a
            # guided family's app questions change in Reconfigure.
            asked_keys = {marker.schema for marker in schema_dict}
            user_input = {key: value for key, value in user_input.items() if key in asked_keys}
            # HA's select control uses string values; keep persisted counts numeric.
            if CONF_MOTOR_COUNT in user_input:
                user_input = {**user_input, CONF_MOTOR_COUNT: int(user_input[CONF_MOTOR_COUNT])}
            requested_route = user_input.get(CONF_PROTOCOL_VARIANT, form_variant)
            if separate_address_pair:
                # Check every stored side, not only the representative one: a
                # rebuilt form must not hide another side's own app profile.
                # A field this form does not show can only be a side's own setting.
                shown_values = _shown_option_values(schema_dict)
                changes = {
                    **self._pending_changed_data,
                    **{
                        key: value
                        for key, value in user_input.items()
                        if key not in shown_values or value != shown_values[key]
                    },
                }
                if refusal := _per_side_refusal(
                    (bed_type, requested_route),
                    [
                        (child.get(CONF_BED_TYPE), child.get(CONF_PROTOCOL_VARIANT))
                        for child in iter_children(self.config_entry.data)
                    ],
                    changes,
                ):
                    field, profile = refusal
                    return self.async_show_form(
                        step_id=step_id,
                        data_schema=vol.Schema(schema_dict),
                        errors={
                            field if vol.Optional(field) in schema_dict else "base": (
                                "app_profile_unpair_first"
                            )
                        },
                        description_placeholders={"profile": profile},
                    )
            await async_import_profile(
                self.hass, setup_profile_for({**current_data, **user_input, CONF_BED_TYPE: bed_type})
            )
            stale_profile_keys: frozenset[str] = frozenset()
            # What the declared profile sets itself, such as the generic fields it
            # owns. A paired save keeps only shown fields that changed, so these
            # are applied separately.
            profile_settled: dict[str, Any] = {}
            if bed_type == BED_TYPE_REVERIE_PAIRLINK and not separate_address_pair:
                pairlink_errors = _validate_pairlink_option_values(
                    self.hass,
                    current_data,
                    user_input,
                )
                if pairlink_errors:
                    return self.async_show_form(
                        step_id=step_id,
                        data_schema=vol.Schema(schema_dict),
                        errors=pairlink_errors,
                    )
            requested_variant = self._variant_for_bed_type(
                bed_type,
                {**current_data, **user_input},
            )
            # The form showed these for the drawn route; the selected one sets them.
            owned = hidden_generic_fields(bed_type, requested_variant)
            for key in owned - hidden_generic_fields(bed_type, form_variant) - {
                CONF_PROTOCOL_VARIANT
            }:
                user_input.pop(key, None)
            # Shared edits must be compatible with every separate-address side,
            # including a product that is absent from the representative side.
            shown = _shown_option_values(schema_dict)
            paired_changes = {
                **self._pending_changed_data,
                **{
                    key: value
                    for key, value in user_input.items()
                    if key in shown and shown[key] != value
                },
            }
            incompatible_child = any(
                child.get(CONF_BED_TYPE) == BED_TYPE_RICHMAT
                and not _is_valid_rmcontrol_variant(
                    child.get(CONF_RMCONTROL_PRODUCT),
                    self._variant_for_bed_type(BED_TYPE_RICHMAT, child),
                )
                for original_child in iter_children(self.config_entry.data)
                for child in [{**original_child, **paired_changes}]
            )
            if incompatible_child or (
                bed_type == BED_TYPE_RICHMAT
                and not _is_valid_rmcontrol_variant(
                    user_input.get(
                        CONF_RMCONTROL_PRODUCT, current_data.get(CONF_RMCONTROL_PRODUCT)
                    ),
                    requested_variant,
                )
            ):
                return self.async_show_form(
                    step_id=step_id,
                    data_schema=vol.Schema(schema_dict),
                    # The route is not on this form: it changes in Reconfigure.
                    errors=(
                        {"base": "rmcontrol_needs_reconfigure_paired"}
                        if separate_address_pair
                        else {
                            CONF_RMCONTROL_PRODUCT
                            if vol.Optional(CONF_RMCONTROL_PRODUCT) in schema_dict
                            else "base": "rmcontrol_needs_reconfigure"
                        }
                    ),
                )
            # Switching a bed to an app that does not list its model would only
            # trade its controls for the fallback ones. Keeping the current app
            # is allowed, so a bed on the fallback controls can still save other
            # options. Pairs refuse any app change above.
            remacro_error: str | None = None
            remacro_address = current_data.get(CONF_ADDRESS)
            if (
                bed_type == BED_TYPE_REMACRO
                and not separate_address_pair
                and isinstance(remacro_address, str)
                and app_for_variant(requested_variant)
                != app_for_variant(self.config_entry.data.get(CONF_PROTOCOL_VARIANT))
            ):
                problem, _ = remacro_entry_problem(
                    {**current_data, CONF_PROTOCOL_VARIANT: requested_variant},
                    remacro_manufacturer_data(self.hass, remacro_address),
                )
                if problem == "not_in_app":
                    remacro_error = "remacro_model_not_in_app"
            if remacro_error is None and bed_type in RICHMAT_MH_APPS:
                # Each Richmat MH bed resolves its model from its stored raw name.
                for target in [*iter_children(current_data)] or [current_data]:
                    stored_name = target.get(CONF_BLE_DEVICE_NAME)
                    remacro_error = _richmat_mh_variant_error(
                        bed_type,
                        requested_variant,
                        stored_name if isinstance(stored_name, str) else None,
                    )
                    if remacro_error is not None:
                        break
            if remacro_error is not None:
                return self.async_show_form(
                    step_id=step_id,
                    data_schema=vol.Schema(schema_dict),
                    errors=_errors_on_shown_fields(
                        {CONF_PROTOCOL_VARIANT: remacro_error}, schema_dict
                    ),
                )
            if variants:
                user_input[CONF_PROTOCOL_VARIANT] = requested_variant
            else:
                user_input.pop(CONF_PROTOCOL_VARIANT, None)
            requested_motor_options = _motor_count_options(
                bed_type,
                requested_variant,
            )
            requested_motor_count = user_input.get(
                CONF_MOTOR_COUNT,
                form_motor_count,
            )
            if requested_motor_count not in requested_motor_options:
                if requested_variant != form_variant:
                    # A variant change can alter the fixed actuator count.
                    # Rebuild with its count instead of rejecting the value
                    # rendered for the previous variant.
                    self._pending_data = {**self._pending_data, **user_input}
                    self._remember_pending_changes(schema_dict, user_input)
                    self._pending_data[CONF_MOTOR_COUNT] = requested_motor_options[0]
                    self._pending_changed_data[CONF_MOTOR_COUNT] = requested_motor_options[0]
                    return await self._async_options_form(None, step_id=step_id)
                return self.async_show_form(
                    step_id=step_id,
                    data_schema=vol.Schema(schema_dict),
                    errors={CONF_MOTOR_COUNT: "invalid_motor_count_for_bed_type"},
                )
            # A profile can hide this field; still persist its normalized default.
            user_input[CONF_MOTOR_COUNT] = requested_motor_count
            if bed_type == BED_TYPE_LEGGETT_OKIN and not separate_address_pair:
                profile = user_input.get(
                    CONF_LEGGETT_APP_PROFILE, current_data.get(CONF_LEGGETT_APP_PROFILE)
                )
                if profile is not None:
                    if profile not in LEGGETT_APP_PROFILES:
                        return self.async_show_form(
                            step_id=step_id,
                            data_schema=vol.Schema(schema_dict),
                            errors={CONF_LEGGETT_APP_PROFILE: "leggett_app_invalid_profile"},
                        )
                    user_input[CONF_MOTOR_COUNT] = LEGGETT_APP_MOTOR_COUNTS[profile]
            if not separate_address_pair and (
                declared := _configure_questions(
                    {**current_data, CONF_BED_TYPE: bed_type},
                    self.config_entry.data.get(CONF_BED_TYPE),
                )
            ) is not None:
                answers = _profile_answers(declared, user_input, current_data, context)
                # The route is not asked here, so it stays as saved.
                answers.pop(CONF_PROTOCOL_VARIANT, None)
                # The answers apply to the saved setup, as setup applies them to
                # the staged one, so a profile can tell what they change.
                before = {
                    **current_data,
                    **{key: value for key, value in user_input.items() if key not in answers},
                }
                app_data = declared.staged(before, answers)
                if app_errors := declared.errors(app_data, context):
                    return self.async_show_form(
                        step_id=step_id,
                        data_schema=vol.Schema(schema_dict),
                        errors=_errors_on_shown_fields(app_errors, schema_dict),
                    )
                # The answers, and whatever normalizing corrected, are saved.
                for key in answers.keys() - app_data.keys():
                    user_input.pop(key, None)
                user_input.update(
                    {
                        key: value
                        for key, value in app_data.items()
                        if before.get(key) != value or user_input.get(key, value) != value
                    }
                )
                # An answer that picks the route, such as MC3, settles what that
                # route's own profile owns.
                profile_settled = (setup_profile_for(app_data) or declared).settled(app_data)
                user_input.update(profile_settled)
                # What normalizing dropped, such as retained settings an answer no
                # longer allows or an Auto choice stored as no value, leaves the
                # saved entry too, even when the form submitted it.
                stale_profile_keys = (frozenset(before) | answers.keys()) - frozenset(app_data)
            elif not separate_address_pair and (
                owner := setup_profile_for({**current_data, **user_input, CONF_BED_TYPE: bed_type})
            ) is not None:
                # A profile without questions still fixes the generic fields it
                # owns, such as MC3's missing massage, even when an entry
                # switches in from a bed type that had them on.
                user_input.update(owner.settled({**current_data, **user_input, CONF_BED_TYPE: bed_type}))
            if bed_type == BED_TYPE_SVANE:
                svane_variant = user_input.get(
                    CONF_PROTOCOL_VARIANT, current_data.get(CONF_PROTOCOL_VARIANT, VARIANT_AUTO)
                )
                if svane_variant not in SVANE_VARIANTS:
                    return self.async_show_form(
                        step_id=step_id,
                        data_schema=vol.Schema(schema_dict),
                        errors={"base": "invalid_variant_for_bed_type"},
                    )
                user_input.update(_svane_fixed_settings(svane_variant))
            if self.config_entry.data.get(
                CONF_PAIR_MODE
            ) == PAIR_MODE_SINGLE_ADDRESS and not supports_single_address_pairing(
                bed_type,
                user_input.get(
                    CONF_PROTOCOL_VARIANT,
                    current_data.get(CONF_PROTOCOL_VARIANT, DEFAULT_PROTOCOL_VARIANT),
                ),
                resolved_variant=current_data.get(CONF_KAIDI_RESOLVED_VARIANT),
                capabilities=current_data.get("capabilities"),
                product_type=user_input.get(CONF_PRODUCT_TYPE, current_data.get(CONF_PRODUCT_TYPE)),
                ble_device_name=user_input.get(CONF_BLE_DEVICE_NAME, current_data.get(CONF_BLE_DEVICE_NAME)),
                address=current_data.get(CONF_ADDRESS),
            ):
                return self.async_show_form(
                    step_id=step_id,
                    data_schema=vol.Schema(schema_dict),
                    errors={"base": "single_address_pairing_unsupported"},
                )
            parsed, setting_errors = _parse_settings(
                user_input, bed_type, get_motor_pulse_defaults(bed_type, requested_variant)
            )
            if setting_errors:
                return self.async_show_form(
                    step_id=step_id, data_schema=vol.Schema(schema_dict), errors=setting_errors
                )
            user_input.update(parsed)

            # Reconnecting for the OFF commands can refresh the receiver's
            # capabilities. Build the saved data from the entry after they finish.
            if not separate_address_pair and _LIMOSS_FEATURE_APPS.intersection((
                bed_type, self.config_entry.data.get(CONF_BED_TYPE),
            )):
                from .coordinator import AdjustableBedCoordinator

                runtime = self._bond_target_coordinator()
                previous = (
                    runtime.entry.data
                    if isinstance(runtime, AdjustableBedCoordinator)
                    else self.config_entry.data
                )
                kept = _limoss_remote_features_left(
                    previous, {**user_input, CONF_BED_TYPE: bed_type}
                )
                if kept is not None and not await _async_turn_off_limoss_remote_features(
                    runtime, *kept
                ):
                    return self.async_show_form(
                        step_id=step_id,
                        data_schema=vol.Schema(schema_dict),
                        errors={"base": "limoss_remote_feature_update_failed"},
                    )

            # Record that the stored cadence is the user's choice rather than a
            # value the flow generated, so protocol migrations leave it alone.
            # Only a changed Movement per tap counts: app profiles can inject
            # their fixed cadence into user_input, and the repeat delay is not
            # shown, so an unrelated save must not freeze it.
            shown_pulse = _shown_option_values(schema_dict).get(CONF_MOTOR_PULSE_COUNT)
            pulse_user_set = (
                shown_pulse is not None
                and CONF_MOTOR_PULSE_COUNT in user_input
                and user_input[CONF_MOTOR_PULSE_COUNT] != shown_pulse
            )
            from .profile_recommendations import (
                async_complete_profile_review,
                async_confirm_profile_review,
            )

            if is_paired(self.config_entry.data):
                # For a paired bed, ONLY the keys the user actually changed go
                # anywhere. "Changed" is measured against the value the form
                # ACTUALLY SHOWED (the schema default, seeded from the
                # representative child / parent data, and validated/coerced the
                # same way user_input was). Writing the whole form (incl.
                # unchanged defaults) to parent data would also leak into the
                # children, since _build_paired_children treats parent data as
                # shared fields for any key a child descriptor doesn't store.
                shown = _shown_option_values(schema_dict)
                current_changed = {
                    key: value
                    for key, value in user_input.items()
                    if key in shown and shown[key] != value
                }
                changed = {
                    **self._pending_changed_data,
                    **current_changed,
                    **{
                        key: value
                        for key, value in profile_settled.items()
                        if self.config_entry.data.get(key) != value
                    },
                }
                read = changed.pop(CONF_READ_POSITIONS, None)
                if read is not None and not separate_address_pair:
                    changed[CONF_DISABLE_ANGLE_SENSING] = not read
                new_data: dict[str, Any] = {**self.config_entry.data, **changed}
                if pulse_user_set:
                    new_data[CONF_MOTOR_PULSE_USER_SET] = True
                if self.config_entry.data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS:
                    self._keep_saved_route(new_data)
                    self._apply_bed_type_change_cleanup(new_data, bed_type, requested_variant)
                    for key in stale_profile_keys:
                        new_data.pop(key, None)
                    self.hass.config_entries.async_update_entry(self.config_entry, data=new_data)
                    await async_confirm_profile_review(
                        self.hass, self.config_entry, self.flow_id, new_data
                    )
                    async_complete_profile_review(self.hass, self.config_entry, self.flow_id)
                    return self.async_create_entry(title="", data={})
                submitted_adapter = user_input.get(CONF_PREFERRED_ADAPTER)
                for side in PAIR_SIDES:
                    child = get_child(new_data, side)
                    if child is None:
                        continue
                    child_changed = dict(changed)
                    if read is not None and side in position_readers:
                        child_changed[CONF_DISABLE_ANGLE_SENSING] = not read
                    # A child whose stored adapter has disappeared shows the
                    # 'auto' fallback; normalize it even though the submitted
                    # value looks unchanged vs that fallback, so a stale adapter
                    # doesn't linger.
                    stored_adapter = child.get(CONF_PREFERRED_ADAPTER)
                    if (
                        submitted_adapter is not None
                        and stored_adapter is not None
                        and stored_adapter not in adapters
                    ):
                        child_changed[CONF_PREFERRED_ADAPTER] = submitted_adapter
                    if child_changed:
                        new_data = with_updated_child(new_data, side, child_changed)
            else:
                new_data = {**self.config_entry.data, **self._pending_data, **user_input}
                read = new_data.pop(CONF_READ_POSITIONS, None)
                store_read_positions(new_data, read if isinstance(read, bool) else None)
                if pulse_user_set:
                    new_data[CONF_MOTOR_PULSE_USER_SET] = True
            self._keep_saved_route(new_data)
            self._apply_bed_type_change_cleanup(new_data, bed_type, requested_variant)
            for key in stale_profile_keys:
                new_data.pop(key, None)
            if bed_type == BED_TYPE_VIBRADORM_APP and any(
                new_data.get(key) != self.config_entry.data.get(key)
                for key in (
                    CONF_VIBRADORM_APP_PROFILE,
                    CONF_VIBRADORM_CONTROL_TYPE,
                    CONF_VIBRADORM_VMAT_REMOTE,
                )
            ):
                new_data.pop(CONF_VIBRADORM_APP_METADATA, None)
            if not separate_address_pair and (
                bed_type == BED_TYPE_VIBRADORM_APP
                or self.config_entry.data.get(CONF_BED_TYPE) == BED_TYPE_VIBRADORM_APP
            ):
                selection_changed = any(
                    new_data.get(key) != self.config_entry.data.get(key)
                    for key in (
                        CONF_BED_TYPE,
                        CONF_VIBRADORM_APP_PROFILE,
                        CONF_VIBRADORM_CONTROL_TYPE,
                        CONF_VIBRADORM_VMAT_REMOTE,
                    )
                ) or (
                    new_data.get(CONF_VIBRADORM_RESTORED, False)
                    != self.config_entry.data.get(CONF_VIBRADORM_RESTORED, False)
                )
                if selection_changed:
                    from .beds.vibradorm.app_state import (
                        clear_vibradorm_app_session_intent,
                        mark_vibradorm_app_selection,
                    )

                    address = new_data.get(CONF_ADDRESS)
                    if isinstance(address, str):
                        clear_vibradorm_app_session_intent(self.hass, address)
                        if (
                            bed_type == BED_TYPE_VIBRADORM_APP
                            and new_data.get(CONF_VIBRADORM_APP_PROFILE) not in VIBRADORM_NORDIC_APPS
                            and not new_data.get(CONF_VIBRADORM_RESTORED, False)
                        ):
                            control = new_data[CONF_VIBRADORM_CONTROL_TYPE]
                            mark_vibradorm_app_selection(
                                self.hass,
                                address,
                                app_profile=cast(str, new_data[CONF_VIBRADORM_APP_PROFILE]),
                                control_type="other" if control == "other" else int(control),
                                remembered_floor_default=new_data[CONF_VIBRADORM_FLOOR_DEFAULT],
                            )
            if any(
                new_data.get(key) != self.config_entry.data.get(key)
                for key in (
                    CONF_STARCODE_M5X5_PROFILE,
                    CONF_STARCODE_M1X12_PROFILE,
                    CONF_PROTOCOL_VARIANT,
                    CONF_BLE_DEVICE_NAME,
                    CONF_STARCODE_LIFT_ENTRIES,
                )
            ):
                from .beds.starcode.accessory_group import cancel_group_operations

                cancel_group_operations(self.hass, self.config_entry.entry_id)
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data=new_data,
            )
            await async_confirm_profile_review(self.hass, self.config_entry, self.flow_id, new_data)
            async_complete_profile_review(self.hass, self.config_entry, self.flow_id)
            # A failed or retrying entry has no update listener yet, so a fix made
            # here (for example a Remacro app that lists the model) would not apply.
            if self.config_entry.state in (
                ConfigEntryState.SETUP_ERROR,
                ConfigEntryState.SETUP_RETRY,
            ):
                self.hass.config_entries.async_schedule_reload(self.config_entry.entry_id)
            return self.async_create_entry(title="", data={})

        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(schema_dict),
        )

    # ------------------------------------------------------------------
    # Remove the Bluetooth bond (issue #455)
    #
    # Removing a bond is destructive and transport-specific, so it is gated on
    # three things: the bond must be shown to live on this host, the user must
    # confirm having seen which transport that is, and the removal must be
    # confirmed afterwards before anything is reported as done.
    # ------------------------------------------------------------------

    def _bond_target_data(self) -> dict[str, Any]:
        """Return the exact entry data backing the selected bond address."""
        side = self._bond_removal_side
        if side is None:
            data = dict(self.config_entry.data)
        else:
            data = effective_child_data(
                self.config_entry.data,
                side,
                self.config_entry.options,
            )
        address = data.get(CONF_ADDRESS)
        if isinstance(address, str):
            data[CONF_ADDRESS] = address.strip().upper()
        return data

    def _bond_target_coordinator(self) -> Any | None:
        """Return the coordinator whose locks and runtime state own the target."""
        coordinator = loaded_runtime(self.hass, self.config_entry.entry_id)
        side = self._bond_removal_side
        if coordinator is None or side is None:
            return coordinator
        child_for_side = getattr(coordinator, "child_for_side", None)
        return child_for_side(side) if callable(child_for_side) else None

    async def async_step_remove_bond_side(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Choose one unambiguous child address from a combined bed."""
        choices: dict[str, str] = {}
        address_sides: dict[str, list[str]] = {}
        for side in PAIR_SIDES:
            child = get_child(self.config_entry.data, side)
            if child is None:
                continue
            raw_address = child.get(CONF_ADDRESS)
            address = raw_address.strip().upper() if isinstance(raw_address, str) else ""
            if not address:
                return self._async_abort_bond_removal(
                    "ambiguous",
                    self.config_entry.title,
                    str(self.config_entry.data.get(CONF_ADDRESS, "")),
                    BondOwner(),
                )
            address_sides.setdefault(address, []).append(side)
            name = child.get(CONF_NAME) or side.title()
            choices[side] = f"{side.title()}: {name} ({address})"

        if not choices or any(len(sides) > 1 for sides in address_sides.values()):
            return self._async_abort_bond_removal(
                "ambiguous",
                self.config_entry.title,
                str(self.config_entry.data.get(CONF_ADDRESS, "")),
                BondOwner(),
            )

        if len(choices) == 1:
            self._bond_removal_side = next(iter(choices))
            return await self.async_step_remove_bond()

        if user_input is not None:
            submitted_side = user_input.get("side")
            if isinstance(submitted_side, str) and submitted_side in choices:
                self._bond_removal_side = submitted_side
                return await self.async_step_remove_bond()

        return self.async_show_form(
            step_id="remove_bond_side",
            data_schema=vol.Schema({vol.Required("side"): vol.In(choices)}),
        )

    async def _async_bond_situation(self) -> tuple[LocalBondInventory, BondOwner]:
        """Return the host's bond records and the owner we have on record."""
        data = self._bond_target_data()
        address = data.get(CONF_ADDRESS, "")
        inventory = await async_read_local_bonds(address)
        return inventory, bond_owner_from_entry(data)

    async def async_step_remove_bond(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Explain exactly what will be removed and ask for confirmation.

        The record is identified once, when the confirmation is rendered, and
        pinned. On submission the inventory is read again and the pinned record
        must still be there unchanged. Without that, the bond shown to the user
        and the bond actually removed are two separate lookups, and anything
        that changes BlueZ in between (another adapter pairing, a bond removed
        elsewhere) means removing something the user never saw.
        """
        if (
            self.config_entry.data.get(CONF_PAIR_MODE) == PAIR_MODE_SEPARATE_ADDRESS
            and self._bond_removal_side is None
        ):
            return await self.async_step_remove_bond_side(user_input)

        target_data = self._bond_target_data()
        inventory, owner = await self._async_bond_situation()
        name = target_data.get(CONF_NAME) or self.config_entry.title
        address = target_data.get(CONF_ADDRESS, "")

        # Proxy-owned bonds are refused before anything else: the host cannot
        # reach them, and a destructive button that quietly does nothing to the
        # bond the user has in mind is worse than no button.
        if owner.transport is TransportClass.PROXY:
            return self._async_abort_bond_removal("proxy_owned", name, address, owner)

        selection_source = owner.source
        selection_adapter = owner.adapter
        if not owner.is_host:
            # No recorded owner, which is every entry paired before provenance
            # existed. The host's own BlueZ still holds a record for this exact
            # address, so there is something concrete to remove, but if the bed
            # is currently routing through a proxy then the bond that matters to
            # the user lives there and this one is a leftover. Refuse rather
            # than act on a guess about which the user means.
            prediction = async_predict_path(
                self.hass,
                address,
                target_data.get(CONF_PREFERRED_ADAPTER, ADAPTER_AUTO),
            )
            if (
                prediction.chosen is not None
                and prediction.chosen.transport is TransportClass.PROXY
            ):
                return self._async_abort_bond_removal("proxy_owned", name, address, owner)
            if (
                prediction.chosen is not None
                and prediction.chosen.transport is TransportClass.LOCAL
            ):
                # Legacy entries do not name the bond owner. A proven local
                # connection path supplies the same adapter identifiers newer
                # entries persist, so an explicitly selected adapter can still
                # disambiguate two host bonds.
                selection_source = prediction.chosen.source
                selection_adapter = prediction.chosen.adapter

        selection = select_local_bond(
            inventory,
            owner_source=selection_source,
            owner_adapter=selection_adapter,
        )
        if selection.status is BondSelectionStatus.UNREADABLE:
            return self._async_abort_bond_removal("bluez_unavailable", name, address, owner)
        if selection.status is BondSelectionStatus.NO_BOND:
            return self._async_abort_bond_removal("no_bond", name, address, owner)
        if selection.status is BondSelectionStatus.AMBIGUOUS:
            return self._async_abort_bond_removal("ambiguous", name, address, owner)
        if selection.status is BondSelectionStatus.UNKNOWN_OWNER:
            # Provenance names an adapter that no longer holds a bond for this
            # bed. Acting anyway would mean removing a record nothing pointed at.
            return self._async_abort_bond_removal("ambiguous", name, address, owner)

        record = selection.record
        assert record is not None

        if user_input is not None:
            pinned = self._bond_removal_record
            if pinned is None or not self._same_bond_record(pinned, record):
                # The host's bond state moved between showing the confirmation
                # and acting on it. Re-confirm rather than remove something else.
                self._bond_removal_record = None
                return self._async_abort_bond_removal("changed", name, address, owner)
            self.async_begin_operation(
                name=name,
                address=address,
                action=SetupAction.UNPAIRING,
                placeholders={"name": name, "address": address},
            )
            return await self.async_step_remove_bond_progress()

        # Pin what is being shown, so the submission can prove it is the same.
        self._bond_removal_record = record
        return self.async_show_form(
            step_id="remove_bond",
            data_schema=vol.Schema({}),
            description_placeholders={
                "name": name,
                "address": address,
                "transport": record.adapter_address or record.adapter_path,
                "provenance": (
                    ""
                    if owner.is_host
                    else (
                        "\n\n⚠️ Home Assistant has no record of which transport created "
                        "this bond, because it predates that being tracked. This is the "
                        "only Bluetooth bond this host holds for that address."
                    )
                ),
            },
        )

    def _async_abort_bond_removal(
        self, reason: str, name: str, address: str, owner: BondOwner
    ) -> ConfigFlowResult:
        """Abort the removal with an explanation of why it is not offered."""
        return self.async_abort(
            reason=f"remove_bond_{reason}",
            description_placeholders={
                "name": name,
                "address": address,
                "transport": owner.source or str(owner.transport),
            },
        )

    @staticmethod
    def _same_bond_record(pinned: LocalBondRecord, current: LocalBondRecord) -> bool:
        """Return True when two reads describe the same BlueZ device object."""
        return pinned.is_same_bond_as(current)

    async def _async_bond_removal_worker(self) -> OperationResult:
        """Stop using the bed, then remove the bond and confirm it is gone."""
        record = self._bond_removal_record
        assert record is not None

        coordinator = self._bond_target_coordinator()
        if coordinator is None:
            # No coordinator to quiesce, but the address still has to be held:
            # a config or repair flow could otherwise connect to this bed while
            # its bond is being removed.
            async with async_get_connect_lock(self.hass, record.address):
                return await self._async_remove_and_apply(record)

        # Hold the bed out of use for the whole transaction, through the
        # coordinator's own locking order. Releasing the locks before the
        # removal would let a command reconnect midway; composing public methods
        # from here would let the removal take the address lock while a command
        # already holds the command lock and is waiting for it.
        try:
            async with coordinator.async_transport_operation("unpair"):
                return await self._async_remove_and_apply(record)
        except Exception as err:
            _LOGGER.warning("Could not remove the bond for %s: %s", self.config_entry.title, err)
            return OperationResult(
                outcome=OperationOutcome.UNPAIR_FAILED,
                detail=str(err) or err.__class__.__name__,
            )

    async def _async_remove_and_apply(self, record: LocalBondRecord) -> OperationResult:
        """Finish a started removal and persist its result before cancellation."""
        removal_task = self.hass.async_create_task(async_remove_local_bond(record))
        try:
            removal = await asyncio.shield(removal_task)
        except asyncio.CancelledError:
            # Once RemoveDevice may have been sent, cancellation cannot safely
            # abandon the verification read. Keep the surrounding transport
            # lock held, record a confirmed removal, then honor cancellation.
            removal = await removal_task
            result = self._bond_removal_result(removal)
            self._apply_confirmed_bond_removal(result)
            raise
        result = self._bond_removal_result(removal)
        self._apply_confirmed_bond_removal(result)
        return result

    def _apply_confirmed_bond_removal(self, result: OperationResult) -> None:
        """Clear persisted bond state immediately after confirmed removal."""
        if not result.succeeded or self._bond_removal_state_applied:
            return
        self._bond_removal_state_applied = True
        side = self._bond_removal_side
        if side is not None:
            parent = loaded_runtime(self.hass, self.config_entry.entry_id)
            child_for_side = getattr(parent, "child_for_side", None)
            child = child_for_side(side) if callable(child_for_side) else None
            apply_removal = getattr(child, "apply_confirmed_bond_removal", None)
            if callable(apply_removal):
                apply_removal()
                return
            data = with_updated_child(
                self.config_entry.data,
                side,
                {},
                remove=RUNTIME_BOND_KEYS,
            )
            self.hass.config_entries.async_update_entry(
                self.config_entry,
                data=data,
            )
            return
        coordinator = self._bond_target_coordinator()
        if coordinator is not None:
            coordinator.apply_confirmed_bond_removal()
            return
        data = dict(self.config_entry.data)
        for key in RUNTIME_BOND_KEYS:
            data.pop(key, None)
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)

    async def _async_bond_removal_outcome_note(self, succeeded: bool, detail: str | None) -> str:
        """Describe the removal in the user's language."""
        if succeeded:
            return await _async_translation(
                self.hass,
                "options",
                "step.remove_bond.data_description.outcome_removed",
                "✅ The Bluetooth bond was removed and the removal was confirmed.",
            )
        template = await _async_translation(
            self.hass,
            "options",
            "step.remove_bond.data_description.outcome_failed",
            "❌ The bond was not removed ({reason}).",
        )
        return template.format(reason=detail or "unknown reason")

    @staticmethod
    def _bond_removal_result(result: BondRemovalResult) -> OperationResult:
        """Turn a bond-removal outcome into an operation result."""
        if not result.succeeded:
            return OperationResult(
                outcome=OperationOutcome.UNPAIR_FAILED,
                detail=result.error or str(result.status),
                payload=result,
            )
        return OperationResult(outcome=OperationOutcome.SUCCESS, payload=result)

    async def async_step_remove_bond_progress(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Run the bond removal as a tracked background operation."""
        return await self.async_run_operation_step(
            step_id="remove_bond_progress",
            worker=self._async_bond_removal_worker,
            next_step_id="remove_bond_result",
        )

    async def async_step_remove_bond_result(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Report the outcome after the worker has applied confirmed removal."""
        result = self.operation.result
        succeeded = result is not None and result.succeeded

        if result is not None:
            self._apply_confirmed_bond_removal(result)

        if user_input is not None and self._bond_removal_result_shown:
            return self.async_create_entry(title="", data={})

        detail = result.detail if result is not None else None
        self._bond_removal_result_shown = True
        return self.async_show_form(
            step_id="remove_bond_result",
            data_schema=vol.Schema({}),
            description_placeholders={
                "name": self._bond_target_data().get(CONF_NAME) or self.config_entry.title,
                "outcome": await self._async_bond_removal_outcome_note(succeeded, detail),
            },
        )
