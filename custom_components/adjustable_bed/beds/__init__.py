"""Bed controllers, loaded on demand.

The factory imports selected modules through Home Assistant's import executor.
Legacy package-level class exports remain available for synchronous callers.
"""

from importlib import import_module
from typing import TYPE_CHECKING

from .base import BedController

if TYPE_CHECKING:
    from .active_sleep.controller import ActiveSleepController as ActiveSleepController
    from .adjustable_lumbar import AdjustableBedAppController as AdjustableBedAppController
    from .adjustable_lumbar import AdjustableLumbarController as AdjustableLumbarController
    from .adjustamattress.controller import AdjustaMattressController as AdjustaMattressController
    from .ai_bed.controller import AiBedController as AiBedController
    from .alya.controller import AlyaController as AlyaController
    from .ambient.controller import AmbientController as AmbientController
    from .ar_connect.native import ArConnectController as ArConnectController
    from .baseremote.controller import BaseRemoteController as BaseRemoteController
    from .bedgear.controller import BedgearController as BedgearController
    from .bedgear.ergobed import ErgoBedController as ErgoBedController
    from .bedgear.vivasleep import VivaSleepController as VivaSleepController
    from .bedjet_powerlayer import BedJetPowerLayerController as BedJetPowerLayerController
    from .bedsense import BedSenseController as BedSenseController
    from .bf_cherish.controller import BfCherishController as BfCherishController
    from .casper_base.controller import CasperBaseController as CasperBaseController
    from .casper_sleep.controller import CasperSleepController as CasperSleepController
    from .cheerssleep.controller import CheersSleepController as CheersSleepController
    from .comfort_bed.controller import ComfortBedController as ComfortBedController
    from .comfort_enhancement3.controller import (
        ComfortEnhancement3Controller as ComfortEnhancement3Controller,
    )
    from .comfort_enhancements.controller import (
        ComfortEnhancementsController as ComfortEnhancementsController,
    )
    from .comfort_motion import ComfortMotionController as ComfortMotionController
    from .coolbase import CoolBaseController as CoolBaseController
    from .customatic.controller import CustomaticController as CustomaticController
    from .customatic_demo.controller import CustomaticDemoController as CustomaticDemoController
    from .dewertokin_rf_gateway import (
        DewertOkinRfGatewayController as DewertOkinRfGatewayController,
    )
    from .dewertokin_rf_gateway import (
        DewertOkinUuidRfGatewayController as DewertOkinUuidRfGatewayController,
    )
    from .doublesleep.controller import DoubleSleepController as DoubleSleepController
    from .dreamsense.awmotion import AwMotionController as AwMotionController
    from .dreamsense.flexx_motion import FlexxMotionController as FlexxMotionController
    from .dreamsense.likimio import LikimioController as LikimioController
    from .emmas_remote import EmmasRemoteController as EmmasRemoteController
    from .ergo_slim import ErgoSlimController as ErgoSlimController
    from .ergobq.controller import ErgoBQController as ErgoBQController
    from .ergomotion4.controller import Ergomotion4Controller as Ergomotion4Controller
    from .ergomotion_app import ErgomotionAppController as ErgomotionAppController
    from .eshine.controller import EshineController as EshineController
    from .eshine_okin.controller import EshineOkinController as EshineOkinController
    from .flexispot.bevmarks import BevmarksController as BevmarksController
    from .flexispot.ghostbed import GhostBedController as GhostBedController
    from .fsm_relax.controller import FsmRelaxController as FsmRelaxController
    from .furnimove.controller import FurniMoveController as FurniMoveController
    from .glideaway_motion.controller import GlideawayMotionController as GlideawayMotionController
    from .gmmotor.controller import GmmotorController as GmmotorController
    from .gmmotor.desk import GmmotorDeskController as GmmotorDeskController
    from .gmmotor.sleep import GmmotorSleepController as GmmotorSleepController
    from .goodvibe.controller import GoodVibeController as GoodVibeController
    from .hestia.controller import HestiaController as HestiaController
    from .hjbed.controller import HJBedController as HJBedController
    from .ifit.controller import IfitController as IfitController
    from .innova import InnovaController as InnovaController
    from .instant_comfort.controller import InstantComfortBase as InstantComfortBase
    from .intellibed.controller import IntellibedController as IntellibedController
    from .isleep import IsleepController as IsleepController
    from .jalon_bed.controller import JalonBedController as JalonBedController
    from .jensen.controller import JensenController as JensenController
    from .jensen.linon import JensenLinonController as JensenLinonController
    from .jiecang.app import JiecangAppController as JiecangAppController
    from .jiecang.controller import JiecangController as JiecangController
    from .jiecang.dreamotion_smart import DreamotionSmartController as DreamotionSmartController
    from .kaidi.comfy import ComfyController as ComfyController
    from .kaidi.controller import KaidiController as KaidiController
    from .kaidi.rize import RizeController as RizeController
    from .keeson.agingplace import AgingPlaceController as AgingPlaceController
    from .keeson.betterliving2 import BetterLiving2Controller as BetterLiving2Controller
    from .keeson.comfortfurniture import ComfortFurnitureController as ComfortFurnitureController
    from .keeson.controller import KeesonController as KeesonController
    from .keeson.enso import EnsoController as EnsoController
    from .keeson.ergosportive import ErgoSportiveController as ErgoSportiveController
    from .keeson.jalon import JalonController as JalonController
    from .keeson.junasleep import JunaSleepController as JunaSleepController
    from .keeson.kingkoil import KingKoilController as KingKoilController
    from .keeson.konfurt import KonfurtController as KonfurtController
    from .keeson.ormatek import OrmatekController as OrmatekController
    from .keeson.powersbedding import PowersBeddingController as PowersBeddingController
    from .keeson.sleep_assist_pro import SleepAssistProController as SleepAssistProController
    from .keeson.somos import SomosController as SomosController
    from .keeson.symphony_sleep import SymphonySleepController as SymphonySleepController
    from .keeson.yamada import YamadaController as YamadaController
    from .langjue import LangjueController as LangjueController
    from .leggett.gen2 import LeggettGen2Controller as LeggettGen2Controller
    from .leggett.lp_legacy import LeggettLpLegacyController as LeggettLpLegacyController
    from .leggett.okin import LeggettOkinController as LeggettOkinController
    from .leggett.wilinke import LeggettWilinkeController as LeggettWilinkeController
    from .leva import LevaController as LevaController
    from .limoss.controller import LimossController as LimossController
    from .limoss.remote import LimossRemoteController as LimossRemoteController
    from .linak.controller import LinakController as LinakController
    from .linx.controller import LinxController as LinxController
    from .logicdata.air_pump import LogicdataAirPumpController as LogicdataAirPumpController
    from .logicdata.app import LogicdataAppController as LogicdataAppController
    from .logicdata.controller import LogicdataController as LogicdataController
    from .lotus_slimflex import LotusSlimflexController as LotusSlimflexController
    from .luniosmart.controller import LunioSmartController as LunioSmartController
    from .majestichome.controller import MajesticHomeController as MajesticHomeController
    from .malouf.app import MaloufAppController as MaloufAppController
    from .meisemobell.controller import MeisemobellController as MeisemobellController
    from .mlily0.controller import MlilyController as MlilyController
    from .mlily_remote.controller import MlilyRemoteController as MlilyRemoteController
    from .motion_bed.controller import MotionBedController as MotionBedController
    from .motomotion.controller import MotoMotionController as MotoMotionController
    from .motosleep import MotoSleepController as MotoSleepController
    from .n32_motion_bed.controller import N32MotionBedController as N32MotionBedController
    from .nerum.controller import NerumController as NerumController
    from .octo.controller import OctoController as OctoController
    from .okimattmotion import OkimattMotionController as OkimattMotionController
    from .okimiki.controller import OkimikiController as OkimikiController
    from .okin_7byte import Okin7ByteController as Okin7ByteController
    from .okin_cb35 import OkinCB35Controller as OkinCB35Controller
    from .okin_cst import OkinCstController as OkinCstController
    from .okin_handle import OkinHandleController as OkinHandleController
    from .okin_motionbed import OkinMotionBedController as OkinMotionBedController
    from .okin_nordic import OkinNordicController as OkinNordicController
    from .okin_ore import OkinOreController as OkinOreController
    from .okin_rf_eco_bt import OkinRfEcoBtController as OkinRfEcoBtController
    from .okin_uuid.controller import OkinUuidController as OkinUuidController
    from .omazz_adjusto_iii import OmazzAdjustoIIIController as OmazzAdjustoIIIController
    from .onlysnore.controller import OnlySnoreController as OnlySnoreController
    from .ore_comfort_bed import OreComfortBedController as OreComfortBedController
    from .paramount.controller import ParamountController as ParamountController
    from .personal_comfort.air import PersonalComfortAir as PersonalComfortAir
    from .personal_comfort.controller import PersonalComfortBase as PersonalComfortBase
    from .qplus_app import QPlusAppController as QPlusAppController
    from .relax_motion.controller import RelaxMotionController as RelaxMotionController
    from .remacro.controller import RemacroController as RemacroController
    from .resident.controller import ResidentController as ResidentController
    from .reverie.controller import ReverieController as ReverieController
    from .reverie.nightstand import ReverieNightstandController as ReverieNightstandController
    from .richmat.atlas_lift import AtlasLiftController as AtlasLiftController
    from .richmat.avocado_plus import AvocadoPlusController as AvocadoPlusController
    from .richmat.controller import RichmatController as RichmatController
    from .richmat.jerome_adjustable_base import (
        JeromeAdjustableBaseController as JeromeAdjustableBaseController,
    )
    from .richmat.purely_sleep import PurelySleepController as PurelySleepController
    from .richmat.topcare import TopcareController as TopcareController
    from .richmat_app.controller import RichmatAppController as RichmatAppController
    from .richmat_classic.controller import RichmatClassicController as RichmatClassicController
    from .richmat_legacy.controller import RichmatLegacyController as RichmatLegacyController
    from .richmat_mh.controller import RichmatMhController as RichmatMhController
    from .rize_home.controller import RizeHomeController as RizeHomeController
    from .ronco_motion.controller import RoncoMotionController as RoncoMotionController
    from .rondure import RondureController as RondureController
    from .row_control import RowControlController as RowControlController
    from .ruf_richmat.controller import RufRichmatController as RufRichmatController
    from .ruf_richmat.sleep import RufRichmatSleepController as RufRichmatSleepController
    from .saatva import SaatvaController as SaatvaController
    from .scott_living import ScottLivingController as ScottLivingController
    from .sealy.controller import SealyController as SealyController
    from .serenity.controller import RestfulController as RestfulController
    from .serenity.controller import SerenityController as SerenityController
    from .serenity.controller import TranquilController as TranquilController
    from .serenity.controller import ZSeriesController as ZSeriesController
    from .serenity.jobs import JobsController as JobsController
    from .serta_mp_remote import SertaMPRemoteController as SertaMPRemoteController
    from .shuda.controller import ShudaController as ShudaController
    from .silvermotion.controller import SilvermotionController as SilvermotionController
    from .simmons.controller import SimmonsController as SimmonsController
    from .sinca_comfort.controller import SincaComfortController as SincaComfortController
    from .sleep_assistant.controller import SleepAssistantController as SleepAssistantController
    from .sleep_number.controller import SleepNumberController as SleepNumberController
    from .sleep_number.mcr import SleepNumberMcrController as SleepNumberMcrController
    from .sleepstar import SleepStarController as SleepStarController
    from .sleeptime.controller import SleeptimeController as SleeptimeController
    from .sleeptone import SleeptoneController as SleeptoneController
    from .sleeptracker.controller import SleeptrackerController as SleeptrackerController
    from .sleepys.box25 import SleepysBox25Controller as SleepysBox25Controller
    from .sleepys.box25 import SleepysBox25LegacyController as SleepysBox25LegacyController
    from .smart_comfort.controller import SmartComfortController as SmartComfortController
    from .smart_sleep.controller import SmartSleepController as SmartSleepController
    from .smartbed.controller import SmartBedController as SmartBedController
    from .solace.controller import SolaceController as SolaceController
    from .sonicsleep.controller import SonicSleepController as SonicSleepController
    from .starcode.abm5_4 import StarcodeAbm5_4Controller as StarcodeAbm5_4Controller
    from .starcode.m5x5 import StarcodeM5X5Controller as StarcodeM5X5Controller
    from .starcode.star_elevate import StarElevateController as StarElevateController
    from .superior_sleep.controller import SuperiorSleepController as SuperiorSleepController
    from .suta.controller import SutaController as SutaController
    from .svane.controller import SvaneController as SvaneController
    from .symphony.controller import SymphonyController as SymphonyController
    from .tempur_au import TempurAUController as TempurAUController
    from .tempur_curve import TempurCurveController as TempurCurveController
    from .thrivesleep.controller import ThriveSleepController as ThriveSleepController
    from .timotion_ahf import TiMOTIONAhfController as TiMOTIONAhfController
    from .truemotion.controller import TrueMotionController as TrueMotionController
    from .ultramatic.controller import UltramaticController as UltramaticController
    from .vibradorm.app import VibradormAppController as VibradormAppController
    from .vibradorm.controller import VibradormController as VibradormController
    from .vindo import VindoController as VindoController
    from .vmatbasic.controller import VMatBasicController as VMatBasicController
    from .woosa import WoosaController as WoosaController

