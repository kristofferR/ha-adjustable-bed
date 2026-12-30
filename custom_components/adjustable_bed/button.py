"""Button entities for Adjustable Bed integration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Final

import voluptuous as vol
from homeassistant.auth.permissions import filter_entity_ids_by_permission
from homeassistant.auth.permissions.const import POLICY_CONTROL
from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ENTITY_MATCH_ALL, EntityCategory, Platform
from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback, async_get_platforms
from homeassistant.helpers.service import batched_entity_service_call
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_excluded_entity_ids,
    async_extract_referenced_entity_ids,
)

from .beds.base import CONTROLLER_GESTURE_RELEASE, BedController, controller_as, require_controller
from .beds.entity_specs import ProductButtonSpec
from .beds.family_actions import MotionBedModuleActions, SolaceAudioActions, YogaPresetActions
from .beds.limoss.remote_state import LIMOSS_REMOTE_MEMORY_NAMES
from .beds.octo.runtime import octo_controller
from .beds.remacro.discovery import remacro_side_lacks_global_stop
from .card import (
    CARD_HIDDEN,
    CARD_LIGHT_TOGGLE,
    CARD_MASSAGE,
    CARD_PRESETS,
    CARD_STOP,
    CARD_UTILITY,
    CardPlacement,
    CardRole,
    CardSection,
    memory_card,
    motor_card,
)
from .command_scheduler import check_first_frame
from .command_target import command_targets_allowed
from .const import (
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    BED_TYPE_AVOCADO_2,
    BED_TYPE_LIMOSS_REMOTE,
    BED_TYPE_MOTION_BED,
    BED_TYPE_MOTOSLEEP,
    BED_TYPE_OCTO,
    BED_TYPE_TIMOTION_AHF,
    BED_TYPE_WSILVER_PRODUCTS,
    DOMAIN,
    PAIR_CONNECTION_MODE_CONCURRENT,
    PAIR_CONNECTION_MODE_SEQUENTIAL,
    SIDE_BOTH,
)
from .controller_state import ControllerState
from .entity import AdjustableBedEntity, PlacedInCard, RenamesInPlace, hold_lease_attributes
from .entity_discovery import async_setup_dynamic_entities
from .entity_runtime import EntityRuntime, controller_side_scope
from .entity_sweep import PlatformEntities, records_entities
from .errors import BedNotConnectedError, invalid, rejected
from .labels import display_label
from .paired_coordinator import (
    PairedBedCoordinator,
    SingleAddressPairedCoordinator,
    entity_runtimes,
)
from .paired_topology import hold_command_connections
from .position_estimate import (
    invalidate_on_command,
    track_motor_command,
)
from .position_estimate_entities import async_setup_estimate_buttons
from .profile_id import entry_profile_id
from .runtime_data import entry_runtime, loaded_runtime

if TYPE_CHECKING:
    from homeassistant.helpers.entity import Entity

    from .beds.entity_specs import (
        ControllerButtonSpec,
        ControllerHoldSpec,
        ControllerMotorHoldSpec,
        MotorControlSpec,
    )
    from .beds.richmat.key_names import KeyNames
    from .coordinator import AdjustableBedCoordinator
    from .paired_coordinator import BedChild
    from .services import BedTarget, _Selection

_LOGGER = logging.getLogger(__name__)

_ADJUSTABLE_APP_BED_TYPES: Final = frozenset({BED_TYPE_ADJUSTABLE_BED, BED_TYPE_ADJUSTABLE_LUMBAR})

_MASSAGE_INTENSITY_BUTTON_KEY_MIGRATIONS = (
    ("massage_intensity_1", "massage_intensity_level_1"),
    ("massage_intensity_2", "massage_intensity_level_2"),
    ("massage_intensity_3", "massage_intensity_level_3"),
)


@dataclass(frozen=True, kw_only=True)
class AdjustableBedButtonEntityDescription(ButtonEntityDescription):
    """Describes a Adjustable Bed button entity."""

    press_fn: Callable[[BedController], Coroutine[Any, Any, None]] | None = None
    requires_massage: bool = False
    entity_category: EntityCategory | None = None
    is_coordinator_action: bool = (
        False  # If True, this is a coordinator-level action (connect/disconnect)
    )
    cancel_movement: bool = False  # If True, cancels any running motor command
    # Controller capability gating the entity, e.g. ``lambda c: c.supports_preset_zero_g``.
    is_supported: Callable[[BedController], bool] | None = None
    # Whether the button works right now, from the state the controller publishes.
    available_fn: Callable[[BedController], bool] | None = None
    # Used to gate memory buttons by the controller's actual slot count.
    memory_slot: int | None = None
    # Whether this is a memory programming button (requires supports_memory_programming)
    is_program_button: bool = False
    # Fills the ``{action}`` or ``{preset}`` of a translated name.
    placeholders: Mapping[str, str] | None = None
    # Without one, memory_slot and requires_massage place the button, or else it is a utility.
    card: CardPlacement | None = None


def _button_card(description: AdjustableBedButtonEntityDescription) -> CardPlacement:
    """Return where a described button sits in the card."""
    if description.card is not None:
        return description.card
    if description.memory_slot is not None:
        return memory_card(description.memory_slot, save=description.is_program_button)
    if description.requires_massage:
        return CARD_MASSAGE
    return CARD_UTILITY


def _key_names(runtimes: Iterable[EntityRuntime]) -> list[KeyNames | None]:
    return [
        controller.key_names if (controller := runtime.capability_controller) else None
        for runtime in runtimes
    ]


def _shown_spec(buttons: Iterable[tuple[ControllerButtonSpec, KeyNames | None]]) -> ControllerButtonSpec:
    """One button of one or more remotes, named after its key if they agree on another name.

    Fans can differ in name, but a fan is never shown as a massage.
    """
    pairs = tuple(buttons)
    shown = [names.button(spec) if names is not None else spec for spec, names in pairs]
    first = shown[0]
    if any(item is spec for item, (spec, _names) in zip(shown, pairs, strict=True)):
        return pairs[0][0]
    same = all(
        (item.translation_key, item.translation_placeholders)
        == (first.translation_key, first.translation_placeholders)
        for item in shown
    )
    return first if same or all(names is not None and names.fans for _spec, names in pairs) else pairs[0][0]


def _enabled_as_offered(
    description: AdjustableBedButtonEntityDescription, runtimes: Iterable[EntityRuntime]
) -> AdjustableBedButtonEntityDescription:
    """The same button, disabled for new owners where no bed here has anything for it to do."""
    if all(
        controller is not None and description.key in controller.buttons_off_by_default
        for controller in (runtime.capability_controller for runtime in runtimes)
    ):
        return replace(description, entity_registry_enabled_default=False)
    return description


def _shown_description(
    description: AdjustableBedButtonEntityDescription, remotes: Sequence[KeyNames | None]
) -> AdjustableBedButtonEntityDescription:
    """The same for a shared button."""
    shown = [
        names.shared_button(description.key) if names is not None else None for names in remotes
    ]
    if None in shown or (look := shown[0]) is None:
        return description
    if any(other != look for other in shown) and not all(names and names.fans for names in remotes):
        return description
    return replace(
        description,
        translation_key=look.translation_key,
        placeholders=look.placeholders and _placeholders(look.placeholders),
        icon=look.icon or (
            description.icon if description.requires_massage or description.is_program_button
            else _ICONS.get(look.translation_key, "mdi:gesture-tap")
        ),
        card=look.card,
        requires_massage=False,
    )


def _placeholders(values: Mapping[str, str]) -> dict[str, str]:
    """The values of a translated name: "Save {preset}" has the preset's name mid-sentence."""
    return {
        name: display_label(value, mid_sentence=name == "preset") for name, value in values.items()
    }


def _supports_solace_audio(controller: BedController) -> bool:
    solace = controller_as(controller, SolaceAudioActions)
    return solace is not None and solace.supports_solace_audio


def _solace_audio_available(controller: BedController) -> bool:
    solace = controller_as(controller, SolaceAudioActions)
    return solace is not None and solace.solace_audio_available


def _relaxing_bedtime_available(controller: BedController) -> bool:
    solace = controller_as(controller, SolaceAudioActions)
    return solace is None or not solace.supports_solace_audio or solace.solace_audio_available


def _check_solace_button(
    description: AdjustableBedButtonEntityDescription,
    press: Callable[[BedController], Coroutine[Any, Any, None]],
) -> Callable[[BedController], Coroutine[Any, Any, None]]:
    """Recheck the profile where Solace can pick another app during connection."""
    supported = description.is_supported
    if supported is None or not (description.requires_massage or description.available_fn):
        return press

    async def run(controller: BedController) -> None:
        if isinstance(controller, SolaceAudioActions) and not supported(controller):
            raise invalid("not_supported_by_bed", feature=display_label(description.key))
        await press(controller)

    return run


async def _prepare_paired_solace_audio(controller: BedController) -> Callable[[], None]:
    audio = controller_as(controller, SolaceAudioActions)
    if audio is None:
        raise invalid("solace_audio_unavailable")
    return await audio.async_prepare_solace_audio()


