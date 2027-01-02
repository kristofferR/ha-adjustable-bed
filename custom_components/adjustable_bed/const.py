"""Constants for the Adjustable Bed integration."""

from dataclasses import dataclass, field
from enum import IntFlag
from typing import Final, overload

# How every automatic choice reads in setup and Configure.
AUTOMATIC_LABEL: Final = "Automatic (recommended)"
DOMAIN: Final = "adjustable_bed"


@dataclass
class DetectionResult:
    """Result of bed type detection with confidence scoring.

    Attributes:
        bed_type: The detected bed type constant, or None if not detected
        confidence: Confidence score from 0.0 to 1.0:
            - 1.0: Unique UUID (Linak, Malouf NEW_OKIN, Reverie, Leggett Gen2)
            - 0.95: Manufacturer data match (e.g., DewertOkin Company ID)
            - 0.9: UUID + name pattern match or unique characteristic
            - 0.7: UUID + manufacturer data
            - 0.5: UUID only (ambiguous, shared by multiple bed types)
            - 0.3: Name pattern only (no UUID match)
        signals: List of detection signals that matched (e.g., ["uuid:linak", "name:bed"])
        ambiguous_types: List of other bed types that could match (for low confidence)
        detected_remote: Auto-detected remote code for Richmat beds
        manufacturer_id: BLE manufacturer Company ID if found
        requires_characteristic_check: True if post-connection check recommended
    """

    bed_type: str | None
    confidence: float
    signals: list[str] = field(default_factory=list)
    ambiguous_types: list[str] | None = None
    detected_remote: str | None = None
    manufacturer_id: int | None = None
    requires_characteristic_check: bool = False

    @property
    def variant(self) -> str | None:
        """Return the protocol variant of ``bed_type`` a matched signal names, if any."""
        for signal in self.signals:
            if (named := VARIANT_SIGNALS.get(signal)) is not None and named[0] == self.bed_type:
                return named[1]
        return None


@dataclass(frozen=True)
class ConnectionProfileSettings:
    """Connection timing profile settings for BLE connections."""

    max_retries: int
    retry_base_delay: float
    retry_jitter: float
    connection_timeout: float
    post_connect_delay: float


# Configuration keys
CONF_BED_TYPE: Final = "bed_type"
CONF_PROTOCOL_VARIANT: Final = "protocol_variant"
CONF_MOTOR_COUNT: Final = "motor_count"
CONF_STARCODE_COMMAND_SELECTOR: Final = "starcode_abm5_4_command_selector"
CONF_STARCODE_UI_SELECTOR: Final = "starcode_abm5_4_ui_selector"
# Last successful Z-Series manufacturer observation: True for exact CST13/CST14.
CONF_ZSERIES_ALARM_AVAILABLE: Final = "zseries_alarm_available"
CONF_STARCODE_TRANSPORT_SELECTOR: Final = "starcode_abm5_4_transport_selector"
STARCODE_APP_CONNECTION_TIMEOUT_SECONDS: Final = 8.0
STARCODE_APP_CONFIG_KEYS: Final = frozenset({CONF_STARCODE_COMMAND_SELECTOR, CONF_STARCODE_UI_SELECTOR, CONF_STARCODE_TRANSPORT_SELECTOR})
CONF_MOTION_BED_RESTORED: Final = "motion_bed_restored"
CONF_MOTION_BED_PRESET: Final = "motion_bed_preset"
CONF_MOTION_BED_MOVEMENT: Final = "motion_bed_movement"

CONF_STARCODE_M5X5_PROFILE: Final = "starcode_m5x5_profile"
CONF_STARCODE_M1X12_PROFILE: Final = "starcode_m1x12_profile"
CONF_STARCODE_LIFT_ENTRIES: Final = "starcode_lift_entries"
CONF_VIBRADORM_APP_PROFILE: Final = "vibradorm_app_profile"
CONF_SLEEPYS_ELITE_SELECTOR: Final = "sleepys_elite_selector"
SLEEPYS_ELITE_SELECTORS: Final = (
    "none",
    "BOX15",
    "BOX24",
    "BOX1220",
    "BOX1221",
    "BOX2422",
    "BOX2442",
    "BOX3633",
    "BOX25",
    "BOX25_STAR",
)
# Bound for ordinary HA button, cover and value commits on this source-held profile.
SLEEPYS_ELITE_NATIVE_ACTION_MS: Final = 300
CONF_VMATBASIC_PROFILE: Final = "vmatbasic_profile"
CONF_VMATBASIC_FLOOR_LEVEL: Final = "vmatbasic_floor_level"
CONF_VMATBASIC_FLOOR_MINUTES: Final = "vmatbasic_floor_minutes"
VMATBASIC_PROFILES: Final = {
    "basic": "V-MAT-BASIC-RF",
    "cbi": "V-MAT-BASIC-RF-CBI",
    "xtbox": "V-MAT-BASIC-RF-CBI with XT-Box",
}
VMATBASIC_CONFIG_KEYS: Final = frozenset(
    {
        CONF_VMATBASIC_PROFILE,
        CONF_VMATBASIC_FLOOR_LEVEL,
        CONF_VMATBASIC_FLOOR_MINUTES,
    }
)
CONF_VIBRADORM_APP_METADATA: Final = "vibradorm_app_metadata"
CONF_VIBRADORM_CONTROL_TYPE: Final = "vibradorm_control_type"
CONF_VIBRADORM_VMAT_REMOTE: Final = "vibradorm_vmat_remote"
CONF_VIBRADORM_RESTORED: Final = "vibradorm_restored"
CONF_VIBRADORM_FLOOR_LIGHT: Final = "vibradorm_floor_light"
CONF_VIBRADORM_FLOOR_DEFAULT: Final = "vibradorm_floor_default"
CONF_VIBRADORM_RGB: Final = "vibradorm_rgb"
CONF_VIBRADORM_LIGHT_EXTENSION: Final = "vibradorm_light_extension"
VIBRADORM_APP_PROFILES: Final = {
    "caresse": "Caresse Diamant", "werkmeister": "Werkmeister", "vmat": "VMAT",
    "froli": "Froli Control", "riposa": "riposa remote",
}
VIBRADORM_NORDIC_APPS: Final = ("vmat", "froli", "riposa")
"""Apps that pick a remote, resolve exact GATT roles and need a proven bond."""
VIBRADORM_APP_ONBOARDING_TIMEOUT_SECONDS: Final = 10.0
# HA operation budget includes the app's bounded queries and native OS pairing.
# It is not an app/device pairing timing claim.
VIBRADORM_VMAT_ONBOARDING_TIMEOUT_SECONDS: Final = 45.0
VIBRADORM_WERKMEISTER_CONTROLS: Final = {
    "5": "BF 11/21/374 VI remote (back and legs)",
    "7": "CF 17/21/382 VI remote (head, back, legs and feet)",
}
VIBRADORM_RESTORED_CONTROLS: Final = {
    "2": "Standard controls (retained type 2)",
    "3": "Seat controls (retained type 3)",
    "0": "Back and legs (retained type 0)",
    "5": "Back and legs (retained type 5)",
    "4": "Head, back and legs (retained type 4)",
    "6": "Head, back and legs (retained type 6)",
    "-1": "Head, back, legs and feet (retained type -1)",
    "1": "Head, back, legs and feet (retained type 1)",
    "7": "Head, back, legs and feet (retained type 7)",
    "other": "Memory and optional features, without motor controls",
}
VIBRADORM_APP_CONFIG_KEYS: Final = frozenset({
    CONF_VIBRADORM_APP_PROFILE, CONF_VIBRADORM_CONTROL_TYPE, CONF_VIBRADORM_RESTORED,
    CONF_VIBRADORM_FLOOR_LIGHT, CONF_VIBRADORM_RGB,
    CONF_VIBRADORM_LIGHT_EXTENSION, CONF_VIBRADORM_FLOOR_DEFAULT,
    CONF_VIBRADORM_VMAT_REMOTE,
})
CONF_LEGGETT_APP_PROFILE: Final = "leggett_app_profile"
CONF_LEGGETT_GEN2_PRODUCT_ID: Final = "leggett_gen2_product_id"
CONF_LEGGETT_GEN2_SPLIT_HEAD: Final = "leggett_gen2_split_head"
LEGGETT_APP_DEFAULT_PROFILE: Final = "prodigy4"
LEGGETT_APP_PROFILES: Final = {
    "prodigy2l": "Prodigy 2L (back, feet, lumbar)",
    "prodigy2": "Prodigy 2 (back, feet, pillow)",
    "prodigy4": "Prodigy 4 (back, feet, pillow, lumbar)",
    "useries": "U Series (back, feet, pillow)",
    "lp_control": "LP Control (back, feet, pillow, lumbar)",
}
LEGGETT_APP_MOTOR_COUNTS: Final = {
    "prodigy2l": 3, "prodigy2": 3, "prodigy4": 4, "useries": 3, "lp_control": 4,
}
CONF_LOGICDATA_APP_PROFILE: Final = "logicdata_app_profile"
CONF_LOGICDATA_APP_FAMILY: Final = "logicdata_app_family"
CONF_LOGICDATA_APP_LAYOUT: Final = "logicdata_app_layout"
CONF_LOGICDATA_APP_TRANSPORT: Final = "logicdata_app_transport"
LOGICDATA_APP_PROFILES: Final = {
    "phone": "MOTIONrelax phone app",
    "tablet": "MOTIONrelax tablet app",
    "sleep_smart": "Sleep Smart Air Mattress app (bed base)",
}
LOGICDATA_APP_FAMILIES: Final = {"p1": "P1 (standard)", "p2": "P2 (middle)"}
LOGICDATA_APP_LAYOUTS: Final = {
    "standard_2": "Back and legs (2 motors)",
    "vienna_split": "Vienna with left and right massage (2 motors)",
    "standard_3_neck": "Back, legs and neck",
    "standard_3_lumbar": "Back, legs and lumbar",
    "standard_3_hi_low": "Back, legs and height",
    "standard_3_split_upper": "Split upper (3 motors)",
    "standard_4": "Back, legs, neck and lumbar",
    "split_series": "Split series",
    "middle": "Middle layout",
}
LOGICDATA_APP_TRANSPORTS: Final = {
    "auto": AUTOMATIC_LABEL,
    "t1": "T1", "t2": "T2", "t3": "T3",
}

CONF_JIECANG_APP_PROFILE: Final = "jiecang_app_profile"
CONF_JIECANG_APP_LAYOUT: Final = "jiecang_app_layout"
CONF_JIECANG_APP_TRANSPORT: Final = "jiecang_app_transport"
JIECANG_DREAMOTION_108: Final = "dreamotion_108"
CONF_BEYOSA_CONFIRMED_ADDRESS: Final = "beyosa_confirmed_address"
CONF_BEYOSA_RECEIVER: Final = "beyosa_receiver"
JIECANG_APP_PROFILES: Final = {
    "dreamask": "ERGOBALANCE (Dreamask)",
    "dreamask_v2": "ERGOBALANCE 2.0",
    JIECANG_DREAMOTION_108: "Dream Motion 1.0.8",
    "dreamotion": "Dream Motion (version 1)",
    "dreamhd": "Dream Motion HD",
    "comfort_motion": "Comfort Motion",
}
JIECANG_APP_LAYOUTS: Final = {
    "standard_2": "Back and legs (2 motors)",
    "standard_3_neck": "Back, legs and neck",
    "standard_3_lumbar": "Back, legs and lumbar",
    "standard_3_hi_low": "Back, legs and height",
    "standard_3_split_upper": "Split upper (3 motors)",
    "standard_4_legacy": "Back, legs, neck and lumbar (legacy)",
    "standard_4_bilateral": "Bilateral (4 motors)",
    "split_series": "Split series",
    "split_after_bilateral": "Split after bilateral",
}
JIECANG_APP_TRANSPORTS: Final = {
    "auto": AUTOMATIC_LABEL,
    "g1": "G1",
    "g2": "G2",
    "g3": "G3",
}

CONF_MALOUF_LAYOUT: Final = "malouf_layout"
CONF_SHUS_LIFT_LAYOUT: Final = "shus_lift_layout"
CONF_MALOUF_MEMORY_SLOTS: Final = "malouf_memory_slots"
CONF_MALOUF_APP_PROFILE: Final = "malouf_app_profile"
CONF_MALOUF_APP_MODEL: Final = "malouf_app_model"
CONF_MALOUF_APP_TRANSPORT: Final = "malouf_app_transport"
CONF_MALOUF_APP_PRIMARY: Final = "malouf_app_primary"
APP_PROFILE_DR_OZ: Final = "dr_oz"
CONF_DR_OZ_RECEIVER: Final = "dr_oz_receiver"
CONF_CHEERS_SMART_BUTLER_RECEIVER: Final = "cheers_smart_butler_receiver"
CONF_SECRET_MOTIONBED_RECEIVER: Final = "secret_motionbed_receiver"
CONF_DEWERT_SMART_REMOTE_RECEIVER: Final = "dewert_smart_remote_receiver"
MALOUF_APP_PROFILES: Final = {
    "malouf": "Malouf Base", "lucid": "Lucid Base", APP_PROFILE_DR_OZ: "Dr Oz Base",
}
MALOUF_APP_MODELS: Final = {
    "Altitude": "Altitude",
    "E450": "E450",
    "E455": "E455",
    "Forte": "Forte",
    "GoodLifeBase": "Good Life Base",
    "GoodLifePremierBase": "Good Life Premier Base",
    "GoodLifeProBase": "Good Life Pro Base",
    "L300": "L300",
    "L600": "L600",
    "M455": "M455",
    "M550": "M550",
    "M555": "M555",
    "Premium": "Premium",
    "S655": "S655",
    "S750": "S750",
    "S755": "S755",
}
MALOUF_APP_TRANSPORTS: Final = {
    "auto": AUTOMATIC_LABEL,
    "richmat_single": "Richmat Nordic UART",
    "richmat_framed": "Richmat framed",
    "okin_legacy": "OKIN legacy (FFE5)",
    "okin_custom": "OKIN custom",
    "okin_new": "OKIN new (Nordic UART)",
}
CONF_HAS_MASSAGE: Final = "has_massage"
# Light controls, for app profiles where the user chooses whether they exist.
CONF_HAS_LIGHT: Final = "has_light"
CONF_HAS_LAMP: Final = "has_lamp"
# The product chosen in apps that drive both chairs and beds.
CONF_PRODUCT_TYPE: Final = "product_type"
PRODUCT_TYPES: Final = {"bed": "Bed", "chair": "Chair"}
# Per-channel motor direction flags an app sends with every movement command.
CONF_REVERSE_MOTORS: Final = tuple(f"reverse_motor_{i}" for i in range(1, 5))
CONF_DISABLE_ANGLE_SENSING: Final = "disable_angle_sensing"
# Form-only: the positive "Read bed position" toggle. It is stored as
# CONF_DISABLE_ANGLE_SENSING, and only where it differs from the route.
CONF_READ_POSITIONS: Final = "read_positions"
CONF_PREFERRED_ADAPTER: Final = "preferred_adapter"
CONF_MOTOR_PULSE_COUNT: Final = "motor_pulse_count"
CONF_MOTOR_PULSE_DELAY_MS: Final = "motor_pulse_delay_ms"
# How long the BLE link stays open after a command: released right away, kept
# for ``idle_disconnect_seconds``, or kept for good.
CONF_CONNECTION_MODE: Final = "connection_mode"
CONNECTION_MODE_RELEASE: Final = "release"
CONNECTION_MODE_IDLE: Final = "idle"
CONNECTION_MODE_ALWAYS: Final = "always"
CONF_IDLE_DISCONNECT_SECONDS: Final = "idle_disconnect_seconds"
CONF_PASSIVE_POSITION_RECONCILIATION: Final = "passive_position_reconciliation"
# The key a legacy per-entry copy of the integration-wide discovery switch used.
# The switch lives in discovery_settings' own Store and is set from the "Add
# Integration" menu; entries only drop this key (schema 5.2 and options saves).
CONF_DISABLE_DISCOVERY: Final = "disable_discovery"
CONF_BLE_DEVICE_NAME: Final = "ble_device_name"
CONF_OCTO_PIN: Final = "octo_pin"
CONF_OCTO_MOTOR_COUNT_OVERRIDE: Final = "octo_motor_count_override"
CONF_RICHMAT_REMOTE: Final = "richmat_remote"
CONF_RMCONTROL_PRODUCT: Final = "rmcontrol_product"
CONF_RMCONTROL_SIDE: Final = "rmcontrol_side"
CONF_GMMOTOR_SIDE: Final = "gmmotor_side"
CONF_LP_LEGACY_MODEL: Final = "lp_legacy_model"
CONF_LP_LEGACY_MODE: Final = "lp_legacy_mode"
CONF_LP_LEGACY_WRITE_UUID: Final = "lp_legacy_write_uuid"
CONF_LP_LEGACY_READ_UUID: Final = "lp_legacy_read_uuid"
CONF_JENSEN_PIN: Final = "jensen_pin"
CONF_SUTA_INTRETECH_PIN: Final = "suta_intretech_pin"
CONF_CB24_BED_SELECTION: Final = "cb24_bed_selection"
CONF_BLE_BOND_ESTABLISHED: Final = "ble_bond_established"
# Latched once a connection that skipped pair=True on the strength of
# CONF_BLE_BOND_ESTABLISHED was proven unbonded by the auth-gated probe. Some
# stacks (notably ESPHome proxies) do not carry a bond across connections, so
# trusting the marker there costs a guaranteed-failed attempt on every connect.
CONF_BLE_BOND_MARKER_UNRELIABLE: Final = "ble_bond_marker_unreliable"
# Entry-data key holding who owns the bond and how it was proven. Kept separate
# from the legacy boolean so an entry written by an older version is never
# mistaken for one with real provenance. Defined here rather than in
# bond_verification so the pure paired-bed helpers can carry bond state across
# a split without importing the Bluetooth stack.
CONF_BLE_BOND_CONTEXT: Final = "ble_bond_context"
# The scanner source that made a pairing attempt this integration could not
# prove, because the protocol offers no authentication-gated read. It scopes
# CONF_BLE_BOND_ESTABLISHED to that one route: with automatic routing a later
# connection can be re-ranked onto an adapter or proxy that was never bonded,
# and an unscoped marker suppresses pair=True there, failing authentication on a
# link that only needed pairing. Deliberately NOT stored in
# CONF_BLE_BOND_CONTEXT, which is built solely from positive proof and is what
# authorizes removing a host bond; nothing unproven may ever look like that.
CONF_BLE_BOND_ATTEMPTED_SOURCE: Final = "ble_bond_attempted_source"
CONF_SLEEP_NUMBER_MCR_CLIENT_ID: Final = "sleep_number_mcr_client_id"
# Bond state belongs to one BLE address, not to a config entry: whatever a side
# proved or removed while it was part of a paired bed stays true afterwards.
RUNTIME_BOND_KEYS: Final = (
    CONF_BLE_BOND_ESTABLISHED,
    CONF_BLE_BOND_MARKER_UNRELIABLE,
    CONF_BLE_BOND_CONTEXT,
    CONF_BLE_BOND_ATTEMPTED_SOURCE,
)
# Provenance for the motor pulse settings: True once the user has saved them from
# the options flow. Legacy config flows persisted generated defaults into entry
# data, so the mere presence of the pulse keys proves nothing, and a protocol
# migration could not tell a generated (10, 100) from a deliberate one. It kept
# reverting the user's choice on every connect (issue #368).
CONF_MOTOR_PULSE_USER_SET: Final = "motor_pulse_user_set"
CONF_BACK_MAX_ANGLE: Final = "back_max_angle"
CONF_LEGS_MAX_ANGLE: Final = "legs_max_angle"
CONF_KAIDI_ROOM_ID: Final = "kaidi_room_id"
CONF_KAIDI_TARGET_VADDR: Final = "kaidi_target_vaddr"
CONF_KAIDI_PRODUCT_ID: Final = "kaidi_product_id"
CONF_KAIDI_SOFA_ACU_NO: Final = "kaidi_sofa_acu_no"
CONF_KOMFYD_SEATING_RECEIVER: Final = "komfyd_seating_receiver"
CONF_KOMFYD_SEATING_CONFIGURED: Final = "komfyd_seating_configured"
# Remacro model selector: the lowest advertised manufacturer company ID.
CONF_REMACRO_MODEL: Final = "remacro_model"
# Remacro committed LED levels by model ID, the app's "LV"+model+address preference.
CONF_REMACRO_LED_LEVEL: Final = "remacro_led_level"
CONF_KAIDI_ADV_TYPE: Final = "kaidi_adv_type"
CONF_KAIDI_RESOLVED_VARIANT: Final = "kaidi_resolved_variant"
CONF_KAIDI_VARIANT_SOURCE: Final = "kaidi_variant_source"

# Paired-bed (Dual Bed 4.0) keys — see docs/design/dual-bed-4.0-plan.md.
# A paired entry stores a synthetic pair_id plus an ordered list of two child
# descriptors. Single-bed entries never carry CONF_PAIR_ID and are unaffected.
CONF_PAIR_ID: Final = "pair_id"
CONF_PAIR_MODE: Final = "pair_mode"
CONF_PAIR_CHILDREN: Final = "pair_children"
CONF_PAIR_MEMBER_ADDRESSES: Final = "pair_member_addresses"
# Per-child descriptor key for which physical side the child drives.
CONF_SIDE: Final = "side"

# Set by the minor-version 3 migration on entries from before the explicit app
# profiles whose route gained some, to the reviewed bed types and variants;
# cleared once the review is answered or the route changes.
CONF_PROFILE_REVIEW_PENDING: Final = "profile_review_pending"
# An explicit "Keep current setup" answer: the reviewed route signature and the
# app choices offered at that time. The review returns only for that route when
# a later release offers an app the user was not shown.
CONF_PROFILE_REVIEW_KEPT: Final = "profile_review_kept"

# Schema 5: the profile id the entry (or one paired side) runs, derived from the
# saved bed type, variant and app key (see profile_id.py), and the record the
# schema 5 migration left for diagnostics.
CONF_PROFILE_ID: Final = "profile_id"
CONF_PROFILE_MIGRATION: Final = "profile_migration"

# pair_mode values: one shared BLE link vs two separate per-side links.
PAIR_MODE_SINGLE_ADDRESS: Final = "single_address"
PAIR_MODE_SEPARATE_ADDRESS: Final = "separate_address"

# Side vocabulary — central, so no module invents ad-hoc magic strings.
SIDE_LEFT: Final = "left"
SIDE_RIGHT: Final = "right"
SIDE_BOTH: Final = "both"

# Suggested motor names for action selectors. Admission uses controller declarations.
TIMED_MOVE_MOTOR_OPTIONS: Final = (
    "pillow",
    "axis_1",
    "axis_2",
    "axis_3",
    "lumbar_tilt",
    "lumbar_pillow",
    "head_feet",
    "neck",
    "tv_lift",
    "back",
    "right_back",
    "legs",
    "head",
    "feet",
    "both",
    "tilt",
    "foot_tilt",
    "pillow",
    "lumbar",
    "bed_height",
    "lift",
    "stand",
    "rotate",
    "lumbar_upper",
    "lumbar_lower",
    "elevate",
    "stair",
    "m1x12_part_1",
    "m1x12_part_2",
    "m1x12_part_4",
    "m1x12_part_8",
    "m1x12_part_16",
    "elevate_actuator_1",
    "elevate_actuator_2",
    "elevate_both",
    "motor_1",
    "motor_2",
    "motor_3",
    "motor_4",
    "motor_5",
    "motor_6",
    "motor_7",
    "motors_1_2",
    "motors_2_3",
    "motors_3_4",
    "motors_3_4_tilt",
    "selected_motor",
)

# The two physical sides, in stable order (left first, right second).
PAIR_SIDES: Final = (SIDE_LEFT, SIDE_RIGHT)

# How the two sides' BLE links are driven. A pair starts ``auto`` (concurrent:
# each receiver keeps its own connection policy) and falls back to
# ``sequential`` (one link at a time) when the adapter cannot hold both. The
# stored key is obsolete: nothing ever set it, and schema 5.6 drops it.
PAIR_CONNECTION_MODE_AUTO: Final = "auto"
PAIR_CONNECTION_MODE_CONCURRENT: Final = "concurrent"
PAIR_CONNECTION_MODE_SEQUENTIAL: Final = "sequential"
DEFAULT_PAIR_CONNECTION_MODE: Final = PAIR_CONNECTION_MODE_AUTO

# Default angle limits (from Linak beds)
DEFAULT_BACK_MAX_ANGLE: Final = 68.0
DEFAULT_LEGS_MAX_ANGLE: Final = 45.0
REVERIE_BACK_MAX_ANGLE: Final = 60.0

# Special value for auto adapter selection
ADAPTER_AUTO: Final = "auto"

# Malouf/Lucid retail models are sold with several unrelated BLE protocols and
# actuator arrangements. Keep the physical layout separate from protocol
# detection so a retail name such as "L600" never implies command framing.
MALOUF_LAYOUT_AUTO: Final = "auto"
MALOUF_LAYOUT_TWO_MOTOR: Final = "two_motor"
MALOUF_LAYOUT_HEAD_TILT: Final = "head_tilt"
MALOUF_LAYOUT_LUMBAR: Final = "lumbar"
MALOUF_LAYOUT_FOUR_MOTOR: Final = "four_motor"
MALOUF_LAYOUT_HILO: Final = "hilo"
MALOUF_LAYOUTS: Final = {
    MALOUF_LAYOUT_AUTO: AUTOMATIC_LABEL,
    MALOUF_LAYOUT_TWO_MOTOR: "Back and legs (2 motor, including Lucid L600)",
    MALOUF_LAYOUT_HEAD_TILT: "Back, legs, and head tilt",
    MALOUF_LAYOUT_LUMBAR: "Back, legs, and lumbar",
    MALOUF_LAYOUT_FOUR_MOTOR: "Back, legs, head tilt, and lumbar",
    MALOUF_LAYOUT_HILO: "Hi-Lo (back, legs, two lift columns, and bed height)",
}
MALOUF_MEMORY_SLOTS_AUTO: Final = 0
MALOUF_MEMORY_SLOT_OPTIONS: Final = {
    MALOUF_MEMORY_SLOTS_AUTO: AUTOMATIC_LABEL,
    1: "1 memory position",
    2: "2 memory positions",
}

# Bed types - Protocol-based naming (new)
# These are the canonical names organized by protocol characteristics
BED_TYPE_OKIN_HANDLE: Final = "okin_handle"  # Okin 6-byte via BLE handle
BED_TYPE_OKIN_UUID: Final = "okin_uuid"  # Okin 6-byte via UUID (requires pairing)
BED_TYPE_OKIN_7BYTE: Final = "okin_7byte"  # 7-byte via Okin service UUID
BED_TYPE_OKIN_NORDIC: Final = "okin_nordic"  # 7-byte via Nordic UART
BED_TYPE_DORSAL: Final = "dorsal"
DORSAL_ROOMI_S655_PLUS: Final = "roomi_s655_plus"
DORSAL_ROUTES: Final = {
    "cprn": "CPRN",
    "corn": "CORN",
    "restored": "Saved Dorsal project",
    "roomi": "Roomi controls",
    DORSAL_ROOMI_S655_PLUS: "ROOMI bed (S655 Plus)",
}
BED_TYPE_BERUN: Final = "berun"
BED_TYPE_ICTRL_B1: Final = "ictrl_b1"
BED_TYPE_ICTRL_K1: Final = "ictrl_k1"
BED_TYPE_ICTRL_X1: Final = "ictrl_x1"
BED_TYPE_NERUM: Final = "nerum"
BED_TYPE_RELAX_MOTION: Final = "relax_motion"
BED_TYPE_SMARTBED: Final = "smartbed"  # The SmartBed app's receivers (Okin CB24 family and others)
BED_TYPE_EASYCTRL: Final = "easyctrl"
BED_TYPE_EASY_REST: Final = "easy_rest"
BED_TYPE_HOMELINK: Final = "homelink"
BED_TYPE_EMONS: Final = "emons"
BED_TYPE_SOFASIS_HOME: Final = "sofasis_home"  # Sofasis Home and Sofasis Home Bluetooth
BED_TYPE_AUPING: Final = "auping"  # Auping Connect with the Smart Base remote
BED_TYPE_MOBE_MOTIONBED: Final = "mobe_motionbed"
BED_TYPE_MOK_PLANET: Final = "mok_planet"  # 莫克星球, SDC100 anti-snoring bed
CONF_EMONS_CONFIRMED_ADDRESS: Final = "emons_confirmed_address"
BED_TYPE_CHEERS_SMART_BED: Final = "cheers_smart_bed"
BED_TYPE_CHEERS_SMART_BUTLER: Final = "cheers_smart_butler"
BED_TYPE_CHEERS_Z_SERIES: Final = "cheers_z_series"
BED_TYPE_NOWSLEEP: Final = "nowsleep"
BED_TYPE_WHALE_SLEEP: Final = "whale_sleep"
BED_TYPE_SS_SLEEP: Final = "ss_sleep"
BED_TYPE_INNOVA_SLEEP: Final = "innova_sleep"  # INNOVA Sleep System (com.innova.bedding.bt)
BED_TYPE_M_MOTION: Final = "m_motion"  # M-Motion Bed (com.hdm.bedding.mmotion)
BED_TYPE_CHEERSSLEEP: Final = "cheerssleep"
BED_TYPE_RMT_RELAX: Final = "rmt_relax"
BED_TYPE_CHEERS_RELAX: Final = "cheers_relax"
BED_TYPE_GERBRSI: Final = "gerbrsi"
BED_TYPE_ENWO: Final = "enwo"
BED_TYPE_SMART_SLEEP: Final = "smart_sleep"
BED_TYPE_AXIS: Final = "axis"
BED_TYPE_ERGOMOTION_SYNC: Final = "ergomotion_sync"
BED_TYPE_SECRET_MOTIONBED: Final = "secret_motionbed"
BED_TYPE_SEALY_SMART_LIFE: Final = "sealy_smart_life"
BED_TYPE_SLEEP_ASSIST_PRO: Final = "sleep_assist_pro"
BED_TYPE_SLEEP_ASSISTANT: Final = "sleep_assistant"
BED_TYPE_WELLNESS_RETREAT: Final = "wellness_retreat"
BED_TYPE_SMART_LIFE_BASE: Final = "smart_life_base"
BED_TYPE_ONLYSNORE: Final = "onlysnore"
BED_TYPE_AEROFLEX: Final = "aeroflex"
CONF_AEROFLEX_CONFIRMED_ADDRESS: Final = "aeroflex_confirmed_address"
BED_TYPE_SMARTLIFE: Final = "smartlife"
BED_TYPE_KING_CARE: Final = "king_care"
BED_TYPE_GHOSTBED_TOPPER: Final = "ghostbed_topper"
BED_TYPE_MASSAGE_MATTRESS: Final = "massage_mattress"
BED_TYPE_SLEEPYQ: Final = "sleepyq"
BED_TYPE_FANGCHUIBO: Final = "fangchuibo"
BED_TYPE_AUTO_PILOT_2: Final = "auto_pilot_2"
CONF_AUTO_PILOT_LAYOUT: Final = "auto_pilot_layout"
BED_TYPE_AIRELOOM_ADAPT: Final = "aireloom_adapt"
BED_TYPE_IBEDFLEX: Final = "ibedflex"
BED_TYPE_AIRWAVY: Final = "airwavy"
BED_TYPE_CNZXA: Final = "cnzxa"
BED_TYPE_INTEX: Final = "intex"
BED_TYPE_SMART_AIR_BED: Final = "smart_air_bed"
BED_TYPE_SMART_MATTRESS_PRO: Final = "smart_mattress_pro"
BED_TYPE_SMART_ZONE_BED: Final = "smart_zone_bed"
BED_TYPE_SAATVA_SOLAIRE: Final = "saatva_solaire"
PV20_BED_TYPES: Final = (BED_TYPE_SMART_ZONE_BED, BED_TYPE_SAATVA_SOLAIRE)
BED_TYPE_TSI_RFP: Final = "tsi_rfp"
CONF_TSI_RFP_RECEIVER: Final = "tsi_rfp_receiver"
CONF_TSI_RFP_LAYOUT: Final = "tsi_rfp_layout"
CONF_TSI_RFP_CHANNEL: Final = "tsi_rfp_channel"
BED_TYPE_MORPHEUS: Final = "morpheus"
CONF_MORPHEUS_RECEIVER: Final = "morpheus_receiver"
BED_TYPE_ZINUS: Final = "zinus"
CONF_ZINUS_RECEIVER: Final = "zinus_receiver"
BED_TYPE_BEYOND_SLEEP: Final = "beyond_sleep"
BED_TYPE_VIBRA_SONIC: Final = "vibra_sonic"
BED_TYPE_VIBRASONIC: Final = "vibrasonic"
BED_TYPE_BTVIBRO: Final = "btvibro"
BEYOND_SLEEP_BED_TYPES: Final = frozenset({BED_TYPE_BEYOND_SLEEP, BED_TYPE_VIBRA_SONIC})
SONIC_RECEIVER_TYPES: Final = BEYOND_SLEEP_BED_TYPES | {BED_TYPE_VIBRASONIC}
CONF_BEYOND_SLEEP_RECEIVER: Final = "beyond_sleep_receiver"
BED_TYPE_JALON_BED: Final = "jalon_bed"
BED_TYPE_ORTHO_FALCON: Final = "ortho_falcon"
BED_TYPE_ORTHO_FALCON_102: Final = "ortho_falcon_102"
BED_TYPE_ORTHO_TITAN: Final = "ortho_titan"
BED_TYPE_ORTHO_TITAN_10: Final = "ortho_titan_10"
ORTHO_APP_BED_TYPES: Final = (
    BED_TYPE_ORTHO_FALCON, BED_TYPE_ORTHO_FALCON_102, BED_TYPE_ORTHO_TITAN, BED_TYPE_ORTHO_TITAN_10,
)
BED_TYPE_SYMPHONY_SLEEP: Final = "symphony_sleep"
BED_TYPE_SYMPHONY: Final = "symphony"
BED_TYPE_MYISENSE: Final = "myisense"
BED_TYPE_MYISENSE_PUMP: Final = "myisense_pump"
BED_TYPE_AHB_MYBED: Final = "ahb_mybed"
BED_TYPE_AHB_MYBED_PUMP: Final = "ahb_mybed_pump"
BED_TYPE_ORTHO_WELL: Final = "ortho_well"
BED_TYPE_ORTHOWELL_SMART: Final = "orthowell_smart"
BED_TYPE_NEUMA: Final = "neuma"
BED_TYPE_EMMA_MOTION: Final = "emma_motion"
BED_TYPE_SMATIC: Final = "smatic"
BED_TYPE_TERALIFE: Final = "teralife"
BED_TYPE_TEC_MOON: Final = "tec_moon"
BED_TYPE_ORMATEK: Final = "ormatek"
CONF_SYMPHONY_SIDE: Final = "symphony_side"
BED_TYPE_BF: Final = "bf"
BED_TYPE_CHERISH: Final = "cherish"
BED_TYPE_OKIN_ORE: Final = "okin_ore"  # OREBedBleProtocol (A5 5A format, 00001000 service)
BED_TYPE_OKIN_CST: Final = "okin_cst"  # OKIN CSTProtocol (14-byte dual-field commands)
BED_TYPE_OKIN_RF_ECO_BT: Final = "okin_rf_eco_bt"  # Single-actuator staircase
BED_TYPE_FURNIMOVE: Final = "furnimove"
BED_TYPE_OKIN_REMOTE_BTS: Final = "okin_remote_bts"
CONF_OKIN_REMOTE_BTS_RECEIVER: Final = "okin_remote_bts_receiver"
CONF_COMFORT_ENHANCEMENT3_REMOTE_CODE: Final = "comfort_enhancement3_remote_code"
CONF_ORMATEK_SMARTBED_REMOTE_CODE: Final = "ormatek_smartbed_remote_code"
BED_TYPE_ORMATEK_SMARTBED: Final = "ormatek_smartbed"
CONF_FURNIMOVE_REMOTE: Final = "furnimove_remote"
# Set once the user confirms an RF ECO BT bed is a single-actuator staircase.
CONF_STAIRCASE_LAYOUT_CONFIRMED: Final = "rf_eco_staircase_confirmed"
BED_TYPE_LEGGETT_LP_LEGACY: Final = "leggett_lp_legacy"
BED_TYPE_LEGGETT_GEN2: Final = "leggett_gen2"  # Leggett Gen2 ASCII protocol
BED_TYPE_LP_COMFORT: Final = "lp_comfort"
BED_TYPE_LEGGETT_OKIN: Final = "leggett_okin"  # Leggett Okin binary protocol
BED_TYPE_LEGGETT_WILINKE: Final = "leggett_wilinke"  # Leggett WiLinke 5-byte

