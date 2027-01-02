"""Paired-bed (Dual Bed 4.0) data model helpers.

A *paired* config entry models one logical bed made of two sides. It carries a
synthetic :data:`~.const.CONF_PAIR_ID` plus an ordered list of two child
descriptors under :data:`~.const.CONF_PAIR_CHILDREN`. Ordinary single-bed
entries never carry ``CONF_PAIR_ID`` and are completely unaffected by anything
here.

This module is intentionally pure (no Home Assistant imports beyond the config
key constants): it transforms plain ``entry.data`` mappings so callers stay in
control of when to persist via ``hass.config_entries.async_update_entry``.

See ``docs/design/dual-bed-4.0-plan.md`` for the full design. These helpers are
shared by the pairing wizard, paired coordinator, and lossless unpair path.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Collection, Iterable, Mapping
from typing import Any, Final, TypedDict, cast

from homeassistant.const import CONF_ADDRESS, CONF_NAME

from .beds.goodvibe.catalog import PROFILE_CHOICES as GOODVIBE_PROFILES
from .beds.hjbed.catalog import PROFILE_CHOICES as HJBED_PROFILES
from .beds.richmat_app.catalog import ALL_CHOICES as RICHMAT_APP_PRODUCTS
from .beds.richmat_app.sleep_profiles import CHOICES as RICHMAT_SLEEP_CHOICES
from .const import (
    ADJUSTAMATTRESS_VARIANTS,
    BED_TYPE_ADJUSTAMATTRESS,
    BED_TYPE_AEROFLEX,
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_AIRELOOM_ADAPT,
    BED_TYPE_AIRWAVY,
    BED_TYPE_ALYA,
    BED_TYPE_AMBIENT,
    BED_TYPE_AUPING,
    BED_TYPE_AUTO_PILOT_2,
    BED_TYPE_AXIS,
    BED_TYPE_BETTERLIVING2,
    BED_TYPE_BEYOND_SLEEP,
    BED_TYPE_BEYOSA,
    BED_TYPE_BTVIBRO,
    BED_TYPE_CASPER_BASE,
    BED_TYPE_CISLEEP,
    BED_TYPE_COMFORT_ENHANCEMENTS,
    BED_TYPE_COMFORTBASE,
    BED_TYPE_COMFORTBASE_ORE,
    BED_TYPE_COMFYDS,
    BED_TYPE_COSYWORLD,
    BED_TYPE_DANDY_HOME,
    BED_TYPE_DUROFLEX_WAVE,
    BED_TYPE_EMMA_MOTION,
    BED_TYPE_EMONS,
    BED_TYPE_ERGOMOTION_4,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_FANGCHUIBO,
    BED_TYPE_FITBED,
    BED_TYPE_FROLI_REMOTE,
    BED_TYPE_GARDAFLEX,
    BED_TYPE_GHOSTBED_TOPPER,
    BED_TYPE_GLAMOUR_SMART_BED,
    BED_TYPE_GLIDEAWAY_MOTION,
    BED_TYPE_GMMOTOR,
    BED_TYPE_GMMOTORS_302,
    BED_TYPE_GOODVIBE,
    BED_TYPE_HARLEQUIN,
    BED_TYPE_HJBED,
    BED_TYPE_HOMELINK,
    BED_TYPE_HUGEL,
    BED_TYPE_IBEDFLEX,
    BED_TYPE_INTEX,
    BED_TYPE_ISLEEP,
    BED_TYPE_JD_JINGZAO,
    BED_TYPE_JUNASLEEP,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_KING_CARE,
    BED_TYPE_KOMFYD,
    BED_TYPE_KOMFYD_SEATING,
    BED_TYPE_LATTOFLEX,
    BED_TYPE_LDFY,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEISI,
    BED_TYPE_LENART_WALL_BED,
    BED_TYPE_LEVA,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LINAK,
    BED_TYPE_LUFFABENZPRO3,
    BED_TYPE_MAJESTICHOME,
    BED_TYPE_MASSAGE_MATTRESS,
    BED_TYPE_MINDCLOUD,
    BED_TYPE_MLILY,
    BED_TYPE_MLILY_REMOTE,
    BED_TYPE_MORPHEUS,
    BED_TYPE_MOTECK_BED_CONTROL,
    BED_TYPE_MOTOMOTION,
    BED_TYPE_OCTO,
    BED_TYPE_OKIMIKI,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_ORMATEK_SMARTBED,
    BED_TYPE_ORTHO_WELL,
    BED_TYPE_ORTHOWELL_SMART,
    BED_TYPE_QPLUS_APP,
    BED_TYPE_RESTONIC,
    BED_TYPE_RICHMAT_APP,
    BED_TYPE_RICHMAT_APP_SLEEP,
    BED_TYPE_RIZE,
    BED_TYPE_ROEWA_LEGACY,
    BED_TYPE_RONDURE,
    BED_TYPE_SAATVA_SOLAIRE,
    BED_TYPE_SENSAI,
    BED_TYPE_SHERWOOD,
    BED_TYPE_SLEEP_ASSIST_PRO,
    BED_TYPE_SLEEP_ASSISTANT,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEPYQ,
    BED_TYPE_SMART_AIR_BED,
    BED_TYPE_SMART_MATTRESS_PRO,
    BED_TYPE_SMART_ZONE_BED,
    BED_TYPE_SMARTLIFE,
    BED_TYPE_SMARTOFFICE,
    BED_TYPE_SMARTREST,
    BED_TYPE_SOFASIS_HOME,
    BED_TYPE_SOFLIER,
    BED_TYPE_SOFTIDE_335,
    BED_TYPE_SOMOS,
    BED_TYPE_STAGEHANDS,
    BED_TYPE_STAREEP,
    BED_TYPE_SUTA,
    BED_TYPE_SUTA_INTRETECH,
    BED_TYPE_SYMPHONY,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_TRUEMOTION,
    BED_TYPE_TSI_RFP,
    BED_TYPE_VIBRA_SONIC,
    BED_TYPE_VIBRASONIC,
    BED_TYPE_YAMADA,
    BED_TYPE_YUNZHIMIAN,
    BED_TYPE_ZINUS,
    CB24_BED_SELECTION_A,
    CB24_BED_SELECTION_B,
    COMFORT_ENHANCEMENTS_VARIANTS,
    CONF_BED_TYPE,
    CONF_BLE_DEVICE_NAME,
    CONF_CB24_BED_SELECTION,
    CONF_CONNECTION_MODE,
    CONF_FSM_RELAX_MEMORY_NAMES,
    CONF_IDLE_DISCONNECT_SECONDS,
    CONF_KAIDI_RESOLVED_VARIANT,
    CONF_LIMOSS_REMOTE_STATE,
    CONF_LIMOSS_REMOTE_THEME,
    CONF_PAIR_CHILDREN,
    CONF_PAIR_ID,
    CONF_PAIR_MEMBER_ADDRESSES,
    CONF_PAIR_MODE,
    CONF_PREFERRED_ADAPTER,
    CONF_PRODUCT_TYPE,
    CONF_PROFILE_ID,
    CONF_PROFILE_MIGRATION,
    CONF_PROFILE_REVIEW_KEPT,
    CONF_PROFILE_REVIEW_PENDING,
    CONF_PROTOCOL_VARIANT,
    CONF_REVERSE_MOTORS,
    CONF_SIDE,
    CONF_VMATBASIC_PROFILE,
    ESHINE_OKIN_PROFILES,
    GLAMOUR_BED_TYPES,
    GLIDEAWAY_MOTION_MODELS,
    KAIDI_VARIANT_SEAT_1,
    KAIDI_VARIANT_SEAT_1_2,
    KAIDI_VARIANT_SEAT_2,
    LIMOSS_REMOTE_CONFIG_KEYS,
    LINAK_VARIANT_BED_CONTROL_6_2,
    OFFLINE_CAPABILITY_SAFE_KEESON_VARIANTS,
    PAIR_MODE_SEPARATE_ADDRESS,
    PAIR_MODE_SINGLE_ADDRESS,
    PAIR_SIDES,
    QPLUS_VARIANT_SIDE_A,
    QPLUS_VARIANT_SIDE_B,
    RONDURE_VARIANT_SIDE_A,
    RONDURE_VARIANT_SIDE_B,
    RUNTIME_BOND_KEYS,
    SIDE_LEFT,
    SIDE_RIGHT,
    SLEEP_NUMBER_VARIANT_LEFT,
    SLEEP_NUMBER_VARIANT_RIGHT,
    SUTA_VARIANT_32337,
    VARIANT_AUTO,
    VMATBASIC_CONFIG_KEYS,
)
from .errors import invalid
from .profiles import truemotion
from .profiles.air_pedic import BASES as AIR_PEDIC_BASES
from .profiles.alya import PROFILES as ALYA_PROFILES
from .profiles.bobpowerbase import PROFILE_CHOICES as BOB_PROFILES
from .profiles.comfortbase import PRODUCTS as COMFORTBASE_PRODUCTS
from .profiles.fitbed import TYPES as FITBED_TYPES
from .profiles.glamour import APPS as GLAMOUR_APPS
from .profiles.kingsdown import BASES as KINGSDOWN_BASES
from .profiles.majestichome import PROFILE_CHOICES as MAJESTICHOME_PROFILES
from .profiles.mianchong import BASE as MIANCHONG_BASE
from .profiles.mlily_choices import PROFILE_CHOICES as MLILY_PROFILES
from .profiles.mlily_remote import VARIANTS as MLILY_REMOTE_PROFILES
from .profiles.myisense import LAYOUTS as MYISENSE_LAYOUTS
from .profiles.myisense import PAIRED as MYISENSE_PAIRED
from .profiles.okimiki import PROFILE_CHOICES as OKIMIKI_PROFILES
from .profiles.orthowell import DIALECTS as ORTHOWELL_DIALECTS
from .profiles.saatva import CHOICES as SAATVA_PROFILES
from .profiles.saatva import TWO_RECEIVER_PROFILES as SAATVA_TWO_RECEIVER_PROFILES

# Apps whose split bed is two bases of one model. Their mattress pumps never pair.
MATCHED_BASES: Final[dict[str, frozenset[str]]] = {
    "air_pedic": AIR_PEDIC_BASES,
    "kingsdown": KINGSDOWN_BASES,
    "mianchong_sleep": frozenset({MIANCHONG_BASE}),
}

# Explicit protocol variants whose entity-gating capabilities depend only on stored
# config, for bed types that are not offline-safe as a whole (a Keeson "auto" entry
# detects its variant live). A paired side on one of these variants can be minted
# offline. Each bed type contributes its own frozenset, so profiles extend this
# independently; every member must build its controller without a client.
OFFLINE_CAPABILITY_SAFE_VARIANTS: Final[dict[str, frozenset[str]]] = {
    "myisense": frozenset(MYISENSE_LAYOUTS),
    **MATCHED_BASES,
    BED_TYPE_FITBED: frozenset(FITBED_TYPES),
    BED_TYPE_ORTHOWELL_SMART: frozenset(ORTHOWELL_DIALECTS),
    **{bed_type: frozenset(app.receivers) for bed_type, app in GLAMOUR_APPS.items()},
    "instant_comfort": frozenset({"malouf", "reverie_v1", "reverie_v2"}),
    BED_TYPE_ADJUSTAMATTRESS: frozenset(v for v in ADJUSTAMATTRESS_VARIANTS if v != VARIANT_AUTO),
    BED_TYPE_COMFORT_ENHANCEMENTS: frozenset(COMFORT_ENHANCEMENTS_VARIANTS),
    BED_TYPE_RESTONIC: frozenset({"box15", "box1220", "box24"}),
    "konfurt": frozenset({"2", "3", "4"}),
    "kingkoil": frozenset({"KSBT03CK", "KSBT03CL"}),
    BED_TYPE_JUNASLEEP: frozenset({"a", "b"}),
    BED_TYPE_SOMOS: frozenset({"a", "b", "c", "d", "e"}),
    BED_TYPE_COMFORTBASE: frozenset(COMFORTBASE_PRODUCTS),
    BED_TYPE_YAMADA: frozenset({"p1", "p2"}),
    BED_TYPE_BETTERLIVING2: frozenset({"p1", "p2", "p3"}),
    BED_TYPE_GOODVIBE: frozenset(GOODVIBE_PROFILES),
    BED_TYPE_MLILY: frozenset(MLILY_PROFILES),
    BED_TYPE_MAJESTICHOME: frozenset(MAJESTICHOME_PROFILES),
    BED_TYPE_OKIMIKI: frozenset(OKIMIKI_PROFILES),
    "bobpowerbase": frozenset(BOB_PROFILES),
    "saatva": frozenset(SAATVA_PROFILES),
    BED_TYPE_MLILY_REMOTE: frozenset(MLILY_REMOTE_PROFILES),
    BED_TYPE_HJBED: frozenset(HJBED_PROFILES),
    BED_TYPE_RICHMAT_APP: frozenset(RICHMAT_APP_PRODUCTS),
    BED_TYPE_RICHMAT_APP_SLEEP: frozenset(RICHMAT_SLEEP_CHOICES),
    BED_TYPE_ESHINE_OKIN: frozenset(ESHINE_OKIN_PROFILES),
    BED_TYPE_GLIDEAWAY_MOTION: frozenset(GLIDEAWAY_MOTION_MODELS),
    BED_TYPE_KEESON: OFFLINE_CAPABILITY_SAFE_KEESON_VARIANTS,
}


class ChildDescriptor(TypedDict, total=False):
    """One side of a paired bed.

    ``total=False`` because the optional fields (PIN, adapter, provenance) only
    apply to some bed types / pairing routes. ``side`` and ``address`` are
    always present in practice.
    """

    side: str
    address: str
    name: str
    bed_type: str
    protocol_variant: str
    # Schema 5: derived from this side's effective config (profile_id.py).
    profile_id: str
    kaidi_resolved_variant: str
    preferred_adapter: str
    octo_pin: str
    jensen_pin: str
    ergo_wellness_bed_id: str
    cb24_bed_selection: int
    capabilities: dict[str, Any]
    vmatbasic_profile: str
    vmatbasic_floor_level: int
    vmatbasic_floor_minutes: int
    product_type: str
    has_light: bool
    has_massage: bool
    limoss_remote_theme: str
    reverse_motor_1: bool
    reverse_motor_2: bool
    reverse_motor_3: bool
    reverse_motor_4: bool
    limoss_remote_state: dict[str, Any]
    # Set once a BLE bond is established, so future connects skip pairing.
    ble_bond_established: bool
    ble_bond_marker_unreliable: bool
    ble_bond_context: dict[str, Any]
    ble_bond_attempted_source: str
    # Provenance, used to revert an opt-in conversion (unpair) losslessly.
    absorbed_entry_id: str
    origin_unique_id: str
    origin_title: str
    origin_source: str
    origin_data: dict[str, Any]
    origin_options: dict[str, Any]


# Descriptor provenance keys (mirror the ``ChildDescriptor`` fields above).
# Recorded when two singles are combined so the pair's setup can re-home each
# original entry's registry rows in place (additive, history-preserving) and a
# unpair can recreate the single losslessly. Module constants keep the
# config-flow writer and the setup reader from drifting on a stringly-typed key.
KEY_ABSORBED_ENTRY_ID: Final = "absorbed_entry_id"
KEY_ORIGIN_UNIQUE_ID: Final = "origin_unique_id"
KEY_ORIGIN_TITLE: Final = "origin_title"
KEY_ORIGIN_SOURCE: Final = "origin_source"
KEY_ORIGIN_DATA: Final = "origin_data"
KEY_ORIGIN_OPTIONS: Final = "origin_options"
KEY_SINGLE_ADDRESS_ORIGIN_ENTITY_UNIQUE_IDS: Final = (
    "single_address_origin_entity_unique_ids"
)
PAIR_LAYOUT_CAPABILITY_KEY: Final = "pair_layout"
# Hardware details of each side's device, by side (paired_devices.py).
KEY_PHYSICAL_DEVICES: Final = "pair_physical_devices"
_STANDALONE_ONLY_APP_NAMES: Final = {
    BED_TYPE_MINDCLOUD: "智慧云",
    BED_TYPE_CISLEEP: "CISleep",
    BED_TYPE_YUNZHIMIAN: "云智眠3.0",
    BED_TYPE_LDFY: "乐德飞翼",
    BED_TYPE_KOMFYD_SEATING: "KomfyD seating",
    BED_TYPE_SMARTOFFICE: "OKIN SmartOffice",
    BED_TYPE_GMMOTORS_302: "Germany Motions GM Bed Control 3.0.2",
    "myisense_pump": "myisense mattress pump",
    "ahb_mybed_pump": "AHB MyBed mattress pump",
    BED_TYPE_ORTHO_WELL: "Ortho-Well mattress",
    BED_TYPE_ORTHOWELL_SMART: "OrthoWell Smart mattress",
    "neuma": "Neuma By Duroflex",
    BED_TYPE_EMMA_MOTION: "Emma Remote Control",
    "teralife": "Teralife",
    BED_TYPE_ORMATEK_SMARTBED: "OrmatekSmartBed",
    "taly": "Taly Sleep",
    BED_TYPE_DUROFLEX_WAVE: "Duroflex Wave",
    BED_TYPE_HARLEQUIN: "Harlequin adjustable mattress",
    BED_TYPE_AI_MATTRESS: "AI MATTRESS",
    BED_TYPE_SENSAI: "TSC SensAI Mattress",
    BED_TYPE_STAREEP: "Stareep app",
    BED_TYPE_AMBIENT: "M3 Ambient",
    BED_TYPE_DANDY_HOME: "DANDY HOME",
    BED_TYPE_HOMELINK: "HomeLink",
    BED_TYPE_EMONS: "Emons Motion Bed",
    BED_TYPE_SOFASIS_HOME: "Sofasis Home",
    BED_TYPE_JD_JINGZAO: "JD Jingzao",
    BED_TYPE_LATTOFLEX: "Lattoflex",
    BED_TYPE_FROLI_REMOTE: "Froli remote",
    BED_TYPE_ROEWA_LEGACY: "RÖWA remote",
    BED_TYPE_COMFORTBASE_ORE: "ComfortBase",
    BED_TYPE_SOFLIER: "Soflier",
    BED_TYPE_GARDAFLEX: "Gardaflex",
    BED_TYPE_HUGEL: "Hugel / Motion Plus",
    BED_TYPE_OKIN_COWAY: "OKIN motion Bed (Coway)",
    BED_TYPE_LUFFABENZPRO3: "LUFFABENZPRO3",
    BED_TYPE_TEMPUR_CHINA: "Tempur China",
    BED_TYPE_SHERWOOD: "Sherwood Bedding",
    BED_TYPE_SMARTREST: "Smartrest Motion Bed",
    BED_TYPE_BEYOSA: "Beyosa",
    BED_TYPE_AXIS: "Axis Adjustable Base",
    BED_TYPE_SLEEP_ASSIST_PRO: "Sleep Assist Pro",
    BED_TYPE_SLEEP_ASSISTANT: "Sleep Assist",
    BED_TYPE_SMARTLIFE: "KingKoil Smartlife",
    BED_TYPE_KING_CARE: "KINGKOIL King Care",
    BED_TYPE_GHOSTBED_TOPPER: "GhostBed Massage Topper",
    BED_TYPE_MASSAGE_MATTRESS: "Massage Mattress",
    BED_TYPE_SLEEPYQ: "SleepyQ (星港智能)",
    BED_TYPE_FANGCHUIBO: "纺锤波 (Fangchuibo)",
    BED_TYPE_AUTO_PILOT_2: "Auto Pilot 2.0 (Diamond Mattress)",
    BED_TYPE_AIRELOOM_ADAPT: "Aireloom Adapt / React",
    BED_TYPE_IBEDFLEX: "iBedFLEX, BlueTec, Rezet and NGmatt",
    BED_TYPE_AIRWAVY: "AirWavy",
    BED_TYPE_INTEX: "INTEX Air Mattress Remote",
    BED_TYPE_SMART_AIR_BED: "Smart Air Bed",
    BED_TYPE_SMART_MATTRESS_PRO: "Smart Mattress Pro",
    BED_TYPE_SMART_ZONE_BED: "Smart Zone Bed",
    BED_TYPE_SAATVA_SOLAIRE: "Saatva Solaire / Digital Sleep",
    BED_TYPE_SOFTIDE_335: "Softide (舒福德)",
    BED_TYPE_TSI_RFP: "TSI RFP",
    BED_TYPE_MORPHEUS: "Morpheus Bed",
    BED_TYPE_ZINUS: "Zinus智能",
    BED_TYPE_BEYOND_SLEEP: "Beyond Sleep",
    BED_TYPE_VIBRA_SONIC: "Vibra Sonic",
    BED_TYPE_VIBRASONIC: "vibrasonic",
    BED_TYPE_BTVIBRO: "BTvibro",
    BED_TYPE_LENART_WALL_BED: "Lenart Electric Bed Concept",
    BED_TYPE_STAGEHANDS: "Stagehands",
}
SINGLE_ADDRESS_SIDE_AWARE_BED_TYPES: Final = frozenset(
    {
        BED_TYPE_ALYA,
        BED_TYPE_AUPING,
        BED_TYPE_LEISI,
        "cheerssleep",
        "ultramatic_smart_bed",
        "bobpowerbase",
        "bedtech",
        BED_TYPE_MLILY_REMOTE,
        BED_TYPE_ERGOMOTION_4,
        BED_TYPE_FITBED,
        BED_TYPE_GLAMOUR_SMART_BED,
        BED_TYPE_KEESON,
        BED_TYPE_QPLUS_APP,
        BED_TYPE_RONDURE,
        "smartbed",
        BED_TYPE_SLEEP_NUMBER,
        BED_TYPE_KAIDI,
        BED_TYPE_ISLEEP,
        BED_TYPE_KOMFYD,
        BED_TYPE_COMFYDS,
        BED_TYPE_RIZE,
        BED_TYPE_CASPER_BASE,
        "hush_base",
        "silksnow",
        BED_TYPE_GMMOTOR,
        BED_TYPE_MOTECK_BED_CONTROL,
        BED_TYPE_MOTOMOTION,
        BED_TYPE_SUTA_INTRETECH,
        BED_TYPE_SYMPHONY,
    }
)


def standalone_only_app(bed_type: object) -> str | None:
    """Return the display name of a profile that only supports standalone setup."""
    return _STANDALONE_ONLY_APP_NAMES.get(bed_type) if isinstance(bed_type, str) else None


def _suta_intretech_bed_count(capabilities: object) -> int | None:
    if not isinstance(capabilities, Mapping):
        return None
    snapshot = capabilities.get(BED_TYPE_SUTA_INTRETECH)
    if not isinstance(snapshot, Mapping):
        return None
    count = snapshot.get("bed_count")
    return count if type(count) is int and count in (1, 2) else None


def supports_single_address_pairing(
    bed_type: str | None,
    protocol_variant: str | None = None,
    *,
    resolved_variant: str | None = None,
    capabilities: object = None,
    product_type: str | None = None,
    ble_device_name: str | None = None,
    address: str | None = None,
) -> bool:
    """Return whether a bed can expose the Phase 3 single-address surface."""
    if bed_type == "richmat_classic_apps":
        from .profiles import dreamlab
        from .profiles.jerome2 import SIDE_LAYOUTS

        if protocol_variant == dreamlab.APP:
            return product_type in dreamlab.SIDE_LAYOUTS

        return protocol_variant == "jerome2" and product_type in SIDE_LAYOUTS
    if bed_type == "saatva":
        return protocol_variant == "bt3000fh_split_top"
    if bed_type == "bobpowerbase":
        return protocol_variant in ("elite_sh", "ultra_sh")
    if bed_type not in SINGLE_ADDRESS_SIDE_AWARE_BED_TYPES:
        return False
    if bed_type == BED_TYPE_ALYA:
        profile = ALYA_PROFILES.get(protocol_variant or "")
        return profile is not None and profile.side_controls
    if bed_type == BED_TYPE_AUPING:
        from .profiles.auping import stored_layout

        layout = stored_layout(
            capabilities.get(BED_TYPE_AUPING) if isinstance(capabilities, Mapping) else None
        )
        return layout is not None and layout.two_sided
    if bed_type == BED_TYPE_LEISI:
        from .profiles.leisi import LAYOUTS

        layout = LAYOUTS.get(product_type or "")
        return layout is not None and layout.two_sided
    if bed_type == BED_TYPE_MOTECK_BED_CONTROL:
        from .profiles.moteck_bed_control import REMOTES

        remote = REMOTES.get(product_type or "")
        return remote is not None and remote.two_sided
    if bed_type == BED_TYPE_FITBED:
        return protocol_variant == "double"
    if bed_type == "cheerssleep":
        return str(product_type) in {"51", "52", "140", "141", "172", "294"}
    if bed_type == BED_TYPE_MLILY_REMOTE:
        return product_type == "double"
    if bed_type == BED_TYPE_SYMPHONY:
        return str(product_type) in {"10", "15"}
    if bed_type in (BED_TYPE_KOMFYD, BED_TYPE_COMFYDS):
        return str(product_type) == "130"
    if bed_type == "bedtech":
        return protocol_variant in {"bt3000fh", "btx4fh", "btx5fh"}
    if bed_type == BED_TYPE_MOTOMOTION:
        from .profiles.motomotion import Profile

        try:
            return Profile(ble_device_name or "").sides
        except ValueError:
            return False
    if bed_type == BED_TYPE_KEESON:
        # Auto can resolve to incompatible P2/JSON/OEM frames at connection.
        return protocol_variant in {"base", "ergomotion"}
    if bed_type == BED_TYPE_QPLUS_APP:
        # MX's P2 frames carry no A/B selector.
        return product_type != "MX"
    if bed_type == BED_TYPE_ERGOMOTION_4:
        from .beds.ergomotion4.profiles import PRODUCTS

        product = PRODUCTS.get(product_type or "H")
        return product is not None and product.protocol == "P1"
    if bed_type == BED_TYPE_GMMOTOR:
        from .beds.gmmotor.profiles import load_profile

        try:
            return product_type is not None and 1 in load_profile(product_type).sides
        except ValueError:
            return False
    if bed_type == "silksnow":
        from .profiles.silksnow import PROFILES
        profile = PROFILES.get(protocol_variant or "")
        return profile is not None and profile.row[11]
    if bed_type == "hush_base":
        from .profiles.hush import HUSH_BASE_SIDE_VARIANTS

        return protocol_variant in HUSH_BASE_SIDE_VARIANTS
    if bed_type == BED_TYPE_CASPER_BASE:
        from .profiles.casper import CASPER_BASE_SIDE_VARIANTS

        return protocol_variant in CASPER_BASE_SIDE_VARIANTS
    if bed_type == BED_TYPE_KAIDI:
        effective_variant = (
            resolved_variant
            if protocol_variant in {None, VARIANT_AUTO}
            else protocol_variant
        )
        return effective_variant == KAIDI_VARIANT_SEAT_1_2
    if bed_type == "smartbed":
        from .beds.smartbed.setup import verified_ab

        # Only the CB24AB profile serializes a side of its own.
        return protocol_variant == "cb24_ab" or (
            protocol_variant in (None, VARIANT_AUTO) and verified_ab(capabilities)
        )
    if bed_type == BED_TYPE_SUTA_INTRETECH:
        from .profiles.suta_intretech import is_intretech_mac

        if address is not None and not is_intretech_mac(address):
            return True
        # Framed receivers reporting a single bed cannot be single-address paired.
        # Unknown count stays eligible for the live probe in single_address_pairing_needs_proof().
        return _suta_intretech_bed_count(capabilities) != 1
    return True


def is_paired(entry_data: Mapping[str, Any]) -> bool:
    """Return whether ``entry_data`` describes a paired bed."""
    return bool(entry_data.get(CONF_PAIR_ID))


def make_pair_id(addresses: Iterable[str]) -> str:
    """Return a stable, deterministic ``pair_<hash>`` for a set of member MACs.

    Order-independent and idempotent: re-pairing the same two devices yields the
    same id, so ``_abort_if_unique_id_configured`` rejects an accidental
    duplicate pair. A synthetic id is required because Home Assistant enforces
    one entry per member MAC, so a pair cannot claim either MAC as its
    ``unique_id``.
    """
    normalized = sorted({addr.upper() for addr in addresses if addr})
    if not normalized:
        raise ValueError("make_pair_id requires at least one member address")
    digest = hashlib.sha1("|".join(normalized).encode()).hexdigest()
    return f"pair_{digest[:12]}"


def iter_children(entry_data: Mapping[str, Any]) -> list[ChildDescriptor]:
    """Return the child descriptors for a paired entry (empty if not paired)."""
    children = entry_data.get(CONF_PAIR_CHILDREN)
    if not isinstance(children, list):
        return []
    return [child for child in children if isinstance(child, dict)]


def get_child(entry_data: Mapping[str, Any], side: str) -> ChildDescriptor | None:
    """Return the child descriptor for ``side`` (``left``/``right``) or ``None``."""
    for child in iter_children(entry_data):
        if child.get(CONF_SIDE) == side:
            return child
    return None


CHILD_INHERITANCE_EXCLUDED_KEYS: Final = frozenset(
    {
        # App settings that belong to one physical side. Shared keys such
        # as has_massage and has_light are stored on every side anyway.
        CONF_PRODUCT_TYPE, *CONF_REVERSE_MOTORS,
        CONF_FSM_RELAX_MEMORY_NAMES, CONF_LIMOSS_REMOTE_THEME,
        # The upgrade review belongs to the entry, not to either side.
        CONF_PROFILE_REVIEW_PENDING,
        CONF_PROFILE_REVIEW_KEPT,
        # Each side stores its own profile id; the parent's must never stand in.
        CONF_PROFILE_ID,
        CONF_PROFILE_MIGRATION,
        CONF_PAIR_ID,
        CONF_PAIR_MODE,
        CONF_PAIR_CHILDREN,
        CONF_PAIR_MEMBER_ADDRESSES,
        # The Bluetooth name identifies one receiver, just like its bond.
        CONF_BLE_DEVICE_NAME,
        *RUNTIME_BOND_KEYS,
        *VMATBASIC_CONFIG_KEYS,
        CONF_LIMOSS_REMOTE_STATE,
    }
)


def inheritable_child_fields(data: Mapping[str, Any]) -> dict[str, Any]:
    """Return fields that may flow from a paired parent into a child view."""
    return {
        key: value
        for key, value in data.items()
        if key not in CHILD_INHERITANCE_EXCLUDED_KEYS
    }


def effective_child_data(
    entry_data: Mapping[str, Any],
    side: str,
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the config a paired side reads through its child entry view.

    Shared parent fields are inherited, the side descriptor overrides them, and
    current parent options win last. Pair routing and top-level bond state are
    deliberately excluded: a bond belongs to one BLE address and must never
    bleed from the parent (or the other side) into this child.
    """
    descriptor = get_child(entry_data, side)
    if descriptor is None:
        raise ValueError(f"Paired entry has no child for side {side!r}")
    shared = inheritable_child_fields(entry_data)
    overrides = inheritable_child_fields(options or {})
    side_owned = side_owned_profile_fields(descriptor)
    overrides = {key: value for key, value in overrides.items() if key not in side_owned}
    return {**shared, **descriptor, **overrides}


