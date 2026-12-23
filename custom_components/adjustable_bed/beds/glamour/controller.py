"""Smart Bed, MLS Sleep and 瑞梦思Sleep air mattresses."""

from __future__ import annotations

from contextlib import suppress
from functools import partial
from typing import TYPE_CHECKING, ClassVar, Final

from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util
from homeassistant.util.json import JsonObjectType

from ...card import CARD_FIRMNESS
from ...codec import glamour as wire
from ...controller_state import StateKey, StateUpdate, sided
from ...errors import BedNotConnectedError, invalid
from ...profiles import glamour as app
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from ..heka.transport import Link, Receiver
from . import check

if TYPE_CHECKING:
    from ..builder import BuildContext

SMART_MODE: Final = StateKey[bool | None]("mattress_smart_mode")
RANGE: Final = StateKey[str | None]("mattress_range")
SPEED: Final = StateKey[str | None]("mattress_speed")
FEEL: Final = StateKey[str | None]("mattress_feel")
ACTIVATED: Final = StateKey[str | None]("mattress_activation")
FIRMWARE: Final = StateKey[str | None]("mattress_firmware")


async def build_controller(ctx: BuildContext) -> Mattress:
    profile = app.APPS[ctx.bed_type]
    role = ctx.variant or ""
    if role not in profile.receivers:
        raise BedNotConnectedError(Mattress.receiver_error)
    for name in (ctx.advertisement_local_name, ctx.advertisement_name, ctx.live_device_name):
        if (observed := profile.receiver(name)) and observed != role.removesuffix("_pair"):
            raise BedNotConnectedError(Mattress.receiver_error)
    return Mattress(ctx, profile, profile.receivers[role])