# Bed types - Legacy naming (backwards compatibility)
# These map to the protocol-based types above
BED_TYPE_AR_CONNECT: Final = "ar_connect"
BED_TYPE_LINAK: Final = "linak"
BED_TYPE_AMBIENT: Final = "ambient"
BED_TYPE_VINDO: Final = "vindo"
BED_TYPE_PROGRESSIVE_SLEEP: Final = "progressive_sleep"
BED_TYPE_DREAMOTION_SMART: Final = "dreamotion_smart"
BED_TYPE_AVANTI_MOTION: Final = "avanti_motion"
BED_TYPE_NEOMOTION: Final = "neomotion"
BED_TYPE_VITAPUR_RISEPRO: Final = "vitapur_risepro"
BED_TYPE_SMART_BED_LEA: Final = "smart_bed_lea"
BED_TYPE_DREAM_MOTION: Final = "dream_motion"
BED_TYPE_DREAM_RELAX: Final = "dream_relax"
BED_TYPE_DREAM_COMFORT: Final = "dream_comfort"
# Apps on one verified Jiecang receiver: their module in beds/jiecang, which is
# also the prefix of their receiver errors.
JIECANG_MOTION_APPS: Final = {
    BED_TYPE_AVANTI_MOTION: "avanti",
    BED_TYPE_NEOMOTION: "neomotion",
    BED_TYPE_VITAPUR_RISEPRO: "vitapur",
    BED_TYPE_SMART_BED_LEA: "lea",
    BED_TYPE_DREAM_MOTION: "dream_motion",
    BED_TYPE_DREAM_RELAX: "dream_relax",
    BED_TYPE_DREAM_COMFORT: "dream_comfort",
}
BED_TYPE_DUROFLEX_WAVE: Final = "duroflex_wave"
BED_TYPE_ALYA: Final = "alya"
ALYA_LAYOUTS: Final = {
    "bluetooth_2": "Alya BLUETOOTH, 2 motors",
    "bluetooth_3": "Alya BLUETOOTH, 3 motors",
    "bluetooth_4": "Alya BLUETOOTH, 4 motors",
    "cb_2": "Alya CB, 2 motors",
    "cb_3": "Alya CB, 3 motors",
    "cb_4": "Alya CB, 4 motors",
    "cb1221_2": "Alya CB1221, 2 motors",
    "cb24_2": "Alya CB24, 2 motors",
    "cb24_4": "Alya CB24, 4 motors",
    "cb24_5": "Alya CB24, 5 motors",
    "dacheng_2": "Alya DACHENG, 2 motors",
    "dacheng_5": "Alya DACHENG, 5 motors",
}

BED_TYPE_ESHINE_OKIN: Final = "eshine_okin"  # com.okin.eshine explicit product selection
ESHINE_OKIN_PROFILES: Final = {
    "eshine_e2000": "E2000",
    "eshine_e30003100": "E3000 / E3100",
    "eshine_e3101g": "E3101G",
    "eshine_e5000": "E5000",
}

BED_TYPE_ESHINE: Final = "eshine"  # Explicit Eshine E6000 app profile
BED_TYPE_PURELY_SLEEP: Final = "purely_sleep"
BED_TYPE_AVOCADO_2: Final = "avocado_2"
BED_TYPE_AVOCADO_PLUS: Final = "avocado_plus"
BED_TYPE_ATLAS_LIFT: Final = "atlas_lift"
BED_TYPE_TOPCARE: Final = "topcare"
BED_TYPE_COMFORT_BED: Final = "comfort_bed"
BED_TYPE_SMART_BASE: Final = "smart_base"
BED_TYPE_BEDTECH_BED_CONTROL: Final = "bedtech_bed_control"
BED_TYPE_RICHMAT_EASY_REST: Final = "richmat_easy_rest"
BED_TYPE_RICHMAT: Final = "richmat"
BED_TYPE_RONCO_MOTION: Final = "ronco_motion"
BED_TYPE_SOLACE: Final = "solace"
BED_TYPE_MOTOSLEEP: Final = "motosleep"

BED_TYPE_REVERIE: Final = "reverie"
BED_TYPE_REVERIE_REMOTE: Final = "reverie_remote"
BED_TYPE_SERTA_MOTION_SIGNATURE: Final = "serta_motion_signature"
BED_TYPE_SKYE_NIGHTSTAND: Final = "skye_nightstand"
BED_TYPE_PURPLE_POWERBASE: Final = "purple_powerbase"  # Purple's iPhone app, both Reverie modules
BED_TYPE_MATTRESS1ST: Final = "mattress1st"
CONF_MATTRESS1ST_CONFIRMED_ADDRESS: Final = "mattress1st_confirmed_address"
BED_TYPE_LEGGETT_PLATT: Final = "leggett_platt"  # Finds Gen2 or MlRM when it connects
BED_TYPE_KEESON: Final = "keeson"
BED_TYPE_JIECANG: Final = "jiecang"
BED_TYPE_JIECANG_APP: Final = "jiecang_app"
BED_TYPE_BEYOSA: Final = "beyosa"
BED_TYPE_OCTO: Final = "octo"
BED_TYPE_COSYWORLD: Final = "cosyworld"
BED_TYPE_SWISS_SENSE: Final = "swiss_sense"
BED_TYPE_OCTO_INTELLIGENT_HOME: Final = "octo_intelligent_home"
BED_TYPE_PMT: Final = "pmt"
BED_TYPE_MALOUF_NEW_OKIN: Final = "malouf_new_okin"
BED_TYPE_MALOUF_LEGACY_OKIN: Final = "malouf_legacy_okin"
BED_TYPE_MALOUF_APP: Final = "malouf_app"
BED_TYPE_CARESSE_LIMOSS: Final = "caresse_limoss"
BED_TYPE_STAWETT_REMOTE: Final = "stawett_remote"
BED_TYPE_FSM_RELAX: Final = "fsm_relax"
CONF_FSM_RELAX_MEMORY_NAMES: Final = "fsm_relax_memory_names"
BED_TYPE_SERENITY: Final = "serenity"  # Explicit Jordan's Serenity app profile
BED_TYPE_RIZE_REMEDY_II: Final = "rize_remedy_ii"  # Explicit Rize Remedy II app
BED_TYPE_RESTFUL: Final = "restful"  # Explicit Jordan's Restful app profile
BED_TYPE_JOBS: Final = "jobs"
JOBS_VARIANTS: Final = {"mode1": "Model X / Model Y", "mode2": "Model Z"}
BED_TYPE_TRANQUIL: Final = "tranquil"  # Explicit Jordan's Tranquil app profile
# Glideaway model is selected manually; no advertisement-derived model rule.
BED_TYPE_GALAXY: Final = "galaxy"
BED_TYPE_SLEEPMOR: Final = "sleepmor"
BED_TYPE_LONGLIFE: Final = "longlife"
BED_TYPE_NISCO_BASE: Final = "nisco_base"
BED_TYPE_POSITION_BEDS: Final = "position_beds"
BED_TYPE_VELOCITY_SLEEP: Final = "velocity_sleep"
BED_TYPE_PERDORMIRE: Final = "perdormire"
# Brands of one Richmat remote app: profiles/richmat_remote_apps.py.
RICHMAT_REMOTE_APPS: Final = (
    BED_TYPE_SLEEPMOR, BED_TYPE_LONGLIFE, BED_TYPE_NISCO_BASE, BED_TYPE_POSITION_BEDS,
    BED_TYPE_VELOCITY_SLEEP, BED_TYPE_PERDORMIRE,
)
BED_TYPE_GOODVIBE: Final = "goodvibe"
BED_TYPE_MLILY: Final = "mlily"
BED_TYPE_MAJESTICHOME: Final = "majestichome"
BED_TYPE_GMMOTORS_302: Final = "gmmotors_302"
BED_TYPE_OKIMIKI: Final = "okimiki"
BED_TYPE_FLEXX_LINK: Final = "flexx_link"
BED_TYPE_FLEXX_MOTION: Final = "flexx_motion"
BED_TYPE_AWMOTION: Final = "awmotion"
BED_TYPE_DREAMSENSE: Final = "dreamsense"
BED_TYPE_LIKIMIO: Final = "likimio"
BED_TYPE_NORDIC_ERGO: Final = "nordic_ergo"
BED_TYPE_XPBASE: Final = "xpbase"
BED_TYPE_MUUEGM: Final = "muuegm"
BED_TYPE_SAATVA: Final = "saatva"
BED_TYPE_BOBPOWERBASE: Final = "bobpowerbase"
BED_TYPE_MLILY_REMOTE: Final = "mlily_remote"
BED_TYPE_MOTIONFLEX: Final = "motionflex"
BED_TYPE_MLILY0: Final = "mlily0"
BED_TYPE_MLILY_CLASSIC: Final = "mlily_classic"
BED_TYPE_RICHMAT_CLASSIC_APPS: Final = "richmat_classic_apps"
# Opt-in to the classic apps' third-service fallback when no fixed service exists.
CONF_RICHMAT_CLASSIC_THIRD_SERVICE: Final = "richmat_classic_third_service"
# A Base Remote layout with Left and Right tabs on a bed that moves as one base.
CONF_BASEREMOTE_SINGLE_BASE: Final = "baseremote_single_base"
BED_TYPE_BEDGEAR: Final = "bedgear"
BED_TYPE_L2MOTION: Final = "l2motion"
BED_TYPE_ERGOBED: Final = "ergobed"
BED_TYPE_ADJUSTABLE_LIFT_BED: Final = "adjustable_lift_bed"
CONF_ADJUSTABLE_LIFT_BED_RECEIVER: Final = "adjustable_lift_bed_receiver"
BED_TYPE_MOODBASE: Final = "moodbase"
BED_TYPE_VIVASLEEP: Final = "vivasleep"
BED_TYPE_HOLLYWOOD_DREAMS: Final = "hollywood_dreams"
BED_TYPE_MOTOMOTION: Final = "motomotion"
BED_TYPE_HJBED: Final = "hjbed"
BED_TYPE_JEROME_ADJUSTABLE_BASE: Final = "jerome_adjustable_base"
BED_TYPE_MYSIDE: Final = "myside"
BED_TYPE_RICHMAT_APP: Final = "richmat_app"
BED_TYPE_RICHMAT_APP_SLEEP: Final = "richmat_app_sleep"
HJBED_SCAN_KEYWORDS: Final = ("QRRM", "COOL", "MPE_", "209A", "ZRA1")
BED_TYPE_JALON: Final = "jalon"
JALON_LAYOUTS: Final = {"0": "Head and foot", "10": "Head, foot and neck",
                         "11": "Head, foot and lumbar", "2": "Head, foot, neck and lumbar"}