def side_owned_profile_fields(child_data: Mapping[str, Any]) -> frozenset[str]:
    """Return profile-owned options that must remain attached to one child."""
    from .app_profiles import per_side_profile

    bed_type = child_data.get(CONF_BED_TYPE)
    variant = child_data.get(CONF_PROTOCOL_VARIANT)
    profile = per_side_profile(
        bed_type if isinstance(bed_type, str) else None,
        variant if isinstance(variant, str) else None,
    )
    if profile is None:
        return frozenset()
    fields = set(profile.keys)
    if profile.variant_owned:
        fields.add(CONF_PROTOCOL_VARIANT)
    return frozenset(fields)


def filter_child_options(
    child_data: Mapping[str, Any], options: Mapping[str, Any]
) -> dict[str, Any]:
    """Keep a parent option overlay from replacing one child's app profile."""
    side_owned = side_owned_profile_fields(child_data)
    return {
        key: value
        for key, value in inheritable_child_fields(options).items()
        if key not in side_owned
    }


def pair_member_addresses(entry_data: Mapping[str, Any]) -> list[str]:
    """Return the normalized member MACs of a paired entry, order-stable.

    Prefers the flat ``CONF_PAIR_MEMBER_ADDRESSES`` list (kept for discovery
    dedup) and falls back to deriving them from the child descriptors. Each
    address appears once; uppercased.
    """
    raw: list[str] = []
    flat = entry_data.get(CONF_PAIR_MEMBER_ADDRESSES)
    if isinstance(flat, (list, tuple)):
        raw.extend(addr for addr in flat if isinstance(addr, str))
    for child in iter_children(entry_data):
        addr = child.get(CONF_ADDRESS)
        if isinstance(addr, str):
            raw.append(addr)

    seen: set[str] = set()
    result: list[str] = []
    for addr in raw:
        upper = addr.upper()
        if upper and upper not in seen:
            seen.add(upper)
            result.append(upper)
    return result


