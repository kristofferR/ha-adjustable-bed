"""Kingsdown SleepSmart bases. The app writes to them and never reads a reply."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import partial

from ...profiles.kingsdown import PROFILES, PUMP, Profile
from ..air_pedic.controller import (
    MassageBase,
    MotorBase,
    full_body_buttons,
    save_memory_button,
)
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import massage_button, save_button
from ..entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec
from ..personal_comfort.session import Owner
from .link import Link
from .pump import Pump


class _WriteOnly(Link):
    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Check the control characteristic. The app sends nothing on connect."""
        self.role(self.capture(), self.profile.write)


class ReverieBase(_WriteOnly, MassageBase):
    """The Reverie screen: one frame per press, and massage levels it keeps itself."""

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *(save_memory_button(slot) for slot in range(1, self.memory_slot_count + 1)),
            *full_body_buttons("kingsdown"),
        )


async def _act(controller: BedController, *, action: str) -> None:
    base = require_controller(controller, ZedBedBase)
    await base.action(base.capture(), action)


async def _hold_headrest(controller: BedController, *, direction: str) -> None:
    await require_controller(controller, ZedBedBase).hold_control(f"headrest_{direction}", 1000)


class ZedBedBase(_WriteOnly, MotorBase):
    """A ZedBed screen: held directions repeat, and every tap releases the motors first."""

    profile: Profile

    def _offers(self, action: str) -> bool:
        return action in self.profile.codes

    async def action(
        self, owner: Owner, action: str, level: int = 0, *, cleanup: bool = False
    ) -> None:
        if not self._offers(action):
            raise self.not_supported(action.replace("_", " "))
        if not action.endswith("_stop"):
            await super().action(owner, "head_stop", cleanup=cleanup)
        await super().action(owner, action, level, cleanup=cleanup)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        assert self.profile.repeat_ms is not None
        owner = self.capture()
        loop = asyncio.get_running_loop()
        end = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        try:
            while (now := loop.time()) < end:
                await self.transmit(owner, *self.profile.frame(control))
                due = now + self.profile.repeat_ms / 1000
                await self.pause(owner, min(due, end) - loop.time())
        finally:
            await settled(self._release(owner, control.rsplit("_", 1)[0]))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if "headrest" not in self.profile.axes:
            return super().motor_control_specs
        return (
            *super().motor_control_specs,
            MotorControlSpec(
                "headrest",
                "smart_sleep_headrest",
                partial(_hold_headrest, direction="up"),
                partial(_hold_headrest, direction="down"),
                partial(_act, action="headrest_stop"),
                hold=ControllerMotorHoldSpec(
                    "headrest_up", "headrest_down", press_is_native=True, stop_scope="side"
                ),
            ),
        )

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._offers("zero_g")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._offers("anti_snore")

    @property
    def supports_preset_tv(self) -> bool:
        return self._offers("tv")

    async def preset_tv(self) -> None:
        await self.action(self.capture(), "tv")

    @property
    def memory_slot_count(self) -> int:
        return 2 if self._offers("memory_1") else 0

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self.action(self.capture(), "light_toggle")

    @property
    def supports_massage(self) -> bool:
        return self._offers("massage_mode")

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    async def massage_mode_step(self) -> None:
        await self.action(self.capture(), "massage_mode")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.supports_massage:
            return ()

        def save(key: str, label: str) -> ControllerButtonSpec:
            press = partial(_act, action=key)
            return save_button(
                key, label, press, confirmed_press_fn=press, enforce_confirmation=True
            )

        return (
            *(save_memory_button(slot) for slot in range(1, self.memory_slot_count + 1)),
            save("save_anti_snore", "Save anti-snore"),
            save("save_tv", "Save TV"),
            *(
                massage_button(f"kingsdown_{action}", label, partial(_act, action=action))
                for action, label in (
                    ("massage_head", "Head massage"),
                    ("massage_foot", "Foot massage"),
                    ("massage_timer", "Massage timer"),
                )
            ),
        )


async def build_controller(ctx: BuildContext) -> BedController:
    variant = ctx.variant or ""
    if variant == PUMP.key:
        return Pump(ctx.coordinator, PUMP)
    if (profile := PROFILES.get(variant)) is None:
        from ...errors import invalid

        raise invalid("option_unavailable")
    if variant == "reverie":
        return ReverieBase(ctx.coordinator, profile)
    return ZedBedBase(ctx.coordinator, profile)