class Mattress(Receiver):
    receiver_error: ClassVar[str] = "mattress_receiver"

    acknowledged: ClassVar[bool] = False

    @staticmethod
    def private(data: bytes) -> bool:
        return data[:3] in wire.BODY_REPORTS

    def __init__(self, ctx: BuildContext, profile: app.App, receiver: app.Receiver) -> None:
        super().__init__(ctx.coordinator)
        self.app = profile
        self.role = receiver
        self.firmware: app.Firmware | None = None
        self.activated: bool | None = None
        self._asked = self._commanded = receiver.side

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.app.one_receiver

    @property
    def refused(self) -> bool:
        """Whether the app would refuse this firmware."""
        return (
            self.app.newest_major is not None
            and self.firmware is not None
            and self.firmware.major > self.app.newest_major
        )

    def usable(self) -> bool:
        return not self.refused and (not self.app.activation or self.activated is not False)

    def ready(self) -> Link:
        link = self.live()
        if self.refused:
            raise invalid("mattress_firmware_unsupported")
        return link

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self.firmware = self.activated = None

    # Reports

    def receive(self, link: Link, data: bytes) -> None:
        head, payload = data[:3], data[3:]
        if head == wire.MODE_PUSH and len(payload) >= 2:
            self._publish_modes(dict(enumerate(payload[:2])))
        elif head == wire.MODE_READ and payload:
            self._publish_modes({self._asked: payload[0]})
        elif head == wire.MODE and len(payload) >= 9:
            # A shorter reply carries no mode.
            self._publish_modes({self._commanded: payload[0]})
        elif head == self.app.version_head and len(payload) >= 3:
            self.firmware = app.Firmware(*payload[:3])
            updates = [FIRMWARE(str(self.firmware))]
            if self.app.feel:
                updates.append(FEEL(self.firmware.feel))
            self.forward_controller_state_updates(*updates)
        elif head == wire.ACTIVATION and payload and self.app.activation:
            self.activated = payload[0] == 1
            self.forward_controller_state_updates(
                ACTIVATED("active" if self.activated else "inactive")
            )
        elif head in (wire.RANGE, wire.SPEED) and payload:
            key, names = (RANGE, app.RANGES) if head == wire.RANGE else (SPEED, app.SPEEDS)
            level = min(max(payload[0] & 15, 1), 3)
            self.forward_controller_state_updates(key(names[level - 1]))
        if self.role.first or self.app.both_answer:
            if head == wire.CLOCK_REQUEST:
                self.answer(link, lambda: wire.clock(wire.CLOCK_REQUEST, dt_util.now()))
            elif head in wire.ANSWERED:
                self.answer(link, partial(wire.control, head, 1))
        if head in wire.CHECK_RESULTS:
            self.answer(link, partial(wire.control, head, 1))
        if not link.replies.full():
            link.replies.put_nowait(data)

    def _publish_modes(self, modes: dict[int, int]) -> None:
        updates: list[StateUpdate] = [
            sided(SMART_MODE, app.SIDES[side])(mode != 0) for side, mode in modes.items()
        ]
        self.forward_controller_state_updates(*updates)

    def expect_mode(self, side: int) -> None:
        """A mode reply names no side, so remember which one was asked for."""
        self._asked = side

    # Requests

    async def startup(self, link: Link) -> None:
        # A silent receiver still connects, and a manual refresh can ask it again.
        with suppress(ServiceValidationError):
            await self.refresh(link, track=False)

    async def refresh(self, link: Link, *, track: bool = True) -> None:
        async def ask(data: bytes, *, length: int = 1, attempts: int = 1) -> bytes:
            return await self.ask(
                link,
                data,
                length=length,
                attempts=attempts,
                timeout=self.app.timeout,
                track=track,
            )

        await self.pause(link, 0.2)
        if self.role.first:
            await self.send(link, wire.clock(wire.CLOCK, dt_util.now()), track=track)
        if self.app.activation:
            await ask(wire.control(wire.ACTIVATION), attempts=self.app.attempts)
        await ask(
            wire.short(self.app.version_head, self.role.side), length=3, attempts=self.app.attempts
        )
        if self.refused:
            return
        for side in self.role.modes:
            self.expect_mode(side)
            await ask(wire.control(wire.MODE_READ, side))
        for head in (wire.RANGE, wire.SPEED):
            await ask(wire.control(head))

    # Controls

    async def set_smart_mode(self, side: int, on: bool) -> None:
        link = self.ready()
        if self.app.activation:
            if self.activated is None:
                await self.ask(link, wire.control(wire.ACTIVATION), track=False)
            if not self.activated:
                raise invalid("mattress_inactive")
        self._commanded = side
        with self.sent_state(sided(SMART_MODE, app.SIDES[side])(on)):
            await self.submit(link, wire.control(wire.MODE, side, on))

    async def set_range(self, value: str) -> None:
        with self.sent_state(RANGE(value)):
            level = 0xF1 + app.RANGES.index(value)
            await self.submit(self.ready(), wire.control(wire.RANGE_SET, level))

    async def set_speed(self, value: str) -> None:
        with self.sent_state(SPEED(value)):
            level = 1 + app.SPEEDS.index(value)
            await self.submit(self.ready(), wire.control(wire.SPEED_SET, level))

    async def set_feel(self, value: str) -> None:
        with self.finish_on_stop():
            await self._switch_feel(self.ready(), value)

    async def _switch_feel(self, link: Link, value: str) -> None:
        await self.ask(link, wire.short(self.app.version_head, self.role.side), length=3)
        if self.firmware is None or self.firmware.feel == value:
            return
        if self.app.feel == "probed":
            reply = await self.ask(link, wire.control(wire.TEMPERATURE), length=4)
            if reply[3] != 1:
                raise invalid("mattress_feel_download")
        elif self.firmware.needs_update:
            raise invalid("mattress_feel_download")
        # MLS Sleep reads the resulting feel from the reply. 瑞梦思Sleep ignores its content.
        reported = self.app.feel == "probed"
        reply = await self.ask(
            link,
            wire.control(wire.FEEL, app.FEELS.index(value)),
            length=int(reported),
            timeout=1,
            attempts=app.FEEL_ATTEMPTS,
        )
        result = app.FEELS[reply[0] == 1] if reported else value
        self.forward_controller_state_updates(FEEL(result))

    async def activate(self) -> None:
        link = self.live()
        done = False
        link.clear()
        try:
            await self.send(link, wire.control(wire.ACTIVATION, 1))
            await self.wait(
                link,
                lambda data: data[:3] == wire.ACTIVATION and data[3:4] == b"\x01",
                app.ACTIVATION_WAIT,
            )
            done = True
        except TimeoutError as err:
            raise invalid("heka_reply") from err
        finally:
            if not done and self.app.undo_activation and self.owns(link):
                await self.send(link, wire.control(wire.ACTIVATION, 2), cleanup=True)

    async def calibrate_sensors(self) -> None:
        reply = await self.ask(self.ready(), wire.short(wire.SENSORS), timeout=app.CALIBRATION_WAIT)
        if reply[0] != 1:
            raise invalid("mattress_calibration")

    async def self_check(self, *, load: bool, proceed: bool) -> JsonObjectType:
        if load:
            raise self.not_supported("a load check")
        return await check.run(self, continue_if_occupied=proceed)

    @property
    def supports_clock_sync(self) -> bool:
        return self.role.first

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise self.not_supported("a clock")
        await self.submit(self.live(), wire.clock(wire.CLOCK, dt_util.now()))

    # Entities

    def _own_side(self) -> bool:
        """Settings without a side byte apply to the connected receiver's own side."""
        return self.command_side in (None, app.SIDES[self.role.side])

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        modes = self.role.modes
        if self.command_side in app.SIDES:
            modes = (app.SIDES.index(self.command_side),)

        async def change(controller: BedController, on: bool, *, side: int) -> None:
            await require_controller(controller, Mattress).set_smart_mode(side, on)

        return tuple(
            ControllerSwitchSpec(
                f"mattress_smart_mode_{app.SIDES[side]}",
                f"{SMART_MODE}_{app.SIDES[side]}" if len(modes) > 1 else str(SMART_MODE),
                partial(change, side=side),
                sided(SMART_MODE, app.SIDES[side]),
                icon="mdi:auto-mode",
                available_fn=lambda ctrl: require_controller(ctrl, Mattress).usable(),
                card=CARD_FIRMNESS,
            )
            for side in modes
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self._own_side():
            return ()

        async def choose(
            controller: BedController, value: str, *, setting: StateKey[str | None]
        ) -> None:
            bed = require_controller(controller, Mattress)
            await {RANGE: bed.set_range, SPEED: bed.set_speed, FEEL: bed.set_feel}[setting](value)

        offered: list[tuple[StateKey[str | None], tuple[str, ...]]] = []
        if self.app.tuning:
            offered += [(RANGE, app.RANGES), (SPEED, app.SPEEDS)]
        if self.app.feel:
            offered.append((FEEL, app.FEELS))
        return tuple(
            ControllerSelectSpec(
                str(key),
                str(key),
                key,
                options,
                partial(choose, setting=key),
                available_fn=lambda ctrl: not require_controller(ctrl, Mattress).refused,
                card=CARD_FIRMNESS,
            )
            for key, options in offered
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._own_side():
            return ()

        async def refresh(controller: BedController) -> None:
            bed = require_controller(controller, Mattress)
            await bed.refresh(bed.live())

        async def activate(controller: BedController) -> None:
            await require_controller(controller, Mattress).activate()

        async def calibrate(controller: BedController) -> None:
            await require_controller(controller, Mattress).calibrate_sensors()

        specs = [
            ControllerButtonSpec(
                "mattress_refresh",
                "Refresh mattress",
                refresh,
                translation_key="mattress_refresh",
                diagnostic=True,
                inspection=True,
                cancel_movement=False,
            )
        ]
        for offered, key, name, action, icon in (
            (self.app.activation, "mattress_activate", "Activate mattress", activate, "mdi:power"),
            (self.app.tuning, "mattress_calibrate", "Calibrate sensors", calibrate, "mdi:tune"),
        ):
            if offered:
                specs.append(
                    ControllerButtonSpec(
                        key,
                        name,
                        action,
                        icon,
                        key,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        config=True,
                    )
                )
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._own_side():
            return ()
        specs = [ControllerStateSensorSpec(str(FIRMWARE), str(FIRMWARE), FIRMWARE, "mdi:chip")]
        if self.app.activation:
            specs.append(
                ControllerStateSensorSpec(str(ACTIVATED), str(ACTIVATED), ACTIVATED, "mdi:lock")
            )
        return tuple(specs)
