"""Entity specs a controller declares for the Home Assistant platforms."""

from __future__ import annotations

import math
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Literal

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfLength, UnitOfTime

from ..card import CARD_AUDIO, CARD_HIDDEN, CARD_UTILITY, CardPlacement, CardRole, CardSection
from ..controller_state import AnyStateKey, StateKey
from ..state_keys import DESK_HEIGHT

if TYPE_CHECKING:
    from .base import BedController

MotorCommandCallable = Callable[["BedController"], Coroutine[Any, Any, None]]
_DEFAULT_BUTTON_CARD: Final = CardPlacement(CardSection.UTILITY)


@dataclass(frozen=True, slots=True)
class ControllerButtonSpec:
    """An app-labelled action whose physical semantics need no inferred axis."""

    key: str
    name: str
    press_fn: MotorCommandCallable
    icon: str = "mdi:gesture-tap"
    translation_key: str | None = None
    cancel_movement: bool = field(default=True, kw_only=True)
    scheduler_resource: str | None = field(default=None, kw_only=True)
    # A read-only action queues without replacing admitted work.
    inspection: bool = field(default=False, kw_only=True)
    # Limit the wait from the button press, including time in the queue.
    inspection_wait: float | None = field(default=None, kw_only=True)
    hold: ControllerHoldSpec | None = field(default=None, kw_only=True)
    # The parent of a separate-address pair offers the action when both sides
    # have it. False keeps it per side, where evidence rules out a Both press.
    combine_sides: bool = field(default=True, kw_only=True)
    # A paired parent can dispatch one command for both links even when the
    # individual devices use a light or switch for the same action.
    combined_only: bool = field(default=False, kw_only=True)
    # Untimed movement without a hold still invalidates travel-time estimates.
    invalidates_position: bool = field(default=False, kw_only=True)
    # Cancel held admission; only the held task owns its protocol release frame.
    release_only: bool = field(default=False, kw_only=True)
    # A dedicated STOP with its own wire sequence still owns a STOP epoch.
    stop_operation: bool = field(default=False, kw_only=True)
    # The native card asks before an explicit destructive/save action.
    requires_confirmation: bool = field(default=False, kw_only=True)
    # Reject ordinary presses before command admission.
    enforce_confirmation: bool = field(default=False, kw_only=True)
    # What to know before confirming: an ``exceptions`` key for an ordinary press,
    # and the card's ``confirm.<key>`` text in its dialog.
    confirmation_key: str | None = field(default=None, kw_only=True)
    # An explicitly acknowledged action; an ordinary button press cannot grant it.
    confirmed_press_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    # A pair's parent offers this confirmed action too. Others stay per side.
    combine_confirmed: bool = field(default=False, kw_only=True)
    # A standard memory save uses the shared preset action on a paired parent.
    save_preset_slot: int | None = field(default=None, kw_only=True)
    # The receiver's live selector determines which memory this action changes.
    confirm_selected_target: bool = field(default=False, kw_only=True)
    # Recheck this live prerequisite on every paired target before the first write.
    prepare_combined_fn: Callable[[BedController], Awaitable[Callable[[], None]]] | None = field(
        default=None, kw_only=True
    )
    # Re-evaluate negotiated availability on connect and disconnect.
    requires_live_connection: bool = field(default=False, kw_only=True)
    # A maintenance action (e.g. a refresh for a bed that never pushes state):
    # a diagnostic entity, disabled by default.
    diagnostic: bool = field(default=False, kw_only=True)
    # A setting rather than a control (e.g. speaker pairing): shown under Configuration.
    config: bool = field(default=False, kw_only=True)
    # Only movement, presets, memory, massage and light are on by default.
    entity_registry_enabled_default: bool = field(default=True, kw_only=True)
    # The code of the Richmat remote key the button stands for, whose picture can name it.
    key_code: int | None = field(default=None, kw_only=True)
    # Fills a translated name template, e.g. ``{action}``, with an app label.
    translation_placeholders: Mapping[str, str] | None = field(default=None, kw_only=True)
    card: CardPlacement = field(default=_DEFAULT_BUTTON_CARD, kw_only=True)

    def __post_init__(self) -> None:
        if self.card is _DEFAULT_BUTTON_CARD:
            if self.diagnostic and self.translation_key not in (
                None,
                "catalog_action",
                "remote_action",
            ):
                object.__setattr__(self, "card", CARD_HIDDEN)
            else:
                object.__setattr__(self, "card", CARD_UTILITY)


