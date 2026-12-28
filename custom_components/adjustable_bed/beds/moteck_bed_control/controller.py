"""Beds of the Moteck Bed Control app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError

from ...card import CARD_MASSAGE, CARD_MASSAGE_TIMER, CARD_PRESET_SAVE
from ...codec import moteck_bed_control as codec
from ...codec.moteck_bed_control import PositionAction, Step
from ...command_scheduler import note_frame_skipped
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import StateKey, StateUpdate, sided
from ...errors import BedNotConnectedError, invalid
from ...execution import HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import moteck_bed_control as app
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    MotorControlSpec,
)
from ..running_position import BOTH_SIDES, SIDES, RunningPosition, only_releases

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

HEAD_MASSAGE: Final = StateKey[bool | None]("moteck_bed_control_head_massage")
LEGS_MASSAGE: Final = StateKey[bool | None]("moteck_bed_control_legs_massage")
WAVE: Final = StateKey[str | None]("moteck_bed_control_wave")
MASSAGE_TIME: Final = StateKey[str | None]("moteck_bed_control_massage_time")
IN_SYNC: Final = StateKey[bool | None]("moteck_bed_control_in_sync")

_LOGGER = logging.getLogger(__name__)
_WRITE_TIMEOUT_S: Final = 2.0

type _Frames = Callable[[int], bytes]


async def _press(controller: BedController, *, control: str) -> None:
    count, _ = controller.motor_pulse_settings()
    # The first frame goes out one interval into the press.
    await controller.hold_control(control, min((count + 1) * app.REFRESH_MS, HOLD_CEILING_MS))


async def _time_motor(controller: BedController, up: bool, ms: int, *, motor: str) -> None:
    await controller.hold_control(f"{motor}_{'up' if up else 'down'}", ms)


def _bed(controller: BedController) -> MoteckBedControlController:
    return require_controller(controller, MoteckBedControlController)


async def _position(controller: BedController, *, name: str, action: PositionAction) -> None:
    await _bed(controller).position(name, action)


async def _confirm_first(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _wait(cancel: asyncio.Event, seconds: float) -> bool:
    """True if cancellation ended the delay."""
    if cancel.is_set():
        return True
    try:
        async with asyncio.timeout(max(0, seconds)):
            await cancel.wait()
    except TimeoutError:
        return False
    return True


class MoteckBedControlController(RunningPosition):
    """One link, and a side byte in every frame.

    Remote T1 has two sides. A command without a side goes to Bed 1, the app's choice
    at start. While the bed reports its sides in sync, every command does.
    """

    motor_frames = app.MOTOR_FRAMES
    position_frames = app.RECALL_FRAMES

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        remote = app.REMOTES.get(str(coordinator.entry.data.get(CONF_PRODUCT_TYPE, "")))
        if remote is None:
            raise invalid("moteck_bed_control_remote_required")
        self._remote = remote
        self._report: codec.Report | None = None
        self._set_up = False
        # Chosen massage minutes, by side. None is the whole bed.
        self._minutes: dict[str | None, int] = {}

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def sides_share_motor_timer(self) -> bool:
        return True

    @property
    def side_stop_ends_other_hold(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return self._remote.two_sided

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"setup_sent": self._set_up}

    # State kept across connections and restarts

    @property
    def retain_live_controller_offline(self) -> bool:
        return True

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {
            "set_up": self._set_up,
            "massage_minutes": {side or "bed": minutes for side, minutes in self._minutes.items()},
        }

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        self._set_up = state.get("set_up") is True
        minutes = state.get("massage_minutes")
        saved = minutes if isinstance(minutes, Mapping) else {}
        self._minutes = {
            side: value
            for side in (None, *SIDES)
            if (value := saved.get(side or "bed")) in app.MASSAGE_MINUTES
        }
        self.forward_controller_state_updates(*(
            sided(MASSAGE_TIME, side)(str(self._time(side)))
            for side in ((None, *SIDES) if self._remote.two_sided else (None,))
        ))

    # Connection

    def _characteristic(
        self, client: BleakClient | None, uuid: str, *properties: str
    ) -> BleakGATTCharacteristic:
        service = client.services.get_service(codec.SERVICE) if client is not None else None
        found = service.get_characteristic(uuid) if service is not None else None
        if found is None or not set(properties).intersection(found.properties):
            raise BedNotConnectedError("moteck_bed_control_gatt")
        return found

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Subscribe. The app finishes adding a bed with one frame, a second later."""
        writer = self._characteristic(self.client, codec.WRITE, "write-without-response", "write")
        self._write_with_response = "write-without-response" not in writer.properties
        await session.async_start_notify()
        if not self._set_up:
            await asyncio.sleep(app.SETUP_DELAY_MS / 1000)
            await self._write(self.client, codec.SETUP, asyncio.Event(), counted=False)
            self._set_up = True
            self._coordinator.save_app_state(self)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        client = self.client
        char = self._characteristic(client, codec.NOTIFY, "notify", "indicate")
        assert client is not None

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self.client is client:
                self.forward_raw_notification(codec.NOTIFY, bytes(data))
                self._receive(bytes(data))

        async with self._ble_lock:
            await client.start_notify(char, receive)

    async def stop_notify(self) -> None:
        await super().stop_notify()
        client = self.client
        if client is not None and client.is_connected:
            async with self._ble_lock:
                await client.stop_notify(self._characteristic(client, codec.NOTIFY, "notify", "indicate"))

    def _receive(self, data: bytes) -> None:
        if (report := codec.parse_report(data)) is None:
            return
        self._report = report
        updates: list[StateUpdate] = []
        for side in (None, *SIDES) if self._remote.two_sided else (None,):
            head, legs = report.massage[self._wire_sides(side)[0] - 1]
            updates += [sided(HEAD_MASSAGE, side)(head), sided(LEGS_MASSAGE, side)(legs)]
            if not (head or legs):
                updates.append(sided(WAVE, side)(None))
        if self._remote.two_sided:
            updates.append(IN_SYNC(report.in_sync))
        self.forward_controller_state_updates(*updates)

    def on_disconnect(self) -> None:
        """Forget what the bed reported. The next link starts from the app's assumptions."""
        self._report = None
        self.forward_controller_state_updates(
            IN_SYNC(None),
            *(
                sided(key, side)(None)
                for key in (HEAD_MASSAGE, LEGS_MASSAGE, WAVE) for side in (None, *SIDES)
            ),
        )

    # Sides

    @property
    def _separate(self) -> bool:
        """Whether the bed has two sides now. In sync, Bed 1 is the whole bed."""
        in_sync = self._report is not None and self._report.in_sync
        return self._remote.two_sided and not in_sync

    def _wire_sides(self, side: str | None) -> tuple[int, ...]:
        """The side bytes of a command for ``side``. The app selects one side at a time,
        so a command for both sends each its own frames."""
        if not self._separate:
            return (1,)
        return {"right": (2,), "both": (1, 2)}.get(side or "left", (1,))

    def _frame_side(self, frame: bytes) -> int:
        return frame[6] - 1 if self._separate and frame[2] != codec.ROUTINE else BOTH_SIDES

    def _scoped_side(self) -> int:
        """Without a side, a Stop also covers Bed 2: a routine moves both."""
        return SIDES.index(self.command_side) if (
            self._separate and self.command_side in SIDES
        ) else BOTH_SIDES

    def _starts_position(self, frame: bytes) -> bool:
        return super()._starts_position(frame) or (
            frame[2] == codec.ROUTINE and frame[3] in app.POSITIONS.values()
        )

    def _state[T](self, key: StateKey[T]) -> StateKey[T]:
        """The key of the side this command or entity is for."""
        return sided(key, self.command_side if self.command_side in SIDES else None)

    def _updates[T](self, key: StateKey[T], value: T) -> tuple[StateUpdate, ...]:
        """Updates for the command's side. One for the whole bed sets both sides too."""
        if self.command_side in SIDES:
            return (sided(key, self.command_side)(value),)
        return self._whole(key, value)

    def _whole[T](self, key: StateKey[T], value: T) -> tuple[StateUpdate, ...]:
        sides = (None, *SIDES) if self._remote.two_sided else (None,)
        return tuple(sided(key, side)(value) for side in sides)

    def _wave(self, wave: str | None) -> tuple[StateUpdate, ...]:
        """In sync, a wave chosen on either side runs on the whole bed."""
        return self._updates(WAVE, wave) if self._separate else self._whole(WAVE, wave)

    # Writes

    async def _write(
        self,
        client: BleakClient | None,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        counted: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        if client is None or self.client is not client or not client.is_connected:
            raise BedNotConnectedError
        await self._write_gatt_with_retry(
            codec.WRITE, frame, characteristic=self._characteristic(
                client, codec.WRITE, "write-without-response", "write"
            ),
            expected_client=client, cancel_event=cancel, response=self._write_with_response,
            settle_write=True, write_timeout=_WRITE_TIMEOUT_S, track_command_write=counted,
            on_submit=on_submit,
        )

    async def _send(self, frames: _Frames) -> None:
        client, cancel = self.client, self._coordinator.cancel_command
        for side in self._wire_sides(self.command_side):
            await self._write(client, frames(side), cancel)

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
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"{motor}_{direction}" for motor in self._remote.motors for direction in ("up", "down")
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control.replace("_", " "))
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        name, _, direction = control.rpartition("_")
        motor = self._remote.motors[name]
        client, cancel = self.client, self._coordinator.cancel_command
        sides = self._wire_sides(self.command_side)
        loop = asyncio.get_running_loop()
        due = loop.time()
        end = due + self.leased_hold_ms(duration_ms) / 1000
        moving = False

        def submitted() -> None:
            nonlocal moving
            moving = True

        async def release() -> None:
            if moving:
                # The bed can change its sync mode during the hold. The app then stops the
                # side it would select now, and the one it was moving must stop too.
                now = self._wire_sides(self.command_side)
                await self._end(client, tuple(dict.fromkeys(sides + now)), counted=False)

        async with self.releasing(release):
            # Even the shortest movement gets one frame.
            while (due := max(due + app.REFRESH_MS / 1000, loop.time())) + 1e-9 < end or not moving:
                if await _wait(cancel, due - loop.time()):
                    note_frame_skipped()
                    return
                for side in sides:
                    await self._write(
                        client, motor.frame(up=direction == "up", side=side), cancel,
                        on_submit=submitted,
                    )
            await _wait(cancel, end - loop.time())

    async def _stop_sides(
        self, client: BleakClient | None, sides: tuple[int, ...], *, counted: bool
    ) -> None:
        """The app's three STOP frames, for every side in turn."""
        release = asyncio.Event()
        loop = asyncio.get_running_loop()
        started = loop.time()
        failure: BleakError | None = None
        for index in range(app.STOP_FRAMES):
            await asyncio.sleep(max(0, started + index * app.REFRESH_MS / 1000 - loop.time()))
            for side in sides:
                try:
                    await self._write(client, codec.stop(side), release, counted=counted)
                except TimeoutError as err:
                    # The link stalled, so more writes would only stall too.
                    raise BedNotConnectedError from err
                except BleakError as err:
                    failure = failure or err
        if failure is not None:
            raise failure

    async def _end(
        self, client: BleakClient | None, sides: tuple[int, ...], *, counted: bool
    ) -> None:
        """Stop these sides, on a new link if theirs was lost. The app gives up there."""
        try:
            await self._stop_sides(client, sides, counted=counted)
            return
        except OSError:
            _LOGGER.debug("Could not stop on the original link, reconnecting", exc_info=True)
        except BleakError:
            if client is not None and self.client is client and client.is_connected:
                raise
            _LOGGER.debug("Lost the link while stopping, reconnecting", exc_info=True)
        try:
            bed = _bed(await self.reconnect_to_stop(client))
            await bed._stop_sides(bed.client, sides, counted=counted)
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err

    async def stop_all(self) -> None:
        client, sides = self.client, self._wire_sides(self.command_side)
        running = tuple(sorted(side + 1 for side in self._running_sides))
        unsided = self._separate and self.command_side is None and not only_releases()
        if unsided:
            # Controls without a side move Bed 1, but a routine moves both, maybe one from
            # before a restart.
            sides = self._remote.sides

        async def tap() -> None:
            for side in running if unsided else self._wire_sides(self.command_side):
                await self._write(
                    client, self._remote.motors["head"].frame(up=True, side=side),
                    asyncio.Event(), counted=False,
                )

        # The app has no key that stops a position. An owner taps a motor key.
        await self._press_then_stop(tap, lambda: self._end(client, sides, counted=True))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor, motor,
                partial(_press, control=f"{motor}_up"),
                partial(_press, control=f"{motor}_down"),
                lambda ctrl: ctrl.stop_all(),
                # The app has one motor timer for both sides: a new motor key replaces the held one.
                scheduler_resource="motor:*",
                hold=ControllerMotorHoldSpec(
                    f"{motor}_up", f"{motor}_down", stop_scope="side", press_hold_ms=None
                ),
                timed_move_fn=partial(_time_motor, motor=motor),
            )
            for motor in self._remote.motors
        )

    async def move_head_up(self) -> None:
        await _press(self, control="head_up")

    async def move_head_down(self) -> None:
        await _press(self, control="head_down")

    async def move_legs_up(self) -> None:
        await _press(self, control="legs_up")

    async def move_legs_down(self) -> None:
        await _press(self, control="legs_down")

    move_back_up, move_back_down = move_head_up, move_head_down
    move_feet_up, move_feet_down = move_legs_up, move_legs_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Positions

    async def position(self, name: str, action: PositionAction) -> None:
        await self._send(partial(codec.position, app.POSITIONS[name], action))

    async def preset_flat(self) -> None:
        await self.position("flat", PositionAction.RECALL)

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_zero_g(self) -> None:
        await self.position("zero_g", PositionAction.RECALL)

    @property
    def supports_preset_tv(self) -> bool:
        return True

    async def preset_tv(self) -> None:
        await self.position("tv", PositionAction.RECALL)

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    def _memory(self, slot: int) -> str:
        if slot not in (1, 2):
            raise self.not_supported(f"memory {slot}")
        return f"memory_{slot}"

    async def preset_memory(self, memory_num: int) -> None:
        await self.position(self._memory(memory_num), PositionAction.RECALL)

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset((1, 2))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self.position(self._memory(memory_num), PositionAction.SAVE)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(name: str, label: str) -> ControllerButtonSpec:
            key = f"program_{name}" if name.startswith("memory_") else f"moteck_bed_control_save_{name}"
            return save_button(
                key, f"Save {label}", _confirm_first,
                confirmed_press_fn=partial(_position, name=name, action=PositionAction.SAVE),
                enforce_confirmation=True, combine_sides=False,
            )

        def reset(name: str, label: str) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                f"moteck_bed_control_reset_{name}", f"Reset {label} to default", _confirm_first,
                icon="mdi:restore",
                translation_key="moteck_bed_control_reset",
                translation_placeholders={"preset": label},
                confirmed_press_fn=partial(_position, name=name, action=PositionAction.RESET),
                requires_confirmation=True, enforce_confirmation=True, combine_sides=False,
                card=CARD_PRESET_SAVE,
            )

        sleep = catalog_button(
            "moteck_bed_control_sleep", app.POSITION_NAMES["sleep"],
            partial(_position, name="sleep", action=PositionAction.RECALL),
            kind=Kind.PRESET, invalidates_position=True,
        )
        assert sleep is not None
        return (
            sleep,
            *(make(name, label) for make in (save, reset) for name, label in app.POSITION_NAMES.items()),
        )

    # Light. The bed does not report it.

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        """On and off name no side, so a side only has the light key."""
        return self.command_side not in SIDES

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return True

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_on(self) -> None:
        await self.run_routine(light="on")

    async def lights_off(self) -> None:
        await self.run_routine(light="off")

    async def lights_toggle(self) -> None:
        """The light key. What it does to the light depends on the bed."""
        with self.sent_state(UNDER_BED_LIGHTS_ON(None)):
            await self._send(codec.light_trigger)

    async def run_routine(
        self, *, light: str = "off", massage: str = "none", **options: Any
    ) -> None:
        """Set a position, massage and the light with one frame, as the app's reminders do."""
        if self.command_side in SIDES:
            raise invalid("moteck_bed_control_routine_side")
        updates = [UNDER_BED_LIGHTS_ON(None if light == "toggle" else light == "on")]
        if massage != "none":
            # A routine sets a wave's level. The app does not say which wave that is.
            updates += self._whole(WAVE, None)
        with self.sent_state(*updates):
            await self._write(
                self.client, app.routine(light=light, massage=massage, **options),
                self._coordinator.cancel_command,
            )

    # Massage. The bed reports only which zones run.

    @property
    def supports_massage(self) -> bool:
        return True

    auto_enable_massage = supports_massage

    @property
    def supports_massage_intensity_step_control(self) -> bool:
        return self._remote.two_sided

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return not self._remote.two_sided

    supports_foot_massage_intensity_step_control = supports_head_massage_intensity_step_control

    def _time(self, side: str | None) -> int:
        return self._minutes.get(side, app.MASSAGE_MINUTES[0])

    def _set_time(self, option: str) -> None:
        """A local choice. The next massage that starts sends it."""
        side = self.command_side if self.command_side in SIDES else None
        for item in (side,) if side is not None else (None, *SIDES):
            self._minutes[item] = int(option)
        self.forward_controller_state_updates(*self._updates(MASSAGE_TIME, option))

    async def _massage(self, frames: _Frames, *, gap_ms: int = 0) -> None:
        """Send a massage key, after the time when that side has no massage running."""
        client, cancel = self.client, self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        for side in self._wire_sides(self.command_side):
            if self._report is None or not any(self._report.massage[side - 1]):
                due = loop.time() + gap_ms / 1000
                # Both sides at once still start with the time each of them shows.
                chosen = SIDES[side - 1] if self.command_side == "both" else self.command_side
                await self._write(client, codec.massage_time(self._time(chosen), side), cancel)
                if gap_ms and await _wait(cancel, due - loop.time()):
                    note_frame_skipped()
                    return
            await self._write(client, frames(side), cancel)

    async def _step(self, key: str) -> None:
        if key.startswith("all_") is not self._remote.two_sided:
            raise self.not_supported("this massage zone")
        head, legs = app.STEPS[key]
        await self._massage(
            partial(codec.massage, head, legs), gap_ms=app.MASSAGE_TIME_GAP_MS
        )

    async def massage_intensity_up(self) -> None:
        await self._step("all_up")

    async def massage_intensity_down(self) -> None:
        await self._step("all_down")

    async def massage_head_up(self) -> None:
        await self._step("head_up")

    async def massage_head_down(self) -> None:
        await self._step("head_down")

    async def massage_foot_up(self) -> None:
        await self._step("legs_up")

    async def massage_foot_down(self) -> None:
        await self._step("legs_down")

    async def massage_off(self) -> None:
        with self.sent_state(*self._wave(None)):
            await self._send(partial(codec.massage, Step.OFF, Step.OFF))

    async def set_wave(self, wave: str) -> None:
        with self.sent_state(*self._wave(wave)):
            await self._massage(partial(codec.wave, int(wave)))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        async def select_time(_controller: BedController, option: str) -> None:
            self._set_time(option)

        return (
            ControllerSelectSpec(
                "moteck_bed_control_wave", "moteck_bed_control_wave", self._state(WAVE), app.WAVES,
                lambda ctrl, option: _bed(ctrl).set_wave(option),
                cancel_running=False, card=CARD_MASSAGE,
            ),
            ControllerSelectSpec(
                "moteck_bed_control_massage_time", "moteck_bed_control_massage_time",
                self._state(MASSAGE_TIME), tuple(str(value) for value in app.MASSAGE_MINUTES),
                select_time, local_select_fn=self._set_time, card=CARD_MASSAGE_TIMER,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        specs = tuple(
            ControllerStateBinarySensorSpec(
                key, key, self._state(key), "mdi:vibrate",
                entity_registry_enabled_default=True, entity_category=None, card=CARD_MASSAGE,
            )
            for key in (HEAD_MASSAGE, LEGS_MASSAGE)
        )
        if self._remote.two_sided:
            specs += (ControllerStateBinarySensorSpec(IN_SYNC, IN_SYNC, IN_SYNC, "mdi:link-variant"),)
        return specs