def with_updated_child(
    entry_data: Mapping[str, Any],
    side: str,
    patch: Mapping[str, Any],
    *,
    remove: Collection[str] = (),
) -> dict[str, Any]:
    """Return a copy of ``entry.data`` with one child updated.

    Pure: the caller persists the result with ``async_update_entry``. This is the
    single chokepoint for runtime per-side mutations (e.g. a bed-type/angle
    correction), so such updates always target the right descriptor instead of
    exploding into flat top-level keys.

    Keys in ``remove`` are deleted after the patch is applied. Deletion support
    matters for runtime bond state: a confirmed removal must not leave a stale
    child marker that later suppresses pairing or reappears after splitting.

    Raises ``ValueError`` for an unknown side or a non-paired entry, so a
    mistargeted update fails loudly rather than silently writing nothing.
    """
    if side not in PAIR_SIDES:
        raise ValueError(f"Unknown pair side {side!r}; expected one of {PAIR_SIDES}")

    children = iter_children(entry_data)
    if not children:
        raise ValueError("with_updated_child called on a non-paired entry")

    updated: list[dict[str, Any]] = []
    matched = False
    for child in children:
        if child.get(CONF_SIDE) == side:
            child_data = {**child, **patch}
            for key in remove:
                child_data.pop(key, None)
            updated.append(child_data)
            matched = True
        else:
            updated.append({**child})

    if not matched:
        raise ValueError(f"Paired entry has no child for side {side!r}")

    new_data = dict(entry_data)
    new_data[CONF_PAIR_CHILDREN] = updated
    return new_data