@dataclass(frozen=True, slots=True)
class ControllerSelectSpec:
    """An immutable controller-declared option control backed by published state."""

    key: str
    translation_key: str
    state_key: StateKey[str | None]
    options: tuple[str, ...]
    select_fn: Callable[[BedController, str], Awaitable[None]]
    # An app-local choice that sends no frame: applied without connecting.
    local_select_fn: Callable[[str], None] | None = field(default=None, kw_only=True)
    available_fn: Callable[[BedController], bool] | None = field(default=None, kw_only=True)
    # False queues the choice behind a running movement instead of cancelling it.
    cancel_running: bool = field(default=True, kw_only=True)
    scheduler_resource: str | None = field(default=None, kw_only=True)
    card: CardPlacement = field(default=CARD_UTILITY, kw_only=True)
    entity_category: EntityCategory | None = field(default=None, kw_only=True)
    entity_registry_enabled_default: bool = field(default=True, kw_only=True)


@dataclass(frozen=True, slots=True)
class ControllerNumberSpec:
    """An immutable controller-declared numeric control backed by published state."""

    key: str
    translation_key: str
    state_key: StateKey[int | None] | StateKey[float | None]
    native_min_value: float
    native_max_value: float
    native_step: float
    set_fn: Callable[[BedController, float], Awaitable[None]]
    native_unit_of_measurement: str | None = None
    cancel_running: bool = field(default=True, kw_only=True)
    scheduler_resource: str | None = field(default=None, kw_only=True)
    # Reject a queued value if the selected destination or its scale changed.
    target_identity: object = field(default=None, kw_only=True)
    translation_placeholders: Mapping[str, str] | None = field(default=None, kw_only=True)
    assumed_state: bool = field(default=False, kw_only=True)
    card: CardPlacement = field(default=CARD_UTILITY, kw_only=True)
    entity_category: EntityCategory | None = field(default=None, kw_only=True)
    entity_registry_enabled_default: bool = field(default=True, kw_only=True)


@dataclass(frozen=True, slots=True)
class ControllerTemperatureSpec:
    """A thermostatic zone with one Celsius setpoint and on/off control."""

    key: str
    power_key: StateKey[bool | None]
    current_temperature_key: StateKey[float | None]
    target_temperature_key: StateKey[float | None]
    min_temperature: float
    max_temperature: float
    step: float
    set_fn: Callable[[BedController, bool | None, float | None], Coroutine[Any, Any, None]]
    heating_only: bool = field(default=False, kw_only=True)


@dataclass(frozen=True, slots=True)
class ControllerSwitchSpec:
    """An immutable controller-declared on/off setting.

    ``state_key`` holds a bool, or a string equal to ``on_value`` when on;
    ``None`` (or a value of the wrong type) is unknown, so a controller clears
    connection-scoped settings by publishing ``None``. Without a state key the
    switch shows the last command it sent as assumed state until the link drops.
    """

    key: str
    translation_key: str
    set_fn: Callable[[BedController, bool], Awaitable[None]]
    state_key: StateKey[bool] | StateKey[bool | None] | StateKey[str | None] | None = None
    on_value: bool | str = True
    icon: str | None = None
    # The published state echoes the last command rather than a bed readback.
    assumed_state: bool = field(default=False, kw_only=True)
    # Opt in for an offline-known, wire-backed switch with per-receiver state.
    combine_sides: bool = field(default=False, kw_only=True)
    # A setting the integration keeps itself sends no frame: applied without connecting.
    local_set_fn: Callable[[bool], None] | None = field(default=None, kw_only=True)
    # Turning off sends no frame (only turning on does): applied without connecting.
    local_off_fn: Callable[[], None] | None = field(default=None, kw_only=True)
    # Claim shared state before submitting a command that can preempt another owner.
    command_admission: Callable[[], AbstractContextManager[None]] | None = field(
        default=None, kw_only=True
    )
    # Bind a mutable target (such as a reported alarm row) before queueing.
    capture_set_fn: bool = field(default=False, kw_only=True)
    available_fn: Callable[[BedController], bool] | None = field(default=None, kw_only=True)
    # False leaves a running command (such as a movement) alone.
    cancel_running: bool = field(default=True, kw_only=True)
    scheduler_resource: str | None = field(default=None, kw_only=True)
    entity_registry_enabled_default: bool = field(default=True, kw_only=True)
    entity_category: EntityCategory | None = field(default=None, kw_only=True)
    # Fills a translated name template, e.g. ``{side}``.
    translation_placeholders: Mapping[str, str] | None = field(default=None, kw_only=True)
    card: CardPlacement = field(default=CARD_UTILITY, kw_only=True)


