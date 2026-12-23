"""The apps' air mattresses and air pillows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Final

from homeassistant.const import EntityCategory

from ...card import CARD_FIRMNESS, CARD_LIGHT_LEVEL, CARD_PRESETS, CARD_UTILITY
from ...codec import zleep as codec
from ...codec.zleep import Property
from ...errors import invalid
from ...profiles import zleep as app
from ...profiles.zleep import Feature, Side
from ..base import require_controller
from ..catalog_buttons import save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    ControllerTemperatureSpec,
)
from . import state
from .controller import ZleepController
from .link import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController

_HEAT: Final[dict[Side, Feature]] = {"left": Feature.LEFT_HEAT, "right": Feature.RIGHT_HEAT}


def _comfort(controller: BedController) -> ZleepComfortController:
    return require_controller(controller, ZleepComfortController)


def _mattress(controller: BedController) -> ZleepMattressController:
    return require_controller(controller, ZleepMattressController)


def _pillow(controller: BedController) -> ZleepPillowController:
    return require_controller(controller, ZleepPillowController)


class ZleepComfortController(ZleepController):
    """What mattresses and pillows share."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        source: app.App,
        profile: app.Profile,
        stored: Mapping[str, Any] | None,
    ) -> None:
        super().__init__(coordinator, source, profile, stored)
        if source.tunes:
            for name, field in profile.tuning.items():
                self._on(field, lambda value, n=name: self._show_tuning(n, value))

    @property
    def _gates(self) -> tuple[Property, ...]:
        if not self.app.tunes:
            return super()._gates
        return (*super()._gates, *(field.target for field in self.profile.tuning.values()))

    def _show_tuning(self, name: str, value: int) -> None:
        self._fits(Feature.TUNING, True)
        self.forward_controller_state_updates(state.TUNING[name](value))

    async def set_tuning(self, name: str, value: int) -> None:
        with self.sent_state(state.TUNING[name](value)):
            await self.set_property(self.profile.tuning[name].target, value)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if Feature.TUNING not in self.features:
            return ()
        return tuple(
            ControllerNumberSpec(
                key, key, key, 0, 100, 1,
                lambda c, value, n=name: _comfort(c).set_tuning(n, round(value)),
                cancel_running=False, entity_category=EntityCategory.CONFIG,
                # The app keeps these on a service page and gives no unit.
                entity_registry_enabled_default=False,
            )
            for name, key in state.TUNING.items()
        )

    async def set_large_adjustments(self, on: bool) -> None:
        field = self.profile.large_adjustments
        assert field is not None
        with self.sent_state(state.LARGE_ADJUSTMENTS(on)):
            await self.set_property(field.target, on)

    async def _run(self, siid: int, aiid: int) -> None:
        await self.write_command(codec.action(siid, aiid))

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if Feature.LARGE_ADJUSTMENTS not in self.features:
            return ()
        key = state.LARGE_ADJUSTMENTS
        return (
            ControllerSwitchSpec(
                key, key, lambda c, on: _comfort(c).set_large_adjustments(on), key,
                icon="mdi:arrow-expand-vertical", cancel_running=False,
                entity_category=EntityCategory.CONFIG,
            ),
        )


