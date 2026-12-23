"""Auping beds controlled by the Smart Base remote."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ..card import CARD_PRESETS
from ..codec import auping as codec
from ..command_scheduler import note_frame_skipped
from ..const import BED_TYPE_AUPING
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import auping as app
from .base import BedController, require_controller
from .builder import BuildContext
from .cancellation import settled
from .catalog_buttons import save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .lifecycle import CapabilitySnapshotPolicy

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

SOFTWARE: Final = StateKey[str]("auping_software")
SERIAL: Final = StateKey[str]("auping_serial")
LEFT_VERSION: Final = StateKey[int | None]("left_control_box")
RIGHT_VERSION: Final = StateKey[int | None]("right_control_box")
REMOTE_1: Final = StateKey[str | None]("remote_1")
REMOTE_2: Final = StateKey[str | None]("remote_2")

_LOGGER = logging.getLogger(__name__)
_WRITE_TIMEOUT: Final = 5.0


class AupingController(BedController):
    """Each side of the bed has its own characteristics on one Bluetooth link."""

    def __init__(self, coordinator: AdjustableBedCoordinator, snapshot: Mapping[str, object] | None = None) -> None:
        super().__init__(coordinator)
        self._snapshot: dict[str, object] = dict(snapshot) if snapshot else {}
        self._layout = app.stored_layout(snapshot)
        # Set once. Each connection has its own controller.
        self._link_lost = asyncio.Event()

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.MOVE["left"]

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def side_stop_ends_other_hold(self) -> bool:
        # The other side may still be moving to a saved position.
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return self._layout is not None and self._layout.two_sided

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return dict(self._snapshot)

    # Startup

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Read the bed's layout, as the app does after connecting. Nothing notifies."""
        client = self.client
        if client is None:
            raise BedNotConnectedError
        async with self._ble_lock:
            data = await client.read_gatt_char(codec.INFO)
        try:
            info = codec.bed_info(bytes(data))
        except ValueError as err:
            raise BedNotConnectedError("auping_bed_information") from err
        self._snapshot = {
            "bed_type": info.bed_type,
            "left_motors": info.left_motors,
            "right_motors": info.right_motors,
        }
        self._layout = app.stored_layout(self._snapshot)
        session.persist_capability_snapshot()
        self.forward_controller_state_updates(
            SOFTWARE(info.software), SERIAL(info.serial),
            LEFT_VERSION(info.left_version), RIGHT_VERSION(info.right_version),
            REMOTE_1(info.remote_1), REMOTE_2(info.remote_2),
        )

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, object]:
        return self._snapshot

    def on_disconnect(self) -> None:
        self._link_lost.set()

    # Writes

    @property
    def _sides(self) -> tuple[codec.Side, ...]:
        """The sides this command moves, left first."""
        if self.command_side in codec.SIDES:
            return tuple(side for side in codec.SIDES if side == self.command_side)
        if self._layout is None:
            raise BedNotConnectedError
        return self._layout.sides

    async def _write_sides(
        self,
        characteristics: Mapping[codec.Side, str],
        frames: Sequence[tuple[codec.Side, bytes]],
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
        ended: Callable[[], bool] | None = None,
    ) -> None:
        """Write once per side, on the link the command started on."""
        client = self.client
        for side, frame in frames:
            if ended is not None and ended():
                note_frame_skipped()
                return
            await self._write_gatt_with_retry(
                characteristics[side], frame, cancel_event=cancel, expected_client=client,
                on_submit=on_submit, settle_write=True, write_timeout=_WRITE_TIMEOUT,
            )

    async def _stop_sides(self, sides: Sequence[codec.Side], *, track: bool) -> None:
        """Send STOP to every side, even when one of them fails."""
        error: Exception | None = None
        for side in sides:
            try:
                await self._write_gatt_with_retry(
                    codec.MOVE[side], codec.STOP, cancel_event=asyncio.Event(),
                    settle_write=True, write_timeout=_WRITE_TIMEOUT, track_command_write=track,
                )
            except (BleakError, OSError) as err:
                error = err
        if error is not None:
            raise error

    async def _release(self, sides: Sequence[codec.Side]) -> None:
        """Stop a movement, on a new link if its own was lost.

        The bed moves until STOP, and nothing shows that a lost link ends it.
        """
        try:
            await self._stop_sides(sides, track=False)
            return
        except (BleakError, OSError):
            _LOGGER.debug("Could not stop on the original link, reconnecting", exc_info=True)
        try:
            if not await self._coordinator.async_ensure_connected(reset_timer=False):
                raise BedNotConnectedError
            controller = self._coordinator.controller
            if controller is None:
                raise BedNotConnectedError
            await require_controller(controller, AupingController)._stop_sides(sides, track=False)
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err

    async def _move(self, frame: bytes, duration_ms: int | None = None) -> None:
        """Write one frame to the chosen sides.

        A held movement ends in STOP, whatever ends it. Without a duration the bed
        finishes the move itself, and STOP follows only a press that did not get
        through whole, so a choice of both sides never moves one of them alone.
        """
        sides = self._sides
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started: float | None = None
        finished = False

        def submitted() -> None:
            nonlocal started
            if started is None:
                started = loop.time()

        def ended() -> bool:
            # A slow write on the left can outlast a short press.
            return (
                duration_ms is not None and started is not None
                and loop.time() >= started + duration_ms / 1000
            )

        async def release() -> None:
            if started is not None and not finished:
                await self._release(sides)

        async with self.releasing(release):
            await self._write_sides(
                codec.MOVE, [(side, frame) for side in sides], cancel,
                on_submit=submitted, ended=ended,
            )
            if duration_ms is None:
                finished = not cancel.is_set()
            elif started is not None:
                await self._hold(cancel, started + duration_ms / 1000 - loop.time())
                if self._link_lost.is_set():
                    raise BedNotConnectedError

    async def _hold(self, cancel: asyncio.Event, seconds: float) -> None:
        """Wait for the end of a press. A lost link ends it at once, to send STOP on a new one."""
        endings = [asyncio.create_task(event.wait()) for event in (cancel, self._link_lost)]
        try:
            await asyncio.wait(
                endings, timeout=max(0, seconds), return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for ending in endings:
                ending.cancel()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    # Movement

    @property
    def _motors(self) -> tuple[str, ...]:
        return (*self._layout.motors, app.ALL) if self._layout is not None else ()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{motor}_{direction}" for motor in self._motors for direction in ("up", "down"))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._move(app.MOVEMENTS[control], self.leased_hold_ms(duration_ms))

    async def stop_all(self) -> None:
        await self._stop_sides(self._sides, track=True)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                motor, motor,
                lambda ctrl: ctrl.hold_control(up, app.TAP_MS),
                lambda ctrl: ctrl.hold_control(down, app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=app.TAP_MS),
                timed_move_fn=lambda ctrl, raises, ms: ctrl.hold_control(up if raises else down, ms),
            )

        return tuple(spec(motor) for motor in self._motors)

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        raise self.not_supported("independent foot movement")

    move_feet_down = move_feet_up
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Saved positions

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise self.not_supported("a flat position")

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return app.MEMORY_SLOTS

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, app.MEMORY_SLOTS + 1))

    def _check_slot(self, slot: int) -> None:
        if type(slot) is not int or not 1 <= slot <= app.MEMORY_SLOTS:
            raise self.not_supported(f"memory {slot}")

    async def preset_memory(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        await self._move(codec.recall(memory_num, both_sides=len(self._sides) == 2))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        sides = self._sides
        frame = codec.store(memory_num, both_sides=len(sides) == 2)
        await self._write_sides(
            codec.STORE, [(side, frame) for side in sides], self._coordinator.cancel_command
        )

    # Anti-snore

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_anti_snore(self) -> None:
        """The slightly lifted position the app starts its snore detection from."""
        await self._move(codec.ANTI_SNORE)

    async def anti_snore_nudge(self) -> None:
        await self._move(codec.ANTI_SNORE_NUDGE)

    async def set_anti_snore_lift(self, lifted: bool) -> None:
        """Lift the back, or lower it again. Only another command ends a lift."""
        await self._move(codec.ANTI_SNORE_LIFT if lifted else codec.ANTI_SNORE_LOWER)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "auping_anti_snore_lift", "auping_anti_snore_lift",
                lambda ctrl, on: require_controller(ctrl, AupingController).set_anti_snore_lift(on),
                icon="mdi:bed-outline",
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "auping_anti_snore_nudge", "Anti-snore nudge",
                lambda ctrl: require_controller(ctrl, AupingController).anti_snore_nudge(),
                translation_key="auping_anti_snore_nudge", card=CARD_PRESETS,
            ),
            *(
                save_button(
                    f"program_memory_{slot}", f"Save to memory {slot}",
                    lambda ctrl, n=slot: ctrl.program_memory(n),
                    confirmed_press_fn=lambda ctrl, n=slot: ctrl.program_memory_confirmed(n),
                    icon="mdi:content-save", requires_confirmation=True, enforce_confirmation=True,
                )
                for slot in sorted(self.memory_slots_programmed_by_presets)
            ),
        )

    # Alarm

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability()

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Set one alarm on the chosen sides and clear the other side, as the app does.

        Turning it off always clears both sides.
        """
        frame = codec.ALARM_OFF
        sides = self._sides
        if alarm.enabled:
            at = alarm.occurrence()
            offset = at.utcoffset()
            assert offset is not None  # The request's reference time has a zone.
            frame = codec.alarm(codec.alarm_seconds(
                at.weekday(), at.hour * 60 + at.minute, int(offset.total_seconds())
            ))
        await settled(self._write_alarm(
            [(side, frame if side in sides else codec.ALARM_OFF) for side in codec.SIDES],
            clearing=not alarm.enabled,
        ))

    async def _write_alarm(
        self, frames: Sequence[tuple[codec.Side, bytes]], *, clearing: bool
    ) -> None:
        """Once the first side is written, finish the second: a Stop must not leave half an alarm."""
        client = self.client
        cancel = self._coordinator.cancel_command
        admit = ALARM_WRITE_ADMISSION.get()
        written = False
        error: Exception | None = None

        def submitted() -> None:
            nonlocal written
            written = True

        for side, frame in frames:
            try:
                await self._write_gatt_with_retry(
                    codec.ALARM[side], frame, cancel_event=asyncio.Event() if written else cancel,
                    expected_client=client, before_write=None if written else admit,
                    on_submit=submitted, write_timeout=_WRITE_TIMEOUT,
                )
            except (BleakError, OSError) as err:
                if not clearing:
                    raise
                # One side that refuses must not keep the other side's alarm on.
                error = err
            if not written:
                break
        if error is not None:
            raise error

    # Bed information

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "auping_software", "auping_software", SOFTWARE, "mdi:chip",
                attribute_keys=(LEFT_VERSION, RIGHT_VERSION, REMOTE_1, REMOTE_2),
            ),
            ControllerStateSensorSpec("auping_serial", "auping_serial", SERIAL, "mdi:identifier"),
        )


async def build_controller(ctx: BuildContext) -> AupingController:
    return AupingController(ctx.coordinator, ctx.stored_capabilities(BED_TYPE_AUPING))