@dataclass(frozen=True, slots=True)
class ControllerLightSpec:
    """An additional on/off lamp whose state the bed reports separately."""

    key: str
    state_key: StateKey[bool | None]
    set_on_fn: Callable[[BedController, bool], Awaitable[None]]
    toggle_fn: MotorCommandCallable
    card: CardPlacement = field(
        default=CardPlacement(CardSection.LIGHTING, CardRole.STATE), kw_only=True
    )


@dataclass(frozen=True, slots=True)
class ControllerMediaPlayerSpec:
    """The bed's own speaker as one media player, named "Speaker" on every bed.

    Only for a speaker that reports its state: its power, its playback or its
    volume. Each feature is offered only when its command is declared. A state
    key left ``None`` is something the bed never reports; a ``None`` value in a
    declared key is unknown.
    """

    key: str
    # Reported speaker power. Without it the player is on while it reports playback.
    power_key: StateKey[bool | None] | None = field(default=None, kw_only=True)
    # Reported playing (True) or paused (False).
    playing_key: StateKey[bool | None] | None = field(default=None, kw_only=True)
    # Reported name of the current track.
    title_key: StateKey[str | None] | None = field(default=None, kw_only=True)
    # Reported volume in the bed's own steps, ``volume_min`` to ``volume_max``.
    volume_key: StateKey[int | None] | None = field(default=None, kw_only=True)
    volume_min: int = field(default=0, kw_only=True)
    volume_max: int = field(default=1, kw_only=True)
    # Home Assistant's repeat mode: "off", "one" or "all". Its more-info cycles
    # through all three, so a bed offering fewer keeps a select instead.
    repeat_key: StateKey[str | None] | None = field(default=None, kw_only=True)
    source_key: StateKey[str | None] | None = field(default=None, kw_only=True)
    sources: tuple[str, ...] = field(default=(), kw_only=True)
    sound_mode_key: StateKey[str | None] | None = field(default=None, kw_only=True)
    sound_modes: tuple[str, ...] = field(default=(), kw_only=True)
    # Power and playback commands are directional. A bed whose key only toggles
    # implements them in its controller, which knows its own reports and what
    # reached the bed; a blind play/pause key stays a button.
    set_power_fn: Callable[[BedController, bool], Awaitable[None]] | None = field(
        default=None, kw_only=True
    )
    play_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    pause_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    play_pause_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    next_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    previous_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    # An absolute level in the bed's steps, and/or volume keys.
    set_volume_fn: Callable[[BedController, int], Awaitable[None]] | None = field(
        default=None, kw_only=True
    )
    volume_up_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    volume_down_fn: MotorCommandCallable | None = field(default=None, kw_only=True)
    set_repeat_fn: Callable[[BedController, str], Awaitable[None]] | None = field(
        default=None, kw_only=True
    )
    select_source_fn: Callable[[BedController, str], Awaitable[None]] | None = field(
        default=None, kw_only=True
    )
    select_sound_mode_fn: Callable[[BedController, str], Awaitable[None]] | None = field(
        default=None, kw_only=True
    )
    available_fn: Callable[[BedController], bool] | None = field(default=None, kw_only=True)
    entity_registry_enabled_default: bool = field(default=True, kw_only=True)
    card: CardPlacement = field(default=CARD_AUDIO, kw_only=True)

    def __post_init__(self) -> None:
        if self.power_key is None and self.playing_key is None and self.volume_key is None:
            raise ValueError("A media player needs reported power, playback or volume")
        if self.volume_max <= self.volume_min:
            raise ValueError("volume_max must exceed volume_min")
        if self.set_volume_fn is not None and self.volume_key is None:
            raise ValueError("A volume level needs the level the bed reports")
        if self.set_power_fn is not None and self.power_key is None:
            raise ValueError("A power control needs the power the bed reports")
        if self.set_repeat_fn is not None and self.repeat_key is None:
            raise ValueError("A repeat setting needs the mode the bed reports")
        if (self.volume_up_fn is None) != (self.volume_down_fn is None):
            raise ValueError("Volume keys come as a pair")
        if (self.select_source_fn is None) != (not self.sources):
            raise ValueError("A source select needs both its options and its command")
        if (self.select_sound_mode_fn is None) != (not self.sound_modes):
            raise ValueError("A sound mode select needs both its options and its command")