BED_TYPE_GLIDEAWAY_MOTION: Final = "glideaway_motion"
GLIDEAWAY_MOTION_MODELS: Final = {
    "motion_400": "MOTION 400 (GM-A4Z)",
    "motion_450": "MOTION 450 (GM-A450Z)",
    "motion_500": "MOTION 500 (GM-A5Z)",
    "motion_600": "MOTION 600 (GM-A6Z)",
}
# Customatic Z-Series also requires a manual app-page choice.
BED_TYPE_ZSERIES: Final = "customatic_zseries"
ZSERIES_VARIANT_Z230: Final = "z230"
ZSERIES_VARIANT_Z280: Final = "z280"
ZSERIES_VARIANTS: Final = {
    ZSERIES_VARIANT_Z230: "Z-230 page (combined head and foot, M1)",
    ZSERIES_VARIANT_Z280: "Z-280 page (M1/M2, separate massage zones)",
}
# Bed types whose variant is a user choice with no automatic default.
BED_TYPE_ASKONA: Final = "askona"
BED_TYPE_ENSO: Final = "enso"
BED_TYPE_TITAN_ENSO: Final = "titan_enso"
CONF_TITAN_ENSO_CONFIRMED_ADDRESS: Final = "titan_enso_confirmed_address"
BED_TYPE_ENSO2: Final = "enso2"
CONF_ENSO2_PROPERTY_FALLBACK: Final = "enso2_property_fallback"
BED_TYPE_SEALY_POSTUREMATIC: Final = "sealy_posturematic"
BED_TYPE_YAMADA: Final = "yamada"
BED_TYPE_BETTERLIVING2: Final = "betterliving2"
BED_TYPE_RESTONIC: Final = "restonic"
BED_TYPE_KONFURT: Final = "konfurt"
BED_TYPE_JD_JINGZAO: Final = "jd_jingzao"
CONF_JD_JINGZAO_RECEIVER: Final = "jd_jingzao_receiver"
BED_TYPE_ERGOGUEST: Final = "ergoguest"
BED_TYPE_ERGOSPORTIVE: Final = "ergosportive"
BED_TYPE_SOFTIDE: Final = "softide"
BED_TYPE_SOFTIDE_335: Final = "softide_335"
BED_TYPE_LUXURY_REMOTE: Final = "luxury_20_remote"
BED_TYPE_SOFTIDE_BLE_H: Final = "softide_ble_h"
BED_TYPE_SOFTIDE_BLE_M: Final = "softide_ble_m"
SOFTIDE_EEBB_BED_TYPES: Final = (BED_TYPE_LUXURY_REMOTE, BED_TYPE_SOFTIDE_BLE_H, BED_TYPE_SOFTIDE_BLE_M)
CONF_SOFTIDE_BED_SIDE: Final = "softide_bed_side"
BED_TYPE_KINGKOIL: Final = "kingkoil"
BED_TYPE_DUNLOPILLO: Final = "dunlopillo"
BED_TYPE_DUNLOPILLO_OFFLINE: Final = "dunlopillo_offline"
BED_TYPE_JUNASLEEP: Final = "junasleep"
BED_TYPE_MOVITA: Final = "movita"
BED_TYPE_SOFLIER: Final = "soflier"
BED_TYPE_GARDAFLEX: Final = "gardaflex"
BED_TYPE_HUGEL: Final = "hugel"
BED_TYPE_OKIN_COWAY: Final = "okin_coway"
CONF_OKIN_COWAY_CONFIRMED_ADDRESS: Final = "okin_coway_confirmed_address"
BED_TYPE_LUFFABENZPRO3: Final = "luffabenzpro3"
BED_TYPE_TEMPUR_CHINA: Final = "tempur_china"
BED_TYPE_SMARTREST: Final = "smartrest"
BED_TYPE_SHERWOOD: Final = "sherwood"
CONF_SOFLIER_RECEIVER_CONFIRMED: Final = "soflier_receiver_confirmed"
CONF_GARDAFLEX_CONFIRMED_ADDRESS: Final = "gardaflex_confirmed_address"
CONF_HUGEL_CONFIRMED_ADDRESS: Final = "hugel_confirmed_address"
CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS: Final = "luffabenzpro3_confirmed_address"
CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS: Final = "tempur_china_confirmed_address"
CONF_SMARTREST_CONFIRMED_ADDRESS: Final = "smartrest_confirmed_address"
CONF_SHERWOOD_CONFIRMED_ADDRESS: Final = "sherwood_confirmed_address"
BED_TYPE_DYNASTY_BASE_A: Final = "dynasty_base_a"
BED_TYPE_SOMOS: Final = "somos"
BED_TYPE_COMFORTBASE: Final = "comfortbase"
BED_TYPE_COMFORTBASE_ORE: Final = "comfortbase_ore"
CONF_COMFORTBASE_ORE_RECEIVER: Final = "comfortbase_ore_receiver"
BED_TYPE_LEVA: Final = "leva"
BED_TYPE_HASTENS: Final = "hastens"
BED_TYPE_DAUPHIN: Final = "dauphin"
BED_TYPE_DEWERT_SMART_REMOTE: Final = "dewert_smart_remote"
BED_TYPE_HILDING_ANDERS: Final = "hilding_anders"
CONF_HILDING_ANDERS_RECEIVER_ADDRESS: Final = "hilding_anders_receiver_address"
BED_TYPE_SWISSFLEX: Final = "swissflex"
BED_TYPE_RUMMEL_REMOTE: Final = "rummel_remote"
BED_TYPE_BICOFLEX: Final = "bicoflex"
BED_TYPE_RUF_BETTEN_MOTOR: Final = "ruf_betten_motor"
OKIN_GATEWAY_APP_TYPES: Final = (
    BED_TYPE_SWISSFLEX, BED_TYPE_RUMMEL_REMOTE, BED_TYPE_BICOFLEX, BED_TYPE_RUF_BETTEN_MOTOR,
)
CONF_OKIN_GATEWAY_RECEIVER: Final = "okin_gateway_receiver"
CONF_M_FIRM_900_RECEIVER: Final = "m_firm_900_receiver"
CONF_RIZE_AVIADA_RECEIVER: Final = "rize_aviada_receiver"
CONF_RIZE_CONTEMPO_III_RECEIVER: Final = "rize_contempo_iii_receiver"
CONF_RIZE_CLARITY_II_RECEIVER: Final = "rize_clarity_ii_receiver"
CONF_JEROME_C3_RECEIVER: Final = "jerome_c3_receiver"
CONF_POWER_BOB_ULTRA_RECEIVER: Final = "power_bob_ultra_receiver"
CONF_IFIT_TRANSFORMER_RECEIVER: Final = "ifit_transformer_receiver"
CONF_HASTENS_RECEIVER_ADDRESS: Final = "hastens_receiver_address"
BED_TYPE_LANGJUE: Final = "langjue"
BED_TYPE_LACE_SMART_BED: Final = "lace_smart_bed"
BED_TYPE_MEDELI: Final = "medeli"
BED_TYPE_LEISI: Final = "leisi"  # 蕾丝智慧睡眠V8, Restonic China
BED_TYPE_LINX: Final = "linx"
BED_TYPE_TALY: Final = "taly"
BED_TYPE_BEVMARKS: Final = "bevmarks"
BED_TYPE_DIAMOND_MATTRESS: Final = "diamond_mattress"
BED_TYPE_BEDFLEX: Final = "bedflex"
BED_TYPE_GHOSTBED: Final = "ghostbed"
BED_TYPE_SMARTOFFICE: Final = "smartoffice"
BED_TYPE_FLEXISPOT: Final = "flexispot"
BED_TYPE_COMFORT_ENHANCEMENTS: Final = "comfort_enhancements"
COMFORT_ENHANCEMENTS_VARIANTS: Final = {
    "mc2": "MC2: AC-1/BC3, Massage Plus / Comfort Position",
    "mc3": "MC3: Comfort Position (no massage or light)",
    "mc4": "MC4: Lumbar Support / Massage Plus",
    "mc5": "MC5: Hi Lo Lift / Massage Plus",
}
BED_TYPE_GMCONTROL: Final = "gmcontrol"
BED_TYPE_SLEEPTIME: Final = "sleeptime"
BED_TYPE_SLEEPTONE: Final = "sleeptone"
BED_TYPE_MINAMOTO: Final = "minamoto"
MINAMOTO_VARIANTS: Final = {"p1": "Name starts with OKIN", "p2": "Name starts with SmartBed"}
BED_TYPE_BANVILLE: Final = "banville"
BED_TYPE_CALMA: Final = "calma"
BED_TYPE_FLEXSTEEL_PULSE: Final = "flexsteel_pulse"
BED_TYPE_DANDY_HOME: Final = "dandy_home"
CONF_DANDY_HOME_CONFIRMED_ADDRESS: Final = "dandy_home_confirmed_address"
BED_TYPE_MPE_V2: Final = "mpe_v2"
BED_TYPE_HARLEQUIN: Final = "harlequin"
BED_TYPE_AI_MATTRESS: Final = "ai_mattress"
BED_TYPE_SENSAI: Final = "sensai"
BED_TYPE_STAREEP: Final = "stareep"
CONF_STAREEP_APP_PROFILE: Final = "stareep_app_profile"
STAREEP_APP_PROFILE_106: Final = "v106"
CONF_STAREEP_RECEIVER: Final = "stareep_receiver"
BED_TYPE_VISPRING: Final = "vispring"
BED_TYPE_QMS_TRIMIX: Final = "qms_trimix"
CONF_QMS_TRIMIX_RECEIVER: Final = "qms_trimix_receiver"
BED_TYPE_FROLI_REMOTE: Final = "froli_remote"
BED_TYPE_ROEWA_LEGACY: Final = "roewa_legacy"
OKIN_LEGACY_REMOTE_BED_TYPES: Final = (BED_TYPE_FROLI_REMOTE, BED_TYPE_ROEWA_LEGACY)
CONF_FROLI_REMOTE_RECEIVER: Final = "froli_remote_receiver"
CONF_ROEWA_LEGACY_RECEIVER: Final = "roewa_legacy_receiver"
BED_TYPE_RICHMAT_THOMAS: Final = "richmat_thomas"  # com.richmat.thomas
BED_TYPE_POSH_LAVISH: Final = "posh_lavish"  # com.richmat.posh_lavish
BED_TYPE_LOWRIDER: Final = "lowrider"
BED_TYPE_KINGTRONIC: Final = "kingtronic"  # iFLEX Remote (com.reidea.kingtronic)
BED_TYPE_POWER_BOB_PLUS: Final = "power_bob_plus"
BED_TYPE_SLEEP_SMARTER: Final = "sleep_smarter"  # Ormatek (com.reidea.ormatek)
BED_TYPE_LENART_WALL_BED: Final = "lenart_wall_bed"
# The apps that send LowRider's key frame on service FF02.
LOWRIDER_CODEC_BED_TYPES: Final = (BED_TYPE_LOWRIDER, BED_TYPE_KINGTRONIC, BED_TYPE_POWER_BOB_PLUS)
BED_TYPE_LUNA: Final = "yuanfang_luna"
BED_TYPE_HEKA: Final = "heka"
BED_TYPE_ZLEEP: Final = "zleep"
BED_TYPE_SLEEPONE: Final = "sleepone"
# The apps for one maker's products, over one codec. SE SLEEP shares SLEEPONE AI's type.
ZLEEP_BED_TYPES: Final = (BED_TYPE_ZLEEP, BED_TYPE_SLEEPONE)
BED_TYPE_MINDCLOUD: Final = "mindcloud"
BED_TYPE_CISLEEP: Final = "cisleep"
BED_TYPE_YUNZHIMIAN: Final = "yunzhimian"
BED_TYPE_LDFY: Final = "ldfy"
YZM_BED_TYPES: Final = (BED_TYPE_MINDCLOUD, BED_TYPE_CISLEEP, BED_TYPE_YUNZHIMIAN, BED_TYPE_LDFY)
BED_TYPE_FITBED: Final = "fitbed"
BED_TYPE_GLAMOUR_SMART_BED: Final = "glamour_smart_bed"
BED_TYPE_MLS_SLEEP: Final = "mls_sleep"
BED_TYPE_RUIMENGSI_SLEEP: Final = "ruimengsi_sleep"
GLAMOUR_BED_TYPES: Final = (
    BED_TYPE_GLAMOUR_SMART_BED, BED_TYPE_MLS_SLEEP, BED_TYPE_RUIMENGSI_SLEEP
)
# The app's account marks mattresses with adjustment speed and sleep records.
CONF_FITBED_EXTRAS: Final = "fitbed_extras"
BED_TYPE_AIR_PEDIC: Final = "air_pedic"
BED_TYPE_KINGSDOWN: Final = "kingsdown"
BED_TYPE_MIANCHONG_SLEEP: Final = "mianchong_sleep"
BED_TYPE_STAGEHANDS: Final = "stagehands"  # Stagehands (Ceily / Wally) P1 + P2 HMAC
BED_TYPE_BEST_MATTRESS_POWER: Final = "best_mattress_power"
VARIANT_REQUIRED_BED_TYPES: Final = frozenset(
    {
        BED_TYPE_ERGOMOTION_SYNC,
        BED_TYPE_FLEXSTEEL_PULSE,
        BED_TYPE_SMARTOFFICE,
        BED_TYPE_GMCONTROL,
        BED_TYPE_MYISENSE,
        BED_TYPE_ZINUS,
        BED_TYPE_RMT_RELAX,
        BED_TYPE_CHEERS_RELAX,
        BED_TYPE_GERBRSI,
        BED_TYPE_ENWO,
        BED_TYPE_GMMOTORS_302,
        BED_TYPE_LUNA,
        BED_TYPE_HEKA,
        *ZLEEP_BED_TYPES,
        BED_TYPE_FITBED,
        BED_TYPE_ORTHOWELL_SMART,
        *GLAMOUR_BED_TYPES,
        BED_TYPE_RICHMAT_THOMAS,
        BED_TYPE_BEST_MATTRESS_POWER,
        BED_TYPE_POSH_LAVISH,
        "intellibed",
        BED_TYPE_QMS_TRIMIX,
        BED_TYPE_HASTENS,
        BED_TYPE_DAUPHIN,
        BED_TYPE_DEWERT_SMART_REMOTE,
        *OKIN_GATEWAY_APP_TYPES,
        BED_TYPE_OKIN_REMOTE_BTS,
        *OKIN_LEGACY_REMOTE_BED_TYPES,
        BED_TYPE_EMONS,
        BED_TYPE_MPE_V2,
        BED_TYPE_DUROFLEX_WAVE,
        *JIECANG_MOTION_APPS,
        BED_TYPE_MINAMOTO,
        BED_TYPE_BANVILLE,
        BED_TYPE_HARLEQUIN,
        BED_TYPE_SOFTIDE_335,
        BED_TYPE_STAGEHANDS,
        BED_TYPE_STAREEP,
        BED_TYPE_AIR_PEDIC,
        BED_TYPE_KINGSDOWN,
        BED_TYPE_MIANCHONG_SLEEP,
        BED_TYPE_KONFURT, BED_TYPE_RONCO_MOTION, BED_TYPE_AMBIENT, BED_TYPE_RESTONIC, BED_TYPE_KINGKOIL, BED_TYPE_FLEXX_LINK, BED_TYPE_FLEXX_MOTION, BED_TYPE_AWMOTION, BED_TYPE_DREAMSENSE, BED_TYPE_MUUEGM, BED_TYPE_LIKIMIO, BED_TYPE_NORDIC_ERGO, BED_TYPE_XPBASE, BED_TYPE_SAATVA, BED_TYPE_MAJESTICHOME, BED_TYPE_LEVA, BED_TYPE_LINX, BED_TYPE_JUNASLEEP, BED_TYPE_SOMOS, BED_TYPE_BOBPOWERBASE, "sleep_evolution", "wsilver_legacy", "zero_g", "mlily_legacy", "rmcontrol_legacy", BED_TYPE_SYMPHONY_SLEEP, "comfort_enhancement3", BED_TYPE_ORMATEK_SMARTBED, BED_TYPE_YAMADA, BED_TYPE_MYSIDE, BED_TYPE_RICHMAT_APP, BED_TYPE_RICHMAT_APP_SLEEP, BED_TYPE_ENSO2, "luuna", "personal_comfort", "instant_comfort", "richmat_sleep_receiver", BED_TYPE_MLILY, BED_TYPE_MLILY0, BED_TYPE_MLILY_CLASSIC, BED_TYPE_MLILY_REMOTE, BED_TYPE_GALAXY, *RICHMAT_REMOTE_APPS, BED_TYPE_OKIMIKI, BED_TYPE_GOODVIBE, BED_TYPE_HJBED, BED_TYPE_ALYA, BED_TYPE_ESHINE_OKIN, BED_TYPE_ZSERIES, BED_TYPE_GLIDEAWAY_MOTION, BED_TYPE_COMFORT_ENHANCEMENTS, BED_TYPE_COMFORTBASE, "casper_base", BED_TYPE_RICHMAT_CLASSIC_APPS}
).union({"sven", "roewa", BED_TYPE_DYNASTY_BASE_A, BED_TYPE_MOVITA, "ai_bed", BED_TYPE_PURELY_SLEEP, BED_TYPE_AVOCADO_2, BED_TYPE_MOTIONFLEX, BED_TYPE_ASKONA, BED_TYPE_BETTERLIVING2, BED_TYPE_JEROME_ADJUSTABLE_BASE, BED_TYPE_SLEEPTIME, BED_TYPE_SLEEPTONE, "mattresspoint"})
# Aging in Place / Dawn House has one fixed profile; these filter observations.
BED_TYPE_AGINGPLACE: Final = "agingplace"
CONF_AGINGPLACE_BED_MODE: Final = "agingplace_bed_mode"
CONF_AGINGPLACE_BED_SIDE: Final = "agingplace_bed_side"
CONF_AGINGPLACE_SELECTED_SIDE: Final = "agingplace_selected_side"
BED_TYPE_ERGO_WELLNESS: Final = "ergo_wellness"
CONF_ERGO_WELLNESS_BED_ID: Final = "ergo_wellness_bed_id"
CONF_ERGO_WELLNESS_TIMED_MODES: Final = "ergo_wellness_timed_modes"
CONF_ERGO_WELLNESS_DUAL_READINGS: Final = "ergo_wellness_dual_readings"
# Explicit OKIN Bedding app profiles sharing the Serenity controller core.
OKIN_BEDDING_APP_BED_TYPES: Final = frozenset(
    {BED_TYPE_SERENITY, BED_TYPE_TRANQUIL, BED_TYPE_RESTFUL, BED_TYPE_ZSERIES, BED_TYPE_RIZE_REMEDY_II, BED_TYPE_JOBS}
)
# A Z-Series button press holds pulse_count x 100 ms, within the 60 s hold limit.
ZSERIES_PULSE_COUNT_RANGE: Final = (1, 600)
BED_TYPE_MEISEMOBELL: Final = "meisemobell"
BED_TYPE_SIMMONS: Final = "simmons"  # Explicit SIMMONS app profile (com.okin.simmons)
BED_TYPE_SIMMONS_BLUE: Final = "simmons_blue"
BED_TYPE_SIMMONS_PLUS: Final = "simmons_plus"  # SIMMONS+ (com.keeson.ximengsi)
SIMMONS_PLUS_VARIANT_HK: Final = "simmons_hk"  # SIMMONS HK (com.keeson.ximengsi_hk)
BED_TYPE_LACLOUD_PHARAOH: Final = "lacloud_pharaoh"  # com.bodyfriend.pharaohbed
# Explicit Adjustable bed (Lumbar) app profile (com.okin.bedding.adjustablelumbar)
BED_TYPE_ADJUSTAMATTRESS: Final = "adjustamattress"
BED_TYPE_ADJUSTABLE_BED: Final = "adjustable_bed"
BED_TYPE_ADJUSTABLE_LUMBAR: Final = "adjustable_lumbar"
# Resident Adjustable Base 1.0.0, com.okin.resident.release, fixed 36_33_01a table.
BED_TYPE_RESIDENT: Final = "resident"
BED_TYPE_ULTRAMATIC_SMART_BED: Final = "ultramatic_smart_bed"
BED_TYPE_SUPERIOR_SLEEP: Final = "superior_sleep"
BED_TYPE_M_FIRM_900: Final = "m_firm_900"
BED_TYPE_RIZE_AVIADA: Final = "rize_aviada"
BED_TYPE_RIZE_CONTEMPO_III: Final = "rize_contempo_iii"
BED_TYPE_RIZE_CLARITY_II: Final = "rize_clarity_ii"
BED_TYPE_JEROME_C3: Final = "jerome_c3"
BED_TYPE_POWER_BOB_ULTRA: Final = "power_bob_ultra"
BED_TYPE_IFIT_TRANSFORMER: Final = "ifit_transformer"
IFLEX_RECEIVER_KEYS: Final = {
    BED_TYPE_M_FIRM_900: CONF_M_FIRM_900_RECEIVER,
    BED_TYPE_RIZE_CONTEMPO_III: CONF_RIZE_CONTEMPO_III_RECEIVER,
    BED_TYPE_RIZE_CLARITY_II: CONF_RIZE_CLARITY_II_RECEIVER,
    BED_TYPE_JEROME_C3: CONF_JEROME_C3_RECEIVER,
    BED_TYPE_POWER_BOB_ULTRA: CONF_POWER_BOB_ULTRA_RECEIVER,
    BED_TYPE_IFIT_TRANSFORMER: CONF_IFIT_TRANSFORMER_RECEIVER,
}
# Check identity before connecting and require a new client after proxy cache clearing.
STRICT_IFLEX_RECEIVER_TYPES: Final = frozenset(
    {
        BED_TYPE_M_FIRM_900, BED_TYPE_RIZE_CLARITY_II, BED_TYPE_JEROME_C3, BED_TYPE_POWER_BOB_ULTRA,
        BED_TYPE_IFIT_TRANSFORMER,
    }
)
BED_TYPE_RIZE_HOME: Final = "rize_home"
BED_TYPE_FLEX_REMOTE: Final = "flex_remote"
BED_TYPE_AIRELOOM_REMOTE: Final = "aireloom_remote"
OKIN_KEY_REMOTE_BED_TYPES: Final = (BED_TYPE_FLEX_REMOTE, BED_TYPE_AIRELOOM_REMOTE)
BED_TYPE_ATIVITA: Final = "ativita"
BED_TYPE_SONO_QUALITY: Final = "sono_quality"
BED_TYPE_KENKO_LIGHT: Final = "kenko_light"
BED_TYPE_NIPPON_BRASIL: Final = "nippon_brasil"
BED_TYPE_PROBEL_CONTROLE: Final = "probel_controle"
BED_TYPE_KENKO_PATTO_RELAX: Final = "kenko_patto_relax"
BED_TYPE_FISIOSONNO: Final = "fisiosonno"
BED_TYPE_BELL_ARTE: Final = "bell_arte"
BED_TYPE_TAKEDA_COLCHOES: Final = "takeda_colchoes"
BED_TYPE_RELAXMAG_INFINITY: Final = "relaxmag_infinity"
BED_TYPE_VIDA_MAIS: Final = "vida_mais"
BED_TYPE_HAIFLEX: Final = "haiflex"
BED_TYPE_SLEEP_AZ: Final = "sleep_az"
BED_TYPE_DAMIE: Final = "damie"
BED_TYPE_TRINOMIO: Final = "trinomio"
BED_TYPE_PLENOSONO: Final = "plenosono"
BED_TYPE_SEVEN_CONNECT: Final = "seven_connect"
BED_TYPE_BARONI: Final = "baroni"
BED_TYPE_ATIVITA_LITE: Final = "ativita_lite"
ATIVITA_BED_TYPES: Final = (
    BED_TYPE_ATIVITA,
    BED_TYPE_SONO_QUALITY,
    BED_TYPE_KENKO_LIGHT,
    BED_TYPE_NIPPON_BRASIL,
    BED_TYPE_PROBEL_CONTROLE,
    BED_TYPE_KENKO_PATTO_RELAX,
    BED_TYPE_FISIOSONNO,
    BED_TYPE_BELL_ARTE,
    BED_TYPE_TAKEDA_COLCHOES,
    BED_TYPE_RELAXMAG_INFINITY,
    BED_TYPE_VIDA_MAIS,
    BED_TYPE_HAIFLEX,
    BED_TYPE_SLEEP_AZ,
    BED_TYPE_DAMIE,
    BED_TYPE_TRINOMIO,
    BED_TYPE_PLENOSONO,
    BED_TYPE_SEVEN_CONNECT,
    BED_TYPE_BARONI,
    BED_TYPE_ATIVITA_LITE,
)
BED_TYPE_OKIN_MOTIONBED: Final = "okin_motionbed"
BED_TYPE_OKIMATTMOTION: Final = "okimattmotion"
BED_TYPE_COMFORT_ENHANCEMENT3: Final = "comfort_enhancement3"
BED_TYPE_AMADA: Final = "amada"
BED_TYPE_N32_MOTION_BED: Final = "n32_motion_bed"
BED_TYPE_SHUDA: Final = "shuda"
BED_TYPE_SHUS: Final = "shus"
# Explicit Richmat MH app profiles: one shared library, five catalogs.
BED_TYPE_PERSONAL_COMFORT: Final = "personal_comfort"
BED_TYPE_INSTANT_COMFORT: Final = "instant_comfort"
BED_TYPE_LUUNA: Final = "luuna"
BED_TYPE_MLINE: Final = "mline"
BED_TYPE_MEISE_MOTION: Final = "meise_motion"
BED_TYPE_SINCA_COMFORT: Final = "sinca_comfort"
CONF_MLINE_CHILD_MODE: Final = "mline_child_mode"
BED_TYPE_SLEEP_EVOLUTION: Final = "sleep_evolution"
BED_TYPE_WSILVER_LEGACY: Final = "wsilver_legacy"
BED_TYPE_ZERO_G: Final = "zero_g"
BED_TYPE_MLILY_LEGACY: Final = "mlily_legacy"
BED_TYPE_RMCONTROL_LEGACY: Final = "rmcontrol_legacy"
# Apps that send one ASCII character per press and pick the remote from the
# first two characters of the Bluetooth name.
RICHMAT_LEGACY_BED_TYPES: Final = (
    BED_TYPE_SLEEP_EVOLUTION,
    BED_TYPE_WSILVER_LEGACY,
    BED_TYPE_ZERO_G,
    BED_TYPE_MLILY_LEGACY,
    BED_TYPE_RMCONTROL_LEGACY,
)
BED_TYPE_THRIVESLEEP: Final = "thrivesleep"
BED_TYPE_SUPER_COLCHONES: Final = "super_colchones"
BED_TYPE_SONICSLEEP: Final = "sonicsleep"
BED_TYPE_ERGOBQ: Final = "ergobq"
ERGOBQ_VARIANT_1_9: Final = "v1_9"
BED_TYPE_LUNIOSMART: Final = "luniosmart"
BED_TYPE_SILKSNOW: Final = "silksnow"
BED_TYPE_HUSH_BASE: Final = "hush_base"
BED_TYPE_HUSH_SLEEP_MM: Final = "hush_sleep_mm"
BED_TYPE_HUSH_SLEEP_SXB: Final = "hush_sleep_sxb"
BED_TYPE_CASPER_BASE: Final = "casper_base"
BED_TYPE_GMMOTOR: Final = "gmmotor"
BED_TYPE_GMMOTOR_SLEEP_MM: Final = "gmmotor_sleep_mm"
BED_TYPE_GMMOTOR_SLEEP_SXB: Final = "gmmotor_sleep_sxb"
BED_TYPE_CASPER_SLEEP_MM: Final = "casper_sleep_mm"
BED_TYPE_CASPER_SLEEP_SXB: Final = "casper_sleep_sxb"
BED_TYPE_RICHMAT_REVIVE: Final = "richmat_revive"  # com.richmat.revive3
BED_TYPE_RICHMAT_BEST_MATTRESS: Final = "richmat_best_mattress"  # com.richmat.best_mattress
BED_TYPE_RICHMAT_BLVD_HOME: Final = "richmat_blvd_home"  # com.richmat.blvd_home
BED_TYPE_RICHMAT_HARMONY: Final = "richmat_harmony"  # com.richmat.harmony
BED_TYPE_RICHMAT_IDEALBED: Final = "richmat_idealbed"  # com.richmat.idealbed
# The RUF and Richmat app profiles, each with its catalog in ``beds/ruf_richmat/data``.
BED_TYPE_RUF_BETTEN: Final = "ruf_betten"
BED_TYPE_WSILVER_PRODUCTS: Final = "wsilver_products"
RUF_RICHMAT_APPS: Final[dict[str, str]] = {
    BED_TYPE_RUF_BETTEN: "ruf",
    BED_TYPE_WSILVER_PRODUCTS: "wsilver2",
    "richmat_americanstar": "americanstar",
    "bailey_bed_control": "bailey2",
    "richmat_tx": "tx",
}
BED_TYPE_RICHMAT_NISCO: Final = "richmat_nisco"
BED_TYPE_RICHMAT_MLILY_SUPREME: Final = "richmat_mlily_supreme"
BED_TYPE_DOCTOR_SLEEP: Final = "doctor_sleep"
BED_TYPE_RMBED: Final = "rmbed"  # com.richmat.rmbed
BED_TYPE_RM_SMART_BED: Final = "rm_smart_bed"  # com.richmat.smartbed
BED_TYPE_FAFACASA: Final = "fafacasa"  # com.richmat.fafacasa
BED_TYPE_BEDTECH_CLASSIC: Final = "bedtech_classic"
RICHMAT_MH_APP_CATALOGS: Final[dict[str, str]] = {
    BED_TYPE_RICHMAT_NISCO: "nisco",
    BED_TYPE_RICHMAT_MLILY_SUPREME: "mlily_supreme",
    BED_TYPE_BEDTECH_CLASSIC: "bedtech_classic",
    BED_TYPE_DOCTOR_SLEEP: "doctor_sleep",
    BED_TYPE_RMBED: "rmbed",
    BED_TYPE_RM_SMART_BED: "rm_smart_bed",
    BED_TYPE_FAFACASA: "fafacasa",
}
RICHMAT_MH_APPS: Final[dict[str, str]] = {
    BED_TYPE_RICHMAT_REVIVE: "revive",
    BED_TYPE_RICHMAT_BEST_MATTRESS: "best_mattress",
    BED_TYPE_RICHMAT_BLVD_HOME: "blvd_home",
    BED_TYPE_RICHMAT_HARMONY: "harmony",
    BED_TYPE_POSH_LAVISH: "posh_lavish",
    BED_TYPE_RICHMAT_IDEALBED: "idealbed",
    BED_TYPE_RICHMAT_THOMAS: "thomas",
    **RUF_RICHMAT_APPS,
    **RICHMAT_MH_APP_CATALOGS,
}
RICHMAT_MH_BED_TYPES: Final = frozenset(RICHMAT_MH_APPS)
BED_TYPE_CUSTOMATIC_CLARITY: Final = "customatic_clarity"
BED_TYPE_CUSTOMATIC_DEMO: Final = "customatic_demo"
BED_TYPE_CUSTOMATIC_JEROMES: Final = "customatic_jeromes"
BED_TYPE_CUSTOMATIC_REMEDY: Final = "customatic_remedy"
BED_TYPE_REVERIE_NIGHTSTAND: Final = "reverie_nightstand"  # Reverie Protocol 110
BED_TYPE_REVERIE_PAIRLINK: Final = "reverie_pairlink"  # Reverie R510L/Harmoniq mesh
BED_TYPE_LATTOFLEX: Final = "lattoflex"
CONF_LATTOFLEX_RECEIVER: Final = "lattoflex_receiver"
BED_TYPE_LIMOSS: Final = "limoss"  # Limoss / Stawett TEA-encrypted protocol
BED_TYPE_LIMOSS_REMOTE: Final = "limoss_remote"  # Explicit Limoss Remote app
CONF_LIMOSS_REMOTE_THEME: Final = "limoss_remote_theme"
CONF_LIMOSS_REMOTE_STATE: Final = "limoss_remote_state"
# Every setting the Limoss Remote profile reads, including shared ones.
LIMOSS_REMOTE_CONFIG_KEYS: Final = frozenset(
    {
        CONF_PRODUCT_TYPE,
        CONF_HAS_LIGHT,
        CONF_HAS_MASSAGE,
        CONF_LIMOSS_REMOTE_THEME,
        *CONF_REVERSE_MOTORS,
    }
)
BED_TYPE_BEDTECH: Final = "bedtech"  # BedTech app, including BT9000
BED_TYPE_JENSEN: Final = "jensen"  # Jensen JMC400/LinON Entry (6-byte commands)
BED_TYPE_SLEEP_NUMBER: Final = "sleep_number"  # Sleep Number Climate 360 / Fuzion bamkey BLE
BED_TYPE_SLEEP_NUMBER_MCR: Final = "sleep_number_mcr"  # Sleep Number BAM/MCR BLE
BED_TYPE_AMINACH: Final = "aminach"
BED_TYPE_AMINACH_BASIC: Final = "aminach_basic"
BED_TYPE_AMINACH_CONTROL: Final = "aminach_control"
BED_TYPE_AEROFLEX_BED: Final = "aeroflex_bed"
CONF_AEROFLEX_RECEIVER: Final = "aeroflex_receiver"
CONF_AEROFLEX_TRANSPORT: Final = "aeroflex_transport"
BED_TYPE_MOTECK_BED_CONTROL: Final = "moteck_bed_control"  # iPhone app, remotes T1 to T5
BED_TYPE_MOTECK_TBA5: Final = "moteck_tba5"
BED_TYPE_MOTECK_TBA3: Final = "moteck_tba3"
BED_TYPE_UMEC_TBA3: Final = "umec_tba3"
MOTECK_TBA3_BED_TYPES: Final = (BED_TYPE_MOTECK_TBA3, BED_TYPE_UMEC_TBA3)
MOTECK_ADAPTER_BED_TYPES: Final = (BED_TYPE_MOTECK_TBA5, *MOTECK_TBA3_BED_TYPES)
BED_TYPE_IFIT: Final = "ifit"
BED_TYPE_OKIN_CB35: Final = "okin_cb35"  # DewertOkin CB35 Star (Sealy Posturematic, NUS 7-byte)
BED_TYPE_OKIN_64BIT: Final = "okin_64bit"  # OKIN 64-bit protocol (10-byte commands)
BED_TYPE_SLEEPYS_BOX15: Final = (
    "sleepys_box15"  # Sleepy's Elite BOX15 protocol (9-byte with checksum)
)
BED_TYPE_SLEEPYS_BOX24: Final = "sleepys_box24"  # Sleepy's Elite BOX24 protocol (7-byte)
BED_TYPE_SLEEPYS_BOX25: Final = "sleepys_box25"  # Sleepy's Elite BOX25 Star (NUS multi-subsystem)
BED_TYPE_SLEEPYS_ELITE_APP: Final = "sleepys_elite_app"
BED_TYPE_SLEEPSTAR: Final = "sleepstar"  # SleepSpa S9000AI / SLEEPSTAR transparent StarCode
BED_TYPE_SLEEP_SPA: Final = "sleep_spa"
BED_TYPE_STAR_ELEVATE: Final = "star_elevate"  # ELEVATE two-actuator StarCode accessory
STAR_ELEVATE_VARIANT_M1X12: Final = "adjustable_comfort_m1x12"
BED_TYPE_SVANE: Final = "svane"  # Svane LinonPI multi-service protocol
BED_TYPE_VIBRADORM: Final = "vibradorm"  # Vibradorm VMAT protocol
BED_TYPE_STARCODE_M5X5: Final = "starcode_m5x5"
BED_TYPE_STARCODE_M1X12: Final = "starcode_m1x12"
# AdjustableM5X5 groups: a main plus independently addressed lifts. ELEVATE
# accessories join through their own bed type.
STARCODE_GROUP_BED_TYPES: Final = frozenset(
    {BED_TYPE_STARCODE_M1X12, BED_TYPE_STARCODE_M5X5, BED_TYPE_STAR_ELEVATE}
)
BED_TYPE_VIBRADORM_APP: Final = "vibradorm_app"
BED_TYPE_VMATBASIC: Final = "vmatbasic"
BED_TYPE_STARCODE_ABM5_4: Final = "starcode_abm5_4"
BED_TYPE_DOUBLESLEEP: Final = "doublesleep"
DOUBLESLEEP_VARIANTS: Final = {"auto": AUTOMATIC_LABEL, "p1": "SleepDriver (P1)", "p2": "XiaoBao (P2)", "p3": "XiaoBao Only sensor (P3)"}
DOUBLESLEEP_CONFIG_KEYS: Final = frozenset({CONF_PRODUCT_TYPE, CONF_PROTOCOL_VARIANT})
BED_TYPE_SLEEPTRACKER: Final = "sleeptracker"
CONF_SLEEPTRACKER_FOUNDATION: Final = "sleeptracker_foundation"
CONF_SLEEPTRACKER_UNIT: Final = "sleeptracker_unit_number"
CONF_SLEEPTRACKER_SNAPSHOT_SIDE: Final = "sleeptracker_snapshot_side"
CONF_SLEEPTRACKER_RESTRICTED: Final = "sleeptracker_restricted"
CONF_SLEEPTRACKER_PROCESSOR_TYPE: Final = "sleeptracker_processor_type"
SLEEPTRACKER_CONFIG_KEYS: Final = frozenset(
    {
        CONF_PRODUCT_TYPE,
        # No longer asked, but still owned so a profile change drops it.
        CONF_SLEEPTRACKER_FOUNDATION,
        CONF_SLEEPTRACKER_UNIT,
        CONF_SLEEPTRACKER_SNAPSHOT_SIDE,
        CONF_SLEEPTRACKER_RESTRICTED,
        CONF_SLEEPTRACKER_PROCESSOR_TYPE,
    }
)
SLEEPTRACKER_SERVICE_UUID: Final = "f6380280-6d90-442c-8feb-3aec76948f06"
BED_TYPE_MOTION_BED: Final = "motion_bed"
BED_TYPE_ELECTROBED: Final = "electrobed"
BED_TYPE_RONDURE: Final = "rondure"  # 1500 Tilt Base / Rondure Hump (8/9-byte FurniBus protocol)
BED_TYPE_REMACRO: Final = (
    "remacro"  # Remacro SynData protocol (Slumberland, The Brick and Jerome's apps)
)
BED_TYPE_COOLBASE: Final = "coolbase"  # Cool Base (Keeson BaseI5 with fan control)
BED_TYPE_SCOTT_LIVING: Final = "scott_living"  # Scott Living 9-byte protocol
BED_TYPE_SUTA_KING_KOIL: Final = "suta_king_koil"
BED_TYPE_TRUEMOTION: Final = "truemotion"
BED_TYPE_AI_BED: Final = "ai_bed"
BED_TYPE_SUTA: Final = "suta"  # SUTA Smart Home AT protocol (ASCII + CRLF)
SUTA_VARIANT_32337: Final = "smart_home_3_23_37"
BED_TYPE_SUTA_INTRETECH: Final = "suta_intretech"  # SUTA (Intretech) 0xAF/0xBF + legacy 5-byte
BED_TYPE_SVEN: Final = "sven"
BED_TYPE_ROEWA: Final = "roewa"
BED_TYPE_AVEK: Final = "avek"
BED_TYPE_BRYTE: Final = "bryte"
BED_TYPE_BRYTE_SLEEP: Final = "bryte_sleep"
BED_TYPE_ACTIVE_SLEEP: Final = "active_sleep"
BED_TYPE_PARAMOUNT: Final = "paramount"
BED_TYPE_TIMOTION_AHF: Final = "timotion_ahf"  # TiMOTION AHF 11-byte bitmask protocol
BED_TYPE_RIZE: Final = "rize"
BED_TYPE_ISLEEP: Final = "isleep"
BED_TYPE_KOMFYD: Final = "komfyd"
BED_TYPE_KOMFYD_SEATING: Final = "komfyd_seating"
BED_TYPE_COMFYDS: Final = "comfyds"
BED_TYPE_SMART_COMFORT_SYNARGY: Final = "smart_comfort_synargy"
BED_TYPE_SMART_COMFORT_SYNERGY: Final = "smart_comfort_synergy"
BED_TYPE_KAIDI: Final = "kaidi"  # Kaidi custom mesh-over-GATT protocol (Rize/Floyd/ISleep)
BED_TYPE_LOGICDATA_APP: Final = "logicdata_app"
BED_TYPE_ADAPTIQ: Final = "adaptiq"
# Sleep Smart Air Mattress pump: a separate BLE device on the shared ffe0 service.
BED_TYPE_LOGICDATA_AIR_PUMP: Final = "logicdata_air_pump"
BED_TYPE_SILVERMOTION: Final = "silvermotion"
BED_TYPE_LOGICDATA: Final = "logicdata"  # Logicdata SimplicityFrame (XXTEA+CRC16+SLIP)
BED_TYPE_BEDSENSE: Final = "bedsense"
BEDSENSE_VARIANTS: Final = {
    "auto": AUTOMATIC_LABEL,
    "bedsense_1": "BEDSENSE-850 (TYPE 1)",
    "bedsense_2": "BEDSENSE-890 (TYPE 2)",
    "bedsense_3": "Default BedSense layout (TYPE 3, WAIST / HIP labels)",
    "bedsense_4": "BEDSENSE-1150 (TYPE 4)",
    "bedsense_5": "BEDSENSE-1050 (TYPE 5)",
    "bedsense_6": "BEDSENSE-250 (TYPE 6)",
    "bedsense_7": "BEDSENSE-150 (TYPE 7)",
    "bedsense_8": "BEDSENSE-350 (TYPE 8)",
    "bedsense_9": "Resten Hi-Low (TYPE 9)",
}
# BedJet PowerLayer adjustable frame. Shares BedJet's advertised service with the
# BedJet climate blower, which this integration does not control; only the frame
# exposes the 1001 GATT service.
BED_TYPE_BEDJET_POWERLAYER: Final = "bedjet_powerlayer"
BED_TYPE_DIAGNOSTIC: Final = "diagnostic"

# Bed types whose entry chooses light controls (CONF_HAS_LIGHT), with the default.
HAS_LIGHT_DEFAULTS: Final[dict[str, bool]] = {
    BED_TYPE_LOGICDATA_APP: True,
    BED_TYPE_JIECANG_APP: True,
    BED_TYPE_CARESSE_LIMOSS: False,
    BED_TYPE_STAWETT_REMOTE: False,
    BED_TYPE_FSM_RELAX: False,
    BED_TYPE_LIMOSS_REMOTE: False,
}

# All supported bed types (includes both protocol-based and legacy names)
BED_TYPE_TEMPUR_CURVE: Final = 'tempur_curve'
BED_TYPE_QPLUS_APP: Final = 'qplus_app'
BED_TYPE_SERTA_MP_REMOTE: Final = 'serta_mp_remote'
BED_TYPE_OMAZZ_ADJUSTO_III: Final = 'omazz_adjusto_iii'
BED_TYPE_ERGOMOTION_APP: Final = 'ergomotion_app'
BED_TYPE_ERGOMOTION_4: Final = "ergomotion_4"
BED_TYPE_ROW_CONTROL: Final = 'row_control'
BED_TYPE_ERGO_SLIM: Final = 'ergo_slim'
BED_TYPE_TEMPUR_AU: Final = 'tempur_au'
BED_TYPE_LOTUS_SLIMFLEX: Final = "lotus_slimflex"
BED_TYPE_EMMAS_REMOTE: Final = "emmas_remote"
BED_TYPE_MEMBERS_MARK: Final = "members_mark"
KEESON_LAYOUT_APP_BED_TYPES: Final = frozenset({BED_TYPE_TEMPUR_CURVE, BED_TYPE_QPLUS_APP, BED_TYPE_SERTA_MP_REMOTE, BED_TYPE_OMAZZ_ADJUSTO_III, BED_TYPE_ERGOMOTION_APP, BED_TYPE_ROW_CONTROL, BED_TYPE_ERGO_SLIM, BED_TYPE_TEMPUR_AU, BED_TYPE_LOTUS_SLIMFLEX, BED_TYPE_EMMAS_REMOTE, BED_TYPE_MEMBERS_MARK})

BED_TYPE_MATTRESSPOINT: Final = "mattresspoint"
BED_TYPE_INTELLIBED: Final = "intellibed"

BED_TYPE_POWERSBEDDING: Final = "powersbedding"
BED_TYPE_HESTIA_MOTION: Final = "hestia_motion"