class ZleepMattressController(ZleepComfortController):
    """AI MATTRESS A12, A8 and A6."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        source: app.App,
        profile: app.Profile,
        stored: Mapping[str, Any] | None,
    ) -> None:
        super().__init__(coordinator, source, profile, stored)
        for side in profile.sides:
            parts = app.MATTRESS[side]
            for zone, level, target in zip(app.ZONES, parts.firmness, parts.target, strict=True):
                if zone in profile.zones:
                    self._show(level, state.FIRMNESS[side, zone])
                    self._show(target, state.TARGET[side, zone])
            self._on(parts.mode, lambda value, s=side: self._report_mode(s, value))
            for field in (parts.yoga, parts.traction):
                self._on(field, lambda _value, s=side: self._show_mode(s))
            self._show(parts.snore, state.SNORE[side])
            self._on(parts.temperature, lambda value, s=side: self._show_temperature(s, value))
            self._live_keys.append(state.HEAT_NOW[side])
            self._on(parts.heat, lambda value, s=side: self.forward_controller_state_updates(
                state.HEAT_ON[s](value > 0), state.HEAT_TARGET[s](float(value) or None)
            ))

    # --- Reports -----------------------------------------------------------

    def _modes(self) -> tuple[str, ...]:
        """The app's modes, with each yoga and traction setting as its own."""
        return (
            "ai", "manual",
            *(f"yoga_{name}" for name in app.YOGA_MODES),
            *(f"traction_{zone}" for zone in self.profile.zones),
        )

    def _report_mode(self, side: Side, mode: int) -> None:
        # A report names the mode alone, so the next read asks which setting it runs.
        if mode in (app.YOGA, app.TRACTION):
            parts = app.MATTRESS[side]
            setting = (parts.yoga if mode == app.YOGA else parts.traction).target
            if (setting,) not in self._pending:
                self._pending.append((setting,))
        self._show_mode(side)

    def _show_mode(self, side: Side) -> None:
        parts = app.MATTRESS[side]
        mode = self._last(parts.mode)
        name = None
        if mode in (app.MANUAL, app.AI):
            name = "ai" if mode == app.AI else "manual"
        elif mode is not None:
            field, prefix, names = (
                (parts.yoga, "yoga", app.YOGA_MODES) if mode == app.YOGA
                else (parts.traction, "traction", app.ZONES)
            )
            if (setting := self._last(field)) is not None and setting >= 0:
                name = f"{prefix}_{names[setting]}"
        self.forward_controller_state_updates(
            state.MODE[side](name if name in self._modes() else None)
        )

    def _show_temperature(self, side: Side, value: int) -> None:
        # The app offers leg heating only on a side that reports a temperature.
        if value > 0:
            self._fits(_HEAT[side], True)
        self.forward_controller_state_updates(
            state.HEAT_NOW[side](float(value) if value > 0 else None)
        )

    def _queue_refresh(self, link: Link) -> None:
        super()._queue_refresh(link)
        if self.app.stale_s is not None:
            return
        for side in self.profile.sides:
            if _HEAT[side] in self.features:
                parts = app.MATTRESS[side]
                self._queue(link, (parts.temperature.target, parts.heat.target))

    # --- Commands ------------------------------------------------------------

    async def set_firmness(self, side: Side, zone: str, level: int) -> None:
        parts = app.MATTRESS[side]
        with self.sent_state(state.TARGET[side, zone](level)):
            await self.set_property(parts.target[app.ZONES.index(zone)].target, level)
        # A zone level ends any automatic mode.
        await self._set_mode(side, app.MANUAL, "manual")

    async def _set_mode(self, side: Side, mode: int, name: str) -> None:
        with self.sent_state(state.MODE[side](name)):
            await self.set_property(app.MATTRESS[side].mode.target, mode)

    async def set_mode(self, side: Side, option: str) -> None:
        if option not in self._modes():
            raise invalid("option_unavailable")
        parts = app.MATTRESS[side]
        kind, _, setting = option.partition("_")
        if not setting:
            await self._set_mode(side, app.AI if kind == "ai" else app.MANUAL, option)
            return
        # The setting goes first, then the mode that uses it.
        field, mode, names = (
            (parts.yoga, app.YOGA, app.YOGA_MODES) if kind == "yoga"
            else (parts.traction, app.TRACTION, app.ZONES)
        )
        with self.sent_state(state.MODE[side](option)):
            await self.set_property(field.target, names.index(setting))
            await self.set_property(parts.mode.target, mode)

    async def set_snore(self, side: Side, on: bool) -> None:
        with self.sent_state(state.SNORE[side](on)):
            await self.set_property(app.MATTRESS[side].snore.target, on)

    async def set_heat(self, side: Side, on: bool | None, target: float | None) -> None:
        parts = app.MATTRESS[side]
        if (await self._current(parts.temperature) or 0) <= 0:
            raise invalid("zleep_no_heating")
        low, high = app.HEAT_RANGE
        # Switching on without a temperature asks for one degree, as in the app.
        level = 0 if on is False else min(high, max(low, round(target or low)))
        with self.sent_state(
            state.HEAT_ON[side](level > 0), state.HEAT_TARGET[side](float(level) or None)
        ):
            await self.set_property(parts.heat.target, level)

    async def save_target(self, side: Side) -> None:
        """Keep the current levels as the AI mode's own, then return to it."""
        await self._run(app.MATTRESS_SAVE_SERVICE, app.MATTRESS[side].save_action)
        await self._set_mode(side, app.AI, "ai")

    # --- Entities --------------------------------------------------------------

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key, key, key, *app.FIRMNESS, 1,
                lambda c, value, s=side, z=zone: _mattress(c).set_firmness(s, z, round(value)),
                # Queue settings: replacing one could drop another zone's change.
                cancel_running=False, card=CARD_FIRMNESS,
            )
            for side in self.profile.sides
            for zone in self.profile.zones
            if (key := state.TARGET[side, zone])
        ) + super().controller_number_specs

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            ControllerSelectSpec(
                key, key, key, self._modes(),
                lambda c, option, s=side: _mattress(c).set_mode(s, option),
                cancel_running=False, card=CARD_FIRMNESS,
            )
            for side in self.profile.sides
            if (key := state.MODE[side])
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            *(
                ControllerSwitchSpec(
                    key, key, lambda c, on, s=side: _mattress(c).set_snore(s, on), key,
                    icon="mdi:sleep", cancel_running=False,
                )
                for side in self.profile.sides
                if (key := state.SNORE[side])
            ),
            *super().controller_switch_specs,
        )

    @property
    def controller_temperature_specs(self) -> tuple[ControllerTemperatureSpec, ...]:
        return tuple(
            ControllerTemperatureSpec(
                state.HEAT_ON[side], state.HEAT_ON[side], state.HEAT_NOW[side],
                state.HEAT_TARGET[side], *app.HEAT_RANGE, 1,
                lambda c, on, target, s=side: _mattress(c).set_heat(s, on, target),
                heating_only=True,
            )
            for side in self.profile.sides
            if _HEAT[side] in self.features
        )

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        """Heating whose temperature now reads zero or less."""
        return tuple(
            state.HEAT_ON[side]
            for side in self.profile.sides
            if (value := self._last(app.MATTRESS[side].temperature)) is not None and value <= 0
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return super().controller_button_specs + tuple(
            save_button(
                f"zleep_{side}_save_firmness", f"Save {side} custom firmness",
                lambda c, s=side: _mattress(c).save_target(s), enforce_confirmation=True,
                confirmed_press_fn=lambda c, s=side: _mattress(c).save_target(s),
            )
            for side in self.profile.sides
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            *super().controller_state_sensor_specs,
            *(
                ControllerStateSensorSpec(key, key, key, "mdi:gauge")
                for side in self.profile.sides
                for zone in self.profile.zones
                if (key := state.FIRMNESS[side, zone])
            ),
        )


class ZleepPillowController(ZleepComfortController):
    """AI PILLOW and AI PILLOW 2, which share one page."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        source: app.App,
        profile: app.Profile,
        stored: Mapping[str, Any] | None,
    ) -> None:
        super().__init__(coordinator, source, profile, stored)
        for bag in app.BAGS:
            self._show(app.BAG_LEVEL[bag], state.BAG_LEVEL[bag])
            self._show(app.BAG_TARGET[bag], state.BAG_TARGET[bag])
        self._on(app.PILLOW_MODE, lambda value: self.forward_controller_state_updates(
            state.PILLOW_MODE(app.PILLOW_MODES[value]) if value >= 0 else state.PILLOW_MODE(None)
        ))
        self._show(app.PILLOW_SNORE, state.PILLOW_SNORE)
        self._on(app.LED, self._show_led)

    def _show_led(self, value: int) -> None:
        self._fits(Feature.LED, True)
        self.forward_controller_state_updates(state.LED(value))

    async def set_bag(self, bag: str, height: int) -> None:
        with self.sent_state(state.BAG_TARGET[bag](height)):
            await self.set_property(app.BAG_TARGET[bag].target, height)
        # A bag height ends any automatic mode.
        await self.set_mode("manual")

    async def set_mode(self, option: str) -> None:
        with self.sent_state(state.PILLOW_MODE(option)):
            await self.set_property(app.PILLOW_MODE.target, app.PILLOW_MODES.index(option))

    async def set_height(self, name: str) -> None:
        """Set all three bags, save them as the pillow's own and return to AI control."""
        height = app.HEIGHTS[name]
        for bag in app.BAGS:
            with self.sent_state(state.BAG_TARGET[bag](height)):
                await self.set_property(app.BAG_TARGET[bag].target, height)
        await self.save_target()

    async def save_target(self) -> None:
        await self._run(app.PILLOW_SAVE_SERVICE, 1)
        await self.set_mode("ai")

    async def set_snore(self, on: bool) -> None:
        if (
            self.app.snore_needs_monitor
            and await self._current(self.profile.sleep[None].monitor) != 1
        ):
            raise invalid("zleep_no_sleep_monitor")
        with self.sent_state(state.PILLOW_SNORE(on)):
            await self.set_property(app.PILLOW_SNORE.target, on)

    async def set_led(self, level: int) -> None:
        with self.sent_state(state.LED(level)):
            await self.set_property(app.LED.target, level)

    def _monitor_missing(self) -> bool:
        monitor = self._last(self.profile.sleep[None].monitor)
        return self.app.snore_needs_monitor and monitor is not None and monitor != 1

    # --- Entities --------------------------------------------------------------

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        bags = tuple(
            ControllerNumberSpec(
                key, key, key, *app.BAG_RANGE, 1,
                lambda c, value, b=bag: _pillow(c).set_bag(b, round(value)),
                cancel_running=False, card=CARD_FIRMNESS,
            )
            for bag, key in state.BAG_TARGET.items()
        ) + super().controller_number_specs
        if Feature.LED not in self.features:
            return bags
        return (*bags, ControllerNumberSpec(
            state.LED, state.LED, state.LED, 0, 100, 1,
            lambda c, value: _pillow(c).set_led(round(value)),
            native_unit_of_measurement="%", card=CARD_LIGHT_LEVEL, cancel_running=False,
        ))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        key = state.PILLOW_MODE
        return (
            ControllerSelectSpec(
                key, key, key, app.PILLOW_MODES, lambda c, option: _pillow(c).set_mode(option),
                cancel_running=False, card=CARD_FIRMNESS,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        key = state.PILLOW_SNORE
        return (
            ControllerSwitchSpec(
                key, key, lambda c, on: _pillow(c).set_snore(on), key, icon="mdi:sleep",
                # ZLEEP AI offers this only while the pillow's sleep monitor works.
                available_fn=lambda c: not _pillow(c)._monitor_missing(), cancel_running=False,
                card=CARD_UTILITY,
            ),
            *super().controller_switch_specs,
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            *(
                ControllerButtonSpec(
                    key, f"{name.capitalize()} height", lambda c, n=name: _pillow(c).set_height(n),
                    "mdi:arrow-up-down", translation_key=key, card=CARD_PRESETS,
                    # It also replaces the pillow's saved height.
                    requires_confirmation=True, enforce_confirmation=True,
                )
                for name in app.HEIGHTS
                if (key := f"zleep_pillow_height_{name}")
            ),
            save_button(
                "zleep_pillow_save_height", "Save custom pillow height",
                lambda c: _pillow(c).save_target(), enforce_confirmation=True,
                confirmed_press_fn=lambda c: _pillow(c).save_target(),
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            *super().controller_state_sensor_specs,
            *(
                ControllerStateSensorSpec(key, key, key, "mdi:gauge")
                for key in state.BAG_LEVEL.values()
            ),
        )