@dataclass(frozen=True, slots=True)
class ProductButtonSpec(ControllerButtonSpec):
    """An optional product action with its own entity namespace."""

    icon: str = "mdi:gesture-tap-button"
    entity_registry_enabled_default: bool = False
    card: CardPlacement = field(default=CARD_HIDDEN, kw_only=True)


@dataclass(frozen=True, slots=True)
class ControllerActionSpec:
    """One ordered app action, including duplicate or arbitrary labels."""

    row_index: int
    name: str
    category: str
    duration_ms: int = 0
    frequency_ms: int = 0


@dataclass(frozen=True, slots=True)
class ControllerHoldSpec:
    """Timing around a controller-owned held action."""

    control: str
    start_delay_ms: int = 0
    release_delay_ms: int = 0
    release_button_key: str | None = None
    tap_before_hold: bool = field(default=False, kw_only=True)
    # A direct press runs until STOP. Assistive clicks need a bounded hold.
    press_latches: bool = field(default=False, kw_only=True)

    def __post_init__(self) -> None:
        _validate_hold_metadata(self.control, self.start_delay_ms, self.release_delay_ms)


@dataclass(frozen=True, slots=True)
class ControllerMotorHoldSpec:
    """Direction-specific controls for a bounded motor hold."""

    up_control: str
    down_control: str
    start_delay_ms: int = 0
    release_delay_ms: int = 0
    release_button_key: str | None = None
    stop_scope: Literal["motor", "side"] = field(default="motor", kw_only=True)
    # A cover or button press holds the control this long. None keeps the
    # plain motor route: the metadata then only describes the card's gesture.
    press_hold_ms: int | None = field(default=1000, kw_only=True)
    # The controller's hold prepares the motor and times the press itself, so a
    # press skips movement preparation and the card's start/release delays.
    press_is_native: bool = field(default=False, kw_only=True)
    # Bounded timed_move availability is separate from named hold_control.
    timed_move: bool = field(default=True, kw_only=True)

    def __post_init__(self) -> None:
        _validate_hold_metadata(self.up_control, self.start_delay_ms, self.release_delay_ms)
        _validate_hold_metadata(self.down_control, self.start_delay_ms, self.release_delay_ms)


def _validate_hold_metadata(control: str, start_delay_ms: int, release_delay_ms: int) -> None:
    if not isinstance(control, str) or not control:
        raise ValueError("Held control names must be non-empty strings")
    for name, delay in (
        ("start_delay_ms", start_delay_ms),
        ("release_delay_ms", release_delay_ms),
    ):
        if isinstance(delay, bool) or not isinstance(delay, int) or delay < 0:
            raise ValueError(f"{name} must be a non-negative integer")


