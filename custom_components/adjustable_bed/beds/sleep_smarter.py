"""Sleep Smarter (Ormatek): latched motors, ordered command sequences and no feedback."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..app_session import app_session
from ..card import CARD_MASSAGE, memory_card
from ..codec import sleep_smarter as codec
from ..command_scheduler import Delivery, current_command_context, delivered, note_frame_skipped
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import sleep_smarter as app
from ..state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from .base import BedController, require_controller
from .catalog_buttons import Kind, catalog_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

WAVE: Final = StateKey[str | None]("sleep_smarter_wave")
FIRMWARE: Final = StateKey[str | None]("sleep_smarter_firmware")
_HEAD: Final = massage_intensity("head")
_FEET: Final = massage_intensity("foot")
# Host-side bound: a read or write that stalls must not hold back the stop frame.
_IO_TIMEOUT_S: Final = 2.0


@dataclass
class _Massage:
    """The wave and levels the app's massage page keeps and a timer sends again."""

    wave: int = 0
    head: int = 0
    feet: int = 0


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    is_current: Callable[[], bool]


class SleepSmarterController(BedController):
    """One start frame moves a motor until the stop frame. The bed reports nothing."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._next_write_at = 0.0
        self._firmware: str | None = None
        self._status: bytes | None = None
        self._massage = app_session(
            coordinator.hass, str(coordinator.address), ("sleep_smarter",), _Massage
        )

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
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {
            "firmware": self._firmware,
            # The app never decodes this status.
            "status": self._status.hex() if self._status is not None else None,
        }

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Set the clock, read the firmware and subscribe, as the app does."""
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        service = client.services.get_service(codec.SERVICE)
        writer = service.get_characteristic(codec.WRITE) if service is not None else None
        if writer is None or not {"write", "write-without-response"}.intersection(writer.properties):
            raise BedNotConnectedError("bed_missing_service")
        self._next_write_at = 0.0
        self._link = link = _Link(client, writer, session.is_current)
        await self._send(link, codec.clock(dt_util.now()), asyncio.Event(), own_frame=False)
        await self._read_firmware(link)
        await session.async_start_notify()

    async def _read_firmware(self, link: _Link) -> None:
        await self._pause(asyncio.Event())
        try:
            async with asyncio.timeout(_IO_TIMEOUT_S), self._ble_lock:
                raw = bytes(await link.client.read_gatt_char(codec.FIRMWARE))
        except BleakError, TimeoutError:
            # Its commands do not need the version.
            _LOGGER.debug("Could not read the firmware version", exc_info=True)
            return
        finally:
            self._start_pause()
        self._firmware = codec.parse_firmware(raw)
        self.forward_controller_state_update(FIRMWARE, self._firmware)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # The app reads only the firmware version, during startup.

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        link = self._live()
        await self._pause(asyncio.Event())

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            self._status = bytes(data)
            self.forward_raw_notification(codec.NOTIFY, self._status)

        try:
            await link.client.start_notify(codec.NOTIFY, receive)
        except BleakError, TimeoutError:
            # Nothing the bed sends is needed to control it.
            _LOGGER.debug("Status subscription unavailable", exc_info=True)

    async def stop_notify(self) -> None:
        await super().stop_notify()
        if (link := self._link) is not None and link.client.is_connected:
            with suppress(BleakError):
                await link.client.stop_notify(codec.NOTIFY)

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.is_current():
            raise BedNotConnectedError
        return link

    def _start_pause(self) -> None:
        self._next_write_at = asyncio.get_running_loop().time() + app.WRITE_GAP_MS / 1000

    async def _pause(self, cancel: asyncio.Event) -> None:
        """Keep the app's pause after the previous write or read."""
        if (gap := self._next_write_at - asyncio.get_running_loop().time()) > 0:
            with suppress(TimeoutError):
                async with asyncio.timeout(gap):
                    await cancel.wait()

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        own_frame: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        try:
            await self._pause(cancel)
        except asyncio.CancelledError:
            if own_frame:
                note_frame_skipped()
            raise

        def check_link() -> None:
            if self._live() is not link:
                raise BedNotConnectedError

        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if on_submit is not None:
                on_submit()

        try:
            await self._write_gatt_with_retry(
                codec.WRITE,
                frame,
                cancel_event=cancel,
                # The app leaves the write type to Android, which prefers no response.
                response="write-without-response" not in link.writer.properties,
                characteristic=link.writer,
                expected_client=link.client,
                before_write=check_link,
                on_submit=mark_submitted,
                settle_write=True,
                write_timeout=_IO_TIMEOUT_S,
                track_command_write=own_frame,
            )
        finally:
            if submitted:
                self._start_pause()  # Also after a failure: the bed may have the frame.

    async def _sequence(self, *frames: bytes) -> None:
        """Send an app sequence in order, up to a STOP or a newer command."""
        link = self._live()
        last = len(frames) - 1
        for index, frame in enumerate(frames):
            try:
                await self._send(link, frame, self._coordinator.cancel_command)
            except asyncio.CancelledError:
                if index < last:
                    note_frame_skipped()
                raise

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    # Motors

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                lambda ctrl, k=axis: ctrl.hold_control(f"{k}_up", app.TAP_MS),
                lambda ctrl, k=axis: ctrl.hold_control(f"{k}_down", app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                # One frame carries both motors, so a new start replaces the other one.
                scheduler_resource="motor:*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up",
                    f"{axis}_down",
                    start_delay_ms=app.START_DELAY_MS,
                    stop_scope="side",
                    press_hold_ms=app.TAP_MS,
                    # The start delay tells a touch from a hold. Other presses are deliberate.
                    press_is_native=True,
                ),
                timed_move_fn=lambda ctrl, up, ms, k=axis: ctrl.hold_control(
                    f"{k}_{'up' if up else 'down'}", ms
                ),
            )
            for axis in ("head", "feet")
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOTIONS)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOTIONS:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Start a motor once, then stop it on release. Nothing repeats meanwhile."""
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        release_at: float | None = None

        def started() -> None:
            nonlocal release_at
            release_at = asyncio.get_running_loop().time() + self.leased_hold_ms(duration_ms) / 1000

        async def release() -> None:
            if release_at is None:
                return
            await self._stop_motors(link)
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            await self._send(link, app.MOTIONS[control], cancel, on_submit=started)
            if release_at is not None:
                with suppress(TimeoutError):
                    async with asyncio.timeout_at(release_at):
                        await cancel.wait()

    async def _stop_motors(self, link: _Link) -> None:
        """Send the stop frame, again if the write failed: the motors run until it arrives.

        A second one does nothing if the first reached the bed after all.
        """
        error: Exception | None = None
        for _ in range(app.STOP_ATTEMPTS):
            try:
                await self._send(link, codec.STOP, asyncio.Event(), own_frame=False)
                return
            except (BleakError, ConnectionError, TimeoutError) as err:
                error = err
        raise BedNotConnectedError("bed_stop_unconfirmed") from error

    async def stop_all(self) -> None:
        """Stop both motors and cancel a running preset."""
        link = self._live()
        context = current_command_context()
        if context is None or not any(
            hold.cleanup_stop_sent for hold in context.preempted_contexts
        ):
            await self._stop_motors(link)  # Else the hold this STOP ended just did.
        await self._send(link, codec.auto_mode(0), asyncio.Event(), own_frame=False)

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        await self.hold_control("feet_up", app.TAP_MS)

    async def move_feet_down(self) -> None:
        await self.hold_control("feet_down", app.TAP_MS)

    move_back_up, move_back_down = move_head_up, move_head_down
    move_legs_up, move_legs_down = move_feet_up, move_feet_down
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Presets and the favorite

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    async def recall_preset(self, name: str) -> None:
        await self._sequence(*app.preset(name))

    async def preset_flat(self) -> None:
        await self.recall_preset("flat")

    async def preset_zero_g(self) -> None:
        await self.recall_preset("zero_g")

    async def preset_tv(self) -> None:
        await self.recall_preset("tv")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def quiet_sleep(controller: BedController) -> None:
            await require_controller(controller, SleepSmarterController).recall_preset("quiet_sleep")

        spec = catalog_button(
            "preset_quiet_sleep", "Quiet sleep", quiet_sleep, kind=Kind.PRESET, icon="mdi:sleep"
        )
        assert spec is not None
        return (
            spec,
            ControllerButtonSpec(
                "program_memory_1",
                "Save memory 1",
                lambda ctrl: ctrl.program_memory(1),
                "mdi:content-save",
                translation_key="program_memory_1",
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(1),
                requires_confirmation=True,
                enforce_confirmation=True,
                card=memory_card(1, save=True),
            ),
        )

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1})

    @property
    def memory_slot_count(self) -> int:
        return 1

    def _require_favorite(self, memory_num: int) -> None:
        if memory_num != 1:
            raise self.not_supported(f"memory preset {memory_num}")

    async def preset_memory(self, memory_num: int) -> None:
        self._require_favorite(memory_num)
        await self._sequence(codec.recall(app.FAVORITE))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._require_favorite(memory_num)
        await self._sequence(codec.store(app.FAVORITE))

    # Light and clock

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    async def _set_light(self, on: bool) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(on)):
            await self._sequence(*app.light(on))

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._sequence(codec.clock(dt_util.now()))

    # Massage

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "massage",
                "massage",
                lambda ctrl, on: require_controller(ctrl, SleepSmarterController).set_massage(on),
                state_key=MASSAGE_ACTIVE,
                assumed_state=True,
                cancel_running=False,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                WAVE,
                WAVE,
                WAVE,
                tuple(map(str, app.WAVES)),
                lambda ctrl, option: require_controller(ctrl, SleepSmarterController).set_wave(option),
                cancel_running=False,
                card=CARD_MASSAGE,
            ),
        )

    async def set_massage(self, on: bool) -> None:
        """Off is the app's All Stop. Its phone alarm sends on alone."""
        updates = [MASSAGE_ACTIVE(on)] if on else [MASSAGE_ACTIVE(False), MASSAGE_TIMER_MINUTES(None)]
        with self.sent_state(*updates):
            await self._sequence(codec.massage(on))

    async def set_wave(self, option: str) -> None:
        if option not in map(str, app.WAVES):
            raise invalid("option_unavailable")
        chosen = _Massage(int(option), app.LEVEL_MAX, app.LEVEL_MAX)
        await self._run_massage(chosen, app.wave(chosen.wave))

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in app.TIMERS:
            raise invalid("option_unavailable")
        page = self._massage
        levels = (page.head, page.feet) if page.head or page.feet else (app.LEVEL_MAX,) * 2
        chosen = _Massage(page.wave, *levels)
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._run_massage(chosen, app.timer(minutes, chosen.wave, chosen.head, chosen.feet))

    async def _run_massage(self, chosen: _Massage, frames: tuple[bytes, ...]) -> None:
        """Send a sequence that ends with this wave and these levels, and remember them."""

        def remember(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                page = self._massage
                page.wave, page.head, page.feet = chosen.wave, chosen.head, chosen.feet

        with (
            delivered(remember),
            self.sent_state(
                MASSAGE_ACTIVE(True),
                WAVE(str(chosen.wave) if chosen.wave else None),
                _HEAD(chosen.head),
                _FEET(chosen.feet),
            ),
        ):
            await self._sequence(*frames)

    @property
    def supports_massage_intensity_control(self) -> bool:
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["head", "foot"]

    @property
    def massage_intensity_max(self) -> int:
        return app.LEVEL_MAX

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in self.massage_intensity_zones or not 0 <= level <= app.LEVEL_MAX:
            raise invalid("option_unavailable")

        def remember(delivery: Delivery) -> None:
            if delivery is not Delivery.SENT:
                return
            if zone == "head":
                self._massage.head = level
            else:
                self._massage.feet = level

        build = codec.massage_head if zone == "head" else codec.massage_feet
        with delivered(remember), self.sent_state(massage_intensity(zone)(level)):
            await self._sequence(build(level))

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.TIMERS)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False  # The app has no timer off. The Massage switch stops everything.

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (ControllerStateSensorSpec(FIRMWARE, FIRMWARE, FIRMWARE, "mdi:chip"),)