_OTHER_SIDE: Final = {SIDE_LEFT: SIDE_RIGHT, SIDE_RIGHT: SIDE_LEFT}
# The left receiver's model or layout decides what these apps offer on each side,
# or, for the Glamour mattresses, each receiver is built as the left or right one.
_LEFT_RECEIVER_ROLE_BED_TYPES: Final = frozenset(
    {BED_TYPE_AEROFLEX, BED_TYPE_TRUEMOTION, *GLAMOUR_BED_TYPES}
)


def can_swap_sides(
    entry_data: Mapping[str, Any], options: Mapping[str, Any] | None = None
) -> bool:
    """Return whether left and right are only names for a pair's two receivers.

    On one address the side is part of the commands and of every entity's
    identity, and some apps keep features such as memory on the left receiver.
    """
    from .app_profiles import pair_profile
    from .profile_id import entry_profile_id, profile_route

    if entry_data.get(CONF_PAIR_MODE) != PAIR_MODE_SEPARATE_ADDRESS:
        return False
    for side in PAIR_SIDES:
        if get_child(entry_data, side) is None:
            return False
        route = profile_route(entry_profile_id(effective_child_data(entry_data, side, options)))
        profile = pair_profile(route.bed_type, route.variant)
        if route.bed_type in _LEFT_RECEIVER_ROLE_BED_TYPES or (
            profile is not None and profile.ordered_pair
        ):
            return False
    return True