@dataclass(frozen=True, slots=True)
class MotorControlSpec:
    """Describes a motor control surface exposed by a controller."""

    key: str
    translation_key: str
    open_fn: MotorCommandCallable
    close_fn: MotorCommandCallable
    stop_fn: MotorCommandCallable
    position_key: str | None = None
    max_angle: float = 68
    scheduler_resource: str | None = None
    hold: ControllerMotorHoldSpec | None = field(default=None, kw_only=True)
    # What this motor's STOP halts when it has no hold spec: "side" when its
    # stop is the controller's side-wide STOP. A hold spec states its own scope.
    stop_scope: Literal["motor", "side"] | None = field(default=None, kw_only=True)
    # A controller can gate an already registered direction control.
    available_fn: Callable[[BedController], bool] | None = field(default=None, kw_only=True)
    # A negotiated control must have a live held-command route.
    requires_live_connection: bool = field(default=False, kw_only=True)
    # Allow an idle cover to connect on demand unless its last writer was incompatible.
    reconnect_direction_state: StateKey[bool] | None = field(default=None, kw_only=True)
    # A nonempty cleanup marker keeps STOP callable after direction controls go offline.
    stop_only_state: AnyStateKey | None = field(default=None, kw_only=True)
    # "opening", "closing" or "stopped" as the bed reports it, whoever started the motor.
    motion_state: StateKey[str | None] | None = field(default=None, kw_only=True)
    # The end of travel the motor rests at: closed, open, or None for in between.
    closed_state: StateKey[bool | None] | None = field(default=None, kw_only=True)
    # Refresh the cover when this motor reports position outside a cover action.
    reports_position: bool = field(default=False, kw_only=True)
    icon: str | None = field(default=None, kw_only=True)
    # The Richmat codes that raise and lower it, which decide its name on some remotes (``KeyNames``).
    key_codes: tuple[int | None, int | None] | None = field(default=None, kw_only=True)
    # Fills a translated name template, e.g. ``{number}``. Such motors share one
    # translation key, so the card tells them apart by ``key``.
    translation_placeholders: Mapping[str, str] | None = field(default=None, kw_only=True)
    # The app draws no Down button for this motor, so close_fn is never offered.
    opens_only: bool = field(default=False, kw_only=True)
    # One press runs until STOP or the end of travel, or is a single step. The card
    # presses once and neither repeats it nor stops the motor on release.
    single_press: bool = field(default=False, kw_only=True)
    # A two-link pair may only operate this motor through the parent.
    combined_only: bool = field(default=False, kw_only=True)
    # Logical sides drive the same physical actuator on a single receiver.
    shared_across_sides: bool = field(default=False, kw_only=True)
    # False for a motor the app does not draw on this model: new setups start without it.
    entity_registry_enabled_default: bool = field(default=True, kw_only=True)
    # Timed move (up, duration in ms) when the motor owns timing and release.
    timed_move_fn: Callable[[BedController, bool, int], Coroutine[Any, Any, None]] | None = field(
        default=None, kw_only=True
    )


# Units a position slider can be scaled in.
POSITION_UNIT_PERCENT: Final = "%"
POSITION_UNIT_DEGREES: Final = "°"


@dataclass(frozen=True, slots=True)
class PositionNumberSpec:
    """Describes a position slider the controller exposes.

    Distinct from MotorControlSpec, which is about *movement* (and drives the
    cover entities): this describes a numeric position the bed can be told to
    seek. Values are fully resolved by the controller -- ``native_max_value``
    already accounts for the user's angle calibration where that applies -- so
    the number platform renders these without knowing any bed types.

    ``key`` names the entity while ``position_key`` names the axis to read from
    ``coordinator.position_data``; they differ on beds whose remote labels a
    motor differently from the axis its firmware reports (e.g. Keeson exposes
    "head" but reports it as "back").
    """

    key: str
    translation_key: str
    position_key: str
    icon: str
    native_max_value: float
    native_unit_of_measurement: str
    open_fn: MotorCommandCallable
    close_fn: MotorCommandCallable
    stop_fn: MotorCommandCallable
    # The motor (its cover's translation key) the slider sits with in the card.
    motor: str = field(kw_only=True)
    native_step: int = field(default=1, kw_only=True)


@dataclass(frozen=True, slots=True)
class ControllerStateSensorSpec:
    """Describe a sensor backed by coordinator controller state.

    Diagnostic unless the spec says otherwise; a unit implies a measurement.
    """

    key: str
    translation_key: str
    state_key: AnyStateKey
    icon: str
    native_unit_of_measurement: str | None = None
    attribute_keys: tuple[AnyStateKey, ...] = ()
    # Hidden unless the controller opts a user-facing value in explicitly.
    entity_registry_enabled_default: bool = False
    suggested_display_precision: int | None = None
    # Controller state is diagnostic; the card shows only what a spec places.
    card: CardPlacement = field(default=CARD_HIDDEN, kw_only=True)
    state_class: SensorStateClass | None = field(default=None, kw_only=True)
    entity_category: EntityCategory | None = field(default=EntityCategory.DIAGNOSTIC, kw_only=True)
    # A timestamp reading publishes an aware datetime.
    device_class: SensorDeviceClass | None = field(default=None, kw_only=True)