SUPPORTED_BED_TYPES: Final = [
    BED_TYPE_AR_CONNECT,
    BED_TYPE_EASYCTRL,
    BED_TYPE_KONFURT,
    BED_TYPE_MATTRESSPOINT,
    BED_TYPE_INTELLIBED,
    BED_TYPE_AMINACH,
    BED_TYPE_AMINACH_BASIC,
    BED_TYPE_AMINACH_CONTROL,
    BED_TYPE_AEROFLEX_BED,
    *MOTECK_ADAPTER_BED_TYPES,
    BED_TYPE_IFIT,
    BED_TYPE_POWERSBEDDING,
    BED_TYPE_HESTIA_MOTION,
    BED_TYPE_PURELY_SLEEP,
    BED_TYPE_RESTONIC,
    BED_TYPE_DORSAL,
    BED_TYPE_BERUN,
    BED_TYPE_ICTRL_B1,
    BED_TYPE_ICTRL_K1,
    BED_TYPE_ICTRL_X1,
    BED_TYPE_NERUM,
    BED_TYPE_RELAX_MOTION,
    BED_TYPE_CHEERS_SMART_BUTLER,
    BED_TYPE_SMARTBED,
    BED_TYPE_HOMELINK,
    BED_TYPE_CHEERS_SMART_BED,
    BED_TYPE_CHEERS_Z_SERIES,
    BED_TYPE_NOWSLEEP,
    BED_TYPE_WHALE_SLEEP,
    BED_TYPE_SS_SLEEP,
    BED_TYPE_INNOVA_SLEEP,
    BED_TYPE_M_MOTION,
    BED_TYPE_CHEERSSLEEP,
    BED_TYPE_RMT_RELAX,
    BED_TYPE_CHEERS_RELAX,
    BED_TYPE_GERBRSI,
    BED_TYPE_ENWO,
    BED_TYPE_AGINGPLACE,
    BED_TYPE_ERGO_WELLNESS,
    BED_TYPE_SMART_SLEEP,
    BED_TYPE_SECRET_MOTIONBED,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_SEALY_SMART_LIFE,
    BED_TYPE_VISPRING,
    BED_TYPE_SLEEP_ASSISTANT,
    BED_TYPE_WELLNESS_RETREAT,
    BED_TYPE_SMART_LIFE_BASE,
    BED_TYPE_AXIS,
    BED_TYPE_ERGOMOTION_SYNC,
    BED_TYPE_SLEEP_ASSIST_PRO,
    BED_TYPE_ONLYSNORE,
    BED_TYPE_AEROFLEX,
    BED_TYPE_SMARTLIFE,
    BED_TYPE_KING_CARE,
    BED_TYPE_GHOSTBED_TOPPER,
    BED_TYPE_MASSAGE_MATTRESS,
    BED_TYPE_SLEEPYQ,
    BED_TYPE_FANGCHUIBO,
    BED_TYPE_AIRELOOM_ADAPT,
    BED_TYPE_IBEDFLEX,
    BED_TYPE_AIRWAVY,
    BED_TYPE_AUTO_PILOT_2,
    BED_TYPE_CNZXA,
    BED_TYPE_INTEX,
    BED_TYPE_SMART_AIR_BED,
    BED_TYPE_SMART_MATTRESS_PRO,
    *PV20_BED_TYPES,
    BED_TYPE_TSI_RFP,
    BED_TYPE_MORPHEUS,
    BED_TYPE_ZINUS,
    BED_TYPE_BEYOND_SLEEP,
    BED_TYPE_VIBRA_SONIC,
    BED_TYPE_VIBRASONIC,
    BED_TYPE_BTVIBRO,
    BED_TYPE_ASKONA,
    BED_TYPE_ENSO,
    BED_TYPE_TITAN_ENSO,
    BED_TYPE_ENSO2,
    BED_TYPE_SEALY_POSTUREMATIC,
    BED_TYPE_YAMADA,
    BED_TYPE_BETTERLIVING2,
    BED_TYPE_BEDGEAR,
    BED_TYPE_L2MOTION,
    BED_TYPE_ERGOBED,
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    BED_TYPE_MOODBASE,
    BED_TYPE_SVEN,
    BED_TYPE_VIVASLEEP,
    BED_TYPE_HOLLYWOOD_DREAMS,
    BED_TYPE_ROEWA,
    BED_TYPE_AVEK,
    BED_TYPE_BRYTE,
    BED_TYPE_BRYTE_SLEEP,
    BED_TYPE_ACTIVE_SLEEP,
    BED_TYPE_PARAMOUNT,
    BED_TYPE_RICHMAT_CLASSIC_APPS,
    BED_TYPE_ERGOMOTION_4,
    BED_TYPE_GMCONTROL,
    BED_TYPE_GMMOTORS_302,
    BED_TYPE_GMMOTOR, BED_TYPE_GMMOTOR_SLEEP_MM, BED_TYPE_GMMOTOR_SLEEP_SXB,
    *sorted(KEESON_LAYOUT_APP_BED_TYPES),
    BED_TYPE_GALAXY,
    *RICHMAT_REMOTE_APPS,
    BED_TYPE_GOODVIBE,
    BED_TYPE_MLILY,
    BED_TYPE_MAJESTICHOME,
    BED_TYPE_OKIMIKI,
    BED_TYPE_FLEXX_LINK, BED_TYPE_FLEXX_MOTION, BED_TYPE_AWMOTION, BED_TYPE_DREAMSENSE, BED_TYPE_NORDIC_ERGO, BED_TYPE_XPBASE,
    BED_TYPE_LIKIMIO,
    BED_TYPE_MUUEGM,
    BED_TYPE_SAATVA,
    BED_TYPE_BOBPOWERBASE,
    BED_TYPE_MLILY_REMOTE,
    BED_TYPE_MLILY0,
    BED_TYPE_MLILY_CLASSIC,
    BED_TYPE_MOTOMOTION,
    BED_TYPE_HJBED,
    BED_TYPE_JALON,
    BED_TYPE_JEROME_ADJUSTABLE_BASE,
    BED_TYPE_MYSIDE,
    BED_TYPE_RICHMAT_APP,
    BED_TYPE_RICHMAT_APP_SLEEP,
    BED_TYPE_GLIDEAWAY_MOTION,
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_BEDSENSE,
    BED_TYPE_BF,
    BED_TYPE_JALON_BED,
    *ORTHO_APP_BED_TYPES,
    BED_TYPE_LEVA,
    BED_TYPE_HASTENS,
    BED_TYPE_DAUPHIN,
    BED_TYPE_DEWERT_SMART_REMOTE,
    BED_TYPE_HILDING_ANDERS,
    *OKIN_GATEWAY_APP_TYPES,
    BED_TYPE_LANGJUE,
    BED_TYPE_LACE_SMART_BED,
    BED_TYPE_MEDELI,
    BED_TYPE_LEISI,
    BED_TYPE_LINX,
    BED_TYPE_TALY,
    BED_TYPE_BEVMARKS,
    BED_TYPE_DIAMOND_MATTRESS,
    BED_TYPE_BEDFLEX,
    BED_TYPE_GHOSTBED,
    BED_TYPE_SMARTOFFICE,
    BED_TYPE_FLEXISPOT,
    BED_TYPE_SYMPHONY_SLEEP,
    BED_TYPE_SYMPHONY,
    BED_TYPE_MYISENSE,
    BED_TYPE_MYISENSE_PUMP,
    BED_TYPE_AHB_MYBED,
    BED_TYPE_AHB_MYBED_PUMP,
    BED_TYPE_ORTHO_WELL,
    BED_TYPE_ORTHOWELL_SMART,
    BED_TYPE_NEUMA,
    BED_TYPE_EMMA_MOTION,
    BED_TYPE_SMATIC,
    BED_TYPE_TERALIFE,
    BED_TYPE_TEC_MOON,
    BED_TYPE_ORMATEK,
    BED_TYPE_CHERISH,
    "casper_remote",
    "hush_remote",
    BED_TYPE_CASPER_BASE, BED_TYPE_CASPER_SLEEP_MM, BED_TYPE_CASPER_SLEEP_SXB,
    BED_TYPE_LUUNA,
    BED_TYPE_PERSONAL_COMFORT,
    BED_TYPE_AIR_PEDIC,
    BED_TYPE_KINGSDOWN,
    BED_TYPE_MIANCHONG_SLEEP,
    BED_TYPE_INSTANT_COMFORT,
    BED_TYPE_MLINE,
    BED_TYPE_MEISE_MOTION,
    BED_TYPE_SINCA_COMFORT,
    BED_TYPE_SLEEP_EVOLUTION,
    BED_TYPE_WSILVER_LEGACY,
    BED_TYPE_ZERO_G,
    BED_TYPE_MLILY_LEGACY,
    BED_TYPE_RMCONTROL_LEGACY,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_AVOCADO_PLUS,
    BED_TYPE_ATLAS_LIFT,
    BED_TYPE_TOPCARE,
    BED_TYPE_COMFORT_BED,
    BED_TYPE_SMART_BASE,
    BED_TYPE_BEDTECH_BED_CONTROL,
    BED_TYPE_RICHMAT_EASY_REST,
    BED_TYPE_THRIVESLEEP,
    BED_TYPE_SUPER_COLCHONES,
    BED_TYPE_SONICSLEEP,
    BED_TYPE_ERGOBQ,
    *LOWRIDER_CODEC_BED_TYPES,
    BED_TYPE_SLEEP_SMARTER,
    BED_TYPE_LENART_WALL_BED,
    BED_TYPE_LUNIOSMART,
    BED_TYPE_SILKSNOW, BED_TYPE_HUSH_BASE, BED_TYPE_HUSH_SLEEP_MM, BED_TYPE_HUSH_SLEEP_SXB,
    # Protocol-based types (new naming)
    BED_TYPE_FURNIMOVE,
    BED_TYPE_OKIN_HANDLE,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_OKIN_7BYTE,
    BED_TYPE_OKIN_NORDIC,
    BED_TYPE_OKIN_ORE,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_LEGGETT_LP_LEGACY,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LP_COMFORT,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LEGGETT_WILINKE,
    # Brand-specific types
    BED_TYPE_LINAK,
    BED_TYPE_AMBIENT,
    BED_TYPE_VINDO,
    BED_TYPE_DREAMOTION_SMART,
    BED_TYPE_PROGRESSIVE_SLEEP,
    BED_TYPE_NEOMOTION,
    BED_TYPE_AVANTI_MOTION,
    BED_TYPE_VITAPUR_RISEPRO,
    BED_TYPE_SMART_BED_LEA,
    BED_TYPE_DREAM_MOTION,
    BED_TYPE_DREAM_RELAX,
    BED_TYPE_DREAM_COMFORT,
    BED_TYPE_DUROFLEX_WAVE,
    BED_TYPE_RICHMAT,
    BED_TYPE_SOLACE,
    BED_TYPE_MOTOSLEEP, BED_TYPE_RONCO_MOTION,
    BED_TYPE_REVERIE,
    BED_TYPE_REVERIE_REMOTE,
    BED_TYPE_SERTA_MOTION_SIGNATURE,
    BED_TYPE_PURPLE_POWERBASE,
    BED_TYPE_SKYE_NIGHTSTAND,
    BED_TYPE_MATTRESS1ST,
    BED_TYPE_KEESON,
    BED_TYPE_JIECANG,
    BED_TYPE_JIECANG_APP,
    BED_TYPE_BEYOSA,
    BED_TYPE_OCTO,
    BED_TYPE_COSYWORLD,
    BED_TYPE_SWISS_SENSE,
    BED_TYPE_OCTO_INTELLIGENT_HOME,
    BED_TYPE_PMT,
    # Saved by 4.x; the connected bed picks the Gen2 or MlRM route.
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_CARESSE_LIMOSS,
    BED_TYPE_STAWETT_REMOTE,
    BED_TYPE_FSM_RELAX,
    BED_TYPE_SERENITY,
    BED_TYPE_TRANQUIL,
    BED_TYPE_JOBS,
    BED_TYPE_RESTFUL,
    BED_TYPE_RIZE_REMEDY_II,
    BED_TYPE_MEISEMOBELL,
    BED_TYPE_MINAMOTO,
    BED_TYPE_SIMMONS,
    BED_TYPE_SIMMONS_BLUE,
    BED_TYPE_SIMMONS_PLUS,
    BED_TYPE_LACLOUD_PHARAOH,
    BED_TYPE_ADJUSTAMATTRESS,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_RESIDENT,
    BED_TYPE_RIZE_HOME,
    BED_TYPE_M_FIRM_900,
    BED_TYPE_RIZE_AVIADA,
    BED_TYPE_RIZE_CONTEMPO_III,
    BED_TYPE_RIZE_CLARITY_II,
    BED_TYPE_JEROME_C3,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_IFIT_TRANSFORMER,
    BED_TYPE_SUPERIOR_SLEEP,
    BED_TYPE_SLEEPTIME,
    BED_TYPE_SLEEPTONE,
    BED_TYPE_BANVILLE,
    BED_TYPE_FLEXSTEEL_PULSE,
    BED_TYPE_CALMA,
    BED_TYPE_DANDY_HOME,
    BED_TYPE_EASY_REST,
    BED_TYPE_SOFASIS_HOME,
    BED_TYPE_AUPING,
    BED_TYPE_MOBE_MOTIONBED,
    BED_TYPE_MOK_PLANET,
    BED_TYPE_MOTECK_BED_CONTROL,
    BED_TYPE_EMONS,
    BED_TYPE_ULTRAMATIC_SMART_BED,
    *OKIN_KEY_REMOTE_BED_TYPES,
    BED_TYPE_LUNA,
    *ATIVITA_BED_TYPES,
    BED_TYPE_OKIN_MOTIONBED,
    BED_TYPE_OKIMATTMOTION,
    BED_TYPE_COMFORT_ENHANCEMENT3,
    BED_TYPE_ORMATEK_SMARTBED,
    BED_TYPE_AMADA,
    BED_TYPE_N32_MOTION_BED,
    BED_TYPE_SHUDA,
    BED_TYPE_HEKA,
    *ZLEEP_BED_TYPES,
    BED_TYPE_FITBED,
    *YZM_BED_TYPES,
    *GLAMOUR_BED_TYPES,
    BED_TYPE_SHUS,
    BED_TYPE_COMFORT_ENHANCEMENTS,
    BED_TYPE_JD_JINGZAO,
    BED_TYPE_ERGOGUEST,
    BED_TYPE_ERGOSPORTIVE,
    BED_TYPE_SOFTIDE,
    BED_TYPE_SOFTIDE_335,
    *SOFTIDE_EEBB_BED_TYPES,
    BED_TYPE_KINGKOIL,
    BED_TYPE_DUNLOPILLO,
    BED_TYPE_DUNLOPILLO_OFFLINE,
    BED_TYPE_JUNASLEEP,
    BED_TYPE_MOVITA,
    BED_TYPE_GARDAFLEX,
    BED_TYPE_HUGEL,
    BED_TYPE_LUFFABENZPRO3,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_SHERWOOD,
    BED_TYPE_SMARTREST,
    BED_TYPE_SOFLIER,
    BED_TYPE_DYNASTY_BASE_A,
    BED_TYPE_SOMOS,
    BED_TYPE_COMFORTBASE,
    BED_TYPE_COMFORTBASE_ORE,
    BED_TYPE_ESHINE,
    BED_TYPE_MOTIONFLEX,
    BED_TYPE_ALYA,
    BED_TYPE_ESHINE_OKIN,
    # Explicit Richmat MH app profiles
    BED_TYPE_RICHMAT_REVIVE,
    BED_TYPE_RICHMAT_BEST_MATTRESS,
    BED_TYPE_BEST_MATTRESS_POWER,
    BED_TYPE_RICHMAT_BLVD_HOME,
    BED_TYPE_RICHMAT_HARMONY,
    BED_TYPE_POSH_LAVISH,
    BED_TYPE_RICHMAT_IDEALBED,
    BED_TYPE_RICHMAT_THOMAS,
    *RUF_RICHMAT_APPS,
    *RICHMAT_MH_APP_CATALOGS,
    "richmat_sleep_receiver",
    # Explicit Customatic app profiles
    BED_TYPE_ZSERIES,
    BED_TYPE_CUSTOMATIC_CLARITY,
    BED_TYPE_CUSTOMATIC_DEMO,
    BED_TYPE_CUSTOMATIC_JEROMES,
    BED_TYPE_CUSTOMATIC_REMEDY,
    # Malouf protocols
    BED_TYPE_MALOUF_APP,
    BED_TYPE_MALOUF_NEW_OKIN,
    BED_TYPE_MALOUF_LEGACY_OKIN,
    # Reverie Nightstand (Protocol 110)
    BED_TYPE_REVERIE_NIGHTSTAND,
    BED_TYPE_REVERIE_PAIRLINK,
    # Limoss / Stawett
    BED_TYPE_LATTOFLEX,
    *OKIN_LEGACY_REMOTE_BED_TYPES,
    BED_TYPE_LIMOSS,
    BED_TYPE_LIMOSS_REMOTE,
    # BedTech
    BED_TYPE_BEDTECH,
    # Jensen
    BED_TYPE_JENSEN,
    # Sleep Number Climate 360 / Fuzion
    BED_TYPE_SLEEP_NUMBER,
    # Sleep Number BAM / MCR
    BED_TYPE_SLEEP_NUMBER_MCR,
    # OKIN CB35 Star (Sealy Posturematic)
    BED_TYPE_OKIN_CB35,
    # OKIN 64-bit
    BED_TYPE_OKIN_64BIT,
    # Sleepy's Elite
    BED_TYPE_SLEEPYS_BOX15,
    BED_TYPE_SLEEPYS_BOX24,
    # Sleepy's Elite BOX25 Star
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_SLEEPYS_ELITE_APP,
    # SleepSpa S9000AI / SLEEPSTAR
    BED_TYPE_SLEEPSTAR,
    BED_TYPE_SLEEP_SPA,
    # Separate ELEVATE two-actuator accessory
    BED_TYPE_STAR_ELEVATE,
    # Svane
    BED_TYPE_SVANE,
    BED_TYPE_STARCODE_M5X5,
    BED_TYPE_STARCODE_M1X12,
    # Vibradorm
    BED_TYPE_VIBRADORM,
    BED_TYPE_VIBRADORM_APP,
    BED_TYPE_VMATBASIC,
    BED_TYPE_MOTION_BED,
    BED_TYPE_ELECTROBED,
    BED_TYPE_DOUBLESLEEP,
    BED_TYPE_HARLEQUIN,
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_SENSAI,
    BED_TYPE_STAREEP,
    BED_TYPE_SLEEPTRACKER,
    # Rondure / 1500 Tilt Base
    BED_TYPE_RONDURE,
    # Remacro (CheersSleep / Jeromes / Slumberland / The Brick)
    BED_TYPE_REMACRO,
    # Cool Base (fan control)
    BED_TYPE_COOLBASE,
    # Scott Living (9-byte Keeson variant)
    BED_TYPE_SCOTT_LIVING,
    BED_TYPE_AI_BED,
    BED_TYPE_MPE_V2,
    # Stagehands (Ceily and Wally)
    BED_TYPE_STAGEHANDS,
    # SUTA Smart Home AT protocol
    BED_TYPE_SUTA,
    BED_TYPE_SUTA_INTRETECH,
    BED_TYPE_TRUEMOTION,
    BED_TYPE_SUTA_KING_KOIL,
    # TiMOTION AHF protocol
    BED_TYPE_TIMOTION_AHF,
    # Kaidi (Rize/Floyd/ISleep)
    BED_TYPE_KAIDI,
    BED_TYPE_ISLEEP,
    BED_TYPE_KOMFYD,
    BED_TYPE_KOMFYD_SEATING,
    BED_TYPE_COMFYDS,
    BED_TYPE_SMART_COMFORT_SYNARGY,
    BED_TYPE_SMART_COMFORT_SYNERGY,
    BED_TYPE_RIZE,
    # Logicdata SimplicityFrame (SILVERmotion)
    BED_TYPE_LOGICDATA,
    BED_TYPE_SILVERMOTION,
    BED_TYPE_LOGICDATA_APP,
    BED_TYPE_ADAPTIQ,
    BED_TYPE_LOGICDATA_AIR_PUMP,
    BED_TYPE_STARCODE_ABM5_4,
    # BedJet PowerLayer adjustable frame
    BED_TYPE_BEDJET_POWERLAYER,
]


# Bed types whose entity-gating capabilities are FULLY determined by stored config
# (bed_type + options) with NO live BLE connection — the only beds safe to mint a
# client-free "capability" controller for an OFFLINE paired side (Phase 2.1).
# DELIBERATELY CONSERVATIVE (deny-by-default): a type must be EXCLUDED if it
#   (a) auto-detects its variant/profile from live GATT services or BLE
#       advertisement (Keeson "auto", Richmat non-Nordic, Leggett & Platt "auto",
#       CB24, Kaidi, CoolBase, Remacro model) — offline it resolves the WRONG profile;
#   (b) can be connect-time corrected to a DIFFERENT bed_type (CB35<->BOX25,
#       Malouf new/legacy, the OKIN shared-UUID set, Nordic-UART) — the stored
#       type is not final; or
#   (c) mutates its capabilities from a post-connect config query / feature
#       discovery (Octo, Jensen, Sleep Number 360/i8, Limoss, Vibradorm). NB the
#       MCR variant (BED_TYPE_SLEEP_NUMBER_MCR) is SAFE and IS in the set below —
#       its query_config only hydrates firmness/light STATE, not which entities
#       exist; only the Climate-360/i8 BED_TYPE_SLEEP_NUMBER is excluded.
# Every member below was verified against (a)-(c) in a per-bed-type capability
# audit. A regression test asserts create_controller(client=None) succeeds for
# every member, so adding a post-connect mutation later fails loudly.
OFFLINE_CAPABILITY_SAFE_BED_TYPES: Final = frozenset(
    {
        BED_TYPE_OKIN_REMOTE_BTS,
        *SONIC_RECEIVER_TYPES,
        BED_TYPE_RIZE_AVIADA,
        BED_TYPE_VISPRING,
        BED_TYPE_DAUPHIN,
        *IFLEX_RECEIVER_KEYS,
        *OKIN_GATEWAY_APP_TYPES,
        BED_TYPE_DORSAL,
        BED_TYPE_DREAMOTION_SMART,
        BED_TYPE_FLEXX_LINK, BED_TYPE_FLEXX_MOTION, BED_TYPE_AWMOTION, BED_TYPE_DREAMSENSE, BED_TYPE_NORDIC_ERGO, BED_TYPE_XPBASE,
        BED_TYPE_MUUEGM,
        BED_TYPE_MYISENSE_PUMP,
        BED_TYPE_AHB_MYBED,
        BED_TYPE_AHB_MYBED_PUMP,
        BED_TYPE_ORTHO_WELL,
        BED_TYPE_NEUMA,
        BED_TYPE_EMMA_MOTION,
        BED_TYPE_SMATIC,
        BED_TYPE_TERALIFE,
        BED_TYPE_TEC_MOON,
        BED_TYPE_PERSONAL_COMFORT,
        BED_TYPE_BEDGEAR,
        BED_TYPE_L2MOTION,
        BED_TYPE_ERGOBED,
        BED_TYPE_ADJUSTABLE_LIFT_BED,
        BED_TYPE_MOODBASE,
        BED_TYPE_VIVASLEEP,
        BED_TYPE_HOLLYWOOD_DREAMS,
        BED_TYPE_SLEEP_EVOLUTION,
        BED_TYPE_WSILVER_LEGACY,
        BED_TYPE_GMCONTROL,
        BED_TYPE_ZERO_G,
        BED_TYPE_MLILY_LEGACY,
        BED_TYPE_RMCONTROL_LEGACY,
        BED_TYPE_AVOCADO_PLUS,
        BED_TYPE_ATLAS_LIFT,
        BED_TYPE_BEDFLEX,
        BED_TYPE_TOPCARE,
        BED_TYPE_COMFORT_BED,
        BED_TYPE_SMART_BASE,
        BED_TYPE_THRIVESLEEP,
        BED_TYPE_SUPER_COLCHONES,
        BED_TYPE_SONICSLEEP,
        BED_TYPE_ERGOBQ,
        *LOWRIDER_CODEC_BED_TYPES,
        BED_TYPE_SLEEP_SMARTER,
        BED_TYPE_LENART_WALL_BED,
        BED_TYPE_LUNIOSMART,
        BED_TYPE_MOTOMOTION,
        BED_TYPE_RICHMAT_CLASSIC_APPS,
        BED_TYPE_ERGOMOTION_4,
        *KEESON_LAYOUT_APP_BED_TYPES,
        BED_TYPE_QMS_TRIMIX,
        BED_TYPE_BEDSENSE,
        BED_TYPE_FURNIMOVE,
        BED_TYPE_DUNLOPILLO_OFFLINE,
        BED_TYPE_OKIN_HANDLE,
        BED_TYPE_OKIN_ORE,
        BED_TYPE_LEGGETT_GEN2,
        BED_TYPE_LP_COMFORT,
        BED_TYPE_LEGGETT_LP_LEGACY,
        BED_TYPE_LEGGETT_WILINKE,
        BED_TYPE_SOLACE,
        BED_TYPE_MOTOSLEEP,
        BED_TYPE_REVERIE,
        BED_TYPE_REVERIE_NIGHTSTAND,
        BED_TYPE_REVERIE_PAIRLINK,
        BED_TYPE_JIECANG,
        BED_TYPE_BEYOSA,
        BED_TYPE_BEDTECH,
        BED_TYPE_SLEEPYS_BOX15,
        BED_TYPE_SLEEPYS_BOX24,
        BED_TYPE_SLEEPYS_ELITE_APP,
        BED_TYPE_SVANE,
        BED_TYPE_RONDURE,
        BED_TYPE_SCOTT_LIVING,
        BED_TYPE_SUTA,
        BED_TYPE_SUTA_INTRETECH,
        BED_TYPE_STAGEHANDS,
        BED_TYPE_TRUEMOTION,
        BED_TYPE_SUTA_KING_KOIL,
        BED_TYPE_TIMOTION_AHF,
        # One fixed frame layout; the GATT name is cosmetic and grants no controls.
        BED_TYPE_BEDJET_POWERLAYER,
        BED_TYPE_LOGICDATA,
        BED_TYPE_VIBRADORM_APP,
        BED_TYPE_VMATBASIC,
        # Layout and protocol come from the stored variant; the BLE name only
        # chooses a protocol when the variant leaves it on auto.
        BED_TYPE_SIMMONS,
        BED_TYPE_SIMMONS_BLUE,
        BED_TYPE_SIMMONS_PLUS,
        BED_TYPE_LACLOUD_PHARAOH,
        # Controls are identical for all three tables; only the live link picks one.
        BED_TYPE_ADJUSTABLE_BED,
        BED_TYPE_ADJUSTABLE_LUMBAR,
        BED_TYPE_RESIDENT,
        BED_TYPE_RIZE_HOME,
    BED_TYPE_SUPERIOR_SLEEP,
        BED_TYPE_ULTRAMATIC_SMART_BED,
        BED_TYPE_OKIN_MOTIONBED,
        BED_TYPE_OKIMATTMOTION,
        BED_TYPE_COMFORT_ENHANCEMENT3,
        BED_TYPE_ORMATEK_SMARTBED,
        BED_TYPE_AMADA,
        BED_TYPE_N32_MOTION_BED,
        BED_TYPE_SHUDA,
        BED_TYPE_ESHINE,
        # Fixed pump controls; pressure is live-link state only.
        BED_TYPE_ADAPTIQ,
        BED_TYPE_AIRELOOM_ADAPT,
        BED_TYPE_IBEDFLEX,
        BED_TYPE_AIRWAVY,
        BED_TYPE_AUTO_PILOT_2,
        BED_TYPE_LOGICDATA_AIR_PUMP,
        # The constructor refuses offline UART catalogs whose nonpositive C
        # can gain controls from live manufacturer classification.
        BED_TYPE_STARCODE_ABM5_4,
        BED_TYPE_MOTION_BED,
        BED_TYPE_ELECTROBED,
        BED_TYPE_SLEEPTRACKER,
        BED_TYPE_ISLEEP,
        BED_TYPE_KOMFYD,
        BED_TYPE_COMFYDS,
        BED_TYPE_RIZE,
        BED_TYPE_LIMOSS_REMOTE,
    }
)


# Bed types 4.x saved under a brand name, and the route each one ran. Schema
# 5.8 renames them in saved entries; the migration steps before it still meet
# them.
RETIRED_BED_TYPES: Final = {
    "dewertokin": BED_TYPE_OKIN_HANDLE,
    "okimat": BED_TYPE_OKIN_UUID,
    "nectar": BED_TYPE_OKIN_7BYTE,
    "mattressfirm": BED_TYPE_OKIN_NORDIC,
}

# Some controllers (e.g. certain OKIN CST boards) accept a GATT read on a
# Device Information characteristic but never answer it. Time-box these
# reads so a silent characteristic cannot stall connection setup.
DEVICE_INFO_READ_TIMEOUT: Final = 5.0

# Standard BLE Device Information Service UUIDs
DEVICE_INFO_SERVICE_UUID: Final = "0000180a-0000-1000-8000-00805f9b34fb"
DEVICE_INFO_CHARS: Final = {
    "manufacturer_name": "00002a29-0000-1000-8000-00805f9b34fb",
    "model_number": "00002a24-0000-1000-8000-00805f9b34fb",
    "serial_number": "00002a25-0000-1000-8000-00805f9b34fb",
    "hardware_revision": "00002a27-0000-1000-8000-00805f9b34fb",
    "firmware_revision": "00002a26-0000-1000-8000-00805f9b34fb",
    "software_revision": "00002a28-0000-1000-8000-00805f9b34fb",
    "system_id": "00002a23-0000-1000-8000-00805f9b34fb",
}

# Linak specific UUIDs
LINAK_CONTROL_SERVICE_UUID: Final = "99fa0001-338a-1024-8a49-009c0215f78a"
LINAK_CONTROL_CHAR_UUID: Final = "99fa0002-338a-1024-8a49-009c0215f78a"
LINAK_ERROR_CHAR_UUID: Final = "99fa0003-338a-1024-8a49-009c0215f78a"

LINAK_CONFIG_CHAR_UUID: Final = "99fa0011-338a-1024-8a49-009c0215f78a"

LINAK_POSITION_SERVICE_UUID: Final = "99fa0020-338a-1024-8a49-009c0215f78a"
LINAK_POSITION_BASE_UUID: Final = "99fa0024-338a-1024-8a49-009c0215f78a"
LINAK_POSITION_BACK_UUID: Final = "99fa0028-338a-1024-8a49-009c0215f78a"
LINAK_POSITION_LEG_UUID: Final = "99fa0027-338a-1024-8a49-009c0215f78a"
LINAK_POSITION_HEAD_UUID: Final = "99fa0026-338a-1024-8a49-009c0215f78a"
LINAK_POSITION_FEET_UUID: Final = "99fa0025-338a-1024-8a49-009c0215f78a"
LINAK_POSITION_MASK_UUID: Final = "99fa0029-338a-1024-8a49-009c0215f78a"

LINAK_TIMER_SERVICE_UUID: Final = "99fa0050-338a-1024-8a49-009c0215f78a"
LINAK_TIMER_CHAR_UUID: Final = "99fa0051-338a-1024-8a49-009c0215f78a"
LINAK_DEVICE_NAME_UUID: Final = "00002a00-0000-1000-8000-00805f9b34fb"

LINAK_VARIANT_BED_CONTROL: Final = "bed_control"
LINAK_VARIANT_BED_CONTROL_6_2: Final = "bed_control_6_2"
CONF_LINAK_SUPPORT_ENTRY: Final = "linak_support_entry"
CONF_LINAK_LA10: Final = "linak_la10"
LINAK_VARIANT_AA_CONTROL_MY_BED: Final = "aa_control_my_bed"
LINAK_VARIANT_ILOOM: Final = "iloom"
LINAK_VARIANT_CARPE_DIEM: Final = "carpe_diem"
LINAK_VARIANT_TEMPUR_RELAX: Final = "tempur_relax"
LINAK_VARIANT_PERFORMANCE: Final = "performance_legacy"

# Linak position calibration
LINAK_BACK_MAX_POSITION: Final = 820
LINAK_LEG_MAX_POSITION: Final = 548
LINAK_HEAD_MAX_POSITION: Final = 820
LINAK_FEET_MAX_POSITION: Final = 548

# Nordic UART Service UUIDs (used by multiple protocols)
NORDIC_UART_SERVICE_UUID: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NORDIC_UART_WRITE_CHAR_UUID: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NORDIC_UART_READ_CHAR_UUID: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"

# Richmat specific UUIDs
# Nordic variant (simple single-byte commands)
RICHMAT_NORDIC_SERVICE_UUID: Final = NORDIC_UART_SERVICE_UUID
RICHMAT_NORDIC_CHAR_UUID: Final = NORDIC_UART_WRITE_CHAR_UUID

# BedTech specific UUIDs (FEE9 service with d44bc439 characteristic)
# Note: Shares FEE9 service with Richmat WiLinke but uses different packet format.
# Confirmed BedTech QRRM advertisements expose the controller MAC as manufacturer
# data under company ID 0x4C57 (the little-endian form of the 57:4C MAC prefix).
# Richmat/Casper QRRM captures using the RGB-strip protocol omit this field.
BEDTECH_SERVICE_UUID: Final = "0000fee9-0000-1000-8000-00805f9b34fb"
BEDTECH_WRITE_CHAR_UUID: Final = "d44bc439-abfd-45a2-b575-925416129600"
BEDTECH_MANUFACTURER_ID: Final = 0x4C57

# WiLinke variants (5-byte commands with checksum)
# Source: com.desarketing.gmmotor (Germany Motions) APK blutter decompilation
# The app supports 6 BLE variants (Nordic + W1-W5), we track the WiLinke ones here
# W4 uses the generic FFF0 short UUID, which countless non-bed BLE devices also
# advertise (a "NO_DVR-*" camera system in issue #418, plus LED strips, scales,
# etc.), so it is NOT bed-unique. All known W4 beds are Germany Motions units
# named "DHN-*" (issue #163; confirmed against the GM Bed Control 4.6.0 APK,
# whose scan is unfiltered and which identifies beds by name/remote code), so
# detection must require a corroborating Richmat name signal before treating a
# W4 advertisement as a bed. FFF0 stays in manifest.json because SUTA and the
# Keeson Sino fallback also discover via it (both name-guarded too).
RICHMAT_WILINKE_W4_SERVICE_UUID: Final = "0000fff0-0000-1000-8000-00805f9b34fb"
# W5 uses a Telink-style custom 128-bit base (the "0xe0ff" is the little-endian
# encoding of the generic 0xFFE0 short UUID). That base is shared by many non-bed
# Telink-chip devices (e.g. a "Nokia-*" headset reported in issue #382), so this
# UUID is NOT bed-unique: detection must require a corroborating Richmat name
# signal before treating a W5 advertisement as a bed, and it is intentionally
# left out of manifest.json's passive bluetooth discovery matchers.
RICHMAT_WILINKE_W5_SERVICE_UUID: Final = "0000e0ff-3c17-d293-8e48-14fe2e4da212"
RICHMAT_WILINKE_SERVICE_UUIDS: Final = [
    "8ebd4f76-da9d-4b5a-a96e-8ebfbeb622e7",  # Custom (legacy, index 0)
    "0000fee9-0000-1000-8000-00805f9b34fb",  # W1 (index 1) - default fallback
    "0000fee9-0000-1000-8000-00805f9b34bb",  # W2 (index 2) - note different base UUID suffix
    "0000ffe0-0000-1000-8000-00805f9b34fb",  # W3 (index 3)
    RICHMAT_WILINKE_W4_SERVICE_UUID,  # W4 (index 4) - Germany Motions DHN-*, name-guarded
    RICHMAT_WILINKE_W5_SERVICE_UUID,  # W5 (index 5) - shared Telink base, name-guarded
]
RICHMAT_WILINKE_CHAR_UUIDS: Final = [
    # (write_char, notify_char) pairs matching service UUIDs above
    ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601"),  # Custom
    ("d44bc439-abfd-45a2-b575-925416129600", "d44bc439-abfd-45a2-b575-925416129601"),  # W1
    ("d44bc439-abfd-45a2-b575-925416129622", "d44bc439-abfd-45a2-b575-925416129611"),  # W2
    ("0000ffe2-0000-1000-8000-00805f9b34fb", "0000ffe1-0000-1000-8000-00805f9b34fb"),  # W3
    ("0000fff2-0000-1000-8000-00805f9b34fb", "0000fff1-0000-1000-8000-00805f9b34fb"),  # W4
    ("00000002-3c17-d293-8e48-14fe2e4da212", "00000003-3c17-d293-8e48-14fe2e4da212"),  # W5
]

# Keeson specific UUIDs
# JSON/A00A variant (Juna Sleep, Linx, Ergo Health / ConnectedBed family)
KEESON_JSON_SERVICE_UUID: Final = "0000a00a-0000-1000-8000-00805f9b34fb"
KEESON_JSON_WRITE_CHAR_UUID: Final = "0000b002-0000-1000-8000-00805f9b34fb"
KEESON_JSON_NOTIFY_CHAR_UUID: Final = "0000b004-0000-1000-8000-00805f9b34fb"