def name_after_swap(name: str, side: str) -> str:
    """Return a receiver's name once it leaves ``side``.

    Only a name that says the side changes: "Bed left" becomes "Bed right",
    while "RC2" stays.
    """
    other = _OTHER_SIDE[side]
    for old, new in ((side, other), (side.title(), other.title()), (side.upper(), other.upper())):
        name = re.sub(rf"(?<![^\W_]){old}(?![^\W_])", new, name)
    return name


def swap_pair_sides(entry_data: Mapping[str, Any]) -> dict[str, Any]:
    """Return a two-address pair's data with its receivers on each other's side.

    Each descriptor moves whole, so a receiver keeps its app, settings, bond
    and provenance. Everything the parent stores by side moves with it.
    """
    moved: dict[str, dict[str, Any]] = {}
    for side, other in _OTHER_SIDE.items():
        child: dict[str, Any] = {**(get_child(entry_data, side) or {}), CONF_SIDE: other}
        for key in (CONF_NAME, KEY_ORIGIN_TITLE):
            if isinstance(name := child.get(key), str):
                child[key] = name_after_swap(name, side)
        origin = child.get(KEY_ORIGIN_DATA)
        if isinstance(origin, Mapping) and isinstance(name := origin.get(CONF_NAME), str):
            child[KEY_ORIGIN_DATA] = {**origin, CONF_NAME: name_after_swap(name, side)}
        moved[other] = child

    def by_new_side(values: Mapping[str, Any]) -> dict[str, Any]:
        return {_OTHER_SIDE.get(side, side): value for side, value in values.items()}

    data = dict(entry_data)
    data[CONF_PAIR_CHILDREN] = [moved[side] for side in PAIR_SIDES]
    data[CONF_PAIR_MEMBER_ADDRESSES] = [
        str(moved[side][CONF_ADDRESS]).upper() for side in PAIR_SIDES
    ]
    # The shared bed type is the left side's, as build_pair_entry_data sets it.
    if CONF_BED_TYPE in moved[SIDE_LEFT]:
        data[CONF_BED_TYPE] = moved[SIDE_LEFT][CONF_BED_TYPE]
    if isinstance(devices := data.get(KEY_PHYSICAL_DEVICES), Mapping):
        data[KEY_PHYSICAL_DEVICES] = by_new_side(devices)
    record = data.get(CONF_PROFILE_MIGRATION)
    if isinstance(record, Mapping) and isinstance(sides := record.get("sides"), Mapping):
        data[CONF_PROFILE_MIGRATION] = {**record, "sides": by_new_side(sides)}
    return data


# Pair-only keys live on the parent and must never appear in a child descriptor
# built from a single-bed entry's data.
_PAIR_ONLY_DESCRIPTOR_KEYS = frozenset(
    {
        CONF_PAIR_ID,
        CONF_PAIR_MODE,
        CONF_PAIR_CHILDREN,
        CONF_PAIR_MEMBER_ADDRESSES,
    }
)


