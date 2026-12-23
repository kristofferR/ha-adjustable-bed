"""Air-Pedic base controls. Kingsdown SleepSmart bases share their motion and massage."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, ClassVar, Final

from ...app_session import app_session
from ...card import memory_card
from ...command_scheduler import Delivery, delivered
from ...errors import invalid
from ...profiles.air_pedic import BASES, PROFILES, Profile
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button, massage_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from ..personal_comfort.session import Owner
from .air import Mattress
from .session import Session

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_FULL_LEVELS: Final = (2, 5, 8, 10)
_STEPS: Final = tuple(
    f"massage_{zone}_{direction}" for zone in ("head", "foot") for direction in ("up", "down")
)


async def _full(controller: BedController, *, step: int) -> None:
    base = require_controller(controller, MassageBase)
    await base.set_full_body(step)


def save_memory_button(slot: int) -> ControllerButtonSpec:
    return ControllerButtonSpec(
        f"program_memory_{slot}",
        f"Save memory {slot}",
        lambda c: c.program_memory(slot),
        translation_key=f"program_memory_{slot}",
        confirmed_press_fn=lambda c: c.program_memory_confirmed(slot),
        requires_confirmation=True,
        enforce_confirmation=True,
        icon="mdi:content-save",
        card=memory_card(slot, save=True),
    )


def full_body_buttons(prefix: str) -> tuple[ControllerButtonSpec, ...]:
    return tuple(
        massage_button(
            f"{prefix}_full_{step}",
            f"Full body massage {level * 10}%",
            partial(_full, step=step),
        )
        for step, level in enumerate(_FULL_LEVELS, 1)
    )


class MotorBase(Session):
    """Movement, presets and memories. A held direction latches until its own release."""

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    async def async_validate_linked_readiness(self) -> None:
        self.check_owner(self.capture(), cleanup=True)

    async def action(
        self, owner: Owner, action: str, level: int = 0, *, cleanup: bool = False
    ) -> None:
        await self.transmit(owner, *self.profile.frame(action, level), cleanup=cleanup)

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self.profile.axes

    def motor_hold(self, axis: str) -> ControllerMotorHoldSpec:
        return ControllerMotorHoldSpec(
            f"{axis}_up",
            f"{axis}_down",
            press_is_native=True,
            stop_scope="side" if self.profile.shared_stop else "motor",
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key,
                key,
                up,
                down,
                stop,
                hold=self.motor_hold(axis),
            )
            for key, axis, up, down, stop in (
                (
                    "back",
                    "head",
                    lambda c: c.move_back_up(),
                    lambda c: c.move_back_down(),
                    lambda c: c.move_back_stop(),
                ),
                (
                    "legs",
                    "feet",
                    lambda c: c.move_legs_up(),
                    lambda c: c.move_legs_down(),
                    lambda c: c.move_legs_stop(),
                ),
                (
                    "lumbar",
                    "lumbar",
                    lambda c: c.move_lumbar_up(),
                    lambda c: c.move_lumbar_down(),
                    lambda c: c.move_lumbar_stop(),
                ),
            )
            if axis in self.profile.axes
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"{axis}_{direction}" for axis in self.profile.axes for direction in ("up", "down")
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 1 <= duration_ms <= 60000:
            raise invalid(
                "action_rejected", reason="Choose an available control and a hold up to 60 seconds"
            )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        owner = self.capture()
        loop = asyncio.get_running_loop()
        end = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        axis = control.rsplit("_", 1)[0]

        def check_deadline() -> None:
            if loop.time() >= end:
                raise TimeoutError("Hold elapsed before dispatch")

        try:
            await self.transmit(owner, *self.profile.frame(control), on_submit=check_deadline)
            await self.pause(owner, end - loop.time())
        finally:
            await settled(self._release(owner, axis))

    async def _release(self, owner: Owner, axis: str) -> None:
        await asyncio.sleep(0.1)
        await self.action(owner, f"{axis}_stop", cleanup=True)

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", 1000)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", 1000)

    async def move_head_stop(self) -> None:
        await self.action(self.capture(), "head_stop", cleanup=True)

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_back_stop = move_head_stop

    async def move_feet_up(self) -> None:
        await self.hold_control("feet_up", 1000)

    async def move_feet_down(self) -> None:
        await self.hold_control("feet_down", 1000)

    async def move_feet_stop(self) -> None:
        await self.action(self.capture(), "feet_stop", cleanup=True)

    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_legs_stop = move_feet_stop

    async def move_lumbar_up(self) -> None:
        if self.has_lumbar_support:
            await self.hold_control("lumbar_up", 1000)

    async def move_lumbar_down(self) -> None:
        if self.has_lumbar_support:
            await self.hold_control("lumbar_down", 1000)

    async def move_lumbar_stop(self) -> None:
        if self.has_lumbar_support:
            await self.action(self.capture(), "lumbar_stop", cleanup=True)

    async def stop_all(self) -> None:
        owner = self.capture()
        axes = ("head",) if self.profile.shared_stop else self.profile.axes
        failures: list[Exception] = []
        for axis in axes:
            try:
                await self.action(owner, f"{axis}_stop", cleanup=True)
            except Exception as err:
                failures.append(err)
        if failures:
            raise ExceptionGroup("Base release failed", failures)

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 4

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, 5))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.action(self.capture(), f"save_{memory_num}")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.action(self.capture(), f"memory_{memory_num}")

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_flat(self) -> None:
        await self.action(self.capture(), "flat")

    async def preset_zero_g(self) -> None:
        await self.action(self.capture(), "zero_g")

    async def preset_anti_snore(self) -> None:
        await self.action(self.capture(), "anti_snore")


class MassageBase(MotorBase):
    """Absolute head and foot massage levels, which the base never reports."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: Profile) -> None:
        super().__init__(coordinator, profile)
        self._levels = app_session(
            coordinator.hass,
            coordinator.address,
            ("air_pedic_base", profile.key),
            lambda: {"head": 0, "foot": 0},
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*_STEPS, *super().held_control_options)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in _STEPS:
            await super().hold_control(control, duration_ms)
            return
        self.validate_hold_control(control, duration_ms)
        owner = self.capture()
        loop = asyncio.get_running_loop()
        end = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        _, zone, direction = control.split("_")
        while True:
            start = loop.time()
            await self._step(owner, zone, direction == "up")
            if start + 0.5 >= end:
                return
            await self.pause(owner, start + 0.5 - loop.time())
            if loop.time() >= end:
                return

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["head", "foot"]

    @contextmanager
    def _massage_state(self, level: int, zones: tuple[str, ...]) -> Generator[None]:
        def remember(result: Delivery) -> None:
            if result is Delivery.SENT:
                for zone in zones:
                    self._levels[zone] = level

        updates = [massage_intensity(zone)(level) for zone in zones]
        with self.sent_state(*updates), delivered(remember):
            yield

    async def _massage(self, owner: Owner, action: str, level: int, *zones: str) -> None:
        await self.transmit(
            owner,
            *self.profile.frame(action, level),
            delivery=self._massage_state(level, zones),
        )

    async def set_full_body(self, step: int) -> None:
        await self._massage(self.capture(), f"full_{step}", _FULL_LEVELS[step - 1], "head", "foot")

    async def massage_off(self) -> None:
        await self._massage(self.capture(), "massage_off", 0, "head", "foot")

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        await self._level(self.capture(), zone, level)

    async def _level(self, owner: Owner, zone: str, level: int) -> None:
        if zone not in self._levels or level not in range(11):
            raise invalid(
                "action_rejected", reason="Choose head or foot massage and a level from 0 to 10"
            )
        await self._massage(owner, f"massage_{zone}", level, zone)

    async def _step(self, owner: Owner, zone: str, up: bool) -> None:
        old = self._levels[zone]
        await self._level(
            owner, zone, (5 if old == 0 else min(10, old + 1)) if up else max(0, old - 1)
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return ControllerHoldSpec(key) if key in _STEPS else None

    async def massage_head_up(self) -> None:
        await self._step(self.capture(), "head", True)

    async def massage_head_down(self) -> None:
        await self._step(self.capture(), "head", False)

    async def massage_foot_up(self) -> None:
        await self._step(self.capture(), "foot", True)

    async def massage_foot_down(self) -> None:
        await self._step(self.capture(), "foot", False)


class Base(MassageBase):
    opening_stop: ClassVar[str] = "head_stop"

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: Profile) -> None:
        super().__init__(coordinator, profile)
        self._test_pending = False
        self._test_data = asyncio.Event()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        owner = self.capture()
        for action in (
            "head_stop",
            "feet_stop",
            "flat",
            "massage_off",
            "massage_head",
            "massage_foot",
            "light_toggle" if self.profile.key == "reverie" else "light_on",
            *(f"{axis}_stop" for axis in self.profile.axes[2:]),
        ):
            self.role(owner, self.profile.frame(action)[0])
        await self.subscribe(owner)
        start = asyncio.get_running_loop().time()
        await self.action(owner, self.opening_stop)
        await self.pause(owner, start + 1 - asyncio.get_running_loop().time())
        await self.action(owner, "feet_stop")
        if self.profile.key == "reverie":
            for offset, action in ((1.2, "resume_1"), (1.4, "resume_2")):
                await self.pause(owner, start + offset - asyncio.get_running_loop().time())
                await self.action(owner, action)

    def receive(self, uuid: str, packet: bytes) -> None:
        if self._test_pending:
            self._test_data.set()

    async def identify(self) -> None:
        """Reverse only after this test's write response or same-link data."""
        owner = self.capture()
        self._test_data.clear()

        def arm() -> None:
            self._test_pending = True

        try:
            answered = await self.transmit(owner, *self.profile.frame("head_up"), on_submit=arm)
            if not answered and not self._test_data.is_set():
                # A local no-response submission alone cannot authorize reversal.
                async with asyncio.timeout(4):
                    while not self._test_data.is_set():
                        await self.pause(owner, 0.05)
            self._test_pending = False
            await self.pause(owner, 4)
            await self.action(owner, "head_down")
        finally:
            self._test_pending = False
            await settled(self._release(owner, "head"))

    async def raise_head_for_wake(self) -> None:
        owner = self.capture()
        loop = asyncio.get_running_loop()
        start = loop.time()
        await self.pause(owner, 2)
        try:
            # Drop missed ticks instead of replaying a backlog after a slow write.
            async with asyncio.timeout_at(start + 12):
                for i in (0, *range(40)):
                    due = start + 2 + 0.2 * i
                    await self.pause(owner, due - loop.time())
                    if loop.time() < due + 0.2:
                        await self.action(owner, "head_up")
            await self.pause(owner, start + 12 - loop.time())
        finally:
            await settled(
                self.transmit(
                    owner,
                    *self.profile.frame("head_stop"),
                    cleanup=True,
                    count=3,
                    interval=200,
                )
            )

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.key == "reverie"

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.profile.key != "reverie"

    @property
    def light_state_is_assumed(self) -> bool:
        return self.supports_discrete_light_control

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        if not self.supports_light_toggle_control:
            raise NotImplementedError
        await self.action(self.capture(), "light_toggle")

    async def _power(self, on: bool) -> None:
        if not self.supports_discrete_light_control:
            raise NotImplementedError
        with self.sent_state(UNDER_BED_LIGHTS_ON(on)):
            await self.action(self.capture(), "light_on" if on else "light_off")

    async def lights_on(self) -> None:
        await self._power(True)

    async def lights_off(self) -> None:
        await self._power(False)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        wake = catalog_button(
            "air_pedic_wake",
            "Wake up (raise head)",
            lambda c: require_controller(c, Base).raise_head_for_wake(),
            kind=Kind.PRESET,
            invalidates_position=True,
        )
        test = catalog_button(
            "air_pedic_test",
            "Test head movement",
            lambda c: require_controller(c, Base).identify(),
            diagnostic=True,
            combine_sides=False,
            requires_confirmation=True,
            enforce_confirmation=True,
            invalidates_position=True,
        )
        assert test and wake

        return (
            wake,
            test,
            *(save_memory_button(slot) for slot in range(1, 5)),
            *full_body_buttons("air_pedic"),
        )


async def build_controller(ctx: BuildContext) -> BedController:
    profile = PROFILES.get(ctx.variant or "")
    if profile is None:
        raise invalid("action_rejected", reason="Choose an Air-Pedic mattress or base")
    if ctx.client is not None:
        name = ctx.advertisement_local_name or ctx.advertisement_name or ctx.live_device_name or ""
        if not profile.accepts(name):
            raise invalid(
                "action_rejected",
                reason="The Air-Pedic receiver name does not match the selected controller",
            )
    if profile.key.startswith(("comfort_", "instant_")):
        await ctx.preload("air_pedic.comfort")
        from .comfort import ComfortMattress, InstantBase

        if profile.key in BASES:
            return InstantBase(ctx.coordinator, profile)
        return ComfortMattress(ctx.coordinator, profile)
    if profile.key in BASES:
        return Base(ctx.coordinator, profile)
    return Mattress(ctx.coordinator, profile)
