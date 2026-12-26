"""The apps' SMART BED: motors, positions, presets, massage and the night light."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.util.hass_dict import HassKey

from ...card import (
    CARD_MASSAGE,
    CARD_MASSAGE_TIMER,
    CARD_UTILITY,
    CardPlacement,
    CardRole,
    CardSection,
)
from ...codec import zleep as codec
from ...codec.zleep import Property
from ...const import DOMAIN
from ...errors import invalid
from ...execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import zleep as app
from ...profiles.zleep import Feature
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import require_controller
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
    sleep_rate_sensor_spec,
    sleep_rate_value,
)
from . import state
from .controller import ZleepController
from .link import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController

# A started axis moves until its stop message arrives. The stops a lost link left
# unsent are kept by address, since a reconnect or reload builds a new controller.
_OWED_STOPS: HassKey[dict[str, set[str]]] = HassKey(f"{DOMAIN}_zleep_owed_stops")

_STOP_TRIES: Final = 5

_TIMER_OPTIONS: Final = tuple(f"{minutes} min" for minutes in range(1, 31))
# Every other preset has a shared button.
_EXTRA_PRESETS: Final = {
    "sleep": "Sleep", "leisure": "Leisure", "get_up": "Assisted stand",
    "gaming": "Gaming", "sleep_aid": "Sleep assist", "yoga": "Yoga",
}
_LIGHT_TIMER_CARD: Final = CardPlacement(CardSection.LIGHTING, CardRole.TIMER_MINUTES)


def _bed(controller: BedController) -> ZleepBedController:
    return require_controller(controller, ZleepBedController)


class ZleepBedController(ZleepController):
    """The motor bed."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        source: app.App,
        profile: app.Profile,
        stored: Mapping[str, Any] | None,
    ) -> None:
        super().__init__(coordinator, source, profile, stored)
        self._owed = coordinator.hass.data.setdefault(_OWED_STOPS, {}).setdefault(
            coordinator.address.upper(), set()
        )
        names = {value: name for name, value in source.presets.items()}
        self._on(
            app.PRESET,
            lambda value: self.forward_controller_state_updates(state.PRESET(names.get(value))),
        )
        self._on(app.LUMBAR_FITTED, lambda value: self._fits(Feature.LUMBAR, value))
        self._on(app.MASSAGE_FITTED, lambda value: self._fits(Feature.MASSAGE, value))
        for axis, field in app.POSITION.items():
            self._on(field, lambda value, a=axis: self._show_position(a, value))
        self._show(app.LIGHT_ON, UNDER_BED_LIGHTS_ON if source.switches_light else state.LIGHT_ON)
        self._show(app.LIGHT_MINUTES, state.LIGHT_MINUTES)
        for zone, massage in app.MASSAGE.items():
            self._show(massage.on, state.MASSAGE_ON[zone], live=True)
            self._show(massage.intensity, state.MASSAGE_LEVEL[zone, "intensity"])
            self._on(massage.minutes, lambda value, z=zone: self.forward_controller_state_updates(
                state.MASSAGE_TIMER[z](f"{value} min")
            ))
            # The app labels frequencies 0 to 3 as 1 to 4.
            self._on(massage.frequency, lambda value, z=zone: self.forward_controller_state_updates(
                state.MASSAGE_LEVEL[z, "frequency"](value + 1)
            ))
        for side, rates in app.BED_RATES.items():
            for field, key in zip(rates, (state.HEART[side], state.BREATH[side]), strict=True):
                self._on(field, lambda value, k=key: self.forward_controller_state_updates(
                    k(sleep_rate_value(value) or None)
                ))
                self._live_keys.append(key)

    # --- Motors ----------------------------------------------------------------

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def axes(self) -> tuple[str, ...]:
        return tuple(
            axis for axis in app.AXES if axis != "lumbar" or Feature.LUMBAR in self.features
        )

    @property
    def supports_motor_control(self) -> bool:
        return True

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def has_lumbar_support(self) -> bool:
        return Feature.LUMBAR in self.features

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis, axis,
                lambda c, a=axis: _bed(c).tap(a, True),
                lambda c, a=axis: _bed(c).tap(a, False),
                lambda c, a=axis: _bed(c).stop_axes((a,)),
                position_key=axis,
                max_angle=100,
                hold=ControllerMotorHoldSpec(f"{axis}_up", f"{axis}_down", press_hold_ms=None),
                timed_move_fn=lambda c, up, ms, a=axis: _bed(c).hold_control(
                    f"{a}_{'up' if up else 'down'}", ms
                ),
            )
            for axis in self.axes
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{axis}_{way}" for axis in self.axes for way in ("up", "down"))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Start an axis once, then stop it when the hold or its link ends."""
        self.validate_hold_control(control, duration_ms)
        axis, _, way = control.rpartition("_")
        link = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        release_at: float | None = None

        def submitted() -> None:
            nonlocal release_at
            release_at = loop.time() + self.leased_hold_ms(duration_ms) / 1000
            self._owed.add(axis)

        async def release() -> None:
            if release_at is not None:
                await self.stop_axes((axis,))

        async with self.releasing(release):
            await self._write(
                link, codec.control(app.MOVE[axis], app.UP if way == "up" else app.DOWN), cancel,
                on_submit=submitted,
            )
            if release_at is not None:
                try:
                    async with asyncio.timeout_at(release_at):
                        await cancel.wait()
                except TimeoutError:
                    pass

    async def tap(self, axis: str, up: bool) -> None:
        """Move for the configured movement per tap."""
        count, delay = self.motor_pulse_settings()
        duration = min(max(1, count) * max(1, delay), LATCHED_HOLD_CEILING_MS)
        await self.hold_control(f"{axis}_{'up' if up else 'down'}", duration)

    async def stop_axes(self, axes: Iterable[str]) -> None:
        """Send each axis its stop, whatever cancelled the movement."""
        link = self._live()
        axes = tuple(axes)
        self._owed.update(axes)
        for axis in axes:
            await self._stop_axis(link, axis)

    async def async_refresh_auth(self) -> None:
        # This runs before every command and background read. A link that refused
        # a stop and stayed open gets it again, before anything else. One that
        # needs a new handshake first gets it right after that.
        if (link := self._link) is not None and link.ready:
            for axis in tuple(self._owed):
                await self._stop_axis(link, axis)
        await super().async_refresh_auth()

    async def _stop_axis(self, link: Link, axis: str) -> None:
        """Send one stop until the bed takes it or the link ends.

        A refused stop is tried once more, since that is quicker than a new link.
        Then the link is dropped, and the next one sends every owed stop first.
        A link that cannot be closed gets the remaining tries.
        """
        for left in reversed(range(_STOP_TRIES)):
            try:
                await self._write(
                    link, codec.control(app.MOVE[axis], app.STOP), asyncio.Event(),
                    at_once=self.app.stops_at_once,
                    on_write=lambda: self._owed.discard(axis),
                )
                return
            except (BleakError, TimeoutError) as err:
                if left < _STOP_TRIES - 1 or isinstance(err, TimeoutError):
                    await self._drop(link)
                if not left or not self._owns(link) or not link.client.is_connected:
                    raise

    async def stop_notify(self) -> None:
        # A planned disconnect starts here. A pair closes its links without
        # cancelling the hold first, so a moving axis gets its stop now.
        link = self._link
        try:
            if link is not None and self._owns(link) and not self.app.handshake:
                for axis in tuple(self._owed):
                    await self._stop_axis(link, axis)
        finally:
            await super().stop_notify()

    async def stop_all(self) -> None:
        # The app has no single stop. An axis known to be moving goes first.
        await self.stop_axes(sorted(self.axes, key=lambda axis: axis not in self._owed))

    @property
    def owes_stop(self) -> bool:
        return bool(self._owed)

    @property
    def requests_connection_recovery(self) -> bool:
        """Reconnect to a bed whose link dropped before its stop was sent."""
        return self.owes_stop

    async def _authenticate(self, link: Link) -> None:
        await super()._authenticate(link)
        if self._owed:
            await self.stop_axes(tuple(self._owed))

    async def move_back_up(self) -> None:
        await self.tap("back", True)

    async def move_back_down(self) -> None:
        await self.tap("back", False)

    async def move_back_stop(self) -> None:
        await self.stop_axes(("back",))

    async def move_legs_up(self) -> None:
        await self.tap("legs", True)

    async def move_legs_down(self) -> None:
        await self.tap("legs", False)

    async def move_legs_stop(self) -> None:
        await self.stop_axes(("legs",))

    async def move_lumbar_up(self) -> None:
        await self.tap("lumbar", True)

    async def move_lumbar_down(self) -> None:
        await self.tap("lumbar", False)

    async def move_lumbar_stop(self) -> None:
        await self.stop_axes(("lumbar",))

    move_head_up, move_head_down, move_head_stop = move_back_up, move_back_down, move_back_stop
    move_feet_up, move_feet_down, move_feet_stop = move_legs_up, move_legs_down, move_legs_stop

    # --- Positions -------------------------------------------------------------

    def _show_position(self, axis: str, value: int) -> None:
        if self._notify_callback is not None:
            self._notify_callback(axis, float(value))

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(
            build_position_number_spec(axis, max_value=100, unit=POSITION_UNIT_PERCENT)
            for axis in self.axes
        )

    @property
    def supports_direct_position_control(self) -> bool:
        return True

    async def read_positions(self, motor_count: int = 2) -> None:
        await self._ask(self._live(), tuple(app.POSITION[axis].target for axis in self.axes))

    async def set_motor_position(self, motor: str, position: int) -> None:
        axis = {"head": "back", "feet": "legs"}.get(motor, motor)
        if axis not in self.axes:
            raise self.not_supported(motor)
        await self.set_property(app.POSITION[axis].target, min(100, max(0, position)))
        await self.follow_autonomous_move()

    # --- Presets ---------------------------------------------------------------

    @property
    def supports_preset_flat(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY_SAVE)

    @property
    def has_dynamic_buttons(self) -> bool:
        # The firmware version decides which presets the page offers.
        return bool(self.app.later_presets)

    @property
    def presets(self) -> dict[str, int]:
        """What the app's page offers on this bed."""
        later = Feature.LATER_PRESETS in self.features
        return {
            name: value for name, value in self.app.presets.items()
            if later or name not in self.app.later_presets
        }

    @property
    def wake_actions(self) -> Mapping[str, int]:
        return self.presets

    async def recall(self, name: str) -> None:
        if (value := self.presets.get(name)) is None:
            raise self.not_supported(name)
        with self.sent_state(state.PRESET(name)):
            await self.set_property(app.PRESET.target, value)
        await self.follow_autonomous_move()

    async def preset_flat(self) -> None:
        await self.recall("flat")

    async def preset_zero_g(self) -> None:
        await self.recall("zero_g")

    async def preset_anti_snore(self) -> None:
        await self.recall("anti_snore")

    async def preset_tv(self) -> None:
        await self.recall("tv")

    async def preset_reading(self) -> None:
        await self.recall("reading")

    async def preset_memory(self, memory_num: int) -> None:
        self._validate_slot(memory_num)
        await self.recall(f"memory_{memory_num}")

    # A save replaces the stored position, so it asks first.
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        # The save buttons below replace the shared ones, which do not ask.
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        self._validate_slot(memory_num)
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._validate_slot(memory_num)
        await self.set_property(app.MEMORY_SAVE[memory_num - 1], 1)

    def _validate_slot(self, slot: int) -> None:
        if not 1 <= slot <= self.memory_slot_count:
            raise self.not_supported(f"memory preset {slot}")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        presets = (
            catalog_button(
                f"zleep_preset_{name}", label, lambda c, n=name: _bed(c).recall(n),
                kind=Kind.PRESET, invalidates_position=True,
            )
            for name, label in _EXTRA_PRESETS.items()
            if name in self.presets
        )
        saves = (
            save_button(
                f"program_memory_{slot}", f"Save memory {slot}",
                lambda c, s=slot: _bed(c).program_memory(s),
                confirmed_press_fn=lambda c, s=slot: _bed(c).program_memory_confirmed(s),
                requires_confirmation=True, enforce_confirmation=True, cancel_movement=False,
            )
            for slot in range(1, self.memory_slot_count + 1)
        )
        return unique_buttons((*presets, *saves))

    # --- Massage and light -------------------------------------------------------

    @property
    def supports_massage(self) -> bool:
        return Feature.MASSAGE in self.features

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    async def set_massage(self, zone: str, on: bool) -> None:
        with self.sent_state(state.MASSAGE_ON[zone](on)):
            await self.set_property(app.MASSAGE[zone].on.target, on)

    async def set_zone_massage_timer(self, zone: str, option: str) -> None:
        if option not in _TIMER_OPTIONS:
            raise invalid("option_unavailable")
        # The app locks the duration while that zone runs.
        if await self._current(app.MASSAGE[zone].on):
            raise invalid("zleep_massage_running")
        with self.sent_state(state.MASSAGE_TIMER[zone](option)):
            await self.set_property(app.MASSAGE[zone].minutes.target, int(option.split()[0]))

    async def set_massage_level(self, zone: str, name: str, value: int) -> None:
        massage = app.MASSAGE[zone]
        field, level = (
            (massage.frequency, value - 1) if name == "frequency" else (massage.intensity, value)
        )
        with self.sent_state(state.MASSAGE_LEVEL[zone, name](value)):
            await self.set_property(field.target, level)

    @property
    def supports_lights(self) -> bool:
        return self.app.switches_light

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.app.switches_light

    async def lights_on(self) -> None:
        if not self.app.switches_light:
            return await super().lights_on()
        await self._switch_light(True)

    async def lights_off(self) -> None:
        if not self.app.switches_light:
            return await super().lights_off()
        await self._switch_light(False)

    async def _switch_light(self, on: bool) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(on)):
            await self.set_property(app.LIGHT_ON.target, on)

    async def set_light_minutes(self, minutes: int) -> None:
        with self.sent_state(state.LIGHT_MINUTES(minutes)):
            await self.set_property(app.LIGHT_MINUTES.target, minutes)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.supports_massage:
            return ()
        return tuple(
            ControllerSwitchSpec(
                key, key, lambda c, on, z=zone: _bed(c).set_massage(z, on), key,
                icon="mdi:vibrate", card=CARD_MASSAGE, cancel_running=False,
            )
            for zone, key in state.MASSAGE_ON.items()
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.supports_massage:
            return ()
        return tuple(
            ControllerSelectSpec(
                key, key, key, _TIMER_OPTIONS,
                lambda c, option, z=zone: _bed(c).set_zone_massage_timer(z, option),
                available_fn=lambda c, z=zone: _bed(c)._last(app.MASSAGE[z].on) is not True,
                card=CARD_MASSAGE_TIMER, cancel_running=False,
            )
            for zone, key in state.MASSAGE_TIMER.items()
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        light = ControllerNumberSpec(
            state.LIGHT_MINUTES, state.LIGHT_MINUTES, state.LIGHT_MINUTES, 0, 480, 1,
            lambda c, value: _bed(c).set_light_minutes(round(value)),
            native_unit_of_measurement="min", card=_LIGHT_TIMER_CARD, cancel_running=False,
        )
        if not self.supports_massage:
            return (light,)
        ranges = {"frequency": (1, 4), "intensity": (30, 85)}
        return (light, *(
            ControllerNumberSpec(
                key, key, key, *ranges[name], 1,
                lambda c, value, z=zone, n=name: _bed(c).set_massage_level(z, n, round(value)),
                card=CARD_MASSAGE, cancel_running=False,
            )
            for (zone, name), key in state.MASSAGE_LEVEL.items()
        ))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                state.PRESET, state.PRESET, state.PRESET, "mdi:bed",
                entity_registry_enabled_default=True, card=CARD_UTILITY, entity_category=None,
            ),
            # The bed reports these, but the app never shows them for it.
            *(
                replace(spec, entity_registry_enabled_default=False)
                for side in app.BED_RATES
                for spec in (
                    sleep_rate_sensor_spec("heart_rate", state.HEART[side], state.HEART[side], side),
                    sleep_rate_sensor_spec(
                        "breathing_rate", state.BREATH[side], state.BREATH[side], side
                    ),
                )
            ),
            *super().controller_state_sensor_specs,
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if self.app.switches_light:
            return ()
        return (
            ControllerStateBinarySensorSpec(
                state.LIGHT_ON, state.LIGHT_ON, state.LIGHT_ON, "mdi:lightbulb-night",
                entity_registry_enabled_default=True,
                card=CardPlacement(CardSection.LIGHTING, CardRole.STATE), entity_category=None,
            ),
        )

    @property
    def _gates(self) -> tuple[Property, ...]:
        return (*super()._gates, app.INFO["firmware"]) if self.app.later_presets else super()._gates

    def _show_info(self, name: str, value: str) -> None:
        super()._show_info(name, value)
        if name == "firmware" and self.app.later_presets:
            revision = codec.firmware_revision(value)
            self._fits(
                Feature.LATER_PRESETS,
                revision is not None and revision >= app.LATER_PRESETS_REVISION,
            )

    def _queue_refresh(self, link: Link) -> None:
        """Read nothing again: the app reads this product once, and it reports its changes."""