# KSBT variant - primary UUIDs (Nordic UART Service)
KEESON_KSBT_SERVICE_UUID: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
KEESON_KSBT_CHAR_UUID: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"

# Extended Nordic UART variant (Ergomotion/SFD beds)
KEESON_EXTENDED_NORDIC_SERVICE_UUID: Final = "6e400020-b5a3-f393-e0a9-e50e24dcca9e"

# KSBT fallback service/characteristic UUIDs
# Some KSBT devices advertise with different service UUIDs but still use KSBT protocol
KEESON_KSBT_FALLBACK_GATT_PAIRS: Final = [
    # Fallback 1: Extended Nordic UART (Ergomotion 4.0, SFD beds)
    ("6e400020-b5a3-f393-e0a9-e50e24dcca9e", "6e400021-b5a3-f393-e0a9-e50e24dcca9e"),
    # Fallback 2: FFE5/FFE9 (same as Base service)
    ("0000ffe5-0000-1000-8000-00805f9b34fb", "0000ffe9-0000-1000-8000-00805f9b34fb"),
    # Fallback 3: FFE0/FFE1
    ("0000ffe0-0000-1000-8000-00805f9b34fb", "0000ffe1-0000-1000-8000-00805f9b34fb"),
]

# BaseI4/BaseI5 variant - primary UUIDs
KEESON_BASE_SERVICE_UUID: Final = "0000ffe5-0000-1000-8000-00805f9b34fb"
KEESON_BASE_WRITE_CHAR_UUID: Final = "0000ffe9-0000-1000-8000-00805f9b34fb"
KEESON_BASE_NOTIFY_SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
KEESON_BASE_NOTIFY_CHAR_UUID: Final = "0000ffe4-0000-1000-8000-00805f9b34fb"

# Keeson fallback service/characteristic UUIDs for improved compatibility
# Some Keeson beds use different UUIDs - try these if primary fails
KEESON_FALLBACK_GATT_PAIRS: Final = [
    # Primary: 0000ffe5/0000ffe9 (already defined above)
    # Fallback 1: 0000fff0/0000fff2
    ("0000fff0-0000-1000-8000-00805f9b34fb", "0000fff2-0000-1000-8000-00805f9b34fb"),
    # Fallback 2: 0000ffb0/0000ffb2
    ("0000ffb0-0000-1000-8000-00805f9b34fb", "0000ffb2-0000-1000-8000-00805f9b34fb"),
]

# BetterLiving-style OKIN-BLE beds advertise both fallback service UUIDs
KEESON_BETTERLIVING_SERVICE_UUIDS: Final = frozenset(
    {
        "0000fff0-0000-1000-8000-00805f9b34fb",
        "0000ffb0-0000-1000-8000-00805f9b34fb",
    }
)

# CB1322 sub-variant manufacturer name markers (lowercase for comparison)
CB1322_MANUFACTURER_MARKERS: Final = ("ble-4.0 module", "dewertokin")

# Ergomotion specific UUIDs (same protocol as Keeson Base, but with position feedback)
ERGOMOTION_WRITE_CHAR_UUID: Final = "0000ffe9-0000-1000-8000-00805f9b34fb"

# Solace specific UUIDs
SOLACE_SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
SOLACE_CHAR_UUID: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"

# MotoSleep specific UUIDs (same as Solace but different protocol)
MOTOSLEEP_SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
MOTOSLEEP_CHAR_UUID: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"

# SUTA Smart Home bed-frame UUIDs (AT command protocol).
# The official app selects FFF0 for non-accessory SUTA devices, enables FFF1
# notifications, requests MTU 250, and writes commands to FFF2. The separate
# FFE0 service is selected for SUTA smart-mattress/accessory families.
SUTA_SERVICE_UUID: Final = "0000fff0-0000-1000-8000-00805f9b34fb"

# BedJet PowerLayer UUIDs.
# The frame and the BedJet climate blower both ADVERTISE the 1000 service, so the
# advertisement alone cannot tell them apart; only the frame exposes 1001 once
# connected. Detection therefore keys on the advertised local name and the
# controller re-checks 1001 after connecting.
BEDJET_ADVERTISED_SERVICE_UUID: Final = "00001000-bed0-0080-aa55-4265644a6574"
BEDJET_POWERLAYER_SERVICE_UUID: Final = "00001001-bed0-0080-aa55-4265644a6574"
# Reads the frame's user-settable name; "BEDFRM" from the factory.
BEDJET_POWERLAYER_NAME_CHAR_UUID: Final = "00002001-bed0-0080-aa55-4265644a6574"
# 20-byte status frame, readable and notifying.
BEDJET_POWERLAYER_STATUS_CHAR_UUID: Final = "00002006-bed0-0080-aa55-4265644a6574"
BEDJET_POWERLAYER_COMMAND_CHAR_UUID: Final = "00002007-bed0-0080-aa55-4265644a6574"
# Travel limits measured against the BedJet LCD remote's own degree readout.
BEDJET_POWERLAYER_HEAD_MAX_ANGLE: Final = 73.0
BEDJET_POWERLAYER_FOOT_MAX_ANGLE: Final = 47.0

# TiMOTION AHF protocol UUIDs (Nordic UART Service)
TIMOTION_AHF_SERVICE_UUID: Final = NORDIC_UART_SERVICE_UUID
TIMOTION_AHF_WRITE_CHAR_UUID: Final = NORDIC_UART_WRITE_CHAR_UUID
TIMOTION_AHF_NOTIFY_CHAR_UUID: Final = NORDIC_UART_READ_CHAR_UUID

# Kaidi custom mesh-over-GATT protocol (Rize/Floyd/ISleep)
# Discovery is driven primarily by manufacturer data with BLE Company ID 0xFFFF
# and marker 0xC0FF. Some devices also surface the "Mouselet" name and/or the
# FFC0 discovery UUID, but those are supporting signals rather than the source
# of truth. The actual command transport is on the 9e5d1e47-... service.
KAIDI_MANUFACTURER_COMPANY_ID: Final = 0xFFFF
KAIDI_DISCOVERY_SERVICE_UUID: Final = "0000ffc0-0000-1000-8000-00805f9b34fb"
KAIDI_MESH_SERVICE_UUID: Final = "9e5d1e47-5c13-43a0-8635-82adffc0386f"
KAIDI_WRITE_CHAR_UUID: Final = "9e5d1e47-5c13-43a0-8635-82adffc1386f"
KAIDI_NOTIFY_CHAR_UUID: Final = "9e5d1e47-5c13-43a0-8635-82adffc2386f"
KAIDI_NAME_PATTERNS: Final = ("mouselet",)
# Known Kaidi OUI prefixes from decompiled app (getBtAddr MAC checks)
KAIDI_MAC_PREFIXES: Final = ("00:95:69", "F0:AC:D7")

# Logicdata SimplicityFrame (SILVERmotion) - LogicLink BLE protocol
# XXTEA encrypted, CRC16, SLIP framed
LOGICDATA_SERVICE_UUID: Final = "b9934c43-5c91-462b-80a1-30fccc29d758"
LOGICDATA_CHAR_UUID: Final = "b9934c44-5c91-462b-80a1-30fccc29d758"
MANUFACTURER_ID_LOGICDATA: Final = 1351  # 0x0547

# Leggett & Platt specific UUIDs
# Gen2 variant (a.k.a. LP Comfort Connect, control box 209-M001, ESP32-based;
# Richmat-derived ASCII commands)
LEGGETT_GEN2_SERVICE_UUID: Final = "45e25100-3171-4cfc-ae89-1d83cf8d8071"
LEGGETT_GEN2_WRITE_CHAR_UUID: Final = "45e25101-3171-4cfc-ae89-1d83cf8d8071"
LEGGETT_GEN2_READ_CHAR_UUID: Final = "45e25103-3171-4cfc-ae89-1d83cf8d8071"
# LP Comfort Connect beds advertise NO service UUID — only manufacturer data
# under company ID 0x092D whose payload begins with ASCII "XP" or "CP". The LP
# Control app (com.leggett.android.universal) recognizes these beds purely by
# this prefix (isGen2Box()); the company ID is an additional filter.
MANUFACTURER_ID_LEGGETT_GEN2: Final = 0x092D  # 2349
LEGGETT_GEN2_MANUFACTURER_PREFIXES: Final = (b"XP", b"CP")

# Okin variant (requires pairing)
LEGGETT_OKIN_SERVICE_UUID: Final = "62741523-52f9-8864-b1ab-3b3a8d65950b"
LEGGETT_OKIN_CHAR_UUID: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"
LEGGETT_OKIN_NOTIFY_CHAR_UUID: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"
LEGGETT_OKIN_REVISION_SELECTOR_CHAR_UUID: Final = "00001721-0000-1000-8000-00805f9b34fb"

# Leggett & Platt Richmat variant (WiLinke protocol, discrete massage commands)
# Uses same service/char as Richmat WiLinke but with L&P-specific features
LEGGETT_RICHMAT_CHAR_UUID: Final = "d44bc439-abfd-45a2-b575-925416129600"

# Reverie specific UUIDs (Protocol 108 - XOR checksum)
REVERIE_SERVICE_UUID: Final = "1b1d9641-b942-4da8-89cc-98e6a58fbd93"
REVERIE_CHAR_UUID: Final = "6af87926-dc79-412e-a3e0-5f85c2d55de2"

# Reverie Nightstand specific UUIDs (Protocol 110 - direct writes)
# Verified from ReverieBLEProtocolV1.java and PositionController.java
REVERIE_NIGHTSTAND_SERVICE_UUID: Final = "db801000-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_HEAD_POSITION_UUID: Final = "db801041-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_FOOT_POSITION_UUID: Final = "db801042-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_LUMBAR_UUID: Final = "db801040-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_LINEAR_HEAD_UUID: Final = "db801021-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_LINEAR_FOOT_UUID: Final = "db801022-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_LINEAR_LUMBAR_UUID: Final = "db801020-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_HEAD_WAVE_UUID: Final = "db801061-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_FOOT_WAVE_UUID: Final = "db801060-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_MASSAGE_WAVE_UUID: Final = "db801080-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_LED_UUID: Final = "db8010a0-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_RGB_UUID: Final = "db8010a7-f324-29c3-38d1-85c0c2e86885"
REVERIE_NIGHTSTAND_PRESETS_UUID: Final = "db8010d0-f324-29c3-38d1-85c0c2e86885"
REVERIE_STK_SIDE_DATA_UUID: Final = "db8010a5-f324-29c3-38d1-85c0c2e86885"
REVERIE_STK_SIDE_NO_DATA_UUID: Final = "db8010a6-f324-29c3-38d1-85c0c2e86885"

# Reverie Pairlink central and explicit local BlueZ host-peripheral roles.
REVERIE_PAIRLINK_SERVICE_UUID: Final = "9e5d1e47-5c13-43a0-8635-82adffc0386f"
CONF_PAIRLINK_ROLE: Final = "pairlink_role"
CONF_PAIRLINK_HOST_SOURCE: Final = "pairlink_host_source"
CONF_PAIRLINK_HOME_ID: Final = "pairlink_home_id"
CONF_PAIRLINK_PASSWORD_TEXT: Final = "pairlink_password_text"
CONF_PAIRLINK_PASSWORD_HEX: Final = "pairlink_password_hex"
PAIRLINK_ROLE_CENTRAL: Final = "central"
PAIRLINK_ROLE_PERIPHERAL: Final = "peripheral"
PAIRLINK_MODEL_CHOICES: Final = {
    "Other": "Other",
    "R510L": "R510L",
    "Harmoniq Upgrade": "Harmoniq Upgrade",
}

# Okimat specific UUIDs (same as Leggett Okin - requires pairing)
OKIMAT_SERVICE_UUID: Final = "62741523-52f9-8864-b1ab-3b3a8d65950b"
OKIMAT_WRITE_CHAR_UUID: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"
OKIMAT_NOTIFY_CHAR_UUID: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"

# OKIN Smart Remote CSS service observed on RF ECO BT / MEGAMAT single-actuator devices
OKIN_SMART_REMOTE_CSS_SERVICE_UUID: Final = "90311623-25fa-3346-12ef-3cfb7a2556ac"
OKIN_SMART_REMOTE_CSS_WRITE_CHAR_UUID: Final = "90311625-25fa-3346-12ef-3cfb7a2556ac"
OKIN_SMART_REMOTE_CSS_NOTIFY_CHAR_UUID: Final = "90311725-25fa-3346-12ef-3cfb7a2556ac"

# Nordic DFU service observed on some newer OKIN dual-stack controllers. It is
# not a control surface, but helps distinguish full bed controllers from the
# RF ECO BT single-actuator profile when both expose OKIN Smart Remote CSS.
NORDIC_DFU_SERVICE_UUID: Final = "00001530-1212-efde-1523-785feabcd123"

# OKIN position feedback UUIDs (used by Lucid, some Okimat beds)
# Reference: https://github.com/richardhopton/smartbed-mqtt/issues/53
OKIN_POSITION_NOTIFY_CHAR_UUID: Final = "0000ffe4-0000-1000-8000-00805f9b34fb"

# OKIN position calibration
# Position data is in bytes 3-6 of notification (2 bytes each, little-endian)
# Head: raw 0-16000 maps to 0-60 degrees
# Foot: raw 0-12000 maps to 0-45 degrees
OKIN_HEAD_MAX_RAW: Final = 16000
OKIN_HEAD_MAX_ANGLE: Final = 60.0
OKIN_FOOT_MAX_RAW: Final = 12000
OKIN_FOOT_MAX_ANGLE: Final = 45.0

# Jiecang specific UUIDs (Glide beds, Dream Motion app)
JIECANG_CHAR_UUID: Final = "0000ff01-0000-1000-8000-00805f9b34fb"

# Comfort Motion / Lierda specific UUIDs (Full Jiecang protocol)
# Verified from BluetoothLeService.java and MainActivity.java
COMFORT_MOTION_SERVICE_UUID: Final = "0000ff12-0000-1000-8000-00805f9b34fb"
COMFORT_MOTION_WRITE_CHAR_UUID: Final = "0000ff01-0000-1000-8000-00805f9b34fb"
COMFORT_MOTION_READ_CHAR_UUID: Final = "0000ff02-0000-1000-8000-00805f9b34fb"
COMFORT_MOTION_BTNAME_CHAR_UUID: Final = "0000ff06-0000-1000-8000-00805f9b34fb"
# Lierda3 variant (LOGICDATA MOTIONrelax)
COMFORT_MOTION_LIERDA3_SERVICE_UUID: Final = "0000fe60-0000-1000-8000-00805f9b34fb"
COMFORT_MOTION_LIERDA3_WRITE_CHAR_UUID: Final = "0000fe61-0000-1000-8000-00805f9b34fb"
COMFORT_MOTION_LIERDA3_READ_CHAR_UUID: Final = "0000fe62-0000-1000-8000-00805f9b34fb"
COMFORT_MOTION_LIERDA3_BTNAME_CHAR_UUID: Final = "0000fe63-0000-1000-8000-00805f9b34fb"
# Peilin variant (secondary protocol)
COMFORT_MOTION_PEILIN_SERVICE_UUID: Final = "88121427-11e2-52a2-4615-ff00dec16800"
COMFORT_MOTION_PEILIN_CHAR_UUID: Final = "88121427-11e2-52a2-4615-ff00dec16801"

# Limoss / Stawett specific UUIDs (TEA-encrypted 10-byte packets)
# Service/characteristic are shared with other protocols, so detection primarily
# relies on device name patterns ("limoss", "stawett").
LIMOSS_SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
LIMOSS_CHAR_UUID: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"

# DewertOkin manufacturer data (BLE Company ID)
# Source: com.dewertokin.okinsmartcomfort app disassembly
MANUFACTURER_ID_DEWERTOKIN: Final = 1643  # 0x066B

# OKIN Automotive manufacturer data (BLE Company ID)
# Source: Bluetooth SIG assigned numbers, SmartBed by Okin app
# Used by SmartBed devices that advertise manufacturer data instead of service UUIDs
MANUFACTURER_ID_OKIN: Final = 89  # 0x0059

# Primary DewertOkin service UUID. The Jura TT214H BlueFrog coffee-machine
# dongle also advertises this UUID, so detection excludes that exact known
# non-bed name before treating the UUID as a DewertOkin signal (issue #450).
DEWERTOKIN_SERVICE_UUID: Final = "00001523-0000-1000-8000-00805f9b34fb"
DEWERTOKIN_EXCLUDED_DEVICE_NAMES: Final = frozenset({"tt214h bluefrog"})

# DewertOkin RF Gateway settings service. Devices with BLE Device Information
# model "Bluetooth RF-Gateway" expose this name characteristic as the app's
# signal to wrap normal Okin commands in 8-byte RF frames.
DEWERTOKIN_RF_GATEWAY_MODEL: Final = "Bluetooth RF-Gateway"
DEWERTOKIN_RF_GATEWAY_SERVICE_UUID: Final = "92111420-72ab-4564-62ef-2a881286a6b0"
DEWERTOKIN_RF_GATEWAY_DEVICE_NAME_CHAR_UUID: Final = "92111422-72ab-4564-62ef-2a881286a6b0"

# Octo specific UUIDs
# Standard Octo variant
OCTO_SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
OCTO_CHAR_UUID: Final = "0000ffe1-0000-1000-8000-00805f9b34fb"
OCTO_PIN_KEEPALIVE_INTERVAL: Final = 25
OCTO_LIGHT_AUTO_OFF_SECONDS: Final = 300

# Octo Remote Star2 variant
OCTO_STAR2_SERVICE_UUID: Final = "0000aa5c-0000-1000-8000-00805f9b34fb"
OCTO_STAR2_CHAR_UUID: Final = "00005a55-0000-1000-8000-00805f9b34fb"

# Octo variant identifiers (dict defined later after VARIANT_AUTO)
OCTO_VARIANT_STANDARD: Final = "standard"
OCTO_VARIANT_STAR2: Final = "star2"

# Mattress Firm 900 / Okin Nordic specific UUIDs
# Protocol reverse-engineered by David Delahoz (https://github.com/daviddelahoz/BLEAdjustableBase)
# Uses Nordic UART Service with custom 7-byte command format
MATTRESSFIRM_CHAR_UUID: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
MATTRESSFIRM_WRITE_CHAR_UUID: Final = MATTRESSFIRM_CHAR_UUID  # Alias for protocol clarity

# CB24AB bed selection values
# Used by the SmartBed app for split-king/dual bed configurations
# Source: com.okin.bedding.smartbedwifi ANALYSIS.md
CB24_BED_SELECTION_DEFAULT: Final = 0x00  # Default/single bed
CB24_BED_SELECTION_A: Final = 0xAA  # Bed A (left side)
CB24_BED_SELECTION_B: Final = 0xBB  # Bed B (right side)

# Nectar specific UUIDs
# Protocol reverse-engineered by MaximumWorf (https://github.com/MaximumWorf/homeassistant-nectar)
# Uses OKIN service UUID but with 7-byte direct command format (similar to Mattress Firm 900)
# Note: Shares service UUID with Okimat but uses different command protocol
NECTAR_SERVICE_UUID: Final = "62741523-52f9-8864-b1ab-3b3a8d65950b"
NECTAR_WRITE_CHAR_UUID: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"
NECTAR_NOTIFY_CHAR_UUID: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"

# OKIN ORE (OREBedBleProtocol) specific UUIDs
# Legacy A5 5A protocol; the accepted Glideaway Motion app uses a separate E6 profile.
# Uses A5 5A packet format with checksum, unique 00001000 service UUID
# Detection: Service UUID or scan record bytes 9-10 = 0x4F 0x4B ("OK")
OKIN_ORE_SERVICE_UUID: Final = "00001000-0000-1000-8000-00805f9b34fb"
OKIN_ORE_WRITE_CHAR_UUID: Final = "00001001-0000-1000-8000-00805f9b34fb"

# Malouf NEW_OKIN specific UUIDs
# Protocol reverse-engineered from Malouf Base app
# Uses a unique advertised service UUID for detection plus Nordic UART for commands
MALOUF_NEW_OKIN_ADVERTISED_SERVICE_UUID: Final = "01000001-0000-1000-8000-00805f9b34fb"
MALOUF_NEW_OKIN_WRITE_CHAR_UUID: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"

# Malouf LEGACY_OKIN specific UUIDs
# Uses FFE5 service (similar to Keeson) but with different 9-byte command format
MALOUF_LEGACY_OKIN_SERVICE_UUID: Final = "0000ffe5-0000-1000-8000-00805f9b34fb"
MALOUF_LEGACY_OKIN_WRITE_CHAR_UUID: Final = "0000ffe9-0000-1000-8000-00805f9b34fb"

# Detection name patterns for beds sharing the OKIN service UUID
# Multiple bed types share the same UUID (62741523-...), so name patterns help disambiguate:
# - Nectar (7-byte protocol)
# - Okimat (6-byte protocol)
# - Leggett & Platt Okin variant (6-byte protocol, same as Okimat)
# - OKIN 64-bit (10-byte protocol with 64-bit bitmasks)
# Detection priority: name patterns first, then UUID fallback to Okimat
LEGGETT_OKIN_NAME_PATTERNS: Final = (
    "leggett",
    "l&p",
    "lp bed",  # LP Control's Okin deviceNamePrefix (e.g. "LP BED CONTROL")
)
LEGGETT_RICHMAT_NAME_PATTERNS: Final = ("mlrm",)  # MlRM prefix beds
# Okimat devices: "Okimat", "OKIN RF", "OKIN BLE", "OKIN luis", or
# "Smartbed" (Malouf/Lucid/CVB beds using OKIN protocol).
# "OKIN-Receiver" / "OKIN - Receiver" stays in OKIMAT_NAME_ONLY_PATTERNS
# because the shared OKIN service UUID does not disambiguate the protocol.
# Generic "OKIN-XXXXXX" names are ambiguous: confirmed Nectar 7-byte bases can
# advertise this way too, so detection handles that prefix as low-confidence.
OKIMAT_NAME_PATTERNS: Final = (
    "okimat",
    "okin rf",
    "okin ble",
    "okin luis",
    "smartbed",
)
# Name-only matches must stay narrower than OKIMAT_NAME_PATTERNS because some
# OKIN families only become distinguishable once service UUIDs/manufacturer data
# are present.
OKIMAT_NAME_ONLY_PATTERNS: Final = ("okin-receiver", "okin - receiver", "okin receiver")
OKIN_GENERIC_NAME_PATTERNS: Final = ("okin-",)

# BedTech name patterns (shares FEE9 service UUID with Richmat WiLinke)
# Keep this narrow: model-number aliases like BT6500 are also seen on beds
# that behave as Richmat WiLinke and should not be hard-forced to BedTech.
BEDTECH_NAME_PATTERNS: Final = ("bedtech",)

# DewertOkin name patterns (A H Beard, Hankook Gallery devices)
# Source: com.dewertokin.okinsmartcomfort app disassembly
# Note: "furnimove" is the app name but not a reliable device pattern
DEWERTOKIN_NAME_PATTERNS: Final = (
    "dewertokin",
    "dewert",
    "a h beard",
    "hankook",
)

# OKIN FFE name patterns (OKIN 13/15 series using FFE5 service with 0xE6 prefix)
# These use the same FFE5 service UUID as Keeson but with different command prefix
# Note: Generic "okin" pattern should match OKIN devices that don't match OKIMAT patterns
OKIN_FFE_NAME_PATTERNS: Final = ("okin", "cb-", "cb.")

# Linak name patterns for devices that don't advertise service UUIDs
# Some Linak beds only advertise "Bed XXXX" (4 digits) without service UUIDs
LINAK_NAME_PATTERNS: Final = ("bed ",)

# Keeson name patterns for devices that may not advertise the specific service UUID
# - base-i4XXXX (e.g., base-i4.00002574); the Restonic BT app accepts any name
#   starting with "base-i4", so the dot is not required
# - base-i5.XXXXXXXX (e.g., base-i5.00000682) - Note: base-i5 can also be Cool Base
# - KSBTXXXXCXXXXXX (e.g., KSBT03C000015046)
# - ORE-XXXXXXXXXXX (e.g., ORE-ac2170000d) - ORE beds; Auto uses the Base profile,
#   and app users select their explicit profile (e.g. innova)
# - smart_dfu - Beautyrest Baselogic Platinum (Keeson MC232FD, KSBT04C protocol)
KEESON_NAME_PATTERNS: Final = ("base-i4", "base-i5.", "ksbt", "ore-", "smart_dfu")

# BetterLiving / related OKIN app naming that uses Keeson-Sino packet format (E5 FE 16, big-endian)
# Source: com.ore.betterliving2 app disassembly
KEESON_SINO_NAME_PATTERNS: Final = ("okin-ble",)

# Cool Base name patterns (Keeson BaseI5 with fan control)
# From BleConnect.java: limitedDevice = "base-i5"
COOLBASE_NAME_PATTERNS: Final = ("base-i5",)

# Richmat Nordic name patterns (e.g., QRRM157052, Sleep Function 2.0, X1RM beds)
# Also includes DHN- prefix (Germany Motions beds using FFF0 service)
RICHMAT_NAME_PATTERNS: Final = ("qrrm", "sleep function", "x1rm", "dhn-")

# Ergomotion name patterns
# - "ergomotion", "ergo" (generic)
# - "serta-i" prefix for Serta-branded ErgoMotion beds (e.g., Serta-i490350)
ERGOMOTION_NAME_PATTERNS: Final = ("ergomotion", "ergo", "serta-i")

# Octo name patterns
# Source: the official OCTO device table at https://octo-customer.com/getble/act= ,
# which de.octoactuators.octosmartcontrolapp 1.03.02 (versionCode 10302) fetches
# at start and falls back to its bundled assets/www/data/blenames.json without a
# connection. Fetched 2026-12-06: 16 entries, 15 of them visible. The bundled file
# lacks the newest two, MM3 and MM4.
#
# Two deliberate differences from that table:
# - OCTOHDev ("OCTO hidden device", visible=0) is omitted. It is OCTO's own
#   hidden development device, and the app suppresses it in the scanner.
# - da1458x is ours only. It is the default name of the Dialog Semiconductor
#   SoC used in some receivers, reported by users rather than listed by OCTO.
#
# Note the app matches these names with `===` on the full advertised name and
# uses the table only to pretty-print the pairing list; it discovers devices by
# the FFE0 service UUID. We match by prefix instead, because we need the name to
# disambiguate FFE0 from the other protocol families that share it.
# These are the official BLE device name prefixes for Octo controllers:
# - RTV: Lift 1M
# - RC2: Receiver II
# - MC2: Micro 2
# - OCTOBrick: Brick 1
# - MC1: Micro 1
# - L2M: Lift 2M
# - CLI: Cosy Lift
# - OCTOIQ: IQ Redesign
# - OCTOBrick2: Brick 2
# - RC3: Receiver II 3M
# - BMB: BrickMini Basic
# - BMS: BrickMini Memo
# - BM3: BrickMini Basic 3M
# - MM3: BrickMini Memo 3M
# - MM4: BrickMini Memo 4M
# - da1458x: Dialog Semiconductor BLE SoC used in some receivers
OCTO_NAME_PATTERNS: Final = (
    "rtv",
    "rc2",
    "mc2",
    "octobrick",
    "mc1",
    "l2m",
    "cli",
    "octoiq",
    "rc3",
    "bmb",
    "bms",
    "bm3",
    "mm3",
    "mm4",
    "da1458x",
)

# Exact case-folded prefixes accepted for automatic discovery. Other S-series names
# belong to the separately audited Motion Bed app profile (docs/beds/ff_frame.md#motion-bed);
# only exact S4-Y has legacy Solace hardware evidence and is handled by the narrow
# regex in detection.py.
SOLACE_NAME_PATTERNS: Final = (
    "qms-iq",
    "qms-i06",
    "qms-lq",
    "qms-l04",
    "qms-jq-d",
    "qms4",
    "qms-nq",
    "qms3",
    "qms-mq",
    "qms2",
    "sealymf",
)

# Malouf name patterns
# Malouf beds typically have "malouf" in the device name
MALOUF_NAME_PATTERNS: Final = ("malouf",)

# Sleepy's Elite name patterns (MFRM = Mattress Firm)
# These beds use the Sleepy's Elite app (com.okin.bedding.sleepy)
SLEEPYS_NAME_PATTERNS: Final = ("sleepy", "mfrm")

# DewertOkin Star controller name patterns (BOX25 Star / CB35 Star)
# Devices advertise as "Star" + suffix (e.g., "Star352201011800")
# Source: com.okin.bedding.sleepy (Sleepy's Elite) BOX25 Star analysis
# Also used by Sealy Posturematic CB35 (com.okin.sealy)
SLEEPYS_BOX25_NAME_PATTERNS: Final = ("star",)

# SleepSpa S9000AI demo sleep-monitor controller. Company ID 0x00B2 payload
# byte 6 selects the app's single (0x88) or dual (0x86) device class. Missing
# or unknown subtype data follows the OEM dual fallback.
SLEEPSTAR_NAME_PATTERNS: Final = ("sleepstar",)
SLEEPSTAR_MANUFACTURER_ID: Final = 0x00B2
SLEEPSTAR_SINGLE_SUBTYPE: Final = 0x88
SLEEPSTAR_DUAL_SUBTYPE: Final = 0x86

# Fixed F23/kneading product names are StarCode-only; other STAR25 names use
# the runtime Device Information selector declared with the protocol variants.
SLEEPYS_BOX25_FIXED_STAR_NAME_PREFIXES: Final = (
    "star254203",
    "star254205",
    "star254255",
    "star254256",
    "star254257",
    "star255401",
    "star255402",
    "star255403",
)

# Separate two-actuator StarCode accessory used by M1X12/M5X5 applications.
STAR_ELEVATE_NAME_PATTERNS: Final = ("elevate",)

# Jensen name patterns (JMC400 / LinON Entry)
# Source: com.hilding.jbg_ble APK analysis
JENSEN_NAME_PATTERNS: Final = ("jmc",)  # JMC400, JMC300, etc.
# Adjustable Sleep 2.0.29 accepts "JMC400" anywhere in the name, case-insensitively.
JENSEN_NAME_FRAGMENT: Final = "jmc400"

# BedJet PowerLayer advertised local names. "BEDJET_BF" is the factory name of the
# frame; the climate blower advertises its own BEDJET_* name on the same service,
# so only this prefix may claim the frame. Renaming the frame from the remote
# changes the GATT name characteristic, and a renamed frame that no longer matches
# is still reachable by selecting the bed type manually.
BEDJET_POWERLAYER_NAME_PATTERNS: Final = ("bedjet_bf", "bedfrm")

# TiMOTION AHF name patterns
TIMOTION_AHF_NAME_PATTERNS: Final = ("ahf",)

# Limoss / Stawett name patterns
# Source: com.limoss.limossremote and com.stawett APK analysis
LIMOSS_NAME_PATTERNS: Final = ("limoss", "stawett")
# Sleepy's Elite BOX24 protocol UUIDs (OKIN 64-bit service)
SLEEPYS_BOX24_SERVICE_UUID: Final = "62741523-52f9-8864-b1ab-3b3a8d65950b"
SLEEPYS_BOX24_WRITE_CHAR_UUID: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"

# Jensen specific UUIDs (JMC400 / LinON Entry)
# Protocol reverse-engineered from com.hilding.jbg_ble APK
# Uses simple 6-byte command format with no checksum
JENSEN_SERVICE_UUID: Final = "00001234-0000-1000-8000-00805f9b34fb"
JENSEN_CHAR_UUID: Final = "00001111-0000-1000-8000-00805f9b34fb"

# Sleep Number Climate 360 / FlexFit specific UUIDs (Fuzion bamkey protocol)
# Protocol reverse-engineered from com.selectcomfort.SleepIQ APK
# Commands are UTF-8 text written to the BamKey characteristic and responses
# arrive as notifications in PASS:/FAIL: form on the same characteristic.
SLEEP_NUMBER_SERVICE_UUID: Final = "09d23fae-90e6-44c2-95b6-0b3d0f1abf25"
SLEEP_NUMBER_BAMKEY_CHAR_UUID: Final = "421e00f3-ae76-4c49-ab6e-39e4df4a5333"
SLEEP_NUMBER_AUTH_CHAR_UUID: Final = "8d4675a5-b5fa-42b2-b587-0ee71c46b709"
SLEEP_NUMBER_TRANSFER_INFO_CHAR_UUID: Final = "e8d06e2a-c987-48f8-93a8-4d18d56b4337"
SLEEP_NUMBER_BULK_CHAR_UUID: Final = "0ec9a5a3-8ac3-4582-92f3-1666421f323d"