# A standing desk's height. Always cm, whichever unit the desk reports in: Home
# Assistant converts a distance to the unit the user wants.
DESK_HEIGHT_SENSOR: Final = ControllerStateSensorSpec(
    "desk_height",
    "desk_height",
    DESK_HEIGHT,
    "mdi:desk",
    native_unit_of_measurement=UnitOfLength.CENTIMETERS,
    entity_registry_enabled_default=True,
    suggested_display_precision=1,
    card=CARD_UTILITY,
    entity_category=None,
    device_class=SensorDeviceClass.DISTANCE,
)


@dataclass(frozen=True, slots=True)
class ControllerStateBinarySensorSpec:
    """Describe a binary sensor backed by coordinator controller state."""

    key: str
    translation_key: str
    state_key: AnyStateKey
    icon: str | None
    attribute_keys: tuple[AnyStateKey, ...] = ()
    # Hidden unless the controller opts a user-facing value in explicitly.
    entity_registry_enabled_default: bool = False
    card: CardPlacement = field(default=CARD_HIDDEN, kw_only=True)
    device_class: BinarySensorDeviceClass | None = field(default=None, kw_only=True)
    entity_category: EntityCategory | None = field(default=EntityCategory.DIAGNOSTIC, kw_only=True)


# Sleep-monitor readings: one shape and one name on every bed. ``side`` names a
# per-side reading ("Left heart rate"); a sensor for one sleeper has none.
type SleepSide = Literal["left", "right"] | None
type SleepRate = Literal["heart_rate", "breathing_rate"]
type SleepFlag = Literal["bed_presence", "snoring", "body_movement"]
type SleepShare = Literal["sleep_score", "deep_sleep", "light_sleep", "tossing"]

_SLEEP_RATES: Final[dict[str, tuple[str, str]]] = {
    "heart_rate": ("mdi:heart-pulse", "bpm"),
    "breathing_rate": ("mdi:lungs", "breaths/min"),
}
_SLEEP_FLAGS: Final[dict[str, BinarySensorDeviceClass]] = {
    "bed_presence": BinarySensorDeviceClass.OCCUPANCY,
    "snoring": BinarySensorDeviceClass.SOUND,
    "body_movement": BinarySensorDeviceClass.MOTION,
}
_SLEEP_SHARES: Final[dict[str, str]] = {
    "sleep_score": "mdi:sleep",
    "deep_sleep": "mdi:weather-night",
    "light_sleep": "mdi:weather-partly-cloudy",
    "tossing": "mdi:rotate-3d-variant",
}


