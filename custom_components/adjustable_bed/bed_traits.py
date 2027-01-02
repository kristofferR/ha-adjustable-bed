"""Static traits of each bed type, known before any connection.

One record per bed type (refined per protocol variant where a trait depends on
it) answers what setup defaults, entity creation and the coordinator assume
before a controller exists. The controller factory stamps the same record on
every controller it builds, so controller properties default to it. A
controller may still refine a trait at runtime, for example after discovery.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Final

from .codec.taly import Family as TalyFamily
from .const import (
    ATIVITA_BED_TYPES,
    BED_TYPE_ADAPTIQ,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_ADJUSTAMATTRESS,
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AI_MATTRESS,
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
    BED_TYPE_BEDJET_POWERLAYER,
    BED_TYPE_BEDSENSE,
    BED_TYPE_BEDTECH_BED_CONTROL,
    BED_TYPE_BEST_MATTRESS_POWER,
    BED_TYPE_BETTERLIVING2,
    BED_TYPE_BEVMARKS,
    BED_TYPE_BEYOND_SLEEP,
    BED_TYPE_BEYOSA,
    BED_TYPE_BF,
    BED_TYPE_BOBPOWERBASE,
    BED_TYPE_BTVIBRO,
    BED_TYPE_CALMA,
    BED_TYPE_CARESSE_LIMOSS,
    BED_TYPE_CASPER_BASE,
    BED_TYPE_CASPER_SLEEP_MM,
    BED_TYPE_CASPER_SLEEP_SXB,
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
    BED_TYPE_CUSTOMATIC_CLARITY,
    BED_TYPE_CUSTOMATIC_DEMO,
    BED_TYPE_CUSTOMATIC_JEROMES,
    BED_TYPE_CUSTOMATIC_REMEDY,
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
    BED_TYPE_ERGOGUEST,
    BED_TYPE_ERGOMOTION_4,
    BED_TYPE_ERGOMOTION_SYNC,
    BED_TYPE_ESHINE,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_FITBED,
    BED_TYPE_FLEXISPOT,
    BED_TYPE_FLEXSTEEL_PULSE,
    BED_TYPE_FLEXX_LINK,
    BED_TYPE_FSM_RELAX,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_GALAXY,
    BED_TYPE_GARDAFLEX,
    BED_TYPE_GHOSTBED,
    BED_TYPE_GLIDEAWAY_MOTION,
    BED_TYPE_GMMOTOR,
    BED_TYPE_GMMOTOR_SLEEP_MM,
    BED_TYPE_GMMOTOR_SLEEP_SXB,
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
    BED_TYPE_HUSH_BASE,
    BED_TYPE_HUSH_SLEEP_MM,
    BED_TYPE_HUSH_SLEEP_SXB,
    BED_TYPE_ICTRL_B1,
    BED_TYPE_ICTRL_K1,
    BED_TYPE_ICTRL_X1,
    BED_TYPE_INNOVA_SLEEP,
    BED_TYPE_ISLEEP,
    BED_TYPE_JALON,
    BED_TYPE_JALON_BED,
    BED_TYPE_JD_JINGZAO,
    BED_TYPE_JENSEN,
    BED_TYPE_JEROME_ADJUSTABLE_BASE,
    BED_TYPE_JIECANG,
    BED_TYPE_JIECANG_APP,
    BED_TYPE_JOBS,
    BED_TYPE_JUNASLEEP,
    BED_TYPE_KAIDI,
    BED_TYPE_KEESON,
    BED_TYPE_KOMFYD,
    BED_TYPE_KOMFYD_SEATING,
    BED_TYPE_LACE_SMART_BED,
    BED_TYPE_LACLOUD_PHARAOH,
    BED_TYPE_LANGJUE,
    BED_TYPE_LATTOFLEX,
    BED_TYPE_LDFY,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_LP_LEGACY,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LEGGETT_WILINKE,
    BED_TYPE_LEISI,
    BED_TYPE_LENART_WALL_BED,
    BED_TYPE_LIKIMIO,
    BED_TYPE_LIMOSS,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LINAK,
    BED_TYPE_LINX,
    BED_TYPE_LOGICDATA_AIR_PUMP,
    BED_TYPE_LOGICDATA_APP,
    BED_TYPE_LP_COMFORT,
    BED_TYPE_LUFFABENZPRO3,
    BED_TYPE_LUNA,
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
    BED_TYPE_MOTECK_BED_CONTROL,
    BED_TYPE_MOTION_BED,
    BED_TYPE_MOTOMOTION,
    BED_TYPE_MOVITA,
    BED_TYPE_MPE_V2,
    BED_TYPE_MYSIDE,
    BED_TYPE_N32_MOTION_BED,
    BED_TYPE_NEOMOTION,
    BED_TYPE_NEUMA,
    BED_TYPE_NORDIC_ERGO,
    BED_TYPE_NOWSLEEP,
    BED_TYPE_OCTO,
    BED_TYPE_OCTO_INTELLIGENT_HOME,
    BED_TYPE_OKIMATTMOTION,
    BED_TYPE_OKIMIKI,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_MOTIONBED,
    BED_TYPE_OKIN_ORE,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_ORMATEK_SMARTBED,
    BED_TYPE_ORTHO_WELL,
    BED_TYPE_ORTHOWELL_SMART,
    BED_TYPE_PMT,
    BED_TYPE_PURELY_SLEEP,
    BED_TYPE_PURPLE_POWERBASE,
    BED_TYPE_QMS_TRIMIX,
    BED_TYPE_QPLUS_APP,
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
    BED_TYPE_RIZE_HOME,
    BED_TYPE_RIZE_REMEDY_II,
    BED_TYPE_RONCO_MOTION,
    BED_TYPE_SEALY_SMART_LIFE,
    BED_TYPE_SECRET_MOTIONBED,
    BED_TYPE_SENSAI,
    BED_TYPE_SERENITY,
    BED_TYPE_SERTA_MOTION_SIGNATURE,
    BED_TYPE_SERTA_MP_REMOTE,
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
    BED_TYPE_SLEEPSTAR,
    BED_TYPE_SLEEPTRACKER,
    BED_TYPE_SLEEPYS_BOX25,
    BED_TYPE_SLEEPYS_ELITE_APP,
    BED_TYPE_SMART_BASE,
    BED_TYPE_SMART_BED_LEA,
    BED_TYPE_SMART_LIFE_BASE,
    BED_TYPE_SMARTOFFICE,
    BED_TYPE_SMARTREST,
    BED_TYPE_SMATIC,
    BED_TYPE_SOFASIS_HOME,
    BED_TYPE_SOFLIER,
    BED_TYPE_SOFTIDE_335,
    BED_TYPE_SOMOS,
    BED_TYPE_SS_SLEEP,
    BED_TYPE_STAGEHANDS,
    BED_TYPE_STARCODE_ABM5_4,
    BED_TYPE_STARCODE_M1X12,
    BED_TYPE_STARCODE_M5X5,
    BED_TYPE_STAREEP,
    BED_TYPE_STAWETT_REMOTE,
    BED_TYPE_SUPERIOR_SLEEP,
    BED_TYPE_SUTA,
    BED_TYPE_SUTA_INTRETECH,
    BED_TYPE_SUTA_KING_KOIL,
    BED_TYPE_SVANE,
    BED_TYPE_SWISS_SENSE,
    BED_TYPE_SYMPHONY,
    BED_TYPE_SYMPHONY_SLEEP,
    BED_TYPE_TALY,
    BED_TYPE_TEC_MOON,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_TERALIFE,
    BED_TYPE_TITAN_ENSO,
    BED_TYPE_TOPCARE,
    BED_TYPE_TRANQUIL,
    BED_TYPE_TRUEMOTION,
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
    BED_TYPE_WHALE_SLEEP,
    BED_TYPE_XPBASE,
    BED_TYPE_YAMADA,
    BED_TYPE_YUNZHIMIAN,
    BED_TYPE_ZINUS,
    BED_TYPE_ZSERIES,
    BEDJET_POWERLAYER_FOOT_MAX_ANGLE,
    BEDJET_POWERLAYER_HEAD_MAX_ANGLE,
    CONF_BED_TYPE,
    CONF_DISABLE_ANGLE_SENSING,
    CONF_PROTOCOL_VARIANT,
    CONF_SHUS_LIFT_LAYOUT,
    CONNECTION_MODE_ALWAYS,
    CONNECTION_MODE_IDLE,
    CONNECTION_MODE_RELEASE,
    GLAMOUR_BED_TYPES,
    IFLEX_RECEIVER_KEYS,
    KEESON_LAYOUT_APP_BED_TYPES,
    KEESON_VARIANT_COMFORTFURNITURE,
    KEESON_VARIANT_ERGOMOTION,
    KEESON_VARIANT_OKIN_SEATING,
    KEESON_VARIANT_SIMON_LI,
    KEESON_VARIANT_SINO,
    LOWRIDER_CODEC_BED_TYPES,
    MOTECK_ADAPTER_BED_TYPES,
    OKIN_GATEWAY_APP_TYPES,
    OKIN_KEY_REMOTE_BED_TYPES,
    OKIN_LEGACY_REMOTE_BED_TYPES,
    ORE_CHECKED_VARIANTS,
    ORE_COMFORT_BED_VARIANTS,
    ORE_GATT_ROUTED_VARIANTS,
    ORTHO_APP_BED_TYPES,
    PURPLE_SMART_BASE_CHOICES,
    QPLUS_FOOT_MAX_ANGLE,
    QPLUS_HEAD_MAX_ANGLE,
    REVERIE_BACK_MAX_ANGLE,
    RICHMAT_MH_BED_TYPES,
    RICHMAT_REMOTE_APPS,
    SERTA_MP_REMOTE_BACK_MAX_ANGLE,
    SERTA_MP_REMOTE_LEGS_MAX_ANGLE,
    SOFTIDE_EEBB_BED_TYPES,
    STARCODE_APP_CONNECTION_TIMEOUT_SECONDS,
    VARIANT_AUTO,
    ZLEEP_BED_TYPES,
    resolve_explicit_bed_type,
    resolve_folded_route,
)
from .profiles import (
    flexsteel_pulse,
    heka,
    relax_remote,
    richmat_blbm,
    richmat_remote_apps,
    smartoffice,
    zleep,
)
from .profiles.ai_bed import ADAPTIVE_MODELS
from .profiles.btvibro import MATTRESSES as BTVIBRO_MATTRESSES
from .profiles.homelink import MAX_ANGLES as HOMELINK_MAX_ANGLES
from .profiles.jerome_adjustable_base import CONNECT_TIMEOUT_S as JEROME_CONNECT_TIMEOUT_S
from .profiles.stareep import MI_MOTOR_MODELS
from .profiles.taly import PROFILES as TALY_PROFILES


class DeviceKind(StrEnum):
    """What a bed type controls.

    CARE_BED and COUNTER_LIFT have no bed type yet.
    """

    BED = "bed"
    # Nursing and hospital beds.
    CARE_BED = "care_bed"
    # Sofas, recliners and chairs.
    SEAT = "seat"
    # Height-adjustable desks.
    DESK = "desk"
    # TV lifts and motorized TV mounts.
    TV_LIFT = "tv_lift"
    # Height-adjustable kitchen worktops, sinks and changing tables.
    COUNTER_LIFT = "counter_lift"
    # Any other single lift: a loft stair, a lift under a bed.
    LIFT = "lift"
    # A bed that folds up into the wall as a whole.
    WALL_BED = "wall_bed"
    # A mattress or its unit with no frame motors: air, firmness, vibration or temperature.
    MATTRESS = "mattress"
    # A pillow with its own air bags.
    PILLOW = "pillow"
    # A headboard with its own light and sound.
    HEADBOARD = "headboard"
    # A sleep sensor that moves nothing.
    SENSOR = "sensor"
    # The bed's own handset.
    REMOTE = "remote"


@dataclass(frozen=True, slots=True, kw_only=True)
class BedTraits:
    """What a bed type declares about itself before connecting."""

    # What the route controls, from _KINDS and _VARIANT_KINDS. A layout or model
    # chosen below the variant can still be another kind, such as a chair layout
    # or a one-motor TV lift; that is not recorded here.
    kind: DeviceKind = DeviceKind.BED
    # Reports motor positions, so position sliders and seeking are offered.
    position_feedback: bool = False
    # Reported positions are 0-100 percentages rather than degrees.
    percentage_positions: bool = False
    # Exposes degree angle sensors for its axes.
    angle_sensors: bool = False
    # Reports no usable angles: stale angle sensors and position sliders from
    # earlier versions or profiles are removed (#322, #344, #501).
    no_angle_feedback: bool = False
    # Allows a saved travel-time calibration to load for this profile.
    allow_position_estimates: bool = True
    # The controller holds the BLE link for the entry's lifetime.
    persistent_connection: bool = False
    # STOP fences admitted refresh and runs controller cleanup on the current
    # link, without connecting or preparing a replacement link.
    cancellation_only_stop: bool = False
    # STOP requires a completed release for the preempted hold or a reply on
    # the original link. An unconfirmed release survives loss of that link.
    requires_stop_ack: bool = False
    # A scoped STOP checks its own hold's cleanup even after lease expiry.
    requires_scoped_stop_ack: bool = False
    # A bounded card press has a generation-scoped release.
    scoped_hold_release: bool = False
    # A submitted scoped hold must report its original-link cleanup result to STOP.
    scoped_hold_requires_cleanup: bool = False
    # Queue each command when a replacement could discard an unrelated action.
    queue_conflicting_commands: bool = False
    # A scoped STOP cancels only overlapping commands, keeping other queued edits.
    preserve_unrelated_on_stop: bool = False
    # A separate public STOP must stay on the admitted link, even after release.
    session_bound_stop: bool = False
    # Every motor key replaces the receiver's previous held key.
    shared_motor_resource: bool = False
    # Attempt explicit STOP even if the preempted release failed.
    stop_after_cleanup_error: bool = False
    # Controls keep state in the connection-scoped controller, so a new entry
    # keeps the link between commands by default.
    connection_scoped_state: bool = False
    # Reconnecting needs a bond the bed may refuse outside its pairing window,
    # so a new entry keeps the link between commands by default.
    costly_reconnect: bool = False
    # The bed pairs only for a few minutes after power-on and ignores connection
    # attempts from other adapters, so a failed connection to an advertising bed
    # is explained as a closed pairing window.
    pairing_window_at_power_on: bool = False
    # Startup hooks own Device Information reads, including their timing.
    owns_device_info_reads: bool = False
    # A single-address pair may need separate Left and Right operations.
    single_address_native_both: bool = True
    # App execution selects one physical receiver, including a paired parent.
    single_command_target: bool = False
    passive_position_reconciliation: bool = False
    # Overrides the connection profile's connect timeout, in seconds.
    connection_timeout: float | None = None
    # Overrides the delay before recovering an unexpected disconnect.
    reconnect_delay: float | None = None
    # Travel limits in degrees, per axis, for frames whose hardware travels a
    # fixed range. They replace the configurable back and legs maximums.
    max_angles: Mapping[str, float] = field(default_factory=dict)

    @property
    def connection_mode(self) -> str:
        """Return a new entry's default connection mode.

        These beds accept one BLE connection at a time, so holding the link
        locks out the physical remote and the vendor app until the idle timeout.
        Handing it straight back is the better default unless the bed needs it.
        """
        if self.persistent_connection:
            return CONNECTION_MODE_ALWAYS
        if self.connection_scoped_state or self.costly_reconnect:
            return CONNECTION_MODE_IDLE
        return CONNECTION_MODE_RELEASE


_NONE: Final = BedTraits()
_NO_ANGLES: Final = BedTraits(no_angle_feedback=True)
_SCOPED: Final = BedTraits(connection_scoped_state=True)
_NO_ANGLES_SCOPED: Final = BedTraits(no_angle_feedback=True, connection_scoped_state=True)
_GLAMOUR: Final = BedTraits(
    no_angle_feedback=True, connection_scoped_state=True, owns_device_info_reads=True,
    single_address_native_both=False, session_bound_stop=True, allow_position_estimates=False,
    persistent_connection=True, cancellation_only_stop=True, connection_timeout=10,
)
_ICTRL: Final = replace(
    _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
    session_bound_stop=True, scoped_hold_release=True, single_command_target=True,
)
_ATIVITA: Final = replace(
    _NO_ANGLES_SCOPED, session_bound_stop=True, scoped_hold_release=True,
    single_command_target=True, owns_device_info_reads=True,
    single_address_native_both=False, connection_timeout=10,
)
_NO_ANGLES_PERSISTENT: Final = BedTraits(no_angle_feedback=True, persistent_connection=True)
_PERCENT_FEEDBACK_SCOPED: Final = BedTraits(
    position_feedback=True, percentage_positions=True, connection_scoped_state=True
)
_ANGLE_FEEDBACK_SCOPED: Final = BedTraits(
    position_feedback=True, angle_sensors=True, connection_scoped_state=True
)
# Reverie frames stop the head/back axis short of the standard 68 degrees.
_REVERIE_MAX_ANGLES: Final = {"back": REVERIE_BACK_MAX_ANGLE, "head": REVERIE_BACK_MAX_ANGLE}

# Bed types absent here have no static traits (BedTraits()). The base record of
# a bed type with variants describes its automatic route; bed_traits() refines it.
_BED_TRAITS: Final[dict[str, BedTraits]] = {
    "agingplace": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "ergo_wellness": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True),
    "bedgear": BedTraits(no_angle_feedback=True, connection_scoped_state=True),
    "l2motion": BedTraits(no_angle_feedback=True, connection_scoped_state=True),
    BED_TYPE_ERGOBED: BedTraits(no_angle_feedback=True, connection_scoped_state=True, single_address_native_both=False, connection_timeout=5),
    BED_TYPE_ADJUSTABLE_LIFT_BED: replace(
        _NO_ANGLES_SCOPED, cancellation_only_stop=True, single_address_native_both=False,
        owns_device_info_reads=True, connection_timeout=5,
    ),
    BED_TYPE_VIVASLEEP: BedTraits(no_angle_feedback=True, connection_scoped_state=True, single_address_native_both=False, connection_timeout=5),
    BED_TYPE_HOLLYWOOD_DREAMS: BedTraits(no_angle_feedback=True, connection_scoped_state=True, single_address_native_both=False, connection_timeout=5),
    BED_TYPE_MOODBASE: BedTraits(no_angle_feedback=True, connection_scoped_state=True, single_address_native_both=False, connection_timeout=5),
    "sven": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, persistent_connection=True),
    "roewa": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, cancellation_only_stop=True, connection_timeout=10),
    "avek": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, cancellation_only_stop=True),
    "bryte": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        persistent_connection=True, session_bound_stop=True, single_command_target=True,
        connection_timeout=30, reconnect_delay=2, preserve_unrelated_on_stop=True,
    ),
    "bryte_sleep": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        persistent_connection=True, session_bound_stop=True, single_command_target=True,
        connection_timeout=30, reconnect_delay=2, preserve_unrelated_on_stop=True,
    ),
    "active_sleep": BedTraits(position_feedback=True, connection_scoped_state=True, persistent_connection=True, owns_device_info_reads=True),
    "paramount": BedTraits(position_feedback=True, connection_scoped_state=True, max_angles={"head": 75, "back": 75, "legs": 30, "feet": 30}),
    "myisense": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=15, cancellation_only_stop=True),
    "ahb_mybed": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True),
    "ahb_mybed_pump": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False),
    BED_TYPE_ORTHO_WELL: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False, connection_timeout=12
    ),
    BED_TYPE_ORTHOWELL_SMART: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False, connection_timeout=8
    ),
    BED_TYPE_NEUMA: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=20,
        cancellation_only_stop=True, single_address_native_both=False,
        allow_position_estimates=False, single_command_target=True,
    ),
    # One mattress per app connection, and nothing to stop.
    BED_TYPE_EMMA_MOTION: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, allow_position_estimates=False, single_command_target=True,
    ),
    BED_TYPE_SMATIC: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, allow_position_estimates=False,
    ),
    BED_TYPE_TERALIFE: replace(
        _NO_ANGLES_SCOPED, cancellation_only_stop=True, single_address_native_both=False,
        allow_position_estimates=False, single_command_target=True,
    ),
    BED_TYPE_TEC_MOON: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=10, reconnect_delay=1,
        cancellation_only_stop=True, allow_position_estimates=False,
    ),
    "myisense_pump": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=10),
    "ormatek": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "dorsal": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5.0),
    "berun": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_ICTRL_B1: replace(_ICTRL, allow_position_estimates=False),
    BED_TYPE_ICTRL_K1: replace(_ICTRL, allow_position_estimates=False),
    BED_TYPE_ICTRL_X1: _ICTRL,
    "nerum": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "relax_motion": _NO_ANGLES_SCOPED,
    "easyctrl": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    BED_TYPE_CHEERS_SMART_BED: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, allow_position_estimates=False,
    ),
    **dict.fromkeys(
        relax_remote.MODELS,
        replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    ),
    "cheerssleep": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    "smart_sleep": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "sleep_assistant": _NO_ANGLES_SCOPED,
    BED_TYPE_WELLNESS_RETREAT: replace(
        _NO_ANGLES_SCOPED,
        session_bound_stop=True,
        scoped_hold_release=True,
        single_address_native_both=False,
    ),
    BED_TYPE_SMART_LIFE_BASE: replace(
        _NO_ANGLES_SCOPED, session_bound_stop=True, scoped_hold_release=True,
        single_address_native_both=False,
    ),
    BED_TYPE_AXIS: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        connection_timeout=5, single_address_native_both=False,
    ),
    BED_TYPE_ERGOMOTION_SYNC: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5,
        session_bound_stop=True, scoped_hold_release=True, single_address_native_both=False,
        allow_position_estimates=False,
    ),
    BED_TYPE_SLEEP_ASSIST_PRO: _NO_ANGLES_SCOPED,
    BED_TYPE_SEALY_SMART_LIFE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_address_native_both=False, scoped_hold_release=True, single_command_target=True,
        allow_position_estimates=False,
    ),
    "onlysnore": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "aeroflex": replace(
        _NO_ANGLES, cancellation_only_stop=True, owns_device_info_reads=True,
        single_address_native_both=False, single_command_target=True,
        allow_position_estimates=False,
    ),
    "smartlife": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_command_target=True, single_address_native_both=False,
    ),
    "king_care": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        single_command_target=True, single_address_native_both=False, connection_timeout=10,
    ),
    # A newer setting waits for the steps of the one before it. Stop and Power off do not lose it.
    "ghostbed_topper": replace(
        _NO_ANGLES_SCOPED, allow_position_estimates=False, single_address_native_both=False,
        queue_conflicting_commands=True, connection_timeout=10,
    ),
    # Reports arrive only while subscribed. No controller action can wake an idle link.
    "massage_mattress": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        persistent_connection=True, single_address_native_both=False, single_command_target=True,
        cancellation_only_stop=True,
    ),
    "sleepyq": replace(
        _PERCENT_FEEDBACK_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_command_target=True, single_address_native_both=False,
        queue_conflicting_commands=True, connection_timeout=10,
    ),
    "fangchuibo": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_command_target=True, single_address_native_both=False,
        connection_timeout=15,
    ),
    "auto_pilot_2": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_command_target=True, single_address_native_both=False,
        connection_timeout=15, persistent_connection=True,
    ),
    "aireloom_adapt": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_command_target=True, single_address_native_both=False,
        connection_timeout=10,
    ),
    # A firmness change reports its progress for minutes, on the link that started it.
    "ibedflex": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_command_target=True, single_address_native_both=False,
        connection_timeout=10, persistent_connection=True,
    ),
    # Losing the link does not stop the pump, so it is held to keep STOP at hand.
    "airwavy": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        single_command_target=True, single_address_native_both=False,
        connection_timeout=10, persistent_connection=True,
    ),
    "cnzxa": BedTraits(
        position_feedback=True, connection_scoped_state=True, owns_device_info_reads=True,
        allow_position_estimates=False, single_address_native_both=False, single_command_target=True,
        session_bound_stop=True, scoped_hold_release=True, connection_timeout=10,
        persistent_connection=True, max_angles={"back": 60, "legs": 40, "lumbar": 30},
    ),
    "intex": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        single_address_native_both=False, single_command_target=True, session_bound_stop=True,
        scoped_hold_release=True, connection_timeout=10, persistent_connection=True,
    ),
    "saatva_solaire": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_address_native_both=False, single_command_target=True,
    ),
    "smart_mattress_pro": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_command_target=True, single_address_native_both=False,
        connection_timeout=10, persistent_connection=True,
    ),
    "smart_air_bed": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        single_address_native_both=False, single_command_target=True, session_bound_stop=True,
        scoped_hold_release=True, scoped_hold_requires_cleanup=True,
        connection_timeout=5, persistent_connection=True,
    ),
    "smart_zone_bed": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_address_native_both=False,
    ),
    "tsi_rfp": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, single_address_native_both=False,
    ),
    # Head, reclining and lumbar travel as the apps' Position screen scales it.
    "smart_comfort_synargy": _PERCENT_FEEDBACK_SCOPED,
    "smart_comfort_synergy": _PERCENT_FEEDBACK_SCOPED,
    BED_TYPE_BEST_MATTRESS_POWER: BedTraits(
        position_feedback=True, connection_scoped_state=True, connection_timeout=5,
        single_address_native_both=False, session_bound_stop=True, scoped_hold_release=True,
    ),
    **dict.fromkeys(RICHMAT_MH_BED_TYPES, _NO_ANGLES),
    # Each connection asks for the bed's version, features and angles for 3 to 7 seconds.
    **dict.fromkeys(("rmbed", "rm_smart_bed", "fafacasa"), _NO_ANGLES_SCOPED),
    "richmat_thomas": replace(
        _NO_ANGLES_SCOPED, cancellation_only_stop=True, single_address_native_both=False,
    ),
    # Q-Plus and Serta MP Remote are the Keeson layout apps with position feedback.
    **dict.fromkeys(
        KEESON_LAYOUT_APP_BED_TYPES - {BED_TYPE_QPLUS_APP, BED_TYPE_SERTA_MP_REMOTE, "members_mark"}, _NO_ANGLES
    ),
    BED_TYPE_ADJUSTABLE_BED: replace(_NO_ANGLES, session_bound_stop=True),
    BED_TYPE_ADJUSTABLE_LUMBAR: replace(_NO_ANGLES, session_bound_stop=True),
    BED_TYPE_SUPERIOR_SLEEP: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_RIZE_HOME: _NO_ANGLES_SCOPED,
    **dict.fromkeys(OKIN_KEY_REMOTE_BED_TYPES, replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_address_native_both=False, single_command_target=True, allow_position_estimates=False,
        scoped_hold_release=True,
    )),
    **dict.fromkeys(ATIVITA_BED_TYPES, _ATIVITA),
    BED_TYPE_SLEEP_AZ: replace(_ATIVITA, allow_position_estimates=False),
    BED_TYPE_OKIN_MOTIONBED: replace(_NO_ANGLES, owns_device_info_reads=True),
    BED_TYPE_OKIMATTMOTION: replace(_NO_ANGLES, owns_device_info_reads=True),
    BED_TYPE_COMFORT_ENHANCEMENT3: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_ORMATEK_SMARTBED: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=6),
    BED_TYPE_AMADA: _NO_ANGLES_SCOPED,
    BED_TYPE_N32_MOTION_BED: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_SHUDA: replace(_NO_ANGLES, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_BEYOND_SLEEP: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_address_native_both=False, connection_timeout=5,
    ),
    BED_TYPE_VIBRASONIC: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, allow_position_estimates=False, connection_timeout=10,
    ),
    BED_TYPE_VIBRA_SONIC: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, allow_position_estimates=False, connection_timeout=5,
    ),
    # The apps send absolute settings and hear nothing back, so each command can reconnect.
    BED_TYPE_BTVIBRO: replace(
        _NO_ANGLES, owns_device_info_reads=True, allow_position_estimates=False,
        single_address_native_both=False,
    ),
    BED_TYPE_HEKA: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        session_bound_stop=True, allow_position_estimates=False, persistent_connection=True,
        cancellation_only_stop=True,
    ),
    # The mattresses and pillows; bed_traits() refines the motor bed.
    **dict.fromkeys(ZLEEP_BED_TYPES, replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        allow_position_estimates=False, cancellation_only_stop=True,
    )),
    # The apps hold the link to answer the mattress. Settings are single writes.
    **dict.fromkeys((BED_TYPE_FITBED, *GLAMOUR_BED_TYPES), _GLAMOUR),
    **dict.fromkeys(
        (BED_TYPE_MINDCLOUD, BED_TYPE_CISLEEP, BED_TYPE_YUNZHIMIAN),
        replace(
            _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
            cancellation_only_stop=True, single_command_target=True, allow_position_estimates=False,
        ),
    ),
    BED_TYPE_LDFY: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        single_command_target=True, allow_position_estimates=False,
    ),
    BED_TYPE_FITBED: replace(_GLAMOUR, single_address_native_both=True, connection_timeout=20),
    BED_TYPE_MLS_SLEEP: replace(_GLAMOUR, connection_timeout=6),
    BED_TYPE_SHUS: replace(
        _PERCENT_FEEDBACK_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True,
        allow_position_estimates=False, single_command_target=True, queue_conflicting_commands=True,
    ),
    BED_TYPE_RESIDENT: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "mattresspoint": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "sleeptime": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "sleeptone": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5,
        single_address_native_both=False, session_bound_stop=True,
    ),
    "morpheus": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5, session_bound_stop=True,
    ),
    "intellibed": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True),
    "powersbedding": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "hestia_motion": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_COMFORTBASE_ORE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
    ),
    "ultramatic_smart_bed": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_ADJUSTAMATTRESS: _NO_ANGLES,
    # Measured against the BedJet LCD remote's own degree readout.
    BED_TYPE_BEDJET_POWERLAYER: BedTraits(
        position_feedback=True,
        max_angles={
            "back": BEDJET_POWERLAYER_HEAD_MAX_ANGLE,
            "head": BEDJET_POWERLAYER_HEAD_MAX_ANGLE,
            "legs": BEDJET_POWERLAYER_FOOT_MAX_ANGLE,
            "feet": BEDJET_POWERLAYER_FOOT_MAX_ANGLE,
        },
    ),
    BED_TYPE_QMS_TRIMIX: replace(
        _NO_ANGLES, cancellation_only_stop=True, single_address_native_both=False,
    ),
    BED_TYPE_BEDSENSE: _NO_ANGLES,
    BED_TYPE_BF: _NO_ANGLES,
    BED_TYPE_TALY: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
    ),
    BED_TYPE_BEVMARKS: replace(_NO_ANGLES_SCOPED, connection_timeout=10.0, owns_device_info_reads=True),
    BED_TYPE_BEDFLEX: replace(
        _NO_ANGLES, cancellation_only_stop=True, single_address_native_both=False,
    ),
    BED_TYPE_DIAMOND_MATTRESS: replace(
        _NO_ANGLES, cancellation_only_stop=True, single_address_native_both=False,
    ),
    BED_TYPE_GHOSTBED: replace(_NO_ANGLES_SCOPED, connection_timeout=10.0, owns_device_info_reads=True),
    BED_TYPE_SMARTOFFICE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        single_address_native_both=False, session_bound_stop=True, single_command_target=True,
    ),
    BED_TYPE_FLEXISPOT: replace(_NO_ANGLES_SCOPED, connection_timeout=10.0, owns_device_info_reads=True),
    BED_TYPE_JALON_BED: _NO_ANGLES_SCOPED,
    **dict.fromkeys(
        ORTHO_APP_BED_TYPES,
        replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    ),
    BED_TYPE_LANGJUE: _NO_ANGLES_SCOPED,
    BED_TYPE_CHEERS_SMART_BUTLER: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_address_native_both=False, scoped_hold_release=True, single_command_target=True,
        scoped_hold_requires_cleanup=True, allow_position_estimates=False,
    ),
    BED_TYPE_CHEERS_Z_SERIES: replace(
        _NO_ANGLES, owns_device_info_reads=True, single_address_native_both=False,
        connection_timeout=10,
    ),
    **dict.fromkeys(
        (BED_TYPE_NOWSLEEP, BED_TYPE_WHALE_SLEEP),
        replace(
            _NO_ANGLES, owns_device_info_reads=True, single_address_native_both=False,
            connection_timeout=12.0,
        ),
    ),
    BED_TYPE_SS_SLEEP: replace(
        _NO_ANGLES, owns_device_info_reads=True, single_address_native_both=False,
    ),
    **dict.fromkeys(
        (BED_TYPE_INNOVA_SLEEP, BED_TYPE_M_MOTION),
        replace(
            _NO_ANGLES, owns_device_info_reads=True, single_address_native_both=False,
            allow_position_estimates=False,
        ),
    ),
    BED_TYPE_OKIN_REMOTE_BTS: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, session_bound_stop=True, allow_position_estimates=False, single_command_target=True,
        scoped_hold_release=True, requires_scoped_stop_ack=True,
    ),
    BED_TYPE_SECRET_MOTIONBED: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_address_native_both=False, scoped_hold_release=True,
    ),
    BED_TYPE_ZINUS: replace(
        _NO_ANGLES_SCOPED, session_bound_stop=True, cancellation_only_stop=True,
        single_address_native_both=False, queue_conflicting_commands=True,
        owns_device_info_reads=True,
    ),
    BED_TYPE_MYSIDE: replace(_NO_ANGLES_SCOPED, connection_timeout=5.0, owns_device_info_reads=True),
    BED_TYPE_LINX: replace(_NO_ANGLES_SCOPED, connection_timeout=10.0, owns_device_info_reads=True),
    BED_TYPE_SYMPHONY_SLEEP: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_SYMPHONY: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, connection_timeout=8.0),
    "askona": BedTraits(position_feedback=True, angle_sensors=True, connection_scoped_state=True, owns_device_info_reads=True),
    "enso": _NO_ANGLES_SCOPED,
    BED_TYPE_TITAN_ENSO: replace(
        _NO_ANGLES_SCOPED, cancellation_only_stop=True, scoped_hold_release=True,
        owns_device_info_reads=True, single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_GMMOTORS_302: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_ENSO2: replace(_NO_ANGLES_SCOPED, connection_timeout=10, owns_device_info_reads=True),
    "sealy_posturematic": BedTraits(no_angle_feedback=True, connection_scoped_state=True, connection_timeout=5.0),
    BED_TYPE_YAMADA: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_BETTERLIVING2: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_CASPER_BASE: _NO_ANGLES,
    BED_TYPE_RONCO_MOTION: _NO_ANGLES_SCOPED,
    "casper_remote": _NO_ANGLES,
    BED_TYPE_CASPER_SLEEP_MM: _NO_ANGLES,
    BED_TYPE_CASPER_SLEEP_SXB: _NO_ANGLES,
    BED_TYPE_CHERISH: _NO_ANGLES,
    BED_TYPE_RICHMAT_CLASSIC_APPS: _NO_ANGLES,
    # Preset repeat-tap and massage cycles depend on connection-local state.
    BED_TYPE_COMFORT_ENHANCEMENTS: _NO_ANGLES_SCOPED,
    "scott_living": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=10,
        cancellation_only_stop=True,
    ),
    BED_TYPE_RESTONIC: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5, single_address_native_both=False),
    "konfurt": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    BED_TYPE_JD_JINGZAO: replace(
        _NO_ANGLES_SCOPED,
        single_address_native_both=False,
        cancellation_only_stop=True,
        owns_device_info_reads=True,
    ),
    BED_TYPE_ERGOGUEST: replace(
        _NO_ANGLES_SCOPED,
        single_address_native_both=False,
        single_command_target=True,
        cancellation_only_stop=True,
        owns_device_info_reads=True,
    ),
    "ergosportive": _NO_ANGLES_SCOPED,
    "softide": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, connection_timeout=10, cancellation_only_stop=True),
    **dict.fromkeys(
        SOFTIDE_EEBB_BED_TYPES,
        replace(
            _NO_ANGLES, allow_position_estimates=False, cancellation_only_stop=True,
            scoped_hold_release=True, owns_device_info_reads=True, single_address_native_both=False,
        ),
    ),
    BED_TYPE_SOFTIDE_335: replace(
        _NO_ANGLES, allow_position_estimates=False, cancellation_only_stop=True,
        scoped_hold_release=True, owns_device_info_reads=True, single_address_native_both=False,
        single_command_target=True, requires_scoped_stop_ack=True,
    ),
    "kingkoil": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5,
        cancellation_only_stop=True,
    ),
    BED_TYPE_DUNLOPILLO: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, cancellation_only_stop=True),
    BED_TYPE_DUNLOPILLO_OFFLINE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True,
    ),
    BED_TYPE_JUNASLEEP: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5, cancellation_only_stop=True),
    BED_TYPE_MOVITA: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True),
    BED_TYPE_SOFLIER: replace(
        _NO_ANGLES, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_GARDAFLEX: replace(
        _NO_ANGLES, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_OKIN_COWAY: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        session_bound_stop=True, single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_LUFFABENZPRO3: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        session_bound_stop=True, single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_TEMPUR_CHINA: replace(
        _NO_ANGLES, owns_device_info_reads=True, allow_position_estimates=False,
        cancellation_only_stop=True, session_bound_stop=True, scoped_hold_release=True,
        single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_HUGEL: replace(
        _NO_ANGLES_SCOPED,
        allow_position_estimates=False,
        cancellation_only_stop=True,
        requires_stop_ack=True,
        single_address_native_both=False,
        single_command_target=True,
    ),
    BED_TYPE_SHERWOOD: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, single_command_target=True,
    ),
    BED_TYPE_SMARTREST: replace(
        _NO_ANGLES, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, single_command_target=True, scoped_hold_release=True,
    ),
    BED_TYPE_SOMOS: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_COMFORTBASE: _NO_ANGLES_SCOPED,
    BED_TYPE_DYNASTY_BASE_A: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_CUSTOMATIC_DEMO: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_CUSTOMATIC_CLARITY: _NO_ANGLES,
    BED_TYPE_CUSTOMATIC_JEROMES: _NO_ANGLES,
    BED_TYPE_CUSTOMATIC_REMEDY: _NO_ANGLES,
    # Realtime sensor reports and report continuation use the live RX stream.
    BED_TYPE_DOUBLESLEEP: _NO_ANGLES_PERSISTENT,
    BED_TYPE_VISPRING: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_address_native_both=False, single_command_target=True, requires_scoped_stop_ack=True,
        allow_position_estimates=False,
    ),
    BED_TYPE_HARLEQUIN: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_command_target=True,
    ),
    BED_TYPE_STAREEP: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_command_target=True,
    ),
    BED_TYPE_ERGOMOTION_4: _NO_ANGLES,
    BED_TYPE_ESHINE: _NO_ANGLES,
    "motionflex": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_ALYA: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_ESHINE_OKIN: _NO_ANGLES,
    **dict.fromkeys((BED_TYPE_CARESSE_LIMOSS, BED_TYPE_STAWETT_REMOTE), replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        session_bound_stop=True, allow_position_estimates=False,
    )),
    BED_TYPE_FSM_RELAX: _NO_ANGLES,
    BED_TYPE_BANVILLE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        single_command_target=True, single_address_native_both=False, connection_timeout=5,
    ),
    BED_TYPE_CALMA: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True),
    BED_TYPE_FLEXSTEEL_PULSE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True,
        scoped_hold_release=True, persistent_connection=True, allow_position_estimates=False,
    ),
    BED_TYPE_DANDY_HOME: replace(
        _NO_ANGLES, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False,
    ),
    BED_TYPE_HOMELINK: BedTraits(
        position_feedback=True, owns_device_info_reads=True, single_command_target=True,
        allow_position_estimates=False, max_angles=HOMELINK_MAX_ANGLES,
    ),
    # Unit list, end of travel and motion are known only while connected.
    BED_TYPE_SOFASIS_HOME: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    # The app holds its link, and a saved position keeps moving the bed after its one frame.
    BED_TYPE_AUPING: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    **{
        bed_type: replace(
            _NO_ANGLES_SCOPED,
            owns_device_info_reads=True,
            cancellation_only_stop=True,
            scoped_hold_release=True,
            single_command_target=True,
            reconnect_delay=2,
            connection_timeout=15,
        )
        for bed_type in (BED_TYPE_MEDELI, BED_TYPE_LACE_SMART_BED)
    },
    # As above: the app holds its link, and a preset is one frame.
    BED_TYPE_LEISI: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    # The app holds its link too, and its modes run on after their one frame.
    BED_TYPE_MOBE_MOTIONBED: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
    ),
    BED_TYPE_MOK_PLANET: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    # The app holds its link too. A fresh one does not know which massage runs.
    BED_TYPE_MOTECK_BED_CONTROL: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_EMONS: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True),
    BED_TYPE_EASY_REST: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True),
    BED_TYPE_FURNIMOVE: _NO_ANGLES,
    # Massage adjustments require the timer state received on this connection.
    BED_TYPE_JALON: _NO_ANGLES_SCOPED,
    BED_TYPE_GLIDEAWAY_MOTION: _NO_ANGLES,
    # The app exposes raw motor-index/desk reports, without a proven mapping to
    # the generic head/back/legs/feet angle entities.
    BED_TYPE_GMMOTOR: _NO_ANGLES_SCOPED,
    BED_TYPE_GMMOTOR_SLEEP_MM: _NO_ANGLES_PERSISTENT,
    BED_TYPE_GMMOTOR_SLEEP_SXB: _NO_ANGLES_PERSISTENT,
    BED_TYPE_GALAXY: _NO_ANGLES,
    **dict.fromkeys(RICHMAT_REMOTE_APPS, replace(_NO_ANGLES_SCOPED, connection_timeout=5)),
    BED_TYPE_ATLAS_LIFT: _NO_ANGLES,
    BED_TYPE_AVOCADO_2: replace(
        _NO_ANGLES_SCOPED, connection_timeout=5, owns_device_info_reads=True,
        single_address_native_both=False, session_bound_stop=True,
    ),
    BED_TYPE_AVOCADO_PLUS: replace(
        _NO_ANGLES_SCOPED, connection_timeout=5, owns_device_info_reads=True,
        single_address_native_both=False, session_bound_stop=True,
    ),
    BED_TYPE_PURELY_SLEEP: _NO_ANGLES_SCOPED,
    BED_TYPE_TOPCARE: _NO_ANGLES,
    BED_TYPE_SMART_BASE: _NO_ANGLES_SCOPED,
    BED_TYPE_BEDTECH_BED_CONTROL: _NO_ANGLES_SCOPED,
    BED_TYPE_RICHMAT_EASY_REST: _NO_ANGLES_SCOPED,
    BED_TYPE_COMFORT_BED: replace(_NO_ANGLES_SCOPED, connection_timeout=5, owns_device_info_reads=True),
    BED_TYPE_GOODVIBE: _NO_ANGLES,
    BED_TYPE_MLILY: _NO_ANGLES,
    "majestichome": _NO_ANGLES,
    BED_TYPE_OKIMIKI: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_BOBPOWERBASE: replace(_NO_ANGLES, connection_scoped_state=True, single_address_native_both=False, connection_timeout=5),
    BED_TYPE_MLILY0: replace(_NO_ANGLES, connection_scoped_state=True),
    BED_TYPE_MLILY_CLASSIC: replace(
        _NO_ANGLES_SCOPED, single_command_target=True, single_address_native_both=False,
        cancellation_only_stop=True,
    ),
    BED_TYPE_MLILY_REMOTE: replace(_NO_ANGLES, connection_scoped_state=True, single_address_native_both=False),
    BED_TYPE_HJBED: _NO_ANGLES,
    BED_TYPE_JEROME_ADJUSTABLE_BASE: replace(
        _NO_ANGLES_SCOPED, connection_timeout=JEROME_CONNECT_TIMEOUT_S, session_bound_stop=True,
    ),
    BED_TYPE_RICHMAT_APP: _NO_ANGLES,
    BED_TYPE_RICHMAT_APP_SLEEP: _NO_ANGLES,
    BED_TYPE_HUSH_BASE: _NO_ANGLES,
    "silksnow": BedTraits(no_angle_feedback=True, connection_scoped_state=True, connection_timeout=5.0),
    "luuna": _NO_ANGLES_SCOPED,
    "air_pedic": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        session_bound_stop=True,
    ),
    "kingsdown": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    "mianchong_sleep": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        allow_position_estimates=False, connection_timeout=10,
    ),
    "instant_comfort": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    "personal_comfort": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    "aminach": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    BED_TYPE_AMINACH_CONTROL: replace(
        _NO_ANGLES_SCOPED, connection_timeout=5.0, owns_device_info_reads=True,
        session_bound_stop=True, allow_position_estimates=False,
    ),
    BED_TYPE_AMINACH_BASIC: replace(
        _NO_ANGLES_SCOPED,
        owns_device_info_reads=True,
        single_address_native_both=False,
        cancellation_only_stop=True,
    ),
    BED_TYPE_AEROFLEX_BED: replace(
        _NO_ANGLES_SCOPED, session_bound_stop=True, single_address_native_both=False,
        owns_device_info_reads=True,
    ),
    **dict.fromkeys(MOTECK_ADAPTER_BED_TYPES, replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, allow_position_estimates=False,
    )),
    **dict.fromkeys((BED_TYPE_RIZE_AVIADA, *IFLEX_RECEIVER_KEYS), replace(
        _NO_ANGLES_SCOPED,
        owns_device_info_reads=True,
        single_address_native_both=False,
        cancellation_only_stop=True,
    )),
    "ifit": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, connection_timeout=5),
    "leva": replace(_NO_ANGLES_SCOPED, connection_timeout=15.0, owns_device_info_reads=True),
    "mline": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "meise_motion": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        connection_timeout=8, session_bound_stop=True,
    ),
    "sinca_comfort": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=8),
    "luniosmart": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "sleep_evolution": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "wsilver_legacy": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "gmcontrol": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "zero_g": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "mlily_legacy": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "rmcontrol_legacy": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_LIKIMIO: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_FLEXX_LINK: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "flexx_motion": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "awmotion": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "dreamsense": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_XPBASE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5, session_bound_stop=True,
    ),
    BED_TYPE_NORDIC_ERGO: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5, session_bound_stop=True,
    ),
    "muuegm": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "saatva": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    "thrivesleep": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "super_colchones": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "ergobq": replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, session_bound_stop=True, reconnect_delay=1.0,
    ),
    "sonicsleep": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    "hush_remote": _NO_ANGLES,
    BED_TYPE_HUSH_SLEEP_MM: _NO_ANGLES,
    BED_TYPE_HUSH_SLEEP_SXB: _NO_ANGLES,
    BED_TYPE_ISLEEP: _NO_ANGLES_SCOPED,
    BED_TYPE_KOMFYD: _NO_ANGLES_SCOPED,
    BED_TYPE_KOMFYD_SEATING: replace(
        _NO_ANGLES_SCOPED, cancellation_only_stop=True, session_bound_stop=True,
        scoped_hold_release=True, allow_position_estimates=False,
    ),
    BED_TYPE_COMFYDS: _NO_ANGLES_SCOPED,
    BED_TYPE_RIZE: _NO_ANGLES_SCOPED,
    BED_TYPE_JENSEN: _PERCENT_FEEDBACK_SCOPED,
    BED_TYPE_JIECANG: _SCOPED,
    BED_TYPE_JIECANG_APP: _NO_ANGLES_SCOPED,
    BED_TYPE_KAIDI: _SCOPED,
    # Keeson and OKIN FFE share KeesonController, which reports
    # percentages. Only the Ergomotion variant reports positions.
    BED_TYPE_KEESON: BedTraits(percentage_positions=True, connection_scoped_state=True),
    # LP Comfort Connect needs its bond on every reconnect (#385, #709), so it
    # stays connected between commands and holds the link once a reconnect stalls.
    BED_TYPE_LEGGETT_GEN2: BedTraits(costly_reconnect=True),
    BED_TYPE_LP_COMFORT: BedTraits(no_angle_feedback=True, connection_scoped_state=True),
    BED_TYPE_LEGGETT_LP_LEGACY: _NO_ANGLES,
    # The automatic route usually resolves to Gen2, so assume it until connected.
    BED_TYPE_LEGGETT_PLATT: BedTraits(costly_reconnect=True),
    BED_TYPE_LEGGETT_WILINKE: _SCOPED,
    BED_TYPE_LIMOSS: BedTraits(position_feedback=True, connection_scoped_state=True),
    BED_TYPE_LIMOSS_REMOTE: _NO_ANGLES,
    BED_TYPE_AMBIENT: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_AVANTI_MOTION: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    BED_TYPE_NEOMOTION: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    BED_TYPE_VITAPUR_RISEPRO: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    BED_TYPE_DREAM_MOTION: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    BED_TYPE_DREAM_RELAX: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    BED_TYPE_DREAM_COMFORT: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    BED_TYPE_SMART_BED_LEA: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    BED_TYPE_DUROFLEX_WAVE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, single_command_target=True,
    ),
    "progressive_sleep": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False),
    BED_TYPE_DREAMOTION_SMART: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False, cancellation_only_stop=True),
    BED_TYPE_VINDO: BedTraits(
        position_feedback=True, percentage_positions=True, owns_device_info_reads=True
    ),
    **dict.fromkeys(OKIN_GATEWAY_APP_TYPES, replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True,
    )),
    BED_TYPE_HASTENS: replace(
        _NO_ANGLES, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True,
    ),
    BED_TYPE_DAUPHIN: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True,
    ),
    BED_TYPE_DEWERT_SMART_REMOTE: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        session_bound_stop=True, scoped_hold_release=True, allow_position_estimates=False,
    ),
    BED_TYPE_AI_MATTRESS: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, allow_position_estimates=False, persistent_connection=True,
    ),
    BED_TYPE_SENSAI: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True, allow_position_estimates=False, persistent_connection=True,
    ),
    **dict.fromkeys(LOWRIDER_CODEC_BED_TYPES, replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, allow_position_estimates=False,
    )),
    # Presets run on after their frames, so the link stays up for Stop.
    BED_TYPE_SLEEP_SMARTER: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        allow_position_estimates=False,
    ),
    # Open and Close run on after their frame, so the link stays up for Stop.
    BED_TYPE_LENART_WALL_BED: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        allow_position_estimates=False, connection_timeout=5,
    ),
    BED_TYPE_LUNA: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
        session_bound_stop=True, scoped_hold_release=True, allow_position_estimates=False,
    ),
    BED_TYPE_HILDING_ANDERS: replace(
        _NO_ANGLES, owns_device_info_reads=True, single_address_native_both=False,
        cancellation_only_stop=True,
    ),
    "ar_connect": replace(_NO_ANGLES_SCOPED, persistent_connection=True, owns_device_info_reads=True, cancellation_only_stop=True, single_address_native_both=False, single_command_target=True),
    BED_TYPE_LINAK: BedTraits(
        position_feedback=True,
        angle_sensors=True,
        passive_position_reconciliation=True,
        pairing_window_at_power_on=True,
    ),
    BED_TYPE_ADAPTIQ: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, allow_position_estimates=False,
        queue_conflicting_commands=True, connection_timeout=35,
    ),
    # Pressure is polled only on a held link, like the app's pump tab.
    BED_TYPE_LOGICDATA_AIR_PUMP: _NO_ANGLES_SCOPED,
    BED_TYPE_LOGICDATA_APP: _NO_ANGLES_SCOPED,
    BED_TYPE_SILVERMOTION: _NO_ANGLES_SCOPED,
    BED_TYPE_MALOUF_APP: _NO_ANGLES_SCOPED,
    BED_TYPE_MOTION_BED: _NO_ANGLES_SCOPED,
    BED_TYPE_ELECTROBED: replace(_NO_ANGLES, single_address_native_both=False),
    BED_TYPE_BEYOSA: replace(_NO_ANGLES, cancellation_only_stop=True, single_address_native_both=False),
    BED_TYPE_MOTOMOTION: _NO_ANGLES,
    BED_TYPE_OCTO: _SCOPED,
    BED_TYPE_COSYWORLD: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=7, cancellation_only_stop=True),
    BED_TYPE_SWISS_SENSE: replace(
        _NO_ANGLES, cancellation_only_stop=True, single_address_native_both=False,
    ),
    BED_TYPE_OCTO_INTELLIGENT_HOME: replace(
        _NO_ANGLES, cancellation_only_stop=True, single_address_native_both=False,
    ),
    BED_TYPE_PMT: replace(
        _NO_ANGLES,
        cancellation_only_stop=True,
        single_address_native_both=False,
        allow_position_estimates=False,
    ),
    # Saved as okin_cb24 until schema 5.7; earlier migration steps read its defaults.
    "okin_cb24": _SCOPED,
    "smartbed": replace(_SCOPED, no_angle_feedback=True),
    BED_TYPE_OKIN_CST: _NO_ANGLES_SCOPED,
    BED_TYPE_OKIN_ORE: _SCOPED,
    # The stair receiver times out on idle reconnects (#344).
    BED_TYPE_OKIN_RF_ECO_BT: _NO_ANGLES_PERSISTENT,
    BED_TYPE_OKIN_UUID: _ANGLE_FEEDBACK_SCOPED,
    BED_TYPE_MATTRESS1ST: replace(
        _NO_ANGLES_SCOPED,
        owns_device_info_reads=True,
        single_address_native_both=False,
        cancellation_only_stop=True,
    ),
    BED_TYPE_REVERIE: replace(_ANGLE_FEEDBACK_SCOPED, max_angles=_REVERIE_MAX_ANGLES),
    **dict.fromkeys((BED_TYPE_REVERIE_REMOTE, BED_TYPE_SERTA_MOTION_SIGNATURE), replace(
        _NO_ANGLES, allow_position_estimates=False, owns_device_info_reads=True,
        scoped_hold_release=True, single_address_native_both=False, session_bound_stop=True,
        cancellation_only_stop=True,
    )),
    BED_TYPE_REVERIE_NIGHTSTAND: BedTraits(
        position_feedback=True,
        percentage_positions=True,
        angle_sensors=True,
        connection_scoped_state=True,
        max_angles=_REVERIE_MAX_ANGLES,
    ),
    # Either module, shown on the app's 0-100 scale. The live link picks the module.
    BED_TYPE_SKYE_NIGHTSTAND: BedTraits(
        position_feedback=True,
        percentage_positions=True,
        angle_sensors=True,
        connection_scoped_state=True,
        single_address_native_both=False,
        session_bound_stop=True,
        owns_device_info_reads=True,
    ),
    BED_TYPE_PURPLE_POWERBASE: BedTraits(
        position_feedback=True,
        percentage_positions=True,
        angle_sensors=True,
        connection_scoped_state=True,
        single_address_native_both=False,
    ),
    # Positions and the other feedback arrive only on a live mesh session.
    BED_TYPE_REVERIE_PAIRLINK: BedTraits(
        position_feedback=True,
        percentage_positions=True,
        angle_sensors=True,
        connection_scoped_state=True,
    ),
    "richmat_sleep_receiver": _NO_ANGLES_PERSISTENT,
    # Head and foot angles come from the app's pulse lookup tables (#239).
    BED_TYPE_QPLUS_APP: BedTraits(
        position_feedback=True,
        max_angles={"back": QPLUS_HEAD_MAX_ANGLE, "legs": QPLUS_FOOT_MAX_ANGLE},
    ),
    "members_mark": BedTraits(
        position_feedback=True,
        connection_scoped_state=True,
        session_bound_stop=True,
        shared_motor_resource=True,
        max_angles={"back": 60, "legs": 32},
    ),
    # Saved as sbi until schema 5.9; earlier migration steps read its defaults.
    "sbi": BedTraits(position_feedback=True),
    BED_TYPE_SERENITY: _NO_ANGLES,
    # Saved as serta until schema 5.10; earlier migration steps read its defaults.
    "serta": BedTraits(percentage_positions=True),
    BED_TYPE_SERTA_MP_REMOTE: BedTraits(
        position_feedback=True,
        max_angles={
            "back": SERTA_MP_REMOTE_BACK_MAX_ANGLE,
            "legs": SERTA_MP_REMOTE_LEGS_MAX_ANGLE,
        },
    ),
    "meisemobell": replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_timeout=5),
    BED_TYPE_MINAMOTO: _NO_ANGLES_SCOPED,
    BED_TYPE_SIMMONS: _NO_ANGLES,
    BED_TYPE_SIMMONS_BLUE: replace(_NO_ANGLES, connection_timeout=5.0),
    BED_TYPE_LACLOUD_PHARAOH: replace(_NO_ANGLES_SCOPED, single_address_native_both=False),
    BED_TYPE_SIMMONS_PLUS: replace(
        _NO_ANGLES_SCOPED, connection_timeout=10.0, single_address_native_both=False,
    ),
    BED_TYPE_SLEEP_NUMBER: _PERCENT_FEEDBACK_SCOPED,
    # MCR exposes positions only for actuators foundation discovery proves.
    BED_TYPE_SLEEP_NUMBER_MCR: BedTraits(
        position_feedback=True, percentage_positions=True, persistent_connection=True
    ),
    BED_TYPE_SLEEPSTAR: _PERCENT_FEEDBACK_SCOPED,
    BED_TYPE_SLEEP_SPA: replace(
        _PERCENT_FEEDBACK_SCOPED, owns_device_info_reads=True,
        single_address_native_both=False, session_bound_stop=True,
    ),
    BED_TYPE_SLEEPTRACKER: _NO_ANGLES,
    # Only the BOX25 control boxes report head, foot and lumbar; the controller
    # narrows the others.
    BED_TYPE_SLEEPYS_ELITE_APP: BedTraits(position_feedback=True, percentage_positions=True),
    BED_TYPE_SLEEPYS_BOX25: _PERCENT_FEEDBACK_SCOPED,
    # The app gives up on a connect attempt after its own timeout.
    BED_TYPE_STARCODE_ABM5_4: BedTraits(
        no_angle_feedback=True,
        connection_scoped_state=True,
        connection_timeout=STARCODE_APP_CONNECTION_TIMEOUT_SECONDS,
    ),
    # Head, foot and lumbar percentages, read only: the app has no way to set one.
    BED_TYPE_STARCODE_M1X12: BedTraits(position_feedback=True, percentage_positions=True),
    BED_TYPE_STARCODE_M5X5: BedTraits(position_feedback=True, percentage_positions=True),
    "ai_bed": replace(_SCOPED, cancellation_only_stop=True),
    BED_TYPE_MPE_V2: replace(
        _NO_ANGLES_SCOPED,
        cancellation_only_stop=True,
        single_address_native_both=False,
        owns_device_info_reads=True,
    ),
    # Single-shot Open/Close/Stop runs until STOP or end of travel; reports 0-100% position.
    BED_TYPE_STAGEHANDS: BedTraits(
        position_feedback=True,
        percentage_positions=True,
        angle_sensors=False,
        allow_position_estimates=False,
        connection_scoped_state=True,
        owns_device_info_reads=True,
        single_address_native_both=False,
        single_command_target=True,
    ),
    BED_TYPE_SUTA: _SCOPED,
    BED_TYPE_SUTA_INTRETECH: BedTraits(
        position_feedback=True,
        angle_sensors=False,
        connection_scoped_state=True,
        owns_device_info_reads=True,
        cancellation_only_stop=True,
        session_bound_stop=True,
        max_angles={"back": 65.0, "legs": 40.0, "head": 56.0},
    ),
    BED_TYPE_TRUEMOTION: replace(_NO_ANGLES_SCOPED, connection_timeout=8),
    BED_TYPE_SUTA_KING_KOIL: replace(_NO_ANGLES_SCOPED, connection_timeout=8),
    BED_TYPE_SVANE: _SCOPED,
    BED_TYPE_JOBS: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_TRANQUIL: _NO_ANGLES,
    BED_TYPE_RESTFUL: replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True),
    BED_TYPE_RIZE_REMEDY_II: _NO_ANGLES,
    **dict.fromkeys(
        OKIN_LEGACY_REMOTE_BED_TYPES,
        replace(
            _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
            single_address_native_both=False, allow_position_estimates=False,
        ),
    ),
    BED_TYPE_LATTOFLEX: replace(
        _NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True,
        single_address_native_both=False, allow_position_estimates=False,
    ),
    BED_TYPE_VIBRADORM: BedTraits(position_feedback=True, connection_scoped_state=True),
    BED_TYPE_VIBRADORM_APP: _NO_ANGLES_SCOPED,
    BED_TYPE_VMATBASIC: _NO_ANGLES_SCOPED,
    BED_TYPE_ZSERIES: _NO_ANGLES,
}

# Keeson routes that may resolve to a connection-scoped controller before connecting.
_KEESON_SCOPED_VARIANTS: Final = frozenset(
    {None, "", VARIANT_AUTO, KEESON_VARIANT_ERGOMOTION, KEESON_VARIANT_SINO, *ORE_GATT_ROUTED_VARIANTS}
)
_GOODVIBE_SLEEP_SENSORS: Final = frozenset({"sleep_rm", "sleep_hj"})
# Classic Richmat apps whose "sleep" variant is the separate sleep receiver.
_SLEEP_RECEIVER_BED_TYPES: Final = ("richmat_nisco", "richmat_mlily_supreme", "bedtech_classic")

# Bed types that are not adjustable beds. Every other bed type is a bed.
_KINDS: Final[dict[str, DeviceKind]] = {
    BED_TYPE_FLEXSTEEL_PULSE: DeviceKind.SEAT,
    BED_TYPE_KOMFYD_SEATING: DeviceKind.SEAT,
    "smart_comfort_synargy": DeviceKind.SEAT,
    "smart_comfort_synergy": DeviceKind.SEAT,
    BED_TYPE_MOTOMOTION: DeviceKind.SEAT,
    BED_TYPE_PMT: DeviceKind.SEAT,
    BED_TYPE_SOFASIS_HOME: DeviceKind.SEAT,
    # A loft stair, and the ELEVATE lift that raises a whole bed.
    BED_TYPE_OKIN_RF_ECO_BT: DeviceKind.LIFT,
    "star_elevate": DeviceKind.LIFT,
    BED_TYPE_STAGEHANDS: DeviceKind.LIFT,
    BED_TYPE_LENART_WALL_BED: DeviceKind.WALL_BED,
    BED_TYPE_ADAPTIQ: DeviceKind.MATTRESS,
    "ahb_mybed_pump": DeviceKind.MATTRESS,
    BED_TYPE_ORTHO_WELL: DeviceKind.MATTRESS,
    BED_TYPE_ORTHOWELL_SMART: DeviceKind.MATTRESS,
    BED_TYPE_FITBED: DeviceKind.MATTRESS,
    BED_TYPE_SLEEP_AZ: DeviceKind.MATTRESS,
    **dict.fromkeys(GLAMOUR_BED_TYPES, DeviceKind.MATTRESS),
    "aireloom_adapt": DeviceKind.MATTRESS,
    "ibedflex": DeviceKind.MATTRESS,
    "airwavy": DeviceKind.MATTRESS,
    "auto_pilot_2": DeviceKind.MATTRESS,
    "bryte": DeviceKind.MATTRESS,
    "bryte_sleep": DeviceKind.MATTRESS,
    "intex": DeviceKind.MATTRESS,
    BED_TYPE_LOGICDATA_AIR_PUMP: DeviceKind.MATTRESS,
    "myisense_pump": DeviceKind.MATTRESS,
    BED_TYPE_NEUMA: DeviceKind.MATTRESS,
    BED_TYPE_EMMA_MOTION: DeviceKind.MATTRESS,
    BED_TYPE_SMATIC: DeviceKind.MATTRESS,
    BED_TYPE_TERALIFE: DeviceKind.MATTRESS,
    BED_TYPE_TEC_MOON: DeviceKind.MATTRESS,
    "saatva_solaire": DeviceKind.MATTRESS,
    "smart_air_bed": DeviceKind.MATTRESS,
    "smart_mattress_pro": DeviceKind.MATTRESS,
    "smart_zone_bed": DeviceKind.MATTRESS,
    "smartlife": DeviceKind.MATTRESS,
    "king_care": DeviceKind.MATTRESS,
    "ghostbed_topper": DeviceKind.MATTRESS,
    "massage_mattress": DeviceKind.MATTRESS,
    "fangchuibo": DeviceKind.MATTRESS,
    BED_TYPE_VIBRA_SONIC: DeviceKind.MATTRESS,
    BED_TYPE_VIBRASONIC: DeviceKind.MATTRESS,
    BED_TYPE_CASPER_SLEEP_MM: DeviceKind.SENSOR,
    BED_TYPE_CASPER_SLEEP_SXB: DeviceKind.SENSOR,
    BED_TYPE_GMMOTOR_SLEEP_MM: DeviceKind.SENSOR,
    BED_TYPE_GMMOTOR_SLEEP_SXB: DeviceKind.SENSOR,
    BED_TYPE_HUSH_SLEEP_MM: DeviceKind.SENSOR,
    BED_TYPE_HUSH_SLEEP_SXB: DeviceKind.SENSOR,
    BED_TYPE_RICHMAT_APP_SLEEP: DeviceKind.SENSOR,
    "richmat_sleep_receiver": DeviceKind.SENSOR,
    "casper_remote": DeviceKind.REMOTE,
    "hush_remote": DeviceKind.REMOTE,
}
# Protocol variants whose kind differs from their bed type's.
# SmartBed headboards recall bed positions and CHEERS storage platforms are
# part of the bed itself, so both keep BED.
_VARIANT_KINDS: Final[dict[tuple[str, str], DeviceKind]] = {
    **{
        (BED_TYPE_FLEXSTEEL_PULSE, key): DeviceKind.BED
        for key, model in flexsteel_pulse.MODELS.items()
        if model.wire in (
            flexsteel_pulse.Wire.CB24, flexsteel_pulse.Wire.CB25,
            flexsteel_pulse.Wire.CB37, flexsteel_pulse.Wire.F23,
        )
    },
    (BED_TYPE_FLEXSTEEL_PULSE, "elevate"): DeviceKind.LIFT,
    **{(BED_TYPE_FLEXSTEEL_PULSE, key): DeviceKind.DESK if model.desk else DeviceKind.TV_LIFT
       for key, model in smartoffice.OFFICE_MODELS.items()},
    **{(BED_TYPE_SMARTOFFICE, key): DeviceKind.DESK if model.desk else DeviceKind.TV_LIFT
       for key, model in smartoffice.OFFICE_MODELS.items()},
    (BED_TYPE_KEESON, KEESON_VARIANT_SIMON_LI): DeviceKind.SEAT,
    (BED_TYPE_KEESON, KEESON_VARIANT_OKIN_SEATING): DeviceKind.SEAT,
    **{
        (BED_TYPE_OKIN_REMOTE_BTS, f"seating-{motors}"): DeviceKind.SEAT
        for motors in range(1, 5)
    },
    # Both OKIN routes offer the same four numbered chair handsets.
    **{
        (bed_type, handset): DeviceKind.SEAT
        for bed_type in (BED_TYPE_OKIN_REMOTE_BTS, BED_TYPE_OKIN_UUID)
        for handset in ("84562", "84563", "84564", "84582")
    },
    # The sofas of the RMT-Relax and GERBRSI apps.
    **{
        (bed_type, str(number)): DeviceKind.SEAT
        for bed_type, models in relax_remote.MODELS.items()
        for number, model in models.items()
        if model.seat
    },
    # The heated bed of the Enwo app has no motors.
    **{
        (bed_type, str(number)): DeviceKind.MATTRESS
        for bed_type, models in relax_remote.MODELS.items()
        for number, model in models.items()
        if not model.axes
    },
    (BED_TYPE_RICHMAT_APP, "FWRM"): DeviceKind.DESK,
    (BED_TYPE_RICHMAT_APP, "WFRM"): DeviceKind.DESK,
    (BED_TYPE_STAGEHANDS, "wally"): DeviceKind.WALL_BED,
    **{
        (app, product): kind
        for app in RICHMAT_REMOTE_APPS
        for kind, products in (
            (DeviceKind.SEAT, richmat_remote_apps.SEATS), (DeviceKind.LIFT, richmat_remote_apps.STANDS),
        )
        for product in products & richmat_remote_apps.products(app).keys()
    },
    # A receiver used only for the powered waist pad.
    ("richmat_thomas", "model_waist"): DeviceKind.MATTRESS,
    **{
        (bed_type, model): DeviceKind.MATTRESS
        for bed_type in ("ai_bed", BED_TYPE_MPE_V2)
        for model in ADAPTIVE_MODELS
    },
    **{(BED_TYPE_BTVIBRO, app): DeviceKind.MATTRESS for app in BTVIBRO_MATTRESSES},
    (BED_TYPE_LUNA, "meimeng"): DeviceKind.MATTRESS,
    (BED_TYPE_LUNA, "sino_mattress"): DeviceKind.MATTRESS,
    # The air units, as opposed to the bases the same apps control.
    **{
        ("air_pedic", air_unit): DeviceKind.MATTRESS
        for air_unit in ("anm", "ras", "comfort_anm", "comfort_ras")
    },
    ("kingsdown", "pump"): DeviceKind.MATTRESS,
    ("mianchong_sleep", "air_mattress"): DeviceKind.MATTRESS,
    **{
        (BED_TYPE_HEKA, model): DeviceKind.MATTRESS
        for model in heka.CHOICES if model not in heka.BASES
    },
    **{
        (bed_type, model): kind
        for bed_type in ZLEEP_BED_TYPES
        for kind, models in (
            (DeviceKind.MATTRESS, zleep.MATTRESS_KEYS), (DeviceKind.PILLOW, zleep.PILLOW_KEYS),
        )
        for model in models
    },
    **{
        (bed_type, air_unit): DeviceKind.MATTRESS
        for bed_type in ("personal_comfort", "instant_comfort")
        for air_unit in ("anm3", "anm5", "ra")
    },
    # Airbag and water temperature units; a hub also reaches the frame.
    **{
        (BED_TYPE_TALY, key): DeviceKind.MATTRESS
        for key, profile in TALY_PROFILES.items()
        if profile.family in (TalyFamily.AIRBAG, TalyFamily.TEMPERATURE)
    },
    (BED_TYPE_STAREEP, "mi70"): DeviceKind.MATTRESS,
    ("ar_connect", "headboard"): DeviceKind.HEADBOARD,
    (BED_TYPE_DOUBLESLEEP, "p3"): DeviceKind.SENSOR,
    **{
        (bed_type, variant): DeviceKind.SENSOR
        for bed_type in (BED_TYPE_GOODVIBE, BED_TYPE_MLILY)
        for variant in _GOODVIBE_SLEEP_SENSORS
    },
    **{(bed_type, "sleep"): DeviceKind.SENSOR for bed_type in _SLEEP_RECEIVER_BED_TYPES},
}


def bed_traits(bed_type: str | None, protocol_variant: str | None = None) -> BedTraits:
    """Return the static traits of a bed type and protocol variant."""
    if not bed_type:
        return _NONE
    bed_type, protocol_variant = resolve_folded_route(bed_type, protocol_variant)
    resolved = resolve_explicit_bed_type(bed_type, protocol_variant)
    traits = _route_traits(resolved, protocol_variant)
    kind = _VARIANT_KINDS.get((resolved, protocol_variant or ""), _KINDS.get(resolved, DeviceKind.BED))
    return traits if traits.kind is kind else replace(traits, kind=kind)


def _route_traits(resolved: str, protocol_variant: str | None) -> BedTraits:
    """Return a route's traits apart from its kind."""
    traits = _BED_TRAITS.get(resolved, _NONE)
    if resolved == BED_TYPE_HEKA and protocol_variant in heka.BASES:
        return replace(traits, no_angle_feedback=False, position_feedback=True, angle_sensors=True,
                       cancellation_only_stop=False)
    if resolved == "mianchong_sleep" and protocol_variant == "air_mattress":
        return replace(traits, cancellation_only_stop=True)
    if resolved == BED_TYPE_BTVIBRO and protocol_variant in BTVIBRO_MATTRESSES:
        # Nothing moves, and no setting replaces another.
        return replace(traits, cancellation_only_stop=True, queue_conflicting_commands=True)
    if resolved in ZLEEP_BED_TYPES and protocol_variant == "k1":
        return replace(traits, no_angle_feedback=False, position_feedback=True,
                       percentage_positions=True, cancellation_only_stop=False)
    if resolved == "smartlife":
        from .profiles.berex import APP as BEREX
        from .profiles.smartlife import MOBILE_APPS

        if protocol_variant == BEREX:
            return replace(traits, cancellation_only_stop=False)
        if protocol_variant in MOBILE_APPS:
            return replace(
                traits, connection_timeout=5, reconnect_delay=5, queue_conflicting_commands=True
            )
    if resolved == BED_TYPE_LUNA and protocol_variant == "aidi":
        return replace(traits, no_angle_feedback=False, position_feedback=True, angle_sensors=True)
    if resolved == BED_TYPE_STAREEP and (protocol_variant or "").startswith("mi"):
        return replace(
            traits,
            cancellation_only_stop=True,
            stop_after_cleanup_error=protocol_variant in MI_MOTOR_MODELS,
        )
    if resolved in RICHMAT_REMOTE_APPS:
        remote = richmat_remote_apps.products(resolved).get(protocol_variant or "")
        # Only a few products have a key that moves both sides at once.
        traits = replace(traits, single_address_native_both=remote is not None and remote.sides == 3)
        if richmat_remote_apps.pages(resolved, protocol_variant or "").travel:
            return replace(
                traits, no_angle_feedback=False, position_feedback=True, percentage_positions=True
            )
        return traits
    if resolved == BED_TYPE_RICHMAT_APP:
        from .profiles.richmat import GARVEE_VARIANT

        if protocol_variant == GARVEE_VARIANT:
            return _NO_ANGLES_SCOPED
    if resolved == "ar_connect" and protocol_variant == "headboard":
        return replace(traits, single_command_target=False)
    if resolved == BED_TYPE_LINAK and protocol_variant == "iloom":
        return replace(
            _NO_ANGLES_SCOPED, owns_device_info_reads=True, single_address_native_both=False,
            session_bound_stop=True,
        )
    if resolved == BED_TYPE_LINAK and protocol_variant in {"carpe_diem", "tempur_relax"}:
        return replace(_NO_ANGLES_SCOPED, owns_device_info_reads=True, cancellation_only_stop=True)
    if resolved == BED_TYPE_LINAK and protocol_variant == "bed_control_6_2":
        return replace(
            _NO_ANGLES_SCOPED, owns_device_info_reads=True, connection_scoped_state=True,
            session_bound_stop=True, cancellation_only_stop=True, single_address_native_both=False,
        )
    if resolved == "richmat_classic_apps" and protocol_variant == "lp2":
        return replace(traits, owns_device_info_reads=True)
    if resolved == "richmat_classic_apps" and protocol_variant == "jerome2":
        return replace(traits, single_address_native_both=False)
    if resolved == BED_TYPE_RICHMAT_CLASSIC_APPS and protocol_variant == "axisdrive":
        return replace(traits, session_bound_stop=True)
    if resolved == "richmat_classic_apps" and protocol_variant == "tss_remote":
        from .profiles.tss_remote import CONNECTION_TIMEOUT_S

        return replace(
            traits, single_address_native_both=False, owns_device_info_reads=True,
            connection_scoped_state=True, connection_timeout=CONNECTION_TIMEOUT_S,
        )
    if resolved == BED_TYPE_RICHMAT_CLASSIC_APPS and protocol_variant == "svenson":
        return replace(traits, session_bound_stop=True)
    if richmat_blbm.is_route(resolved, protocol_variant):
        return replace(traits, session_bound_stop=True)
    if resolved == "richmat_classic_apps" and protocol_variant == "dreamlab2":
        return replace(traits, single_address_native_both=False, owns_device_info_reads=True)
    if resolved == "solace" and protocol_variant == "sleep_sophie":
        return replace(
            traits, no_angle_feedback=True, connection_scoped_state=True,
            owns_device_info_reads=True, session_bound_stop=True,
        )
    if resolved == "solace" and protocol_variant in ("sophie", "flexirest"):
        return replace(traits, no_angle_feedback=True, connection_scoped_state=True, owns_device_info_reads=True)
    if resolved in _SLEEP_RECEIVER_BED_TYPES and protocol_variant == "sleep":
        return replace(traits, persistent_connection=True)
    if resolved == "bedtech" and protocol_variant not in (None, "", VARIANT_AUTO):
        return replace(_NO_ANGLES, cancellation_only_stop=True)
    if resolved == "askona":
        from .profiles.askona import CONNECT_TIMEOUT_S, PROFILES

        profile = PROFILES.get(protocol_variant or "", PROFILES["633"])
        head, foot = profile.max_head, profile.max_foot
        return replace(
            traits, connection_timeout=CONNECT_TIMEOUT_S,
            cancellation_only_stop=profile.seek_with_feedback,
            max_angles={"back": head, "head": head, "legs": foot, "feet": foot},
        )
    if resolved == BED_TYPE_KEESON:
        if protocol_variant is not None and protocol_variant in PURPLE_SMART_BASE_CHOICES:
            return replace(traits, no_angle_feedback=True, session_bound_stop=True)
        return replace(
            traits,
            position_feedback=protocol_variant == KEESON_VARIANT_ERGOMOTION,
            percentage_positions=protocol_variant not in ORE_COMFORT_BED_VARIANTS,
            connection_scoped_state=protocol_variant in _KEESON_SCOPED_VARIANTS or protocol_variant == KEESON_VARIANT_COMFORTFURNITURE,
            no_angle_feedback=traits.no_angle_feedback or protocol_variant in (
                KEESON_VARIANT_COMFORTFURNITURE, *ORE_CHECKED_VARIANTS,
            ),
        )
    if resolved in (BED_TYPE_GOODVIBE, BED_TYPE_MLILY):
        return replace(traits, connection_scoped_state=protocol_variant in _GOODVIBE_SLEEP_SENSORS)
    return traits