# Sleep Number BAM / MCR specific UUIDs (older 360 / i8 FlexFit bases)
# Protocol reverse-engineered from com.selectcomfort.SleepIQ APK and live testing
SLEEP_NUMBER_MCR_SERVICE_UUID: Final = "ffffd1fd-388d-938b-344a-939d1f6efee0"
SLEEP_NUMBER_MCR_TX_CHAR_UUID: Final = "ffffd1fd-388d-938b-344a-939d1f6efee1"
SLEEP_NUMBER_MCR_RX_CHAR_UUID: Final = "ffffd1fd-388d-938b-344a-939d1f6efee2"

# Svane LinonPI specific UUIDs (multi-service architecture)
# Protocol first reverse-engineered from the legacy com.produktide.svane.svaneremote
# APK; the audited app is com.svane.svaneremote 1.8 (8), see docs/beds/svane.md
# Each motor has its own service with direction-specific characteristics
SVANE_HEAD_SERVICE_UUID: Final = "0000abcb-0000-1000-8000-00805f9b34fb"
SVANE_FEET_SERVICE_UUID: Final = "0000c258-0000-1000-8000-00805f9b34fb"
SVANE_LIGHT_SERVICE_UUID: Final = "0000d07b-0000-1000-8000-00805f9b34fb"
# Characteristic UUIDs (same UUID exists in each motor service)
SVANE_CHAR_UP_UUID: Final = "000001ac-0000-1000-8000-00805f9b34fb"
SVANE_CHAR_DOWN_UUID: Final = "0000bae9-0000-1000-8000-00805f9b34fb"
SVANE_CHAR_POSITION_UUID: Final = "0000143d-0000-1000-8000-00805f9b34fb"
SVANE_CHAR_MEMORY_UUID: Final = "0000fb6e-0000-1000-8000-00805f9b34fb"
SVANE_LIGHT_ON_OFF_UUID: Final = "0000a8e0-0000-1000-8000-00805f9b34fb"

# Jensen Adjustable Sleep sends its own LinOn frames over the same services to
# beds whose name matches these fragments (the app's name rule). Bluetooth setup
# stores that profile for new entries; existing entries keep the Svane profile.
JENSEN_LINON_NAME_PATTERNS: Final = ("adjustable bed", "jensen bed")
# Names detected as LinonPI beds. "Adjustable Bed" alone is too generic for
# discovery; those beds are found by their head service UUID.
SVANE_NAME_PATTERNS: Final = ("svane bed", "jensen bed")

# Vibradorm specific UUIDs (VMAT Basic protocol)
# Protocol reverse-engineered from de.vibradorm.vra and com.vibradorm.vmatbasic APKs
VIBRADORM_SERVICE_UUID: Final = "00001525-9f03-0de5-96c5-b8f4f3081186"
VIBRADORM_SECONDARY_SERVICE_UUID: Final = "00001527-9f03-0de5-96c5-b8f4f3081186"
VIBRADORM_COMMAND_CHAR_UUID: Final = "00001526-9f03-0de5-96c5-b8f4f3081186"
VIBRADORM_SECONDARY_COMMAND_CHAR_UUID: Final = "00001528-9f03-0de5-96c5-b8f4f3081186"
VIBRADORM_SECONDARY_ALT_COMMAND_CHAR_UUID: Final = "00001534-9f03-0de5-96c5-b8f4f3081186"
VIBRADORM_LIGHT_CHAR_UUID: Final = "00001529-9f03-0de5-96c5-b8f4f3081186"
VIBRADORM_CBI_CHAR_UUID: Final = "00001550-9f03-0de5-96c5-b8f4f3081186"
VIBRADORM_NOTIFY_CHAR_UUID: Final = "00001551-9f03-0de5-96c5-b8f4f3081186"

# Vibradorm manufacturer ID
MANUFACTURER_ID_VIBRADORM: Final = 944  # 0x03B0

# Vibradorm name patterns (VMAT = Vibradorm Motor Actuator)
VIBRADORM_NAME_PATTERNS: Final = ("vmat",)

# Rondure / 1500 Tilt Base specific UUIDs (FurniBus protocol)
# Protocol reverse-engineered from com.sfd.rondure_hump APK
# Uses 8-byte (both sides) or 9-byte (single side) packets with ~sum checksum
RONDURE_SERVICE_UUID: Final = "0000ffe0-0000-1000-8000-00805f9b34fb"
RONDURE_WRITE_CHAR_UUID: Final = "0000ffe9-0000-1000-8000-00805f9b34fb"
# Also supports Nordic UART as an alternative (same UUIDs as NORDIC_UART_*)

# Rondure side selection variants
RONDURE_VARIANT_BOTH: Final = "both"  # Control both sides (default)
RONDURE_VARIANT_SIDE_A: Final = "side_a"  # Control side A only
RONDURE_VARIANT_SIDE_B: Final = "side_b"  # Control side B only
RONDURE_VARIANTS: Final = {
    RONDURE_VARIANT_BOTH: "Both sides",
    RONDURE_VARIANT_SIDE_A: "Side A only",
    RONDURE_VARIANT_SIDE_B: "Side B only",
}

# Q-Plus head and foot travel: the last degree of each pulse lookup table.
QPLUS_HEAD_MAX_ANGLE: Final = 60.0
QPLUS_FOOT_MAX_ANGLE: Final = 32.0
# Serta MP Remote travel limits.
SERTA_MP_REMOTE_BACK_MAX_ANGLE: Final = 60.0
SERTA_MP_REMOTE_LEGS_MAX_ANGLE: Final = 45.0

# The Q-Plus app's bed selection (com.sbi.costco): Both, A or B.
QPLUS_VARIANT_BOTH: Final = "both"  # Both sides (8-byte, 0xE5 header)
QPLUS_VARIANT_SIDE_A: Final = "side_a"  # Side A only (9-byte, 0xE6 header)
QPLUS_VARIANT_SIDE_B: Final = "side_b"  # Side B only (9-byte, 0xE6 header)
QPLUS_VARIANTS: Final = {
    QPLUS_VARIANT_BOTH: "Both sides (dual bed)",
    QPLUS_VARIANT_SIDE_A: "Side A only",
    QPLUS_VARIANT_SIDE_B: "Side B only",
}

# Remacro (SynData) UUIDs, shared by the Slumberland, The Brick and Jerome's
# apps. Frames are 8 bytes: [serial, PID, LE16 code, LE32 parameter].
REMACRO_SERVICE_UUID: Final = "6e403587-b5a3-f393-e0a9-e50e24dcca9e"
REMACRO_WRITE_CHAR_UUID: Final = "6e403588-b5a3-f393-e0a9-e50e24dcca9e"
REMACRO_READ_CHAR_UUID: Final = "6e403589-b5a3-f393-e0a9-e50e24dcca9e"

# Protocol variants
VARIANT_AUTO: Final = "auto"
STAR_ELEVATE_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    STAR_ELEVATE_VARIANT_M1X12: "Adjustable Comfort M1X12 app, Elevate lift",
}

# SIMMONS app: the regular/inclined bed type is independent of the packet
# format. "auto" applies the app's Bluetooth-name rule to a regular bed.
SIMMONS_VARIANT_OKIN: Final = "simmons_okin"
SIMMONS_VARIANT_SMARTBED: Final = "simmons_smartbed"
SIMMONS_VARIANT_INCLINED: Final = "simmons_inclined"
SIMMONS_VARIANT_INCLINED_OKIN: Final = "simmons_inclined_okin"
SIMMONS_VARIANT_INCLINED_SMARTBED: Final = "simmons_inclined_smartbed"
# Variants whose packet format follows the app's Bluetooth-name rule.
SIMMONS_NAME_RULE_VARIANTS: Final = frozenset({VARIANT_AUTO, SIMMONS_VARIANT_INCLINED})
SIMMONS_VARIANTS: Final = {
    VARIANT_AUTO: "Regular bed (recommended)",
    SIMMONS_VARIANT_OKIN: "Regular bed, as for an OKIN Bluetooth name",
    SIMMONS_VARIANT_SMARTBED: "Regular bed, as for a SmartBed Bluetooth name",
    SIMMONS_VARIANT_INCLINED: "Inclined bed, chosen by its Bluetooth name",
    SIMMONS_VARIANT_INCLINED_OKIN: "Inclined bed, as for an OKIN Bluetooth name",
    SIMMONS_VARIANT_INCLINED_SMARTBED: "Inclined bed, as for a SmartBed Bluetooth name",
}
# AdjustaMattress 1.6.0: model and manual layout are independent choices.
ADJUSTAMATTRESS_LAYOUTS: Final = (
    "AdjustaLumbarHeadTilt", "AdjustaBed", "AdjustaMattress", "AdjustaBedLumbar",
    "FoldingBed", "HilowBed", "Lolobed",
)
ADJUSTAMATTRESS_VARIANTS: Final = {
    VARIANT_AUTO: "AdjustaBed (recommended)",
    **{f"P{model}_L{layout}": f"{name} (receiver P{model})"
       for model in range(1, 5)
       for layout, name in enumerate(ADJUSTAMATTRESS_LAYOUTS)},
}
# Adjustable bed (Lumbar) app: "auto" applies the app's Bluetooth-name rule.
# The Star branch still reads the manufacturer to choose its table.
ADJUSTABLE_LUMBAR_VARIANT_OKIN: Final = "adjustable_lumbar_okin"
ADJUSTABLE_LUMBAR_VARIANT_STAR: Final = "adjustable_lumbar_star"
ADJUSTABLE_LUMBAR_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    ADJUSTABLE_LUMBAR_VARIANT_OKIN: "OKIN receiver",
    ADJUSTABLE_LUMBAR_VARIANT_STAR: "Star receiver",
}


# Explicit app bed types whose name rule reads the stored raw Bluetooth name.
ADJUSTABLE_BED_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    "adjustable_bed_okin": "OKIN receiver",
    "adjustable_bed_star": "Star receiver",
    "adjustable_bed_star_5a": "STAR receiver (older)",
}

NAME_RULE_VARIANTS_BY_BED_TYPE: Final[dict[str, frozenset[str]]] = {
    BED_TYPE_ELECTROBED: frozenset({VARIANT_AUTO}),
    BED_TYPE_SOLACE: frozenset({"sophie", "flexirest"}),
    BED_TYPE_BEDSENSE: frozenset({VARIANT_AUTO}),
    BED_TYPE_SIMMONS: SIMMONS_NAME_RULE_VARIANTS,
    BED_TYPE_ADJUSTAMATTRESS: frozenset({VARIANT_AUTO}),
    BED_TYPE_ADJUSTABLE_BED: frozenset({VARIANT_AUTO}),
    BED_TYPE_ADJUSTABLE_LUMBAR: frozenset({VARIANT_AUTO}),
    BED_TYPE_STARCODE_M1X12: frozenset({VARIANT_AUTO}),
    **{bed_type: frozenset({VARIANT_AUTO}) for bed_type in RICHMAT_MH_APPS if bed_type not in (BED_TYPE_RICHMAT_THOMAS, BED_TYPE_POSH_LAVISH)},
}
SOLACE_VARIANT_MOTION_FLEX: Final = "motion_flex"
SOLACE_VARIANT_FLEXIREST: Final = "flexirest"
SOLACE_VARIANT_SOPHIE: Final = "sophie"
SOLACE_VARIANT_SLEEP_SOPHIE: Final = "sleep_sophie"
SOLACE_VARIANT_WOOSA: Final = "woosa"
SOLACE_VARIANT_HOMEKOBO: Final = "homekobo"
SOLACE_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    SOLACE_VARIANT_MOTION_FLEX: "Sealy MotionFlex app",
    SOLACE_VARIANT_HOMEKOBO: "HomeKobo app",
    SOLACE_VARIANT_WOOSA: "Woosa Sleep app",
    SOLACE_VARIANT_SOPHIE: "Sophie app",
    SOLACE_VARIANT_SLEEP_SOPHIE: "Sleep Sophie app",
    SOLACE_VARIANT_FLEXIREST: "Sealy FlexiRest app",
}
# The multi-service profile is stored as ``auto``, as v4.0.2 entries hold it.
# A new setup whose scanned name contains ``JMC`` stores the JMC profile.
SVANE_VARIANT_MULTI: Final = VARIANT_AUTO
SVANE_VARIANT_JMC: Final = "svane_remote_jmc"
SVANE_VARIANT_JENSEN_LINON: Final = "jensen_linon"
SVANE_VARIANTS: Final = {
    SVANE_VARIANT_MULTI: "Svane Remote app (multi-service)",
    SVANE_VARIANT_JMC: "Svane Remote app (JMC400)",
    SVANE_VARIANT_JENSEN_LINON: "Jensen Adjustable Sleep app (LinOn)",
}
# Remacro app profiles. Company IDs select the model, never the app, so auto
# (stored by v4.0.2 entries) is the Slumberland app; the others are explicit.
REMACRO_VARIANT_THE_BRICK: Final = "the_brick"
REMACRO_VARIANT_JEROMES: Final = "jeromes"
REMACRO_VARIANTS: Final = {
    VARIANT_AUTO: "Slumberland app",
    REMACRO_VARIANT_THE_BRICK: "The Brick app",
    REMACRO_VARIANT_JEROMES: "Jerome's app",
}
LINAK_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    LINAK_VARIANT_BED_CONTROL: "Bed Control (older) or Bed Connect app",
    LINAK_VARIANT_BED_CONTROL_6_2: "Bed Control 6.2 app",
    LINAK_VARIANT_AA_CONTROL_MY_BED: "AA Control My Bed app",
    LINAK_VARIANT_CARPE_DIEM: "Carpe Diem Beds app",
    LINAK_VARIANT_ILOOM: "iloom bed control app",
    LINAK_VARIANT_TEMPUR_RELAX: "Tempur Relax Control app",
    LINAK_VARIANT_PERFORMANCE: "Performance Series app (older bases)",
}

# Okin CST product profiles. The shared service and ``OKIN-*`` local-name
# prefix do not identify which fixed app capability set the receiver uses, so
# auto preserves the established MF900 behavior and the other profiles remain
# explicit user selections.
OKIN_CST_VARIANT_SANCTUARY: Final = "cst_sanctuary"
OKIN_CST_VARIANT_RESIDENT: Final = "cst_resident"
OKIN_CST_VARIANT_AVIADA: Final = "cst_aviada"
OKIN_CST_VARIANT_BOB: Final = "cst_bob"
OKIN_CST_VARIANT_CONTEMPO: Final = "cst_contempo"
OKIN_CST_VARIANT_CAREFREE: Final = "cst_carefree"
OKIN_CST_VARIANT_CLARITY: Final = "cst_clarity"
OKIN_CST_VARIANT_MF900: Final = "cst_mf900"
OKIN_CST_VARIANT_SUPPORT: Final = "cst_support"
OKIN_CST_VARIANT_NECTAR_MOVE: Final = "cst_nectar_move"
OKIN_CST_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    # Each product is named by the app its accepted report identifies.
    OKIN_CST_VARIANT_SANCTUARY: "Jordan's Sanctuary - O app",
    OKIN_CST_VARIANT_RESIDENT: "Resident Adjustable Bed app (Rize Resident)",
    OKIN_CST_VARIANT_AVIADA: "Rize Aviada - O app",
    OKIN_CST_VARIANT_BOB: "POWER BOB ULTRA-O app",
    OKIN_CST_VARIANT_CONTEMPO: "Rize Contemporary III - O app",
    OKIN_CST_VARIANT_CAREFREE: "Carefree app",
    OKIN_CST_VARIANT_CLARITY: "Rize Clarity II - O app",
    OKIN_CST_VARIANT_MF900: "MFirm 900 - O / Mattress Firm 900 - O app",
    OKIN_CST_VARIANT_SUPPORT: "Support 挺你 科技調整床 app",
    OKIN_CST_VARIANT_NECTAR_MOVE: "Nectar Move",
}
OKIN_CST_THREE_MOTOR_VARIANTS: Final = frozenset(
    {
        VARIANT_AUTO,
        OKIN_CST_VARIANT_AVIADA,
        OKIN_CST_VARIANT_CONTEMPO,
        OKIN_CST_VARIANT_MF900,
        OKIN_CST_VARIANT_SUPPORT,
    }
)

# STAR25 controllers select their packet dialect from Device Information 0x2A29.
# StarCode is selected when the manufacturer text contains "star"; missing,
# unreadable, empty, or other values select the legacy CB25 packet family.
SLEEPYS_BOX25_VARIANT_STAR: Final = "box25_star"
SLEEPYS_BOX25_VARIANT_LEGACY: Final = "box25_legacy"
SLEEPYS_BOX25_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    SLEEPYS_BOX25_VARIANT_STAR: "Newer control box (StarCode)",
    SLEEPYS_BOX25_VARIANT_LEGACY: "Older control box (CB25)",
}

# Sleep Number side selection variants
SLEEP_NUMBER_VARIANT_LEFT: Final = "left"
SLEEP_NUMBER_VARIANT_RIGHT: Final = "right"
SLEEP_NUMBER_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    SLEEP_NUMBER_VARIANT_LEFT: "Left side",
    SLEEP_NUMBER_VARIANT_RIGHT: "Right side",
}

# Kaidi variants — all OEM apps use SEAT_* commands exclusively.
# BED_* constants from PLDataTrans.java are legacy/enterprise firmware and are
# NOT used by any consumer mobile app (Rize, Floyd, ISleep).
KAIDI_VARIANT_FLOYD: Final = "floyd"
KAIDI_VARIANT_SEAT_1: Final = "seat_1"
KAIDI_VARIANT_SEAT_2: Final = "seat_2"
KAIDI_VARIANT_SEAT_3: Final = "seat_3"
KAIDI_VARIANT_SEAT_1_2: Final = "seat_1_2"
KAIDI_VARIANTS: Final = {
    KAIDI_VARIANT_FLOYD: "Floyd Home (product 139)",
    VARIANT_AUTO: AUTOMATIC_LABEL,
    KAIDI_VARIANT_SEAT_1: "Seat 1 (single base)",
    KAIDI_VARIANT_SEAT_2: "Seat 2",
    KAIDI_VARIANT_SEAT_3: "Seat 3",
    KAIDI_VARIANT_SEAT_1_2: "Seat 1+2 (split/dual base)",
}

# The SmartBed app's receiver profiles.
# Source: com.okin.bedding.smartbedwifi model/device/*
SMARTBED_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    "standard": "Standard receiver",
    "cb": "CB receiver",
    "cb24": "CB24 control box",
    "cb27": "CB27 control box",
    "cb24_ab": "CB24AB control box",
    "cb1221": "CB1221 control box",
    "dacheng": "Dacheng control box",
    "cb27new": "CB27New control box",
    "headboard126": "Headboard 126",
    "headboard265": "Headboard 265",
}

# Keeson variants
KEESON_VARIANT_BASE: Final = "base"
KEESON_VARIANT_JSON: Final = "json"
KEESON_VARIANT_KSBT: Final = "ksbt"
KEESON_VARIANT_KSBT_CR: Final = "ksbt_cr"
KEESON_VARIANT_ERGOMOTION: Final = "ergomotion"
KEESON_VARIANT_ERGOMOTION_SYNC_MANCINI: Final = "ergomotion_sync_mancini"
KEESON_VARIANT_ERGOMOTION_SYNC_RIO_6: Final = "ergomotion_sync_rio_6"
ERGOMOTION_SYNC_CHOICES: Final = {
    KEESON_VARIANT_ERGOMOTION_SYNC_MANCINI: "Ergomotion Sync app: Mancini",
    KEESON_VARIANT_ERGOMOTION_SYNC_RIO_6: "Ergomotion Sync app: Rio 6.0",
}
KEESON_VARIANT_OKIN: Final = "okin"
KEESON_VARIANT_SINO: Final = "sino"
KEESON_VARIANT_PURPLE: Final = "purple"
KEESON_VARIANT_PURPLE_PREMIUM: Final = "purple_premium"
KEESON_VARIANT_PURPLE_PREMIUM_PLUS: Final = "purple_premium_plus"
PURPLE_SMART_BASE_CHOICES: Final = {
    KEESON_VARIANT_PURPLE_PREMIUM: "Purple Smart Base app: Premium",
    KEESON_VARIANT_PURPLE_PREMIUM_PLUS: "Purple Smart Base app: Premium Plus",
}
KEESON_VARIANT_KSBT04C: Final = "ksbt04c"
KEESON_VARIANT_SLEEP_HARMONY: Final = "sleep_harmony"
KEESON_VARIANT_ADJUSTABLE_LITE: Final = "adjustable_lite"
# Member's Mark Base Remote's MMKDT remote style (com.sfd.mm) for KSBT03C boxes:
# explicit, never auto-selected, since other apps' KSBT03C boxes have lumbar.
KEESON_VARIANT_MMKDT: Final = "mmkdt"
# Okin apps on the big-endian E5 frame (com.okin.simon / com.okin.healeverynight /
# com.okin.minghua.R): explicit, never auto-selected.
KEESON_VARIANT_SIMON_LI: Final = "simon_li"
KEESON_VARIANT_HEAL_EVERY_NIGHT: Final = "heal_every_night"
KEESON_VARIANT_OKIN_SEATING: Final = "okin_seating"
OKIN_APP_VARIANTS: Final = (
    KEESON_VARIANT_SIMON_LI,
    KEESON_VARIANT_HEAL_EVERY_NIGHT,
    KEESON_VARIANT_OKIN_SEATING,
)
# ORE SFM apps (com.ore.sfmc2bedsence / com.ore.sfm): explicit, never auto-selected.
KEESON_VARIANT_BEDSENSE_BASES: Final = "bedsense_bases"
KEESON_VARIANT_INNOVA: Final = "innova"
# Accepted ORE comfort-bed app profiles: explicit, never auto-selected.
KEESON_VARIANT_AVANTI_BASES: Final = "avanti_bases"
KEESON_VARIANT_OKIN_COMFORT_BED: Final = "okin_comfort_bed"
KEESON_VARIANT_COMFORTFURNITURE: Final = "comfortfurniture"
KEESON_VARIANT_ORE_ULTRAMATIC: Final = "ore_ultramatic"
KEESON_VARIANT_LEVA_SLEEP: Final = "leva_sleep"
ORE_GATT_ROUTE_SNAPSHOT_KEYS: Final = {
    KEESON_VARIANT_ORE_ULTRAMATIC: "ultramatic_route",
    KEESON_VARIANT_LEVA_SLEEP: "leva_sleep_route",
}
ORE_GATT_ROUTED_VARIANTS: Final = frozenset(ORE_GATT_ROUTE_SNAPSHOT_KEYS)
# ORE comfort-bed apps (com.ore.okincomfortbed code base): explicit, never auto-selected.
KEESON_VARIANT_AMERICANSTAR: Final = "americanstar"
KEESON_VARIANT_MAXCOIL_UNA: Final = "maxcoil_una"
KEESON_VARIANT_DYNASTY_BASES: Final = "dynasty_bases"
KEESON_VARIANT_SIALIY: Final = "sialiy"
# com.ore.jalon.cheersandroid: the two-motor ORE words with its own stops and reset.
KEESON_VARIANT_CHEERS_REMOTE: Final = "cheers_remote"
# Setup and every connection check these apps' writer on the live receiver.
ORE_CHECKED_VARIANTS: Final = (KEESON_VARIANT_SIALIY, KEESON_VARIANT_CHEERS_REMOTE)
ORE_COMFORT_BED_VARIANTS: Final = frozenset(
    {
        KEESON_VARIANT_MAXCOIL_UNA,
        KEESON_VARIANT_DYNASTY_BASES,
        KEESON_VARIANT_BEDSENSE_BASES,
        KEESON_VARIANT_AVANTI_BASES,
        KEESON_VARIANT_OKIN_COMFORT_BED,
        KEESON_VARIANT_COMFORTFURNITURE,
        *ORE_GATT_ROUTED_VARIANTS,
        KEESON_VARIANT_AMERICANSTAR,
        KEESON_VARIANT_SIALIY,
        KEESON_VARIANT_CHEERS_REMOTE,
    }
)
# Keeson's share of ``pairing.OFFLINE_CAPABILITY_SAFE_VARIANTS``: variants whose
# capabilities come only from stored config ("auto" detects its variant live).
OFFLINE_CAPABILITY_SAFE_KEESON_VARIANTS: Final = (
    (ORE_COMFORT_BED_VARIANTS - ORE_GATT_ROUTED_VARIANTS)
    | {KEESON_VARIANT_INNOVA, KEESON_VARIANT_ERGOMOTION, KEESON_VARIANT_OKIN}
    | frozenset(OKIN_APP_VARIANTS)
)
# Restonic BT Remote (com.keeson.restonicBT): the app's user-selected remote style.
KEESON_VARIANT_RESTONIC_A: Final = "restonic_a"
KEESON_VARIANT_RESTONIC_B: Final = "restonic_b"
KEESON_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    KEESON_VARIANT_BASE: "Member's Mark base (BaseI4 / BaseI5)",
    KEESON_VARIANT_JSON: "Juna, Linx or Ergo Health base",
    KEESON_VARIANT_KSBT: "KSBT receiver (some Ergomotion Sync beds)",
    KEESON_VARIANT_KSBT_CR: "KSBT03CR receiver",
    KEESON_VARIANT_KSBT04C: "KSBT04C receiver",
    **ERGOMOTION_SYNC_CHOICES,
    KEESON_VARIANT_SLEEP_HARMONY: "Sleep Harmony app",
    KEESON_VARIANT_ADJUSTABLE_LITE: "Adjustable Lite app",
    KEESON_VARIANT_MMKDT: "Member's Mark app, MMKDT remote (KSBT03C, pillow tilt)",
    KEESON_VARIANT_SIMON_LI: "Simon Li app (chair / love seat / sofa)",
    KEESON_VARIANT_HEAL_EVERY_NIGHT: "Heal Every Night app",
    KEESON_VARIANT_OKIN_SEATING: "OKIN-Seating app",
    KEESON_VARIANT_AVANTI_BASES: "Avanti Bases app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_OKIN_COMFORT_BED: "OKIN Comfort Bed app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_COMFORTFURNITURE: "ComfortFurniture app (bedding only)",
    KEESON_VARIANT_ORE_ULTRAMATIC: "ORE Ultramatic app (2M / 3M / 4M; automatic GATT route)",
    KEESON_VARIANT_LEVA_SLEEP: "Leva Sleep app (2M / 3M / 4M; automatic GATT route)",
    KEESON_VARIANT_AMERICANSTAR: "AMERICANSTAR app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_BEDSENSE_BASES: "Bedsense Bases app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_INNOVA: "INNOVA app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_MAXCOIL_UNA: "MaxCoil Una app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_DYNASTY_BASES: "Dynasty Bases app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_SIALIY: "SIALIY app (2M / 3M / 4M motor count)",
    KEESON_VARIANT_CHEERS_REMOTE: "芝华仕 app (CHEERS Bluetooth Bed Remote)",
    KEESON_VARIANT_RESTONIC_A: "Restonic BT app, remote A (6 buttons)",
    KEESON_VARIANT_RESTONIC_B: "Restonic BT app, remote B (10 buttons)",
    KEESON_VARIANT_ERGOMOTION: "Ergomotion base (reports positions)",
    KEESON_VARIANT_OKIN: "OKIN 13 or 15 series control box",
    KEESON_VARIANT_SINO: "BetterLiving base (Sino)",
    KEESON_VARIANT_PURPLE: "Purple Smart Base (legacy automatic layout)",
    **PURPLE_SMART_BASE_CHOICES,
}

# The models of the automatic Leggett & Platt setup. It finds Gen2 or MlRM
# when it connects; before schema 5.11 an entry could also save one.
LEGGETT_VARIANT_GEN2: Final = "gen2"
LEGGETT_VARIANT_OKIN: Final = "okin"
LEGGETT_VARIANT_MLRM: Final = "mlrm"


# The cadence an Okin 13 or 15 series receiver ran with as the okin_ffe bed
# type. Its setup answer and the 5.14 migration keep it on keeson:okin, whose
# own default is Keeson's.
OKIN_RECEIVER_PULSE_DEFAULTS: Final = (7, 150)

ADAPTIQ_VARIANT_V2: Final = "v2"

# Detection signals that name the variant of the bed type they detected.
VARIANT_SIGNALS: Final = {
    **{f"name:smartoffice_{variant}": (BED_TYPE_SMARTOFFICE, variant)
       for variant in ("dot_desk", "desk_bt", "topsky", "topsky_73p", "dot_tv")},
    "service:adaptiq_v2": (BED_TYPE_ADAPTIQ, ADAPTIQ_VARIANT_V2),
    "name:ergomotion": (BED_TYPE_KEESON, KEESON_VARIANT_ERGOMOTION),
    "name:okin_ffe": (BED_TYPE_KEESON, KEESON_VARIANT_OKIN),
    "name:stagehands_ceily": (BED_TYPE_STAGEHANDS, "ceily"),
    "name:stagehands_wally": (BED_TYPE_STAGEHANDS, "wally"),
    "service_data:ergobq_bed": (BED_TYPE_ERGOBQ, ERGOBQ_VARIANT_1_9),
}

# Bed types schema 5.14 saves as the bed type and variant that built the same
# controller. The migration steps before it still meet them.
FOLDED_BED_TYPES: Final[dict[str, tuple[str, str | None]]] = {
    "ergomotion": (BED_TYPE_KEESON, KEESON_VARIANT_ERGOMOTION),
    "okin_ffe": (BED_TYPE_KEESON, KEESON_VARIANT_OKIN),
    "comfort_motion": (BED_TYPE_JIECANG, None),
}


def resolve_folded_route(bed_type: str, protocol_variant: str | None) -> tuple[str, str | None]:
    """Return the bed type and variant a saved route runs, after schema 5.14's fold."""
    if (folded := FOLDED_BED_TYPES.get(bed_type)) is None:
        return bed_type, protocol_variant
    target, variant = folded
    return target, protocol_variant if variant is None else variant


@overload
def resolve_explicit_bed_type(bed_type: str, protocol_variant: str | None) -> str: ...


@overload
def resolve_explicit_bed_type(bed_type: None, protocol_variant: str | None) -> None: ...


def resolve_explicit_bed_type(bed_type: str | None, protocol_variant: str | None) -> str | None:
    """Return the bed type a saved bed type and model run.

    A bed type 4.x saved under a brand runs its Okin receiver route. The
    automatic ``leggett_platt`` setup runs the model its connection found:
    leggett_wilinke (mlrm) or leggett_gen2 (gen2). Before schema 5.11 an entry
    could save that model, or okin for leggett_okin, and the migration steps
    before it still meet those. Without a model the bed type is returned
    unchanged: only a live connection finds it.
    """
    if bed_type in RETIRED_BED_TYPES:
        return RETIRED_BED_TYPES[bed_type]
    if bed_type == BED_TYPE_LEGGETT_PLATT:
        if protocol_variant == LEGGETT_VARIANT_MLRM:
            return BED_TYPE_LEGGETT_WILINKE
        if protocol_variant == LEGGETT_VARIANT_OKIN:
            return BED_TYPE_LEGGETT_OKIN
        if protocol_variant == LEGGETT_VARIANT_GEN2:
            return BED_TYPE_LEGGETT_GEN2
    return bed_type


# Richmat protocol variants (auto-detected, but can be overridden)
RICHMAT_VARIANT_NORDIC: Final = "nordic"
RICHMAT_VARIANT_WILINKE: Final = "wilinke"
RICHMAT_VARIANT_PREFIX55: Final = "prefix55"
RICHMAT_VARIANT_PREFIXAA: Final = "prefixaa"
RICHMAT_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    RICHMAT_VARIANT_NORDIC: "Nordic receiver",
    RICHMAT_VARIANT_WILINKE: "WiLinke receiver",
    RICHMAT_VARIANT_PREFIX55: "Other receiver, type A",
    RICHMAT_VARIANT_PREFIXAA: "Other receiver, type B",
}