def octo_snapshot_from_descriptor(
    descriptor: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Return a side's persisted Octo capability snapshot, or None.

    The snapshot lives under the descriptor's ``capabilities`` dict, namespaced
    by bed type (``capabilities['octo']``). Old pairs that predate the snapshot
    simply have no ``capabilities``/``octo`` key and fall back to None.
    """
    if not descriptor:
        return None
    caps = descriptor.get("capabilities") or {}
    namespace = BED_TYPE_COSYWORLD if descriptor.get(CONF_BED_TYPE) == BED_TYPE_COSYWORLD else BED_TYPE_OCTO
    octo = caps.get(namespace)
    return dict(octo) if isinstance(octo, Mapping) else None


def single_data_from_child(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    """Reconstruct standalone entry data from a paired child descriptor.

    Pair-only routing/provenance and capability snapshots are removed. All
    ordinary bed configuration, including options folded into the descriptor at
    pairing time, is retained.

    Bond state and the latest observed BLE name are taken from the live descriptor
    rather than the frozen pre-combine snapshot. A bond belongs to a BLE address,
    so whatever the side proved or had removed while it was combined is still true.
    Absence is meaningful too, or a bond removed while paired would resurrect on
    the standalone entry and later authorize removing a bond that is gone.
    """
    origin_data = descriptor.get(KEY_ORIGIN_DATA)
    if isinstance(origin_data, Mapping):
        data = dict(origin_data)
        live_keys = {*RUNTIME_BOND_KEYS, CONF_BLE_DEVICE_NAME, CONF_LIMOSS_REMOTE_STATE}
        if data.get(CONF_BED_TYPE) == BED_TYPE_LIMOSS_REMOTE:
            live_keys.update(LIMOSS_REMOTE_CONFIG_KEYS)
        for key in live_keys:
            if key in descriptor:
                data[key] = descriptor[key]
            elif key in RUNTIME_BOND_KEYS or key in LIMOSS_REMOTE_CONFIG_KEYS:
                data.pop(key, None)
        return data

    return _without_pair_bookkeeping(descriptor)


def _without_pair_bookkeeping(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    """Return a side's own bed configuration: no side, provenance or pair snapshots."""
    data = {
        key: value
        for key, value in descriptor.items()
        if key
        not in {
            CONF_SIDE,
            KEY_ABSORBED_ENTRY_ID,
            KEY_ORIGIN_UNIQUE_ID,
            KEY_ORIGIN_TITLE,
            KEY_ORIGIN_SOURCE,
            KEY_ORIGIN_DATA,
            KEY_ORIGIN_OPTIONS,
        }
    }
    capabilities = data.get("capabilities")
    if isinstance(capabilities, Mapping):
        remaining = {
            key: value
            for key, value in capabilities.items()
            if key not in {PAIR_LAYOUT_CAPABILITY_KEY, BED_TYPE_OCTO, BED_TYPE_COSYWORLD}
        }
        if remaining:
            data["capabilities"] = remaining
        else:
            data.pop("capabilities", None)
    return data


def single_options_from_child(descriptor: Mapping[str, Any]) -> dict[str, Any]:
    """Return the original standalone options when provenance is available."""
    origin_options = descriptor.get(KEY_ORIGIN_OPTIONS)
    return dict(origin_options) if isinstance(origin_options, Mapping) else {}


# Connection preferences describe how Home Assistant reaches a receiver, not
# what the receiver is. Splitting a pair keeps the values the user chose while
# combined; bed type, app profile and side settings revert to the originals.
SPLIT_RETAINED_KEYS: Final = (
    CONF_PREFERRED_ADAPTER,
    CONF_IDLE_DISCONNECT_SECONDS,
    CONF_CONNECTION_MODE,
)


def standalone_config_after_split(
    entry_data: Mapping[str, Any],
    entry_options: Mapping[str, Any],
    side: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return the standalone data and options one side gets when a pair splits.

    The original pre-combination configuration is restored, except for
    ``SPLIT_RETAINED_KEYS``: those take the value the side used while paired,
    including edits made through the receiver or parent settings. A retained
    value is written to data and removed from options, so a restored original
    option cannot shadow it.
    """
    descriptor = get_child(entry_data, side)
    if descriptor is None:
        raise ValueError(f"Paired entry has no child for side {side!r}")
    data = single_data_from_child(descriptor)
    options = single_options_from_child(descriptor)
    if entry_data.get(CONF_PAIR_MODE) == PAIR_MODE_SINGLE_ADDRESS:
        current: Mapping[str, Any] = {**entry_data, **entry_options}
    else:
        current = effective_child_data(entry_data, side, entry_options)
    for key in SPLIT_RETAINED_KEYS:
        options.pop(key, None)
        if key in current:
            data[key] = current[key]
        else:
            data.pop(key, None)
    from .profile_id import with_profile_ids

    # The restored route decides the id; a stale or side-level copy never does.
    return with_profile_ids(data, options), options


def _descriptor_from_single(
    data: Mapping[str, Any],
    side: str,
    octo_snapshot: Mapping[str, Any] | None = None,
    layout_snapshot: Mapping[str, Any] | None = None,
    *,
    absorbed_entry_id: str | None = None,
    origin_unique_id: str | None = None,
    origin_title: str | None = None,
    origin_source: str | None = None,
    origin_data: Mapping[str, Any] | None = None,
    origin_options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a child descriptor from a single-bed entry's data.

    ``octo_snapshot`` is an optional Octo capability snapshot captured from the
    live bed at pairing; it is stored under ``capabilities['octo']`` so an OFFLINE
    paired side can be minted with the right light/RGBW/memory/synchro entities.

    ``absorbed_entry_id`` / ``origin_unique_id`` are the original single entry's
    provenance, recorded so the pair's setup can re-home its registry rows in
    place (history-preserving conversion) and unpair can recreate it.
    """
    descriptor = {
        key: value for key, value in data.items() if key not in _PAIR_ONLY_DESCRIPTOR_KEYS
    }
    descriptor[CONF_SIDE] = side
    if octo_snapshot or layout_snapshot:
        capabilities = dict(descriptor.get("capabilities") or {})
        if octo_snapshot:
            namespace = BED_TYPE_COSYWORLD if data.get(CONF_BED_TYPE) == BED_TYPE_COSYWORLD else BED_TYPE_OCTO
            capabilities[namespace] = dict(octo_snapshot)
        if layout_snapshot:
            capabilities[PAIR_LAYOUT_CAPABILITY_KEY] = dict(layout_snapshot)
        descriptor["capabilities"] = capabilities
    if absorbed_entry_id:
        descriptor[KEY_ABSORBED_ENTRY_ID] = absorbed_entry_id
    if origin_unique_id:
        descriptor[KEY_ORIGIN_UNIQUE_ID] = origin_unique_id
    if origin_title:
        descriptor[KEY_ORIGIN_TITLE] = origin_title
    if origin_source:
        descriptor[KEY_ORIGIN_SOURCE] = origin_source
    if origin_data is not None:
        descriptor[KEY_ORIGIN_DATA] = dict(origin_data)
    if origin_options is not None:
        descriptor[KEY_ORIGIN_OPTIONS] = dict(origin_options)
    return descriptor


def aeroflex_pair_supported(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """The receiver chosen for each side must stay bound to that side."""
    from .profiles.aeroflex import confirmed_address

    addresses = (left.get(CONF_ADDRESS), right.get(CONF_ADDRESS))
    return (
        left.get(CONF_BED_TYPE) == right.get(CONF_BED_TYPE) == BED_TYPE_AEROFLEX
        and left.get(CONF_PRODUCT_TYPE) == SIDE_LEFT
        and right.get(CONF_PRODUCT_TYPE) == SIDE_RIGHT
        and confirmed_address(left, addresses[0])
        and confirmed_address(right, addresses[1])
        and str(addresses[0]).upper() != str(addresses[1]).upper()
    )


def truemotion_pair_supported(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """The primary has a dual editor and the partner passes the app name filter."""
    return (
        left.get(CONF_BED_TYPE) == right.get(CONF_BED_TYPE) == BED_TYPE_TRUEMOTION
        and truemotion.supports_pair_primary(left.get(CONF_BLE_DEVICE_NAME))
        and truemotion.name_matches(right.get(CONF_BLE_DEVICE_NAME))
    )


def is_bed_control_6_2(data: Mapping[str, Any]) -> bool:
    return (
        data.get(CONF_BED_TYPE) == BED_TYPE_LINAK
        and data.get(CONF_PROTOCOL_VARIANT) == LINAK_VARIANT_BED_CONTROL_6_2
    )


def uses_suta_panels(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return any(
        item.get(CONF_BED_TYPE) == BED_TYPE_SUTA
        and item.get(CONF_PROTOCOL_VARIANT) == SUTA_VARIANT_32337
        for item in (left, right)
    )


def suta_pair_supported(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """A pair starts from an eligible panel before the second address is selected."""
    from .profiles.suta import can_start_pair, can_use_pair_side

    if not all(
        item.get(CONF_BED_TYPE) == BED_TYPE_SUTA
        and item.get(CONF_PROTOCOL_VARIANT) == SUTA_VARIANT_32337
        for item in (left, right)
    ):
        return False
    names = tuple(str(item.get(CONF_BLE_DEVICE_NAME, "")) for item in (left, right))
    return all(map(can_use_pair_side, names)) and any(map(can_start_pair, names))


def build_pair_entry_data(
    left_data: Mapping[str, Any],
    right_data: Mapping[str, Any],
    *,
    name: str,
    left_octo_snapshot: Mapping[str, Any] | None = None,
    right_octo_snapshot: Mapping[str, Any] | None = None,
    left_layout_snapshot: Mapping[str, Any] | None = None,
    right_layout_snapshot: Mapping[str, Any] | None = None,
    left_origin: tuple[str, str | None] | None = None,
    right_origin: tuple[str, str | None] | None = None,
    left_origin_title: str | None = None,
    right_origin_title: str | None = None,
    left_origin_source: str | None = None,
    right_origin_source: str | None = None,
    left_origin_data: Mapping[str, Any] | None = None,
    right_origin_data: Mapping[str, Any] | None = None,
    left_origin_options: Mapping[str, Any] | None = None,
    right_origin_options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a separate-address paired entry's data from two single-bed datas.

    Each single bed becomes a child descriptor (its full config, plus a ``side``).
    The shared family ``bed_type`` is taken from the left side. The synthetic
    ``pair_id`` is deterministic, so re-pairing the same two MACs is idempotent.

    ``left_octo_snapshot`` / ``right_octo_snapshot`` are optional per-side Octo
    capability snapshots captured from the live beds at pairing.

    ``left_origin`` / ``right_origin`` are each ``(entry_id, unique_id)`` for the
    original single entry being absorbed, recorded as descriptor provenance so the
    pair's setup re-homes that entry's registry rows in place instead of letting
    the platforms recreate them (preserving per-side history/customizations).
    """
    if is_bed_control_6_2(left_data) != is_bed_control_6_2(right_data):
        raise invalid("linak_bed_control_pair")
    for item in (left_data, right_data):
        if (app := standalone_only_app(item.get(CONF_BED_TYPE))) is not None:
            raise ValueError(f"{app} supports standalone entries only")
    for app, bases in MATCHED_BASES.items():
        if app in (left_data.get(CONF_BED_TYPE), right_data.get(CONF_BED_TYPE)) and (
            left_data.get(CONF_BED_TYPE) != right_data.get(CONF_BED_TYPE)
            or left_data.get(CONF_PROTOCOL_VARIANT) not in bases
            or left_data.get(CONF_PROTOCOL_VARIANT) != right_data.get(CONF_PROTOCOL_VARIANT)
        ):
            raise invalid("action_rejected", reason="Choose two bases of the same model")
    if "myisense" in (left_data.get(CONF_BED_TYPE), right_data.get(CONF_BED_TYPE)) and (
        left_data.get(CONF_BED_TYPE) != right_data.get(CONF_BED_TYPE)
        or left_data.get(CONF_PROTOCOL_VARIANT) not in MYISENSE_PAIRED
        or left_data.get(CONF_PROTOCOL_VARIANT) != right_data.get(CONF_PROTOCOL_VARIANT)
    ):
        raise invalid("myisense_pair")
    if any(item.get(CONF_BED_TYPE) == "personal_comfort" for item in (left_data, right_data)) and any(
        item.get(CONF_BED_TYPE) != "personal_comfort"
        or item.get(CONF_PROTOCOL_VARIANT) not in {"malouf", "reverie_v1", "reverie_v2"}
        or item.get(CONF_PRODUCT_TYPE) == "none"
        for item in (left_data, right_data)
    ):
        raise ValueError("Only configured Personal Comfort bases can be combined")
    if any(item.get(CONF_BED_TYPE) == "saatva" and item.get(CONF_PROTOCOL_VARIANT) not in SAATVA_TWO_RECEIVER_PROFILES
           for item in (left_data, right_data)):
        raise invalid("not_supported_by_bed", feature="two-receiver pairing")
    if any(item.get(CONF_BED_TYPE) == "instant_comfort" for item in (left_data, right_data)) and any(
        item.get(CONF_BED_TYPE) != "instant_comfort"
        or item.get(CONF_PROTOCOL_VARIANT) not in {"malouf", "reverie_v1", "reverie_v2"}
        for item in (left_data, right_data)
    ):
        raise ValueError("Only configured Instant Comfort bases can be combined")
    if (
        BED_TYPE_TRUEMOTION in (left_data.get(CONF_BED_TYPE), right_data.get(CONF_BED_TYPE))
        and not truemotion_pair_supported(left_data, right_data)
    ):
        raise invalid("truemotion_pair")
    if uses_suta_panels(left_data, right_data) and not suta_pair_supported(left_data, right_data):
        raise invalid("action_rejected", reason="Choose two SUTA Smart Home 3.23.37 bases, including a model that supports paired control")
    if (
        BED_TYPE_AEROFLEX in (left_data.get(CONF_BED_TYPE), right_data.get(CONF_BED_TYPE))
        and not aeroflex_pair_supported(left_data, right_data)
    ):
        raise invalid("aeroflex_pair")
    left_addr = left_data[CONF_ADDRESS]
    right_addr = right_data[CONF_ADDRESS]
    left_entry_id, left_unique_id = left_origin or (None, None)
    right_entry_id, right_unique_id = right_origin or (None, None)

    data: dict[str, Any] = {
        CONF_PAIR_ID: make_pair_id([left_addr, right_addr]),
        CONF_PAIR_MODE: PAIR_MODE_SEPARATE_ADDRESS,
        CONF_BED_TYPE: left_data.get(CONF_BED_TYPE),
        CONF_NAME: name,
        CONF_PAIR_MEMBER_ADDRESSES: [left_addr.upper(), right_addr.upper()],
        CONF_PAIR_CHILDREN: [
            _descriptor_from_single(
                left_data,
                SIDE_LEFT,
                left_octo_snapshot,
                left_layout_snapshot,
                absorbed_entry_id=left_entry_id,
                origin_unique_id=left_unique_id,
                origin_title=left_origin_title,
                origin_source=left_origin_source,
                origin_data=left_origin_data,
                origin_options=left_origin_options,
            ),
            _descriptor_from_single(
                right_data,
                SIDE_RIGHT,
                right_octo_snapshot,
                right_layout_snapshot,
                absorbed_entry_id=right_entry_id,
                origin_unique_id=right_unique_id,
                origin_title=right_origin_title,
                origin_source=right_origin_source,
                origin_data=right_origin_data,
                origin_options=right_origin_options,
            ),
        ],
    }
    return data


def build_single_address_pair_entry_data(
    single_data: Mapping[str, Any],
    *,
    name: str,
    transport_proven: bool = False,
    origin_entry_id: str | None = None,
    origin_unique_id: str | None = None,
    origin_title: str | None = None,
    origin_source: str | None = None,
    origin_options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert one side-aware entry into a reversible single-address pair.

    The physical entry remains in place and keeps its MAC unique id. Both child
    descriptors share that MAC and differ only in their wire-side selector.
    Top-level legacy data is retained so the one inner coordinator is created
    exactly as before; the side binding only applies to paired entity calls.
    """
    bed_type = cast("str | None", single_data.get(CONF_BED_TYPE))
    protocol_variant = cast("str | None", single_data.get(CONF_PROTOCOL_VARIANT))
    resolved_variant = cast(
        "str | None", single_data.get(CONF_KAIDI_RESOLVED_VARIANT)
    )
    address = cast("str", single_data[CONF_ADDRESS])
    if not supports_single_address_pairing(
        bed_type,
        protocol_variant,
        resolved_variant=resolved_variant,
        capabilities=single_data.get("capabilities"),
        product_type=single_data.get(CONF_PRODUCT_TYPE),
        ble_device_name=single_data.get(CONF_BLE_DEVICE_NAME),
        address=address,
    ):
        raise ValueError(f"{bed_type!r} does not support single-address pairing")

    if bed_type == "richmat_classic_apps" and not transport_proven:
        raise ValueError("Jerome side routing requires live framed transport proof")
    if (
        bed_type == BED_TYPE_SUTA_INTRETECH
        and single_address_pairing_needs_proof(
            bed_type,
            protocol_variant,
            address=address,
            capabilities=single_data.get("capabilities"),
        )
        and not transport_proven
    ):
        raise ValueError("SUTA (Intretech) single-address pairing requires a two-bed receiver")
    left = _descriptor_from_single(
        single_data,
        SIDE_LEFT,
        absorbed_entry_id=origin_entry_id,
        origin_unique_id=origin_unique_id,
        origin_title=origin_title,
        origin_source=origin_source,
        origin_data=single_data,
        origin_options=origin_options,
    )
    right = _descriptor_from_single(
        single_data,
        SIDE_RIGHT,
        absorbed_entry_id=origin_entry_id,
        origin_unique_id=origin_unique_id,
        origin_title=origin_title,
        origin_source=origin_source,
        origin_data=single_data,
        origin_options=origin_options,
    )

    if bed_type == BED_TYPE_QPLUS_APP:
        left[CONF_PROTOCOL_VARIANT] = QPLUS_VARIANT_SIDE_A
        right[CONF_PROTOCOL_VARIANT] = QPLUS_VARIANT_SIDE_B
    elif bed_type == BED_TYPE_RONDURE:
        left[CONF_PROTOCOL_VARIANT] = RONDURE_VARIANT_SIDE_A
        right[CONF_PROTOCOL_VARIANT] = RONDURE_VARIANT_SIDE_B
    elif bed_type in ("smartbed", BED_TYPE_ALYA):
        left[CONF_CB24_BED_SELECTION] = CB24_BED_SELECTION_A
        right[CONF_CB24_BED_SELECTION] = CB24_BED_SELECTION_B
    elif bed_type == "ultramatic_smart_bed":
        left[CONF_CB24_BED_SELECTION] = 1
        right[CONF_CB24_BED_SELECTION] = 2
    elif bed_type == BED_TYPE_SLEEP_NUMBER:
        left[CONF_PROTOCOL_VARIANT] = SLEEP_NUMBER_VARIANT_LEFT
        right[CONF_PROTOCOL_VARIANT] = SLEEP_NUMBER_VARIANT_RIGHT
    elif bed_type == BED_TYPE_KAIDI:
        left[CONF_PROTOCOL_VARIANT] = KAIDI_VARIANT_SEAT_1
        left[CONF_KAIDI_RESOLVED_VARIANT] = KAIDI_VARIANT_SEAT_1
        right[CONF_PROTOCOL_VARIANT] = KAIDI_VARIANT_SEAT_2
        right[CONF_KAIDI_RESOLVED_VARIANT] = KAIDI_VARIANT_SEAT_2

    data = dict(single_data)
    data.update(
        {
            CONF_PAIR_ID: make_pair_id([address]),
            CONF_PAIR_MODE: PAIR_MODE_SINGLE_ADDRESS,
            CONF_NAME: name,
            CONF_PAIR_MEMBER_ADDRESSES: [address.upper()],
            CONF_PAIR_CHILDREN: [left, right],
        }
    )
    return data


def side_setup(
    entry_data: Mapping[str, Any],
    side: str,
    options: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the setup one side of a separate-address pair runs, as a standalone bed's.

    It is what the side's coordinator reads, without the side, the provenance
    and the pairing snapshots that only a descriptor carries.
    """
    return _without_pair_bookkeeping(effective_child_data(entry_data, side, options))


def single_address_setup(entry_data: Mapping[str, Any]) -> dict[str, Any]:
    """Return the setup a single-address pair's one receiver runs, as a standalone bed's."""
    return {
        key: value
        for key, value in entry_data.items()
        if key not in _PAIR_ONLY_DESCRIPTOR_KEYS
        and key != KEY_SINGLE_ADDRESS_ORIGIN_ENTITY_UNIQUE_IDS
    }


def vmatbasic_pair_supported(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    """Only the linked V-MAT Basic profiles run two receivers as one bed."""
    return all(item.get(CONF_VMATBASIC_PROFILE) in {"cbi", "xtbox"} for item in (left, right))


def pair_layouts_match(
    bed_type: object, left: Mapping[str, Any], right: Mapping[str, Any]
) -> bool:
    """Return whether two sides' motor layouts allow combined controls."""
    if left == right or bed_type in (BED_TYPE_LEVA, BED_TYPE_TRUEMOTION):
        # Leva and TrueMotion select each receiver's model independently.
        # Combined controls still require a common capability on both sides.
        return True
    if bed_type == BED_TYPE_LEGGETT_GEN2:
        optional_motor = "second_head"
    elif bed_type == "instant_comfort":
        optional_motor = "pillow"
    else:
        return False

    def shared_layout(layout: Mapping[str, Any]) -> dict[str, Any]:
        return {**layout, "motor_keys": [key for key in layout["motor_keys"] if key != optional_motor]}

    return shared_layout(left) == shared_layout(right)


def single_address_pairing_needs_proof(
    bed_type: object,
    variant: object,
    *,
    address: str | None = None,
    capabilities: object = None,
) -> bool:
    """Whether Left and Right controls need a check on the connected receiver first."""
    if bed_type == BED_TYPE_SUTA_INTRETECH:
        from .profiles.suta_intretech import is_intretech_mac

        if address is not None and not is_intretech_mac(address):
            return False
        return _suta_intretech_bed_count(capabilities) != 2
    return bed_type in {"casper_base", "hush_base", "silksnow"} or (
        bed_type == "richmat_classic_apps" and variant in ("jerome2", "dreamlab2")
    )


def rebuild_pair_entry_data(
    entry_data: Mapping[str, Any],
    entry_options: Mapping[str, Any],
    setups: Mapping[str, Mapping[str, Any]],
    layouts: Mapping[str, Mapping[str, Any] | None],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return a separate-address pair's data and options with both sides on new setups.

    Each side's descriptor becomes its new setup, which is also what a later
    split restores. A shared setting the setups no longer agree on leaves the
    parent, and the inheritable options are folded into the sides, so neither
    can shadow a side's new setup. Raises what ``build_pair_entry_data`` raises
    for setups that cannot run as one bed.
    """
    olds = {side: get_child(entry_data, side) or {} for side in PAIR_SIDES}

    def octo_snapshot(side: str) -> dict[str, Any] | None:
        # A snapshot describes the receiver under the bed type that captured it.
        if setups[side].get(CONF_BED_TYPE) != olds[side].get(CONF_BED_TYPE):
            return None
        return octo_snapshot_from_descriptor(olds[side])

    def origin(side: str) -> tuple[str, str | None] | None:
        entry_id = olds[side].get(KEY_ABSORBED_ENTRY_ID)
        return (entry_id, olds[side].get(KEY_ORIGIN_UNIQUE_ID)) if entry_id else None

    left, right = setups[SIDE_LEFT], setups[SIDE_RIGHT]
    built = build_pair_entry_data(
        left,
        right,
        name=entry_data.get(CONF_NAME, ""),
        left_octo_snapshot=octo_snapshot(SIDE_LEFT),
        right_octo_snapshot=octo_snapshot(SIDE_RIGHT),
        left_layout_snapshot=layouts.get(SIDE_LEFT),
        right_layout_snapshot=layouts.get(SIDE_RIGHT),
        left_origin=origin(SIDE_LEFT),
        right_origin=origin(SIDE_RIGHT),
        left_origin_title=olds[SIDE_LEFT].get(KEY_ORIGIN_TITLE),
        right_origin_title=olds[SIDE_RIGHT].get(KEY_ORIGIN_TITLE),
        left_origin_source=olds[SIDE_LEFT].get(KEY_ORIGIN_SOURCE),
        right_origin_source=olds[SIDE_RIGHT].get(KEY_ORIGIN_SOURCE),
        left_origin_data=left,
        right_origin_data=right,
        left_origin_options={},
        right_origin_options={},
    )
    for side in PAIR_SIDES:
        # A side without an absorbed entry still splits under its own unique ID.
        if not olds[side].get(KEY_ABSORBED_ENTRY_ID) and (
            unique_id := olds[side].get(KEY_ORIGIN_UNIQUE_ID)
        ):
            child = get_child(built, side)
            assert child is not None
            child[KEY_ORIGIN_UNIQUE_ID] = unique_id
    data = dict(entry_data)
    for key in inheritable_child_fields(entry_data):
        if key == CONF_NAME:
            continue
        if key in left and key in right and left[key] == right[key]:
            data[key] = left[key]
        else:
            data.pop(key, None)
    data[CONF_BED_TYPE] = built[CONF_BED_TYPE]
    data[CONF_PAIR_CHILDREN] = built[CONF_PAIR_CHILDREN]
    folded = inheritable_child_fields(entry_options)
    return data, {key: value for key, value in entry_options.items() if key not in folded}


def rebuild_single_address_pair_entry_data(
    entry_data: Mapping[str, Any], setup: Mapping[str, Any]
) -> dict[str, Any]:
    """Return a single-address pair's data with its one receiver on a new setup.

    Raises ``ValueError`` when the setup has no Left and Right controls to keep.
    """
    old = next(iter(iter_children(entry_data)), {})
    data = build_single_address_pair_entry_data(
        setup,
        name=entry_data.get(CONF_NAME) or setup.get(CONF_NAME) or "",
        origin_entry_id=old.get(KEY_ABSORBED_ENTRY_ID),
        origin_unique_id=old.get(KEY_ORIGIN_UNIQUE_ID),
        origin_title=old.get(KEY_ORIGIN_TITLE),
        origin_source=old.get(KEY_ORIGIN_SOURCE),
        origin_options={},
    )
    if KEY_SINGLE_ADDRESS_ORIGIN_ENTITY_UNIQUE_IDS in entry_data:
        data[KEY_SINGLE_ADDRESS_ORIGIN_ENTITY_UNIQUE_IDS] = entry_data[
            KEY_SINGLE_ADDRESS_ORIGIN_ENTITY_UNIQUE_IDS
        ]
    return data
