"""Where each entity the integration can create sits in the Lovelace card.

Reads the placement of every entity offline controllers' specs declare, and of
the entities static descriptions build. The frontend tests attach these placements
to their mock entities by translation key, so the card is tested against what
the integration really publishes.

Regenerate the fixture after adding or moving an entity::

    uv run --no-sync python -m tests.card_placements
"""

from __future__ import annotations

import ast
import asyncio
import copy
import json
from collections.abc import Callable, Iterable, Iterator
from dataclasses import fields, replace
from itertools import chain
from pathlib import Path
from typing import NamedTuple, cast
from unittest.mock import MagicMock, patch

from homeassistant.components.light import LightEntityDescription
from homeassistant.helpers.entity import Entity

from custom_components.adjustable_bed.beds.base import BedController
from custom_components.adjustable_bed.beds.entity_specs import (
    ControllerMediaPlayerSpec,
    MotorControlSpec,
    ProductButtonSpec,
)
from custom_components.adjustable_bed.beds.sleeptracker import protocol as sleeptracker_protocol
from custom_components.adjustable_bed.binary_sensor import (
    BINARY_SENSOR_DESCRIPTIONS,
    AdjustableBedConnectionSensor,
    AdjustableBedControllerStateBinarySensor,
    AdjustableBedPresenceSensor,
)
from custom_components.adjustable_bed.button import (
    BUTTON_DESCRIPTIONS,
    AdjustableBedButton,
    AdjustableBedProductButton,
    ControllerActionButton,
    PairedBedCombinedButton,
    PairedBedCombinedMotorButton,
    PairedBedGestureReleaseButton,
    PairedBedStopButton,
)
from custom_components.adjustable_bed.card import (
    CARD_CLIMATE,
    CardPlacement,
    CardRole,
    motor_card,
)
from custom_components.adjustable_bed.climate import (
    FOOTWARMING_CLIMATE_DESCRIPTION,
    SLEEP_NUMBER_THERMAL_CLIMATE_DESCRIPTION,
    AdjustableBedClimate,
    AdjustableBedTemperatureClimate,
    _build_side_footwarming_climate_description,
    _build_side_thermal_climate_description,
)
from custom_components.adjustable_bed.cover import (
    COVER_DESCRIPTIONS,
    AdjustableBedCover,
    _build_cover_description,
)
from custom_components.adjustable_bed.entity import PlacedInCard
from custom_components.adjustable_bed.light import (
    LIGHT_DESCRIPTION,
    AdjustableBedAssumedLight,
    AdjustableBedLight,
    AdjustableBedOnOffLight,
)
from custom_components.adjustable_bed.media_player import (
    SPEAKER_TRANSLATION_KEY,
    AdjustableBedMediaPlayer,
)
from custom_components.adjustable_bed.number import (
    FAN_LEVEL_DESCRIPTION,
    LIGHT_LEVEL_DESCRIPTION,
    MASSAGE_NUMBER_DESCRIPTIONS,
    NUMBER_DESCRIPTIONS,
    SLEEP_NUMBER_SETTING_DESCRIPTION,
    SLEEP_NUMBER_SETTING_LEFT_DESCRIPTION,
    SLEEP_NUMBER_SETTING_RIGHT_DESCRIPTION,
    AdjustableBedControllerNumber,
    AdjustableBedLevelNumber,
    AdjustableBedMassageNumber,
    AdjustableBedPositionNumber,
    AdjustableBedSideStateNumber,
    AdjustableBedSleepNumberSettingNumber,
    PairedBedCombinedMassageNumber,
    PairedBedCombinedPositionNumber,
    _build_position_description,
)
from custom_components.adjustable_bed.position_estimate_entities import (
    EstimatedPositionNumber,
    MatchSideButton,
    RemoteUsedButton,
    SavedPositionButton,
    SavedPositionsSensor,
    SetReferenceButton,
)
from custom_components.adjustable_bed.position_estimate_services import ESTIMATED_MOTORS
from custom_components.adjustable_bed.select import (
    FOOTWARMING_TIMER_DESCRIPTION,
    FOOTWARMING_TIMER_LEFT_DESCRIPTION,
    FOOTWARMING_TIMER_RIGHT_DESCRIPTION,
    FOUNDATION_PRESET_LEFT_DESCRIPTION,
    FOUNDATION_PRESET_RIGHT_DESCRIPTION,
    LIGHT_TIMER_DESCRIPTION,
    MASSAGE_TIMER_DESCRIPTION,
    THERMAL_TIMER_DESCRIPTION,
    THERMAL_TIMER_LEFT_DESCRIPTION,
    THERMAL_TIMER_RIGHT_DESCRIPTION,
    AdjustableBedControllerSelect,
    AdjustableBedControllerStateSelect,
    AdjustableBedMassageTimerSelect,
    AdjustableBedSideStateSelect,
)
from custom_components.adjustable_bed.sensor import (
    MASSAGE_SENSOR_DESCRIPTIONS,
    SENSOR_DESCRIPTIONS,
    AdjustableBedAngleSensor,
    AdjustableBedControllerStateSensor,
    AdjustableBedMassageSensor,
)
from custom_components.adjustable_bed.switch import (
    SWITCH_DESCRIPTIONS,
    AdjustableBedControllerSwitch,
    AdjustableBedSwitch,
    PairedBedCombinedControllerSwitch,
)
from tests.entity_translation_reachability import (
    INTEGRATION,
    _motion_bed_controllers,
    factory_controllers,
)