# Richmat feature flags for remote-based feature detection
# Reference: https://github.com/richardhopton/smartbed-mqtt/blob/main/src/Richmat/Features.ts
class RichmatFeatures(IntFlag):
    """Feature flags for Richmat beds based on remote code."""

    NONE = 0

    # Presets
    PRESET_FLAT = 1 << 0
    PRESET_ANTI_SNORE = 1 << 1
    PRESET_LOUNGE = 1 << 2
    PRESET_MEMORY_1 = 1 << 3
    PRESET_MEMORY_2 = 1 << 4
    PRESET_TV = 1 << 5
    PRESET_ZERO_G = 1 << 6

    # Program (save to memory)
    PROGRAM_ANTI_SNORE = 1 << 7
    PROGRAM_LOUNGE = 1 << 8
    PROGRAM_MEMORY_1 = 1 << 9
    PROGRAM_MEMORY_2 = 1 << 10
    PROGRAM_TV = 1 << 11
    PROGRAM_ZERO_G = 1 << 12

    # Lights
    UNDER_BED_LIGHTS = 1 << 13

    # Massage
    MASSAGE_HEAD_STEP = 1 << 14
    MASSAGE_FOOT_STEP = 1 << 15
    MASSAGE_MODE = 1 << 16
    MASSAGE_TOGGLE = 1 << 17

    # Motors
    MOTOR_HEAD = 1 << 18
    MOTOR_FEET = 1 << 19
    MOTOR_PILLOW = 1 << 20
    MOTOR_LUMBAR = 1 << 21

    # Memory 3 (extended)
    PRESET_MEMORY_3 = 1 << 22
    PROGRAM_MEMORY_3 = 1 << 23


# Richmat remote codes and their supported features
# Reference: https://github.com/richardhopton/smartbed-mqtt/blob/main/src/Richmat/remoteFeatures.ts
RICHMAT_REMOTE_AUTO: Final = "auto"
RICHMAT_REMOTE_AZRN: Final = "AZRN"
RICHMAT_REMOTE_BURM: Final = "BURM"
RICHMAT_REMOTE_BVRM: Final = "BVRM"
RICHMAT_REMOTE_VIRM: Final = "VIRM"
RICHMAT_REMOTE_V1RM: Final = "V1RM"
RICHMAT_REMOTE_W6RM: Final = "W6RM"
RICHMAT_REMOTE_X1RM: Final = "X1RM"
RICHMAT_REMOTE_ZR10: Final = "ZR10"
RICHMAT_REMOTE_ZR60: Final = "ZR60"
RICHMAT_REMOTE_I7RM: Final = "I7RM"
RICHMAT_REMOTE_190_0055: Final = "190-0055"
RICHMAT_REMOTE_BT6500: Final = "BT6500"
RICHMAT_REMOTE_LP_QRRM: Final = "LP-QRRM"
# Printed and QR-encoded on the HJH89 handset of a QRRM receiver (#695). The
# features come from the generated table; the Revive Control, Blvd Home and
# HARMONY catalogs define the same GGRM controls.
RICHMAT_REMOTE_GGRM: Final = "GGRM"

# Richmat WiLinke stop-byte compatibility.
# Most Richmat remotes use END=0x6E, but some devices require 0x5E to stop
# movement: QRRM remotes and BedTech BT6500 beds (issue #194).
RICHMAT_WILINKE_STOP_COMPAT_REMOTE_CODES: Final[frozenset[str]] = frozenset({"qrrm", "bt6500"})

# Richmat remotes confirmed to move head and feet as one combined step
# (0x29/0x2A). Confirmed on two WLT / WLT825X_H35_S beds running the TWRM
# profile (PR #552). Other remote surfaces are not assumed to have this
# button, so add codes here as they are confirmed.
RICHMAT_COMBINED_HEAD_FEET_REMOTE_CODES: Final[frozenset[str]] = frozenset({"twrm"})

# Display names for remote selection
RICHMAT_REMOTES: Final = {
    RICHMAT_REMOTE_AUTO: AUTOMATIC_LABEL,
    RICHMAT_REMOTE_AZRN: "AZRN (Head, Pillow, Feet)",
    RICHMAT_REMOTE_BT6500: "BT6500 (Head, Feet, Pillow, Lumbar, M1/M2, ZG, Anti-snore, TV, Lights)",
    RICHMAT_REMOTE_BURM: "BURM (Head, Feet, Massage, Lights)",
    RICHMAT_REMOTE_BVRM: "BVRM (Head, Feet, Massage)",
    RICHMAT_REMOTE_GGRM: "GGRM / HJH89 (Head, Feet, Pillow, Lumbar, M1, ZG, Anti-snore, Lights, Massage)",
    RICHMAT_REMOTE_VIRM: "VIRM (Head, Feet, Pillow, Lumbar, Massage, Lights)",
    RICHMAT_REMOTE_V1RM: "V1RM (Head, Feet)",
    RICHMAT_REMOTE_W6RM: "W6RM (Head, Feet, Massage, Lights)",
    RICHMAT_REMOTE_X1RM: "X1RM (Head, Feet)",
    RICHMAT_REMOTE_ZR10: "ZR10 (Head, Feet, Lights)",
    RICHMAT_REMOTE_ZR60: "ZR60 (Head, Feet, Lights)",
    RICHMAT_REMOTE_I7RM: "I7RM / HJH85 / Sleep Function 2.0 (Head, Feet, Pillow, Lumbar, Massage, Lights)",
    RICHMAT_REMOTE_190_0055: "190-0055 (Head, Pillow, Feet, Massage, Lights)",
    RICHMAT_REMOTE_LP_QRRM: "L&P QRRM (Head, Feet, Flat, Zero G, Custom 1/2)",
}

