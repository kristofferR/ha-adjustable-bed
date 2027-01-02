"""Create bed controllers.

Each bed type maps to a lazily imported bed module. A ``_ControllerSpec``
names a controller class with fixed constructor arguments; a ``_BuilderSpec``
names the module's builder, which turns a ``BuildContext`` (the entry, the
route and what the live link observed) into a controller. Importing every
controller module at integration load would cost startup time for protocols
the user does not have, and the import must run in the import executor
rather than the event loop (issue #368).

tests/test_controller_contract.py resolves every entry, so a bad module, class
or builder name fails the suite rather than a user's bed setup.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import dataclass, replace
from importlib import import_module
from types import MappingProxyType, ModuleType
from typing import TYPE_CHECKING, Any, Final

from .adapter import discover_services
from .bed_traits import bed_traits
from .beds.builder import BuildContext, ControllerBuilder
from .const import (
    ATIVITA_BED_TYPES,
    BED_TYPE_ADAPTIQ,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LIFT_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_ADJUSTAMATTRESS,
    BED_TYPE_AEROFLEX_BED,
    BED_TYPE_AI_MATTRESS,
    BED_TYPE_AIRELOOM_REMOTE,
    BED_TYPE_ALYA,
    BED_TYPE_AMADA,
    BED_TYPE_AMBIENT,
    BED_TYPE_AMINACH,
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
    BED_TYPE_BEDTECH,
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
    BED_TYPE_COOLBASE,
    BED_TYPE_COSYWORLD,
    BED_TYPE_CUSTOMATIC_CLARITY,
    BED_TYPE_CUSTOMATIC_DEMO,
    BED_TYPE_CUSTOMATIC_JEROMES,
    BED_TYPE_CUSTOMATIC_REMEDY,
    BED_TYPE_DANDY_HOME,
    BED_TYPE_DAUPHIN,
    BED_TYPE_DEWERT_SMART_REMOTE,
    BED_TYPE_DIAGNOSTIC,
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
    BED_TYPE_ENWO,
    BED_TYPE_ERGOBED,
    BED_TYPE_ERGOMOTION_4,
    BED_TYPE_ERGOMOTION_SYNC,
    BED_TYPE_ESHINE,
    BED_TYPE_ESHINE_OKIN,
    BED_TYPE_FITBED,
    BED_TYPE_FLEX_REMOTE,
    BED_TYPE_FLEXISPOT,
    BED_TYPE_FLEXSTEEL_PULSE,
    BED_TYPE_FLEXX_LINK,
    BED_TYPE_FSM_RELAX,
    BED_TYPE_FURNIMOVE,
    BED_TYPE_GALAXY,
    BED_TYPE_GARDAFLEX,
    BED_TYPE_GERBRSI,
    BED_TYPE_GHOSTBED,
    BED_TYPE_GLIDEAWAY_MOTION,
    BED_TYPE_GMCONTROL,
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
    BED_TYPE_ICTRL_B1,
    BED_TYPE_ICTRL_K1,
    BED_TYPE_ICTRL_X1,
    BED_TYPE_IFIT,
    BED_TYPE_IFIT_TRANSFORMER,
    BED_TYPE_INNOVA_SLEEP,
    BED_TYPE_ISLEEP,
    BED_TYPE_JALON,
    BED_TYPE_JALON_BED,
    BED_TYPE_JD_JINGZAO,
    BED_TYPE_JENSEN,
    BED_TYPE_JEROME_ADJUSTABLE_BASE,
    BED_TYPE_JEROME_C3,
    BED_TYPE_JIECANG,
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
    BED_TYPE_LATTOFLEX,
    BED_TYPE_LDFY,
    BED_TYPE_LEGGETT_GEN2,
    BED_TYPE_LEGGETT_LP_LEGACY,
    BED_TYPE_LEGGETT_OKIN,
    BED_TYPE_LEGGETT_PLATT,
    BED_TYPE_LEGGETT_WILINKE,
    BED_TYPE_LEISI,
    BED_TYPE_LENART_WALL_BED,
    BED_TYPE_LEVA,
    BED_TYPE_LIKIMIO,
    BED_TYPE_LIMOSS,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_LINAK,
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
    BED_TYPE_MATTRESS1ST,
    BED_TYPE_MEDELI,
    BED_TYPE_MINAMOTO,
    BED_TYPE_MINDCLOUD,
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
    BED_TYPE_MOTOSLEEP,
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
    BED_TYPE_OKIN_7BYTE,
    BED_TYPE_OKIN_64BIT,
    BED_TYPE_OKIN_CB35,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_OKIN_CST,
    BED_TYPE_OKIN_HANDLE,
    BED_TYPE_OKIN_MOTIONBED,
    BED_TYPE_OKIN_NORDIC,
    BED_TYPE_OKIN_ORE,
    BED_TYPE_OKIN_REMOTE_BTS,
    BED_TYPE_OKIN_RF_ECO_BT,
    BED_TYPE_OKIN_UUID,
    BED_TYPE_ORMATEK,
    BED_TYPE_ORMATEK_SMARTBED,
    BED_TYPE_ORTHO_FALCON,
    BED_TYPE_ORTHO_FALCON_102,
    BED_TYPE_ORTHO_TITAN,
    BED_TYPE_ORTHO_TITAN_10,
    BED_TYPE_ORTHO_WELL,
    BED_TYPE_ORTHOWELL_SMART,
    BED_TYPE_PMT,
    BED_TYPE_POWER_BOB_PLUS,
    BED_TYPE_POWER_BOB_ULTRA,
    BED_TYPE_PROGRESSIVE_SLEEP,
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
    BED_TYPE_RICHMAT,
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
    BED_TYPE_RONCO_MOTION,
    BED_TYPE_RONDURE,
    BED_TYPE_SCOTT_LIVING,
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
    BED_TYPE_SLEEP_NUMBER,
    BED_TYPE_SLEEP_NUMBER_MCR,
    BED_TYPE_SLEEP_SMARTER,
    BED_TYPE_SLEEP_SPA,
    BED_TYPE_SLEEPSTAR,
    BED_TYPE_SLEEPTIME,
    BED_TYPE_SLEEPTONE,
    BED_TYPE_SLEEPTRACKER,
    BED_TYPE_SLEEPYS_BOX15,
    BED_TYPE_SLEEPYS_BOX24,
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
    BED_TYPE_SOLACE,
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
    BED_TYPE_TIMOTION_AHF,
    BED_TYPE_TITAN_ENSO,
    BED_TYPE_TOPCARE,
    BED_TYPE_TRANQUIL,
    BED_TYPE_TRUEMOTION,
    BED_TYPE_ULTRAMATIC_SMART_BED,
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
    CONF_BED_TYPE,
    CONF_SLEEPYS_ELITE_SELECTOR,
    GLAMOUR_BED_TYPES,
    KEESON_BASE_WRITE_CHAR_UUID,
    LEGGETT_VARIANT_GEN2,
    LEGGETT_VARIANT_MLRM,
    LOGICDATA_CHAR_UUID,
    MOTECK_TBA3_BED_TYPES,
    NORDIC_UART_WRITE_CHAR_UUID,
    OKIMAT_WRITE_CHAR_UUID,
    OKIN_GATEWAY_APP_TYPES,
    OKIN_LEGACY_REMOTE_BED_TYPES,
    RICHMAT_MH_APPS,
    RICHMAT_REMOTE_APPS,
    RICHMAT_WILINKE_SERVICE_UUIDS,
    SLEEPYS_BOX24_WRITE_CHAR_UUID,
    SOFTIDE_EEBB_BED_TYPES,
    ZLEEP_BED_TYPES,
)
from .profiles.reverie_remote import SERTA
from .profiles.swiss_sense import OCTO_INTELLIGENT_HOME

if TYPE_CHECKING:
    from bleak import BleakClient

    from .beds.base import BedController
    from .coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

# The command endpoints each Okin route's controller writes. An Okin UUID entry
# also drives a DOT box, and FurniMove selects whichever of the two it finds.
_OKIN_ROUTE_ENDPOINTS: Final[dict[str, frozenset[str]]] = {
    **dict.fromkeys(
        (BED_TYPE_OKIN_UUID, BED_TYPE_FURNIMOVE),
        frozenset({OKIMAT_WRITE_CHAR_UUID.lower(), NORDIC_UART_WRITE_CHAR_UUID.lower()}),
    ),
    BED_TYPE_OKIN_RF_ECO_BT: frozenset({OKIMAT_WRITE_CHAR_UUID.lower()}),
}


def _require_write_endpoint(client: BleakClient, endpoints: frozenset[str], bed_type: str) -> None:
    """Raise ConnectionError unless the link has one of these writable endpoints."""
    for service in client.services or ():
        for characteristic in service.characteristics:
            if str(characteristic.uuid).lower() in endpoints and {
                "write",
                "write-without-response",
            } & set(characteristic.properties):
                return
    raise ConnectionError(f"The bed exposes no command endpoint for {bed_type}")


def require_okin_route_endpoint(client: BleakClient, bed_type: str) -> None:
    """Raise ConnectionError unless the link has a writable endpoint the route writes."""
    _require_write_endpoint(client, _OKIN_ROUTE_ENDPOINTS[bed_type], bed_type)


# The one command endpoint each Sleepy's receiver route's controller writes.
_SLEEPYS_ROUTE_ENDPOINTS: Final[dict[str, frozenset[str]]] = {
    BED_TYPE_SLEEPYS_BOX15: frozenset({KEESON_BASE_WRITE_CHAR_UUID.lower()}),
    BED_TYPE_SLEEPYS_BOX24: frozenset({SLEEPYS_BOX24_WRITE_CHAR_UUID.lower()}),
    BED_TYPE_SLEEPYS_BOX25: frozenset({NORDIC_UART_WRITE_CHAR_UUID.lower()}),
}


def require_sleepys_route(client: BleakClient, data: Mapping[str, Any]) -> None:
    """Raise ConnectionError unless the link exposes what the staged Sleepy's route needs.

    The app's control box selector needs its exact setup and response targets;
    a receiver route needs the one endpoint its controller writes.
    """
    bed_type = data[CONF_BED_TYPE]
    if bed_type == BED_TYPE_SLEEPYS_ELITE_APP:
        from .beds.sleepys.app import require_selector_route

        require_selector_route(client, data[CONF_SLEEPYS_ELITE_SELECTOR])
        return
    _require_write_endpoint(client, _SLEEPYS_ROUTE_ENDPOINTS[bed_type], bed_type)


def require_logicdata_route(client: BleakClient, data: Mapping[str, Any]) -> None:
    """Raise ConnectionError unless the link exposes what the staged LOGICDATA route needs.

    SimplicityFrame writes its one characteristic; an app needs its own transport.
    """
    if data[CONF_BED_TYPE] == BED_TYPE_SILVERMOTION:
        from .beds.silvermotion.controller import require_transport

        require_transport(client)
        return
    if data[CONF_BED_TYPE] == BED_TYPE_LOGICDATA_APP:
        from .beds.logicdata.app import require_app_transport

        require_app_transport(client, data)
        return
    _require_write_endpoint(client, frozenset({LOGICDATA_CHAR_UUID.lower()}), BED_TYPE_LOGICDATA)


@dataclass(frozen=True, slots=True)
class _ControllerSpec:
    """A controller class built from the coordinator and fixed constructor kwargs.

    ``module`` is resolved relative to ``.beds``.
    """

    module: str
    class_name: str
    kwargs: Mapping[str, Any] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class _BuilderSpec:
    """A ``ControllerBuilder`` function in a ``.beds`` module."""

    module: str
    function: str = "build_controller"


# Bed types whose construction is "import this class and pass the coordinator
# plus fixed kwargs".
_SIMPLE_CONTROLLERS: Final[dict[str, _ControllerSpec]] = {
    "bryte": _ControllerSpec("bryte.controller", "BryteController"),
    "bryte_sleep": _ControllerSpec("bryte.sleep", "BryteSleepController"),
    "airwavy": _ControllerSpec("airwavy", "AirWavyController"),
    "fangchuibo": _ControllerSpec("fangchuibo", "FangchuiboController"),
    BED_TYPE_HOMELINK: _ControllerSpec("homelink.controller", "HomeLinkController"),
    "myisense_pump": _ControllerSpec("myisense.pump", "Pump"),
    "ahb_mybed": _ControllerSpec("ahb_mybed.base", "MyBedBase"),
    "ahb_mybed_pump": _ControllerSpec("ahb_mybed.pump", "MyBedPump"),
    BED_TYPE_VISPRING: _ControllerSpec("vispring", "VispringController"),
    BED_TYPE_MOBE_MOTIONBED: _ControllerSpec("mobe_motionbed", "MobeMotionBedController"),
    BED_TYPE_MOK_PLANET: _ControllerSpec("mok_planet", "MokPlanetController"),
    BED_TYPE_REVERIE_REMOTE: _ControllerSpec("reverie.remote", "ReverieRemoteController"),
    BED_TYPE_SERTA_MOTION_SIGNATURE: _ControllerSpec(
        "reverie.remote", "ReverieRemoteController", {"profile": SERTA}
    ),
    BED_TYPE_DUNLOPILLO_OFFLINE: _ControllerSpec(
        "furnimove.dunlopillo", "DunlopilloOfflineController"
    ),
    BED_TYPE_HILDING_ANDERS: _ControllerSpec("hilding_anders", "HildingAndersController"),
    "ergoguest": _ControllerSpec("keeson.ergoguest", "ErgoGuestController"),
    BED_TYPE_EASY_REST: _ControllerSpec("easy_rest", "EasyRestController"),
    BED_TYPE_TOPCARE: _ControllerSpec("richmat.topcare", "TopcareController"),
    BED_TYPE_COMFORT_BED: _ControllerSpec("comfort_bed.controller", "ComfortBedController"),
    BED_TYPE_AVOCADO_PLUS: _ControllerSpec("richmat.avocado_plus", "AvocadoPlusController"),
    BED_TYPE_ATLAS_LIFT: _ControllerSpec("richmat.atlas_lift", "AtlasLiftController"),
    BED_TYPE_DREAMOTION_SMART: _ControllerSpec("jiecang.dreamotion_smart", "DreamotionSmartController"),
    BED_TYPE_LOWRIDER: _ControllerSpec("lowrider", "LowRiderController"),
    BED_TYPE_SWISS_SENSE: _ControllerSpec("swiss_sense", "SwissSenseController"),
    BED_TYPE_OCTO_INTELLIGENT_HOME: _ControllerSpec(
        "swiss_sense", "SwissSenseController", {"profile": OCTO_INTELLIGENT_HOME}
    ),
    BED_TYPE_KINGTRONIC: _ControllerSpec("key_remote", "KingtronicController"),
    BED_TYPE_POWER_BOB_PLUS: _ControllerSpec("key_remote", "PowerBobPlusController"),
    BED_TYPE_SLEEP_SMARTER: _ControllerSpec("sleep_smarter", "SleepSmarterController"),
    BED_TYPE_LENART_WALL_BED: _ControllerSpec("lenart_wall_bed", "LenartWallBedController"),
    BED_TYPE_VIBRASONIC: _ControllerSpec("vibrasonic", "VibrasonicController"),
    BED_TYPE_TERALIFE: _ControllerSpec("teralife", "TeralifeController"),
    BED_TYPE_VINDO: _ControllerSpec("vindo", "VindoController"),
    BED_TYPE_FLEX_REMOTE: _ControllerSpec("flex_remote.controller", "FlexRemoteController"),
    BED_TYPE_AIRELOOM_REMOTE: _ControllerSpec("flex_remote.controller", "AireloomRemoteController"),
    **{
        key: _ControllerSpec("ativita.controller", "AtivitaController", {"profile": key})
        for key in ATIVITA_BED_TYPES
    },
    BED_TYPE_OKIN_MOTIONBED: _ControllerSpec("okin_motionbed", "OkinMotionBedController"),
    BED_TYPE_OKIMATTMOTION: _ControllerSpec("okimattmotion", "OkimattMotionController"),
    "luniosmart": _ControllerSpec("luniosmart.controller", "LunioSmartController"),
    "sonicsleep": _ControllerSpec("sonicsleep.controller", "SonicSleepController"),
    BED_TYPE_RESIDENT: _ControllerSpec("resident.controller", "ResidentController"),
    BED_TYPE_SYMPHONY_SLEEP: _ControllerSpec("keeson.symphony_sleep", "SymphonySleepController"),
    BED_TYPE_BEVMARKS: _ControllerSpec("flexispot.bevmarks", "BevmarksController"),
    BED_TYPE_BEDFLEX: _ControllerSpec("richmat.bedflex", "BedflexController"),
    BED_TYPE_DIAMOND_MATTRESS: _ControllerSpec(
        "richmat.diamond_mattress", "DiamondMattressController"
    ),
    BED_TYPE_GHOSTBED: _ControllerSpec("flexispot.ghostbed", "GhostBedController"),
    BED_TYPE_MEDELI: _ControllerSpec("medeli_lace.controller", "MedeliLaceController", {"profile": BED_TYPE_MEDELI}),
    BED_TYPE_LACE_SMART_BED: _ControllerSpec("medeli_lace.controller", "MedeliLaceController", {"profile": BED_TYPE_LACE_SMART_BED}),
    BED_TYPE_LEISI: _ControllerSpec("leisi.controller", "LeisiController"),
    "ghostbed_topper": _ControllerSpec("ghostbed_topper.controller", "GhostBedTopperController"),
    "massage_mattress": _ControllerSpec("massage_mattress", "MassageMattressController"),
    BED_TYPE_FLEXISPOT: _ControllerSpec("flexispot.controller", "FlexispotController"),
    BED_TYPE_JALON_BED: _ControllerSpec("jalon_bed.controller", "JalonBedController"),
    BED_TYPE_ORTHO_FALCON: _ControllerSpec(
        "ortho_falcon.controller", "OrthoFalconController", {"app_key": BED_TYPE_ORTHO_FALCON},
    ),
    BED_TYPE_ORTHO_FALCON_102: _ControllerSpec(
        "ortho_falcon.controller", "OrthoFalconController", {"app_key": BED_TYPE_ORTHO_FALCON_102},
    ),
    BED_TYPE_ORTHO_TITAN: _ControllerSpec(
        "ortho_falcon.controller", "OrthoFalconController", {"app_key": BED_TYPE_ORTHO_TITAN},
    ),
    BED_TYPE_ORTHO_TITAN_10: _ControllerSpec(
        "ortho_falcon.controller", "OrthoFalconController", {"app_key": BED_TYPE_ORTHO_TITAN_10},
    ),
    BED_TYPE_BF: _ControllerSpec("bf_cherish.controller", "BfCherishController"),
    BED_TYPE_CHERISH: _ControllerSpec("bf_cherish.controller", "BfCherishController", MappingProxyType({"cherish": True})),
    BED_TYPE_ESHINE: _ControllerSpec("eshine.controller", "EshineController"),
    BED_TYPE_GMMOTOR_SLEEP_MM: _ControllerSpec(
        "gmmotor.sleep", "GmmotorSleepController", MappingProxyType({"sxb": False})
    ),
    BED_TYPE_GMMOTOR_SLEEP_SXB: _ControllerSpec(
        "gmmotor.sleep", "GmmotorSleepController", MappingProxyType({"sxb": True})
    ),
    "hush_remote": _ControllerSpec("hush_sleep.controller", "HushRemoteController"),
    "hush_sleep_mm": _ControllerSpec(
        "hush_sleep.controller", "HushSleepController", MappingProxyType({"kind": "mm"})
    ),
    "hush_sleep_sxb": _ControllerSpec(
        "hush_sleep.controller", "HushSleepController", MappingProxyType({"kind": "sxb"})
    ),
    BED_TYPE_RIZE: _ControllerSpec("kaidi.rize", "RizeController"),
    BED_TYPE_KOMFYD: _ControllerSpec("kaidi.comfy", "ComfyController"),
    BED_TYPE_KOMFYD_SEATING: _ControllerSpec("kaidi.seating", "KomfyDSeatingController"),
    BED_TYPE_COMFYDS: _ControllerSpec("kaidi.comfy", "ComfyController"),
    BED_TYPE_ICTRL_B1: _ControllerSpec("ictrl_x1", "ICtrlX1Controller", {"app": BED_TYPE_ICTRL_B1}),
    BED_TYPE_ICTRL_K1: _ControllerSpec("ictrl_x1", "ICtrlX1Controller", {"app": BED_TYPE_ICTRL_K1}),
    BED_TYPE_ICTRL_X1: _ControllerSpec("ictrl_x1", "ICtrlX1Controller"),
    BED_TYPE_AMINACH: _ControllerSpec("aminach", "AminachController"),
    BED_TYPE_AMINACH_BASIC: _ControllerSpec("aminach", "AminachController", {"basic": True}),
    BED_TYPE_AMINACH_CONTROL: _ControllerSpec("richmat.aminach_control", "AminachControlController"),
    BED_TYPE_AEROFLEX_BED: _ControllerSpec("richmat.aeroflex", "AeroflexBedController"),
    BED_TYPE_MOTECK_BED_CONTROL: _ControllerSpec(
        "moteck_bed_control.controller", "MoteckBedControlController"
    ),
    BED_TYPE_MOTECK_TBA5: _ControllerSpec("moteck_tba5.controller", "MoteckTba5Controller"),
    "sven": _ControllerSpec("richmat.sven", "SvenController"),
    "avek": _ControllerSpec("avek", "AvekController"),
    BED_TYPE_IFIT: _ControllerSpec("ifit.controller", "IfitController"),
    BED_TYPE_ISLEEP: _ControllerSpec("isleep", "IsleepController"),
    "casper_remote": _ControllerSpec("casper_sleep.controller", "CasperRemoteController"),
    "casper_sleep_mm": _ControllerSpec(
        "casper_sleep.controller", "CasperSleepController", MappingProxyType({"kind": "mm"})
    ),
    "casper_sleep_sxb": _ControllerSpec(
        "casper_sleep.controller", "CasperSleepController", MappingProxyType({"kind": "sxb"})
    ),
    BED_TYPE_SERENITY: _ControllerSpec("serenity.controller", "SerenityController"),
    BED_TYPE_RIZE_REMEDY_II: _ControllerSpec("serenity.rize", "RizeRemedyIIController"),
    BED_TYPE_RESTFUL: _ControllerSpec("serenity.controller", "RestfulController"),
    BED_TYPE_TRANQUIL: _ControllerSpec("serenity.controller", "TranquilController"),
    BED_TYPE_CUSTOMATIC_DEMO: _ControllerSpec("customatic_demo.controller", "CustomaticDemoController"),
    BED_TYPE_CUSTOMATIC_CLARITY: _ControllerSpec(
        "customatic.controller", "CustomaticController", MappingProxyType({"profile": "clarity"})
    ),
    BED_TYPE_CUSTOMATIC_JEROMES: _ControllerSpec(
        "customatic.controller", "CustomaticController", MappingProxyType({"profile": "jeromes"})
    ),
    BED_TYPE_CUSTOMATIC_REMEDY: _ControllerSpec(
        "customatic.controller", "CustomaticController", MappingProxyType({"profile": "remedy"})
    ),
    BED_TYPE_OKIN_RF_ECO_BT: _ControllerSpec("okin_rf_eco_bt", "OkinRfEcoBtController"),
    BED_TYPE_OKIN_7BYTE: _ControllerSpec("okin_7byte", "Okin7ByteController"),
    BED_TYPE_OKIN_NORDIC: _ControllerSpec("okin_nordic", "OkinNordicController"),
    BED_TYPE_OKIN_CB35: _ControllerSpec("okin_cb35", "OkinCB35Controller"),
    "powersbedding": _ControllerSpec("keeson.powersbedding", "PowersBeddingController"),
    BED_TYPE_COMFORTBASE_ORE: _ControllerSpec("hestia.comfortbase_ore", "ComfortBaseOreController"),
    "hestia_motion": _ControllerSpec("hestia.controller", "HestiaController"),
    BED_TYPE_OKIN_ORE: _ControllerSpec("okin_ore", "OkinOreController"),
    BED_TYPE_MALOUF_NEW_OKIN: _ControllerSpec("malouf.controller", "MaloufNewOkinController"),
    BED_TYPE_MALOUF_LEGACY_OKIN: _ControllerSpec("malouf.controller", "MaloufLegacyOkinController"),
    BED_TYPE_TIMOTION_AHF: _ControllerSpec("timotion_ahf", "TiMOTIONAhfController"),
    BED_TYPE_BEDJET_POWERLAYER: _ControllerSpec(
        "bedjet_powerlayer", "BedJetPowerLayerController"
    ),
    BED_TYPE_ERGOMOTION_4: _ControllerSpec("ergomotion4.controller", "Ergomotion4Controller"),
    BED_TYPE_JIECANG: _ControllerSpec("jiecang.controller", "JiecangController"),
    BED_TYPE_LIMOSS: _ControllerSpec("limoss.controller", "LimossController"),
    BED_TYPE_SILVERMOTION: _ControllerSpec("silvermotion.controller", "SilvermotionController"),
    BED_TYPE_LOGICDATA: _ControllerSpec("logicdata.controller", "LogicdataController"),
    BED_TYPE_LOGICDATA_AIR_PUMP: _ControllerSpec(
        "logicdata.air_pump", "LogicdataAirPumpController"
    ),
    BED_TYPE_DIAGNOSTIC: _ControllerSpec("diagnostic", "DiagnosticBedController"),
    BED_TYPE_SLEEPYS_BOX15: _ControllerSpec("sleepys.controller", "SleepysBox15Controller"),
    BED_TYPE_SLEEPYS_BOX24: _ControllerSpec("sleepys.controller", "SleepysBox24Controller"),
    BED_TYPE_LATTOFLEX: _ControllerSpec("vibradorm.lattoflex", "LattoflexController"),
    BED_TYPE_VIBRADORM: _ControllerSpec("vibradorm.controller", "VibradormController"),
    BED_TYPE_TITAN_ENSO: _ControllerSpec("keeson.titan_enso", "TitanEnsoController"),
    BED_TYPE_SOFLIER: _ControllerSpec("keeson.soflier", "SoflierController"),
    BED_TYPE_GARDAFLEX: _ControllerSpec("keeson.gardaflex", "GardaflexController"),
    BED_TYPE_HUGEL: _ControllerSpec("keeson.hugel", "HugelController"),
    BED_TYPE_OKIN_COWAY: _ControllerSpec("keeson.okin_coway", "OkinCowayController"),
    BED_TYPE_LACLOUD_PHARAOH: _ControllerSpec("lacloud_pharaoh", "LacloudPharaohController"),
    BED_TYPE_LUFFABENZPRO3: _ControllerSpec("keeson.luffabenzpro3", "Luffabenzpro3Controller"),
    BED_TYPE_TEMPUR_CHINA: _ControllerSpec("keeson.tempur_china", "TempurChinaController"),
    BED_TYPE_SHERWOOD: _ControllerSpec("keeson.sherwood", "SherwoodController"),
    BED_TYPE_SMARTREST: _ControllerSpec("keeson.smartrest", "SmartrestController"),
}


# Bed types whose controller needs the variant, entry data, the advertisement
# or the live GATT table. Each builder lives in its bed module.
_BUILDERS: Final[dict[str, _BuilderSpec]] = {
    BED_TYPE_ADAPTIQ: _BuilderSpec("adaptiq.controller"),
    "ergobq": _BuilderSpec("ergobq.controller"),
    BED_TYPE_ELECTROBED: _BuilderSpec("electrobed"),
    **dict.fromkeys(MOTECK_TBA3_BED_TYPES, _BuilderSpec("moteck_tba3")),
    BED_TYPE_LANGJUE: _BuilderSpec("langjue"),
    BED_TYPE_CHEERS_SMART_BUTLER: _BuilderSpec("cheers_smart_butler.controller"),
    BED_TYPE_CHEERS_Z_SERIES: _BuilderSpec("cheers_z_series"),
    BED_TYPE_NOWSLEEP: _BuilderSpec("nowsleep"),
    BED_TYPE_WHALE_SLEEP: _BuilderSpec("nowsleep"),
    BED_TYPE_SS_SLEEP: _BuilderSpec("ss_sleep"),
    BED_TYPE_INNOVA_SLEEP: _BuilderSpec("innova_sleep"),
    BED_TYPE_M_MOTION: _BuilderSpec("m_motion"),
    BED_TYPE_PMT: _BuilderSpec("pmt"),
    BED_TYPE_SECRET_MOTIONBED: _BuilderSpec("secret_motionbed"),
    BED_TYPE_SEALY_SMART_LIFE: _BuilderSpec("sealy_smart_life"),
    BED_TYPE_CALMA: _BuilderSpec("calma"),
    BED_TYPE_FLEXSTEEL_PULSE: _BuilderSpec("flexsteel_pulse.controller"),
    BED_TYPE_DANDY_HOME: _BuilderSpec("dandy_home"),
    "ar_connect": _BuilderSpec("ar_connect.controller"),
    "roewa": _BuilderSpec("roewa.controller"),
    "thrivesleep": _BuilderSpec("thrivesleep.controller"),
    "super_colchones": _BuilderSpec("super_colchones.controller"),
    "agingplace": _BuilderSpec("keeson.agingplace"),
    "ergo_wellness": _BuilderSpec("keeson.ergo_wellness"),
    "sleep_evolution": _BuilderSpec("richmat_legacy.controller"),
    "wsilver_legacy": _BuilderSpec("richmat_legacy.controller"),
    "zero_g": _BuilderSpec("richmat_legacy.controller"),
    "mlily_legacy": _BuilderSpec("richmat_legacy.controller"),
    "rmcontrol_legacy": _BuilderSpec("richmat_legacy.controller"),
    BED_TYPE_SUPERIOR_SLEEP: _BuilderSpec("superior_sleep.controller"),
    BED_TYPE_RIZE_HOME: _BuilderSpec("rize_home.controller"),
    "dorsal": _BuilderSpec("dorsal.controller"),
    "berun": _BuilderSpec("berun.controller"),
    "nerum": _BuilderSpec("nerum.controller"),
    "relax_motion": _BuilderSpec("relax_motion.controller"),
    "easyctrl": _BuilderSpec("easyctrl.controller"),
    "cheerssleep": _BuilderSpec("cheerssleep.controller"),
    BED_TYPE_RMT_RELAX: _BuilderSpec("relax_remote.controller"),
    BED_TYPE_CHEERS_RELAX: _BuilderSpec("relax_remote.controller"),
    BED_TYPE_GERBRSI: _BuilderSpec("relax_remote.controller"),
    BED_TYPE_ENWO: _BuilderSpec("relax_remote.controller"),
    "smart_sleep": _BuilderSpec("smart_sleep.controller"),
    BED_TYPE_SUTA_KING_KOIL: _BuilderSpec("suta_king_koil.controller"),
    "ai_bed": _BuilderSpec("ai_bed.controller"),
    BED_TYPE_JD_JINGZAO: _BuilderSpec("keeson.jd_jingzao"),
    BED_TYPE_MPE_V2: _BuilderSpec("ai_bed.controller"),
    BED_TYPE_STAGEHANDS: _BuilderSpec("stagehands.controller"),
    BED_TYPE_SUTA: _BuilderSpec("suta.controller"),
    BED_TYPE_SUTA_INTRETECH: _BuilderSpec("suta_intretech.controller"),
    BED_TYPE_SHUDA: _BuilderSpec("shuda.controller"),
    BED_TYPE_HEKA: _BuilderSpec("heka.controller"),
    **dict.fromkeys(ZLEEP_BED_TYPES, _BuilderSpec("zleep.controller")),
    BED_TYPE_FITBED: _BuilderSpec("fitbed.controller"),
    BED_TYPE_MINDCLOUD: _BuilderSpec("yzm_p1.controller"),
    BED_TYPE_CISLEEP: _BuilderSpec("yzm_p1.controller"),
    BED_TYPE_YUNZHIMIAN: _BuilderSpec("yzm_p1.controller"),
    BED_TYPE_LDFY: _BuilderSpec("yzm_p1.controller"),
    BED_TYPE_ORTHO_WELL: _BuilderSpec("orthowell"),
    BED_TYPE_ORTHOWELL_SMART: _BuilderSpec("orthowell"),
    **dict.fromkeys(GLAMOUR_BED_TYPES, _BuilderSpec("glamour.controller")),
    BED_TYPE_SHUS: _BuilderSpec("shus.controller"),
    BED_TYPE_TRUEMOTION: _BuilderSpec("truemotion.controller"),
    "sleep_assistant": _BuilderSpec("sleep_assistant.controller"),
    BED_TYPE_WELLNESS_RETREAT: _BuilderSpec("sleep_assistant.wellness_retreat"),
    BED_TYPE_SMART_LIFE_BASE: _BuilderSpec("sleep_assistant.smart_life_base"),
    BED_TYPE_AXIS: _BuilderSpec("keeson.axis"),
    BED_TYPE_ERGOMOTION_SYNC: _BuilderSpec("ergomotion_sync"),
    BED_TYPE_SLEEP_ASSIST_PRO: _BuilderSpec("keeson.sleep_assist_pro"),
    "onlysnore": _BuilderSpec("onlysnore.controller"),
    "aeroflex": _BuilderSpec("richmat.aeroflex_app"),
    "smartlife": _BuilderSpec("smartlife.controller"),
    "king_care": _BuilderSpec("king_care.controller"),
    "sleepyq": _BuilderSpec("sleepyq.controller"),
    "auto_pilot_2": _BuilderSpec("auto_pilot_2.controller"),
    "aireloom_adapt": _BuilderSpec("aireloom_adapt.controller"),
    "ibedflex": _BuilderSpec("ibedflex.controller"),
    "cnzxa": _BuilderSpec("cnzxa.controller"),
    "intex": _BuilderSpec("intex"),
    "saatva_solaire": _BuilderSpec("saatva_solaire"),
    "smart_mattress_pro": _BuilderSpec("smart_mattress_pro.controller"),
    "smart_air_bed": _BuilderSpec("smart_air_bed.controller"),
    "smart_zone_bed": _BuilderSpec("smart_zone_bed"),
    BED_TYPE_TALY: _BuilderSpec("taly.controller"),
    "tsi_rfp": _BuilderSpec("tsi_rfp"),
    BED_TYPE_ZINUS: _BuilderSpec("zinus"),
    BED_TYPE_BEYOND_SLEEP: _BuilderSpec("beyond_sleep"),
    BED_TYPE_VIBRA_SONIC: _BuilderSpec("beyond_sleep"),
    BED_TYPE_BTVIBRO: _BuilderSpec("btvibro.controller"),
    BED_TYPE_COMFORT_ENHANCEMENT3: _BuilderSpec("comfort_enhancement3.controller"),
    BED_TYPE_ORMATEK_SMARTBED: _BuilderSpec("ormatek_smartbed.controller"),
    BED_TYPE_AMADA: _BuilderSpec("amada.controller"),
    BED_TYPE_N32_MOTION_BED: _BuilderSpec("n32_motion_bed.controller"),
    "mattresspoint": _BuilderSpec("mattresspoint.controller"),
    BED_TYPE_SLEEPTIME: _BuilderSpec("sleeptime.controller"),
    BED_TYPE_SLEEPTONE: _BuilderSpec("sleeptone"),
    BED_TYPE_MORPHEUS: _BuilderSpec("morpheus"),
    BED_TYPE_ULTRAMATIC_SMART_BED: _BuilderSpec("ultramatic.controller"),
    "active_sleep": _BuilderSpec("active_sleep.controller"),
    "paramount": _BuilderSpec("paramount.controller"),
    "smart_comfort_synargy": _BuilderSpec("smart_comfort.controller"),
    "smart_comfort_synergy": _BuilderSpec("smart_comfort.controller"),
    BED_TYPE_BEST_MATTRESS_POWER: _BuilderSpec("best_mattress_power.controller"),
    **dict.fromkeys(RICHMAT_MH_APPS, _BuilderSpec("richmat_mh.controller")),
    BED_TYPE_ADJUSTABLE_BED: _BuilderSpec("adjustable_lumbar"),
    BED_TYPE_ADJUSTABLE_LUMBAR: _BuilderSpec("adjustable_lumbar"),
    BED_TYPE_ADJUSTAMATTRESS: _BuilderSpec("adjustamattress.controller"),
    BED_TYPE_QMS_TRIMIX: _BuilderSpec("qms_trimix"),
    BED_TYPE_BEDSENSE: _BuilderSpec("bedsense"),
    BED_TYPE_CASPER_BASE: _BuilderSpec("casper_base.controller"),
    BED_TYPE_RICHMAT_CLASSIC_APPS: _BuilderSpec("richmat_classic.controller"),
    BED_TYPE_LEVA: _BuilderSpec("leva"),
    BED_TYPE_AUPING: _BuilderSpec("auping"),
    BED_TYPE_SOFASIS_HOME: _BuilderSpec("sofasis"),
    BED_TYPE_EMONS: _BuilderSpec("emons"),
    BED_TYPE_HASTENS: _BuilderSpec("hastens"),
    BED_TYPE_AI_MATTRESS: _BuilderSpec("ai_mattress.controller"),
    BED_TYPE_SENSAI: _BuilderSpec("sensai.controller"),
    BED_TYPE_LUNA: _BuilderSpec("luna.controller"),
    BED_TYPE_DAUPHIN: _BuilderSpec("dauphin"),
    BED_TYPE_DEWERT_SMART_REMOTE: _BuilderSpec("dewert_smart_remote"),
    BED_TYPE_MATTRESS1ST: _BuilderSpec("reverie.mattress1st"),
    BED_TYPE_RIZE_AVIADA: _BuilderSpec("rize_aviada"),
    **dict.fromkeys(OKIN_GATEWAY_APP_TYPES, _BuilderSpec("okin_gateway_apps")),
    BED_TYPE_M_FIRM_900: _BuilderSpec("m_firm_900"),
    **dict.fromkeys(OKIN_LEGACY_REMOTE_BED_TYPES, _BuilderSpec("okin_legacy_remotes")),
    BED_TYPE_RIZE_CONTEMPO_III: _BuilderSpec("rize_contempo_iii"),
    BED_TYPE_RIZE_CLARITY_II: _BuilderSpec("rize_contempo_iii", "build_clarity_ii_controller"),
    BED_TYPE_JEROME_C3: _BuilderSpec("rize_contempo_iii", "build_jerome_c3_controller"),
    BED_TYPE_POWER_BOB_ULTRA: _BuilderSpec("rize_contempo_iii", "build_power_bob_ultra_controller"),
    BED_TYPE_IFIT_TRANSFORMER: _BuilderSpec("rize_contempo_iii", "build_ifit_transformer_controller"),
    "intellibed": _BuilderSpec("intellibed.controller"),
    BED_TYPE_LINX: _BuilderSpec("linx.controller"),
    BED_TYPE_RESTONIC: _BuilderSpec("restonic.controller"),
    "konfurt": _BuilderSpec("keeson.konfurt"),
    "ergosportive": _BuilderSpec("keeson.ergosportive"),
    "softide": _BuilderSpec("sleep_assistant.softide"),
    BED_TYPE_SOFTIDE_335: _BuilderSpec("sleep_assistant.softide_335"),
    **dict.fromkeys(SOFTIDE_EEBB_BED_TYPES, _BuilderSpec("softide_eebb")),
    "kingkoil": _BuilderSpec("keeson.kingkoil"),
    BED_TYPE_DUNLOPILLO: _BuilderSpec("keeson.dunlopillo"),
    BED_TYPE_JUNASLEEP: _BuilderSpec("keeson.junasleep"),
    BED_TYPE_MOVITA: _BuilderSpec("keeson.movita"),
    BED_TYPE_DYNASTY_BASE_A: _BuilderSpec("keeson.dynasty_base_a"),
    BED_TYPE_SOMOS: _BuilderSpec("keeson.somos"),
    BED_TYPE_COMFORTBASE: _BuilderSpec("keeson.comfortbase"),
    "askona": _BuilderSpec("keeson.askona"),
    "enso": _BuilderSpec("keeson.enso"),
    BED_TYPE_GMMOTORS_302: _BuilderSpec("gmmotors_302.controller"),
    BED_TYPE_ENSO2: _BuilderSpec("enso2.controller"),
    "sealy_posturematic": _BuilderSpec("sealy.controller"),
    BED_TYPE_YAMADA: _BuilderSpec("keeson.yamada"),
    BED_TYPE_BETTERLIVING2: _BuilderSpec("keeson.betterliving2"),
    BED_TYPE_COMFORT_ENHANCEMENTS: _BuilderSpec("comfort_enhancements.controller"),
    BED_TYPE_COOLBASE: _BuilderSpec("coolbase"),
    BED_TYPE_DOUBLESLEEP: _BuilderSpec("doublesleep.controller"),
    BED_TYPE_BANVILLE: _BuilderSpec("banville"),
    BED_TYPE_HARLEQUIN: _BuilderSpec("harlequin"),
    BED_TYPE_STAREEP: _BuilderSpec("stareep.controller"),
    BED_TYPE_SYMPHONY: _BuilderSpec("symphony.controller"),
    "myisense": _BuilderSpec("myisense.controller"),
    BED_TYPE_ORMATEK: _BuilderSpec("keeson.ormatek"),
    BED_TYPE_CHEERS_SMART_BED: _BuilderSpec("cheers_smart_bed"),
    BED_TYPE_ALYA: _BuilderSpec("alya.controller"),
    BED_TYPE_ESHINE_OKIN: _BuilderSpec("eshine_okin.controller"),
    BED_TYPE_CARESSE_LIMOSS: _BuilderSpec("fsm_relax.caresse"),
    BED_TYPE_STAWETT_REMOTE: _BuilderSpec("fsm_relax.caresse"),
    BED_TYPE_FSM_RELAX: _BuilderSpec("fsm_relax.controller"),
    BED_TYPE_FURNIMOVE: _BuilderSpec("furnimove.controller"),
    BED_TYPE_OKIN_REMOTE_BTS: _BuilderSpec("okin_remote_bts"),
    BED_TYPE_JALON: _BuilderSpec("keeson.jalon"),
    BED_TYPE_GLIDEAWAY_MOTION: _BuilderSpec("glideaway_motion.controller"),
    BED_TYPE_GMCONTROL: _BuilderSpec("richmat_legacy.gmcontrol"),
    BED_TYPE_GMMOTOR: _BuilderSpec("gmmotor.controller"),
    BED_TYPE_GALAXY: _BuilderSpec("galaxy.controller"),
    **dict.fromkeys(RICHMAT_REMOTE_APPS, _BuilderSpec("rmcontrol.apps")),
    # These two apps also have speaker, therapy and light strip pages.
    **dict.fromkeys(("nisco_base", "perdormire"), _BuilderSpec("rmcontrol.pages")),
    BED_TYPE_GOODVIBE: _BuilderSpec("goodvibe.controller"),
    BED_TYPE_MLILY: _BuilderSpec("mlily"),
    "majestichome": _BuilderSpec("majestichome.controller"),
    BED_TYPE_OKIMIKI: _BuilderSpec("okimiki.controller"),
    BED_TYPE_LIKIMIO: _BuilderSpec("dreamsense.likimio"),
    BED_TYPE_FLEXX_LINK: _BuilderSpec("dreamsense.flexx_link"),
    BED_TYPE_XPBASE: _BuilderSpec("dreamsense.xpbase"),
    BED_TYPE_NORDIC_ERGO: _BuilderSpec("dreamsense.nordic_ergo"),
    "flexx_motion": _BuilderSpec("dreamsense.flexx_motion"),
    "awmotion": _BuilderSpec("dreamsense.awmotion"),
    "dreamsense": _BuilderSpec("dreamsense.controller"),
    "muuegm": _BuilderSpec("dreamsense.muuegm"),
    "saatva": _BuilderSpec("saatva"),
    BED_TYPE_BOBPOWERBASE: _BuilderSpec("bobpowerbase"),
    "motionflex": _BuilderSpec("motionflex.controller"),
    BED_TYPE_MLILY0: _BuilderSpec("mlily0.controller"),
    BED_TYPE_MLILY_CLASSIC: _BuilderSpec("mlily_classic.controller"),
    BED_TYPE_MLILY_REMOTE: _BuilderSpec("mlily_remote.controller"),
    BED_TYPE_HJBED: _BuilderSpec("hjbed.controller"),
    BED_TYPE_BEDTECH: _BuilderSpec("bedtech.controller"),
    BED_TYPE_BEDTECH_BED_CONTROL: _BuilderSpec("richmat.smart_base", "build_verified_app"),
    BED_TYPE_SMART_BASE: _BuilderSpec("richmat.smart_base", "build_smart_base"),
    BED_TYPE_RICHMAT_EASY_REST: _BuilderSpec("richmat.smart_base", "build_verified_app"),
    BED_TYPE_AVOCADO_2: _BuilderSpec("richmat.avocado_2"),
    BED_TYPE_PURELY_SLEEP: _BuilderSpec("richmat.purely_sleep"),
    BED_TYPE_JEROME_ADJUSTABLE_BASE: _BuilderSpec("richmat.jerome_adjustable_base"),
    BED_TYPE_MYSIDE: _BuilderSpec("myside.controller"),
    BED_TYPE_RICHMAT_APP: _BuilderSpec("richmat_app.controller"),
    BED_TYPE_RICHMAT_APP_SLEEP: _BuilderSpec("richmat_app.sleep"),
    "hush_base": _BuilderSpec("hush_base.controller"),
    "silksnow": _BuilderSpec("casper_base.silksnow"),
    "luuna": _BuilderSpec("luuna.controller"),
    "personal_comfort": _BuilderSpec("personal_comfort.controller"),
    "air_pedic": _BuilderSpec("air_pedic.controller"),
    "kingsdown": _BuilderSpec("kingsdown.controller"),
    "mianchong_sleep": _BuilderSpec("mianchong.controller"),
    "instant_comfort": _BuilderSpec("instant_comfort.controller"),
    "mline": _BuilderSpec("mline.controller"),
    "meise_motion": _BuilderSpec("meise_motion.controller"),
    "sinca_comfort": _BuilderSpec("sinca_comfort.controller"),
    BED_TYPE_JENSEN: _BuilderSpec("jensen.controller"),
    BED_TYPE_DUROFLEX_WAVE: _BuilderSpec("jiecang.duroflex"),
    BED_TYPE_AVANTI_MOTION: _BuilderSpec("jiecang.avanti"),
    BED_TYPE_NEOMOTION: _BuilderSpec("jiecang.neomotion"),
    BED_TYPE_VITAPUR_RISEPRO: _BuilderSpec("jiecang.vitapur"),
    BED_TYPE_SMART_BED_LEA: _BuilderSpec("jiecang.lea"),
    BED_TYPE_DREAM_MOTION: _BuilderSpec("jiecang.dream_motion"),
    BED_TYPE_DREAM_RELAX: _BuilderSpec("jiecang.dream_relax"),
    BED_TYPE_DREAM_COMFORT: _BuilderSpec("jiecang.dream_comfort"),
    BED_TYPE_NEUMA: _BuilderSpec("neuma"),
    BED_TYPE_EMMA_MOTION: _BuilderSpec("emma_motion"),
    BED_TYPE_SMATIC: _BuilderSpec("smatic"),
    BED_TYPE_TEC_MOON: _BuilderSpec("tec_moon"),
    BED_TYPE_PROGRESSIVE_SLEEP: _BuilderSpec("jiecang.a80"),
    BED_TYPE_BEYOSA: _BuilderSpec("jiecang.beyosa"),
    BED_TYPE_JIECANG_APP: _BuilderSpec("jiecang.app"),
    BED_TYPE_KAIDI: _BuilderSpec("kaidi.controller"),
    BED_TYPE_KEESON: _BuilderSpec("keeson.controller"),
    BED_TYPE_LEGGETT_GEN2: _BuilderSpec("leggett.gen2"),
    BED_TYPE_LP_COMFORT: _BuilderSpec("leggett.lp_comfort"),
    BED_TYPE_LEGGETT_LP_LEGACY: _BuilderSpec("leggett.lp_legacy"),
    BED_TYPE_LEGGETT_OKIN: _BuilderSpec("leggett.okin"),
    BED_TYPE_LEGGETT_WILINKE: _BuilderSpec("leggett.wilinke"),
    BED_TYPE_LEGGETT_PLATT: _BuilderSpec("leggett.gen2", "build_leggett_platt"),
    BED_TYPE_LIMOSS_REMOTE: _BuilderSpec("limoss.remote"),
    BED_TYPE_LINAK: _BuilderSpec("linak.controller"),
    BED_TYPE_LOGICDATA_APP: _BuilderSpec("logicdata.app"),
    BED_TYPE_SMARTOFFICE: _BuilderSpec("smartoffice"),
    BED_TYPE_MALOUF_APP: _BuilderSpec("malouf.app"),
    BED_TYPE_MOTION_BED: _BuilderSpec("motion_bed.controller"),
    BED_TYPE_MOTOMOTION: _BuilderSpec("motomotion.controller"),
    BED_TYPE_AMBIENT: _BuilderSpec("ambient.controller"),
    "bedgear": _BuilderSpec("bedgear.controller"),
    "l2motion": _BuilderSpec("bedgear.controller"),
    BED_TYPE_ERGOBED: _BuilderSpec("bedgear.ergobed"),
    BED_TYPE_ADJUSTABLE_LIFT_BED: _BuilderSpec("bedgear.adjustable_lift_bed"),
    BED_TYPE_MOODBASE: _BuilderSpec("bedgear.moodbase"),
    BED_TYPE_VIVASLEEP: _BuilderSpec("bedgear.vivasleep"),
    BED_TYPE_HOLLYWOOD_DREAMS: _BuilderSpec("bedgear.hollywood_dreams"),
    BED_TYPE_MOTOSLEEP: _BuilderSpec("motosleep"),
    BED_TYPE_RONCO_MOTION: _BuilderSpec("ronco_motion.controller"),
    BED_TYPE_OCTO: _BuilderSpec("octo.controller"),
    BED_TYPE_COSYWORLD: _BuilderSpec("octo.cosyworld"),
    BED_TYPE_OKIN_64BIT: _BuilderSpec("okin_64bit"),
    "smartbed": _BuilderSpec("smartbed.controller"),
    BED_TYPE_OKIN_CST: _BuilderSpec("okin_cst"),
    BED_TYPE_OKIN_HANDLE: _BuilderSpec("okin_handle"),
    BED_TYPE_OKIN_UUID: _BuilderSpec("okin_uuid.controller"),
    BED_TYPE_REMACRO: _BuilderSpec("remacro.controller"),
    BED_TYPE_REVERIE: _BuilderSpec("reverie.controller"),
    BED_TYPE_REVERIE_NIGHTSTAND: _BuilderSpec("reverie.nightstand"),
    BED_TYPE_REVERIE_PAIRLINK: _BuilderSpec("reverie.pairlink"),
    BED_TYPE_PURPLE_POWERBASE: _BuilderSpec("reverie.purple"),
    BED_TYPE_SKYE_NIGHTSTAND: _BuilderSpec("reverie.skye"),
    BED_TYPE_RICHMAT: _BuilderSpec("richmat.controller"),
    "richmat_sleep_receiver": _BuilderSpec("ruf_richmat.sleep"),
    BED_TYPE_RONDURE: _BuilderSpec("rondure"),
    "meisemobell": _BuilderSpec("meisemobell.controller"),
    BED_TYPE_MINAMOTO: _BuilderSpec("minamoto"),
    BED_TYPE_SIMMONS: _BuilderSpec("simmons.controller"),
    BED_TYPE_SIMMONS_BLUE: _BuilderSpec("simmons_blue"),
    BED_TYPE_SIMMONS_PLUS: _BuilderSpec("simmons_plus"),
    BED_TYPE_SLEEP_NUMBER: _BuilderSpec("sleep_number.controller"),
    BED_TYPE_SLEEP_NUMBER_MCR: _BuilderSpec("sleep_number.mcr"),
    BED_TYPE_SLEEPSTAR: _BuilderSpec("sleepstar"),
    BED_TYPE_SLEEP_SPA: _BuilderSpec("sleep_spa.controller"),
    BED_TYPE_SLEEPTRACKER: _BuilderSpec("sleeptracker.controller"),
    BED_TYPE_SLEEPYS_BOX25: _BuilderSpec("sleepys.box25"),
    BED_TYPE_SLEEPYS_ELITE_APP: _BuilderSpec("sleepys.app"),
    BED_TYPE_SOLACE: _BuilderSpec("solace.controller"),
    BED_TYPE_STAR_ELEVATE: _BuilderSpec("starcode.star_elevate"),
    BED_TYPE_STARCODE_ABM5_4: _BuilderSpec("starcode.abm5_4"),
    BED_TYPE_STARCODE_M1X12: _BuilderSpec("starcode.m1x12"),
    BED_TYPE_STARCODE_M5X5: _BuilderSpec("starcode.m5x5"),
    BED_TYPE_SVANE: _BuilderSpec("svane.controller"),
    BED_TYPE_VIBRADORM_APP: _BuilderSpec("vibradorm.app"),
    BED_TYPE_VMATBASIC: _BuilderSpec("vmatbasic.controller"),
    BED_TYPE_JOBS: _BuilderSpec("serenity.jobs", "build_jobs"),
    BED_TYPE_ZSERIES: _BuilderSpec("serenity.controller", "build_zseries"),
    # Keeson layout app profiles.
    "ergo_slim": _BuilderSpec("ergo_slim"),
    "lotus_slimflex": _BuilderSpec("lotus_slimflex"),
    "emmas_remote": _BuilderSpec("emmas_remote"),
    "ergomotion_app": _BuilderSpec("ergomotion_app"),
    "omazz_adjusto_iii": _BuilderSpec("omazz_adjusto_iii"),
    "qplus_app": _BuilderSpec("qplus_app"),
    "members_mark": _BuilderSpec("keeson.members_mark"),
    "row_control": _BuilderSpec("row_control"),
    "serta_mp_remote": _BuilderSpec("serta_mp_remote"),
    "tempur_au": _BuilderSpec("tempur_au"),
    BED_TYPE_SCOTT_LIVING: _BuilderSpec("scott_living"),
    "tempur_curve": _BuilderSpec("tempur_curve"),
}


async def _import_bed_module(coordinator: AdjustableBedCoordinator, module: str) -> ModuleType:
    """Import and return a ``.beds`` module entirely in the import executor."""
    name = f".beds.{module}"
    return await coordinator.hass.async_add_import_executor_job(import_module, name, __package__)


async def _create_from_registry(
    coordinator: AdjustableBedCoordinator, bed_type: str
) -> BedController | None:
    """Instantiate ``bed_type`` from its class spec, or None if it has none."""
    spec = _SIMPLE_CONTROLLERS.get(bed_type)
    if spec is None:
        return None
    module = await _import_bed_module(coordinator, spec.module)
    controller_cls: type[BedController] = getattr(module, spec.class_name)
    _LOGGER.debug(
        "Using %s for bed type %s%s",
        spec.class_name,
        bed_type,
        f" ({spec.kwargs})" if spec.kwargs else "",
    )
    return controller_cls(coordinator, **spec.kwargs)


async def create_controller(
    coordinator: AdjustableBedCoordinator,
    bed_type: str,
    protocol_variant: str | None,
    client: BleakClient | None,
    device_name: str | None = None,
    *,
    ble_manufacturer: str | None = None,
    ble_model: str | None = None,
    manufacturer_data: dict[int, bytes] | None = None,
    advertisement_name: str | None = None,
    advertisement_local_name: str | None = None,
) -> BedController:
    """Create the controller for a bed type, carrying its static traits.

    Everything else a controller needs (PINs, app profiles, stored capability
    snapshots) its builder reads from the config entry.

    Args:
        client: The live link, or None for a client-free controller minted from
            stored configuration.
        device_name: BLE name of the live link, else the display name.
        ble_manufacturer, ble_model: Device Information Service 0x2A29 and 0x2A24.
        manufacturer_data: Last advertisement manufacturer payloads by Company ID.
        advertisement_name: Home Assistant's name for the last advertisement.
        advertisement_local_name: BLE local name, without a display alias fallback.

    Raises:
        ValueError: If the bed type is unknown or its configuration is invalid.
        ConnectionError: If the route needs a live link that is missing.
    """
    if bed_type == BED_TYPE_LEGGETT_PLATT:
        # Find the model first, so the controller carries the traits of the
        # protocol it actually speaks.
        protocol_variant = await _detect_leggett_platt_variant(client)
    spec = _BUILDERS.get(bed_type)
    if spec is not None:
        module = await _import_bed_module(coordinator, spec.module)
        builder: ControllerBuilder = getattr(module, spec.function)
        controller = await builder(
            BuildContext(
                coordinator=coordinator,
                bed_type=bed_type,
                variant=protocol_variant,
                client=client,
                device_name=device_name,
                advertisement_name=advertisement_name,
                advertisement_local_name=advertisement_local_name,
                manufacturer_data=manufacturer_data,
                ble_manufacturer=ble_manufacturer,
                ble_model=ble_model,
            )
        )
    elif (registered := await _create_from_registry(coordinator, bed_type)) is not None:
        controller = registered
    else:
        raise ValueError(f"Unknown bed type: {bed_type}")
    traits = bed_traits(bed_type, protocol_variant)
    kind = controller.detected_device_kind
    controller.static_traits = replace(traits, kind=kind) if kind is not None else traits
    return controller


async def _detect_leggett_platt_variant(client: BleakClient | None) -> str:
    """Pick MlRM when the WiLinke service is present, otherwise Gen2."""
    if client is None:
        raise ConnectionError("Cannot auto-detect Leggett & Platt variant: no BLE client provided")

    # Ensure services are discovered
    if not client.services:
        _LOGGER.debug("Services not populated, attempting discovery...")
        address = getattr(client, "address", "unknown")
        discovered = await discover_services(client, address)
        if not discovered or not client.services:
            raise ConnectionError(
                "Cannot auto-detect Leggett & Platt variant: "
                "failed to discover BLE services. "
                "Choose the bed's app in Reconfigure."
            )

    wilinke_uuids_lower = [uuid.lower() for uuid in RICHMAT_WILINKE_SERVICE_UUIDS]
    if any(service.uuid.lower() in wilinke_uuids_lower for service in client.services):
        _LOGGER.debug("Auto-detected MlRM Leggett & Platt variant (WiLinke UUID found)")
        return LEGGETT_VARIANT_MLRM
    _LOGGER.debug("Auto-detected Gen2 Leggett & Platt variant (no WiLinke UUID found)")
    return LEGGETT_VARIANT_GEN2