FIXTURE = Path(__file__).parent / "fixtures/card_placements.json"
# Each spec class's platform and the position of its translation_key field.
SPEC_PLATFORMS = {
    "MotorControlSpec": ("cover", 1),
    "ControllerButtonSpec": ("button", 4),
    "ControllerSelectSpec": ("select", 1),
    "ControllerNumberSpec": ("number", 1),
    "ControllerSwitchSpec": ("switch", 1),
    "ControllerStateSensorSpec": ("sensor", 1),
    "ControllerStateBinarySensorSpec": ("binary_sensor", 1),
}


def _runtime() -> MagicMock:
    runtime = MagicMock()
    runtime.entity_side = None
    runtime.capability_controller = None
    return runtime


class Placed(NamedTuple):
    """An entity a spec declares: its class, constructor arguments, key and placement.

    Reading these from specs, instead of building the entity, keeps the full
    catalog walk (hundreds of thousands of entities) cheap. ``sample_entities``
    builds the distinct ones for real to prove they agree.
    """

    cls: type[PlacedInCard]
    args: tuple[object, ...]
    translation_key: str | None
    card: CardPlacement

    def build(self, runtime: MagicMock) -> Entity:
        # Each entity class takes the runtime and its spec or description, which
        # PlacedInCard, a mixin without a constructor, cannot state.
        return cast("Callable[..., Entity]", self.cls)(runtime, *self.args)


def motor_entities(specs: Iterable[MotorControlSpec]) -> Iterator[Placed]:
    """Each motor's cover and its combined both-sides buttons."""
    for spec in specs:
        key = spec.translation_key or spec.key
        yield Placed(AdjustableBedCover, (_build_cover_description(spec),), key, motor_card(key))
        # A natively sided motor differs between sides, so it is never combined.
        if not spec.translation_key.endswith(("_left", "_right")):
            for direction, role in (("up", CardRole.UP), ("down", CardRole.DOWN)):
                yield Placed(
                    PairedBedCombinedMotorButton,
                    (spec, direction),
                    f"{spec.translation_key}_{direction}",
                    motor_card(spec.translation_key, role),
                )


def spec_entities(controller: BedController) -> Iterator[Placed]:
    """Every entity a controller's specs declare, as its platform builds it."""
    yield from motor_entities(controller.motor_control_specs)
    for spec in controller.position_number_specs:
        yield Placed(
            AdjustableBedPositionNumber,
            (_build_position_description(spec),),
            spec.translation_key or spec.key,
            motor_card(spec.motor),
        )
    for spec in controller.controller_button_specs:
        if isinstance(spec, ProductButtonSpec):
            yield Placed(AdjustableBedProductButton, (spec,), "product_action", spec.card)
        else:
            # An untranslated action takes the class's shared "remote_action" key.
            key = "remote_action" if spec.translation_key is None else spec.translation_key
            yield Placed(ControllerActionButton, (spec,), key, spec.card)
    for spec in controller.controller_temperature_specs:
        yield Placed(AdjustableBedTemperatureClimate, (spec,), spec.key, CARD_CLIMATE)
    for spec in controller.controller_switch_specs:
        yield Placed(AdjustableBedControllerSwitch, (spec,), spec.translation_key, spec.card)
        if spec.combine_sides and spec.state_key is not None:
            yield Placed(PairedBedCombinedControllerSwitch, (spec,), spec.translation_key, spec.card)
    for spec in controller.controller_media_player_specs:
        yield Placed(AdjustableBedMediaPlayer, (spec,), SPEAKER_TRANSLATION_KEY, spec.card)
    for spec in controller.controller_light_specs:
        yield Placed(
            AdjustableBedOnOffLight,
            (LightEntityDescription(key=spec.key), spec),
            spec.key,
            spec.card,
        )
    for cls, specs in (
        (AdjustableBedControllerSelect, controller.controller_select_specs),
        (AdjustableBedControllerNumber, controller.controller_number_specs),
        (AdjustableBedControllerStateSensor, controller.controller_state_sensor_specs),
        (AdjustableBedControllerStateBinarySensor, controller.controller_state_binary_sensor_specs),
    ):
        yield from (Placed(cls, (spec,), spec.translation_key, spec.card) for spec in specs)