def bed_type_has_position_feedback(bed_type: str | None, protocol_variant: str | None) -> bool:
    """Return True if this bed type/variant combination reports motor positions.

    Callers that decide whether to create position entities, accept
    set_position calls, or probe for position feedback must all agree.
    """
    return bed_traits(bed_type, protocol_variant).position_feedback


def default_connection_mode(bed_type: str | None, protocol_variant: str | None = None) -> str:
    """Return the connection mode an entry runs when it stores none."""
    if not bed_type:
        return CONNECTION_MODE_IDLE
    return bed_traits(bed_type, protocol_variant).connection_mode


def connection_mode_is_fixed(bed_type: str | None, protocol_variant: str | None = None) -> bool:
    """Return True when the bed holds its link whatever the connection mode says."""
    return bed_traits(bed_type, protocol_variant).persistent_connection


def reads_positions(data: Mapping[str, object]) -> bool:
    """Return whether an entry (or paired side) reads the bed's position.

    The saved choice wins; without one, a bed reads its position exactly when
    its route reports one. Flows store the choice only when it differs.
    """
    stored = data.get(CONF_DISABLE_ANGLE_SENSING)
    if isinstance(stored, bool):
        return not stored
    bed_type = data.get(CONF_BED_TYPE)
    if bed_type == BED_TYPE_SHUS:
        return data.get(CONF_SHUS_LIFT_LAYOUT) in ("whole", "split")
    variant = data.get(CONF_PROTOCOL_VARIANT)
    return bed_type_has_position_feedback(
        bed_type if isinstance(bed_type, str) else None,
        variant if isinstance(variant, str) else None,
    )