def sleep_rate_value(value: object) -> int | None:
    """A rate the app displays as text ("72", "72.0", "0x48") in whole per-minute units.

    The apps show whole beats and breaths per minute, so a fraction rounds. The
    app's "--", an empty or unparsable text, a negative or non-finite value is
    unknown.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        text = value.strip()
        try:
            number = (
                float(int(text, 0)) if text.lower().lstrip("+-").startswith("0x") else float(text)
            )
        except ValueError:
            return None
    elif isinstance(value, (int, float)):
        number = float(value)
    else:
        return None
    if not math.isfinite(number) or number < 0:
        return None
    return round(number)


def _sleep_translation_key(kind: str, side: SleepSide) -> str:
    return kind if side is None else f"{kind}_{side}"


def sleep_rate_sensor_spec(
    kind: SleepRate,
    key: str,
    state_key: StateKey[int | None],
    side: SleepSide = None,
    *,
    has_unit: bool = True,
    attribute_keys: tuple[AnyStateKey, ...] = (),
) -> ControllerStateSensorSpec:
    """A dashboard heart or breathing rate; unknown (``None``) while nobody is in bed.

    ``has_unit`` is False where the bed's unit is unproven.
    """
    icon, unit = _SLEEP_RATES[kind]
    return ControllerStateSensorSpec(
        key,
        _sleep_translation_key(kind, side),
        state_key,
        icon,
        native_unit_of_measurement=unit if has_unit else None,
        attribute_keys=attribute_keys,
        entity_registry_enabled_default=True,
        card=CARD_UTILITY,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=None,
    )


def sleep_flag_binary_sensor_spec(
    kind: SleepFlag,
    key: str,
    state_key: StateKey[bool | None],
    side: SleepSide = None,
    *,
    attribute_keys: tuple[AnyStateKey, ...] = (),
) -> ControllerStateBinarySensorSpec:
    """A dashboard in-bed, snoring or body-movement reading."""
    return ControllerStateBinarySensorSpec(
        key,
        _sleep_translation_key(kind, side),
        state_key,
        None,
        attribute_keys=attribute_keys,
        entity_registry_enabled_default=True,
        card=CARD_UTILITY,
        device_class=_SLEEP_FLAGS[kind],
        entity_category=None,
    )


def sleep_share_sensor_spec(
    kind: SleepShare,
    key: str,
    state_key: StateKey[int | None],
    side: SleepSide = None,
    *,
    attribute_keys: tuple[AnyStateKey, ...] = (),
) -> ControllerStateSensorSpec:
    """A dashboard figure for one night in percent; unknown (``None``) without data."""
    return ControllerStateSensorSpec(
        key,
        _sleep_translation_key(kind, side),
        state_key,
        _SLEEP_SHARES[kind],
        native_unit_of_measurement=PERCENTAGE,
        attribute_keys=attribute_keys,
        entity_registry_enabled_default=True,
        card=CARD_UTILITY,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=None,
    )


type SleepNight = Literal[
    "bedtime", "sleep_start", "sleep_end", "getting_up_time",
    "sleep_duration", "total_time_in_bed", "time_to_fall_asleep", "time_to_rem_sleep",
    "deep_sleep_time", "moderate_sleep_time", "light_sleep_time", "rem_sleep_time", "awake_time",
    "sleep_efficiency", "times_awake", "times_out_of_bed", "night_body_movements",
    "snoring_minutes",
    "average_heart_rate", "average_breathing_rate", "heart_rate_variability", "fatigue",
]
_CLOCK: Final = (SensorDeviceClass.TIMESTAMP, None)
_MINUTES: Final = (SensorDeviceClass.DURATION, UnitOfTime.MINUTES)
# Icon, device class and unit of one figure about a finished night.
_SLEEP_NIGHTS: Final[
    dict[SleepNight, tuple[str, tuple[SensorDeviceClass | None, str | None]]]
] = {
    "bedtime": ("mdi:bed-clock", _CLOCK),
    "sleep_start": ("mdi:sleep", _CLOCK),
    "sleep_end": ("mdi:weather-sunset-up", _CLOCK),
    "getting_up_time": ("mdi:exit-run", _CLOCK),
    "sleep_duration": ("mdi:sleep", _MINUTES),
    "total_time_in_bed": ("mdi:bed-clock", _MINUTES),
    "time_to_fall_asleep": ("mdi:timer-sand", _MINUTES),
    "time_to_rem_sleep": ("mdi:timer-sand", _MINUTES),
    "deep_sleep_time": ("mdi:weather-night", _MINUTES),
    "moderate_sleep_time": ("mdi:weather-night-partly-cloudy", _MINUTES),
    "light_sleep_time": ("mdi:weather-partly-cloudy", _MINUTES),
    "rem_sleep_time": ("mdi:eye-outline", _MINUTES),
    "awake_time": ("mdi:eye", _MINUTES),
    "sleep_efficiency": ("mdi:percent", (None, PERCENTAGE)),
    "times_awake": ("mdi:counter", (None, None)),
    "times_out_of_bed": ("mdi:counter", (None, None)),
    "snoring_minutes": ("mdi:sleep", _MINUTES),
    "night_body_movements": ("mdi:motion-sensor", (None, None)),
    "average_heart_rate": ("mdi:heart-pulse", (None, "bpm")),
    "average_breathing_rate": ("mdi:lungs", (None, "breaths/min")),
    "heart_rate_variability": ("mdi:heart-flash", (None, UnitOfTime.MILLISECONDS)),
    "fatigue": ("mdi:battery-low", (None, None)),
}


def sleep_night_sensor_spec(
    kind: SleepNight,
    key: str,
    state_key: AnyStateKey,
    side: SleepSide = None,
    *,
    attribute_keys: tuple[AnyStateKey, ...] = (),
    enabled: bool = True,
) -> ControllerStateSensorSpec:
    """One figure of a finished night's report: a time, whole minutes or a count."""
    icon, (device_class, unit) = _SLEEP_NIGHTS[kind]
    return ControllerStateSensorSpec(
        key,
        _sleep_translation_key(kind, side),
        state_key,
        icon,
        native_unit_of_measurement=unit,
        attribute_keys=attribute_keys,
        # The bed card shows a night's score; the details are for dashboards.
        entity_registry_enabled_default=enabled,
        state_class=(
            None if device_class is SensorDeviceClass.TIMESTAMP else SensorStateClass.MEASUREMENT
        ),
        entity_category=None,
        device_class=device_class,
    )