def runtime_variants(controllers: Iterable[BedController]) -> Iterator[BedController]:
    """Yield each controller, plus copies in states only a live bed reports.

    Some controls exist only for a reported model, layout or page, which no
    offline configuration reaches.
    """
    from custom_components.adjustable_bed.beds.active_sleep.controller import ActiveSleepController
    from custom_components.adjustable_bed.beds.adjustable_lumbar import AdjustableLumbarController
    from custom_components.adjustable_bed.beds.ativita.controller import AtivitaController
    from custom_components.adjustable_bed.beds.auto_pilot_2.controller import AutoPilotController
    from custom_components.adjustable_bed.beds.baseremote.controller import BaseRemoteController
    from custom_components.adjustable_bed.beds.cheers_smart_butler.controller import (
        CheersSmartButlerController,
    )
    from custom_components.adjustable_bed.beds.dorsal.controller import DorsalController
    from custom_components.adjustable_bed.beds.dreamsense.awmotion import AwMotionController
    from custom_components.adjustable_bed.beds.dreamsense.controller import DreamSenseController
    from custom_components.adjustable_bed.beds.dreamsense.flexx_link import FlexxLinkController
    from custom_components.adjustable_bed.beds.dreamsense.flexx_motion import FlexxMotionController
    from custom_components.adjustable_bed.beds.dreamsense.likimio import LikimioController
    from custom_components.adjustable_bed.beds.dreamsense.muuegm import MuuegmController
    from custom_components.adjustable_bed.beds.dreamsense.xpbase import XPBaseController
    from custom_components.adjustable_bed.beds.ergobq.controller import ErgoBQController
    from custom_components.adjustable_bed.beds.fsm_relax.caresse import KeyboardController
    from custom_components.adjustable_bed.beds.fsm_relax.controller import FsmRelaxSetup
    from custom_components.adjustable_bed.beds.harlequin import HarlequinController
    from custom_components.adjustable_bed.beds.ictrl_x1 import ICtrlX1Controller
    from custom_components.adjustable_bed.beds.jiecang.avanti import AvantiController
    from custom_components.adjustable_bed.beds.jiecang.dream_comfort import DreamComfortController
    from custom_components.adjustable_bed.beds.jiecang.dream_motion import DreamMotionController
    from custom_components.adjustable_bed.beds.jiecang.dream_relax import DreamRelaxController
    from custom_components.adjustable_bed.beds.jiecang.lea import LeaController
    from custom_components.adjustable_bed.beds.jiecang.vitapur import VitapurController
    from custom_components.adjustable_bed.beds.keeson.enso import EnsoController
    from custom_components.adjustable_bed.beds.keeson.ergosportive import ErgoSportiveController
    from custom_components.adjustable_bed.beds.langjue import LangjueController
    from custom_components.adjustable_bed.beds.leggett.lp_control import LpControlRichmatController
    from custom_components.adjustable_bed.beds.moteck_tba3 import MoteckTba3Controller
    from custom_components.adjustable_bed.beds.okimiki.controller import OkimikiController
    from custom_components.adjustable_bed.beds.onlysnore.controller import OnlySnoreController
    from custom_components.adjustable_bed.beds.ore_ultramatic.controller import (
        OreDualRouteController,
    )
    from custom_components.adjustable_bed.beds.paramount.controller import ParamountController
    from custom_components.adjustable_bed.beds.relax_motion.controller import RelaxMotionController
    from custom_components.adjustable_bed.beds.restonic.controller import RestonicController
    from custom_components.adjustable_bed.beds.richmat.smart_base import SmartBaseController
    from custom_components.adjustable_bed.beds.richmat_classic.bedsmart import BedSmartController
    from custom_components.adjustable_bed.beds.richmat_classic.dreamlab import DreamlabController
    from custom_components.adjustable_bed.beds.richmat_classic.innova_control import (
        InnovaControlController,
    )
    from custom_components.adjustable_bed.beds.richmat_classic.jerome import JeromeController
    from custom_components.adjustable_bed.beds.richmat_classic.lp2 import Lp2Controller
    from custom_components.adjustable_bed.beds.richmat_classic.maxprime import MaxprimeController
    from custom_components.adjustable_bed.beds.richmat_classic.page_app import PageAppController
    from custom_components.adjustable_bed.beds.richmat_classic.profiles import load_catalog
    from custom_components.adjustable_bed.beds.richmat_classic.receive import ReceiveState
    from custom_components.adjustable_bed.beds.richmat_classic.resource_controller import (
        ResourceBedController,
    )
    from custom_components.adjustable_bed.beds.richmat_classic.resource_receive import (
        ResourceReceiveState,
    )
    from custom_components.adjustable_bed.beds.richmat_mh.app_controller import (
        RichmatMHAppController,
    )
    from custom_components.adjustable_bed.beds.rmcontrol.apps import RemoteAppController
    from custom_components.adjustable_bed.beds.ruf_richmat.controller import RufRichmatController
    from custom_components.adjustable_bed.beds.simmons_blue import SimmonsBlueController
    from custom_components.adjustable_bed.beds.sleeptracker.controller import SleeptrackerController
    from custom_components.adjustable_bed.beds.sleepys.app import (
        SLEEPYS_ELITE_SELECTORS,
        SleepysEliteAppController,
    )
    from custom_components.adjustable_bed.beds.smart_comfort.controller import (
        SmartComfortController,
    )
    from custom_components.adjustable_bed.beds.smartbed.controller import SmartBedController
    from custom_components.adjustable_bed.beds.solace.controller import SolaceController
    from custom_components.adjustable_bed.beds.solace.flexirest import FlexirestController
    from custom_components.adjustable_bed.beds.starcode.abm5_4 import (
        _POSITIVE_SELECTORS,
        StarcodeAbm5_4Controller,
    )
    from custom_components.adjustable_bed.beds.suta.controller import SutaController
    from custom_components.adjustable_bed.beds.truemotion.controller import TrueMotionController
    from custom_components.adjustable_bed.beds.vibradorm.app import VibradormAppController
    from custom_components.adjustable_bed.beds.vmatbasic.controller import VMatBasicController
    from custom_components.adjustable_bed.beds.zleep.controller import ZleepController
    from custom_components.adjustable_bed.codec import active_sleep as active_sleep_codec
    from custom_components.adjustable_bed.const import DORSAL_ROOMI_S655_PLUS
    from custom_components.adjustable_bed.profiles import (
        cheers_smart_butler,
        dorsal,
        harlequin,
        likimio,
        moteck_tba3,
        relax_motion,
        truemotion,
    )
    from custom_components.adjustable_bed.profiles import langjue as langjue_profiles
    from custom_components.adjustable_bed.profiles import vmatbasic as vmat_profiles
    from custom_components.adjustable_bed.profiles.auto_pilot_2 import MODELS as AUTO_PILOT_MODELS
    from custom_components.adjustable_bed.profiles.awmotion import PROFILES as AWMOTION_PROFILES
    from custom_components.adjustable_bed.profiles.dreamsense import PROFILES as DREAMSENSE_PROFILES
    from custom_components.adjustable_bed.profiles.enso import PROFILES as ENSO_PROFILES
    from custom_components.adjustable_bed.profiles.muuegm import PROFILES as MUUEGM_PROFILES
    from custom_components.adjustable_bed.profiles.simmons_blue import (
        LAYOUTS as SIMMONS_BLUE_LAYOUTS,
    )
    from custom_components.adjustable_bed.profiles.suta import (
        CURRENT_ROUTES as SUTA_CURRENT_ROUTES,
    )
    from custom_components.adjustable_bed.profiles.suta import ROUTES as SUTA_ROUTES
    from custom_components.adjustable_bed.profiles.zleep import Feature as ZleepFeature

    def variant(controller: BedController, **attributes: object) -> BedController:
        clone = copy.copy(controller)
        for name, value in attributes.items():
            setattr(clone, name, value)
        return clone

    from custom_components.adjustable_bed.beds.ar_connect.headboard import HeadboardController
    from custom_components.adjustable_bed.beds.ar_connect.native import NativeController

    dorsal_catalog_covered = False
    for controller in controllers:
        if isinstance(controller, AdjustableLumbarController):
            yield AdjustableLumbarController(
                controller._coordinator, device_name="STAR254201", stored_5a=True
            )
        if isinstance(controller, AutoPilotController):
            yield variant(controller, profile=AUTO_PILOT_MODELS["WTC-X6A"])
        if isinstance(controller, AtivitaController):
            status = controller.profile.new_status()
            reports = b"MECC0CB0PC0PB0 V2 #P1"
            if controller.profile.unreported:  # Nothing shows before its report.
                reports = b"MCC0CB0PC0PB0 B1 C15 D1 F1 N0 G1500 L2 V1 I1 H8 J15 O1 P15 U15 ES1L1C1P1"
            for frame in reports.split():
                status.receive(frame)
            yield variant(controller, status=status)
            if controller.profile.points == "drawn":  # Two zones have names of their own.
                status = copy.deepcopy(status)
                status.receive(b"Es1L0C0P1")
                yield variant(controller, status=status)
        if isinstance(controller, AvantiController):
            yield variant(controller, _layout_verified=True, _alarm_visible=True, _human_visible=controller.model.human)
        if isinstance(controller, (DreamMotionController, VitapurController)):
            yield variant(
                controller, _layout_verified=True, _alarm_visible=True, _human_visible=True,
                _has_light=True, _has_massage=True,
            )
        if isinstance(controller, DreamComfortController):
            yield variant(
                controller, _layout_verified=True, _alarm_visible=True, _yoga=True, _has_light=True, _has_massage=True,
            )
        if isinstance(controller, (DreamRelaxController, LeaController)):
            yield variant(controller, _layout_verified=True)
        if isinstance(controller, ICtrlX1Controller):
            yield variant(controller, session=replace(controller.session, layout=controller.profile.layouts[4]))
        if isinstance(controller, ErgoSportiveController):
            yield ErgoSportiveController(
                controller._coordinator,
                replace(
                    controller.profile, sensor="old_dsp_double",
                    controls=controller.profile.controls | {"lamp", "brightness", "massage_timer"},
                ),
            )
        if isinstance(controller, SolaceController) and not controller.supports_solace_audio:
            # A FlexiRest that reports audio shows the music panel.
            yield FlexirestController(controller._coordinator, {"audio": True})
        if isinstance(controller, LpControlRichmatController):
            # An enhanced receiver reporting every capability, with the split head.
            yield LpControlRichmatController(
                controller._coordinator, motors="head1_head2_feet", massage=True, light=True,
                enhanced=True, capabilities=0xFFFFF, frame7=True,
            )
        if isinstance(controller, HarlequinController):
            yield variant(controller, profile=harlequin.PROFILES["okin24_split"])
            sleep = HarlequinController(controller._coordinator, harlequin.PROFILES["xiaobao_split"])
            sleep._settings.slow_supported = True
            yield sleep
        if isinstance(controller, KeyboardController):
            for keys in (2, 4, 6, 8):
                capabilities = bytes((2, keys, 1, 0, 8))
                yield variant(controller, _capabilities=capabilities, setup=FsmRelaxSetup("chair"))
                for flags in range(4):
                    yield variant(
                        controller, _capabilities=capabilities,
                        setup=FsmRelaxSetup("bed", bool(flags & 1), bool(flags & 2)),
                    )
        if isinstance(controller, MoteckTba3Controller):
            yield variant(controller, _layout=moteck_tba3.LAYOUTS["4"])
        if isinstance(controller, NativeController):
            yield variant(controller, mask=0xf0, axes=("back", "legs", "head", "feet"))
            headboard = HeadboardController(controller._coordinator)
            yield variant(headboard, config=1)
        if type(controller).__name__ == "WellnessRetreatController":
            yield variant(controller, _layout="relax")
        if type(controller).__name__ == "EasyCtrlController":
            from custom_components.adjustable_bed.profiles.easyctrl import MODELS
            for profile in MODELS.values():
                yield variant(controller, profile=profile)
        if type(controller).__name__ == "DunlopilloController":
            from custom_components.adjustable_bed.profiles.dunlopillo import (
                PROFILES as DUNLOPILLO_PROFILES,
            )
            for layout, profile in DUNLOPILLO_PROFILES.items():
                yield variant(controller, layout=layout, profile=profile)

        if type(controller).__name__ == "PowersBeddingController":
            from custom_components.adjustable_bed.profiles.powersbedding import PROFILES
            for profile in PROFILES.values():
                yield variant(controller, profile=profile)

        yield controller
        if isinstance(controller, ErgoBQController):
            yield variant(controller, axes=(1, 2, 3, 4))
        if isinstance(controller, ZleepController):
            yield variant(controller, features=set(ZleepFeature))
        if isinstance(controller, RestonicController):
            for layout in ("lombar", "infinity"):
                yield RestonicController(controller._coordinator, branch="box24", layout=layout)
        if isinstance(controller, LangjueController):
            yield variant(
                controller, _head_foot=True, _axes={"back": 0, "legs": 1},
                _has_light=True, _has_massage=True,
            )
            for code in ("5515", "5517"):
                layout = langjue_profiles.CATALOG[code]
                yield variant(
                    controller, _profile=langjue_profiles.REST_ASSIST, _layout=layout,
                    _axes={motor: axis for axis, motor in enumerate(layout.slots) if motor is not None},
                    _has_light=layout.light, _has_massage=layout.massage,
                )
        if isinstance(controller, SimmonsBlueController):
            yield from (variant(controller, _layout=layout) for layout in SIMMONS_BLUE_LAYOUTS.values())
        if isinstance(controller, SmartBaseController):
            yield variant(controller, _flags={"led_on", "alarm"})
        if isinstance(controller, RemoteAppController):
            # The bed answered the light and clock questions.
            yield variant(controller, _reported_capabilities={"light", "alarm"})
        if isinstance(controller, SmartBedController) and controller.protocol == 5:
            yield variant(controller, _sonic=True, _rgb=True, _motors=5)
        if isinstance(controller, CheersSmartButlerController):
            for product in ("32", "725", cheers_smart_butler.MATTRESS):
                yield variant(controller, _profile=cheers_smart_butler.profile(product))
        if isinstance(controller, RelaxMotionController):
            for number in (14, 31, 32, 500, 725):
                for route in relax_motion.ROUTES:
                    yield variant(controller, number=number, route=route,
                                  model=relax_motion.model(number, route),
                                  profile=relax_motion.PROFILES["p2" if number > 450 and route == "relax" else "p1"])
        if isinstance(controller, DorsalController) and not dorsal_catalog_covered:
            dorsal_catalog_covered = True
            yield DorsalController(controller._coordinator, "roomi", None)
            yield DorsalController(controller._coordinator, DORSAL_ROOMI_S655_PLUS, None)
            for code, product in dorsal.products().items():
                if product.controls or product.alarm_modes:
                    yield DorsalController(controller._coordinator, "restored", code)
        if isinstance(controller, FlexxLinkController):
            yield variant(controller, _known={"clock", "light", "music"})
        elif isinstance(controller, FlexxMotionController):
            # The factory census already visits every Flexx model. Keep its own
            # profile while covering entities learned from capability replies.
            yield variant(controller, _known={"clock", "light"})
        elif isinstance(controller, AwMotionController):
            for profile in AWMOTION_PROFILES.values():
                yield variant(controller, profile=profile, _known={"clock", "light"})
        elif isinstance(controller, MuuegmController):
            for profile in MUUEGM_PROFILES.values():
                yield variant(controller, profile=profile, _known={"clock", "light"})
        elif isinstance(controller, LikimioController):
            yield variant(controller, _known={"light"})
            yield variant(controller, profile=likimio.PROFILES[likimio.NO_PRODUCT], _known={"clock"})
        elif isinstance(controller, XPBaseController):
            yield variant(controller, _known={"light"})
        elif isinstance(controller, DreamSenseController):
            for profile in DREAMSENSE_PROFILES.values():
                yield variant(controller, profile=profile, _known={"clock", "light", "music"})
        if type(controller) is EnsoController:
            for profile in ENSO_PROFILES.values():
                yield variant(controller, profile=profile)
        if isinstance(controller, TrueMotionController):
            for profile in truemotion.PROFILES.values():
                yield TrueMotionController(controller._coordinator, profile)
        if isinstance(controller, SutaController):
            for route in SUTA_ROUTES:
                name = "SUTA-unknown" if route == "fallback" else "SUTA" if route == "short-name" else route.split("*")[0]
                yield SutaController(controller._coordinator, name=name)
            for name in SUTA_CURRENT_ROUTES["single"]:
                if name.startswith("SUTA-"):
                    yield SutaController(
                        controller._coordinator, name=name, variant="smart_home_3_23_37",
                    )
        elif isinstance(controller, OreDualRouteController):
            for route in ("P1", "P2"):
                yield variant(controller, _route=route, profile=controller._profile_for(route))
        elif isinstance(controller, OnlySnoreController):
            yield variant(controller, _alarm_count=3)
        elif isinstance(controller, ActiveSleepController):
            yield variant(controller, _spec=active_sleep_codec.Spec(True, True, True, 5, 0),
                _bed_spec=active_sleep_codec.BedSpec(((0, 70), (0, 30), (20, 50), (0, 10)), 31))
        elif isinstance(controller, ParamountController):
            yield variant(controller, _mask=31, _height_bounds=(20, 70))
        elif isinstance(controller, OkimikiController):
            yield variant(controller, _menus={"light", "alarm"})
        elif isinstance(controller, SleeptrackerController):
            for model in sleeptracker_protocol.MODELS.values():
                for restricted in (False, True):
                    yield variant(controller, _model=model, _restricted=restricted)
        elif isinstance(controller, VMatBasicController):
            for profile in vmat_profiles.PROFILES.values():
                yield variant(controller, profile=profile)
        elif isinstance(controller, VibradormAppController):
            # The VMAT app profile also syncs both sides.
            profile = replace(
                controller.profile, app_profile="vmat", rgb=True, massage=True, floor_light=True
            )
            yield variant(controller, profile=profile)
            yield variant(controller, profile=replace(profile, app_profile="froli"))
        elif isinstance(controller, SleepysEliteAppController):
            for selector in SLEEPYS_ELITE_SELECTORS:
                yield variant(controller, selector=selector)
        elif isinstance(controller, StarcodeAbm5_4Controller):
            for selector in _POSITIVE_SELECTORS:
                yield variant(controller, command_selector=selector)
        elif isinstance(controller, SmartComfortController):
            yield variant(controller, _model=0x89, _flags=(7, 7, 7), _ready=True)
        elif isinstance(controller, RichmatMHAppController):
            for version in ("0000", "0001"):
                reported = variant(
                    controller, _version=version, _call_page=version == "0001",
                    _dev={"led": True, "alarm": True, "snore": True},
                    _detection=True, _waist=controller.app == "mlily_supreme",
                )
                for group in controller._mode_groups or (None,):
                    yield variant(reported, _group_type=group)
                if controller.app == "mlily_supreme" and controller._normal_selected:
                    yield variant(reported, _normal_ready=True)
        elif isinstance(controller, RufRichmatController):
            yield variant(controller, _normal_ready=True)
        elif isinstance(controller, ResourceBedController) and controller.app == "sleepfunction":
            from custom_components.adjustable_bed.beds.richmat_classic.sleepfunction import (
                SleepFunctionReceive,
            )
            layouts=("D1RM", "YGRM", *(key for key, model in load_catalog("sleepfunction").models.items() if len(model.modes)>1))
            for layout in layouts:
                model=load_catalog("sleepfunction").models[layout]
                yield variant(controller,layout=layout,_model=model,_controls=model.controls,
                              _receive=SleepFunctionReceive(light_capable=True))
        elif isinstance(controller, PageAppController):
            # Its keys are named as it is built, so each remote is a controller of its own.
            data = controller._coordinator.entry.data
            for layout in ("D1RM", "D9RM", "Y6RM", "UBRM", "P2RM", "BTRM", "DHRM", "YGRM", "DXRM", "W9RM"):
                if layout not in controller.page_app.layouts:
                    continue
                with patch.dict(data, product_type=layout):
                    page = PageAppController(controller._coordinator, app=controller.app)
                page._receive.light_capable = page._receive.aroma_capable = True
                yield page
        elif isinstance(controller, InnovaControlController):
            from custom_components.adjustable_bed.beds.richmat_classic.homezone import (
                HomeZoneReceive,
            )

            for layout in ("D9RM", "Y6RM", "BTRM", "E3RM", "GVRM", "U3RM"):
                model = load_catalog(controller.app).models[layout]
                yield variant(controller, layout=layout, _model=model, _controls=model.controls,
                              _receive=HomeZoneReceive(light_capable=True, aroma_capable=True))
        elif isinstance(controller, MaxprimeController):
            for layout in ("AORM", "DHRM", "D9RM", "DXRM", "E3RM", "GVRM", "U3RM", "Y6RM", "YFRM"):
                model = load_catalog(controller.app).models[layout]
                for wire in ("RAW", "FRAMED"):
                    yield variant(
                        controller, layout=layout, _model=model, _controls=model.controls,
                        _receive=ReceiveState(menu={"alarm", "light", "aroma"}, light_capable=True),
                        _wire=wire,
                    )
        elif isinstance(controller, BedSmartController):
            # Each command format lists its own controls once the bed connected.
            for layout in ("DHRM", "D1RM", "U3RM", "GVRM"):
                model = load_catalog(controller.app).models[layout]
                for wire in ("RAW", "FRAMED"):
                    yield variant(controller, layout=layout, _model=model, _controls=model.controls,
                                  _receive=ReceiveState(light_capable=True, aroma_capable=True),
                                  _wire=wire)
        elif isinstance(controller, Lp2Controller):
            for wire in ("RAW", "FRAMED"):
                yield variant(controller, _wire=wire)
        elif isinstance(controller, DreamlabController):
            for layout in ("D1RM", "F5RM", "Y6RM", "U3RM", "GVRM", "YFRM", "E3RM"):
                model = load_catalog(controller.app).models[layout]
                yield variant(controller, layout=layout, _model=model, _controls=model.controls,
                              _known_light=True)
        elif isinstance(controller, JeromeController):
            for layout in ("D1RM", "D9RM", "Y6RM", "R2RM", "DXRM", "B9TT"):
                model = load_catalog("jerome2").models[layout]
                yield variant(controller, layout=layout, _model=model, _controls=model.controls,
                              _receive=ReceiveState(light_capable=True, aroma_capable=True))
        elif isinstance(controller, BaseRemoteController):
            for layout in ("D1RM", "E3RM"):
                model = load_catalog(controller.app).models[layout]
                yield variant(controller, layout=layout, _model=model, _controls=model.controls,
                              _receive=ReceiveState(light_capable=True, aroma_capable=True))
        elif isinstance(controller, ResourceBedController):
            model = load_catalog(controller.app).models["D1RM"]
            yield variant(controller, layout="D1RM", _model=model, _controls=model.controls,
                          _receive=ResourceReceiveState(light_capable=True))