_EXPORT_MODULES = {
    "ArConnectController": "ar_connect.native",
    "IntellibedController": "intellibed.controller",
    "BevmarksController": "flexispot.bevmarks",
    "GhostBedController": "flexispot.ghostbed",
    "InstantComfortBase": "instant_comfort.controller",
    "SuperiorSleepController": "superior_sleep.controller",
    "RizeHomeController": "rize_home.controller",
    "ComfortEnhancement3Controller": "comfort_enhancement3.controller",
    "N32MotionBedController": "n32_motion_bed.controller",
    "ShudaController": "shuda.controller",
    "LunioSmartController": "luniosmart.controller",
    "SaatvaController": "saatva",
    "SonicSleepController": "sonicsleep.controller",
    "MlilyController": "mlily0.controller",
    "MlilyRemoteController": "mlily_remote.controller",
    "ResidentController": "resident.controller",
    "NerumController": "nerum.controller",
    "RelaxMotionController": "relax_motion.controller",
    "CheersSleepController": "cheerssleep.controller",
    "MattressPointController": "mattresspoint.controller",
    "SleeptimeController": "sleeptime.controller",
    "SleeptoneController": "sleeptone",
    "UltramaticController": "ultramatic.controller",
    "SmartSleepController": "smart_sleep.controller",
    "LangjueController": "langjue",
    "JalonBedController": "jalon_bed.controller",
    "SymphonyController": "symphony.controller",
    "GoodVibeController": "goodvibe.controller",
    "MajesticHomeController": "majestichome.controller",
    "MotoMotionController": "motomotion.controller",
    "PowersBeddingController": "keeson.powersbedding",
    "HestiaController": "hestia.controller",
    "HJBedController": "hjbed.controller",
    "RichmatAppController": "richmat_app.controller",
    "DoubleSleepController": "doublesleep.controller",
    "GmmotorController": "gmmotor.controller",
    "GmmotorDeskController": "gmmotor.desk",
    "GmmotorSleepController": "gmmotor.sleep",
    'TempurCurveController': 'tempur_curve',
    'QPlusAppController': 'qplus_app',
    'SertaMPRemoteController': 'serta_mp_remote',
    'OmazzAdjustoIIIController': 'omazz_adjusto_iii',
    'ErgomotionAppController': 'ergomotion_app',
    'BaseRemoteController': 'baseremote.controller',
    'RichmatClassicController': 'richmat_classic.controller',
    'Ergomotion4Controller': 'ergomotion4.controller',
    'RowControlController': 'row_control',
    'ErgoBQController': 'ergobq.controller',
    'ErgoSlimController': 'ergo_slim',
    'TempurAUController': 'tempur_au',
    "LotusSlimflexController": "lotus_slimflex",
    "EmmasRemoteController": "emmas_remote",
    "CasperBaseController": "casper_base.controller",
    "HushBaseController": "hush_base.controller",
    "SilkSnowController": "casper_base.silksnow",
    "RichmatLegacyController": "richmat_legacy.controller",
    "LuunaController": "luuna.controller",
    "MLineController": "mline.controller",
    "SincaComfortController": "sinca_comfort.controller",
    "HushSleepController": "hush_sleep.controller",
    "CasperSleepController": "casper_sleep.controller",
    "ComfortEnhancementsController": "comfort_enhancements.controller",
    "EshineController": "eshine.controller",
    "AlyaController": "alya.controller",
    "EshineOkinController": "eshine_okin.controller",
    "JalonController": "keeson.jalon",
    "KonfurtController": ("keeson.konfurt", "KonfurtController"),
    "ErgoSportiveController": ("keeson.ergosportive", "ErgoSportiveController"),
    "KingKoilController": ("keeson.kingkoil", "KingKoilController"),
    "SomosController": ("keeson.somos", "SomosController"),
    "EnsoController": ("keeson.enso", "EnsoController"),
    "SealyController": ("sealy.controller", "SealyController"),
    "SleepAssistProController": "keeson.sleep_assist_pro",
    "SleepAssistantController": "sleep_assistant.controller",
    "YamadaController": ("keeson.yamada", "YamadaController"),
    "BetterLiving2Controller": ("keeson.betterliving2", "BetterLiving2Controller"),
    "GlideawayMotionController": "glideaway_motion.controller",
    "BedSenseController": "bedsense",
    "InnovaController": "innova",
    "StarcodeM5X5Controller": "starcode.m5x5",
    "FurniMoveController": "furnimove.controller",
    "FsmRelaxController": "fsm_relax.controller",
    "JobsController": "serenity.jobs",
    "RestfulController": "serenity.controller",
    "SerenityController": "serenity.controller",
    "TranquilController": "serenity.controller",
    "ZSeriesController": "serenity.controller",
    "SimmonsController": "simmons.controller",
    "AdjustaMattressController": "adjustamattress.controller",
    "AdjustableLumbarController": "adjustable_lumbar",
    "PersonalComfortBase": "personal_comfort.controller",
    "PersonalComfortAir": "personal_comfort.air",
    "ActiveSleepController": "active_sleep.controller",
    "ParamountController": "paramount.controller",
    "AdjustableBedAppController": "adjustable_lumbar",
    "BedJetPowerLayerController": "bedjet_powerlayer",
    "RufRichmatController": "ruf_richmat.controller",
    "RufRichmatSleepController": "ruf_richmat.sleep",
    "RichmatMhController": "richmat_mh.controller",
    "CustomaticController": "customatic.controller",
    "CustomaticDemoController": "customatic_demo.controller",
    "CoolBaseController": "coolbase",
    "DewertOkinRfGatewayController": "dewertokin_rf_gateway",
    "DewertOkinUuidRfGatewayController": "dewertokin_rf_gateway",
    "JensenController": "jensen.controller",
    "JensenLinonController": "jensen.linon",
    "ComfortMotionController": "comfort_motion",
    "JiecangController": "jiecang.controller",
    "JiecangAppController": "jiecang.app",
    "DreamotionSmartController": "jiecang.dreamotion_smart",
    "SmartComfortController": "smart_comfort.controller",
    "IsleepController": "isleep",
    "RizeController": "kaidi.rize",
    "ComfyController": "kaidi.comfy",
    "KaidiController": "kaidi.controller",
    "MeisemobellController": "meisemobell.controller",
    "LevaController": "leva",
    "FlexxMotionController": "dreamsense.flexx_motion",
    "AwMotionController": "dreamsense.awmotion",
    "LikimioController": "dreamsense.likimio",
    "MuuegmController": "dreamsense.muuegm",
    "LinxController": "linx.controller",
    "SymphonySleepController": ("keeson.symphony_sleep", "SymphonySleepController"),
    "JunaSleepController": ("keeson.junasleep", "JunaSleepController"),
    "KeesonController": "keeson.controller",
    "AskonaController": "keeson.askona",
    "OrmatekController": "keeson.ormatek",
    "AgingPlaceController": "keeson.agingplace",
    "LeggettGen2Controller": "leggett.gen2",
    "LeggettLpLegacyController": "leggett.lp_legacy",
    "LeggettOkinController": "leggett.okin",
    "LeggettWilinkeController": "leggett.wilinke",
    "LimossController": "limoss.controller",
    "LimossRemoteController": "limoss.remote",
    "LinakController": "linak.controller",
    "AmbientController": "ambient.controller",
    "VindoController": "vindo",
    "SilvermotionController": "silvermotion.controller",
    "SmartBedController": "smartbed.controller",
    "LogicdataController": "logicdata.controller",
    "LogicdataAppController": "logicdata.app",
    "LogicdataAirPumpController": "logicdata.air_pump",
    "MaloufAppController": "malouf.app",
    "MotionBedController": "motion_bed.controller",
    "BedgearController": "bedgear.controller",
    "ErgoBedController": "bedgear.ergobed",
    "VivaSleepController": "bedgear.vivasleep",
    "MotoSleepController": "motosleep",
    "RoncoMotionController": "ronco_motion.controller",
    "OctoController": "octo.controller",
    "OkimikiController": "okimiki.controller",
    "Okin7ByteController": "okin_7byte",
    "OkinCB35Controller": "okin_cb35",
    "OkinCstController": "okin_cst",
    "OkinHandleController": "okin_handle",
    "OkimattMotionController": "okimattmotion",
    "OkinMotionBedController": "okin_motionbed",
    "OkinNordicController": "okin_nordic",
    "BfCherishController": "bf_cherish.controller",
    "OkinOreController": "okin_ore",
    "OkinRfEcoBtController": "okin_rf_eco_bt",
    "OkinUuidController": "okin_uuid.controller",
    "ComfortFurnitureController": "keeson.comfortfurniture",
    "OreComfortBedController": "ore_comfort_bed",
    "RemacroController": "remacro.controller",
    "ReverieController": "reverie.controller",
    "ReverieNightstandController": "reverie.nightstand",
    "TopcareController": "richmat.topcare",
    "ComfortBedController": "comfort_bed.controller",
    "AvocadoPlusController": "richmat.avocado_plus",
    "AtlasLiftController": "richmat.atlas_lift",
    "JeromeAdjustableBaseController": "richmat.jerome_adjustable_base",
    "PurelySleepController": "richmat.purely_sleep",
    "RichmatController": "richmat.controller",
    "RondureController": "rondure",
    "ScottLivingController": "scott_living",
    "SleepNumberController": "sleep_number.controller",
    "SleepNumberMcrController": "sleep_number.mcr",
    "SleeptrackerController": ("sleeptracker.controller", "SleeptrackerController"),
    "SleepStarController": "sleepstar",
    "SleepysBox25Controller": "sleepys.box25",
    "SleepysBox25LegacyController": "sleepys.box25",
    "SolaceController": "solace.controller",
    "StarElevateController": "starcode.star_elevate",
    "AiBedController": "ai_bed.controller",
    "SutaController": "suta.controller",
    "TrueMotionController": "truemotion.controller",
    "SvaneController": "svane.controller",
    "ThriveSleepController": "thrivesleep.controller",
    "TiMOTIONAhfController": "timotion_ahf",
    "VibradormController": "vibradorm.controller",
    "VibradormAppController": "vibradorm.app",
    "VMatBasicController": "vmatbasic.controller",
    "StarcodeAbm5_4Controller": "starcode.abm5_4",
    "WoosaController": "woosa",
}

