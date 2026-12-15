"""LinkJapan HomeLink. Commands and replies both use manufacturer advertisements."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Final

from ...card import CardPlacement, CardSection
from ...codec import homelink as codec
from ...command_scheduler import note_frame_skipped, note_frame_written
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import homelink as app
from ..base import BedController
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    sleep_rate_sensor_spec,
)
from .transport import Session

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


_HEART: Final = StateKey[int | None]("heart_rate")
_BREATH: Final = StateKey[int | None]("breathing_rate")
_VERSION: Final = StateKey[int | None]("homelink_ota_version")
_UPDATE: Final = StateKey[int | None]("update_status")
_TYPE: Final = StateKey[int | None]("firmware_type")
_FIELDS: Final = {
    "weight": "mdi:weight",
    "body_move": "mdi:motion-sensor",
    "sleep_depth": "mdi:power-sleep",
    "sleep_state": "mdi:sleep",
    "apnea_count": "mdi:lungs",
    "error": "mdi:alert-circle-outline",
    "on_bed": "mdi:bed",
    "auto_drive": "mdi:bed-outline",
}
_KEYS: Final = {name: StateKey[int | None](f"homelink_{name}") for name in _FIELDS}


def _motor(axis: str) -> MotorControlSpec:
    up, down = f"{axis}_up", f"{axis}_down"
    return MotorControlSpec(
        axis,
        axis,
        lambda c: c.hold_control(up, 0),
        lambda c: c.hold_control(down, 0),
        lambda c: c.stop_all(),
        scheduler_resource="*",
        position_key=None if axis == "both" else axis,
        max_angle=app.MAX_ANGLES.get(axis, app.MAX_ANGLES["back"]),
        hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=None),
        timed_move_fn=lambda c, raise_motor, ms: c.hold_control(up if raise_motor else down, ms),
    )


def scene_button(identity: str, name: str, back: int, legs: int) -> ControllerButtonSpec:
    return ControllerButtonSpec(
        f"homelink_scene_{identity}",
        name,
        lambda c: c.set_motor_positions({"back": back, "legs": legs}),
        "mdi:bed",
        card=CardPlacement(CardSection.PRESETS),
        invalidates_position=True,
    )


class HomeLinkController(BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self.session: Session | None = None
        self.latest: codec.Readings | None = None
        self._misses = 0
        self._moving = False
        self._poll: asyncio.Task[codec.Readings | None] | None = None

    @property
    def uses_ble_connection(self) -> bool:
        return False

    @property
    def control_characteristic_uuid(self) -> str:
        return ""  # No characteristic on this transport.

    @property
    def requires_disconnected_transport(self) -> bool:
        return True

    @property
    def disconnected_transport_ready(self) -> bool:
        return self.session is not None and self.session.ready

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_reading(self) -> bool:
        return True

    @property
    def supports_direct_position_control(self) -> bool:
        return True

    @property
    def supports_combined_position_control(self) -> bool:
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(_motor(axis) for axis in ("back", "legs", "both"))

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.DIRECTIONS)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            scene_button(identity, **scene)
            for identity, scene in self._coordinator.entry.options.get(app.SCENES, {}).items()
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            sleep_rate_sensor_spec("heart_rate", "heart_rate", _HEART),
            sleep_rate_sensor_spec("breathing_rate", "breathing_rate", _BREATH),
            ControllerStateSensorSpec(
                _VERSION, _VERSION, _VERSION, "mdi:chip", attribute_keys=(_UPDATE, _TYPE)
            ),
            *(
                ControllerStateSensorSpec(key, key, key, _FIELDS[name])
                for name, key in _KEYS.items()
            ),
        )

    @property
    def allow_position_polling_during_commands(self) -> bool:
        return False

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        if self.session is not None:
            await self.read_positions()

    def on_disconnect(self) -> None:
        if self._poll:
            self._poll.cancel()
        if self.session:
            self.session.close()
            self.session = None

    async def read_positions(self, motor_count: int = 2) -> None:
        # Let a periodic tick refresh after a Stop or recall without holding the
        # command lock for the rest of its advertising window.
        if self.session is not None and not self.session.defer_poll:
            await self.capture_angles()

    async def capture_angles(self) -> codec.Readings | None:
        """Only a fresh pair may supply the other axis or a new saved position."""
        session = self.session
        if session is None or self._moving:
            return None
        try:
            if self._poll is None or self._poll.done():
                self._poll = asyncio.create_task(self._query(session))
                self._poll.add_done_callback(self._poll_finished)
            return await asyncio.shield(self._poll)
        except asyncio.CancelledError:
            if (task := asyncio.current_task()) is not None and task.cancelling():
                raise
            return None  # A movement superseded this poll.

    def _poll_finished(self, task: asyncio.Task[codec.Readings | None]) -> None:
        if self._poll is task:
            self._poll = None
        if not task.cancelled():
            task.exception()  # The last caller may have left during the exchange.

    async def _query(self, session: Session) -> codec.Readings | None:
        try:
            reply = await session.query(setup=False)
        except BedNotConnectedError:
            self._publish(None)
            raise
        if reply is None and session.defer_poll:
            return None  # A deferred query does not count as a missed reply.
        if not reply or not reply.data:
            self._misses += 1
            if self._misses % 4 == 0:
                session.listen(self._coordinator.hass)
            if self._misses > 12:
                self._publish(None)
            return None
        self._misses = 0
        self._publish(codec.readings(reply.data))
        return self.latest

    def _publish(self, sample: codec.Readings | None) -> None:
        self.latest = sample
        if sample is None:
            self._coordinator.clear_position_feedback(("back", "legs"))
        elif self._notify_callback is not None:
            self._notify_callback("back", sample.back)
            self._notify_callback("legs", sample.foot)
        self.forward_controller_state_updates(
            _HEART(sample.heart_rate if sample else None),
            _BREATH(sample.breathing_rate if sample else None),
            _VERSION(sample.ota_version if sample else None),
            _UPDATE(sample.ota_status if sample else None),
            _TYPE(sample.ota_type if sample else None),
            *(key(getattr(sample, name, None)) for name, key in _KEYS.items()),
        )

    async def _send(self, command: bytes, cancel: asyncio.Event) -> None:
        if cancel.is_set():
            note_frame_skipped()
            return
        if self.session is None:
            raise BedNotConnectedError("homelink_unavailable")
        if self._poll:
            self._poll.cancel()
        await self.session.control(command, cancel)
        note_frame_written(cancel)

    async def _release(self) -> None:
        # Each press-out schedules both requests, even when the first fails.
        loop = asyncio.get_running_loop()
        second = loop.time() + 2 * app.RELEASE_S
        try:
            await asyncio.sleep(app.RELEASE_S)
            await self._send(app.STOP, asyncio.Event())
            # The first packet needs a full interval on air after registration.
            second = loop.time() + app.RELEASE_S
        finally:
            await asyncio.sleep(max(0, second - loop.time()))
            await self._send(app.STOP, asyncio.Event())

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.DIRECTIONS or not 0 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("homelink_hold", limit=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        if (session := self.session) is None:
            raise BedNotConnectedError("homelink_unavailable")
        session.begin_hold()
        self._moving = True
        try:
            async with self.releasing(self._release):
                if self.latest is None:
                    raise BedNotConnectedError("homelink_unavailable")
                await self._send(app.DIRECTIONS[control], cancel)
                if ms := self.leased_hold_ms(duration_ms):
                    try:
                        async with asyncio.timeout(ms / 1000):
                            await cancel.wait()
                    except TimeoutError:
                        pass
        finally:
            session.end_hold()
            self._moving = False

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", 0)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", 0)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", 0)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", 0)

    async def stop_all(self) -> None:
        await self._send(app.STOP, asyncio.Event())

    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    async def move_head_up(self) -> None:
        raise self.not_supported("additional motors")

    move_head_down = move_feet_up = move_feet_down = move_head_up

    async def _recall(self, back: int, legs: int) -> None:
        if self.latest is None:
            raise BedNotConnectedError("homelink_unavailable")
        await self._send(codec.angles(back, legs), self._coordinator.cancel_command)

    async def preset_flat(self) -> None:
        await self._recall(*app.PRESETS["flat"])

    async def preset_reading(self) -> None:
        await self._recall(*app.PRESETS["reading"])

    async def set_motor_position(self, motor: str, position: int) -> None:
        await self.set_motor_positions({motor: position})

    async def set_motor_positions(self, positions: Mapping[str, int]) -> None:
        if not positions or positions.keys() - {"back", "legs"}:
            raise self.not_supported("additional motors")
        sample = await self.capture_angles() if len(positions) == 1 else self.latest
        if sample is None:
            raise BedNotConnectedError("homelink_unavailable")
        await self._recall(positions.get("back", sample.back), positions.get("legs", sample.foot))

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")