def massage_timer_sensor_spec(
    key: str,
    translation_key: str,
    state_key: AnyStateKey,
    *,
    card: CardPlacement = CARD_HIDDEN,
    attribute_keys: tuple[AnyStateKey, ...] = (),
) -> ControllerStateSensorSpec:
    """A massage timer as a duration in minutes on the dashboard.

    Publish minutes, never an index: a bed whose index has no proven duration
    keeps its own spec, named as a step.
    """
    return ControllerStateSensorSpec(
        key,
        translation_key,
        state_key,
        "mdi:timer-outline",
        native_unit_of_measurement="min",
        attribute_keys=attribute_keys,
        entity_registry_enabled_default=True,
        card=card,
        entity_category=None,
        device_class=SensorDeviceClass.DURATION,
    )


# Movement commands for the four standard position axes, so controllers can
# build sliders without restating the lambdas.
POSITION_AXIS_COMMANDS: Final[
    dict[str, tuple[MotorCommandCallable, MotorCommandCallable, MotorCommandCallable]]
] = {
    "back": (
        lambda ctrl: ctrl.move_back_up(),
        lambda ctrl: ctrl.move_back_down(),
        lambda ctrl: ctrl.move_back_stop(),
    ),
    "legs": (
        lambda ctrl: ctrl.move_legs_up(),
        lambda ctrl: ctrl.move_legs_down(),
        lambda ctrl: ctrl.move_legs_stop(),
    ),
    "head": (
        lambda ctrl: ctrl.move_head_up(),
        lambda ctrl: ctrl.move_head_down(),
        lambda ctrl: ctrl.move_head_stop(),
    ),
    "feet": (
        lambda ctrl: ctrl.move_feet_up(),
        lambda ctrl: ctrl.move_feet_down(),
        lambda ctrl: ctrl.move_feet_stop(),
    ),
    "lumbar": (
        lambda ctrl: ctrl.move_lumbar_up(),
        lambda ctrl: ctrl.move_lumbar_down(),
        lambda ctrl: ctrl.move_lumbar_stop(),
    ),
    "pillow": (
        lambda ctrl: ctrl.move_pillow_up(),
        lambda ctrl: ctrl.move_pillow_down(),
        lambda ctrl: ctrl.move_pillow_stop(),
    ),
    "tilt": (
        lambda ctrl: ctrl.move_tilt_up(),
        lambda ctrl: ctrl.move_tilt_down(),
        lambda ctrl: ctrl.move_tilt_stop(),
    ),
}

POSITION_AXIS_ICONS: Final[dict[str, str]] = {
    "back": "mdi:human-handsup",
    "legs": "mdi:human-handsdown",
    "head": "mdi:head",
    "feet": "mdi:foot-print",
    "lumbar": "mdi:human-handsup",
    "pillow": "mdi:pillow",
}


def build_position_number_spec(
    axis: str,
    *,
    max_value: float,
    unit: str,
    step: int = 1,
    position_key: str | None = None,
    key: str | None = None,
    icon: str | None = None,
) -> PositionNumberSpec:
    """Build a slider for ``axis`` using that axis's standard commands and icon.

    ``position_key`` defaults to ``axis``; override it when the firmware reports
    the axis under a different name. ``key`` defaults to ``f"{axis}_position"``.
    """
    open_fn, close_fn, stop_fn = POSITION_AXIS_COMMANDS[axis]
    entity_key = key or f"{axis}_position"
    return PositionNumberSpec(
        key=entity_key,
        translation_key=entity_key,
        position_key=position_key or axis,
        icon=icon or POSITION_AXIS_ICONS.get(axis, "mdi:bed-outline"),
        native_max_value=max_value,
        native_unit_of_measurement=unit,
        open_fn=open_fn,
        close_fn=close_fn,
        stop_fn=stop_fn,
        motor=axis,
        native_step=step,
    )
