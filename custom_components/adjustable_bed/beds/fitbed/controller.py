"""FitBed firmness modes, zone steps, checks and private body and sleep data."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Final

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...card import CARD_FIRMNESS
from ...codec import fitbed as wire
from ...const import CONF_FITBED_EXTRAS
from ...controller_state import StateKey, StateUpdate, sided
from ...errors import BedNotConnectedError, invalid
from ...profiles import fitbed as app
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from ..heka.transport import Link, Receiver
from . import data as operations

if TYPE_CHECKING:
    from ..builder import BuildContext

MODE: Final = StateKey[str | None]("fitbed_mode")
POWER: Final = StateKey[bool | None]("fitbed_power")
ACTIVITY: Final = StateKey[str | None]("fitbed_activity")
POSTURE: Final = StateKey[str | None]("fitbed_posture")
SPEED: Final = StateKey[str | None]("fitbed_speed")
DEEP: Final = StateKey[bool | None]("fitbed_deep")
FIRMWARE: Final = StateKey[str | None]("fitbed_firmware")

_SELECTED: Final = {
    wire.ADAPTIVE: "adaptive",
    wire.CUSTOM: "custom",
    wire.MANUAL: "manual",
    wire.FLAT: "flat",
    wire.FLAT_ALTERNATE: "flat",
}
_FRAMES: Final = {
    "adaptive": (wire.ADAPTIVE,),
    "custom": (wire.CUSTOM, *app.CUSTOM_SELECT),
    "manual": (wire.MANUAL, *app.MANUAL_SELECT),
    "flat": (wire.FLAT,),
}
# Check results the app acknowledges as they arrive.
_ACKNOWLEDGED: Final = frozenset({wire.EMPTY_RESULT, wire.LOAD_RESULT, wire.MOVEMENT})
_LEVELLED: Final = wire.PRESSURE + b"\x05"


async def build_controller(ctx: BuildContext) -> FitBed:
    kind = ctx.variant or ""
    if kind not in app.TYPES:
        raise BedNotConnectedError(FitBed.receiver_error)
    for name in (ctx.advertisement_local_name, ctx.advertisement_name, ctx.live_device_name):
        if (observed := app.advertised(name)) and observed != kind:
            raise BedNotConnectedError(FitBed.receiver_error)
    return FitBed(ctx, kind, extras=ctx.data.get(CONF_FITBED_EXTRAS) is True)


class FitBed(Receiver):
    receiver_error: ClassVar[str] = "mattress_receiver"
    acknowledged: ClassVar[bool] = False

    @staticmethod
    def private(data: bytes) -> bool:
        return wire.private(data)

    def __init__(self, ctx: BuildContext, kind: str, *, extras: bool) -> None:
        super().__init__(ctx.coordinator)
        self.kind = kind
        self.extras = extras
        self.posture = app.POSTURES[0]
        # The side and step target last adjusted. Reports that name neither belong to it.
        self._adjusted = (self._wire_side(None), 0)
        # Its reported zone limits, two bits per zone, and whether it is already at
        # the recommended firmness.
        self._limits: int | None = None
        self._recommended = False
        # Loop time until which rows of an unfinished measurement can still arrive.
        self.capture_ends: float = 0
        # The high and low value the mattress reports for a saved position.
        self._levels: dict[str, tuple[int, int]] = {}

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"custom_levels": dict(self._levels), "zone_limits": self._limits}

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {"posture": self.posture}

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        if (posture := state.get("posture")) in app.POSTURES:
            self.posture = posture

    # Sides

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.kind != "single"

    def _wire_side(self, side: str | None) -> int:
        """A double mattress moves as one until its sides are turned on."""
        return 0 if self.kind == "single" else app.SIDES[side or "both"]

    def _keyed[T](self, key: StateKey[T], side: int | None = None) -> StateKey[T]:
        """State of one half. The whole bed shows the left one, as the app does."""
        number = self._wire_side(self.command_side) if side is None else side
        return sided(key, "right" if number == 1 else "left")

    def _both(self, side: int) -> Iterable[int]:
        return (0, 1) if side == 2 else (side,)

    def _updates[T](self, key: StateKey[T], side: int, value: T) -> list[StateUpdate]:
        return [self._keyed(key, half)(value) for half in self._both(side)]

    def mode(self) -> str | None:
        """The current mode. The app offers nothing but the power switch while off."""
        if self._coordinator.controller_state.get(self._keyed(POWER)) is False:
            raise invalid("fitbed_off")
        return self._coordinator.controller_state.get(self._keyed(MODE))

    # Reports

    def receive(self, link: Link, data: bytes) -> None:
        head = data[:3]
        if head == wire.MODE_STATE and len(data) >= 5:
            updates: list[StateUpdate] = []
            for half, value in enumerate((data[3] & 15, data[4] & 15)):
                if 1 <= value <= app.MODE_OFF:
                    updates += [
                        self._keyed(POWER, half)(value != app.MODE_OFF),
                        self._keyed(MODE, half)(
                            None if value == app.MODE_OFF else app.MODES[value - 1]
                        ),
                    ]
            self.forward_controller_state_updates(*updates)
        elif head in _SELECTED:
            # It names no half, so it says nothing about one half set on its own.
            if (side := self._adjusted[0]) == 2 or self.kind == "single":
                self.forward_controller_state_updates(
                    *self._updates(MODE, side, _SELECTED[head])
                )
        elif data[:2] == wire.PROGRESS and len(data) > 4:
            self._progress(link, data)
        elif head == wire.FIRMWARE and len(data) >= 6:
            self.forward_controller_state_updates(
                FIRMWARE(".".join(str(part) for part in data[3:6]))
            )
        elif head in _ACKNOWLEDGED:
            self.answer(link, partial(wire.bare, head, 1))
        elif data.startswith(_LEVELLED):
            self.answer(link, partial(wire.bare, wire.PRESSURE, 0xFF))
        if not link.replies.full():
            link.replies.put_nowait(data)

    def _progress(self, link: Link, data: bytes) -> None:
        """Adaptive and flat reports name their half. Manual ones do not."""
        head, side = data[:3], self._adjusted[0]
        if head in (wire.ADAPTIVE_PROGRESS, wire.FLAT_PROGRESS):
            if len(data) > 7:
                side = data[6] & 15 if data[6] & 15 <= 2 else side
                answered = wire.ADAPTIVE_PROGRESS if head == wire.ADAPTIVE_PROGRESS else wire.ZONES
                self.answer(link, partial(wire.answer, answered, side))
            moving = data[4] == 1
        elif head == wire.CUSTOM_PROGRESS:
            if data[3] > 1:
                self._levels[self.posture] = (data[3], data[4])
                return
            moving = data[3] == 1 and data[4] == 1
        elif head == wire.ZONES:
            self.answer(link, partial(wire.answer, wire.ZONES, side))
            if data[3] == 0x66:
                moving = data[4] & 1 == 1
            else:
                # The app leaves the zone buttons alone at the recommended firmness.
                self._recommended = len(data) > 5 and data[5] & 15 == 1
                if not self._recommended:
                    self._limits = data[4]
                return
        else:
            return
        self.forward_controller_state_updates(
            *self._updates(ACTIVITY, side, "adjusting" if moving else "idle")
        )

    # Requests

    async def startup(self, link: Link) -> None:
        self.choose_posture(self.posture)
        await self.send(link, wire.clock(dt_util.now()), track=False)
        with suppress(ServiceValidationError):
            await self.refresh(link, track=False)

    async def refresh(self, link: Link, *, track: bool = True) -> None:
        await self.pause(link, app.MODE_DELAY)
        await self.ask(link, wire.sealed(wire.MODE_STATE), length=2, track=track)
        await self.ask(
            link,
            wire.VERSION_REQUEST,
            length=3,
            timeout=app.VERSION_WAIT,
            attempts=3,
            track=track,
        )

    async def adjust(
        self, head: bytes, first: int = 0, second: int = 0, *, target: int, fresh: bool = False
    ) -> None:
        """``target`` is the step target. A new one or a new mode starts without limits."""
        side = self._wire_side(self.command_side)

        def submitted() -> None:
            if fresh or self._adjusted != (side, target):
                self._adjusted = (side, target)
                self._limits, self._recommended = None, False

        await self.submit(self.live(), wire.sided(head, side, first, second), submitted)

    # Controls

    async def set_mode(self, mode: str) -> None:
        self.mode()
        await self.pause(self.live(), app.MODE_DELAY)
        with self.sent_state(*self._updates(MODE, self._wire_side(self.command_side), mode)):
            await self.adjust(*_FRAMES[mode], target=self._target(mode), fresh=True)

    async def set_power(self, on: bool) -> None:
        side = self._wire_side(self.command_side)
        # Turning on leaves the mode open until the mattress reports it.
        with self.sent_state(*self._updates(POWER, side, on), *self._updates(MODE, side, None)):
            # Power has no report, so earlier adjustments keep theirs.
            await self.submit(self.live(), wire.sided(wire.POWER, side, on))

    def _target(self, mode: str | None) -> int:
        """Manual mode steps the bed itself, custom mode the chosen sleep position."""
        if mode == "manual":
            return app.MANUAL_STEP
        return app.POSTURES.index(self.posture) << 4 | 3 if mode == "custom" else 0

    def _step_target(self) -> tuple[int, bool]:
        """The target of a step now, and whether the reported limits are about it."""
        if not (target := self._target(self.mode())):
            raise invalid("fitbed_step_mode")
        return target, self._adjusted == (self._wire_side(self.command_side), target)

    async def step(self, key: str) -> None:
        value, shift, limit = next(row[2:] for row in app.STEPS if row[0] == key)
        target, known = self._step_target()
        if known and self._limits is not None and self._limits >> shift & 3 == limit:
            raise invalid("fitbed_limit")
        await self.pause(self.live(), app.STEP_DELAY)
        await self.adjust(wire.MANUAL, value, target, target=target)

    async def recommend(self) -> None:
        target, known = self._step_target()
        if known and self._recommended:
            raise invalid("fitbed_limit")
        await self.pause(self.live(), app.STEP_DELAY)
        await self.adjust(wire.MANUAL, app.RECOMMENDED, target & 0xF0, target=target)

    async def save_posture(self) -> None:
        """Save, then select custom mode again as the app does on leaving the page."""
        if self.mode() != "custom":
            raise invalid("fitbed_custom_mode")
        await self.adjust(
            wire.CUSTOM, 1, app.POSTURES.index(self.posture), target=self._target("custom")
        )
        await self.set_mode("custom")

    def choose_posture(self, value: str) -> None:
        self.posture = value
        self.forward_controller_state_updates(POSTURE(value))

    async def set_speed(self, value: str) -> None:
        """The app reads the speed first, but ignores the value it gets back."""
        self.mode()
        link = self.live()
        side = self._wire_side(self.command_side)
        with self.finish_on_stop():
            for data in (
                wire.sided(wire.SPEED, side),
                wire.sided(wire.SPEED_SET, side, app.SPEEDS.index(value)),
            ):
                await self.ask(
                    link, data, length=0, timeout=app.SPEED_WAIT, attempts=app.SPEED_ATTEMPTS
                )
                await self.pause(link, app.MODE_DELAY)
            self.forward_controller_state_updates(*self._updates(SPEED, side, value))

    async def set_deep(self, on: bool) -> None:
        with self.sent_state(DEEP(on)):
            await self.submit(self.live(), wire.bare(wire.DEEP, on))

    async def calibrate_sensors(self) -> None:
        reply = await self.ask(self.live(), wire.sealed(wire.SENSORS), timeout=app.SENSORS_WAIT)
        if reply[0] != 1:
            raise invalid("mattress_calibration")

    async def self_check(self, *, load: bool, proceed: bool) -> JsonObjectType:
        check = operations.check_load if load else operations.check_empty
        return await check(self, self.live(), proceed)

    def validate_operation(self, action: str) -> None:
        if action.endswith("_records") and not self.extras:
            raise invalid("fitbed_extras")

    async def operation(self, action: str, options: Mapping[str, Any]) -> JsonObjectType:
        link = self.live()
        match action:
            case "send_profile":
                await operations.profile(self, link, options)
            case "level":
                return await operations.level(self, link)
            case "capture_pressure":
                return await operations.capture(self, link, options["posture"])
            case "upload_pressure":
                await operations.upload(
                    self, link, options["posture"], options["pressures"], options.get("levels")
                )
            case "read_records":
                return await operations.records(self, link)
            case _:
                await operations.erase(self, link)
        return {"sent": True}

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.submit(self.live(), wire.clock(dt_util.now()))

    # Entities

    def _whole_bed(self) -> bool:
        """Settings without a side byte sit on the left device once sides are on."""
        return self.command_side in (None, "left")

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        async def choose(controller: BedController, value: str, *, setting: str) -> None:
            bed = require_controller(controller, FitBed)
            await (bed.set_mode if setting == MODE else bed.set_speed)(value)

        async def posture(controller: BedController, value: str) -> None:
            require_controller(controller, FitBed).choose_posture(value)

        specs = [
            ControllerSelectSpec(
                str(MODE),
                str(MODE),
                self._keyed(MODE),
                app.MODES,
                partial(choose, setting=MODE),
                card=CARD_FIRMNESS,
            )
        ]
        if self._whole_bed():
            specs.append(
                ControllerSelectSpec(
                    str(POSTURE),
                    str(POSTURE),
                    POSTURE,
                    app.POSTURES,
                    posture,
                    local_select_fn=self.choose_posture,
                    card=CARD_FIRMNESS,
                )
            )
        if self.extras:
            specs.append(
                ControllerSelectSpec(
                    str(SPEED),
                    str(SPEED),
                    self._keyed(SPEED),
                    app.SPEEDS,
                    partial(choose, setting=SPEED),
                    card=CARD_FIRMNESS,
                )
            )
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        async def power(controller: BedController, on: bool) -> None:
            await require_controller(controller, FitBed).set_power(on)

        async def deep(controller: BedController, on: bool) -> None:
            await require_controller(controller, FitBed).set_deep(on)

        specs = [
            ControllerSwitchSpec(
                str(POWER),
                str(POWER),
                power,
                self._keyed(POWER),
                icon="mdi:power",
                card=CARD_FIRMNESS,
            )
        ]
        if self._whole_bed():
            specs.append(
                ControllerSwitchSpec(
                    str(DEEP), str(DEEP), deep, DEEP, icon="mdi:account-cog", assumed_state=True
                )
            )
        return tuple(specs)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def refresh(controller: BedController) -> None:
            bed = require_controller(controller, FitBed)
            await bed.refresh(bed.live())

        async def step(controller: BedController, *, key: str) -> None:
            await require_controller(controller, FitBed).step(key)

        async def recommend(controller: BedController) -> None:
            await require_controller(controller, FitBed).recommend()

        async def save(controller: BedController) -> None:
            await require_controller(controller, FitBed).save_posture()

        async def calibrate(controller: BedController) -> None:
            await require_controller(controller, FitBed).calibrate_sensors()

        specs = [
            ControllerButtonSpec(
                f"fitbed_{key}",
                name,
                partial(step, key=key),
                "mdi:arrow-up" if key.endswith("_up") else "mdi:arrow-down",
                f"fitbed_{key}",
                card=CARD_FIRMNESS,
            )
            for key, name, *_ in app.STEPS
        ]
        specs += [
            ControllerButtonSpec(
                "fitbed_recommend",
                "Recommended firmness",
                recommend,
                "mdi:auto-fix",
                "fitbed_recommend",
                card=CARD_FIRMNESS,
            ),
            ControllerButtonSpec(
                "fitbed_save_posture",
                "Save sleep position",
                save,
                "mdi:content-save",
                "fitbed_save_posture",
                requires_confirmation=True,
                enforce_confirmation=True,
                card=CARD_FIRMNESS,
            ),
        ]
        if self._whole_bed():
            specs += [
                ControllerButtonSpec(
                    "mattress_calibrate",
                    "Calibrate sensors",
                    calibrate,
                    "mdi:tune",
                    "mattress_calibrate",
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    config=True,
                ),
                ControllerButtonSpec(
                    "mattress_refresh",
                    "Refresh mattress",
                    refresh,
                    translation_key="mattress_refresh",
                    diagnostic=True,
                    inspection=True,
                    cancel_movement=False,
                ),
            ]
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = [
            ControllerStateSensorSpec(
                str(ACTIVITY),
                str(ACTIVITY),
                self._keyed(ACTIVITY),
                "mdi:arrow-expand-vertical",
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            )
        ]
        if self._whole_bed():
            specs.append(
                ControllerStateSensorSpec(str(FIRMWARE), str(FIRMWARE), FIRMWARE, "mdi:chip")
            )
        return tuple(specs)