def controller_entities(controllers: Iterable[BedController]) -> list[Entity]:
    """Build the entities every controller's specs declare."""
    runtime = _runtime()
    return [
        placed.build(runtime)
        for controller in runtime_variants(controllers)
        for placed in spec_entities(controller)
    ]


def sample_entities(declared: Iterable[Placed]) -> list[Entity]:
    """Build each declared entity for real and check it publishes what was declared."""
    runtime = _runtime()
    entities: list[Entity] = []
    for placed in declared:
        entity = placed.build(runtime)
        assert isinstance(entity, PlacedInCard), placed.cls.__name__
        card = placed.card
        if isinstance(entity, AdjustableBedCover) and entity.entity_description.name_placeholders:
            # Units that share a name each move a motor of their own.
            card = motor_card(entity.entity_description.key)
        assert (entity.translation_key, entity._card) == (placed.translation_key, card), (
            f"{placed.cls.__name__} builds {entity.translation_key} {entity._card}, "
            f"not {placed.translation_key} {card}"
        )
        entities.append(entity)
    return entities


def description_entities() -> list[Entity]:
    """Build every entity a static description or a fixed class declares."""
    runtime = _runtime()
    sides = ("left", "right")
    presence = BINARY_SENSOR_DESCRIPTIONS[1]
    return [
        *(AdjustableBedButton(runtime, description) for description in BUTTON_DESCRIPTIONS),
        *(PairedBedCombinedButton(runtime, description) for description in BUTTON_DESCRIPTIONS),
        PairedBedStopButton(runtime),
        PairedBedGestureReleaseButton(runtime),
        # Product actions come from the selected product's catalog.
        AdjustableBedProductButton(runtime, ProductButtonSpec("action", "Action", MagicMock())),
        # Every bed speaker is the same entity in the same place.
        AdjustableBedMediaPlayer(runtime, ControllerMediaPlayerSpec("speaker", power_key=MagicMock())),
        *(
            entity
            for motor in ESTIMATED_MOTORS
            for entity in (
                EstimatedPositionNumber(runtime, MagicMock(), MagicMock(), motor),
                SetReferenceButton(runtime, MagicMock(), MagicMock(), motor),
            )
        ),
        RemoteUsedButton(runtime, MagicMock()),
        SavedPositionsSensor(runtime, MagicMock()),
        SavedPositionButton(runtime, MagicMock(), MagicMock()),
        *(
            MatchSideButton(runtime, MagicMock(), MagicMock(side=side), MagicMock(side=other))
            for side, other in (sides, sides[::-1])
        ),
        *(AdjustableBedCover(runtime, description) for description in COVER_DESCRIPTIONS),
        *(AdjustableBedPositionNumber(runtime, d) for d in NUMBER_DESCRIPTIONS),
        *(PairedBedCombinedPositionNumber(runtime, d) for d in NUMBER_DESCRIPTIONS),
        *(AdjustableBedMassageNumber(runtime, d) for d in MASSAGE_NUMBER_DESCRIPTIONS),
        *(PairedBedCombinedMassageNumber(runtime, d) for d in MASSAGE_NUMBER_DESCRIPTIONS),
        *(AdjustableBedLevelNumber(runtime, d) for d in (LIGHT_LEVEL_DESCRIPTION, FAN_LEVEL_DESCRIPTION)),
        AdjustableBedSleepNumberSettingNumber(runtime, SLEEP_NUMBER_SETTING_DESCRIPTION),
        *(
            AdjustableBedSideStateNumber(runtime, d)
            for d in (SLEEP_NUMBER_SETTING_LEFT_DESCRIPTION, SLEEP_NUMBER_SETTING_RIGHT_DESCRIPTION)
        ),
        AdjustableBedMassageTimerSelect(runtime, MASSAGE_TIMER_DESCRIPTION, [10]),
        *(
            AdjustableBedControllerStateSelect(runtime, d, [])
            for d in (LIGHT_TIMER_DESCRIPTION, THERMAL_TIMER_DESCRIPTION, FOOTWARMING_TIMER_DESCRIPTION)
        ),
        *(
            AdjustableBedSideStateSelect(runtime, d, [])
            for d in (
                THERMAL_TIMER_LEFT_DESCRIPTION,
                THERMAL_TIMER_RIGHT_DESCRIPTION,
                FOOTWARMING_TIMER_LEFT_DESCRIPTION,
                FOOTWARMING_TIMER_RIGHT_DESCRIPTION,
                FOUNDATION_PRESET_LEFT_DESCRIPTION,
                FOUNDATION_PRESET_RIGHT_DESCRIPTION,
            )
        ),
        *(AdjustableBedSwitch(runtime, d) for d in SWITCH_DESCRIPTIONS),
        *(AdjustableBedAngleSensor(runtime, d) for d in SENSOR_DESCRIPTIONS),
        *(AdjustableBedMassageSensor(runtime, d) for d in MASSAGE_SENSOR_DESCRIPTIONS),
        AdjustableBedConnectionSensor(runtime, BINARY_SENSOR_DESCRIPTIONS[0]),
        AdjustableBedPresenceSensor(runtime, presence),
        *(
            AdjustableBedPresenceSensor(
                runtime,
                replace(presence, key=f"{presence.key}_{side}", translation_key=f"{presence.key}_{side}"),
            )
            for side in sides
        ),
        *(
            AdjustableBedClimate(runtime, d)
            for d in (
                SLEEP_NUMBER_THERMAL_CLIMATE_DESCRIPTION,
                FOOTWARMING_CLIMATE_DESCRIPTION,
                *map(_build_side_thermal_climate_description, sides),
                *map(_build_side_footwarming_climate_description, sides),
            )
        ),
        AdjustableBedLight(runtime, LIGHT_DESCRIPTION),
        AdjustableBedOnOffLight(runtime, LIGHT_DESCRIPTION),
        AdjustableBedAssumedLight(runtime),
    ]


