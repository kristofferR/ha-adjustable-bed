"""Reverie Remote 1.2 sessions and app-specific Protocol 108 controls."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ...card import CARD_MASSAGE, memory_card
from ...codec import reverie as codec
from ...command_scheduler import current_command_context
from ...const import REVERIE_CHAR_UUID, REVERIE_SERVICE_UUID
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, bluetooth_errors_translated, failed, invalid
from ...execution import LATCHED_HOLD_CEILING_MS
from ...profiles import reverie_remote as app
from ...state_keys import LIGHT_LEVEL, LIGHT_TIMER_OPTION
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, massage_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from .controller import (
    MASSAGE_FOOT_INTENSITY,
    MASSAGE_HEAD_INTENSITY,
    ReverieCommands,
    ReverieController,
)
from .wave import WAVE_PATTERN

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ...execution import ExecutionCapabilities
    from ..lifecycle import ControllerSession

BACK_TARGET: Final = StateKey[int | None]("reverie_remote_back_target")
LEGS_TARGET: Final = StateKey[int | None]("reverie_remote_legs_target")


@dataclass(slots=True)
class _Link:
    session: ControllerSession
    client: BleakClient
    characteristic: BleakGATTCharacteristic
    response: bool
    generation: int
    timer_seconds: int | None = None
    subscribed: bool = False


class ReverieRemoteController(ReverieController):
    """Use Protocol 108 commands with the Remote app's own gesture and light rules."""

    read_positions = BedController.read_positions

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self.model = replace(
            self.model, comfort_settings=False, routines=False, alarms=False, dashboard_edit=False
        )
        self._link: _Link | None = None

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_direct_position_control(self) -> bool:
        # The app sends uncalibrated target percentages and receives no position.
        return False

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                position_key=None,
                timed_move_fn=lambda ctrl, up, ms, axis=spec.key: ctrl.hold_control(
                    f"{axis}_{'up' if up else 'down'}", ms
                ),
            )
            for spec in super().motor_control_specs
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENT) + tuple(app.HELD_PRESETS) + tuple(app.DIRECTIONAL_MASSAGE)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if key == "preset_flat":
            return ControllerHoldSpec("flat")
        if key == "preset_zero_g":
            return ControllerHoldSpec("zero_gravity")
        if key in app.DIRECTIONAL_MASSAGE:
            return ControllerHoldSpec(key)
        return None

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    def _is_current(self, link: _Link) -> bool:
        return self._link is link and link.session.is_current() and link.client.is_connected

    def _live(self) -> _Link:
        if (link := self._link) is None or not self._is_current(link):
            raise BedNotConnectedError
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        if (client := session.client) is None or not session.is_current():
            raise BedNotConnectedError
        characteristics = [
            char
            for service in client.services
            if service.uuid == REVERIE_SERVICE_UUID
            for char in service.characteristics
            if char.uuid == REVERIE_CHAR_UUID
        ]
        if len(characteristics) != 1:
            raise BedNotConnectedError("bed_missing_service")
        char = characteristics[0]
        response = "write-without-response" not in char.properties
        if response and "write" not in char.properties:
            raise BedNotConnectedError("bed_missing_service")
        self._link = _Link(session, client, char, response, self._coordinator.connection_generation)
        await session.async_start_notify()

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        """The app has no ordinary device-information read."""
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if link.subscribed or not {"notify", "indicate"}.intersection(
            link.characteristic.properties
        ):
            return

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._is_current(link):
                self.forward_raw_notification(REVERIE_CHAR_UUID, bytes(data), log_payload=False)

        # Status bytes are only diagnostic in the app. Delivery does not depend on them.
        with suppress(BleakError):
            await link.client.start_notify(link.characteristic, receive)
            link.subscribed = True

    async def stop_notify(self) -> None:
        if (link := self._link) is not None and link.subscribed:
            if self._is_current(link):
                await link.client.stop_notify(link.characteristic)
            link.subscribed = False

    def on_disconnect(self) -> None:
        self._link = None
        super().on_disconnect()

    async def _frame(
        self,
        link: _Link,
        payload: bytes,
        *,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        def admit() -> None:
            if not self._is_current(link):
                raise BedNotConnectedError

        await self._write_gatt_with_retry(
            REVERIE_CHAR_UUID,
            payload,
            characteristic=link.characteristic,
            response=link.response,
            expected_client=link.client,
            cancel_event=cancel,
            before_write=admit,
            on_submit=on_submit,
            on_write=on_write,
            track_command_write=track,
            settle_write=True,
            write_timeout=5,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # The reachable Remote gestures send once per press.
        await self._frame(self._live(), command, cancel=cancel_event)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("reverie_remote_hold_duration", limit=LATCHED_HOLD_CEILING_MS)
        self._check_lift_release()

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        duration = self.leased_hold_ms(duration_ms)
        if control in app.DIRECTIONAL_MASSAGE:
            await self._massage_step(control, duration)
            return
        opcode = (app.MOVEMENT | app.HELD_PRESETS)[control]
        await self._gesture(opcode, 0xFF, duration)

    async def _gesture(self, opcode: int, release_opcode: int, duration_ms: int = 0) -> None:
        link = self._live()
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        submitted = False
        motor = release_opcode == 0xFF

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if motor and context is not None:
                context.hold_owns_release = True

        async def send_release() -> None:
            await self._frame(
                link, codec.frame((release_opcode,)), cancel=asyncio.Event(), track=False
            )

        async def retry_release() -> None:
            try:
                await send_release()
            except (BleakError, OSError) as err:
                raise BedNotConnectedError("bed_stop_unconfirmed") from err

        async def release() -> None:
            if not submitted:
                return
            try:
                await send_release()
            except Exception as err:
                if motor:
                    self._coordinator.retain_failed_hold_release(retry_release)
                    if context is not None:
                        context.hold_cleanup_error = err
                raise
            if motor and context is not None:
                context.cleanup_stop_sent = True
                context.cleanup_stop_session = (link.generation, link)

        async with self.releasing(release):
            await self._frame(link, codec.frame((opcode,)), cancel=cancel, on_submit=mark_submitted)
            if submitted and duration_ms:
                with suppress(TimeoutError):
                    await asyncio.wait_for(cancel.wait(), duration_ms / 1000)

    def _check_lift_release(self) -> None:
        if self._coordinator.has_failed_hold_release:
            raise failed("bed_stop_unconfirmed")

    async def _move_linear(self, command_bytes: list[int]) -> None:
        self._check_lift_release()
        await self._gesture(command_bytes[0], 0xFF, self.leased_hold_ms(app.TAP_MS))

    async def _send_stop(self) -> None:
        with bluetooth_errors_translated():
            await super()._send_stop()

    async def _write_preset(self, command: list[int]) -> None:
        if command[0] in app.HELD_PRESETS.values():
            await self._move_linear(command)
        else:
            self._check_lift_release()
            await super()._write_preset(command)

    async def preset_memory(self, memory_num: int) -> None:
        self._check_lift_release()
        await super().preset_memory(memory_num)

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return True

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return True

    async def massage_head_up(self) -> None:
        await self._massage_step("massage_head_up")

    async def massage_head_down(self) -> None:
        await self._massage_step("massage_head_down")

    async def massage_foot_up(self) -> None:
        await self._massage_step("massage_foot_up")

    async def massage_foot_down(self) -> None:
        await self._massage_step("massage_foot_down")

    async def _massage_step(self, action: str, duration_ms: int = 0) -> None:
        key = (
            MASSAGE_HEAD_INTENSITY if action.startswith("massage_head") else MASSAGE_FOOT_INTENSITY
        )
        with self.sent_state(key(None)):
            await self._gesture(app.DIRECTIONAL_MASSAGE[action], app.MASSAGE_RELEASE, duration_ms)

    def massage_intensity_min(self, zone: str) -> int:
        return 1

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in ("head", "foot") or not 1 <= level <= 10:
            raise invalid("option_unavailable")
        head = zone == "head"
        key = MASSAGE_HEAD_INTENSITY if head else MASSAGE_FOOT_INTENSITY
        payload = (
            ReverieCommands.massage_head(level) if head else ReverieCommands.massage_foot(level)
        )
        link = self._live()
        with self.sent_state(key(level), is_current=lambda: self._is_current(link)):
            await self._frame(link, codec.frame(payload))

    async def massage_off(self) -> None:
        await self._stop_massage(self._live())

    async def _stop_massage(self, link: _Link) -> None:
        with self.sent_state(
            MASSAGE_HEAD_INTENSITY(None),
            MASSAGE_FOOT_INTENSITY(None),
            WAVE_PATTERN("off"),
            is_current=lambda: self._is_current(link),
        ):
            await self._frame(link, codec.frame(ReverieCommands.STOP_MASSAGE))

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return False

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                "reverie_massage_wave",
                "reverie_massage_wave",
                WAVE_PATTERN,
                tuple(app.WAVES),
                lambda ctrl, pattern: require_controller(ctrl, ReverieRemoteController)._select_wave(
                    pattern
                ),
                card=CARD_MASSAGE,
            ),
        )

    async def _select_wave(self, pattern: str) -> None:
        if pattern not in app.WAVES:
            raise invalid("option_unavailable")
        link = self._live()
        await self._stop_massage(link)
        if pattern != "off":
            with self.sent_state(WAVE_PATTERN(pattern), is_current=lambda: self._is_current(link)):
                await self._frame(link, codec.frame((app.WAVES[pattern],)))

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        # The final token of the 55 5B literal is replaced by the prefix's XOR.
        await self.write_command(codec.frame(()))

    @property
    def supports_light_level_control(self) -> bool:
        return True

    @property
    def supports_light_timer(self) -> bool:
        return True

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.LIGHT_TIMERS)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in app.LIGHT_TIMERS:
            raise invalid("option_unavailable")
        link = self._live()
        seconds = app.LIGHT_TIMERS[timer_option]

        def remember() -> None:
            link.timer_seconds = seconds

        with self.sent_state(
            LIGHT_TIMER_OPTION(timer_option), is_current=lambda: self._is_current(link)
        ):
            await self._frame(link, codec.nightlight_timeout(seconds), on_write=remember)

    async def set_light_level(self, level: int) -> None:
        if type(level) is not int or not 0 <= level <= codec.MAX_LIGHT_PROGRESS:
            raise invalid("option_unavailable")
        link = self._live()
        with self.sent_state(LIGHT_LEVEL(level), is_current=lambda: self._is_current(link)):
            await self._frame(link, codec.nightlight_brightness(level))
        # Preserve an unknown receiver timer. Replay an explicitly set timer on this link.
        if link.timer_seconds is not None:
            await self._frame(link, codec.nightlight_timeout(link.timer_seconds))

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            ControllerNumberSpec(
                "reverie_remote_back_target",
                "reverie_remote_back_target",
                BACK_TARGET,
                0,
                100,
                1,
                lambda ctrl, value: require_controller(ctrl, ReverieRemoteController)._set_target(
                    BACK_TARGET, 0x51, value
                ),
                native_unit_of_measurement="%",
                assumed_state=True,
            ),
            ControllerNumberSpec(
                "reverie_remote_legs_target",
                "reverie_remote_legs_target",
                LEGS_TARGET,
                0,
                100,
                1,
                lambda ctrl, value: require_controller(ctrl, ReverieRemoteController)._set_target(
                    LEGS_TARGET, 0x52, value
                ),
                native_unit_of_measurement="%",
                assumed_state=True,
            ),
        )

    async def _set_target(self, key: StateKey[int | None], opcode: int, value: float) -> None:
        if not 0 <= value <= 100 or not float(value).is_integer():
            raise invalid("option_unavailable")
        self._check_lift_release()
        target = int(value)
        link = self._live()
        with self.sent_state(key(target), is_current=lambda: self._is_current(link)):
            await self._frame(link, codec.frame((opcode, target)))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda ctrl: ctrl.program_memory(slot),
                translation_key=f"program_memory_{slot}",
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
                requires_confirmation=True,
                enforce_confirmation=True,
                icon="mdi:content-save",
                card=memory_card(slot, save=True),
            )

        flatten = catalog_button(
            "reverie_remote_flat_massage_off",
            "Flatten and stop massage",
            lambda ctrl: require_controller(ctrl, ReverieRemoteController)._flat_massage_off(),
            kind=Kind.PRESET,
        )
        assert flatten is not None
        return (
            *(save(slot) for slot in sorted(self.memory_slots_programmed_by_presets)),
            massage_button(
                "reverie_remote_full_body",
                "Full body massage",
                lambda ctrl: require_controller(ctrl, ReverieRemoteController)._full_body(),
            ),
            flatten,
        )

    async def _full_body(self) -> None:
        link = self._live()
        with self.sent_state(
            MASSAGE_FOOT_INTENSITY(10),
            MASSAGE_HEAD_INTENSITY(10),
            is_current=lambda: self._is_current(link),
        ):
            await self._frame(link, codec.frame(ReverieCommands.massage_foot(10)))
            await self._frame(link, codec.frame(ReverieCommands.massage_head(10)))

    async def _flat_massage_off(self) -> None:
        self._check_lift_release()
        link = self._live()
        await self._frame(link, codec.frame(ReverieCommands.PRESET_FLAT))
        await self._stop_massage(link)
