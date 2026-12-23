"""What the Instant Comfort and Personal Comfort 1.6 apps do differently."""

from __future__ import annotations

from functools import partial
from typing import ClassVar

from homeassistant.exceptions import ServiceValidationError

from ...codec import air_pedic as wire
from ...codec import comfort_air
from ...codec.personal_comfort import Side
from ..base import BedController, require_controller
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import ControllerButtonSpec, MotorControlSpec
from ..personal_comfort.session import Owner
from .air import Mattress
from .controller import Base


class ComfortMattress(Mattress):
    """These apps name the sides from the sleeper's own position."""

    display: ClassVar[dict[Side, Side]] = {"left": "left", "right": "right"}
    encode = staticmethod(comfort_air.anm)
    encode_target = staticmethod(comfort_air.anm_target)

    def port_count(self, frame: bytes) -> int:
        # A pump that answers zero is driven as a two-port pump.
        return frame[1] or 2

    def kept(self, current: wire.Pressure) -> wire.Pressure:
        # A zone can read outside the range the pump accepts.
        def limit(value: int) -> int:
            return min(self.maximum, max(10, value))

        ends = current.ends
        return wire.Pressure(limit(current.middle), None if ends is None else limit(ends))

    async def set_pressures(self, side: Side, middle: float | None, ends: float | None) -> None:
        """Stop the pump when a read before or after the change fails too, as the app does."""
        owner = self.capture()
        self._stopped = False
        try:
            await super().set_pressures(side, middle, ends)
        except BaseException as err:
            # A refused target has asked nothing of the pump.
            if not self._stopped and not isinstance(err, ServiceValidationError):
                await settled(self._stop(owner, side))
            raise

    async def _stop(self, owner: Owner, side: Side, *, watchdog: bool = False) -> None:
        self._stopped = True
        await super()._stop(owner, side, watchdog=watchdog)

    async def _adjust_anm(
        self, owner: Owner, side: Side, target: wire.Pressure, current: wire.Pressure
    ) -> None:
        # A side that may be reserved is stopped too when the change ends early.
        self._submitted = True
        await super()._adjust_anm(owner, side, target, current)


async def _pillow_setup(controller: BedController, *, fitted: bool) -> None:
    await require_controller(controller, InstantBase).write_pillow_setup(fitted)


class InstantBase(Base):
    """Instant Comfort's base layouts: its own pillow motor and no wake-up."""

    # The app sends this to a base without a pillow too.
    opening_stop = "pillow_stop"

    @property
    def has_pillow_support(self) -> bool:
        return "pillow" in self.profile.axes

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = super().motor_control_specs
        if not self.has_pillow_support:
            return specs
        return (
            *specs,
            MotorControlSpec(
                "pillow",
                "pillow",
                lambda c: c.move_pillow_up(),
                lambda c: c.move_pillow_down(),
                lambda c: c.move_pillow_stop(),
                hold=self.motor_hold("pillow"),
            ),
        )

    async def move_pillow_up(self) -> None:
        if self.has_pillow_support:
            await self.hold_control("pillow_up", 1000)

    async def move_pillow_down(self) -> None:
        if self.has_pillow_support:
            await self.hold_control("pillow_down", 1000)

    async def move_pillow_stop(self) -> None:
        if self.has_pillow_support:
            await self.action(self.capture(), "pillow_stop", cleanup=True)

    async def write_pillow_setup(self, fitted: bool) -> None:
        await self.transmit(self.capture(), *comfort_air.pillow_setup(fitted))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        fitted = self.has_pillow_support
        setup = catalog_button(
            "instant_comfort_pillow_setup",
            "Set up base with adjustable pillow"
            if fitted
            else "Set up base without adjustable pillow",
            partial(_pillow_setup, fitted=fitted),
            kind=Kind.EXTRA,
            config=True,
            combine_sides=False,
            requires_confirmation=True,
            enforce_confirmation=True,
        )
        assert setup
        return (
            *(b for b in super().controller_button_specs if b.key != "air_pedic_wake"),
            setup,
        )