# Feature sets for each remote code
_F = RichmatFeatures  # Shorthand for readability
RICHMAT_REMOTE_FEATURES: Final = {
    RICHMAT_REMOTE_AUTO: (
        # All features enabled for auto mode
        _F.PRESET_FLAT
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_LOUNGE
        | _F.PRESET_MEMORY_1
        | _F.PRESET_MEMORY_2
        | _F.PRESET_TV
        | _F.PRESET_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_LOUNGE
        | _F.PROGRAM_MEMORY_1
        | _F.PROGRAM_MEMORY_2
        | _F.PROGRAM_TV
        | _F.PROGRAM_ZERO_G
        | _F.UNDER_BED_LIGHTS
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
        | _F.MOTOR_PILLOW
        | _F.MOTOR_LUMBAR
    ),
    RICHMAT_REMOTE_AZRN: (
        _F.PRESET_FLAT
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PRESET_MEMORY_2
        | _F.PRESET_TV
        | _F.PRESET_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_LOUNGE
        | _F.PROGRAM_MEMORY_1
        | _F.PROGRAM_TV
        | _F.PROGRAM_ZERO_G
        | _F.MOTOR_HEAD
        | _F.MOTOR_PILLOW
        | _F.MOTOR_FEET
    ),
    # BedTech BT6500 support bundle (#194) shows a QRRM-family bed with
    # head/feet/pillow/lumbar controls plus M1/M2, TV, zero gravity,
    # anti-snore, under-bed lights, and massage.
    RICHMAT_REMOTE_BT6500: (
        _F.PRESET_FLAT
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PRESET_MEMORY_2
        | _F.PRESET_TV
        | _F.PRESET_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.PROGRAM_MEMORY_2
        | _F.PROGRAM_TV
        | _F.PROGRAM_ZERO_G
        | _F.UNDER_BED_LIGHTS
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
        | _F.MOTOR_PILLOW
        | _F.MOTOR_LUMBAR
    ),
    # L&P QRRM surface reported in #504. Current L&P and Richmat apps keep the
    # generic QRRM profile empty until the user selects a physical remote, so
    # keep this explicit instead of exposing these presets on every QRRM bed.
    RICHMAT_REMOTE_LP_QRRM: (
        _F.PRESET_FLAT
        | _F.PRESET_MEMORY_1
        | _F.PRESET_MEMORY_2
        | _F.PRESET_ZERO_G
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    RICHMAT_REMOTE_BURM: (
        _F.PRESET_FLAT
        | _F.PRESET_MEMORY_1
        | _F.PRESET_MEMORY_2
        | _F.PRESET_TV
        | _F.PRESET_ZERO_G
        | _F.PROGRAM_LOUNGE
        | _F.PROGRAM_MEMORY_1
        | _F.PROGRAM_MEMORY_2
        | _F.PROGRAM_TV
        | _F.UNDER_BED_LIGHTS
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    RICHMAT_REMOTE_BVRM: (
        _F.PRESET_FLAT
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PRESET_MEMORY_2
        | _F.PRESET_TV
        | _F.PRESET_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.PROGRAM_MEMORY_2
        | _F.PROGRAM_TV
        | _F.PROGRAM_ZERO_G
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    RICHMAT_REMOTE_VIRM: (
        _F.PRESET_FLAT
        | _F.PRESET_ZERO_G
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PROGRAM_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.UNDER_BED_LIGHTS
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
        | _F.MOTOR_PILLOW
        | _F.MOTOR_LUMBAR
    ),
    RICHMAT_REMOTE_V1RM: (
        _F.PRESET_FLAT
        | _F.PRESET_ZERO_G
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PROGRAM_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    RICHMAT_REMOTE_W6RM: (
        _F.PRESET_FLAT
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_LOUNGE
        | _F.PRESET_MEMORY_1
        | _F.PRESET_MEMORY_2
        | _F.PRESET_TV
        | _F.PRESET_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_LOUNGE
        | _F.PROGRAM_MEMORY_1
        | _F.PROGRAM_MEMORY_2
        | _F.PROGRAM_TV
        | _F.PROGRAM_ZERO_G
        | _F.UNDER_BED_LIGHTS
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    RICHMAT_REMOTE_X1RM: (
        _F.PRESET_FLAT
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_ZERO_G
        | _F.PRESET_MEMORY_1
        | _F.PROGRAM_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    RICHMAT_REMOTE_ZR10: (
        _F.PRESET_FLAT
        | _F.PRESET_ZERO_G
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PROGRAM_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.UNDER_BED_LIGHTS
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    RICHMAT_REMOTE_ZR60: (
        _F.PRESET_FLAT
        | _F.PRESET_ZERO_G
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PROGRAM_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.UNDER_BED_LIGHTS
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
    ),
    # I7RM - same features as VIRM (full-featured remote)
    RICHMAT_REMOTE_I7RM: (
        _F.PRESET_FLAT
        | _F.PRESET_ZERO_G
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PROGRAM_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.UNDER_BED_LIGHTS
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_FEET
        | _F.MOTOR_PILLOW
        | _F.MOTOR_LUMBAR
    ),
    # 190-0055 - Has Pillow but NOT Lumbar
    RICHMAT_REMOTE_190_0055: (
        _F.PRESET_FLAT
        | _F.PRESET_ZERO_G
        | _F.PRESET_ANTI_SNORE
        | _F.PRESET_MEMORY_1
        | _F.PROGRAM_ZERO_G
        | _F.PROGRAM_ANTI_SNORE
        | _F.PROGRAM_MEMORY_1
        | _F.UNDER_BED_LIGHTS
        | _F.MASSAGE_HEAD_STEP
        | _F.MASSAGE_FOOT_STEP
        | _F.MASSAGE_MODE
        | _F.MASSAGE_TOGGLE
        | _F.MOTOR_HEAD
        | _F.MOTOR_PILLOW
        | _F.MOTOR_FEET
    ),
}

# Some Richmat OEM apps discover a generic QRRM name, then ask the user to pick
# the actual product profile. Use entry/device names to recover those
# model-specific surfaces when we have enough context.
RICHMAT_MODEL_REMOTE_ALIASES: Final[dict[str, str]] = {
    "bt2000": "a7rm",
    "bt2500": "t3rm",
    "bt3000fh": "ufrm",
    "bt3000": "ufrm",
    "bt4000": "vcrm",
    "bt6500": RICHMAT_REMOTE_BT6500.lower(),
    "bt7000": "u5rm",
}


def resolve_richmat_remote_code(
    remote_code: str | None,
    *,
    entry_title: str | None = None,
    configured_name: str | None = None,
    device_name: str | None = None,
) -> str:
    """Resolve a Richmat remote code using config and model-specific aliases.

    QRRM does not identify a concrete remote surface. If the config or device
    title includes a known retail model (for example "BedTech BT6500"), prefer
    that model-specific surface over the generic QRRM feature map.
    """
    normalized = (remote_code or RICHMAT_REMOTE_AUTO).lower()
    if normalized not in {"", RICHMAT_REMOTE_AUTO, "qrrm"}:
        return normalized

    haystack = " ".join(
        part.lower() for part in (entry_title, configured_name, device_name) if part
    )
    if not haystack:
        return normalized or RICHMAT_REMOTE_AUTO

    for model, resolved_remote in sorted(
        RICHMAT_MODEL_REMOTE_ALIASES.items(),
        key=lambda item: len(item[0]),
        reverse=True,
    ):
        if model in haystack:
            return resolved_remote

    return normalized or RICHMAT_REMOTE_AUTO


def richmat_remote_has_combined_head_feet(remote_code: str) -> bool:
    """Return True when this remote is known to drive head and feet as one step.

    The combined command pair (0x29/0x2A) is not on every Richmat remote, and
    the head and feet motor flags do not tell us whether a given surface has
    it, so remotes are listed only once confirmed. Unlike other Richmat
    capabilities, "auto" does not enable this one: it is the default whenever
    detection cannot name the remote, so it would put the control on beds that
    may not move both axes at all.

    Args:
        remote_code: The remote code (e.g., "twrm", "qrrm"), case-insensitive.
    """
    return (remote_code or "").lower() in RICHMAT_COMBINED_HEAD_FEET_REMOTE_CODES


def get_richmat_motor_count(features: RichmatFeatures) -> int:
    """Get motor count from Richmat feature flags.

    Richmat beds use `motor_count` for the primary head/feet axes only.
    Accessory actuators such as pillow and lumbar are exposed as dedicated
    entities, not as extra back/head or legs/feet slots.

    Returns:
        Motor count (0-2), minimum 2 for practical use.
    """
    count = 0
    if features & RichmatFeatures.MOTOR_HEAD:
        count += 1
    if features & RichmatFeatures.MOTOR_FEET:
        count += 1
    # Minimum 2 motors for practical use (head + feet is the baseline)
    return max(count, 2)


# Octo variants
OCTO_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    OCTO_VARIANT_STANDARD: "Standard Octo (most common)",
    OCTO_VARIANT_STAR2: "Octo Remote Star2",
}

# Richmat command protocols (how command bytes are encoded - used internally)
RICHMAT_PROTOCOL_WILINKE: Final = "wilinke"  # [110, 1, 0, cmd, cmd+111]
RICHMAT_PROTOCOL_SINGLE: Final = "single"  # [cmd]
RICHMAT_PROTOCOL_PREFIX55: Final = "prefix55"  # [0x55, 1, 0, cmd, (cmd+0x56)&0xFF]
RICHMAT_PROTOCOL_PREFIXAA: Final = "prefixaa"  # [0xAA, 1, 0, cmd, (cmd+0xAB)&0xFF]

# Okimat remote code variants (generated; keyed by the printed remote code).
# Source of truth: DewertOkin FurniMove handset backend + bundled
# handsetlist.csv capability flags. Drives OKIN_UUID_REMOTES in
# beds/okin_uuid/controller.py; regenerate via tools/okin_remotes/.
OKIMAT_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    "62211": "62211 - RF (Head/Back/Legs, 4 Mem)",
    "62612": "62612 - RF (Head/Back/Legs/Feet, 4 Mem)",
    "63293": "63293 - RF (Back/Legs)",
    "63338": "63338 - RF (Back/Legs)",
    "63365": "63365 - RF (Head/Back/Legs, 4 Mem)",
    "65418": "65418 - RF (Head/Back/Legs, 4 Mem)",
    "65433": "65433 - RF (Back/Legs, 4 Mem)",
    "65567": "65567 - RF (Head/Back/Legs/Feet, 4 Mem, Massage)",
    "68036": "68036 - RF-SYSTEM/SW/6/1476/2400MHZ (Back/Legs)",
    "71852": "71852 - SET (Back/Legs)",
    "71853": "71853 - REMOTE (Back/Legs)",
    "73591": "73591 - REMOTE (Back/Legs)",
    "73593": "73593 - SET (Back/Legs)",
    "74130": "74130 - REMOTE (Head)",
    "74131": "74131 - SET (Head)",
    "75225": "75225 - RF-SYSTEM/SW/ST/6/1476/2400MHZ (Back/Legs)",
    "75267": "75267 - REMOTE (Back/Legs)",
    "75268": "75268 - SET (Back/Legs)",
    "76208": "76208 - RF (Back/Legs, 4 Mem, Massage)",
    "76688": "76688 - RFS-ELLIPSE/SW-SW-06-1844/-/-/-/02 (Back/Legs)",
    "76691": "76691 - RFS-ELLIPSE/SW-SW-09-1845/-/-/M/02 (Back/Legs, 1 Mem)",
    "77008": "77008 - RF (Back/Legs)",
    "77010": "77010 - RF (Back/Legs)",
    "77011": "77011 - RF (Back/Legs)",
    "77560": "77560 - REMOTE (Back/Legs)",
    "77561": "77561 - SET (Back/Legs)",
    "77839": "77839 - RF-TOUCH/BRW/BK/16/1867/L (Back/Legs, 4 Mem)",
    "77991": "77991 - RF-TOUCH/BRW/BK/16/1867/L (Back/Legs, 4 Mem)",
    "77994": "77994 - RF-TOUCH/BRW/BK/20/1868/L (Head/Back/Legs/Feet, 4 Mem)",
    "77995": "77995 - RF-TOUCH/BRW/BK/18/1869/L (Back/Legs/Feet, 4 Mem)",
    "77996": "77996 - RF-TOUCH/BK/BRW/18/1870/03 (Head/Back/Legs, 4 Mem)",
    "78031": "78031 - REMOTE (Back/Legs)",
    "78033": "78033 - SET (Back/Legs)",
    "78080": "78080 - RF-TOUCH/BRW/BK/16/1889/L (Back/Legs, 4 Mem)",
    "78081": "78081 - RF-TOUCH/BRW/BK/16/1889/L (Back/Legs, 4 Mem)",
    "78102": "78102 - RF-TOUCH/BRW/BK/18/1892/L (Head/Back/Legs, 4 Mem)",
    "78103": "78103 - RF-TOUCH/BRW/BK/20/1890/L (Head/Back/Legs/Feet, 4 Mem)",
    "78105": "78105 - RF-TOUCH/BRW/BK/16/1893/L (Back/Legs, 4 Mem)",
    "78109": "78109 - RF-TOUCH/BRW/BK/18/1891/L (Back/Legs/Feet, 4 Mem)",
    "78110": "78110 - RF-TOUCH/BRW/BK/18/1894/L (Head/Back/Legs, 4 Mem)",
    "78111": "78111 - RF-TOUCH/BRW/BK/20/1895/L (Head/Back/Legs/Feet, 4 Mem)",
    "78237": "78237 - REMOTE (Back/Legs)",
    "78238": "78238 - SET (Back/Legs)",
    "78281": "78281 - REMOTE (Back/Legs)",
    "78283": "78283 - SET (Back/Legs)",
    "78375": "78375 - RFS-ELLIPSE/WS-SW-06-1844/-/-/-/02 (Back/Legs)",
    "78378": "78378 - RFS-ELLIPSE/WA-SW-06-1844/-/-/-/02 (Back/Legs)",
    "78379": "78379 - RFS-ELLIPSE/WS-SW-09-1845/-/-/M/02 (Back/Legs, 1 Mem)",
    "78381": "78381 - RFS-ELLIPSE/WA-SW-09-1845/-/-/M/02 (Back/Legs, 1 Mem)",
    "78386": "78386 - RFS-ELLIPSE/WA-SW-06-1902/-/-/-/02 (Back/Legs)",
    "78737": "78737 - RF-TOUCH/BRW/BK/21/1899/L (Head/Back/Legs, 4 Mem)",
    "78773": "78773 - RF-TOUCH/BRW/BK/19/1896 (Head/Back/Legs/Feet, 3 Mem)",
    "78785": "78785 - RF-TOUCH/BRW/BK/19/1897 (Head/Back/Legs/Feet, 3 Mem)",
    "78791": "78791 - RF-TOUCH/BRW/BK/19/1898/L (Head/Back/Legs/Feet, 3 Mem)",
    "78847": "78847 - RF-TOUCH/BRW/BK/14/1923 (Back/Legs, 2 Mem)",
    "78854": "78854 - RF-TOUCH/BRW/BK/14/1924/L (Back/Legs, 2 Mem)",
    "78860": "78860 - RF-TOUCH/BRW/BK/14/1925/L (Back/Legs, 2 Mem)",
    "80027": "80027 - RF-TOUCH/BK/BK/14/1923 (Back/Legs, 2 Mem)",
    "80035": "80035 - RF-TOUCH/BK/BK/19/1896 (Head/Back/Legs/Feet, 3 Mem)",
    "80036": "80036 - RF-TOUCH/BK/BK/17/1965 (Back/Legs/Feet, 3 Mem)",
    "80354": "80354 - REMOTE (Back/Legs)",
    "80355": "80355 - SET (Back/Legs)",
    "80358": "80358 - REMOTE (Head)",
    "80360": "80360 - SET (Head)",
    "80593": "80593 - RF-TOUCH/BRW/BK/8/1952/L (Back/Legs)",
    "80595": "80595 - RF-TOUCH/BRW/BK/8/1954/L (Back/Legs)",
    "80597": "80597 - RF-TOUCH/BRW/BK/8/1953/L (Back/Legs)",
    "80599": "80599 - RFS-ELLIPSE/SW-SW-06-1844/-/-/-/02 (Back/Legs)",
    "80601": "80601 - RFS-ELLIPSE/SW-SW-09-1845/-/-/M/02 (Back/Legs, 1 Mem)",
    "80602": "80602 - RFS-ELLIPSE/WA-SW-06-1902/-/-/-/02 (Back/Legs)",
    "80603": "80603 - RFS-ELLIPSE/WS-SW-09-1845/-/-/M/02 (Back/Legs, 1 Mem)",
    "80604": "80604 - RFS-ELLIPSE/WA-SW-09-1845/-/-/M/02 (Back/Legs, 1 Mem)",
    "80608": "80608 - RFS-ELLIPSE/WA-SW-06-1844/-/-/-/02 (Back/Legs)",
    "80616": "80616 - RFS-ELLIPSE/WS-SW-06-1844/-/-/-/02 (Back/Legs)",
    "80673": "80673 - REMOTE (Back/Legs)",
    "80674": "80674 - REMOTE (Back/Legs)",
    "80675": "80675 - REMOTE (Back/Legs)",
    "80676": "80676 - SET (Back/Legs)",
    "80683": "80683 - SET (Back/Legs)",
    "80685": "80685 - SET (Back/Legs)",
    "80714": "80714 - SET (Back/Legs)",
    "80716": "80716 - REMOTE (Back/Legs)",
    "80903": "80903 - RF-TOUCH/BK/BK/14/2009 (Back/Legs, 2 Mem)",
    "81183": "81183 - RF-TOUCH/BRW/BK/8/1952/L (Back/Legs)",
    "81185": "81185 - RF-TOUCH/BRW/BK/16/1867/L (Back/Legs, 4 Mem)",
    "81186": "81186 - RF-TOUCH/BRW/BK/8/1954/L (Back/Legs)",
    "81187": "81187 - RF-TOUCH/BRW/BK/18/1870/L (Head/Back/Legs, 4 Mem)",
    "81191": "81191 - RF-TOUCH/BRW/BK/20/1868/L (Head/Back/Legs/Feet, 4 Mem)",
    "81192": "81192 - RF-TOUCH/BRW/BK/18/1894/L (Head/Back/Legs, 4 Mem)",
    "81193": "81193 - RF-TOUCH/BRW/BK/18/1869/L (Back/Legs/Feet, 4 Mem)",
    "81194": "81194 - RF-TOUCH/BRW/BK/8/1953/L (Back/Legs)",
    "81196": "81196 - RF-TOUCH/BRW/BK/16/1889/L (Back/Legs, 4 Mem)",
    "81197": "81197 - RF-TOUCH/BRW/BK/20/1890/L (Head/Back/Legs/Feet, 4 Mem)",
    "81202": "81202 - RF-TOUCH/BRW/BK/18/1892/L (Head/Back/Legs, 4 Mem)",
    "81204": "81204 - RF-TOUCH/BRW/BK/18/1891/L (Back/Legs/Feet, 4 Mem)",
    "81205": "81205 - RF-TOUCH/BRW/BK/20/1895/L (Head/Back/Legs/Feet, 4 Mem)",
    "81611": "81611 - REMOTE (Back/Legs)",
    "81613": "81613 - SET (Back/Legs)",
    "81619": "81619 - REMOTE (Back)",
    "81620": "81620 - SET (Head)",
    "82292": "82292 - RF-TOUCH/BRW/BK/14/2006 (Back/Legs, 2 Mem)",
    "82295": "82295 - RF-TOUCH/BRW/BK/19/2004 (Head/Back/Legs/Feet, 3 Mem)",
    "82417": "82417 - RF-TOPLINE (Back/Legs)",
    "82418": "82418 - RF-TOPLINE (Back/Legs, 2 Mem)",
    "82620": "82620 - RF-TOPLINE (Back/Legs)",
    "82634": "82634 - RF-TOPLINE (Head/Back/Legs)",
    "82635": "82635 - RF-TOPLINE (Head/Back/Legs)",
    "82755": "82755 - RF-TOPLINE (Head)",
    "82757": "82757 - RF-TOPLINE (Back/Legs)",
    "82760": "82760 - RF-TOPLINE (Back/Legs)",
    "82764": "82764 - RF-TOPLINE (Back/Legs)",
    "82767": "82767 - RF-TOPLINE (Back/Legs)",
    "82770": "82770 - RF-TOPLINE (Back/Legs)",
    "82785": "82785 - RF-TOPLINE (Head/Back/Legs)",
    "82786": "82786 - RF-TOPLINE (Head/Back/Legs)",
    "82790": "82790 - RF-TOPLINE (Head/Back/Legs)",
    "82794": "82794 - RF-TOPLINE (Head/Back/Legs/Feet)",
    "82795": "82795 - RF-TOPLINE (Head/Back/Legs/Feet)",
    "82796": "82796 - RF-TOPLINE (Head/Back/Legs/Feet)",
    "82797": "82797 - RF-TOPLINE (Head/Back/Legs/Feet)",
    "82799": "82799 - RF-TOPLINE (Head/Back/Legs/Feet)",
    "83060": "83060 - RF-TOUCH/BRW/BK/14/2182/L (Back/Legs, 2 Mem)",
    "83126": "83126 - RF-TOUCH/BRW/BK/19/2114 (Back/Legs, 3 Mem, Massage)",
    "83219": "83219 - RF-TOUCH/BRW/BK/24/2068/- (Head/Back/Legs/Feet, 3 Mem, Massage)",
    "83358": "83358 - RF-TOPLINE (Back/Legs)",
    "83462": "83462 - SET (Back/Legs)",
    "83489": "83489 - RF-TOPLINE (Back/Legs)",
    "83603": "83603 - SET (Back/Legs)",
    "84148": "84148 - REMOTE (Back/Legs)",
    "84149": "84149 - SET (Back/Legs)",
    "84150": "84150 - REMOTE (Back/Legs)",
    "84151": "84151 - SET (Back/Legs)",
    "84173": "84173 - RF-TOUCH/BRW/BK/23/2126 (Head/Back/Legs/Feet, 3 Mem, Massage)",
    "84562": "84562 - RF-ECO (Back/Legs)",
    "84563": "84563 - RF-ECO (Back/Legs)",
    "84564": "84564 - RF-ECO (Head/Back/Legs)",
    "84582": "84582 - RF-ECO (Head)",
    "84762": "84762 - HS-IPROXX (Back/Legs)",
    "84931": "84931 - RF-TOPLINE/07/AL/BK/L (Back/Legs)",
    "84963": "84963 - RF-TOPLINE/07/BK/BK/L (Back/Legs)",
    "85057": "85057 - RF-TOPLINE/11/AL/BK/L (Head/Back/Legs/Feet, 4 Mem)",
    "85058": "85058 - RF-TOPLINE/11/AL/BK/L (Back/Legs, 2 Mem)",
    "85124": "85124 - RF-LITE/06/BK/BK (Back/Legs)",
    "85126": "85126 - SET (Back/Legs)",
    "85281": "85281 - RF-FREE-ELEC (Head/Back/Legs/Feet, 4 Mem)",
    "86432": "86432 - RF-STYLE (Back/Legs, 2 Mem)",
    "88875": "88875 - RF-LITELINE/07/ (Back/Legs)",
    "88877": "88877 - RF-LITELINE/07/ (Back/Legs)",
    "89137": "89137 - RF-LITELINE/07/ (Back/Legs)",
    "89138": "89138 - RF-LITELINE/07/ (Back/Legs)",
    "89139": "89139 - RF-LITELINE/07/ (Back/Legs)",
    "89424": "89424 - RF (Back/Legs)",
    "89441": "89441 - RF-FREE-ELEC (Back/Legs, 4 Mem)",
    "89448": "89448 - RF-FREE-ELEC (Back/Legs/Feet, 4 Mem)",
    "89476": "89476 - RF-TOPLINE/11/AL/BK (Head/Back/Legs/Feet, 4 Mem)",
    "89545": "89545 - RF-TOPLINE/11/AL/BK (Back/Legs, 2 Mem)",
    "89746": "89746 - TOPLINE-11-SL-2M (Back/Legs, 2 Mem)",
    "89803": "89803 - LITELINE-7-SL-2M (Back/Legs)",
    "89837": "89837 - RF-TOUCH/18/WH/BK/KL/L (Back/Legs, 3 Mem, Massage)",
    "90199": "90199 - TOPLINE-11-SL-3M/4M (Back/Legs, 2 Mem)",
    "90269": "90269 - RF-STYLE/07/WH/WH (Back/Legs, 4 Mem)",
    "90354": "90354 - RF-STYLE/07/WH/WH (Head/Back/Legs, 2 Mem)",
    "90392": "90392 - HS-IPROXX (Back/Legs)",
    "90658": "90658 - RF-TOUCHLINE/15/BK/BK/KL (Head/Back, 4 Mem)",
    "90675": "90675 - RF-TOUCHLINE/15/AL/BK/KL (Head/Back, 4 Mem)",
    "90678": "90678 - RF-TOUCHLINE/19/AL/BK/KL (Head/Back/Legs/Feet, 4 Mem)",
    "90679": "90679 - RF-TOUCHLINE/19/BK/BK/KL (Head/Back/Legs/Feet, 4 Mem)",
    "90882": "90882 - TOPLINE-11-BK-2M (Back/Legs, 2 Mem)",
    "90916": "90916 - RF-TOUCHLINE/21/AL/BK/KL (Head/Back/Legs/Feet, 2 Mem, Massage)",
    "90918": "90918 - RF-TOUCHLINE/21/AL/BK/KL (Back/Legs, 3 Mem, Massage)",
    "90926": "90926 - RF-ECO (Back/Feet)",
    "90928": "90928 - TOPLINE-11-SL-3M/4M (Back/Legs, 2 Mem, Massage)",
    "91050": "91050 - RF-TOUCHLINE/21/AL/BK/KL (Back/Legs, 3 Mem, Massage)",
    "91244": "91244 - RF-FLASHLINE/07/WH/GY (Back/Legs)",
    "91246": "91246 - RF-FLASHLINE/09/WH/GY (Back/Legs, 2 Mem)",
    "91334": "91334 - TOPLINE-11-BK-2M (Back/Legs, 2 Mem)",
    "91616": "91616 - HS-IPROXX (Back/Legs)",
    "91751": "91751 - LITELINE-7-BK-2M (Back/Legs)",
    "91914": "91914 - RF-TOUCH/23/WH/BK/KL (Head/Back/Legs/Feet, 3 Mem, Massage)",
    "92063": "92063 - LITELINE-7-GR-2M (Back/Legs)",
    "92113": "92113 - RF-STYLE/BK/BK/14/2009 (Back/Legs, 4 Mem)",
    "92129": "92129 - TOPLINE-11-SL-2M (Back/Legs, 2 Mem, Massage)",
    "92428": "92428 - RF (Back/Legs, 2 Mem)",
    "92461": "92461 - RF-TOPLINE SI (Back/Legs)",
    "92471": "92471 - RF (Back/Legs, 2 Mem)",
    "92535": "92535 - RF-LITELINE/07/ (Back/Legs)",
    "92591": "92591 - RF-FLASHLINE/09/WH/GY (Back/Legs, 2 Mem)",
    "93025": "93025 - RF-STYLE/07/WH/WH (Back/Legs)",
    "93055": "93055 - RF-TOPLINE/15/WH/BK (Back/Legs, 2 Mem)",
    "93300": "93300 - RF-STYLE/07/WH/WH (Back/Legs, 4 Mem)",
    "93305": "93305 - RF-TOPLINE (Back/Legs)",
    "93306": "93306 - RF-TOPLINE (Back/Legs, 2 Mem)",
    "93329": "93329 - RF-TOPLINE/15/AL/BK/M3/S/ST/IP20/BLI/FL/LED/M (Head/Back/Legs, 4 Mem)",
    "93332": "93332 - RF-TOPLINE/15/AL/BK/M4/S/ST/IP20/BLI/FL/LED/M (Head/Back/Legs/Feet, 2 Mem)",
    "93339": "93339 - RF-TOPLINE/15/AL/BK (Back/Legs, 2 Mem, Massage)",
    "94186": "94186 - RF-TOPLINE (Back/Legs, 2 Mem)",
    "94238": "94238 - RF (Back/Legs, 2 Mem)",
    "94239": "94239 - RF (Back/Legs)",
    "94369": "94369 - RF-TOPLINE (Head/Back/Legs/Feet, 4 Mem)",
    "94428": "94428 - RF-TOPLINE (Head/Back/Legs/Feet, 4 Mem)",
    "94429": "94429 - RF-TOPLINE (Head/Back/Legs, 4 Mem)",
    "94430": "94430 - RF-TOPLINE (Back/Legs, 2 Mem)",
    "94495": "94495 - RF-FLASHLINE/TEMPUR/07/BLACK (Back/Legs)",
    "94500": "94500 - RF-FLASHLINE/TEMPUR/09/BLACK (Back/Legs, 2 Mem)",
    "96312": "96312 - RF34/07/BK/BK (Back/Legs)",
    "96313": "96313 - RF34/07/WH/GY (Back/Legs)",
    "96314": "96314 - RF28/07/BK/BK (Back/Legs)",
    "96315": "96315 - RF28/07/WH/GY (Back/Legs)",
    "97134": "97134 - RF-TOPLINE/11/AL/BK/L (Back/Legs, 2 Mem)",
    "97135": "97135 - RF-TOPLINE/15/AL/BK/L (Head/Back/Legs/Feet, 2 Mem)",
}

# OKIN 64-bit protocol variants (10-byte commands with 64-bit bitmasks)
OKIN_64BIT_VARIANT_NORDIC: Final = "nordic"
OKIN_64BIT_VARIANT_CUSTOM: Final = "custom"
OKIN_64BIT_VARIANTS: Final = {
    VARIANT_AUTO: AUTOMATIC_LABEL,
    OKIN_64BIT_VARIANT_NORDIC: "Standard receiver",
    OKIN_64BIT_VARIANT_CUSTOM: "Receiver that needs Bluetooth pairing",
}

# Protocols whose setup requests OS-level BLE pairing. This policy alone does
# not prove that a successful connection or metadata read is authenticated.
#
# Sleep Number 5.4.11 explicitly bonds after GATT discovery, then reads its
# session Auth UUID before subscribing. Do not use connect(pair=True) for it:
# the ordering differs, and re-pairing existing bonds caused failures in #318.
BEDS_REQUIRING_PAIRING: Final[set[str]] = {
    BED_TYPE_ADAPTIQ,
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_VIBRADORM,
    BED_TYPE_LOGICDATA,
    BED_TYPE_VIBRADORM_APP,
    # Leggett & Platt Gen2 (LP Comfort Connect, 209-M001): LP Control calls
    # createBond() for an unbonded Gen2 device after service discovery. Issue
    # #385 shows repeated unbonded BlueZ connection timeouts while the box keeps
    # advertising. The controller-side reason remains hardware behavior, not
    # something the APK can prove.
    BED_TYPE_LEGGETT_GEN2,
    # Resident Adjustable Base (Nectar Premier): an iPhone capture and a proxy
    # replay show its motor writes fail with ATT Insufficient Authorization
    # until the link is encrypted with a bond made in pairing mode.
    BED_TYPE_RESIDENT,
}

# Bed type + variant combinations that require BLE pairing
# Maps bed type to set of variants that require pairing for that specific bed type
# Note: Keeson's "okin" variant (OKIN FFE) does NOT require pairing - it's a different protocol
BED_TYPE_VARIANTS_REQUIRING_PAIRING: Final[dict[str, set[str]]] = {
    # Custom OKIN (62741525) drives the same Resident base, which needs the
    # bond above. The Nordic variant does not.
    BED_TYPE_OKIN_64BIT: {OKIN_64BIT_VARIANT_CUSTOM},
    BED_TYPE_LINAK: {LINAK_VARIANT_ILOOM},
}


def uses_route_native_bond(bed_type: str | None, protocol_variant: str | None) -> bool:
    """Pair on the actual route when no authenticated GATT probe is known."""
    return bed_type == BED_TYPE_ADAPTIQ or (
        bed_type == BED_TYPE_AR_CONNECT and protocol_variant != "headboard"
    )


def requires_pairing(bed_type: str, protocol_variant: str | None = None) -> bool:
    """Check if a bed configuration requires BLE pairing.

    Args:
        bed_type: The bed type constant (e.g., BED_TYPE_OKIN_64BIT)
        protocol_variant: Optional protocol variant (e.g., "custom")

    Returns:
        True if this bed/variant combination requires OS-level BLE pairing
    """
    # The app has no bond request; a real GATT auth failure still uses HA recovery.
    if bed_type == BED_TYPE_OKIN_CST and protocol_variant == OKIN_CST_VARIANT_NECTAR_MOVE:
        return False

    if bed_type == BED_TYPE_AR_CONNECT:
        return protocol_variant != "headboard"

    # Direct bed type match
    if bed_type in BEDS_REQUIRING_PAIRING:
        return True
    # Check if this specific bed type + variant combination requires pairing
    if protocol_variant and bed_type in BED_TYPE_VARIANTS_REQUIRING_PAIRING:
        if protocol_variant in BED_TYPE_VARIANTS_REQUIRING_PAIRING[bed_type]:
            return True
    return False


def supports_runtime_authentication_recovery(
    bed_type: str, protocol_variant: str | None = None
) -> bool:
    """Return whether an observed GATT auth failure should offer bond repair."""
    # SILVERmotion's app requests a bond, and Emma's leaves pairing to the phone.
    # Only an observed auth failure warrants repair here; neither opts into
    # unconditional setup pairing.
    return bed_type in (BED_TYPE_SILVERMOTION, BED_TYPE_EMMA_MOTION) or requires_pairing(bed_type, protocol_variant) or (
        bed_type == BED_TYPE_OKIN_CST and protocol_variant == OKIN_CST_VARIANT_NECTAR_MOVE
    )


def requires_pairing_after_service_discovery(
    bed_type: str, protocol_variant: str | None = None
) -> bool:
    """Return True when GATT discovery must precede the BLE bond request.

    LP Control and Sleep Number connect and discover services before calling the Android
    bonding API. SILVERmotion keeps that ordering for an explicit bond repair.
    BlueZ's usual ``pair=True`` path instead invokes
    ``Device1.Pair`` without first making the ordinary unbonded GATT connection.
    """
    return bed_type in (
        BED_TYPE_LEGGETT_GEN2,
        BED_TYPE_SLEEP_NUMBER,
        BED_TYPE_VIBRADORM_APP,
        BED_TYPE_SILVERMOTION,
        BED_TYPE_EMMA_MOTION,
    )


def connection_gated_by_bond(bed_type: str, protocol_variant: str | None = None) -> bool:
    """Return True for the observed bond-gated connection-failure signature.

    Most pairing-required beds accept the BLE connection and only gate GATT
    access on the bond. With LP Comfort Connect (Leggett & Platt Gen2), issue
    #385 shows that an unbonded peer times out while the box keeps advertising
    outside its pairing window. Treat that observed signature as the pairing
    symptom; the controller firmware's exact link-layer filtering is not
    visible in the Android APK.
    """
    return bed_type == BED_TYPE_LEGGETT_GEN2


def grants_one_connection_per_pairing_window(
    bed_type: str, protocol_variant: str | None = None
) -> bool:
    """Return True when a live link must never be spent or thrown away.

    LP Comfort Connect (Leggett & Platt Gen2) grants roughly one usable BLE
    connection per bed power cycle: issue #385's support bundles record exactly
    one completed connection followed by an unbroken run of connect timeouts
    (3.3.0: ``connect_completed_total: 1`` at 39s after startup, then 41
    consecutive failures, every one of them this bed) until the box is
    unplugged again.

    Two consequences follow for every code path that touches such a box:

    1. Never open a throwaway connection. A probe or a standalone pairing
       connect that disconnects in ``finally`` consumes the only connection the
       coordinator was going to get.
    2. Never trade a working link for a cleaner state. Reconnecting to "do it
       properly" strands the bed until the user power-cycles it.

    LP Control matches this: it connects once with ``autoConnect=true``, fires
    ``createBond()`` after service discovery, never observes the result (the app
    has no ``ACTION_BOND_STATE_CHANGED`` receiver and no bond retry anywhere),
    and continues the session on that same link bonded or not.
    """
    return connection_gated_by_bond(bed_type, protocol_variant)


# Position seeking constants
POSITION_TOLERANCE: Final = 3.0  # Angle tolerance in degrees for target reached
POSITION_OVERSHOOT_TOLERANCE: Final = (
    6.0  # Larger tolerance for overshoot detection (prevents oscillation)
)
POSITION_SEEK_TIMEOUT: Final = 60.0  # Maximum time in seconds for position seeking
POSITION_FEEDBACK_TIMEOUT: Final = 3.0  # Maximum wait or default age for position feedback
POSITION_CHECK_INTERVAL: Final = 0.3  # Interval between position checks in seconds
POSITION_STALL_THRESHOLD: Final = 0.5  # Minimum movement in degrees to not be considered stalled
POSITION_STALL_COUNT: Final = 3  # Number of consecutive stall detections before stopping

# Default values
DEFAULT_MOTOR_COUNT: Final = 2
DEFAULT_HAS_MASSAGE: Final = False
DEFAULT_PROTOCOL_VARIANT: Final = VARIANT_AUTO
DEFAULT_IDLE_DISCONNECT_SECONDS: Final = 40
MAX_IDLE_DISCONNECT_SECONDS: Final = 300
# The coordinator's idle timeout for "always connected" (issue #700).
IDLE_DISCONNECT_KEEP_CONNECTED: Final = 0
DEFAULT_OCTO_PIN: Final = ""
# BLE connection timing. One setting for every bed: the slower values of the
# former "Reliable" profile, since the faster ones only saved seconds on a
# connect that had already worked.
CONNECTION_SETTINGS: Final = ConnectionProfileSettings(
    max_retries=3,
    retry_base_delay=3.0,  # 3s then 6s (with jitter)
    retry_jitter=0.2,
    connection_timeout=25.0,
    post_connect_delay=1.0,
)

# Default motor pulse values (can be overridden per device)
# These control how many command pulses are sent and the delay between them
# Different bed types have different optimal defaults
DEFAULT_MOTOR_PULSE_COUNT: Final = 10  # Default for most beds
DEFAULT_MOTOR_PULSE_DELAY_MS: Final = 100  # Default for most beds

# Leggett Okin cadence, split out because the coordinator has to recognise the
# value an earlier release wrote into existing entries in order to correct it.
LEGGETT_OKIN_PULSE_DEFAULTS: Final = (10, 100)
LEGGETT_OKIN_SUPERSEDED_PULSE_DEFAULTS: Final = (5, 200)

# Field-verified on a DA1458x Star2 receiver in issue #510. Star2 needs a much
# shorter refresh interval than the Standard OCTO protocol.
OCTO_STAR2_PULSE_DEFAULTS: Final = (3, 50)

# Per-bed-type motor pulse defaults based on app disassembly analysis
# Target: ~1.0 second total motor movement duration (repeat_count = 1000ms / delay_ms)
BED_MOTOR_PULSE_DEFAULTS: Final = {
    BED_TYPE_MEDELI: (1, 100),
    BED_TYPE_LACE_SMART_BED: (1, 100),
    BED_TYPE_MYISENSE: (1, 150),
    # The app refreshes a held key every 200 ms: 5 repeats = 1 s
    BED_TYPE_AHB_MYBED: (5, 200),
    BED_TYPE_AEROFLEX: (1, 70),
    **dict.fromkeys(ORTHO_APP_BED_TYPES, (10, 100)),
    BED_TYPE_MEISE_MOTION: (1, 200),
    BED_TYPE_STARCODE_ABM5_4: (10, 100),
    # SleepSpa S9000AI: all transparent StarCode traffic uses the app's
    # 100 ms BLE sender cadence.
    BED_TYPE_SLEEPSTAR: (10, 100),
    BED_TYPE_SLEEP_SPA: (3, 100),
    # Richmat: 150ms delay → 7 repeats = 1.05s total
    # Source: com.richmat.sleepfunction ANALYSIS.md
    BED_TYPE_RICHMAT: (7, 150),
    # Keeson: 100ms delay → 10 repeats = 1.0s total
    # Source: com.sfd.ergomotion ANALYSIS.md
    BED_TYPE_KEESON: (10, 100),
    BED_TYPE_SLEEP_ASSIST_PRO: (10, 250),
    # Malouf Legacy OKIN: 150ms delay → 7 repeats = 1.05s total
    # Source: com.malouf.bedbase / com.lucid.bedbase ANALYSIS.md
    BED_TYPE_MALOUF_LEGACY_OKIN: (7, 150),
    # Both app UIs refresh held movement every 150 ms, on all five transports.
    BED_TYPE_MALOUF_APP: (7, 150),
    # The apps refresh every 120 ms; eight pulses are HA's bounded tap default.
    BED_TYPE_CUSTOMATIC_CLARITY: (8, 120),
    BED_TYPE_CUSTOMATIC_JEROMES: (8, 120),
    BED_TYPE_CUSTOMATIC_REMEDY: (8, 120),
    BED_TYPE_CARESSE_LIMOSS: (10, 60),
    BED_TYPE_STAWETT_REMOTE: (10, 60),
    BED_TYPE_FSM_RELAX: (10, 60),
    BED_TYPE_SERENITY: (10, 100),  # APK refresh cadence; bounded HA movement duration
    BED_TYPE_RIZE_REMEDY_II: (10, 100),
    BED_TYPE_JOBS: (10, 200),
    BED_TYPE_TRANQUIL: (10, 100),  # APK refresh cadence; bounded HA movement duration
    BED_TYPE_RESTFUL: (10, 100),
    # 100 ms is the app refresh; the count also bounds a Z-Series button press.
    BED_TYPE_ZSERIES: (10, 100),
    BED_TYPE_SIMMONS_BLUE: (5, 200),  # Finite HA press at the app's hold cadence.
    BED_TYPE_SIMMONS_PLUS: (10, 100),  # The app refreshes a held key every 100 ms.
    BED_TYPE_LACLOUD_PHARAOH: (10, 120),  # The app refreshes a held key every 120 ms.
    BED_TYPE_SIMMONS: (4, 300),  # APK 300 ms hold refresh; ~1.2 s HA movement
    BED_TYPE_RESTONIC: (10, 200),
    BED_TYPE_SOFTIDE: (3, 300),  # Finite HA tap policy, independent source cadence.
    BED_TYPE_SOFTIDE_335: (3, 300),
    **dict.fromkeys(SOFTIDE_EEBB_BED_TYPES, (3, 190)),
    BED_TYPE_KONFURT: (4, 300),  # Finite HA press, source cadence.
    BED_TYPE_KINGKOIL: (10, 300),
    BED_TYPE_DUNLOPILLO: (10, 100),
    BED_TYPE_JUNASLEEP: (10, 300),
    BED_TYPE_DYNASTY_BASE_A: (10, 100),
    BED_TYPE_SOMOS: (10, 300),
    BED_TYPE_ERGOMOTION_SYNC: (1, 300),
    BED_TYPE_COMFORTBASE: (10, 100),
    BED_TYPE_AGINGPLACE: (5, 200),
    BED_TYPE_ERGO_WELLNESS: (5, 200),  # App refresh cadence, bounded HA tap.
    BED_TYPE_COMFORTBASE_ORE: (1, 100),
    BED_TYPE_TITAN_ENSO: (1, 100),
    BED_TYPE_SOFLIER: (1, 100),  # One frame on tap, 100 ms between held refreshes.
    BED_TYPE_GARDAFLEX: (1, 100),
    BED_TYPE_HUGEL: (1, 300),
    BED_TYPE_LUFFABENZPRO3: (1, 100),
    BED_TYPE_OKIN_COWAY: (1, 100),
    BED_TYPE_TEMPUR_CHINA: (1, 100),
    BED_TYPE_SHERWOOD: (1, 100),
    BED_TYPE_SMARTREST: (1, 100),
    BED_TYPE_MATTRESS1ST: (1, 100),
    BED_TYPE_COMFORT_ENHANCEMENTS: (5, 200),  # app 200 ms refresh, bounded HA tap
    BED_TYPE_ALYA: (10, 300),
    BED_TYPE_ESHINE_OKIN: (10, 300),  # App refresh cadence; count bounds HA movement
    BED_TYPE_ESHINE: (10, 100),  # Eshine 100 ms refresh; count bounds an HA movement
    BED_TYPE_ADJUSTAMATTRESS: (5, 200),  # APK 200 ms refresh, bounded HA movement
    BED_TYPE_ADJUSTABLE_BED: (10, 100),  # APK 100 ms hold refresh; ~1 s HA movement
    BED_TYPE_SUPERIOR_SLEEP: (10, 100),
    BED_TYPE_RIZE_AVIADA: (1, 200),
    BED_TYPE_ICTRL_B1: (20, 50),
    BED_TYPE_ICTRL_K1: (20, 50),
    BED_TYPE_ICTRL_X1: (20, 50),  # Bound a tap to one second of the app’s hold.
    BED_TYPE_DAUPHIN: (1, 200),
    **dict.fromkeys(IFLEX_RECEIVER_KEYS, (3, 200)),
    # Four signed-cadence refreshes bound the default Home Assistant tap.
    **dict.fromkeys(OKIN_GATEWAY_APP_TYPES, (4, 90)),
    BED_TYPE_OKIN_REMOTE_BTS: (1, 90),
    BED_TYPE_RIZE_HOME: (3, 200),  # Rize Home fixed 200 ms refresh; bounded HA tap.
    **dict.fromkeys(OKIN_KEY_REMOTE_BED_TYPES, (2, 90)),  # 90 ms app refresh.
    **dict.fromkeys(ATIVITA_BED_TYPES, (1, 300)),  # One latched start and a separate clear.
    BED_TYPE_OKIN_MOTIONBED: (5, 200),  # Fixed 200 ms app refresh, ~1 s HA tap.
    BED_TYPE_COMFORT_ENHANCEMENT3: (10, 100),
    BED_TYPE_ORMATEK_SMARTBED: (1, 100),
    BED_TYPE_AMADA: (10, 100),
    BED_TYPE_INNOVA_SLEEP: (10, 100),  # The app refreshes a held key every 100 ms.
    BED_TYPE_M_MOTION: (5, 200),  # The app refreshes a held key every 200 ms.
    BED_TYPE_N32_MOTION_BED: (5, 200),  # Finite caller pulse; app refresh is 200 ms.
    BED_TYPE_SHUDA: (5, 200),
    BED_TYPE_SECRET_MOTIONBED: (2, 300),
    BED_TYPE_MOBE_MOTIONBED: (2, 300),
    BED_TYPE_ZINUS: (1, 150),
    BED_TYPE_SEALY_SMART_LIFE: (2, 400),
    BED_TYPE_VISPRING: (2, 90),
    BED_TYPE_LANGJUE: (2, 500),  # HA tap at the app's refresh rate.
    BED_TYPE_BEVMARKS: (5, 200),  # Finite HA tap; the app refreshes every 200 ms.
    BED_TYPE_BEDFLEX: (1, 0),  # One frame for each tap, as in the app.
    BED_TYPE_DIAMOND_MATTRESS: (7, 150),  # Finite HA tap; the app refreshes every 150 ms.
    BED_TYPE_GHOSTBED: (5, 200),
    BED_TYPE_GMMOTORS_302: (10, 100),
    BED_TYPE_FLEXISPOT: (5, 200),
    BED_TYPE_MYSIDE: (10, 100),  # Finite HA tap; My Side refreshes directions every 100 ms.
    BED_TYPE_LINX: (334, 3),  # HA finite tap bound; Linx attempts held refresh every 3 ms.
    BED_TYPE_SYMPHONY_SLEEP: (4, 300),
    BED_TYPE_YAMADA: (4, 300),  # HA finite tap default at the app refresh cadence.
    BED_TYPE_BETTERLIVING2: (10, 100),  # The chosen layout owns the actual refresh cadence.
    BED_TYPE_RESIDENT: (4, 300),  # Resident 300 ms refresh; four pulses bound an HA tap.
    BED_TYPE_SLEEPTIME: (4, 300),
    BED_TYPE_SLEEPTONE: (3, 200),
    BED_TYPE_MORPHEUS: (1, 300),
    BED_TYPE_BANVILLE: (1, 200),
    BED_TYPE_CALMA: (4, 100),
    BED_TYPE_DANDY_HOME: (1, 300),
    BED_TYPE_EASY_REST: (2, 100),
    BED_TYPE_ULTRAMATIC_SMART_BED: (4, 300),  # HA finite tap; app held refresh is 300 ms.
    BED_TYPE_ADJUSTABLE_LUMBAR: (10, 100),  # APK 100 ms hold refresh; ~1 s HA movement
    # Richmat MH apps: KEEP repeats at each control's own interval (100 ms for
    # every motor); the count bounds an HA hold.
    **dict.fromkeys(RICHMAT_MH_APPS, (10, 100)),
    BED_TYPE_BEST_MATTRESS_POWER: (10, 100),
    **dict.fromkeys((BED_TYPE_RMBED, BED_TYPE_RM_SMART_BED), (12, 80)),  # 80 ms KEEP refresh
    BED_TYPE_FAFACASA: (8, 120),  # 120 ms hold refresh
    # Malouf New OKIN (Nordic): 100ms delay → 10 repeats = 1.0s total
    # Source: com.malouf.bedbase / com.lucid.bedbase ANALYSIS.md
    BED_TYPE_MALOUF_NEW_OKIN: (10, 100),
    # OKIN Nordic: 100ms delay → 10 repeats = 1.0s total
    # Source: com.lucid.bedbase ANALYSIS.md
    BED_TYPE_OKIN_NORDIC: (10, 100),
    BED_TYPE_AMINACH: (10, 170),
    BED_TYPE_AMINACH_BASIC: (10, 170),
    BED_TYPE_AEROFLEX_BED: (10, 100),
    BED_TYPE_MOTECK_BED_CONTROL: (10, 100),  # The app refreshes a held key every 100 ms.
    BED_TYPE_MOTECK_TBA5: (10, 80),
    BED_TYPE_MOTECK_TBA3: (1, 80),
    BED_TYPE_UMEC_TBA3: (1, 120),
    BED_TYPE_IFIT: (10, 220),
    BED_TYPE_SVEN: (1, 50),
    BED_TYPE_ROEWA: (10, 80),
    BED_TYPE_AVEK: (10, 90),
    # OKIN CB35: 300ms delay → 3 repeats = 0.9s total
    # Source: com.okin.sealy ANALYSIS.md (Timer.periodic 300ms, exTimes: 2 → 3 sends)
    BED_TYPE_OKIN_CB35: (3, 300),
    # OKIN ORE: 300ms delay → 1 repeat = 0.3s per command (preset-based)
    # Legacy ORE timing retained; not evidence for the Glideaway Motion profile.
    BED_TYPE_OKIN_ORE: (1, 300),
    # Leggett WiLinke: 110ms delay → 10 repeats = 1.1s total
    # Source: RICHMAT_MASTER_ANALYSIS.md - MLRM devices use 110ms timing
    BED_TYPE_LEGGETT_WILINKE: (10, 110),
    BED_TYPE_LP_COMFORT: (4, 250),
    # Leggett Okin: the Prodigy CE app's single output thread writes the held
    # keycode every 100ms (OutputThread.runNormal, Thread.sleep(100L)), and
    # every one-shot burst in that app is 10 frames. Source: clean-room analysis
    # of com.leggett.prodigy4 1.2.0, §11.
    # LP Control (com.leggett.android.universal 2.9.0) uses 200ms for the same
    # hardware family, which is where the previous (5, 200) came from. Both are
    # official apps; 100ms is the safer of the two, because a shorter refresh
    # cannot fall outside a keep-alive window that a longer one satisfies.
    BED_TYPE_LEGGETT_OKIN: LEGGETT_OKIN_PULSE_DEFAULTS,
    # OCTO: 350ms delay → 3 repeats = 1.05s total
    # Source: de.octoactuators.octosmartcontrolapp ANALYSIS.md
    BED_TYPE_OCTO: (3, 350),
    # Cosyworld has an unbounded 350-ms hold; 3 is the HA tap safety bound.
    BED_TYPE_COSYWORLD: (3, 350),
    # The apps refresh every 60 ms for as long as a key is held.
    BED_TYPE_SWISS_SENSE: (17, 60),
    # OCTO-Intelligent Home refreshes every 100 ms while a motor key is held.
    BED_TYPE_OCTO_INTELLIGENT_HOME: (10, 100),
    BED_TYPE_PMT: (17, 60),
    # Jiecang: 100ms delay → 10 repeats = 1.0s total
    # Source: com.jiecang.app.android.jiecangbed ANALYSIS.md
    BED_TYPE_JIECANG: (10, 100),
    # Limoss: 80ms delay → 12 repeats = 0.96s total
    # Source: com.limoss.limossremote ANALYSIS.md (LIMOSS_SENDING_INTERVAL = 80ms)
    BED_TYPE_LATTOFLEX: (1, 100),
    **dict.fromkeys(OKIN_LEGACY_REMOTE_BED_TYPES, (1, 90)),
    BED_TYPE_LIMOSS: (12, 80),
    # Linak: 100ms delay → 10 repeats = 1.0s total
    # Source: com.linak.linakbed.ble.memory ANALYSIS.md
    BED_TYPE_LINAK: (10, 100),
    BED_TYPE_VINDO: (4, 300),
    BED_TYPE_AVANTI_MOTION: (1, 100),
    BED_TYPE_NEOMOTION: (1, 100),
    BED_TYPE_VITAPUR_RISEPRO: (1, 100),
    BED_TYPE_SMART_BED_LEA: (1, 200),
    BED_TYPE_DREAM_MOTION: (1, 100),
    BED_TYPE_DREAM_RELAX: (1, 100),
    BED_TYPE_DREAM_COMFORT: (1, 100),
    BED_TYPE_DUROFLEX_WAVE: (1, 100),
    BED_TYPE_PROGRESSIVE_SLEEP: (4, 200),
    BED_TYPE_DREAMOTION_SMART: (4, 300),  # Bounded HA press; app refreshes every 300 ms.
    # Sleepy's BOX15: 100ms delay → 10 repeats = 1.0s total
    # Source: com.okin.bedding.sleepy ANALYSIS.md
    BED_TYPE_SLEEPYS_BOX15: (10, 100),
    # Sleepy's BOX24: 100ms delay → 10 repeats = 1.0s total
    # Source: com.okin.bedding.sleepy ANALYSIS.md
    BED_TYPE_SLEEPYS_BOX24: (10, 100),
    # Jensen: 300ms delay → 4 repeats = 1.2s total
    # Source: air.no.jensen.adjustablesleep 2.0.29 audit (held frames re-sent every 300 ms)
    BED_TYPE_JENSEN: (4, 300),
    # Svane: 100ms delay → 10 repeats = 1.0s total
    # Source: legacy com.produktide.svane.svaneremote analysis (motorRunnable posts every
    # 100ms). The audited com.svane.svaneremote profiles use their own held refreshes.
    BED_TYPE_SVANE: (10, 100),
    # Vibradorm: 100ms delay → 10 repeats = 1.0s total
    # Source: de.vibradorm.vra APK analysis (CmdMotorVMAT uses 100ms intervals)
    BED_TYPE_VIBRADORM: (10, 100),
    # APK held-command attempts every 30 ms; 34 pulses bound HA's ordinary tap.
    BED_TYPE_VMATBASIC: (34, 30),
    # Rondure: 50ms delay → 25 repeats = 1.25s total
    # Source: com.sfd.rondure_hump ANALYSIS.md
    BED_TYPE_RONDURE: (25, 50),
    # Remacro: the apps send one press frame and STOP on release, so the
    # product of these values is HA's hold time (OneActivity streams at 100ms).
    BED_TYPE_REMACRO: (10, 100),
    # Cool Base: 100ms delay → 10 repeats = 1.0s total (same as BaseI5)
    # Source: com.keeson.coolbase ANALYSIS.md
    BED_TYPE_COOLBASE: (10, 100),
    # Scott Living: 100ms delay → 10 repeats = 1.0s total
    # Source: com.keeson.scottlivingrelease ANALYSIS.md
    BED_TYPE_SCOTT_LIVING: (10, 100),
    # SUTA: 150ms delay → 7 repeats = 1.05s total
    # Source: com.shuta.smart_home ANALYSIS.md
    # Stagehands: single-shot Open/Close/Stop (no repeat pulses, no release frame).
    BED_TYPE_STAGEHANDS: (1, 0),
    BED_TYPE_SUTA: (7, 150),
    BED_TYPE_SUTA_INTRETECH: (1, 300),
    BED_TYPE_SUTA_KING_KOIL: (1, 150),
    # HA button.press defaults: ten finite writes, starting immediately, with a
    # 100 ms delay between repeats. Held AHF controls use a separate cadence.
    BED_TYPE_TIMOTION_AHF: (10, 100),
    # Logicdata: 30ms delay → 10 repeats = 0.3s total
    # Source: SILVERmotion APK analysis (SF_GetPipelineTx sendCount=10, delay=30ms)
    BED_TYPE_LOGICDATA: (10, 30),
    # BedJet PowerLayer: one write moves for ~1.3s and then self-stops, so writes
    # every 100ms hold the motor through the repo-standard 1.0s press while the
    # frame's own watchdog bounds travel after the last write.
    # Source: measured from PowerLayer status captures in natekspencer/ha-bedjet#49
    BED_TYPE_BEDJET_POWERLAYER: (10, 100),
}


def get_motor_pulse_defaults(
    bed_type: str | None,
    protocol_variant: str | None = VARIANT_AUTO,
    detection_signals: list[str] | None = None,
) -> tuple[int, int]:
    """Return motor pulse defaults for a bed type and protocol variant."""
    if bed_type == BED_TYPE_LINAK and protocol_variant in (
        LINAK_VARIANT_PERFORMANCE, LINAK_VARIANT_CARPE_DIEM
    ):
        return (4, 300)

    if bed_type == BED_TYPE_SIMMONS_PLUS and protocol_variant == SIMMONS_PLUS_VARIANT_HK:
        return (5, 200)  # The app refreshes a held key every 200 ms.

    if bed_type == BED_TYPE_OCTO and (
        protocol_variant == OCTO_VARIANT_STAR2
        or (
            protocol_variant in (None, VARIANT_AUTO)
            and detection_signals is not None
            and "uuid:octo_star2" in detection_signals
        )
    ):
        return OCTO_STAR2_PULSE_DEFAULTS

    if bed_type is None:
        return (DEFAULT_MOTOR_PULSE_COUNT, DEFAULT_MOTOR_PULSE_DELAY_MS)

    return BED_MOTOR_PULSE_DEFAULTS.get(
        bed_type,
        (DEFAULT_MOTOR_PULSE_COUNT, DEFAULT_MOTOR_PULSE_DELAY_MS),
    )