def store_read_positions(data: dict[str, object], read: bool | None = None) -> None:
    """Save ``read`` (or keep the saved choice) only where it differs from the route.

    Changes ``data`` in place, so a bed whose route reports no position, or
    one reading as its route does, stores nothing.
    """
    if read is None:
        read = reads_positions(data)
    data.pop(CONF_DISABLE_ANGLE_SENSING, None)
    if read != reads_positions(data):
        data[CONF_DISABLE_ANGLE_SENSING] = not read


# Bed types that never read "Has massage": their controllers have no massage
# commands, or turn massage on themselves. tests/test_controller_contract.py
# keeps this in step with the controllers.
MASSAGE_SETTING_UNUSED_BED_TYPES: Final = frozenset(
    {
     BED_TYPE_AMBIENT, BED_TYPE_ATLAS_LIFT, BED_TYPE_BEDFLEX, BED_TYPE_AVOCADO_2, BED_TYPE_AVOCADO_PLUS, BED_TYPE_PURELY_SLEEP, BED_TYPE_TOPCARE, BED_TYPE_COMFORT_BED, BED_TYPE_SMART_BASE, BED_TYPE_BEDTECH_BED_CONTROL, BED_TYPE_RICHMAT_EASY_REST,
     "adjustable_bed", "adjustable_lumbar", "adjustamattress", "bailey_bed_control",
     BED_TYPE_ADJUSTABLE_LIFT_BED, BED_TYPE_ERGOBED, BED_TYPE_MOODBASE, BED_TYPE_VIVASLEEP, BED_TYPE_HOLLYWOOD_DREAMS, "l2motion", "bedgear", "bedjet_powerlayer", BED_TYPE_QMS_TRIMIX, "bedsense", "bf", "casper_base", "casper_remote",
     "casper_sleep_mm", "casper_sleep_sxb", "cherish", "comfort_enhancement3",
     "comfortbase", "coolbase", "customatic_clarity", "customatic_jeromes", BED_TYPE_CUSTOMATIC_DEMO,
     "customatic_remedy", "customatic_zseries", "diagnostic", "doublesleep", "emmas_remote", "ergo_slim",
     "enso2", "ergomotion_4", "ergomotion_app", "eshine", "fsm_relax", "galaxy", *RICHMAT_REMOTE_APPS,
     BED_TYPE_GMMOTORS_302,
     "glideaway_motion", "gmmotor", "gmmotor_sleep_mm", "gmmotor_sleep_sxb", "goodvibe",
     "hjbed", "hush_base", "hush_remote", "hush_sleep_mm", "hush_sleep_sxb", "jalon",
     "leggett_lp_legacy", BED_TYPE_ADAPTIQ, "logicdata_air_pump", "lotus_slimflex", "luuna", "malouf_app", "mlily", BED_TYPE_MLILY_CLASSIC,
     BED_TYPE_COSYWORLD, "motion_bed", "motomotion", "motosleep", "octo", "okin_motionbed", "okin_rf_eco_bt",
     "air_pedic", "kingsdown", "mianchong_sleep", BED_TYPE_BTVIBRO,
     "sven", "sinca_comfort", "omazz_adjusto_iii", "personal_comfort", "instant_comfort", "roewa", "avek", "bryte", "bryte_sleep", "active_sleep", "paramount", "qplus_app", "remacro", "resident", "reverie",
     BED_TYPE_REVERIE_REMOTE, BED_TYPE_SERTA_MOTION_SIGNATURE, "reverie_nightstand", BED_TYPE_PURPLE_POWERBASE, BED_TYPE_SKYE_NIGHTSTAND, "richmat_americanstar", "myside", "richmat_app", "richmat_app_sleep",
     "richmat_best_mattress", "richmat_blvd_home", "richmat_classic_apps",
     "richmat_harmony", "richmat_idealbed", "richmat_revive", "richmat_sleep_receiver",
     "richmat_tx", "rize_home", "rize_remedy_ii", "row_control", "ruf_betten",
     "restful", "serenity", "serta_mp_remote", BED_TYPE_MINAMOTO, "simmons", "sleep_number", "sleepstar",
     "sleeptracker", "sleepys_box15", "sleepys_box24", "smart_comfort_synargy",
     "awmotion", "dreamsense", BED_TYPE_NORDIC_ERGO, BED_TYPE_XPBASE, "dreamotion_smart", "smart_comfort_synergy", "solace", "saatva", "sonicsleep", "star_elevate", "starcode_abm5_4",
     "starcode_m1x12", "starcode_m5x5", "svane", "symphony", "symphony_sleep",
     "tempur_au", "tempur_curve", "timotion_ahf", "tranquil", "vmatbasic",
     BED_TYPE_AUPING, BED_TYPE_SOFASIS_HOME, BED_TYPE_MOBE_MOTIONBED, BED_TYPE_MOK_PLANET, BED_TYPE_MOTECK_BED_CONTROL, "myisense", "myisense_pump", BED_TYPE_NEUMA, BED_TYPE_TERALIFE, BED_TYPE_TEC_MOON, BED_TYPE_EMMA_MOTION, BED_TYPE_SMATIC, "ahb_mybed", "ahb_mybed_pump", *ZLEEP_BED_TYPES,
     BED_TYPE_ORTHO_WELL, BED_TYPE_ORTHOWELL_SMART,
     "wsilver_products", "yamada", "ormatek", "konfurt", "softide", "powersbedding", "intellibed",
     *SOFTIDE_EEBB_BED_TYPES,
    }
)


def asks_massage(bed_type: str | None) -> bool:
    """Return True when the "Has massage" setting changes this bed's controls."""
    return bed_type not in MASSAGE_SETTING_UNUSED_BED_TYPES


def supports_passive_position_reconciliation(bed_type: str | None) -> bool:
    """Return True if the bed type supports passive position reconciliation."""
    return bed_traits(bed_type).passive_position_reconciliation


def passive_position_reconciliation_default_enabled(bed_type: str | None) -> bool:
    """Return whether passive position reconciliation should default to enabled."""
    return supports_passive_position_reconciliation(bed_type)
