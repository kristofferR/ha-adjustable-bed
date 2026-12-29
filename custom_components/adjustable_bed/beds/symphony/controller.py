"""Symphony's model gates and session over the shared Keeson word controller."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final, Literal

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.const import EntityCategory
from homeassistant.exceptions import ServiceValidationError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability
from ...app_session import app_session
from ...card import (
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_MASSAGE_TIMER,
    CARD_PRESET_SAVE,
    CARD_PRESETS,
    CARD_UTILITY,
)
from ...codec import keeson, okin_nframe, okin_soundwave
from ...command_scheduler import Delivery, command_frames_not_counted, delivered, note_frame_skipped
from ...const import (
    CONF_BLE_DEVICE_NAME,
    CONF_PRODUCT_TYPE,
    CONF_PROTOCOL_VARIANT,
    CONF_SYMPHONY_SIDE,
)
from ...controller_state import StateKey, sided, sided_updates
from ...errors import BedNotConnectedError, invalid
from ...profiles import symphony as app
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import attempt_all, cancellable, settled
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..keeson.controller import KeesonController, _wait_unless_cancelled
from ..lifecycle import ControllerSession
from . import state
from . import state_keys as k

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from .services import AlarmFields

NUS = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
INFORMATION = "0000180a-0000-1000-8000-00805f9b34fb"
FIRMWARE = "00002a26-0000-1000-8000-00805f9b34fb"
PROTOCOL = "00002a27-0000-1000-8000-00805f9b34fb"
# Milliseconds from the end of the move, and the frames due then.
type Releases = tuple[tuple[int, tuple[bytes, ...]], ...]


@dataclass
class LocalSession:
    child: bool = False


_MAINTENANCE_BUTTONS: Final = frozenset({
    "refresh", "alarm_refresh", "diagnostic", "light_refresh", "refresh_settings",
})

# Massage on/off and sonic on/off are the massage switches.
_SWITCHED_MASSAGE: Final = frozenset({"on", "off", "sonic_on", "sonic_off", "bed_on", "bed_off"})
_MASSAGE_LABELS: Final = {
    "head_strength": "Cycle head massage strength",
    "foot_strength": "Cycle foot massage strength",
    "intensity_up": "Massage intensity up",
    "intensity_down": "Massage intensity down",
    "timer": "Cycle massage timer",
    "wave_next": "Next massage wave",
    "wave_previous": "Previous massage wave",
    "bed_head_strength": "Cycle head vibration strength",
    "bed_foot_strength": "Cycle foot vibration strength",
    "bed_timer": "Cycle vibration timer",
    "bed_wave_next": "Next vibration wave",
}
_PRESET_NAMES: Final = {"zero_g": "zero gravity", "anti_snore": "anti-snore", "tv": "TV"}


class SymphonyController(KeesonController):
    """Independent product/selector, captured releases and current-link state."""

    # No motor-position reader or telemetry is inherited from the word family.
    read_positions = BedController.read_positions

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        profile: app.SymphonyProfile,
        *,
        previous_selector: int | None = None,
    ) -> None:
        super().__init__(coordinator, char_uuid=NUS_WRITE)
        self.profile = app.word_profile(profile)
        self.app = profile
        self._previous_selector = previous_selector
        sides = (1, 2) if self.supports_single_address_pairing else (profile.side,)
        self.position_frames = frozenset(
            app.preset(profile, key, side)
            for key in profile.presets if profile.rtg or profile.preset_wire(key) != "P2"
            for side in sides
        )
        if self.position_frames:
            axes = (*profile.product.axes, *(("head_foot",) if profile.product.combined else ()))
            self.motor_frames = frozenset(
                app.movement(profile, axis, up, side)
                for side in sides for axis in axes for up in (True, False)
            )
        self.local = app_session(
            coordinator.hass, coordinator.address, ("symphony", profile.key), LocalSession
        )
        self._link: BleakClient | None = None
        self._writer: BleakGATTCharacteristic | None = None
        self._reader: BleakGATTCharacteristic | None = None
        self._generation = 0
        self._ready = False
        self._assembler = state.Assembler()
        self._old_massage: dict[int, bytes] = {}
        self._alarm_cache: bytes | None = None
        self._alarm_received = asyncio.Event()
        self._alarm_at: float | None = None
        self._soundwave_alarm_enabled: bool | None = None
        self._sonic_state: state.Massage | None = None
        self._light: state.Light | None = None
        self._light_received = asyncio.Event()
        self._massage_received = asyncio.Event()
        self._firmware: str | None = None
        self._protocol: str | None = None
        self.forward_controller_state_updates(k.CHILD("on" if self.local.child else "off"))

    @property
    def control_characteristic_uuid(self) -> str:
        return str(self._writer.uuid) if self._writer is not None else NUS_WRITE

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.app.product.page in ("split_p1", "split_p3")

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return "memory_1" in self.app.presets

    @property
    def memory_slot_count(self) -> int:
        return 2 if "memory_2" in self.app.presets else int(self.supports_memory_presets)

    @property
    def supports_memory_programming(self) -> bool:
        return "memory_1" in self.app.saves

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.app.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.app.presets

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.app.presets

    @property
    def supports_preset_lounge(self) -> bool:
        return False

    @property
    def supports_lights(self) -> bool:
        return self.app.product.light

    @property
    def supports_light_toggle_control(self) -> bool:
        return False  # This app's explicit spec owns its toggle or fixed P2 actions.

    @property
    def supports_massage(self) -> bool:
        return self.app.sonic or self.app.product.massage is not None

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def persisted_app_state_key(self) -> str:
        return self.app.key

    @property
    def previous_app_state_key(self) -> str | None:
        if self._previous_selector is None or self._previous_selector == self.app.selector:
            return None
        return replace(self.app, selector=self._previous_selector).key

    @property
    def persisted_app_state(self) -> dict[str, bool]:
        return {"child": self.local.child}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        child = state.get("child", False)
        if set(state) - {"child"} or type(child) is not bool:
            raise ValueError("Invalid Symphony local child-mode preference")
        self.local.child = child
        self.forward_controller_state_updates(k.CHILD("on" if child else "off"))

    def _side(self) -> int:
        return (
            1
            if self.command_side == "left"
            else 2
            if self.command_side == "right"
            else self.app.side
        )

    def _frame_side(self, frame: bytes) -> int:
        if self.supports_single_address_pairing:
            return self._side() - 1
        return super()._frame_side(frame)

    def _admit(self) -> None:
        if self.local.child:
            raise ValueError("Symphony local child mode is on")
        if not self._ready or self.client is not self._link:
            raise ConnectionError("Symphony session is no longer current")

    def validate_command(self) -> None:
        self._admit()

    def validate_light(self, color: int, brightness: int) -> None:
        self._admit()
        if (
            self.app.product.page != "soundwave"
            or not 1 <= color <= 7
            or not 20 <= brightness <= 80
        ):
            raise ValueError("Choose a color from 1 to 7 and a brightness from 20 to 80. Only SoundWave bed models have this light")

    def _roles(self) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Symphony is disconnected")
        self._writer = self._reader = None
        # Preserve the app's iteration overwrite, including independently
        # selected write and notify roles when both transports are present.
        for service in client.services:
            uuid = str(service.uuid).lower()
            if uuid in (NUS, keeson.JALON_WRITE_SERVICE):
                found = service.get_characteristic(NUS_WRITE if uuid == NUS else keeson.JALON_WRITE)
                if found is not None:
                    self._writer = found
            if uuid in (NUS, keeson.JALON_NOTIFY_SERVICE):
                found = service.get_characteristic(
                    NUS_NOTIFY if uuid == NUS else keeson.JALON_NOTIFY
                )
                if found is not None:
                    self._reader = found
        if self._writer is None or self._reader is None:
            raise ConnectionError("Symphony requires a recognized write and notification role")
        if "write" not in self._writer.properties:
            raise ConnectionError("Symphony requires acknowledged GATT writes")

    async def write_command(
        self,
        command: bytes | Callable[[], bytes],
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        on_submit: Callable[[], None] | None = None,
        wall_clock_pacing: bool = False,
        guard_child: bool = False,
    ) -> None:
        if not self._ready or self._writer is None or self._link is None:
            raise ConnectionError("Symphony session is unavailable")
        generation = self._generation

        def current() -> None:
            if not self._ready or generation != self._generation:
                raise ConnectionError("Queued write belongs to an earlier Symphony session")
            if guard_child and self.local.child:
                note_frame_skipped()
                self._admit()

        def build(factory: Callable[[], bytes]) -> bytes:
            try:
                return factory()
            except (ValueError, ServiceValidationError):
                note_frame_skipped()
                raise

        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            command if isinstance(command, bytes) else b"",
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=True,
            characteristic=self._writer,
            expected_client=self._link,
            before_write=current,
            command_factory=None if isinstance(command, bytes) else partial(build, command),
            wall_clock_pacing=wall_clock_pacing,
            on_submit=on_submit,
        )

    async def _cleanup(
        self, releases: Releases, generation: int, client: BleakClient | None
    ) -> None:
        loop = asyncio.get_running_loop()
        started = loop.time()

        async def send(delay_ms: int, frame: bytes) -> None:
            if delay_ms:
                await asyncio.sleep(max(0, started + delay_ms / 1000 - loop.time()))
            if generation != self._generation or not self._ready or self.client is not client:
                raise BedNotConnectedError  # The bed did not get all of its Stop.
            await self.write_command(frame, cancel_event=asyncio.Event())

        # The scheduler lane remains owned until this captured release ends.
        await settled(
            attempt_all(partial(send, delay, frame) for delay, frames in releases for frame in frames)
        )

    async def _hold_frame(
        self, frame: bytes, duration_ms: int, releases: Releases
    ) -> None:
        self._admit()
        event, generation, client = self._coordinator.cancel_command, self._generation, self._link
        deadline = asyncio.get_running_loop().time() + duration_ms / 1000
        budget = asyncio.timeout_at(deadline)
        try:
            async with budget:
                await self.write_command(frame, guard_child=True)
                await _wait_unless_cancelled(event, deadline - asyncio.get_running_loop().time())
        except TimeoutError:
            if not budget.expired():
                raise
        finally:
            await self._cleanup(releases, generation, client)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        axes = (*self.app.product.axes, *(("head_foot",) if self.app.product.combined else ()))
        return tuple(f"{axis}_{direction}" for axis in axes for direction in ("up", "down"))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in self.held_control_options
            or isinstance(duration_ms, bool)
            or not 100 <= duration_ms <= 30000
        ):
            raise ValueError("Choose a motor this bed offers and a duration from 0.1 to 30 seconds")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        axis, direction = control.rsplit("_", 1)
        side = self._side()
        await self._hold_frame(
            app.movement(self.app, axis, direction == "up", side),
            self.leased_hold_ms(duration_ms),
            app.releases(self.app, side, (axis,)),
        )

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if direction is None:
            await self.stop_all()
        else:
            count, delay = self.motor_pulse_settings()
            await self.hold_control(
                f"{motor}_{'up' if direction else 'down'}", max(100, min(30000, count * delay))
            )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        axes = (*self.app.product.axes, *(("head_foot",) if self.app.product.combined else ()))
        return tuple(
            MotorControlSpec(
                axis,
                "symphony_" + axis,
                lambda ctrl, axis=axis: selected(ctrl)._move_motor(axis, True),
                lambda ctrl, axis=axis: selected(ctrl)._move_motor(axis, False),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up", f"{axis}_down", stop_scope="side", press_hold_ms=None
                ),
            )
            for axis in axes
        )

    async def stop_all(self) -> None:
        side, generation, client = self._side(), self._generation, self._link
        releases = app.releases(self.app, side, self.app.product.axes)

        if self.app.rtg or not self._position_may_run:
            await self._cleanup(releases, generation, client)
            return

        async def release() -> None:
            first = releases[0][0]
            await self._cleanup(
                tuple((delay - first, frames) for delay, frames in releases), generation, client
            )

        tap = app.movement(self.app, "head", True, side)
        await self._press_then_stop(
            lambda: self.write_command(tap, cancel_event=asyncio.Event()),
            release,
            interval_s=0.2,
        )

    async def recall(self, name: str, *, save: bool = False) -> None:
        self._admit()
        side = self._side()
        frame = app.preset(self.app, name, side, save=save)
        if self.app.rtg or self.app.product.page == "soundwave":
            await self.write_command(frame, guard_child=True)
        else:
            # Explicit HA taps have no artificial Android gesture duration.
            # Preserve the page's release after both recall and HILO Save.
            generation, client = self._generation, self._link
            try:
                await self.write_command(frame, guard_child=True)
            finally:
                await self._cleanup((app.stops(self.app, side),), generation, client)

    async def _preset(self, preset: str) -> None:
        await self.recall(preset)

    async def preset_memory(self, memory_num: int) -> None:
        await self.recall(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        await self.recall(f"memory_{memory_num}", save=True)

    def _clock_frames(self) -> tuple[bytes, ...]:
        frame = app.clock(self.app.selector, dt_util.now())
        return (frame, frame) if self.app.selector == 4 else (frame,)

    async def sync_clock(self) -> None:
        generation = self._generation
        for frame in self._clock_frames():
            if generation != self._generation:
                return
            await self.write_command(frame)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    def _state_query(self) -> bytes | None:
        if self.app.rtg and self.app.selector == 4:
            return None  # The P1 zero word is a motor STOP on these models.
        return (
            okin_soundwave.query(7)
            if self.app.sonic
            else app.encode_word("P1", 0)
            if self.app.selector == 4
            else okin_nframe.request(0xB0)
        )

    async def query_state(self) -> None:
        generation = self._generation
        if (frame := self._state_query()) is not None:
            await self.write_command(frame)
        if self.app.sonic and generation == self._generation:
            await self.write_command(okin_soundwave.query(6))

    async def _on_current_link(self, generation: int, delay: float) -> bool:
        cancel = self._coordinator.cancel_command
        await _wait_unless_cancelled(cancel, delay)
        return not cancel.is_set() and generation == self._generation and self._ready

    async def _wait_for_feedback(self, received: asyncio.Event, generation: int) -> None:
        async with asyncio.timeout(2):
            await cancellable(received.wait(), self._coordinator.cancel_command)
        if generation != self._generation or not self._ready or self.client is not self._link:
            raise BedNotConnectedError

    async def _query_selector6_state(self, *, include_alarm: bool = False) -> None:
        generation = self._generation
        loop = asyncio.get_running_loop()
        repeat_at = loop.time() + 0.3
        pending = okin_nframe.request(0xB0)
        await self.write_command(pending)
        if include_alarm:
            pending = self._alarm_query()
            await self.write_command(pending)
        # Both submissions own the command lane. The alarm query replaces the
        # pending state request before the 300 ms callback reads it.
        if await self._on_current_link(generation, repeat_at - loop.time()):
            await self.write_command(pending)
            if include_alarm:
                await self.query_alarm()

    async def refresh_state(self) -> None:
        if self.app.selector == 6 and self.supports_single_address_pairing:
            await self._query_selector6_state(include_alarm=True)
        elif self.app.selector == 6 and self.app.product.massage is not None:
            await self._query_selector6_state()
        elif self.app.product.page == "rtg4200":
            await self._refresh_massage()
        else:
            await self.query_state()

    async def refresh_settings(self) -> None:
        generation = self._generation
        loop = asyncio.get_running_loop()
        repeat_at = loop.time() + 0.3
        state_query = okin_nframe.request(0xB0)
        await self.write_command(state_query)
        if self.app.selector == 9:
            await self.write_command(okin_soundwave.query(7))
            await self.write_command(okin_soundwave.query(6))
            return
        await self.write_command(state_query)
        pending = state_query
        if self.app.selector == 8:
            pending = okin_soundwave.query(6)
            await self.write_command(pending)
        if await self._on_current_link(generation, repeat_at - loop.time()):
            await self.write_command(pending)

    async def _refresh_massage(
        self, release: Releases = (), *, generation: int | None = None, premier_start: bool = False,
    ) -> None:
        if generation is not None and generation != self._generation:
            if release:
                raise BedNotConnectedError
            return
        generation, client = self._generation, self._link
        selector = self.app.selector
        if selector == 4:
            # The generic P1 state request is only sent on the Kingsdown split page.
            await self._cleanup(release, generation, client)
            return
        frame = okin_soundwave.query(7) if selector == 9 else okin_nframe.request(0xB0)
        loop = asyncio.get_running_loop()
        started = loop.time()
        repeat_at = started + (1 if selector == 5 else 0.3)
        try:
            await self.write_command(frame)
        finally:
            if release:
                await self._cleanup(release, generation, client)
        # Premier stages STOP, then replaces it with checkState before the
        # 100 ms callback runs. Both pending-slot callbacks reread the query.
        if premier_start and await self._on_current_link(generation, started + 0.1 - loop.time()):
            await self.write_command(frame)
        if selector != 9 and await self._on_current_link(generation, repeat_at - loop.time()):
            await self.write_command(frame)

    def _alarm_query(self) -> bytes:
        return (
            okin_soundwave.query(3, (1,))
            if self.app.product.page == "soundwave"
            else keeson.checked(b"\xe1\x80\x03")
            if self.app.selector == 4
            else okin_nframe.request(0xC0)
        )

    async def query_alarm(self) -> None:
        await self.write_command(self._alarm_query())

    def alarm_frame(
        self,
        *,
        enabled: bool,
        hour: int,
        minute: int,
        week: int,
        mode: str,
        side: int | None = None,
    ) -> bytes:
        self._admit()
        side = self._side() if side is None else side
        if self.app.product.page == "soundwave" and not enabled and not self._soundwave_alarm_enabled:
            raise invalid("symphony_alarm_not_enabled")
        if self._needs_split_alarm_cache(enabled):
            if self._alarm_at is None or asyncio.get_running_loop().time() - self._alarm_at > 30:
                raise ValueError(
                    "Refresh current-session split alarm state before changing either side"
                )
            if (
                enabled
                and self.app.product.page == "split_p3"
                and state.opposite_alarm_conflict(self._alarm_cache, side, hour, minute)
            ):
                raise ValueError("The opposite side already has an enabled alarm at that time")
        return app.alarm(
            self.app,
            enabled=enabled,
            hour=hour,
            minute=minute,
            week=week,
            mode=mode,
            side=side,
            cache=self._alarm_cache,
        )

    def _needs_split_alarm_cache(self, enabling: bool) -> bool:
        return self.app.product.page == "split_p1" or (
            self.app.product.page == "split_p3" and (enabling or self.app.selector != 6)
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        modes = self.app.alarm_modes
        if not modes:
            return None
        return AlarmCapability(wake_actions=modes, weekdays=True, cancel_running=True, resource=None)

    def alarm_frames(
        self, *, sides: tuple[int, ...], enabled: bool, hour: int, minute: int, week: int, mode: str
    ) -> tuple[bytes, ...]:
        fields: AlarmFields = {
            "enabled": enabled,
            "hour": hour,
            "minute": minute,
            "week": week,
            "mode": mode,
        }
        frames = tuple(self.alarm_frame(side=side, **fields) for side in sides)
        if self.app.product.page == "split_p1":
            # Both changes share one complete table, so the second side cannot
            # restore peer fields from the pre-request notification cache.
            frame = self._alarm_cache
            for side in sides:
                frame = app.alarm(self.app, side=side, cache=frame, **fields)
            assert frame is not None
            return (frame,)
        if self.app.product.page == "split_p3" and len(sides) > 1 and enabled:
            raise ValueError(
                "The two sides cannot have the same alarm time. Set the alarm on one side"
            )
        return frames

    async def _submit_timed_frame(
        self, frame: bytes | Callable[[], bytes], *, guard_child: bool = False,
    ) -> float | None:
        loop = asyncio.get_running_loop()
        submitted: float | None = None

        def record_submission() -> None:
            nonlocal submitted
            submitted = loop.time()

        await self.write_command(frame, on_submit=record_submission, guard_child=guard_child)
        return submitted

    async def _prepare_timed_alarm(self, generation: int) -> bool:
        if not await self._on_current_link(generation, 0.2):
            return False
        loop = asyncio.get_running_loop()
        submitted = loop.time()
        query = self._alarm_query()
        # P1 submits both copies of one clock snapshot as a single stage.
        # Space each query from the latest submission even if the lane was busy.
        for delay, frame in (
            *((0, clock) for clock in self._clock_frames()), (0.1, query), (0.1, query)
        ):
            if not await self._on_current_link(generation, submitted + delay - loop.time()):
                return False
            at = await self._submit_timed_frame(frame)
            if at is None:
                return False
            submitted = at
        return True

    async def prepare_alarm(self, *, enabling: bool = True) -> None:
        generation = self._generation
        self._alarm_received.clear()
        self._alarm_cache, self._alarm_at = None, None
        if self.app.product.page == "soundwave":
            await self.write_command(app.clock(9, dt_util.now()))
            if generation != self._generation:
                raise BedNotConnectedError
            if not enabling and self.app.sonic:
                await self.write_command(self._alarm_query(), on_submit=self._alarm_received.clear)
                try:
                    await self._wait_for_feedback(self._alarm_received, generation)
                except TimeoutError as error:
                    raise invalid("symphony_alarm_not_enabled") from error
            else:
                await self.query_alarm()
        elif self.app.timed_alarm_page:
            if not await self._prepare_timed_alarm(generation):
                return
        else:
            await self.sync_clock()
            for _ in range(2):
                if not await self._on_current_link(generation, 0.1):
                    return
                await self.query_alarm()
        if self._needs_split_alarm_cache(enabling):
            try:
                await self._wait_for_feedback(self._alarm_received, generation)
            except TimeoutError as error:
                raise ValueError(
                    "No complete split alarm response; peer state remains unknown"
                ) from error

    async def set_alarm(
        self,
        *,
        enabled: bool,
        hour: int,
        minute: int,
        week: int,
        mode: str,
        sides: tuple[int, ...] | None = None,
    ) -> None:
        alarm_sides = sides or (self._side(),)
        fields: AlarmFields = {"enabled": enabled, "hour": hour, "minute": minute, "week": week, "mode": mode}
        frames: tuple[bytes | Callable[[], bytes], ...] = self.alarm_frames(sides=alarm_sides, **fields)
        if self._needs_split_alarm_cache(enabled) or (self.app.product.page == "soundwave" and not enabled):
            # Feedback can change while this waits for the GATT lane. P1 also
            # carries the other side's fields in its outgoing alarm table.
            def current_frame(index: int) -> bytes:
                return self.alarm_frames(sides=alarm_sides, **fields)[index]

            frames = tuple(partial(current_frame, index) for index in range(len(frames)))
        generation, client = self._generation, self._link
        if self.app.timed_alarm_page:
            loop = asyncio.get_running_loop()
            split_kgd = self.app.product.page == "split_p1"
            for frame in frames:
                submitted = await self._submit_timed_frame(frame, guard_child=True)
                if submitted is None:
                    return
                if enabled and split_kgd:
                    delays = (0.1, 0.3)
                else:
                    delays = (0.3, 0.3) if enabled or split_kgd else (0.3,)
                for delay in delays:
                    if not await self._on_current_link(generation, submitted + delay - loop.time()):
                        return
                    await self.query_alarm()
            return
        for frame in frames:
            if generation != self._generation:
                return
            await self.write_command(frame, guard_child=True)
            if self.app.product.page != "soundwave":
                await _wait_unless_cancelled(self._coordinator.cancel_command, 0.3)
                if generation != self._generation or client is not self._link:
                    return
                await self.write_command(frame, guard_child=True)
        if generation == self._generation:
            await self.query_alarm()

    async def set_privacy(self, enabled: bool) -> None:
        if self.app.selector not in (2, 9):
            raise ValueError(
                "This bed model has no privacy settings"
            )
        frame = (
            okin_soundwave.record(7, 2, (int(enabled),))
            if self.app.selector == 9
            else okin_nframe.parameter_record(0xB2, (int(enabled),))
        )
        generation = self._generation
        await self.write_command(frame)
        if generation == self._generation:
            await self.query_state()

    async def configure_snore(
        self, *, enabled: bool, axis: str, strength: int, demo: bool = False
    ) -> None:
        self._admit()
        generation = self._generation
        frame = app.anti_snore(self.app, enabled=enabled, axis=axis, strength=strength, demo=demo)

        def mark_demo() -> None:
            self._position_started(self._frame_side(frame))

        on_submit = mark_demo if demo and not self.app.sonic else None
        await self.write_command(frame, on_submit=on_submit, guard_child=True)
        if not self.app.sonic:
            await _wait_unless_cancelled(self._coordinator.cancel_command, 0.3)
            if generation != self._generation:
                return
            await self.write_command(frame, on_submit=on_submit, guard_child=True)
        if generation == self._generation and (query := self._state_query()) is not None:
            await self.write_command(query)

    async def set_light(self, *, color: int | None = None, brightness: int | None = None) -> None:
        self._admit()
        generation = self._generation
        if self.app.product.page != "soundwave":
            raise ValueError("This product's light has no color/brightness controls")
        if color is not None and brightness is not None:
            await self._write_soundwave_light(app.light(color, brightness))
            return
        if not self.app.sonic:
            raise invalid("symphony_light_settings_unreported")
        with command_frames_not_counted():
            await self.write_command(okin_soundwave.query(4), on_submit=self._light_received.clear)
        try:
            await self._wait_for_feedback(self._light_received, generation)
        except TimeoutError as error:
            raise ValueError(
                "No fresh light state; explicitly provide both color and brightness"
            ) from error

        def frame() -> bytes:
            current = self._light
            if current is None:
                raise ValueError(
                    "Refresh light state first, or explicitly provide both color and brightness"
                )
            return app.light(
                current.color if color is None else color,
                current.brightness if brightness is None else brightness,
            )

        await self._write_soundwave_light(frame)

    async def change_light(self, change: Literal["color", "brightness"]) -> None:
        self._admit()
        if self.app.product.page != "soundwave":
            raise ValueError("This product's light has no color/brightness controls")

        def frame() -> bytes:
            current = self._light
            color, brightness = (current.color, current.brightness) if current else (0, 0)
            return app.change_light(color, brightness, change=change)

        await self._write_soundwave_light(frame)

    async def _write_soundwave_light(self, frame: bytes | Callable[[], bytes]) -> None:
        generation = self._generation
        await self.write_command(frame, guard_child=True)
        if generation == self._generation:
            await self.write_command(okin_soundwave.query(4))

    def _light_off_frame(self) -> bytes:
        if self._light is None or not self._light.on:
            raise invalid("symphony_light_not_on")
        return app.light_power(False)

    async def light_action(self, on: bool | None) -> None:
        self._admit()
        if not self.app.product.light:
            raise ValueError("The selected product has no light control")
        if self.app.product.page == "soundwave":
            if on is None:
                raise ValueError("Choose the explicit light On or Off action")
            if on:
                await self._write_soundwave_light(app.light_power(True))
                return
            if self.app.sonic and (self._light is None or not self._light.on):
                generation = self._generation
                with command_frames_not_counted():
                    await self.write_command(okin_soundwave.query(4), on_submit=self._light_received.clear)
                try:
                    await self._wait_for_feedback(self._light_received, generation)
                except TimeoutError as error:
                    raise invalid("symphony_light_not_on") from error
            self._light_off_frame()
            await self._write_soundwave_light(self._light_off_frame)
        else:
            await self.write_command(
                app.encode_word("P1" if self.app.selector == 4 else "P3", app.WORDS["light"]),
                guard_child=True,
            )

    async def massage_action(self, action: str) -> None:
        self._admit()
        if self.app.product.page == "rtg4200" and (not self.app.sonic or action.startswith("bed_")):
            if action not in self.massage_actions:
                raise ValueError("This massage page has no requested control")
            await self._rtg_massage(action.removeprefix("bed_"))
            return
        generation = self._generation
        client = self._link
        stop: Releases = ()
        if self.app.sonic:
            fixed = {"on": (12, 1), "off": (12, 0), "sonic_on": (5, 1), "sonic_off": (5, 0)}
            if action in ("bed_on", "bed_off"):
                if action not in self.massage_actions:
                    raise ValueError("This product has no massage page")
                # The product's own massage page beside the sonic one, on the fixed P2 builder.
                word = app.WORDS["massage_on" if action == "bed_on" else "massage_off"]
                frame = app.encode_word("P2", word)
            elif action in fixed:
                operation, value = fixed[action]
                frame = okin_soundwave.record(6, operation, (0, value))
            else:
                self._massage_received.clear()
                self._sonic_state = None
                generation = self._generation
                await self.write_command(okin_soundwave.query(6))
                try:
                    await asyncio.wait_for(self._massage_received.wait(), 2)
                except TimeoutError as error:
                    raise ValueError("No fresh sonic massage response") from error
                self._admit()
                current = self._sonic_state
                if generation != self._generation or current is None:
                    raise ValueError("The massage request belongs to an earlier session")
                if action == "timer":
                    frame = app.sonic_timer(current.timer_index)
                elif action == "wave_next":
                    frame = okin_soundwave.record(
                        6, 3, (0, (current.wave + 1) % 9 if current.wave is not None else 0)
                    )
                elif action in ("head_strength", "foot_strength"):
                    value = current.head if action == "head_strength" else current.foot
                    assert value is not None
                    frame = app.sonic_strength(value, 1 if action == "head_strength" else 2)
                else:
                    raise ValueError("Unknown sonic massage action")
        else:
            if action not in self.massage_actions:
                raise ValueError("This massage page has no requested control")
            key = {"on": "massage_on", "off": "massage_off"}.get(action, action)
            premier = self.app.product.massage == "premier"
            if premier and action == "on" and self.app.selector == 4:
                # The Premier page starts these boxes with "both stronger", so a
                # massage that runs already would only get stronger.
                if self._coordinator.controller_state.get(self._key(k.MASSAGE)):
                    return
                key = "intensity_up"
            wire = self.app.position_wire if self.supports_single_address_pairing else self.app.wire
            side = self._side() if self.supports_single_address_pairing else 0
            if self.app.product.page == "split_p1" and key == "foot_strength":
                side = 0  # Actual fixed helper, unlike its sibling head-strength helper.
            if self.app.product.page == "split_p3" and key == "head_strength":
                word = 0x800 if side == 1 else 0x400
            else:
                word = app.WORDS[key]
            if wire == "P3" and key == "wave_previous":
                word = 0x80000
            frame = app.encode_word(wire, word, side)
            # Only the massage button ends with the page's STOP. On the Premier
            # page switching off has none.
            if key == "massage_on" or key == "massage_off" and not premier:
                stop = (app.stops(self.app, side, wire=wire),)
            if self.app.selector == 6:
                premier_start = premier and key == "massage_on"
                if premier_start:
                    stop = ()
                elif stop and self.app.product.page == "split_p3":
                    stop = ((100, (app.encode_word("P3", 0),)),)
                try:
                    await self.write_command(frame, guard_child=True)
                except BaseException:
                    if stop:
                        await self._cleanup(stop, generation, client)
                    raise
                await self._refresh_massage(stop, generation=generation, premier_start=premier_start)
                return
        try:
            await self.write_command(frame, guard_child=True)
        finally:
            if stop:
                await self._cleanup(stop, generation, client)
        # SoundWave controls refresh their own status. The Settings action owns
        # the separate anti-snore read.
        if generation == self._generation and action not in ("bed_on", "bed_off"):
            if self.app.sonic:
                await self.write_command(okin_soundwave.query(6))
            else:
                await self.query_state()

    async def _rtg_massage(self, action: str) -> None:
        key = {"on": "massage_on", "off": "massage_off"}.get(action, action)
        wire = self.app.wire
        toggle = key in ("massage_on", "massage_off")
        frame = app.encode_word("P3" if wire == "P2" and not toggle else wire, app.WORDS[key])
        release = (app.stops(self.app, 0),) if toggle else ()
        generation, client = self._generation, self._link
        running = k.BED_MASSAGE if self.app.sonic else k.MASSAGE
        updates = (running(key == "massage_on"),) if toggle else ()

        def invalidate_previous_report() -> None:
            self._old_massage.pop(self.app.side, None)

        def awaiting_report() -> bool:
            # A report received during the acknowledgement wins as well.
            return generation == self._generation and self.app.side not in self._old_massage

        try:
            with self.sent_state(*updates, is_current=awaiting_report):
                await self.write_command(
                    frame, on_submit=invalidate_previous_report if toggle else None, guard_child=True
                )
        except BaseException:
            if release:
                await self._cleanup(release, generation, client)
            raise
        await self._refresh_massage(release, generation=generation)

    def _require_audio(self) -> None:
        self._admit()
        if not self.app.sonic:
            raise invalid("not_supported_by_bed", feature="audio")

    async def audio_key(self, key: str) -> None:
        """Previous track, play or pause, or next track on the bed's speaker."""
        self._require_audio()
        await self.write_command(app.audio_key(key), guard_child=True)

    async def reset_speaker(self) -> None:
        self._require_audio()
        if await self._on_current_link(self._generation, 0.25):
            await self.write_command(
                app.speaker_setting(app.SPEAKER_RESET), 17, 250,
                wall_clock_pacing=True, guard_child=True,
            )

    async def set_speaker_volume(self, volume: int) -> None:
        self._require_audio()
        generation = self._generation
        with self.sent_state(k.SPEAKER_VOLUME(volume), is_current=lambda: generation == self._generation):
            await self.write_command(app.speaker_volume(volume), guard_child=True)
        if generation == self._generation:
            await self.write_command(okin_soundwave.query(6))

    async def _current_soundwave_status(self) -> state.Massage:
        generation = self._generation
        if self._sonic_state is None:
            self._massage_received.clear()
            await self.write_command(okin_soundwave.query(6))
            await asyncio.wait_for(self._massage_received.wait(), 2)
            self._admit()
        if generation != self._generation or self._sonic_state is None:
            raise BedNotConnectedError
        return self._sonic_state

    async def step_prompt_volume(self, action: str) -> None:
        self._require_audio()
        current = await self._current_soundwave_status()
        assert current.prompt_volume is not None
        if action == "up":
            volume = min(app.VOLUME_MAX, current.prompt_volume + 3)
            mute = app.PROMPT_UNMUTE if current.prompt_muted else None
        else:
            volume = max(0, current.prompt_volume - 3)
            mute = app.PROMPT_MUTE if action == "mute" else None
        await self._write_prompt_volume(volume, mute)

    async def set_prompt_volume(self, volume: int) -> None:
        """Set the prompt-sound volume; 0 also mutes it, as the app's last step down does."""
        self._require_audio()
        mute = (
            app.PROMPT_MUTE
            if not volume
            else app.PROMPT_UNMUTE
            if (await self._current_soundwave_status()).prompt_muted
            else None
        )
        await self._write_prompt_volume(volume, mute)

    async def _write_prompt_volume(self, volume: int, mute: int | None) -> None:
        generation = self._generation

        def remember_volume(delivery: Delivery) -> None:
            if generation != self._generation or self._sonic_state is None:
                return
            if delivery is Delivery.SENT:
                self._sonic_state = replace(self._sonic_state, prompt_volume=volume)
            elif delivery is Delivery.PARTIAL:
                self._sonic_state = None

        with self.sent_state(
            k.PROMPT_VOLUME(volume), is_current=lambda: generation == self._generation
        ), delivered(remember_volume):
            await self.write_command(app.prompt_volume(volume), guard_child=True)
        if mute is not None:

            def record(delivery: Delivery) -> None:
                # Until the reply arrives, a later setting acts on the mute this one sent.
                if generation != self._generation or self._sonic_state is None:
                    return
                if delivery is Delivery.SENT:
                    self._sonic_state = replace(
                        self._sonic_state, prompt_muted=mute == app.PROMPT_MUTE
                    )
                elif delivery is Delivery.PARTIAL:
                    self._sonic_state = None

            with delivered(record):
                await self.write_command(app.speaker_setting(mute), guard_child=True)
        if generation == self._generation:
            await self.write_command(okin_soundwave.query(6))

    @property
    def massage_actions(self) -> tuple[str, ...]:
        if self.app.sonic:
            return (
                "on",
                "off",
                "sonic_on",
                "sonic_off",
                "head_strength",
                "foot_strength",
                "wave_next",
                "timer",
                # Selectors 8 and 9 add the sonic page; the product's page stays.
                # Split products' pages call their own sided P1 or P3 helpers.
                *(
                    ("bed_on", "bed_off")
                    if self.app.product.massage not in (None, "split_p1", "split_p3")
                    else ()
                ),
                *(
                    ("bed_head_strength", "bed_foot_strength", "bed_timer", "bed_wave_next")
                    if self.app.product.page == "rtg4200"
                    else ()
                ),
            )
        page = self.app.product.massage
        if page is None:
            return ()
        if page == "premier":
            return (
                "on",
                "off",
                "intensity_up",
                "intensity_down",
                "timer",
                "wave_next",
                "wave_previous",
            )
        if page in ("kgd", "split_p1"):
            return ("on", "off", "head_strength", "foot_strength", "timer", "wave_next")
        return (
            "on",
            "off",
            "head_strength" if page == "split_p3" else "intensity_up",
            "timer",
            "wave_next",
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def button(
            key: str,
            label: str,
            fn: Callable[[SymphonyController], Awaitable[None]],
            card=CARD_UTILITY,
        ) -> ControllerButtonSpec:
            async def press(ctrl: BedController) -> None:
                await fn(selected(ctrl))

            spec = catalog_button(
                "symphony_" + key,
                label,
                press,
                kind={
                    CARD_PRESET_SAVE: Kind.SAVE,
                    CARD_PRESETS: Kind.PRESET,
                    CARD_LIGHTING: Kind.LIGHT,
                    CARD_MASSAGE: Kind.MASSAGE,
                }.get(card),
                # Refreshes and the status request are maintenance actions.
                diagnostic=key in _MAINTENANCE_BUTTONS,
            )
            assert spec is not None
            return spec

        buttons = [
            button(
                "alarm_refresh", "Refresh alarm",
                lambda c: c.prepare_alarm()
                if c.app.timed_alarm_page or c.app.product.page == "soundwave" else c.query_alarm(),
            ),
            button(
                "diagnostic",
                "Request diagnostic status",
                lambda c: c.write_command(okin_nframe.parameter_record(0xB4, (1,))),
            ),
        ]
        if self._state_query() is not None:
            buttons.insert(0, button("refresh", "Refresh bed state", lambda c: c.refresh_state()))
        if self.app.selector in (6, 8, 9):
            buttons.append(button("refresh_settings", "Refresh settings", lambda c: c.refresh_settings()))
        for name in self.app.saves:
            # The shared Save to Memory buttons send the same memory saves.
            slot = name.removeprefix("memory_")
            if (
                slot.isdigit()
                and self.supports_memory_programming
                and int(slot) <= self.memory_slot_count
            ):
                continue
            buttons.append(
                button(
                    "save_" + name,
                    "Save " + _PRESET_NAMES.get(name, name.replace("_", " ")),
                    lambda c, name=name: c.recall(name, save=True),
                    CARD_PRESET_SAVE,
                )
            )
        if "reading" in self.app.presets:
            buttons.append(
                button("reading", "Reading", lambda c: c.recall("reading"), CARD_PRESETS)
            )
        if self.app.product.light:
            if self.app.product.page == "soundwave":
                buttons.extend((
                    button(
                        "light_refresh",
                        "Refresh light",
                        lambda c: c.write_command(okin_soundwave.query(4)),
                    ),
                    button(
                        "light_change_color", "Change light color",
                        lambda c: c.change_light("color"), CARD_LIGHTING,
                    ),
                    button(
                        "light_change_brightness", "Change light brightness",
                        lambda c: c.change_light("brightness"), CARD_LIGHTING,
                    ),
                ))
            else:
                buttons.append(
                    button(
                        "light_toggle",
                        "Toggle under-bed light",
                        lambda c: c.light_action(None),
                        CARD_LIGHTING,
                    )
                )
        for action in self.massage_actions:
            if action in _SWITCHED_MASSAGE:
                continue
            buttons.append(
                button(
                    "massage_" + action,
                    _MASSAGE_LABELS[action],
                    lambda c, action=action: c.massage_action(action),
                    CARD_MASSAGE,
                )
            )
        if self.app.sonic:
            for action, label in (
                ("down", "Lower prompt volume"),
                ("mute", "Mute prompt sound"),
                ("up", "Raise prompt volume"),
            ):
                spec = catalog_button(
                    "symphony_prompt_" + action,
                    label,
                    lambda c, action=action: selected(c).step_prompt_volume(action),
                    cancel_movement=False,
                )
                assert spec is not None
                buttons.append(spec)
            for key, label in (
                ("previous_track", "Previous music track"),
                ("play_pause", "Play or pause music"),
                ("next_track", "Next music track"),
            ):
                spec = catalog_button(
                    "symphony_" + key,
                    label,
                    lambda c, key=key: selected(c).audio_key(key),
                    cancel_movement=False,
                )
                assert spec is not None
                buttons.append(spec)
            spec = catalog_button(
                "symphony_reset_speaker",
                "Reset speaker",
                lambda c: selected(c).reset_speaker(),
                cancel_movement=False,
                requires_confirmation=True,
                enforce_confirmation=True,
            )
            assert spec is not None
            buttons.append(spec)
        return tuple(buttons)

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if not self.app.sonic:
            return ()
        return (
            ControllerMediaPlayerSpec(
                "symphony_speaker",
                volume_key=k.SPEAKER_VOLUME,
                volume_max=app.VOLUME_MAX,
                set_volume_fn=lambda c, volume: selected(c).set_speaker_volume(volume),
                next_fn=lambda c: selected(c).audio_key("next_track"),
                previous_fn=lambda c: selected(c).audio_key("previous_track"),
            ),
        )

    @property
    def _privacy_settable(self) -> bool:
        return self.app.selector in (2, 9)

    @property
    def _light_switchable(self) -> bool:
        return self.app.product.light and self.app.product.page == "soundwave"

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        numbers: list[ControllerNumberSpec] = []
        if self.app.product.page == "soundwave":
            numbers.append(
                ControllerNumberSpec(
                    "symphony_light_brightness",
                    "symphony_light_brightness",
                    k.BRIGHTNESS,
                    20,
                    80,
                    1,
                    lambda c, value: selected(c).set_light(brightness=int(value)),
                    card=CARD_LIGHTING,
                )
            )
        if self.app.sonic:
            # The app's 2.8.0 Audio Control page hides its speaker volume slider.
            numbers.append(
                ControllerNumberSpec(
                    "symphony_prompt_volume",
                    "symphony_prompt_volume",
                    k.PROMPT_VOLUME,
                    0,
                    app.VOLUME_MAX,
                    1,
                    lambda c, value: selected(c).set_prompt_volume(int(value)),
                    cancel_running=False,
                )
            )
        return tuple(numbers)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self.app.product.page != "soundwave":
            return ()
        return (
            ControllerSelectSpec(
                "symphony_light_color",
                "symphony_light_color",
                k.COLOR_NAME,
                k.COLORS,
                lambda c, color: selected(c).set_light(color=k.COLORS.index(color) + 1),
                card=CARD_LIGHTING,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        def local(on: bool) -> None:
            current = self._coordinator.capability_controller
            if not isinstance(current, SymphonyController) or current.local is not self.local:
                raise ValueError("The Symphony Sleep Sense profile changed")
            self.local.child = on
            self.forward_controller_state_updates(k.CHILD("on" if on else "off"))

        async def choose(ctrl: BedController, on: bool) -> None:
            selected(ctrl).local.child = on
            ctrl.forward_controller_state_updates(k.CHILD("on" if on else "off"))

        async def privacy(ctrl: BedController, on: bool) -> None:
            await selected(ctrl).set_privacy(on)

        async def light(ctrl: BedController, on: bool) -> None:
            await selected(ctrl).light_action(on)

        async def massage(ctrl: BedController, on: bool) -> None:
            await selected(ctrl).massage_action("on" if on else "off")

        async def sonic(ctrl: BedController, on: bool) -> None:
            await selected(ctrl).massage_action("sonic_on" if on else "sonic_off")

        async def bed(ctrl: BedController, on: bool) -> None:
            await selected(ctrl).massage_action("bed_on" if on else "bed_off")

        specs = []
        if "on" in self.massage_actions:
            specs.append(
                ControllerSwitchSpec(
                    "symphony_massage_running",
                    "symphony_massage_running",
                    massage,
                    self._key(k.MASSAGE),
                    icon="mdi:vibrate",
                    card=CARD_MASSAGE,
                )
            )
        if "sonic_on" in self.massage_actions:
            specs.append(
                ControllerSwitchSpec(
                    "symphony_sonic",
                    "symphony_sonic",
                    sonic,
                    self._key(k.SONIC),
                    icon="mdi:waveform",
                    card=CARD_MASSAGE,
                )
            )
        if "bed_on" in self.massage_actions:
            # The bed reports no state for this page's massage.
            specs.append(
                ControllerSwitchSpec(
                    "symphony_bed_massage",
                    "symphony_bed_massage",
                    bed,
                    k.BED_MASSAGE if self.app.product.page == "rtg4200" else None,
                    icon="mdi:vibrate",
                    card=CARD_MASSAGE,
                )
            )
        specs += [
            ControllerSwitchSpec(
                "symphony_child_mode",
                "symphony_child_mode",
                choose,
                k.CHILD,
                "on",
                "mdi:lock",
                local_set_fn=local,
                entity_category=EntityCategory.CONFIG,
            )
        ]
        if self._privacy_settable:
            specs.append(
                ControllerSwitchSpec(
                    "symphony_privacy",
                    "symphony_privacy",
                    privacy,
                    k.PRIVACY,
                    icon="mdi:shield-lock",
                    entity_category=EntityCategory.CONFIG,
                )
            )
        if self._light_switchable:
            specs.append(
                ControllerSwitchSpec(
                    "symphony_light",
                    "symphony_light",
                    light,
                    k.LIGHT_ON,
                    icon="mdi:lightbulb",
                    card=CARD_LIGHTING,
                )
            )
        return tuple(specs)

    def _key[T](self, key: StateKey[T]) -> StateKey[T]:
        return sided(key, self.command_side) if self.supports_single_address_pairing else key

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = [
            ControllerStateSensorSpec(
                "symphony_firmware",
                "symphony_firmware",
                k.FIRMWARE,
                "mdi:chip",
                entity_registry_enabled_default=False,
            ),
            ControllerStateSensorSpec(
                "symphony_protocol",
                "symphony_protocol",
                k.PROTOCOL,
                "mdi:bluetooth",
                entity_registry_enabled_default=False,
            ),
            ControllerStateSensorSpec(
                "symphony_alarm",
                "symphony_alarm",
                self._key(k.HOUR),
                "mdi:alarm",
                attribute_keys=(
                    self._key(k.MINUTE),
                    self._key(k.SECOND),
                    self._key(k.WEEK),
                    self._key(k.MODE),
                    self._key(k.ALARM),
                ),
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
        ]
        if self.supports_massage:
            specs.append(
                massage_timer_sensor_spec(
                    "symphony_massage",
                    "symphony_massage",
                    self._key(k.TIMER),
                    attribute_keys=(
                        self._key(k.MASSAGE),
                        self._key(k.WAVE),
                        self._key(k.HEAD),
                        self._key(k.FOOT),
                        self._key(k.SONIC),
                        self._key(k.PREMIER),
                    ),
                    card=CARD_MASSAGE_TIMER,
                )
            )
        if self.app.product.page == "rtg4200" and self.app.sonic:
            specs.append(
                massage_timer_sensor_spec(
                    "symphony_vibration_timer",
                    "symphony_vibration_timer",
                    k.BED_TIMER,
                    attribute_keys=(k.BED_MASSAGE, k.BED_WAVE, k.BED_HEAD, k.BED_FOOT),
                    card=CARD_MASSAGE_TIMER,
                )
            )
        return tuple(specs)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        # Privacy and the light read back through their switches where settable.
        specs: tuple[ControllerStateBinarySensorSpec, ...] = ()
        if not self._privacy_settable:
            specs += (
                ControllerStateBinarySensorSpec(
                    "symphony_privacy",
                    "symphony_privacy",
                    k.PRIVACY,
                    "mdi:shield-lock",
                    entity_registry_enabled_default=True,
                ),
            )
        specs += (
            ControllerStateBinarySensorSpec(
                "symphony_anti_snore",
                "symphony_anti_snore",
                k.SNORE,
                "mdi:sleep",
                attribute_keys=(k.STRENGTH,),
                entity_registry_enabled_default=True,
            ),
        )
        if self.app.product.page == "soundwave" and not self._light_switchable:
            specs += (
                ControllerStateBinarySensorSpec(
                    "symphony_light_on",
                    "symphony_light_on",
                    k.LIGHT_ON,
                    "mdi:lightbulb",
                    attribute_keys=(k.COLOR, k.BRIGHTNESS),
                    card=CARD_LIGHTING,
                    entity_registry_enabled_default=True,
                ),
            )
        return specs

    def _publish[T](self, key: StateKey[T], value: T, side: int) -> None:
        if self.supports_single_address_pairing:
            self.forward_controller_state_updates(
                *sided_updates(
                    key, "left" if side == 1 else "right", value, unsided=side == self.app.side
                )
            )
        else:
            self.forward_controller_state_updates(key(value))

    def _notify(self, generation: int, client: BleakClient, data: bytes) -> None:
        if (
            not self._ready
            or generation != self._generation
            or client is not self._link
            or self.client is not client
        ):
            return
        assert self._reader is not None
        self.forward_raw_notification(str(self._reader.uuid), data)
        packet = self._assembler.feed(data)
        if packet is None:
            return
        value = state.soundwave(packet) if self.app.sonic else None
        if isinstance(value, state.Light) and self.app.product.page == "soundwave":
            self._light = value
            self._light_received.set()
            self.forward_controller_state_updates(
                k.COLOR(value.color),
                k.COLOR_NAME(k.COLORS[value.color - 1] if 1 <= value.color <= 7 else None),
                k.BRIGHTNESS(value.brightness),
                k.LIGHT_ON(value.on),
            )
        elif isinstance(value, state.Snore):
            self.forward_controller_state_updates(
                k.SNORE(value.enabled), k.STRENGTH(value.strength), k.PRIVACY(value.privacy)
            )
        if self.app.selector == 2 and packet[:2] == b"\xa5\x0b":
            index = 19 if state.offline_voice(self._protocol, self._firmware) else 18
            if len(packet) > index:
                self.forward_controller_state_updates(
                    k.PRIVACY(bool(packet[19] & 2) if index == 19 else packet[18] == 1)
                )
        sides = (1, 2) if self.supports_single_address_pairing else (self.app.side,)
        separate_legacy_massage = self.app.product.page == "rtg4200"
        alarm_count = 0
        for side in sides:
            massage = (
                value
                if isinstance(value, state.Massage)
                else state.legacy_massage(self.app, packet, side, self._old_massage.get(side, b""))
            )
            if massage is not None:
                if isinstance(value, state.Massage):
                    self._sonic_state = massage
                    self._massage_received.set()
                    self.forward_controller_state_updates(
                        k.PROMPT_VOLUME(value.prompt_volume), k.SPEAKER_VOLUME(value.speaker_volume)
                    )
                # Released products publish one massage state across both formats.
                if not separate_legacy_massage or massage is not value:
                    self._old_massage[side] = packet
                if separate_legacy_massage and self.app.sonic and massage is not value:
                    self.forward_controller_state_updates(
                        k.BED_MASSAGE(massage.running), k.BED_TIMER(massage.timer_index * 10),
                        k.BED_WAVE(massage.wave), k.BED_HEAD(massage.head), k.BED_FOOT(massage.foot),
                    )
                else:
                    self._publish(k.MASSAGE, massage.running, side)
                    self._publish(k.TIMER, massage.timer_index * 10, side)
                    self._publish(k.WAVE, massage.wave, side)
                    self._publish(k.HEAD, massage.head, side)
                    self._publish(k.FOOT, massage.foot, side)
                    self._publish(k.SONIC, massage.sonic, side)
                    self._publish(k.PREMIER, str(massage.timer_index * 10), side)
            alarm = state.alarm(self.app, packet, side)
            if alarm is not None:
                alarm_count += 1
                if self.app.product.page == "soundwave":
                    self._soundwave_alarm_enabled = alarm.enabled
                self._publish(k.ALARM, alarm.enabled, side)
                if not alarm.enabled:
                    if self.app.rtg:
                        self._publish(k.HOUR, None, side)
                        self._publish(k.MINUTE, None, side)
                        self._publish(k.MODE, None, side)
                    elif self.app.product.page != "soundwave":
                        now = dt_util.now()
                        self._publish(k.HOUR, now.hour, side)
                        self._publish(k.MINUTE, now.minute, side)
                for key, field in (
                    (k.WEEK, alarm.week),
                    (k.MODE, alarm.mode),
                    (k.HOUR, alarm.hour),
                    (k.MINUTE, alarm.minute),
                    (k.SECOND, alarm.second),
                ):
                    if field is not None:
                        self._publish(key, field, side)
        # A partial split record may update one side's sensor. A mutation needs
        # the whole peer record, and split P1 needs the complete writable table.
        if alarm_count == len(sides) and (
            self.app.product.page != "split_p1" or packet[:3] == b"\xed\x80\x03" and len(packet) >= 16
        ):
            self._alarm_cache = packet
            self._alarm_at = asyncio.get_running_loop().time()
            self._alarm_received.set()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        previous_reader = self._reader
        self._roles()
        client = self.client
        assert client is not None and self._reader is not None
        reader = self._reader
        already_notifying = self._ready and self._link is client and previous_reader is reader
        self._generation += 1
        generation = self._generation
        self._link, self._ready, self._notify_callback = client, True, callback

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            self._notify(generation, client, bytes(data))

        try:
            if already_notifying:
                await client.stop_notify(reader)
            else:
                try:
                    await client.start_notify(reader, receive)
                except BleakError:
                    pass  # One retry on the same characteristic and link.
                else:
                    return
            await asyncio.sleep(1)
            if generation != self._generation or self.client is not client or not client.is_connected:
                raise BedNotConnectedError
            await client.start_notify(reader, receive)
        except BaseException:
            self.on_disconnect()
            raise

    async def stop_notify(self) -> None:
        client, reader = self._link, self._reader
        self.on_disconnect()
        if client is not None and client.is_connected and reader is not None:
            await client.stop_notify(reader)

    def on_disconnect(self) -> None:
        self._generation += 1
        self._ready = False
        self._assembler = state.Assembler()
        self._old_massage.clear()
        self._alarm_cache, self._alarm_at = None, None
        self._alarm_received.set()
        self._soundwave_alarm_enabled = None
        self._sonic_state = self._light = None
        self._firmware = self._protocol = None
        self._light_received.set()
        self._massage_received.set()
        for key in (
            k.FIRMWARE,
            k.PROTOCOL,
            k.PRIVACY,
            k.SNORE,
            k.STRENGTH,
            k.COLOR,
            k.COLOR_NAME,
            k.BRIGHTNESS,
            k.LIGHT_ON,
            k.PROMPT_VOLUME,
        ):
            self.forward_controller_state_updates(key(None))
        if self.app.sonic:
            self.forward_controller_state_updates(k.SPEAKER_VOLUME(None))
            if self.app.product.page == "rtg4200":
                self.forward_controller_state_updates(
                    k.BED_MASSAGE(None), k.BED_TIMER(None), k.BED_WAVE(None),
                    k.BED_HEAD(None), k.BED_FOOT(None),
                )
        for side in (1, 2) if self.supports_single_address_pairing else (self.app.side,):
            self._publish(k.MASSAGE, None, side)
            self._publish(k.TIMER, None, side)
            self._publish(k.WAVE, None, side)
            self._publish(k.HEAD, None, side)
            self._publish(k.FOOT, None, side)
            self._publish(k.SONIC, None, side)
            self._publish(k.PREMIER, None, side)
            self._publish(k.ALARM, None, side)
            self._publish(k.WEEK, None, side)
            self._publish(k.MODE, None, side)
            self._publish(k.HOUR, None, side)
            self._publish(k.MINUTE, None, side)
            self._publish(k.SECOND, None, side)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        if self.app.sonic:
            await self.write_command(okin_soundwave.query(5, (1, 255, 255, 0, 0, 34, 37, 18, 75)))
        client = self._link
        assert client is not None
        generation = self._generation
        service = client.services.get_service(INFORMATION)
        if service is not None:
            for uuid, key in ((FIRMWARE, k.FIRMWARE), (PROTOCOL, k.PROTOCOL)):
                char = service.get_characteristic(uuid)
                if char is not None:
                    value = (
                        bytes(await client.read_gatt_char(char))
                        .decode("utf-8", errors="replace")
                        .rstrip("\0")
                    )
                    if not session.is_current() or generation != self._generation:
                        return
                    if key == k.FIRMWARE:
                        self._firmware = value
                    else:
                        self._protocol = value
                    self.forward_controller_state_updates(key(value))

    async def async_after_connect(self, session: ControllerSession) -> None:
        generation = self._generation
        await asyncio.sleep(0.1)
        if not session.is_current() or generation != self._generation:
            return
        await self.sync_clock()
        if not session.is_current() or generation != self._generation:
            return
        if self.app.rtg:
            await self._refresh_massage()
            if self.app.sonic and session.is_current() and generation == self._generation:
                await self.write_command(okin_soundwave.query(6))
        elif self.app.selector == 6:
            await self._query_selector6_state()
        else:
            await self.query_state()
        if not session.is_current() or generation != self._generation:
            return
        if self.app.product.page == "soundwave":
            await self.write_command(okin_soundwave.query(4))
        await asyncio.sleep(0.1)
        if session.is_current() and generation == self._generation:
            await self.query_alarm()


def selected(controller: BedController) -> SymphonyController:
    return require_controller(controller, SymphonyController)


async def build_controller(ctx: BuildContext) -> SymphonyController:
    product = str(ctx.data.get(CONF_PRODUCT_TYPE, "0"))
    if product not in app.PRODUCTS:
        # The app parses the product before its unknown-ID fallback. Null and
        # nonnumeric catalog results do not become a known model.
        product = str(int(product))
        if product not in app.CATALOG_PRODUCTS:
            product = "0"
    selector = ctx.variant or str(ctx.data.get(CONF_PROTOCOL_VARIANT, "0"))
    previous_selector = None
    if selector not in app.SELECTORS:
        if selector != "auto":
            raise ValueError("Choose a source-proven Symphony selector")
        # Old Auto entries can use this app's own scan rule, never a model guess.
        name = ctx.live_device_name or ctx.data.get(CONF_BLE_DEVICE_NAME, "")
        manufacturer = ctx.manufacturer_data or {}
        selector = str(app.selector_from_scan(name, manufacturer))
        if selector == "6" and "SMARTBED466" in name.upper():
            # Existing Auto entries may have a preference under the old selector.
            previous_selector = app.selector_from_scan(name, manufacturer, recognize_smartbed466=False)
    side = 2 if ctx.data.get(CONF_SYMPHONY_SIDE) == "right" else 1
    profile = app.SymphonyProfile(app.PRODUCTS[product], int(selector), side)
    return SymphonyController(ctx.coordinator, profile, previous_selector=previous_selector)
