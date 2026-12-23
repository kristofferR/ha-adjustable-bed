"""The SleepSmart mattress pump: reserve one side, set both its zones, wait for them."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.exceptions import HomeAssistantError

from ...app_session import app_session
from ...card import CARD_FIRMNESS
from ...codec import air_pedic as wire
from ...codec.personal_comfort import Side
from ...controller_state import StateKey
from ...errors import failed, invalid
from ...profiles.air_pedic import Profile
from ...profiles.kingsdown import FIRMNESS_PRESETS, MAX_FIRMNESS, MIN_FIRMNESS
from ..base import BedController, require_controller
from ..cancellation import cancellable, settled
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
)
from ..personal_comfort.air import ADJUSTMENT
from ..personal_comfort.session import Owner
from .link import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_PORTS: Final = 4
_REPLY_S: Final = 5
# Home Assistant's limit, not the app's: it waits for as long as the page is open.
_ADJUST_S: Final = 300
_KEYS: Final = {
    (side, zone): StateKey[int | None](f"kingsdown_{side}_{zone}")
    for side in wire.SIDES
    for zone in ("middle", "ends")
}
_PRESETS: Final = {
    side: StateKey[str | None](f"kingsdown_{side}_preset") for side in wire.SIDES
}


@dataclass(slots=True)
class _Reservation:
    """The side a change may still hold on the pump. Outlives a dropped link."""

    side: Side | None = None


@dataclass(slots=True)
class _Request:
    side: Side
    replies: tuple[int, ...]
    frame: bytes | None = None
    done: asyncio.Event = field(default_factory=asyncio.Event)


async def _set(controller: BedController, value: float, *, side: Side, zone: str) -> None:
    await require_controller(controller, Pump).set_pressures(
        side, value if zone == "middle" else None, value if zone == "ends" else None
    )


async def _set_preset(controller: BedController, option: str, *, side: Side) -> None:
    level = FIRMNESS_PRESETS[option]
    await require_controller(controller, Pump).set_pressures(side, level, level, preset=option)


class Pump(Link):
    def __init__(self, coordinator: AdjustableBedCoordinator, profile: Profile) -> None:
        super().__init__(coordinator, profile)
        self._reservation = app_session(
            coordinator.hass, coordinator.address, ("kingsdown_pump",), _Reservation
        )
        self._buffer = bytearray()
        self._request: _Request | None = None
        self._asked = 0  # Pressure requests the pump has not answered yet.
        self._adjusting = False
        self._reset = False

    @property
    def requires_connection_reset(self) -> bool:
        return self._reset

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[()]:
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key,
                f"air_pedic_{side}_{zone}",
                key,
                MIN_FIRMNESS,
                MAX_FIRMNESS,
                1,
                partial(_set, side=side, zone=zone),
                # The pump adjusts one side at a time, so the next change waits.
                cancel_running=False,
                card=CARD_FIRMNESS,
            )
            for (side, zone), key in _KEYS.items()
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            ControllerSelectSpec(
                key,
                key,
                key,
                tuple(FIRMNESS_PRESETS),
                partial(_set_preset, side=side),
                cancel_running=False,
                card=CARD_FIRMNESS,
            )
            for side, key in _PRESETS.items()
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "kingsdown_adjustment",
                "personal_comfort_adjustment",
                ADJUSTMENT,
                "mdi:air-filter",
                entity_registry_enabled_default=True,
                card=CARD_FIRMNESS,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "kingsdown_refresh",
                "Refresh firmness",
                lambda c: require_controller(c, Pump).async_refresh_diagnostics(),
                diagnostic=True,
                inspection=True,
                translation_key="air_pedic_refresh",
            ),
        )

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._buffer.clear()
        self._adjusting = False
        if self._request is not None:
            self._request.done.set()
        self.forward_controller_state_updates(
            ADJUSTMENT(None),
            *(key(None) for key in _KEYS.values()),
            *(key(None) for key in _PRESETS.values()),
        )

    def _state(self, state: str) -> None:
        self._adjusting = state == "adjusting"
        self.forward_controller_state_updates(ADJUSTMENT(state))

    def receive(self, uuid: str, packet: bytes) -> None:
        for frame in wire.packets(self._buffer, packet):
            op = frame[2]
            if op == wire.PRESSURE:
                self._asked = max(0, self._asked - 1)
                self._pressures(frame)
            request = self._request
            if (
                request is not None
                and request.frame is None
                and op in request.replies
                # Replies come in order, so earlier requests are answered first.
                and (op != wire.PRESSURE or not self._asked)
                # A reply that names the other side answers another request.
                and (frame[7] not in (2, 3) or frame[7] == wire.SIDES[request.side])
            ):
                request.frame = frame
                request.done.set()

    def _pressures(self, frame: bytes) -> None:
        for side in wire.SIDES:
            if (value := _reading(frame, side)) is not None:
                self._show(side, value)
        if not self._adjusting:
            self._state("idle")

    def _show(self, side: Side, value: wire.Pressure) -> None:
        assert value.ends is not None
        self.forward_controller_state_updates(
            _KEYS[side, "middle"](_clamp(value.middle)), _KEYS[side, "ends"](_clamp(value.ends))
        )

    async def _exchange(
        self,
        owner: Owner,
        side: Side,
        frame: bytes,
        replies: tuple[int, ...],
        timeout: float,
        *,
        on_submit: Callable[[], None] | None = None,
        command: bool = True,
    ) -> bytes:
        request = _Request(side, replies)

        def arm() -> None:
            self._request = request
            if on_submit is not None:
                on_submit()

        try:
            async with asyncio.timeout(timeout):
                await self.transmit(
                    owner, wire.ANM_WRITE, frame, on_submit=arm, command=command
                )
                if not request.done.is_set():
                    await cancellable(request.done.wait(), owner.cancel)
            self.check_owner(owner)
            assert request.frame is not None
            return request.frame
        except TimeoutError as err:
            raise failed("air_pedic_reply") from err
        finally:
            self._request = None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        owner = self.capture()
        self.role(owner, self.profile.write)
        await self.subscribe(owner)
        if not self._subscriptions:
            raise invalid("action_rejected", reason=self.mismatch)
        if (side := self._reservation.side) is not None:
            # The link dropped during a change, so the pump may still be holding it.
            await self._stop(owner, side)
        self._state("idle")
        # The app shows the readings when they arrive and does not wait for them.
        for side in wire.SIDES:
            await self._ask(owner, side)

    def _count_ask(self) -> None:
        self._asked += 1

    async def _ask(self, owner: Owner, side: Side) -> None:
        frame = wire.anm(_PORTS, wire.PRESSURE, side)
        await self.transmit(
            owner, wire.ANM_WRITE, frame, command=False, on_submit=self._count_ask
        )

    async def _read(self, owner: Owner, side: Side) -> wire.Pressure | None:
        """This side's zones now, or None when the pump reports none."""
        frame = wire.anm(_PORTS, wire.PRESSURE, side)
        try:
            reply = await self._exchange(
                owner,
                side,
                frame,
                (wire.PRESSURE,),
                _REPLY_S,
                on_submit=self._count_ask,
                command=False,
            )
        except HomeAssistantError:
            self._asked = 0  # A reply that never came must not hold up the next read.
            raise
        return _reading(reply, side)

    @property
    def diagnostic_poll_interval(self) -> float:
        # The app asks for the shown side every second. This asks for both.
        return 2

    async def async_refresh_diagnostics(self) -> None:
        owner = self.capture()
        for side in wire.SIDES:
            await self._read(owner, side)

    def validate_targets(self, middle: float | None, ends: float | None) -> None:
        if middle is None and ends is None:
            raise invalid("action_rejected", reason="Choose a firmness target")
        for value in (middle, ends):
            if value is not None and (
                not float(value).is_integer() or not MIN_FIRMNESS <= value <= MAX_FIRMNESS
            ):
                raise invalid(
                    "value_out_of_range", min=MIN_FIRMNESS, max=MAX_FIRMNESS, step=1
                )

    async def set_pressures(
        self, side: Side, middle: float | None, ends: float | None, *, preset: str | None = None
    ) -> None:
        self.validate_targets(middle, ends)
        owner = self.capture()
        # The pump answers in order, so this reply also puts any answer to an earlier,
        # stopped change behind us.
        current = await self._read(owner, side)
        if middle is None or ends is None:
            # A target frame always carries both zones, so keep the other as it is now.
            if current is None or current.ends is None:
                raise failed("air_pedic_reply")
            middle = _clamp(current.middle) if middle is None else middle
            ends = _clamp(current.ends) if ends is None else ends
        target = wire.Pressure(int(middle), int(ends))
        try:
            await self._reserve(owner, side)
            self._state("adjusting")
            self.forward_controller_state_updates(_PRESETS[side](preset))
            frame = wire.anm(_PORTS, wire.TARGET, side, target)
            await self._exchange(owner, side, frame, (wire.COMPLETE,), _ADJUST_S)
            self._reservation.side = None
        except BaseException:
            if self._reservation.side is not None and self._linked(owner):
                self.forward_controller_state_updates(_PRESETS[side](None))
                await settled(self._stop(owner, side))
            raise
        # The pump has just said it is there. The next refresh reads it back.
        self._show(side, target)
        self._state("idle")

    async def _reserve(self, owner: Owner, side: Side) -> None:
        """Get the pump for one side. Targets are only sent after it answers yes."""

        def submitted() -> None:
            self._reservation.side = side
            self._reset = True

        frame = wire.anm(_PORTS, wire.RESERVE, side)
        reply = await self._exchange(
            owner, side, frame, (wire.RESERVE, wire.BUSY), _REPLY_S, on_submit=submitted
        )
        # A late answer to a request that gave up could pass for the next one's, so
        # only an answered request keeps this connection.
        self._reset = False
        if reply[2] == wire.BUSY:
            self._reservation.side = None
            self._state("busy")
            raise invalid("myisense_busy")

    def _linked(self, owner: Owner) -> bool:
        try:
            self.check_owner(owner, cleanup=True)
        except ConnectionError:
            return False
        return True

    async def _stop(self, owner: Owner, *sides: Side) -> None:
        # After a stop that failed, only a new connection may start another change:
        # it stops the reserved side first.
        reset, self._reset = self._reset, True
        for side in sides:
            frame = wire.anm(_PORTS, wire.STOP, side)
            await self.transmit(owner, wire.ANM_WRITE, frame, cleanup=True)
        self._reset = reset
        self._reservation.side = None
        self._state("idle")

    async def stop_all(self) -> None:
        # A remote may have started either side.
        await settled(self._stop(self.capture(), *wire.SIDES))

    async def _unsupported(self) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = _unsupported

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    program_memory = preset_memory


def _reading(frame: bytes, side: Side) -> wire.Pressure | None:
    """One side of a pressure reply. The app drops it unless both signed bytes are above zero."""
    value = wire.pressure(frame, side, _PORTS)
    assert value.ends is not None
    return value if 0 < value.middle < 128 and 0 < value.ends < 128 else None


def _clamp(value: int) -> int:
    return min(MAX_FIRMNESS, max(MIN_FIRMNESS, value))