__all__ = [
    "ArConnectController",
    "BevmarksController",
    "GhostBedController",
    "InstantComfortBase",
    "DoubleSleepController",
    'TempurCurveController',
    'QPlusAppController',
    'SertaMPRemoteController',
    'OmazzAdjustoIIIController',
    'ErgomotionAppController',
    'BaseRemoteController',
    'RichmatClassicController',
    'Ergomotion4Controller',
    'RowControlController',
    'ErgoBQController',
    'ErgoSlimController',
    'TempurAUController',
    "LotusSlimflexController",
    "EmmasRemoteController",

    # Base class
    "BedController",
    # Protocol-based controllers
    "BedJetPowerLayerController",
    "DewertOkinRfGatewayController",
    "DewertOkinUuidRfGatewayController",
    "OkinCB35Controller",
    "OkinCstController",
    "OkinHandleController",
    "BfCherishController",
    "OkinOreController",
    "OkinRfEcoBtController",
    "OkinUuidController",
    "Okin7ByteController",
    "ComfortFurnitureController",
    "OreComfortBedController",
    "InnovaController",
    "OkinMotionBedController",
    "UltramaticController",
    "OkinNordicController",
    "LeggettGen2Controller",
    "LeggettLpLegacyController",
    "LeggettOkinController",
    "LeggettWilinkeController",
    # Brand-specific controllers
    "CoolBaseController",
    "ComfortMotionController",
    "JiecangController",
    "JiecangAppController",
    "DreamotionSmartController",
    "JensenController",
    "JensenLinonController",
    "KaidiController",
    "KeesonController",
    "OrmatekController",
    "JalonBedController",
    "SymphonyController",
    "LimossController",
    "LinakController",
    "AmbientController",
    "VindoController",
    "MeisemobellController",
    "LevaController",
    "LikimioController",
    "LinxController",
    "LogicdataController",
    "LogicdataAppController",
    "LogicdataAirPumpController",
    "BedgearController",
    "MotoSleepController",
    "OctoController",
    "OkimikiController",
    "RemacroController",
    "ReverieController",
    "ReverieNightstandController",
    "JeromeAdjustableBaseController",
    "PurelySleepController",
    "RichmatController",
    "RondureController",
    "ScottLivingController",
    "SleepNumberController",
    "SleepNumberMcrController",
    "SleepStarController",
    "SleepysBox25Controller",
    "SleepysBox25LegacyController",
    "StarElevateController",
    "SolaceController",
    "SonicSleepController",
    "SvaneController",
    "SutaController",
    "SmartComfortController",
    "ThriveSleepController",
    "TiMOTIONAhfController",
    "VibradormController",
    "VibradormAppController",
    "WoosaController",
]


def __getattr__(name: str) -> type[BedController]:
    """Resolve compatibility exports without importing unrelated controllers."""
    module_name = _EXPORT_MODULES.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module = import_module(f".{module_name}", __name__)
    controller: type[BedController] = getattr(module, name)
    globals()[name] = controller
    return controller