def placements(entities: Iterable[Entity]) -> dict[str, dict[str, str | int]]:
    """Map ``domain:translation_key`` to the placement its entities publish."""
    declared: list[Placed] = []
    for entity in entities:
        assert isinstance(entity, PlacedInCard), type(entity).__name__
        declared.append(Placed(type(entity), (), entity.translation_key, entity._card))
    return declared_placements(declared)


def declared_placements(declared: Iterable[Placed]) -> dict[str, dict[str, str | int]]:
    """Map ``domain:translation_key`` to the placement its entities publish."""
    result: dict[str, dict[str, str | int]] = {}
    domains: dict[type[PlacedInCard], str] = {}
    for placed in declared:
        if not placed.translation_key:
            continue
        domain = domains.get(placed.cls) or domains.setdefault(placed.cls, _domain(placed.cls))
        key = f"{domain}:{placed.translation_key}"
        attributes = placed.card.attributes
        if result.setdefault(key, attributes) != attributes:
            raise ValueError(f"{key} is placed as both {result[key]} and {attributes}")
    return dict(sorted(result.items()))


def _domain(cls: type[Entity]) -> str:
    for base in cls.__mro__:
        module = base.__module__
        if module.startswith("homeassistant.components."):
            return module.split(".")[2]
    raise TypeError(cls.__name__)