BUTTON_DESCRIPTIONS: tuple[AdjustableBedButtonEntityDescription, ...] = (
    # Preset buttons
    AdjustableBedButtonEntityDescription(
        key="preset_memory_1",
        translation_key="preset_memory_1",
        icon="mdi:numeric-1-box",
        press_fn=lambda ctrl: ctrl.preset_memory(1),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=1,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_memory_2",
        translation_key="preset_memory_2",
        icon="mdi:numeric-2-box",
        press_fn=lambda ctrl: ctrl.preset_memory(2),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=2,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_memory_3",
        translation_key="preset_memory_3",
        icon="mdi:numeric-3-box",
        press_fn=lambda ctrl: ctrl.preset_memory(3),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=3,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_memory_4",
        translation_key="preset_memory_4",
        icon="mdi:numeric-4-box",
        press_fn=lambda ctrl: ctrl.preset_memory(4),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=4,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_memory_5",
        translation_key="preset_memory_5",
        icon="mdi:numeric-5-box",
        press_fn=lambda ctrl: ctrl.preset_memory(5),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=5,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_memory_6",
        translation_key="preset_memory_6",
        icon="mdi:numeric-6-box",
        press_fn=lambda ctrl: ctrl.preset_memory(6),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=6,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_memory_7",
        translation_key="preset_memory_7",
        icon="mdi:numeric-7-box",
        press_fn=lambda ctrl: ctrl.preset_memory(7),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=7,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_memory_8",
        translation_key="preset_memory_8",
        icon="mdi:numeric-8-box",
        press_fn=lambda ctrl: ctrl.preset_memory(8),
        cancel_movement=True,
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=8,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_flat",
        translation_key="preset_flat",
        card=CARD_PRESETS,
        icon="mdi:bed",
        press_fn=lambda ctrl: ctrl.preset_flat(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_flat,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_zero_g",
        translation_key="preset_zero_g",
        card=CARD_PRESETS,
        icon="mdi:rocket-launch",
        press_fn=lambda ctrl: ctrl.preset_zero_g(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_zero_g,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_anti_snore",
        translation_key="preset_anti_snore",
        card=CARD_PRESETS,
        icon="mdi:sleep-off",
        press_fn=lambda ctrl: ctrl.preset_anti_snore(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_anti_snore,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_tv",
        translation_key="preset_tv",
        card=CARD_PRESETS,
        icon="mdi:television",
        press_fn=lambda ctrl: ctrl.preset_tv(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_tv,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_lounge",
        translation_key="preset_lounge",
        card=CARD_PRESETS,
        icon="mdi:seat-recline-normal",
        press_fn=lambda ctrl: ctrl.preset_lounge(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_lounge,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_reading",
        translation_key="preset_reading",
        card=CARD_PRESETS,
        icon="mdi:book-open-page-variant",
        press_fn=lambda ctrl: ctrl.preset_reading(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_reading,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_swing",
        translation_key="preset_swing",
        card=CARD_PRESETS,
        icon="mdi:bed-clock",
        press_fn=lambda ctrl: ctrl.preset_swing(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_swing,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_incline",
        translation_key="preset_incline",
        card=CARD_PRESETS,
        icon="mdi:angle-acute",
        press_fn=lambda ctrl: ctrl.preset_incline(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_incline,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_both_up",
        translation_key="preset_both_up",
        card=CARD_PRESETS,
        icon="mdi:arrow-up-bold",
        press_fn=lambda ctrl: ctrl.preset_both_up(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_preset_both_up,
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_yoga",
        translation_key="preset_yoga",
        card=CARD_PRESETS,
        icon="mdi:yoga",
        press_fn=lambda ctrl: require_controller(ctrl, YogaPresetActions).preset_yoga(),
        cancel_movement=True,
        is_supported=lambda c: (
            (yoga := controller_as(c, YogaPresetActions)) is not None and yoga.supports_preset_yoga
        ),
    ),
    AdjustableBedButtonEntityDescription(
        key="preset_relaxing_bedtime",
        translation_key="preset_relaxing_bedtime",
        card=CARD_PRESETS,
        icon="mdi:weather-night",
        press_fn=lambda ctrl: ctrl.preset_relaxing_bedtime(),
        available_fn=_relaxing_bedtime_available,
        cancel_movement=True,
        is_supported=lambda c: c.supports_relaxing_bedtime,
    ),
    AdjustableBedButtonEntityDescription(
        key="solace_music_toggle",
        translation_key="solace_music_toggle",
        icon="mdi:music",
        press_fn=lambda ctrl: require_controller(ctrl, SolaceAudioActions).solace_music_toggle(),
        is_supported=_supports_solace_audio,
        available_fn=_solace_audio_available,
    ),
    AdjustableBedButtonEntityDescription(
        key="solace_music_off",
        translation_key="solace_music_off",
        icon="mdi:music-off",
        press_fn=lambda ctrl: require_controller(ctrl, SolaceAudioActions).solace_music_off(),
        is_supported=_supports_solace_audio,
        available_fn=_solace_audio_available,
    ),
    # Program buttons (config category)
    AdjustableBedButtonEntityDescription(
        key="auxiliary_action",  # MotoSleep's panel E: save the anti-snore position.
        translation_key="auxiliary_action",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.auxiliary_action(),
        is_supported=lambda c: c.supports_auxiliary_action,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_1",
        translation_key="program_memory_1",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(1),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=1,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_2",
        translation_key="program_memory_2",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(2),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=2,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_3",
        translation_key="program_memory_3",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(3),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=3,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_4",
        translation_key="program_memory_4",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(4),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=4,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_5",
        translation_key="program_memory_5",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(5),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=5,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_6",
        translation_key="program_memory_6",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(6),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=6,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_7",
        translation_key="program_memory_7",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(7),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=7,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="program_memory_8",
        translation_key="program_memory_8",
        icon="mdi:content-save",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.program_memory(8),
        is_supported=lambda c: c.supports_memory_presets,
        memory_slot=8,
        is_program_button=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="control_mode_press_and_hold",
        translation_key="control_mode_press_and_hold",
        card=CARD_HIDDEN,
        icon="mdi:gesture-tap-hold",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.set_control_mode_press_and_hold(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_control_mode_press_and_hold,
    ),
    AdjustableBedButtonEntityDescription(
        key="control_mode_press_and_release",
        translation_key="control_mode_press_and_release",
        card=CARD_HIDDEN,
        icon="mdi:gesture-tap",
        entity_category=EntityCategory.CONFIG,
        press_fn=lambda ctrl: ctrl.set_control_mode_press_and_release(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_control_mode_configuration,
    ),
    # Stop button
    AdjustableBedButtonEntityDescription(
        key="stop",
        translation_key="stop",
        card=CARD_STOP,
        icon="mdi:stop",
        press_fn=lambda ctrl: ctrl.stop_all(),
        is_supported=lambda c: c.supports_stop_all,
    ),
    # Connection control buttons (diagnostic)
    AdjustableBedButtonEntityDescription(
        key="disconnect",
        name=None,
        translation_key="disconnect",
        card=CardPlacement(CardSection.CONNECTION, CardRole.DISCONNECT),
        icon="mdi:bluetooth-off",
        entity_category=EntityCategory.DIAGNOSTIC,
        is_coordinator_action=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="connect",
        name=None,
        translation_key="connect",
        card=CardPlacement(CardSection.CONNECTION, CardRole.CONNECT),
        icon="mdi:bluetooth-connect",
        entity_category=EntityCategory.DIAGNOSTIC,
        is_coordinator_action=True,
    ),
    AdjustableBedButtonEntityDescription(
        key="wake_controller",
        translation_key="wake_controller",
        icon="mdi:power",
        # A maintenance action normal control does not need.
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=False,
        press_fn=lambda ctrl: ctrl.wake(),
        is_supported=lambda c: c.supports_wake_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="reset_defaults",
        translation_key="reset_defaults",
        icon="mdi:restore",
        entity_category=EntityCategory.CONFIG,
        # One press resets the bed's settings, so it is opt-in like Factory reset.
        entity_registry_enabled_default=False,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.reset_defaults(),
        is_supported=lambda c: c.supports_reset_defaults,
    ),
    AdjustableBedButtonEntityDescription(
        key="factory_reset",
        translation_key="factory_reset",
        icon="mdi:alert-octagon-outline",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.factory_reset(),
        is_supported=lambda c: c.supports_factory_reset,
    ),
    # Massage buttons (only if has_massage)
    AdjustableBedButtonEntityDescription(
        key="massage_impulse_toggle",
        translation_key="massage_impulse_toggle",
        icon="mdi:pulse",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.impulse_toggle(),
        is_supported=lambda c: c.supports_impulse_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_wave_frequency_up",
        translation_key="massage_wave_frequency_up",
        icon="mdi:waveform",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_wave_frequency_up(),
        is_supported=lambda c: c.supports_massage_wave_frequency_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_wave_frequency_down",
        translation_key="massage_wave_frequency_down",
        icon="mdi:waveform",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_wave_frequency_down(),
        is_supported=lambda c: c.supports_massage_wave_frequency_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_all_off",
        translation_key="massage_all_off",
        icon="mdi:vibrate-off",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_off(),
        is_supported=lambda c: c.supports_massage_off_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_all_toggle",
        translation_key="massage_all_toggle",
        icon="mdi:vibrate",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_toggle(),
        is_supported=lambda c: c.supports_massage_toggle_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_all_up",
        translation_key="massage_all_up",
        icon="mdi:arrow-up-bold",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_intensity_up(),
        is_supported=lambda c: c.supports_massage_intensity_up_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_all_down",
        translation_key="massage_all_down",
        icon="mdi:arrow-down-bold",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_intensity_down(),
        is_supported=lambda c: c.supports_massage_intensity_step_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_head_toggle",
        translation_key="massage_head_toggle",
        icon="mdi:head",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_head_toggle(),
        is_supported=lambda c: c.supports_head_massage_toggle_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_head_up",
        translation_key="massage_head_up",
        icon="mdi:arrow-up",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_head_up(),
        is_supported=lambda c: c.supports_head_massage_intensity_up_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_head_down",
        translation_key="massage_head_down",
        icon="mdi:arrow-down",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_head_down(),
        is_supported=lambda c: c.supports_head_massage_intensity_step_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_foot_toggle",
        translation_key="massage_foot_toggle",
        icon="mdi:foot-print",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_foot_toggle(),
        is_supported=lambda c: c.supports_foot_massage_toggle_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_foot_up",
        translation_key="massage_foot_up",
        icon="mdi:arrow-up",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_foot_up(),
        is_supported=lambda c: c.supports_foot_massage_intensity_up_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_foot_down",
        translation_key="massage_foot_down",
        icon="mdi:arrow-down",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_foot_down(),
        is_supported=lambda c: c.supports_foot_massage_intensity_step_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_mode_step",
        translation_key="massage_mode_step",
        icon="mdi:format-list-numbered",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_mode_step(),
        is_supported=lambda c: c.supports_massage_mode_step_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_wave_next",
        translation_key="massage_wave_next",
        icon="mdi:waveform",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_wave_next(),
        is_supported=lambda c: c.supports_massage_wave_direction_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_wave_previous",
        translation_key="massage_wave_previous",
        icon="mdi:waveform",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_wave_previous(),
        is_supported=lambda c: c.supports_massage_wave_direction_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_intensity_level_1",
        translation_key="massage_intensity_level_1",
        icon="mdi:numeric-1-circle",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.set_massage_intensity_preset(1),
        is_supported=lambda c: c.supports_massage_intensity_preset_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_intensity_level_2",
        translation_key="massage_intensity_level_2",
        icon="mdi:numeric-2-circle",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.set_massage_intensity_preset(2),
        is_supported=lambda c: c.supports_massage_intensity_preset_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_intensity_level_3",
        translation_key="massage_intensity_level_3",
        icon="mdi:numeric-3-circle",
        requires_massage=True,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.set_massage_intensity_preset(3),
        is_supported=lambda c: c.supports_massage_intensity_preset_control,
    ),
    # Movement loops: the bed raises and lowers a section until Stop. The apps draw
    # them on the motor page. They were released as massage, hence the keys.
    AdjustableBedButtonEntityDescription(
        key="massage_circulation_full_body",
        translation_key="massage_circulation_full_body",
        icon="mdi:human",
        card=CARD_PRESETS,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_circulation_full_body(),
        is_supported=lambda c: c.supports_circulation_massage,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_circulation_head",
        translation_key="massage_circulation_head",
        icon="mdi:head",
        card=CARD_PRESETS,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_circulation_head(),
        is_supported=lambda c: c.supports_circulation_massage,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_circulation_leg",
        translation_key="massage_circulation_leg",
        icon="mdi:foot-print",
        card=CARD_PRESETS,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_circulation_leg(),
        is_supported=lambda c: c.supports_circulation_massage,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_circulation_hip",
        translation_key="massage_circulation_hip",
        icon="mdi:human-handsdown",
        card=CARD_PRESETS,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_circulation_hip(),
        is_supported=lambda c: c.supports_hip_circulation_massage,
    ),
    AdjustableBedButtonEntityDescription(
        key="massage_circulation_lumbar",
        translation_key="massage_circulation_lumbar",
        icon="mdi:human-handsdown",
        card=CARD_PRESETS,
        cancel_movement=True,
        press_fn=lambda ctrl: ctrl.massage_circulation_lumbar(),
        is_supported=lambda c: c.supports_lumbar_circulation_massage,
    ),
    # Light buttons
    AdjustableBedButtonEntityDescription(
        key="toggle_light",
        translation_key="toggle_light",
        card=CARD_LIGHT_TOGGLE,
        icon="mdi:lightbulb",
        press_fn=lambda ctrl: ctrl.lights_toggle(),
        is_supported=lambda c: c.supports_light_toggle_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="light_cycle",
        translation_key="light_cycle",
        card=CardPlacement(CardSection.LIGHTING, CardRole.CYCLE),
        icon="mdi:lightbulb-multiple",
        press_fn=lambda ctrl: ctrl.lights_on(),
        is_supported=lambda c: c.supports_light_cycle,
    ),
    # Utility buttons (Okin split-base sync / handset child lock). Both are
    # long holds, so cancel any running motor command like the other
    # long-running buttons.
    AdjustableBedButtonEntityDescription(
        key="sync_positions",
        translation_key="sync_positions",
        icon="mdi:sync",
        press_fn=lambda ctrl: ctrl.sync_positions(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_sync,
    ),
    AdjustableBedButtonEntityDescription(
        key="child_lock_toggle",
        translation_key="child_lock_toggle",
        icon="mdi:lock",
        press_fn=lambda ctrl: ctrl.child_lock_toggle(),
        cancel_movement=True,
        is_supported=lambda c: c.supports_child_lock,
    ),
    # Motor movement buttons (for discrete motor control beds)
    AdjustableBedButtonEntityDescription(
        key="head_up",
        translation_key="head_up",
        card=motor_card("head", CardRole.UP),
        icon="mdi:arrow-up",
        press_fn=lambda ctrl: ctrl.move_head_up(),
        cancel_movement=True,
        is_supported=lambda c: c.has_discrete_motor_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="head_down",
        translation_key="head_down",
        card=motor_card("head", CardRole.DOWN),
        icon="mdi:arrow-down",
        press_fn=lambda ctrl: ctrl.move_head_down(),
        cancel_movement=True,
        is_supported=lambda c: c.has_discrete_motor_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="legs_up",
        translation_key="legs_up",
        card=motor_card("legs", CardRole.UP),
        icon="mdi:arrow-up",
        press_fn=lambda ctrl: ctrl.move_legs_up(),
        cancel_movement=True,
        is_supported=lambda c: c.has_discrete_motor_control,
    ),
    AdjustableBedButtonEntityDescription(
        key="legs_down",
        translation_key="legs_down",
        card=motor_card("legs", CardRole.DOWN),
        icon="mdi:arrow-down",
        press_fn=lambda ctrl: ctrl.move_legs_down(),
        cancel_movement=True,
        is_supported=lambda c: c.has_discrete_motor_control,
    ),
)
_ICONS: Final = {description.translation_key: description.icon for description in BUTTON_DESCRIPTIONS}


def _button_resource(key: str) -> str | None:
    """Return the independently replaceable resource for a button action."""
    for motor in ("back", "legs", "head", "feet", "lumbar", "tilt", "bed_height"):
        if key in {f"{motor}_up", f"{motor}_down", f"{motor}_stop"}:
            return f"motor:{motor}"
    return None


def _moves_untimed(key: str, *, held: bool = False) -> bool:
    """Hardware presets, memory recalls, loops and held actions move the bed untimed."""
    return held or key.startswith(("preset_", "massage_circulation_"))


@records_entities(Platform.BUTTON)
async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: PlatformEntities,
) -> None:
    """Set up Adjustable Bed button entities."""
    if not hass.services.has_service(DOMAIN, "press_confirmed"):
        hass.services.async_register(
            DOMAIN, "press_confirmed", _dispatch_press_confirmed,
            cv.make_entity_service_schema({vol.Required("confirmed"): vol.All(cv.boolean, vol.In((True,)))}),
        )
    coordinator = entry_runtime(hass, entry.entry_id)
    # Opt-in travel-time estimates and saved positions (#601).
    async_setup_estimate_buttons(hass, entry, async_add_entities)

    # Paired beds expose per-side buttons (presets, stop, connect) built against
    # each child, plus combined controls on the parent device: a resilient "Stop"
    # that fans STOP to both sides, and "both" movement/preset buttons for actions
    # both sides support (since paired setup omits a combined cover, these buttons
    # are how the whole bed is driven from the parent device/card).
    if isinstance(coordinator, PairedBedCoordinator):
        children = list(coordinator.children.values())
        _async_migrate_massage_intensity_button_unique_ids(hass, coordinator, key_suffix="_both")
        # Refresh each Adjustable bed side without waiting for its peer's table.
        static_runtimes: list[EntityRuntime] = []
        combined_runtimes: list[EntityRuntime] = []
        for runtime in entity_runtimes(coordinator):
            octo = octo_controller(runtime.capability_controller) is not None
            if not octo:
                combined_runtimes.append(runtime)
            if octo or (
                runtime.bed_type in _ADJUSTABLE_APP_BED_TYPES and _has_dynamic_buttons(runtime)
            ):
                async_setup_dynamic_entities(
                    entry,
                    runtime,
                    async_add_entities,
                    lambda runtime=runtime: _button_entities_for(hass, runtime),
                )
            else:
                static_runtimes.append(runtime)

        def build_paired_buttons() -> list[ButtonEntity]:
            entities: list[ButtonEntity] = []
            for runtime in static_runtimes:
                with controller_side_scope(runtime):
                    entities.extend(_button_entities_for(hass, runtime))
            # A pair whose every side lacks a global STOP frame gets no combined Stop.
            if not all(
                remacro_side_lacks_global_stop(child)
                or (
                    (controller := child.capability_controller) is not None
                    and controller.supports_stop_all is False
                )
                for child in children
            ):
                entities.append(PairedBedStopButton(coordinator))
            # Combined buttons read both children's live capabilities, so pass the
            # raw children (the button itself dispatches via the parent, side=both).
            combined = list(_combined_button_entities_for(coordinator, children))
            entities.extend(combined)
            if any(entity.extra_state_attributes.get("hold_release_button_key") == "release_held_control"
                   for entity in combined
                   if isinstance(entity, (PairedBedCombinedButton, PairedBedCombinedMotorButton))):
                entities.append(PairedBedGestureReleaseButton(coordinator))
            return entities

        if any(_has_dynamic_buttons(runtime) for runtime in combined_runtimes):
            async_setup_dynamic_entities(
                entry,
                combined_runtimes[0],
                async_add_entities,
                build_paired_buttons,
                additional_coordinators=combined_runtimes[1:],
            )
        else:
            entities = build_paired_buttons()
            async_add_entities(entities)
            _async_follow_motion_bed_module_actions(
                hass, entry, coordinator, async_add_entities, entities
            )
        return

    initial: list[ButtonEntity] = []
    for runtime in entity_runtimes(coordinator):
        if _has_dynamic_buttons(runtime):
            async_setup_dynamic_entities(
                entry,
                runtime,
                async_add_entities,
                lambda runtime=runtime: _button_entities_for(hass, runtime),
            )
        else:
            initial.extend(_button_entities_for(hass, runtime))
    async_add_entities(initial)
    _async_follow_motion_bed_module_actions(hass, entry, coordinator, async_add_entities, initial)


def _has_dynamic_buttons(runtime: EntityRuntime) -> bool:
    controller = runtime.capability_controller
    if controller is not None:
        return controller.has_dynamic_buttons
    return runtime.bed_type in (BED_TYPE_ADJUSTABLE_BED, BED_TYPE_MOTOSLEEP, BED_TYPE_WSILVER_PRODUCTS) or (
        runtime.bed_type == "linak"
        and entry_profile_id(runtime.entry.data) in {"linak:tempur_relax", "linak:bed_control_6_2"}
    )


def _async_follow_motion_bed_module_actions(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: AdjustableBedCoordinator | PairedBedCoordinator,
    async_add_entities: AddEntitiesCallback,
    initial: list[ButtonEntity],
) -> None:
    # A Motion Bed hub discovers each module after subscribing to status replies.
    # Keep entity identities stable while adding newly reported module controls.
    created = {entity.unique_id for entity in initial}
    actions = {
        entity.unique_id: entity for entity in initial if isinstance(entity, ControllerActionButton)
    }

    def add_motion_bed_module_actions(updates: ControllerState) -> None:
        additions: list[ButtonEntity] = []
        for runtime in entity_runtimes(coordinator):
            controller = runtime.capability_controller
            if controller is None or controller_as(controller, MotionBedModuleActions) is None:
                continue
            for spec in controller.controller_button_specs:
                identity = runtime.entity_unique_id(spec.key)
                if identity not in created:
                    created.add(identity)
                    entity = ControllerActionButton(runtime, spec)
                    actions[identity] = entity
                    additions.append(entity)
        for entity in actions.values():
            if getattr(entity, "hass", None) is not None and entity.entity_id:
                entity.async_write_ha_state()
        if additions:
            async_add_entities(additions)

    for runtime in entity_runtimes(coordinator):
        if runtime.bed_type == BED_TYPE_MOTION_BED:
            entry.async_on_unload(
                runtime.register_controller_state_callback(add_motion_bed_module_actions)
            )


def _button_entities_for(hass: HomeAssistant, coordinator: EntityRuntime) -> list[ButtonEntity]:
    """Build button entities for a single (child or standalone) coordinator."""
    # capability_controller: an offline paired side still gets its buttons built
    # from a client-free controller minted from config (see coordinator).
    controller = coordinator.capability_controller
    octo = octo_controller(controller)
    has_massage = _massage_entities_enabled(coordinator, controller)
    remotes = _key_names((coordinator,))

    if octo is not None and not octo.controller_entity_discovery_complete:
        return [
            AdjustableBedButton(coordinator, description)
            for description in BUTTON_DESCRIPTIONS
            if description.is_coordinator_action
        ]

    if controller is not None:
        _async_migrate_massage_intensity_button_unique_ids(hass, coordinator)

    entities: list[ButtonEntity] = []
    for description in BUTTON_DESCRIPTIONS:
        if octo is not None and description.memory_slot is not None:
            # OCTO exposes memory slots dynamically, including slots beyond the
            # legacy fixed 1-8 button descriptions.
            continue
        if not _should_add_button(description, controller, has_massage):
            continue
        description = _enabled_as_offered(description, (coordinator,))
        entities.append(AdjustableBedButton(coordinator, _shown_description(description, remotes)))

    if controller is not None:
        specs = tuple(
            spec
            for spec in controller.controller_button_specs
            if isinstance(spec, ProductButtonSpec) and not spec.combined_only
        )
        entities.extend(AdjustableBedProductButton(coordinator, spec) for spec in specs)
        entities.extend(
            ControllerActionButton(coordinator, _shown_spec([(spec, remotes[0])]))
            for spec in controller.controller_button_specs
            if not isinstance(spec, ProductButtonSpec) and not spec.combined_only
        )

    return entities


def _combined_button_entities_for(
    coordinator: PairedBedCoordinator,
    children: Sequence[EntityRuntime],
) -> list[ButtonEntity]:
    """Build the parent device's combined 'both sides' movement/preset buttons.

    Only actions supported by BOTH children are exposed (connect/disconnect/stop
    are coordinator actions handled separately by the combined Stop button).
    """
    if not children:
        return []
    if not command_targets_allowed(coordinator.children.values()):
        return []
    # Build the combined surface from each side's capability controller (live when
    # connected, else a client-free controller minted from config). For client-free
    # beds (e.g. Linak) an OFFLINE side still participates via its offline
    # controller, so the combined controls register up-front and survive reconnect.
    # A combined action is safe only when EVERY side has a capability source. An
    # unreadable side is unknown, not absent: intersecting only the readable side
    # could expose a "both" action the other side cannot honour. Pair-level STOP
    # remains available through the dedicated resilient stop button above.
    if any(child.capability_controller is None for child in children):
        return []
    eligible = children
    remotes = _key_names(eligible)
    entities: list[ButtonEntity] = []
    for description in BUTTON_DESCRIPTIONS:
        if description.is_coordinator_action or description.press_fn is None:
            continue
        if description.key == "stop":
            # The combined stop is the dedicated PairedBedStopButton (same
            # {pair_id}_stop_both unique_id); don't also build a generic one.
            continue
        added = [_child_should_add_button(description, child) for child in eligible]
        if description.is_program_button and any(added) and not all(added):
            if (confirmed := _mixed_confirmed_save(coordinator, description, eligible, added)) is not None:
                entities.append(confirmed)
                continue
        # A side without the button joins when it sends the same command through
        # its own control, as long as another side has the button.
        if not all(added) and not (
            any(added)
            and all(
                own or _child_combines(description, child)
                for own, child in zip(added, eligible, strict=True)
            )
        ):
            continue
        description = _enabled_as_offered(description, eligible)
        entities.append(PairedBedCombinedButton(coordinator, _shown_description(description, remotes)))

    # Cover-based pairs (e.g. Linak) move via covers, not discrete up/down
    # buttons, and paired setup creates no combined cover — so add per-motor
    # "both sides" up/down motion buttons from the cover descriptors.
    entities.extend(_combined_motor_buttons_for(coordinator, eligible))
    # A shared description (e.g. an OCTO memory recall) keeps its key.
    taken = {entity.unique_id for entity in entities}
    entities.extend(
        entity
        for entity in _combined_controller_buttons_for(coordinator, eligible)
        if entity.unique_id not in taken
    )
    return entities


def _combined_spec(
    controller: BedController, common: ControllerButtonSpec
) -> ControllerButtonSpec | None:
    """Match actions that each controller lets a pair combine."""
    return next(
        (
            candidate
            for candidate in controller.controller_button_specs
            if candidate.combine_sides
            and not (candidate.diagnostic or candidate.release_only)
            and (candidate.combine_confirmed or not candidate.requires_confirmation)
            and candidate.key == common.key
            and (
                candidate.name == common.name
                or controller.command_capabilities_require_live(f"button:{common.key}") is not True
            )
            and candidate.card == common.card
            and candidate.translation_key == common.translation_key
            and candidate.translation_placeholders == common.translation_placeholders
            and candidate.confirmation_key == common.confirmation_key
            and candidate.hold == common.hold
            and candidate.inspection == common.inspection
            and candidate.save_preset_slot == common.save_preset_slot
        ),
        None,
    )


def _child_combined_spec(
    child: EntityRuntime, common: ControllerButtonSpec, *, check_available: bool = True,
) -> ControllerButtonSpec | None:
    controller = child.capability_controller
    if controller is None:
        return None
    with controller_side_scope(child):
        if check_available and not controller.controller_button_available(common.key):
            return None
        return _combined_spec(controller, common)


def _mixed_confirmed_save(
    coordinator: PairedBedCoordinator,
    description: AdjustableBedButtonEntityDescription,
    children: Sequence[EntityRuntime],
    standard: Sequence[bool],
) -> PairedBedCombinedButton | None:
    """Keep the Both button when one side replaces its standard save with confirmation."""
    slot = description.memory_slot
    if slot is None:
        return None
    replacements = []
    for child, is_standard in zip(children, standard, strict=True):
        if is_standard:
            continue
        with controller_side_scope(child):
            controller = child.capability_controller
            if controller is None or description.key not in controller.replaced_standard_button_keys:
                return None
            spec = next((
                spec for spec in controller.controller_button_specs
                if spec.key == description.key and spec.combine_sides
                and spec.enforce_confirmation and spec.combine_confirmed
            ), None)
        if spec is None:
            return None
        replacements.append(spec)
    common = replacements[0]
    shown = _shown_spec((common, names) for names in _key_names(children))
    return PairedBedCombinedButton(
        coordinator,
        replace(
            description, card=shown.card,
            press_fn=lambda controller: controller.program_memory_confirmed(slot),
        ),
        spec=common,
        shown=shown,
    )


def _combined_controller_buttons_for(
    coordinator: PairedBedCoordinator, children: Sequence[EntityRuntime]
) -> Iterable[ButtonEntity]:
    controller = children[0].capability_controller
    if controller is None:
        return
    with controller_side_scope(children[0]):
        specs = controller.controller_button_specs
    single_address = isinstance(coordinator, SingleAddressPairedCoordinator)
    native_both = single_address and len({
        id(child) for _, child in coordinator.targets_for(SIDE_BOTH)
    }) == 1
    remotes = _key_names(children)
    for spec in specs:
        if not spec.combine_sides:
            continue
        if single_address and not (
            native_both and spec.enforce_confirmation and spec.combine_confirmed
            and spec.key in controller.replaced_standard_button_keys
        ):
            # Keep existing combined IDs when a standard button becomes a
            # confirmed spec. A one-link pair must send the save only once.
            continue
        matches = [
            match for child in children
            if (match := _child_combined_spec(
                child, spec, check_available=spec.prepare_combined_fn is None,
            ))
        ]
        if len(matches) != len(children):
            continue

        # Either side can require confirmation for the same catalog button.
        # Keep the shared action independent of which receiver is on the left.
        if not spec.enforce_confirmation and any(match.enforce_confirmation for match in matches):
            spec = replace(spec, requires_confirmation=True, enforce_confirmation=True)

        async def press(ctrl: BedController, common: ControllerButtonSpec = spec) -> None:
            current = _combined_spec(ctrl, common)
            if current is None or not ctrl.controller_button_available(common.key):
                raise invalid("not_supported_by_bed", feature=common.name)
            await (current.confirmed_press_fn or current.press_fn)(ctrl)

        shown = _shown_spec(zip(matches, remotes, strict=True))
        yield PairedBedCombinedButton(
            coordinator,
            AdjustableBedButtonEntityDescription(
                key=spec.key,
                translation_key=shown.translation_key,
                icon=shown.icon,
                press_fn=press,
                cancel_movement=spec.cancel_movement,
                card=shown.card,
            ),
            spec=spec,
            shown=shown,
        )


def _child_should_add_button(
    description: AdjustableBedButtonEntityDescription, child: EntityRuntime
) -> bool:
    with controller_side_scope(child):
        controller = child.capability_controller
        return _should_add_button(
            description, controller, _massage_entities_enabled(child, controller)
        )


def _child_combines(
    description: AdjustableBedButtonEntityDescription, child: EntityRuntime
) -> bool:
    """Return whether a side presses this standard button only as part of the pair's."""
    with controller_side_scope(child):
        controller = child.capability_controller
        return (
            controller is not None
            and description.key in controller.combined_standard_button_keys
        )


def _massage_entities_enabled(
    coordinator: EntityRuntime,
    controller: BedController | None,
) -> bool:
    """Return the effective configured or protocol-declared massage capability."""
    if coordinator.bed_type == BED_TYPE_TIMOTION_AHF:
        return False
    return coordinator.has_massage or bool(controller and controller.auto_enable_massage)


def _combined_motor_buttons_for(
    coordinator: PairedBedCoordinator,
    eligible: Sequence[EntityRuntime],
) -> list[ButtonEntity]:
    """Per-motor 'both sides' up/down buttons for a cover-based paired bed — only
    the motors EVERY eligible side exposes (read from each side's capability
    controller, so an offline client-free side still counts).

    Built from each side's own ``MotorControlSpec`` (not generic
    ``COVER_DESCRIPTIONS``) so a 3/4-motor Octo — whose ``head``/``feet`` map to the
    extra ``_move_motor3/4`` functions — drives the RIGHT motor on both sides. All
    eligible sides share the same controls. Held metadata is intersected for
    each direction so a combined card hold never assumes cross-side support.
    """
    specs_by_key: dict[str, MotorControlSpec] = {}
    common: set[str] | None = None
    for child in eligible:
        controller = child.capability_controller
        with controller_side_scope(child):
            cover_based = (
                controller is not None
                and controller.supports_motor_control
                and not controller.has_discrete_motor_control
            )
            side_specs = (
                {spec.key: spec for spec in controller.shown_motor_control_specs}
                if controller is not None and cover_based
                else {}
            )
        if not cover_based:
            # Not a cover-based bed (discrete motors get combined buttons above),
            # or no capability source for this side.
            return []
        for key, spec in side_specs.items():
            first = specs_by_key.setdefault(key, spec)
            # Sides of different models can name the same motor key differently.
            if spec.translation_key != first.translation_key:
                first = replace(first, translation_key=key)
            if spec.opens_only and not first.opens_only:
                first = replace(first, opens_only=True)
            if not spec.entity_registry_enabled_default:
                first = replace(first, entity_registry_enabled_default=False)
            specs_by_key[key] = first
        keys = set(side_specs)
        common = keys if common is None else (common & keys)

    entities: list[ButtonEntity] = []
    for key in sorted(common or set()):
        spec = specs_by_key.get(key)
        if spec is None:
            continue
        for direction in ("up", "down"):
            entities.append(
                PairedBedCombinedMotorButton(
                    coordinator,
                    spec,
                    direction,
                )
            )
    return entities


def _async_migrate_massage_intensity_button_unique_ids(
    hass: HomeAssistant,
    coordinator: EntityRuntime | PairedBedCoordinator,
    *,
    key_suffix: str = "",
) -> None:
    """Restore established intensity IDs while preserving 3.6 entity IDs."""
    registry = er.async_get(hass)
    for old_key, new_key in _MASSAGE_INTENSITY_BUTTON_KEY_MIGRATIONS:
        old_unique_id = coordinator.entity_unique_id(f"{old_key}{key_suffix}")
        old_entity_id = registry.async_get_entity_id(
            "button",
            DOMAIN,
            old_unique_id,
        )
        if old_entity_id is None:
            continue

        new_unique_id = coordinator.entity_unique_id(f"{new_key}{key_suffix}")
        if registry.async_get_entity_id("button", DOMAIN, new_unique_id) is not None:
            registry.async_remove(old_entity_id)
            continue

        registry.async_update_entity(old_entity_id, new_unique_id=new_unique_id)


def _should_add_button(
    description: AdjustableBedButtonEntityDescription,
    controller: BedController | None,
    has_massage: bool,
) -> bool:
    """Return whether the button should be exposed for the current controller."""
    if controller is not None and description.key in controller.replaced_standard_button_keys:
        return False
    if description.requires_massage and not has_massage:
        return False

    if (
        description.key in {"connect", "disconnect"}
        and controller is not None
        and controller.uses_ble_connection is False
    ):
        return False

    # Hide the manual Disconnect for beds that can't recover from it — e.g. LP
    # Comfort Connect only accepts a connection while in pairing mode. Beds that
    # stay connected but CAN reconnect on demand (e.g. Sleep Number MCR) keep it.
    if (
        description.key == "disconnect"
        and controller is not None
        and controller.manual_disconnect_strands_connection
    ):
        return False

    if description.key == "toggle_light" and controller is not None:
        if (
            (
                controller.supports_discrete_light_control
                or controller.supports_light_color_control
            )
            and controller.exposes_light_toggle_beside_light is not True
        ) or (
            controller.supports_light_state_feedback
            and controller.exposes_light_toggle_with_feedback is not True
        ):
            return False

    if description.is_supported is not None:
        if controller is None or not description.is_supported(controller):
            return False

    if description.memory_slot is not None and controller is not None:
        if description.memory_slot > controller.memory_slot_count:
            return False
        if (
            not description.is_program_button
            and (
                description.memory_slot in controller.memory_slots_recalled_by_presets
                or not controller.is_memory_slot_recallable(description.memory_slot)
            )
        ):
            return False

    if description.is_program_button and controller is not None:
        # Per-slot, not controller-wide: a bed can report some slots as locked
        # (Octo CAP_MEMINFO), and offering Save on those is a button the
        # hardware refuses.
        slot = description.memory_slot
        if slot is not None:
            if slot in controller.memory_slots_programmed_by_presets:
                return False
            if not controller.is_memory_slot_programmable(slot):
                return False
        elif not controller.supports_memory_programming:
            return False

    return True


# Buttons whose name depends on the bed: the controller property that says so, and the name.
_RENAMED_BUTTONS: Final = {
    "massage_mode_step": ("massage_mode_step_is_timer", "massage_timer_step"),
    "preset_lounge": ("lounge_is_named_reading", "preset_reading"),
}


def _button_translation_key(
    description: AdjustableBedButtonEntityDescription,
    runtimes: Iterable[EntityRuntime],
) -> str:
    """Return the action label shared by every participating runtime."""
    own = description.translation_key or description.key
    if description.key not in _RENAMED_BUTTONS:
        return own
    capability, renamed = _RENAMED_BUTTONS[description.key]

    def applies(runtime: EntityRuntime) -> bool:
        with controller_side_scope(runtime):
            controller = runtime.capability_controller
            return controller is not None and getattr(controller, capability) is True

    resolved_runtimes = tuple(runtimes)
    return renamed if resolved_runtimes and all(map(applies, resolved_runtimes)) else own


def _own_button_name(
    coordinator: EntityRuntime,
    description: AdjustableBedButtonEntityDescription,
) -> str | None:
    """Return the bed's own name for a memory or preset button, if there is one."""
    controller = coordinator.controller or coordinator.capability_controller
    return _controller_button_name(controller, description)


def _controller_button_name(
    controller: BedController | None, description: AdjustableBedButtonEntityDescription,
) -> str | None:
    slot = description.memory_slot
    if controller is not None and description.key in (names := controller.preset_button_names):
        return names[description.key]
    # A button that shows its key's own name has a card placement of its own.
    if slot is None or controller is None or description.card is not None:
        return None

    slots = controller.memory_slot_names
    if slot > len(slots):
        return None

    name = slots[slot - 1]
    # The app permits explicit blank names; preserve other profiles' prior fallback.
    if name is None or (not name and not controller.memory_slot_names_allow_blank):
        return None
    return f"Save {name}" if description.is_program_button else name


def _same_button_target(
    description: AdjustableBedButtonEntityDescription, original: object, current: str | None,
) -> bool:
    """An explicit Memory N and the translated default refer to the same slot."""
    if original == current:
        return True
    if description.memory_slot is None:
        return False
    slot = f"Memory {description.memory_slot}"
    default = f"Save {slot}" if description.is_program_button else slot
    return original in (None, default) and current in (None, default)


class AdjustableBedProductButton(AdjustableBedEntity, ButtonEntity):
    """An extra action from the exact selected product's command catalog."""

    def __init__(self, coordinator: EntityRuntime, spec: ProductButtonSpec) -> None:
        super().__init__(coordinator, spec.card)
        self._spec = spec
        self._attr_unique_id = coordinator.entity_unique_id(f"product_action_{spec.key}")
        self._attr_translation_key = "product_action"
        self._attr_translation_placeholders = {"action": display_label(spec.name)}
        self._attr_icon = spec.icon
        self._attr_entity_registry_enabled_default = spec.entity_registry_enabled_default

    async def async_press(self) -> None:
        """Use the current connection's controller and ordinary command locking."""
        press_fn = self._spec.press_fn
        held = self._spec.hold is not None
        if _moves_untimed(self._spec.key, held=held):
            press_fn = invalidate_on_command(self.hass, press_fn, held=held)
        await self._coordinator.async_execute_controller_command(press_fn, cancel_running=True)


class AdjustableBedButton(AdjustableBedEntity, ButtonEntity):
    """Button entity for Adjustable Bed."""

    entity_description: AdjustableBedButtonEntityDescription

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        controller = self._coordinator.capability_controller
        policy = controller.capability_snapshot_policy if controller is not None else None
        if (
            policy is not None
            and policy.reconcile_on_persistent_link
            and self.entity_description.key.startswith("preset_")
        ):
            # Presets can keep their identity when the live route changes
            # whether they advertise a held gesture.
            self.async_on_remove(
                self._coordinator.register_capability_entity_callback(self.async_write_ha_state)
            )
        if (
            octo_controller(controller) is not None
            or self._coordinator.bed_type == BED_TYPE_AVOCADO_2
            or self.entity_description.available_fn is not None
        ):
            self.async_on_remove(
                self._coordinator.register_controller_state_callback(
                    lambda _state: self.async_write_ha_state()
                )
            )
        if (
            self._coordinator.bed_type == BED_TYPE_LIMOSS_REMOTE
            and self.entity_description.memory_slot is not None
        ):

            def names_changed(state: ControllerState) -> None:
                if LIMOSS_REMOTE_MEMORY_NAMES in state:
                    self.async_write_ha_state()

            self.async_on_remove(
                self._coordinator.register_controller_state_callback(names_changed)
            )

    @property
    def available(self) -> bool:
        """Keep STOP and connection actions usable while the normal menu is locked."""
        if self.entity_description.key in {"stop", "connect", "disconnect"}:
            return super().available
        controller = self._coordinator.capability_controller
        if controller is None:
            return super().available
        available_fn = self.entity_description.available_fn
        return (
            super().available
            and controller.normal_controls_available
            and (available_fn is None or available_fn(controller))
        )

    @property
    def name(self):
        """Keep editable local memory names current without rebuilding the entity."""
        slot_name = _own_button_name(self._coordinator, self.entity_description)
        return slot_name if slot_name is not None else super().name

    def __init__(
        self,
        coordinator: EntityRuntime,
        description: AdjustableBedButtonEntityDescription,
    ) -> None:
        """Initialize the button."""
        super().__init__(coordinator, _button_card(description))
        self.entity_description = description
        self._attr_unique_id = coordinator.entity_unique_id(description.key)
        translation_key = _button_translation_key(
            description,
            (coordinator,),
        )
        self._attr_translation_key = translation_key
        if description.placeholders is not None:
            self._attr_translation_placeholders = dict(description.placeholders)

        # Beds that name their memory slots (Octo CAP_MEMINFO reports e.g.
        # Zero-G or Anti-Snore) are far more useful with that name than with
        # "Memory 3". Setting _attr_name overrides the translated name; the
        # translation still applies whenever the bed reports nothing.
        slot_name = _own_button_name(coordinator, description)
        self.capability_layout = slot_name
        controller = coordinator.controller or coordinator.capability_controller
        # Editable labels must fall back to the translation after being forgotten.
        if slot_name is not None and getattr(controller, "supports_memory_naming", False) is not True:
            self._attr_name = slot_name

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attributes = dict(getattr(self, "_attr_extra_state_attributes", None) or {})
        controller = self._coordinator.capability_controller
        if (
            self.entity_description.key == "toggle_light"
            and controller is not None
            and controller.exposes_light_toggle_with_feedback is True
        ):
            attributes["light_toggle_fallback"] = True
        hold = (
            controller.standard_button_hold_spec(self.entity_description.key)
            if controller
            else None
        )
        if hold is not None:
            attributes.update(
                held_control=hold.control,
                hold_start_delay_ms=hold.start_delay_ms,
                hold_release_delay_ms=hold.release_delay_ms,
            )
            attributes.update(hold_lease_attributes([controller], control=hold.control))
            if hold.tap_before_hold:
                attributes["tap_before_hold"] = True
            if hold.release_button_key is not None:
                attributes["hold_release_button_key"] = hold.release_button_key
        return attributes

    async def async_press(self) -> None:
        """Handle button press."""
        _LOGGER.info(
            "Button pressed: %s (device: %s)",
            self.entity_description.key,
            self._coordinator.name,
        )

        # Handle coordinator-level actions (connect/disconnect/stop)
        if self.entity_description.is_coordinator_action:
            if self.entity_description.key == "disconnect":
                await self._coordinator.async_disconnect(serialize_with_commands=True)
                _LOGGER.info("Disconnected from bed - physical remote should now work")
            elif self.entity_description.key == "connect":
                if not await self._coordinator.async_ensure_connected():
                    raise BedNotConnectedError
                _LOGGER.info("Connected to bed")
            return

        # Stop button gets special handling - cancels current command immediately
        if self.entity_description.key == "stop":
            await self._coordinator.async_stop_command()
            return

        controller = self._coordinator.capability_controller
        if controller is not None and not controller.normal_controls_available:
            controller.validate_button_press(self.entity_description.key)
        _LOGGER.debug("Executing button action: %s", self.entity_description.key)
        if self.entity_description.press_fn is None:
            _LOGGER.warning("No press function defined for button: %s", self.entity_description.key)
            return
        press_fn = _check_solace_button(self.entity_description, self.entity_description.press_fn)
        if self._coordinator.bed_type == BED_TYPE_WSILVER_PRODUCTS:
            description = self.entity_description

            def check_page(live: BedController) -> None:
                if (
                    not _should_add_button(description, live, True)
                    or not _same_button_target(
                        description, self.capability_layout, _controller_button_name(live, description)
                    )
                ):
                    raise invalid("option_unavailable")

            press_fn = _guard_button(press_fn, check_page)
        if _moves_untimed(self.entity_description.key):
            press_fn = invalidate_on_command(self.hass, press_fn)
        await self._coordinator.async_execute_controller_command(
            press_fn,
            cancel_running=self.entity_description.cancel_movement,
            resource=_button_resource(self.entity_description.key),
        )
        _LOGGER.debug("Button action completed: %s", self.entity_description.key)


def _is_motionflex_memory_button(translation_key: str | None) -> bool:
    return (translation_key or "").startswith(("solace_program_", "solace_save_"))


def _requires_memory_preparation(spec: ControllerButtonSpec | None) -> bool:
    return spec is not None and spec.requires_confirmation and (
        spec.prepare_combined_fn is not None or _is_motionflex_memory_button(spec.translation_key)
    )


def _needs_confirmed_stop_check(spec: ControllerButtonSpec | None) -> bool:
    return _requires_memory_preparation(spec) or (
        spec is not None and spec.requires_confirmation
        and (spec.save_preset_slot is not None or spec.card.role is CardRole.SAVE or spec.confirm_selected_target)
    )


def _confirmed_button_targets(
    call: ServiceCall, registered: Mapping[str, Entity],
) -> tuple[set[str], set[str]]:
    target = TargetSelection(call.data)
    if call.data.get("entity_id") == ENTITY_MATCH_ALL:
        return set(), registered.keys() - async_extract_excluded_entity_ids(call.hass, target)
    resolved = async_extract_referenced_entity_ids(call.hass, target)
    return resolved.referenced, resolved.referenced | resolved.indirectly_referenced


async def _dispatch_press_confirmed(call: ServiceCall) -> None:
    """Keep the memory selection resolved by HA before it filters for availability."""
    hass = call.hass
    entities = next(
        (platform.domain_platform_entities for platform in async_get_platforms(hass, DOMAIN)
         if platform.domain == Platform.BUTTON),
        {},
    )
    _, requested = _confirmed_button_targets(call, entities)
    # HA can wait for permissions and later schedule each eligible entity separately.
    selections: dict[Entity, _Selection] = {}
    for entity_id in requested:
        entity = entities.get(entity_id)
        if isinstance(entity, ControllerActionButton | PairedBedCombinedButton):
            try:
                selection = entity.capture_confirmed_stop()
            except BedNotConnectedError:
                continue  # Eligibility and stale targets are checked after authorization.
            if selection is not None:
                selections[entity] = selection

    async def dispatch(eligible: list[Entity], _confirmed_call: ServiceCall) -> None:
        await _press_confirmed_buttons(eligible, call, selections, registered=entities)

    await batched_entity_service_call(hass, entities, dispatch, call)


async def _press_confirmed_buttons(
    entities: list[Entity], call: ServiceCall,
    selections: Mapping[Entity, _Selection], *, registered: Mapping[str, Entity],
) -> None:
    memory_buttons = [
        entity for entity in entities
        if isinstance(entity, ControllerActionButton | PairedBedCombinedButton)
        and _needs_confirmed_stop_check(entity._spec)
    ]
    eligible = {entity.entity_id for entity in entities}
    # Labels and exclusions can change while HA checks permissions. Use one
    # current selection for both checks, keeping the earlier STOP observations.
    explicit, requested = _confirmed_button_targets(call, registered)
    missing = requested - eligible
    registry = er.async_get(call.hass)
    missing_entries = {
        entity_id: entry for entity_id in missing
        if (entry := registry.async_get(entity_id)) is not None
        and entry.platform == DOMAIN and entry.domain == Platform.BUTTON
    }
    missing_memory = {
        entity_id for entity_id, entry in missing_entries.items()
        if _is_motionflex_memory_button(entry.translation_key)
    }
    explicit_save = any(
        (spec := button._spec) is not None and (spec.translation_key or "").startswith("solace_save_")
        for button in memory_buttons
    )
    # Disabled buttons can still be selected by label without a loaded entity.
    missing_buttons = (missing & registered.keys()) | missing_entries.keys() if memory_buttons else set()
    missing = missing_memory | missing_buttons
    if missing and call.data.get("entity_id") == ENTITY_MATCH_ALL and (user_id := call.context.user_id):
        # HA's wildcard dispatch only targets entities this user can control.
        if (user := await call.hass.auth.async_get_user(user_id)) is not None:
            authorized = set(filter_entity_ids_by_permission(user, missing, POLICY_CONTROL))
            missing_memory &= authorized
            missing_buttons &= authorized
    if missing_memory or (memory_buttons and explicit - eligible):
        raise invalid("confirmed_live_button_unavailable")
    if explicit_save and (len(eligible) != 1 or missing_buttons):
        raise invalid("confirmed_live_button_targets")
    if missing_buttons:
        # An area or device can include ordinary controls as well as a disabled Save.
        if len(memory_buttons) != len(entities):
            raise invalid("confirmed_live_button_targets")
        raise invalid("confirmed_live_button_unavailable")
    # A combined button can own both sides. Do not let another button in
    # the same call overwrite either slot or replace an in-progress hold.
    receivers: set[int] = set()
    for button in memory_buttons:
        if button not in selections:
            raise BedNotConnectedError
        selection = selections[button]
        selection.require_running()
        selected = {child.operation_identity for group in selection.children for child in group}
        if not receivers.isdisjoint(selected):
            raise invalid("confirmed_live_button_targets")
        receivers.update(selected)
    if len(entities) > 1 and any(_requires_memory_preparation(button._spec) for button in memory_buttons):
        from .services import async_press_prepared_buttons

        children = [entity for entity in entities if isinstance(entity, ControllerActionButton)]
        if len(children) != len(entities):
            raise invalid("confirmed_live_button_targets")
        actions = [entity.prepared_confirmation_target() for entity in children]
        for entity in children:
            entity.async_set_context(call.context)
        await async_press_prepared_buttons(actions, [selections[entity] for entity in children])
        return

    from .services import _command_targets, async_confirmed_save_batch

    # Reject a mixed selection before any valid overwrite can start.
    buttons: list[ControllerActionButton | PairedBedCombinedButton] = []
    for entity in entities:
        if not isinstance(entity, ControllerActionButton | PairedBedCombinedButton):
            raise invalid("button_confirmation_required")
        spec = entity._current_spec() if isinstance(entity, ControllerActionButton) else entity._spec
        if spec is None or not spec.requires_confirmation:
            raise invalid("button_confirmation_required")
        if receivers and entity not in selections:
            children = (
                _command_targets(*entity._confirmation_target())
                if isinstance(entity, ControllerActionButton)
                else entity._coordinator.children.values()
            )
            if any(child.operation_identity in receivers for child in children):
                raise invalid("confirmed_live_button_targets")
        buttons.append(entity)

    async def press(entity: ControllerActionButton | PairedBedCombinedButton) -> None:
        selection = selections.get(entity)
        if selection is not None and check_batch is not None:
            selection = replace(selection, check_batch=check_batch)
        entity.async_set_context(call.context)
        await entity.async_request_call(
            entity.async_press_confirmed(call.data["confirmed"], selection=selection)
        )

    async with async_confirmed_save_batch([selections[button] for button in memory_buttons]) as check_batch:
        for result in await asyncio.gather(*(press(entity) for entity in buttons), return_exceptions=True):
            if isinstance(result, BaseException):
                raise result


def _guard_save(
    press: Callable[[BedController], Coroutine[Any, Any, None]], selection: _Selection,
) -> Callable[[BedController], Coroutine[Any, Any, None]]:
    """Give each writer its own final check, even when both sides share one button."""
    return _guard_button(press, lambda _controller: selection.require_running())


def _guard_button(
    press: Callable[[BedController], Coroutine[Any, Any, None]], validate: Callable[[BedController], None],
) -> Callable[[BedController], Coroutine[Any, Any, None]]:
    """Validate against the writing connection, including after reconnect."""
    async def guarded(controller: BedController) -> None:
        validate(controller)
        with check_first_frame(lambda: validate(controller)):
            await press(controller)

    return guarded


def _describe_controller_action(
    entity: ControllerActionButton | PairedBedCombinedButton, spec: ControllerButtonSpec,
) -> None:
    """Name and file a controller's action alike on a side and on a pair's parent."""
    entity.capability_layout = (spec.name, spec.translation_key, spec.translation_placeholders)
    if spec.diagnostic:
        entity._attr_entity_category = EntityCategory.DIAGNOSTIC
    elif spec.config or spec.card.role is CardRole.SAVE:
        # Like the shared memory saves: it changes the bed's settings.
        entity._attr_entity_category = EntityCategory.CONFIG
    if spec.diagnostic or not spec.entity_registry_enabled_default:
        entity._attr_entity_registry_enabled_default = False
    # Home Assistant prefers any _attr_name, even None, over the translation,
    # so only set it when the name is not translated.
    if spec.translation_key is None or (
        spec.translation_key == spec.key and spec.key.startswith(("preset_memory_", "program_memory_"))
    ):
        # A memory carries the name its user gave it; others an artifact label.
        entity._attr_name = (
            spec.name if spec.translation_key is not None else display_label(spec.name)
        )
    entity._attr_translation_key = spec.translation_key or "remote_action"
    if spec.translation_key is not None and spec.translation_placeholders is not None:
        entity._attr_translation_placeholders = _placeholders(spec.translation_placeholders)


def _log_detached_inspection(task: asyncio.Task[None]) -> None:
    """Retrieve late failures without logging private protocol data."""
    if not task.cancelled() and (error := task.exception()) is not None:
        _LOGGER.warning("Background inspection failed (%s)", type(error).__name__)


class ControllerActionButton(AdjustableBedEntity, ButtonEntity):
    """Expose a controller's named action through the serialized command path."""

    def __init__(self, coordinator: EntityRuntime, spec: ControllerButtonSpec) -> None:
        super().__init__(coordinator, spec.card)
        self._spec = spec
        self._attr_unique_id = coordinator.entity_unique_id(spec.key)
        self._attr_icon = spec.icon
        _describe_controller_action(self, spec)
        if spec.release_only:
            # The card presses it to end a held gesture, so it stays enabled
            # but is not a control a person picks from a dashboard.
            self._attr_entity_registry_visible_default = False

    async def async_added_to_hass(self) -> None:
        """Refresh availability when the controller publishes new state."""
        await super().async_added_to_hass()

        self.async_on_remove(
            self._coordinator.register_controller_state_callback(
                self._handle_controller_state_update
            )
        )
        if self._spec.requires_live_connection or self._spec.key.startswith("timotion_ahf_"):
            self.async_on_remove(
                self._coordinator.register_connection_state_callback(
                    self._handle_connection_state_update
                )
            )

    @callback
    def _handle_controller_state_update(self, _state: ControllerState) -> None:
        """Re-evaluate controller-declared action availability."""
        self.async_write_ha_state()

    @callback
    def _handle_connection_state_update(self, _connected: bool) -> None:
        """Refresh negotiated availability when the link opens or closes."""
        self.async_write_ha_state()

    @property
    def available(self) -> bool:
        controller = self._coordinator.capability_controller
        if self._spec.requires_live_connection and (controller is None or not self._coordinator.is_connected):
            return False
        if controller is None:
            return super().available
        # Home Assistant also reads availability outside state writes.
        with self._side_scope():
            return super().available and controller.controller_button_available(self._spec.key)

    def capture_confirmed_stop(self) -> _Selection | None:
        """Stamp the destination before HA schedules the confirmed button."""
        if not _needs_confirmed_stop_check(self._spec):
            return None
        from .services import _Selection

        return _Selection.capture(
            [self._confirmation_target()], confirm_target=self._spec.confirm_selected_target,
        )

    async def async_press_confirmed(
        self, confirmed: bool, *, selection: _Selection | None = None,
    ) -> None:
        """Execute an action only after the caller explicitly acknowledges it."""
        spec = self._current_spec()
        if confirmed is not True or not spec.requires_confirmation:
            raise invalid("button_confirmation_required")
        press = spec.confirmed_press_fn or spec.press_fn
        if selection is None and _requires_memory_preparation(spec):
            selection = self.capture_confirmed_stop()
        if selection is not None:
            if selection.targets != (self._confirmation_target(),):
                raise BedNotConnectedError
            selection.require_running()
        await self._async_press(self._guard_current_action(press, selection))

    def prepared_confirmation_target(self) -> tuple[BedTarget, str, ControllerButtonSpec]:
        """Resolve this button's original physical receiver before any awaits."""
        spec = self._spec
        if not spec.requires_confirmation or spec.prepare_combined_fn is None:
            raise invalid("confirmed_live_button_targets")
        parent, side = self._confirmation_target()
        return parent, side, spec

    def _confirmation_target(self) -> tuple[BedTarget, str]:
        """Resolve the current coordinator for the button's physical side."""
        runtime = self._coordinator
        # A side can retain its own entry while the pair owns the registered button.
        owner = self.registry_entry.config_entry_id if self.registry_entry is not None else None
        parent = loaded_runtime(self.hass, owner or runtime.entry.entry_id)
        if parent is None:
            raise BedNotConnectedError
        side = runtime.entity_side or SIDE_BOTH
        current = parent.child_for_side(side) if isinstance(parent, PairedBedCoordinator) else parent
        if current is None or current.entry is not runtime.entry or current.address != runtime.address:
            raise BedNotConnectedError
        return parent, side

    async def async_press(self) -> None:
        """Execute the named action with its declared replacement policy."""
        if self._spec.enforce_confirmation or self._current_spec().enforce_confirmation:
            raise invalid(self._spec.confirmation_key or "button_confirmation_required")
        await self._async_press(self._guard_current_action(self._spec.press_fn))

    def _guard_current_action(
        self, press_fn: Callable[[BedController], Coroutine[Any, Any, None]], selection: _Selection | None = None,
    ) -> Callable[[BedController], Coroutine[Any, Any, None]]:
        if self._coordinator.bed_type == BED_TYPE_WSILVER_PRODUCTS:
            def check_page(live: BedController) -> None:
                if selection is not None:
                    selection.require_running()
                # Two pages can reuse the same key for different actions.
                current = next((s for s in live.controller_button_specs if s.key == self._spec.key), None)
                if current is None or not live.controller_button_available(self._spec.key):
                    raise invalid("option_unavailable")
                shown = _shown_spec([(current, live.key_names)])
                if (shown.name, shown.translation_key, shown.translation_placeholders) != self.capability_layout:
                    raise invalid("option_unavailable")

            return _guard_button(press_fn, check_page)
        return _guard_save(press_fn, selection) if selection is not None else press_fn

    async def _async_press(self, press_fn: Callable[[BedController], Coroutine[Any, Any, None]]) -> None:
        if self._spec.release_only:
            controller = self._coordinator.capability_controller
            if controller is not None:
                with self._side_scope():
                    if controller.on_gesture_release() is False:
                        return
            token = CONTROLLER_GESTURE_RELEASE.set(True)
            try:
                await self._coordinator.async_stop_command()
            finally:
                CONTROLLER_GESTURE_RELEASE.reset(token)
            return
        if self._coordinator.is_connected and (controller := self._coordinator.controller) is not None:
            with self._side_scope():
                controller.validate_button_press(self._spec.key)
        if self._spec.stop_operation:
            await self._coordinator.async_stop_motor(
                press_fn, self._spec.scheduler_resource or "*", stream_member=False,
            )
            return
        if self._spec.inspection:
            if (wait := self._current_spec().inspection_wait) is not None:
                await self._timed_inspection(press_fn, wait)
            else:
                await self._coordinator.async_execute_controller_inspection(
                    press_fn, resource=self._spec.scheduler_resource
                )
            return
        held = self._current_hold_spec() is not None
        if self._spec.invalidates_position or _moves_untimed(self._spec.key, held=held):
            press_fn = invalidate_on_command(self.hass, press_fn, held=held)
        if self._spec.requires_live_connection and self._spec.enforce_confirmation:
            controller = self._coordinator.controller
            if controller is None or not self._coordinator.is_connected:
                raise BedNotConnectedError
            await self._coordinator.async_execute_controller_command(
                press_fn,
                cancel_running=self._spec.cancel_movement,
                resource=self._spec.scheduler_resource,
                expected_controller=controller,
            )
            return
        if self._spec.scheduler_resource is not None:
            await self._coordinator.async_execute_controller_command(
                press_fn,
                cancel_running=self._spec.cancel_movement,
                resource=self._spec.scheduler_resource,
            )
            return
        await self._coordinator.async_execute_controller_command(
            press_fn, cancel_running=self._spec.cancel_movement
        )

    async def _timed_inspection(
        self,
        press_fn: Callable[[BedController], Coroutine[Any, Any, None]],
        wait: float,
    ) -> None:
        """Let a read finish on the scheduler even if the button stops waiting."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + wait
        worker = self.hass.async_create_background_task(
            self._coordinator.async_execute_controller_inspection(
                press_fn, resource=self._spec.scheduler_resource
            ),
            name=f"adjustable_bed_inspect_{self._spec.key}",
        )
        try:
            if wait and not worker.done():
                await asyncio.wait((worker,), timeout=max(0, deadline - loop.time()))
        except asyncio.CancelledError:
            worker.cancel()
            worker.add_done_callback(_log_detached_inspection)
            raise
        if worker.done():
            worker.result()
        else:
            worker.add_done_callback(_log_detached_inspection)

    async def async_cancel_hold(self) -> None:
        """Cancel a gesture without turning it into a normal release."""
        if not self._spec.release_only:
            raise invalid("held_cancel_unavailable")
        token = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            await self._coordinator.async_stop_command()
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(token)

    def _current_spec(self) -> ControllerButtonSpec:
        """Follow local gesture selectors and replacement controllers in place."""
        controller = self._coordinator.capability_controller
        if controller is not None:
            with self._side_scope():
                spec = next(
                    (
                        spec
                        for spec in controller.controller_button_specs
                        if spec.key == self._spec.key
                    ),
                    None,
                )
            if spec is not None:
                return spec
        return self._spec

    def _current_hold_spec(self) -> ControllerHoldSpec | None:
        return self._current_spec().hold

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose the current held control to the bounded card/service path."""
        attributes = dict(getattr(self, "_attr_extra_state_attributes", None) or {})
        spec = self._current_spec()
        confirm = self._spec.requires_confirmation or spec.requires_confirmation
        if confirm:
            attributes["requires_confirmation"] = True
            if self._spec.confirmation_key is not None:
                attributes["confirmation_key"] = self._spec.confirmation_key
        if self._spec.card.role in (CardRole.UP, CardRole.DOWN):
            # An app's motor action is pressed, never replaced by a timed motor move.
            attributes["timed_move"] = False
        # A button that asks first never offers a held gesture: holding it
        # would send the command without the card's confirmation.
        hold = None if confirm else spec.hold
        if hold is not None:
            attributes.update(
                held_control=hold.control,
                hold_start_delay_ms=hold.start_delay_ms,
                hold_release_delay_ms=hold.release_delay_ms,
                **hold_lease_attributes(
                    [self._coordinator.capability_controller], control=hold.control
                ),
            )
            if hold.release_button_key is not None:
                attributes["hold_release_button_key"] = hold.release_button_key
            if hold.tap_before_hold:
                attributes["tap_before_hold"] = True
            if hold.press_latches:
                attributes["press_latches"] = True
        return attributes


def _paired_entity_unique_id(coordinator: PairedBedCoordinator, key: str) -> str:
    """Keep legacy mock/duck coordinators compatible with the parent namespace."""
    if isinstance(coordinator, PairedBedCoordinator):
        return coordinator.entity_unique_id(key)
    return f"{coordinator.pair_id}_{key}"


class PairedBedStopButton(RenamesInPlace, PlacedInCard, ButtonEntity):
    """Combined STOP for a paired bed.

    Lives on the synthetic parent device and stops BOTH sides with the resilient
    stop contract — one side's STOP failure never prevents stopping the other.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "stop_both"

    def __init__(self, coordinator: PairedBedCoordinator) -> None:
        """Initialize the combined stop button."""
        self._coordinator = coordinator
        self._attr_unique_id = _paired_entity_unique_id(coordinator, "stop_both")
        self._attr_device_info = coordinator.device_info
        self._card = CARD_STOP
        if isinstance(coordinator, SingleAddressPairedCoordinator):
            self._attr_extra_state_attributes = {"bed_side": SIDE_BOTH}

    @property
    def available(self) -> bool:
        """Always available (the bed reconnects on demand)."""
        return True

    async def async_press(self) -> None:
        """Stop both sides."""
        _LOGGER.info("Combined stop pressed for paired bed %s", self._coordinator.name)
        await self._coordinator.async_stop_command(side=SIDE_BOTH)


class PairedBedGestureReleaseButton(PairedBedStopButton):
    """Release an admitted Both gesture without opening a new STOP session."""

    _attr_translation_key = "release_held_control"
    _attr_entity_registry_visible_default = False

    def __init__(self, coordinator: PairedBedCoordinator) -> None:
        super().__init__(coordinator)
        self._attr_unique_id = _paired_entity_unique_id(coordinator, "gesture_release_both")
        self._card = CARD_HIDDEN

    async def async_press(self) -> None:
        await self.async_cancel_hold()

    async def async_cancel_hold(self) -> None:
        """Cancel the Both gesture while its original links own the cleanup."""
        token = CONTROLLER_GESTURE_RELEASE.set(True)
        try:
            await self._coordinator.async_stop_command(side=SIDE_BOTH)
        finally:
            CONTROLLER_GESTURE_RELEASE.reset(token)


class PairedBedCombinedButton(RenamesInPlace, PlacedInCard, ButtonEntity):
    """A 'both sides' movement/preset button on the paired parent device.

    Reuses the per-side button's translation_key (the parent device name keeps it
    distinct from the per-side entities) and fans the action out to both sides.
    """

    _attr_has_entity_name = True
    entity_description: AdjustableBedButtonEntityDescription

    def __init__(
        self,
        coordinator: PairedBedCoordinator,
        description: AdjustableBedButtonEntityDescription,
        *,
        spec: ControllerButtonSpec | None = None,
        shown: ControllerButtonSpec | None = None,
    ) -> None:
        """Initialize the combined button; ``shown`` is how ``spec`` reads on this remote."""
        self._coordinator = coordinator
        self._spec = spec
        self.entity_description = description
        self._attr_translation_key = _button_translation_key(
            description,
            coordinator.children.values(),
        )
        self._attr_unique_id = _paired_entity_unique_id(coordinator, f"{description.key}_both")
        self._attr_device_info = coordinator.device_info
        self._card = _button_card(description)
        if description.placeholders is not None:
            self._attr_translation_placeholders = dict(description.placeholders)
        if spec is not None:
            _describe_controller_action(self, shown or spec)
        elif description.memory_slot is not None:
            self.capability_layout = tuple(
                _own_button_name(child, description) for child in coordinator.children.values()
            )
        if isinstance(coordinator, SingleAddressPairedCoordinator):
            self._attr_extra_state_attributes = {"bed_side": SIDE_BOTH}

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if self.entity_description.available_fn is None and not self._has_combined_preparation():
            _follow_side_button_availability(
                self, self._coordinator, identity=("button", self._spec.key) if self._spec is not None else None,
            )
        else:
            for child in self._coordinator.children.values():
                self.async_on_remove(child.register_controller_state_callback(
                    self._handle_controller_state_update
                ))
            self.async_on_remove(self._coordinator.register_connection_state_callback(
                self._handle_connection_change
            ))

    @callback
    def _handle_connection_change(self, _connected: bool) -> None:
        self.async_write_ha_state()

    @callback
    def _handle_controller_state_update(self, _state: ControllerState) -> None:
        self.async_write_ha_state()

    @property
    def name(self):
        """A memory or preset keeps its own name where every side calls it the same."""
        own = {
            _own_button_name(child, self.entity_description)
            for child in self._coordinator.children.values()
        }
        shared = own.pop() if len(own) == 1 else None
        return super().name if shared is None else shared

    @property
    def available(self) -> bool:
        """Hide combined actions when either side blocks normal controls."""
        if (self._has_combined_preparation() or self._needs_live_audio()) and not self._can_hold_links():
            return False
        if (spec := self._spec) is not None:
            if self.entity_description.is_program_button and _paired_controls_locked(self._coordinator):
                return False
            return all(
                _child_combined_spec(child, spec) or (
                    self.entity_description.is_program_button
                    and _child_should_add_button(self.entity_description, child)
                )
                for child in self._coordinator.children.values()
            )
        if self.entity_description.key == "stop":
            return True
        return not _paired_controls_locked(self._coordinator) and self._available_on_all_sides()

    def _available_on_all_sides(self) -> bool:
        available_fn = self.entity_description.available_fn
        if available_fn is None:
            return True
        for child in self._coordinator.children.values():
            controller = child.capability_controller
            if controller is None:
                return False
            with controller_side_scope(child):
                if not available_fn(controller):
                    return False
        return True

    def _needs_live_audio(self) -> bool:
        return self.entity_description.available_fn is not None and any(
            (audio := controller_as(child.capability_controller, SolaceAudioActions)) is not None
            and audio.solace_audio_needs_live_report
            for child in self._coordinator.children.values()
        )

    def _has_combined_preparation(self) -> bool:
        return self._spec is not None and self._spec.prepare_combined_fn is not None

    def _can_hold_links(self) -> bool:
        pair = self._coordinator
        return (
            pair.connection_mode == PAIR_CONNECTION_MODE_CONCURRENT
            or len(pair.targets_for(SIDE_BOTH)) == 1
        )

    async def _async_press_prepared(
        self, press_fn: Callable[[BedController], Coroutine[Any, Any, None]], resource: str | None,
        prepare: Callable[[BedController], Awaitable[Callable[[], None]]],
        *, sequential_error: str, consume_check: bool = False, selection: _Selection | None = None,
    ) -> None:
        """Keep each target's preflight valid until the first write reaches its link."""
        pair = self._coordinator
        targets = pair.targets_for(SIDE_BOTH)
        resources = (resource or "*",)
        epochs = {side: child.stop_epoch for side, child in targets}
        if selection is None:
            from .services import _Selection

            selection = _Selection.capture([(pair, SIDE_BOTH)])
        require_running = selection.require_running
        generations = {side: pair.pair_cancel_generation(side, resources) for side, _ in targets}
        checked: dict[int, tuple[BedController, Callable[[], None]]] = {}

        def require_topology() -> None:
            if not self._can_hold_links():
                raise invalid(sequential_error)

        async def inspect(child: BedChild) -> None:
            async def validate(controller: BedController) -> None:
                checked[child.operation_identity] = controller, await prepare(controller)

            await child.async_execute_controller_inspection(validate, resource=resource)

        consumed: set[int] = set()

        def require_current_targets() -> None:
            require_topology()
            require_running()
            for side, child in targets:
                owner = child.operation_identity
                controller, check = checked[owner]
                if child.stop_epoch != epochs[side] or child.controller is not controller or not child.is_connected:
                    raise BedNotConnectedError
                if owner not in consumed:
                    check()

        async def write(child: BedChild) -> None:
            async def on_link(controller: BedController) -> None:
                def admit() -> None:
                    require_current_targets()
                    if consume_check:
                        consumed.add(child.operation_identity)

                require_current_targets()
                with check_first_frame(admit):
                    await press_fn(controller)

            await child.async_execute_controller_command(
                on_link, resource=resource, cancel_running=self.entity_description.cancel_movement,
                expected_controller=checked[child.operation_identity][0],
            )

        require_topology()
        require_running()
        with hold_command_connections(targets):
            await pair.async_inspect_child_operation(
                inspect, resource=resource, expected_stop_epochs=epochs,
                expected_pair_generations=generations,
            )
            if any(child.operation_identity not in checked for _, child in targets):
                return  # STOP or a replacement invalidated preflight.
            require_current_targets()
            await pair.async_run_child_operation(
                "button", write, resource=resource, expected_stop_epochs=epochs,
                expected_pair_generations=generations,
                cancel_running=self.entity_description.cancel_movement,
            )

    def capture_confirmed_stop(self) -> _Selection | None:
        """Stamp both destinations before HA schedules the confirmed button."""
        if self._spec is None or not _needs_confirmed_stop_check(self._spec):
            return None
        from .services import _Selection

        return _Selection.capture(
            [(self._coordinator, SIDE_BOTH)], confirm_target=self._spec.confirm_selected_target,
        )

    async def async_press_confirmed(
        self, confirmed: bool, *, selection: _Selection | None = None,
    ) -> None:
        """Run an action that asks first on both sides, once the caller acknowledges it."""
        spec = self._spec
        if confirmed is not True or spec is None or not spec.requires_confirmation:
            raise invalid("button_confirmation_required")
        if selection is None and _requires_memory_preparation(spec):
            selection = self.capture_confirmed_stop()
        if selection is not None:
            if selection.targets != ((self._coordinator, SIDE_BOTH),):
                raise BedNotConnectedError
            selection.require_running()
        slot = spec.save_preset_slot
        if slot is None and spec.prepare_combined_fn is not None:
            # Mixed MotionFlex pairs keep the standard numbered button.
            slot = self.entity_description.memory_slot
        if slot is not None:
            from .services import async_save_preset

            if not self.available:
                raise invalid("not_supported_by_bed", feature=spec.name)
            await async_save_preset(
                [(self._coordinator, SIDE_BOTH)], slot, confirmed=True, button_selection=selection,
            )
            return
        await self._async_press(selection=selection)

    async def async_press(self) -> None:
        """Run the action on both sides."""
        if self._spec is not None and self._spec.enforce_confirmation:
            raise invalid(self._spec.confirmation_key or "button_confirmation_required")
        await self._async_press()

    async def _async_press(self, *, selection: _Selection | None = None) -> None:
        description = self.entity_description
        if description.press_fn is None:
            return
        if self._spec is not None and not self.available:
            raise invalid("not_supported_by_bed", feature=self._spec.name)
        if not self._available_on_all_sides():
            raise invalid("not_supported_by_bed", feature=self.name or display_label(description.key))
        _LOGGER.info(
            "Combined button %s pressed for paired bed %s",
            description.key,
            self._coordinator.name,
        )
        for child in self._coordinator.children.values():
            controller = child.capability_controller
            if controller is None:
                raise BedNotConnectedError
            with controller_side_scope(child):
                controller.validate_button_press(description.key)
                if description.memory_slot is not None and not description.is_program_button:
                    try:
                        controller.validate_memory_recall(description.memory_slot)
                    except ValueError as err:
                        if controller.command_capabilities_require_live("memory") is not True:
                            raise
                        raise rejected(err) from err
        if self._spec is None and description.is_program_button and description.memory_slot is not None:
            from .services import async_save_preset, solace_save_can_reroute

            # Reconnecting either side can turn an ordinary save into a clear
            # that requires confirmation. Check both profiles before writing.
            if any(solace_save_can_reroute(child) for child in self._coordinator.children.values()):
                await async_save_preset([(self._coordinator, SIDE_BOTH)], description.memory_slot, confirmed=False)
                return
        press_fn = _check_solace_button(description, description.press_fn)
        if self._spec is not None and self._spec.stop_operation:
            await self._coordinator.async_stop_motor(
                press_fn, self._spec.scheduler_resource or "*", side=SIDE_BOTH, stream_member=False,
            )
            return
        if self._spec is not None and self._spec.inspection:
            await self._coordinator.async_execute_controller_inspection(
                press_fn, side=SIDE_BOTH, resource=self._spec.scheduler_resource
            )
            return
        held = self._spec is not None and self._spec.hold is not None
        if (self._spec is not None and self._spec.invalidates_position) or _moves_untimed(
            description.key, held=held
        ):
            press_fn = invalidate_on_command(self.hass, press_fn, held=held)
        resource = (
            self._spec.scheduler_resource if self._spec is not None else _button_resource(description.key)
        )
        if self._spec is not None and (prepare := self._spec.prepare_combined_fn) is not None:
            await self._async_press_prepared(
                press_fn, resource, prepare, consume_check=self._spec.requires_confirmation,
                sequential_error=(
                    "live_capabilities_sequential" if self._spec.requires_confirmation
                    else "solace_audio_requires_concurrent"
                ),
                selection=selection,
            )
            return
        if self._needs_live_audio():
            await self._async_press_prepared(
                press_fn, resource, _prepare_paired_solace_audio,
                sequential_error="solace_audio_requires_concurrent",
            )
            return
        slot = description.memory_slot or (self._spec.card.slot if self._spec is not None else None)
        action = "yoga" if description.key == "preset_yoga" else "memory" if slot else None
        button_action = f"button:{description.key}"
        if any(
            (controller := child.capability_controller) is not None
            and controller.command_capabilities_require_live(button_action) is True
            for child in self._coordinator.children.values()
        ):
            action = button_action
        def needs_live(controller: BedController, action: str) -> bool:
            if action == "memory" and slot is not None:
                return controller.memory_slot_requires_live(slot, saving=False) is True
            return controller.command_capabilities_require_live(action) is True

        if action is not None and any(
            (controller := child.capability_controller) is not None and needs_live(controller, action)
            for child in self._coordinator.children.values()
        ):
            from .services import async_execute_live_checked_button

            def validate(controller: BedController) -> None:
                if selection is not None:
                    selection.require_running()
                if action == button_action and self._spec is None and description.memory_slot is not None:
                    original = self.capability_layout
                    children = self._coordinator.children.values()
                    if not isinstance(original, tuple) or len(original) != len(children) or any(
                        not _same_button_target(description, name, _own_button_name(child, description))
                        for name, child in zip(original, children, strict=True)
                    ):
                        raise invalid("option_unavailable")
                controller.validate_button_press(description.key)
                if self._spec is not None and (
                    not controller.controller_button_available(self._spec.key)
                    or _combined_spec(controller, self._spec) is None
                ):
                    raise invalid("not_supported_by_bed", feature=self._spec.name)
                if slot is not None:
                    if slot > controller.memory_slot_count:
                        raise invalid("option_unavailable")
                    if description.is_program_button or (
                        self._spec is not None and self._spec.card.role is CardRole.SAVE
                    ):
                        if not controller.is_memory_slot_programmable(slot):
                            raise invalid("option_unavailable")
                    else:
                        controller.validate_memory_recall(slot)
                elif description.is_supported is not None and not description.is_supported(controller):
                    raise invalid("option_unavailable")

            await async_execute_live_checked_button(
                self._coordinator, action, validate, press_fn,
                resource=resource, cancel_running=description.cancel_movement,
                memory_slot=slot,
            )
            return
        if selection is not None:
            press_fn = _guard_save(press_fn, selection)
        await self._coordinator.async_execute_controller_command(
            press_fn,
            side=SIDE_BOTH,
            cancel_running=description.cancel_movement,
            resource=resource,
        )

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose a bounded Both timed move when both sides own that motor."""
        attributes = dict(getattr(self, "_attr_extra_state_attributes", None) or {})
        if self._spec is not None:
            if self._spec.requires_confirmation:
                attributes["requires_confirmation"] = True
                if self._spec.confirmation_key is not None:
                    attributes["confirmation_key"] = self._spec.confirmation_key
            if self._spec.card.role in (CardRole.UP, CardRole.DOWN):
                attributes["timed_move"] = False
            if (hold := self._spec.hold) is not None and self.available:
                lease = _paired_hold_lease_attributes(self._coordinator, control=hold.control)
                if lease:
                    attributes.update(
                        held_control=hold.control,
                        hold_start_delay_ms=hold.start_delay_ms,
                        hold_release_delay_ms=hold.release_delay_ms,
                        **lease,
                    )
                    if hold.tap_before_hold:
                        attributes["tap_before_hold"] = True
            return attributes
        action = self.entity_description.key
        controllers = [child.capability_controller for child in self._coordinator.children.values()]
        holds = [controller.standard_button_hold_spec(action) if controller else None for controller in controllers]
        if holds and (held := holds[0]) is not None and all(hold == held for hold in holds):
            lease = _paired_hold_lease_attributes(self._coordinator, control=held.control)
            if lease:
                attributes.update(
                    held_control=held.control, hold_start_delay_ms=held.start_delay_ms,
                    hold_release_delay_ms=held.release_delay_ms,
                    hold_release_button_key=held.release_button_key or "stop_both", **lease,
                )
                if held.tap_before_hold:
                    attributes["tap_before_hold"] = True
                return attributes
        motor = next(
            (candidate for candidate in ("head", "legs") if action.startswith(f"{candidate}_")),
            None,
        )
        if motor is None:
            return attributes
        candidates = ("back", "head") if motor == "head" else ("legs", "feet")
        direction = "up" if action.endswith("_up") else "down"
        common = next(
            (
                candidate
                for candidate in candidates
                if _paired_motor_available(self._coordinator, candidate, direction=direction)
            ),
            None,
        )
        if common is not None:
            hold = _paired_motor_hold_spec(self._coordinator, common)
            if hold is not None:
                held = hold.up_control if direction == "up" else hold.down_control
                attributes.update(
                    paired_hold_motor=common,
                    paired_hold_side=SIDE_BOTH,
                    held_control=held,
                    hold_start_delay_ms=hold.start_delay_ms,
                    hold_release_delay_ms=hold.release_delay_ms,
                    **_paired_hold_lease_attributes(self._coordinator, control=held),
                )
                if not hold.timed_move:
                    attributes["timed_move"] = False
                if hold.release_button_key is not None:
                    attributes["hold_release_button_key"] = hold.release_button_key
        return attributes


class PairedBedCombinedMotorButton(RenamesInPlace, PlacedInCard, ButtonEntity):
    """A 'move both sides' up/down motion button on the paired parent device.

    Cover-based pairs (Linak etc.) have no discrete motor buttons and no combined
    cover, so these drive a motor on BOTH sides from the parent device/card.
    """

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: PairedBedCoordinator,
        spec: MotorControlSpec,
        direction: str,
    ) -> None:
        """Initialize the combined motor button (``direction`` is up/down).

        ``spec`` is the side's own ``MotorControlSpec`` for this motor, so its
        ``open_fn``/``close_fn`` drive the correct per-bed motor (e.g. a 3/4-motor
        Octo's mapped ``_move_motor3/4``), not the generic head/feet motors.
        """
        self._coordinator = coordinator
        self._direction = direction
        self._motor_key = spec.key
        self._initial_live_check = any(
            isinstance(controller := child.capability_controller, BedController)
            and controller.motor_press_requires_live(self._motor_key, self._direction) is True
            for child in coordinator.children.values()
        )
        self._hold_spec = spec.hold
        self._move_fn = spec.open_fn if direction == "up" else spec.close_fn
        self._resource = spec.scheduler_resource or f"motor:{spec.position_key or spec.key}"
        # Translation key from spec.translation_key (preserves controller-specific
        # label overrides); unique_id stays on the stable spec.key.
        self._attr_translation_key = f"{spec.translation_key}_{direction}"
        if spec.translation_placeholders:
            self._attr_translation_placeholders = dict(spec.translation_placeholders)
        self._attr_unique_id = _paired_entity_unique_id(coordinator, f"{spec.key}_{direction}_both")
        self._attr_entity_registry_enabled_default = spec.entity_registry_enabled_default
        self._no_direction = direction == "down" and spec.opens_only
        self.capability_layout = self._no_direction
        self._attr_device_info = coordinator.device_info
        self._card = motor_card(
            spec.translation_key, CardRole.UP if direction == "up" else CardRole.DOWN
        )
        self._attr_extra_state_attributes = (
            {"bed_side": SIDE_BOTH}
            if isinstance(coordinator, SingleAddressPairedCoordinator)
            else {}
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            self._coordinator.register_connection_state_callback(
                lambda _connected: self.async_write_ha_state()
            )
        )
        _follow_side_button_availability(self, self._coordinator, identity=("cover", self._motor_key))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Advertise this common motor through the bounded paired action."""
        attributes = dict(getattr(self, "_attr_extra_state_attributes", None) or {})
        hold = _paired_motor_hold_spec(self._coordinator, self._motor_key, self._direction)
        control = None if hold is None else (
            hold.up_control if self._direction == "up" else hold.down_control
        )
        attributes.update(
            _paired_hold_lease_attributes(self._coordinator, self._motor_key, control=control)
        )
        if (
            not isinstance(self._coordinator, SingleAddressPairedCoordinator)
            and len(self._coordinator.children) == 2
            and self._motor_key in {"back", "legs"}
            and all(
                child.bed_type == BED_TYPE_OCTO for child in self._coordinator.children.values()
            )
        ):
            # OCTO already supports bounded pulses without a declared hold/release contract.
            attributes.update(paired_hold_motor=self._motor_key, paired_hold_side=SIDE_BOTH)
        if hold is not None:
            if not hold.timed_move:
                attributes["timed_move"] = False
            attributes.update(
                **(
                    {
                        "paired_hold_motor": self._motor_key,
                        "paired_hold_side": SIDE_BOTH,
                    }
                    if self._motor_key in {"back", "legs"}
                    else {}
                ),
                held_control=control,
                hold_start_delay_ms=hold.start_delay_ms,
                hold_release_delay_ms=hold.release_delay_ms,
            )
            if hold.release_button_key is not None:
                attributes["hold_release_button_key"] = hold.release_button_key
        return attributes

    @property
    def available(self) -> bool:
        """Require the direction on both sides, including while reconciliation waits."""
        return (
            not self._no_direction
            and not _paired_controls_locked(self._coordinator)
            and _paired_motor_available(
                self._coordinator, self._motor_key, direction=self._direction,
                allow_unknown=isinstance(self._coordinator, SingleAddressPairedCoordinator),
            )
        )

    async def async_press(self) -> None:
        """Move this motor on both sides."""
        if not self.available:
            raise invalid("not_supported_by_bed", feature=self._motor_key)
        native_press_ms = _paired_native_press_ms(self._coordinator, self._motor_key)
        if self._hold_spec is not None and native_press_ms is not None:
            control = (
                self._hold_spec.up_control
                if self._direction == "up"
                else self._hold_spec.down_control
            )

            async def finite_app_move(controller: BedController) -> None:
                await controller.hold_control(control, native_press_ms)

            await self._coordinator.async_execute_controller_command(
                track_motor_command(self.hass, self._motor_key, self._direction, finite_app_move),
                side=SIDE_BOTH,
                cancel_running=True,
                resource=self._resource,
            )
            return
        if self._hold_spec is not None and self._hold_spec.timed_move:
            # Sequential pairs can still press the finite control without
            # offering a card hold. Validate both sides before moving either.
            from .services import _async_timed_move

            await _async_timed_move(
                [(self._coordinator, SIDE_BOTH)],
                self._motor_key,
                self._direction,
                1000,
            )
            return
        move_fn = track_motor_command(self.hass, self._motor_key, self._direction, self._move_fn)
        if any(
            controller.motor_press_requires_live(self._motor_key, self._direction) is True
            if isinstance(controller := child.capability_controller, BedController)
            else controller is None and self._initial_live_check
            for child in self._coordinator.children.values()
        ):
            from .services import async_press_paired_motor

            await async_press_paired_motor(
                self._coordinator, self._motor_key, self._direction, self._resource, move_fn,
            )
            return
        await self._coordinator.async_execute_controller_command(
            move_fn,
            side=SIDE_BOTH,
            cancel_running=True,
            resource=self._resource,
        )


def _paired_controls_locked(coordinator: PairedBedCoordinator) -> bool:
    return any(
        (controller := child.capability_controller) is not None and not controller.normal_controls_available
        for child in coordinator.children.values()
    )


def _follow_side_button_availability(
    entity: ButtonEntity, coordinator: PairedBedCoordinator, *, identity: tuple[str, str] | None = None,
) -> None:
    """Follow normal control locks and buttons whose capability can be withdrawn live."""
    for child in coordinator.children.values():
        follow = child.bed_type in (BED_TYPE_OCTO, BED_TYPE_AVOCADO_2)
        if identity is not None and not follow:
            with controller_side_scope(child):
                controller = child.capability_controller
                follow = controller is not None and identity in controller.live_withdrawal_entity_keys
        if follow:
            entity.async_on_remove(
                child.register_controller_state_callback(
                    lambda _state: entity.async_write_ha_state()
                )
            )


def _paired_hold_lease_attributes(
    coordinator: PairedBedCoordinator,
    motor: str | None = None,
    *,
    control: str | None = None,
) -> dict[str, str]:
    """Offer a combined renewable hold only when both sides can run it together.

    Separate receivers must be connected concurrently, as for a Both hold
    contract; a single address holds both sides on one link.
    """
    if not coordinator.supports_simultaneous_side_holds:
        return {}
    if not isinstance(coordinator, SingleAddressPairedCoordinator) and (
        coordinator.connection_mode != PAIR_CONNECTION_MODE_CONCURRENT
        or len(coordinator.children) != 2
    ):
        return {}
    controllers = [child.capability_controller for child in coordinator.children.values()]
    attributes = hold_lease_attributes(
        controllers,
        motor,
        control=control,
    )
    if motor is not None and attributes and all(
        controller is not None and any(
            spec.release_only and spec.translation_key == "release_held_control"
            for spec in controller.controller_button_specs
        )
        for controller in controllers
    ):
        attributes["hold_release_button_key"] = "release_held_control"
    return attributes


def _paired_motor_available(
    coordinator: PairedBedCoordinator, motor: str, *,
    direction: str | None = None, allow_unknown: bool = False,
) -> bool:
    """Require an exact current motor capability on every physical side."""

    def available(child: EntityRuntime) -> bool:
        with controller_side_scope(child):
            controller = child.capability_controller
            if controller is None:
                return allow_unknown
            if (
                coordinator.connection_mode == PAIR_CONNECTION_MODE_SEQUENTIAL
                and isinstance(controller, BedController)
                and controller.pending_motor_resource(motor) is not None
            ):
                # Negotiated axes must be checked on both links before either moves.
                return False
            return any(
                spec.key == motor and (direction != "down" or not spec.opens_only)
                for spec in controller.motor_control_specs
            )

    return bool(coordinator.children) and all(
        available(child) for child in coordinator.children.values()
    )


def _paired_native_press_ms(coordinator: PairedBedCoordinator, motor: str) -> int | None:
    """Return the press duration every side's hold times itself, else None."""
    durations: set[int | None] = set()
    for child in coordinator.children.values():
        controller = child.capability_controller
        if controller is None:
            return None
        with controller_side_scope(child):
            hold = next(
                (spec.hold for spec in controller.motor_control_specs if spec.key == motor),
                None,
            )
        durations.add(hold.press_hold_ms if hold is not None and hold.press_is_native else None)
    return durations.pop() if len(durations) == 1 else None


def _paired_motor_hold_spec(
    coordinator: PairedBedCoordinator,
    motor: str,
    direction: str | None = None,
) -> ControllerMotorHoldSpec | None:
    """Return a Both hold contract only when every live side can match it."""
    if (
        coordinator.connection_mode != PAIR_CONNECTION_MODE_CONCURRENT
        or len(coordinator.children) != 2
        or not coordinator.supports_simultaneous_side_holds
    ):
        return None

    common: ControllerMotorHoldSpec | None = None
    for child in coordinator.children.values():
        controller = child.capability_controller
        if controller is None:
            return None
        with controller_side_scope(child):
            spec = next(
                (
                    candidate
                    for candidate in controller.motor_control_specs
                    if candidate.key == motor
                ),
                None,
            )
        if spec is None or spec.hold is None:
            return None
        if common is None:
            common = spec.hold
        elif (
            (spec.hold.up_control != common.up_control and direction != "down")
            or (spec.hold.down_control != common.down_control and direction != "up")
            or spec.hold.start_delay_ms != common.start_delay_ms
            or spec.hold.release_delay_ms != common.release_delay_ms
            or spec.hold.stop_scope != common.stop_scope
            or spec.hold.release_button_key != common.release_button_key
            or spec.hold.timed_move != common.timed_move
        ):
            return None
    return common
