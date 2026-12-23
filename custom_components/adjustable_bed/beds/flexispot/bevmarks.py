"""Bevmarks S5-V1 and S5-V2 layouts on the shared 9B/9D carrier."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Final, cast

from ...card import CARD_MASSAGE
from ...codec import flexispot as codec
from ...const import CONF_PRODUCT_TYPE
from ...errors import invalid
from ...profiles import bevmarks as app
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..catalog_buttons import catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from .controller import LEVELS, MODE, POWER, FlexispotController, _Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

# The user's name for each massage zone, by the family's zone name.
_ZONES: Final = {"upper": "head", "feet": "foot"}


class BevmarksController(FlexispotController):
    """Two motors on both layouts. The app's light button is the phone's torch."""

    unavailable_error = "bevmarks_control_unavailable"
    gatt_roles_error = "bevmarks_gatt_roles"

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        profile = app.PROFILES.get(str(coordinator.entry.data.get(CONF_PRODUCT_TYPE, "")))
        if profile is None:
            raise invalid("bevmarks_layout_required")
        super().__init__(coordinator, profile=profile)
        self._presets = dict(profile.memories)

    @property
    def refresh_ms(self) -> int:
        return app.REFRESH_MS

    @property
    def release_ms(self) -> int:
        return app.RELEASE_MS

    @property
    def mode_options(self) -> tuple[str, ...]:
        return app.MODES

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_reading(self) -> bool:
        return "reading" in self._presets

    async def preset_zero_g(self) -> None:
        await self.preset(5)

    async def preset_anti_snore(self) -> None:
        await self.preset(self._presets["anti_snore"])

    async def preset_reading(self) -> None:
        if not self.supports_preset_reading:
            raise invalid(self.unavailable_error)
        await self.preset(self._presets["reading"])

    # The app saves only after a five-second press, so a save here asks first.
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)

    def _notification(self, link: _Link, data: bytearray) -> None:
        if not self._current(link):
            return
        self.forward_raw_notification(codec.NOTIFY, bytes(data))
        status = codec.parse(bytes(data))
        # The app only logs the light-only record.
        if status is None or status.upper is None or status.feet is None:
            return
        self._status = status
        if not self.profile.massage:
            return
        on = bool(status.upper or status.feet)
        # The app shows one minute more than the report while massage is on. Its
        # dial ends at 59, so the select keeps the longest time there.
        minutes = status.minutes if status.minutes in range(60) else None
        self.forward_controller_state_updates(
            POWER(on),
            MODE(
                app.MODES[status.mode]
                if status.mode is not None and status.mode in range(4)
                else None
            ),
            MASSAGE_TIMER_MINUTES((None if minutes is None else min(minutes + 1, 59)) if on else 0),
            # A set top bit makes the app's signed levels negative: no known level.
            LEVELS["upper"](status.upper if status.upper >= 0 else None),
            LEVELS["feet"](status.feet if status.feet >= 0 else None),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        status = self._status
        return {
            "layout": self.profile.key,
            "status": None
            if status is None
            else {
                "light": status.light,
                "head_massage": status.upper,
                "foot_massage": status.feet,
                "massage_time": status.minutes,
                "massage_mode": status.mode,
            },
        }

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec | None] = [
            save_button(
                f"program_{name}" if name.startswith("memory_") else f"save_{name}",
                f"Save {name.replace('anti_snore', 'anti-snore').replace('_', ' ')}",
                lambda c, key=key: cast(BevmarksController, c).preset(key, save=True),
                requires_confirmation=True,
                enforce_confirmation=True,
            )
            for name, key in self.profile.memories
        ]
        if self.profile.massage:
            buttons += [
                catalog_button(
                    f"{label}_massage_{direction}",
                    f"{label.capitalize()} massage {direction}",
                    lambda c, zone=zone, up=direction == "up": cast(
                        BevmarksController, c
                    ).massage_step(zone, up),
                )
                for zone, label in _ZONES.items()
                for direction in ("up", "down")
            ]
        buttons.append(
            catalog_button(
                "restore",
                "Reset saved positions",
                lambda c: cast(BevmarksController, c).restore(),
                requires_confirmation=True,
                enforce_confirmation=True,
            )
        )
        return unique_buttons(buttons)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        # The app reads power from the reported levels.
        return tuple(
            replace(spec, assumed_state=False) for spec in super().controller_switch_specs
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            replace(spec, translation_key="bevmarks_massage_mode")
            for spec in super().controller_select_specs
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.profile.massage:
            return ()
        return tuple(
            ControllerStateSensorSpec(
                f"bevmarks_{label}_massage_level",
                f"bevmarks_{label}_massage_level",
                LEVELS[zone],
                "mdi:vibrate",
                card=CARD_MASSAGE,
                entity_registry_enabled_default=True,
                entity_category=None,
            )
            for zone, label in _ZONES.items()
        )