def literal_spec_placements() -> dict[str, dict[str, str | int]]:
    """Return the placement of every spec a bed states with a literal key.

    This reaches specs a bed builds only for what it reports at runtime. A
    placement that is not a plain card expression is left to the live specs.
    """
    from custom_components.adjustable_bed import card
    from custom_components.adjustable_bed.beds import base

    namespace = vars(card)
    result: dict[str, dict[str, str | int]] = {}
    for path in INTEGRATION.rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
            if name not in SPEC_PLATFORMS and name != "ProductButtonSpec":
                continue
            platform, position = SPEC_PLATFORMS.get(name, ("button", 4))
            keys = [kw.value for kw in node.keywords if kw.arg == "translation_key"]
            if len(node.args) > position:
                keys.append(node.args[position])
            if not keys or not isinstance(keys[0], ast.Constant) or not isinstance(keys[0].value, str):
                continue
            key = keys[0].value
            if name == "MotorControlSpec":
                placement = card.motor_card(key)
            elif name == "ProductButtonSpec":
                continue
            else:
                expressions = [kw.value for kw in node.keywords if kw.arg == "card"]
                if not expressions and name == "ControllerButtonSpec":
                    diag_exprs = [kw.value for kw in node.keywords if kw.arg == "diagnostic"]
                    if diag_exprs:
                        if isinstance(diag_exprs[0], ast.Constant) and diag_exprs[0].value is True:
                            placement = (
                                card.CARD_HIDDEN
                                if key not in ("catalog_action", "remote_action")
                                else card.CARD_UTILITY
                            )
                        elif (
                            isinstance(diag_exprs[0], ast.Constant)
                            and diag_exprs[0].value is False
                        ):
                            placement = card.CARD_UTILITY
                        else:
                            continue
                    else:
                        placement = card.CARD_UTILITY
                else:
                    try:
                        placement = (
                            eval(ast.unparse(expressions[0]), dict(namespace))
                            if expressions
                            else next(
                                f.default for f in fields(getattr(base, name)) if f.name == "card"
                            )
                        )
                    except NameError:
                        continue
            result[f"{platform}:{key}"] = placement.attributes
    return result


async def declared_entities() -> list[Placed]:
    """Every distinct entity offline controllers declare, without building them.

    A placement depends only on the class, key and card, so one record of each
    is kept; the catalog walk yields hundreds of thousands of duplicates.
    """
    # Motion Bed motors depend on the movement layout; its other specs do not.
    motion_bed_motors = [
        spec for controller in _motion_bed_controllers() for spec in controller.motor_control_specs
    ]
    declared = chain(
        (
            placed
            for controller in runtime_variants(await factory_controllers())
            for placed in spec_entities(controller)
        ),
        motor_entities(motion_bed_motors),
    )
    distinct: dict[tuple[type[PlacedInCard], str | None, CardPlacement], Placed] = {}
    for placed in declared:
        distinct.setdefault((placed.cls, placed.translation_key, placed.card), placed)
    return list(distinct.values())


def all_placements(declared: Iterable[Placed]) -> dict[str, dict[str, str | int]]:
    """Return the placement of every declared entity, every description and every literal spec."""
    result = declared_placements(declared)
    for key, attributes in (*placements(description_entities()).items(), *literal_spec_placements().items()):
        if result.setdefault(key, attributes) != attributes:
            raise ValueError(f"{key} is placed as both {result[key]} and {attributes}")
    return dict(sorted(result.items()))


def main() -> None:
    declared = asyncio.run(declared_entities())
    FIXTURE.write_text(json.dumps(all_placements(declared), indent=1) + "\n")


if __name__ == "__main__":
    main()
