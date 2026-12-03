"""Ordinary LP Comfort Bluetooth controls for the selected Prodigy HF receiver."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...card import CARD_MASSAGE
from ...codec.leggett_gen2 import LeggettGen2Commands as Gen2
from ...codec.leggett_gen2 import (
    control_lock,
    lp_comfort_light_flags,
    lp_comfort_massage_level,
    massage_wave_speed,
    rgb_enable,
)
from ...command_scheduler import current_command_context, note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import lp_comfort as profile
from ...state_keys import (
    LIGHT_LEVEL,
    REMOTE_CONTROL_LOCK,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LINK_TIMEOUT = 2.0
_MASSAGE_MODE = StateKey[str | None]("lp_comfort_massage_mode")
_WAVE_SPEED = StateKey[str | None]("lp_comfort_wave_speed")


@dataclass(frozen=True, slots=True)
class Link:
    """Exact GATT endpoints bound to the original client."""

    client: BleakClient
    write: BleakGATTCharacteristic
    ack: BleakGATTCharacteristic
    state: BleakGATTCharacteristic


def resolve_link(
    client: BleakClient,
    address: str,
    name: str | None,
    manufacturer_data: Mapping[int, bytes] | None,
) -> Link:
    """Admit only a matching peer with one usable instance of each role."""
    if (
        not client.is_connected
        or client.address.casefold() != address.casefold()
        or not profile.matches_receiver(name, manufacturer_data)
    ):
        raise BedNotConnectedError("lp_comfort_receiver")
    if not client.services:
        raise BedNotConnectedError("lp_comfort_gatt")

    roles: dict[str, BleakGATTCharacteristic] = {}
    for service in client.services:
        for characteristic in service.characteristics:
            uuid = characteristic.uuid.lower()
            if uuid not in (profile.WRITE, profile.ACK, profile.STATE):
                continue
            if uuid in roles:
                raise BedNotConnectedError("lp_comfort_gatt")
            roles[uuid] = characteristic

    write, ack, state = (roles.get(uuid) for uuid in (profile.WRITE, profile.ACK, profile.STATE))
    if (
        write is None
        or ack is None
        or state is None
        or "write" not in write.properties
        or not {"notify", "indicate"}.intersection(ack.properties)
        or not {"notify", "indicate"}.intersection(state.properties)
    ):
        raise BedNotConnectedError("lp_comfort_gatt")
    return Link(client, write, ack, state)


class LPComfortController(BedController):
    """Use the existing Gen2 ASCII grammar with LP Comfort's own session rules."""

    def __init__(self, coordinator: AdjustableBedCoordinator, link: Link | None) -> None:
        super().__init__(coordinator)
        self._link = link
        self._generation: int | None = None
        self._subscribed: list[BleakGATTCharacteristic] = []
        self._heartbeat_ack = asyncio.Event()
        self._lock_report = asyncio.Event()
        self._initial_state_seen = False
        self._control_locked: bool | None = None
        self._motion_ready = False
        self._moving = False
        self._started = False
        self._light_on: bool | None = None
        self._light_alpha = 0xFF

    @property
    def execution(self) -> ExecutionCapabilities:
        return profile.EXECUTION

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def control_characteristic_uuid(self) -> str:
        return profile.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def _is_current(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._generation == self._coordinator.connection_generation
        )

    def _current_link(self) -> Link:
        if self._link is None or not self._is_current(self._link):
            raise BedNotConnectedError
        return self._link

    async def _send(
        self,
        frame: bytes,
        *,
        cancel_event: asyncio.Event | None = None,
        track: bool = True,
        allowed_while_locked: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        link = self._current_link()
        if track and not self._started:
            raise BedNotConnectedError("lp_comfort_heartbeat")
        requires_unlocked = track and not allowed_while_locked
        if requires_unlocked:
            await self._await_unlocked(link, cancel_event)

        def admit() -> None:
            if not self._is_current(link):
                raise BedNotConnectedError
            if requires_unlocked:
                self._ensure_unlocked()
            if on_submit is not None:
                on_submit()

        await self._write_gatt_with_retry(
            profile.WRITE,
            frame,
            response=True,
            characteristic=link.write,
            expected_client=link.client,
            cancel_event=cancel_event,
            track_command_write=track,
            settle_write=True,
            write_timeout=_LINK_TIMEOUT,
            on_submit=admit,
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._generation = self._coordinator.connection_generation
        await session.async_start_notify()
        self._heartbeat_ack.clear()
        await self._send(profile.HEARTBEAT, cancel_event=asyncio.Event(), track=False)
        try:
            async with asyncio.timeout(_LINK_TIMEOUT):
                await self._heartbeat_ack.wait()
        except TimeoutError as err:
            raise BedNotConnectedError("lp_comfort_heartbeat") from err
        await self._send(Gen2.GET_STATE, cancel_event=asyncio.Event(), track=False)
        self._started = True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._current_link()
        async with self._ble_lock:
            for endpoint, receive in (
                (link.ack, self._receive_ack),
                (link.state, self._receive_state),
            ):
                if not self._is_current(link):
                    raise BedNotConnectedError
                if endpoint not in self._subscribed:
                    await link.client.start_notify(endpoint, partial(receive, link))
                    self._subscribed.append(endpoint)

    async def stop_notify(self) -> None:
        link = self._link
        async with self._ble_lock:
            while self._subscribed:
                endpoint = self._subscribed[-1]
                if link is not None and self._is_current(link):
                    try:
                        await link.client.stop_notify(endpoint)
                    except BleakError:
                        if link.client.is_connected:
                            raise
                if endpoint in self._subscribed:
                    self._subscribed.remove(endpoint)

    def on_disconnect(self) -> None:
        self._link = None
        self._subscribed.clear()
        self._motion_ready = self._moving = self._started = False
        self._heartbeat_ack.set()  # Wake startup so the original-link check can fail.
        self._lock_report.set()

    def _receive_ack(self, link: Link, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._is_current(link):
            return
        self.forward_raw_notification(profile.ACK, bytes(data))
        ack = data.upper()
        if b"MVI ACK" in ack:
            return
        if b"M ACK" in ack:
            if self._moving:
                self._motion_ready = True
        elif ack.startswith(b"HBEAT ACK"):
            self._heartbeat_ack.set()

    def _receive_state(self, link: Link, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._is_current(link):
            return
        self.forward_raw_notification(profile.STATE, bytes(data))
        if len(data) != 14:
            return
        self._initial_state_seen = True
        flags = lp_comfort_light_flags(data[6])
        self._control_locked = bool(data[12] & 0x80)
        mode_code, speed_code = data[0] >> 4, data[0] & 0x0F
        mode = next((key for key, code in profile.MASSAGE_MODES.items() if code == mode_code), None)
        speed = next((key for key, code in profile.WAVE_SPEEDS.items() if code == speed_code), None)
        updates = [
            REMOTE_CONTROL_LOCK(self._control_locked),
            _MASSAGE_MODE(mode),
            _WAVE_SPEED(speed),
            *(
                massage_intensity(zone)(lp_comfort_massage_level(data[2 + channel]))
                for zone, channel in profile.MASSAGE_CHANNELS.items()
            ),
        ]
        if flags is not None:
            self._light_on = flags[0]
            updates.append(UNDER_BED_LIGHTS_ON(self._light_on))
        self._light_alpha = data[10]
        updates.append(UNDER_BED_LIGHTS_RGB((data[7], data[8], data[9])))
        updates.append(LIGHT_LEVEL(_light_bucket(self._light_alpha)))
        if self._control_locked:
            self._moving = False
        self.forward_controller_state_updates(*updates)
        self._lock_report.set()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, timed_move_fn=partial(_timed_move, spec.key), stop_scope="side")
            for spec in super().motor_control_specs
            if spec.key in ("back", "legs")
        )

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        # The first refresh needs time to enter GATT after its tick.
        minimum = profile.MOTION_INTERVAL_MS + 1
        if duration_ms < minimum:
            raise invalid("lp_comfort_timed_move_minimum", minimum=minimum)

    async def _move(self, frame: bytes, duration_ms: int | None = None) -> None:
        link = self._current_link()
        if not self._started:
            raise BedNotConnectedError("lp_comfort_heartbeat")
        cancel = self._coordinator.cancel_command
        await self._await_unlocked(link, cancel)

        async def release() -> None:
            self._moving = self._motion_ready = False
            if self._is_current(link):
                await self._send(profile.RELEASE, cancel_event=asyncio.Event(), track=False)
                if (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True

        context = current_command_context()
        finite = duration_ms is not None and (context is None or context.lease is None)
        submitted = False
        self._moving = self._motion_ready = True
        async with self.releasing(release):
            if duration_ms is None:
                duration_ms = self.leased_hold_ms(
                    profile.TAP_REFRESHES * profile.MOTION_INTERVAL_MS
                )
            loop = asyncio.get_running_loop()
            interval = profile.MOTION_INTERVAL_MS / 1000
            started = loop.time()
            deadline = started + duration_ms / 1000
            next_tick = started + interval

            def admit_direction() -> None:
                nonlocal next_tick, submitted
                submitted_at = loop.time()
                if submitted_at > deadline:
                    note_frame_skipped()
                    raise GattWriteDeadlineExpired
                submitted = True
                next_tick = submitted_at + interval

            while True:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout_at(min(next_tick, deadline)):
                        await cancel.wait()
                if cancel.is_set() or (self._is_current(link) and not self._moving):
                    note_frame_skipped()
                    return
                if not self._is_current(link):
                    raise BedNotConnectedError
                now = loop.time()
                if next_tick <= deadline and now >= next_tick and self._motion_ready:
                    self._motion_ready = False
                    # Only submission is bounded. A write already handed to GATT
                    # settles before this gesture sends its neutral frame.
                    try:
                        await self._send(frame, on_submit=admit_direction)
                    except GattWriteDeadlineExpired:
                        break
                    now = loop.time()
                if now >= deadline:
                    break
                if next_tick <= now:
                    next_tick = now + interval

        if finite and not submitted:
            raise invalid("lp_comfort_timed_move_expired")

    async def move_back_up(self) -> None:
        await self._move(profile.MOVEMENT["back_up"])

    async def move_back_down(self) -> None:
        await self._move(profile.MOVEMENT["back_down"])

    async def move_legs_up(self) -> None:
        await self._move(profile.MOVEMENT["legs_up"])

    async def move_legs_down(self) -> None:
        await self._move(profile.MOVEMENT["legs_down"])

    async def stop_all(self) -> None:
        await self._send(Gen2.STOP, cancel_event=asyncio.Event(), allowed_while_locked=True)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    @property
    def memory_slot_count(self) -> int:
        return len(profile.MEMORIES)

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return tuple(name for name, _, _ in profile.MEMORIES)

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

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
    def supports_preset_anti_snore(self) -> bool:
        return True

    async def preset_flat(self) -> None:
        await self._send(Gen2.PRESET_FLAT)

    async def preset_anti_snore(self) -> None:
        await self._send(Gen2.PRESET_ANTI_SNORE)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"memory preset {memory_num}")
        await self._send(profile.MEMORIES[memory_num - 1][1])

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"saving memory preset {memory_num}")
        await self._send(profile.MEMORIES[memory_num - 1][2])

    async def save_snore(self) -> None:
        await self._send(profile.SNORE_SAVE)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return _SAVE_BUTTONS

    def _ensure_unlocked(self) -> None:
        if self._control_locked is None:
            raise invalid("lp_comfort_lock_unknown")
        if self._control_locked:
            raise invalid("lp_comfort_control_locked")

    async def _await_unlocked(self, link: Link, cancel_event: asyncio.Event | None = None) -> None:
        # State is notified separately from the startup write. Wait outside
        # the GATT lane so STOP can cancel admission before a command is sent.
        if not self._initial_state_seen:
            cancel = cancel_event or self._coordinator.cancel_command
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(_LINK_TIMEOUT):
                    await cancellable(self._lock_report.wait(), cancel)
        if not self._is_current(link):
            raise BedNotConnectedError
        self._ensure_unlocked()

    async def set_remote_control_lock(self, enabled: bool) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        self._lock_report.clear()
        self._control_locked = None
        self.forward_controller_state_updates(REMOTE_CONTROL_LOCK(None))
        await self._send(control_lock(enabled), allowed_while_locked=True)
        if not self._is_current(link):
            raise BedNotConnectedError
        if cancel.is_set() or self._control_locked is enabled:
            return
        # LOCK ACK carries no setting value. Ask for the normal .103 state.
        self._lock_report.clear()
        await self._send(Gen2.GET_STATE, track=False)
        try:
            async with asyncio.timeout(_LINK_TIMEOUT):
                await self._lock_report.wait()
        except TimeoutError as err:
            raise invalid("lp_comfort_lock_unconfirmed") from err
        if not self._is_current(link):
            raise BedNotConnectedError
        if self._control_locked is not enabled:
            raise invalid("lp_comfort_lock_unconfirmed")

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return _CONTROL_SWITCHES

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def supports_light_color_control(self) -> bool:
        return True

    @property
    def supports_light_level_control(self) -> bool:
        return True

    @property
    def light_level_min(self) -> int:
        return 1

    @property
    def light_level_max(self) -> int:
        return len(profile.BRIGHTNESS)

    async def lights_on(self) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
            await self._send(rgb_enable(True))

    async def lights_off(self) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self._send(rgb_enable(False))

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        await self._await_unlocked(self._current_link())
        # This catalog disables the advanced picker, which owns the fast write.
        # The basic picker resets alpha to full when the primary light flag is set.
        level = self._coordinator.controller_state.get(LIGHT_LEVEL)
        alpha = profile.BRIGHTNESS[level - 1] if level is not None else self._light_alpha
        if self._light_on:
            alpha = profile.BRIGHTNESS[-1]
        with self.sent_state(UNDER_BED_LIGHTS_RGB(rgb_color), LIGHT_LEVEL(_light_bucket(alpha))):
            await self._send(Gen2.rgb_set(*rgb_color, alpha))

    async def set_light_level(self, level: int) -> None:
        if not 1 <= level <= self.light_level_max:
            raise self.not_supported(f"light level {level}")
        with self.sent_state(LIGHT_LEVEL(level)):
            await self._send(Gen2.brightness_set(profile.BRIGHTNESS[level - 1]))

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(profile.MASSAGE_CHANNELS)

    @property
    def massage_intensity_max(self) -> int:
        return 3

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in profile.MASSAGE_CHANNELS or not 0 <= level <= self.massage_intensity_max:
            raise self.not_supported(f"{zone} massage level {level}")
        link = self._current_link()
        await self._set_massage_level(zone, level)
        if level == 0 and all(
            self._coordinator.controller_state.get(massage_intensity(other)) == 0
            for other in profile.MASSAGE_CHANNELS
            if other != zone
        ):
            await self._reset_massage_mode(link)

    async def _set_massage_level(self, zone: str, level: int) -> None:
        with self.sent_state(massage_intensity(zone)(level)):
            await self._send(Gen2.massage_set(profile.MASSAGE_CHANNELS[zone], level))

    async def _massage_delay(self, link: Link, seconds: float) -> bool:
        cancel = self._coordinator.cancel_command
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await cancel.wait()
        if cancel.is_set() or not self._is_current(link):
            note_frame_skipped()
            return False
        return True

    async def _reset_massage_mode(self, link: Link) -> None:
        if await self._massage_delay(link, profile.MASSAGE_RESET_DELAY):
            await self._set_massage_mode("regular")

    async def massage_off(self) -> None:
        link = self._current_link()
        for zone in profile.MASSAGE_CHANNELS:
            await self._set_massage_level(zone, 0)
        await self._reset_massage_mode(link)

    def _massage_running(self) -> bool:
        return any(
            (self._coordinator.controller_state.get(massage_intensity(zone)) or 0) > 0
            for zone in profile.MASSAGE_CHANNELS
        )

    async def _set_massage_mode(self, option: str) -> None:
        with self.sent_state(_MASSAGE_MODE(option)):
            await self._send(Gen2.massage_mode(profile.MASSAGE_MODES[option]))

    async def set_massage_mode(self, option: str) -> None:
        link = self._current_link()
        await self._await_unlocked(link)
        if not self._massage_running():
            raise invalid("lp_comfort_massage_inactive")
        await self._set_massage_mode(option)
        if option == "wave" and await self._massage_delay(link, profile.WAVE_START_DELAY):
            await self._set_wave_speed(profile.WAVE_DEFAULT_SPEED)

    async def _set_wave_speed(self, option: str) -> None:
        with self.sent_state(_WAVE_SPEED(option)):
            await self._send(massage_wave_speed(profile.WAVE_SPEEDS[option]))

    async def set_wave_speed(self, option: str) -> None:
        await self._await_unlocked(self._current_link())
        if (
            self._coordinator.controller_state.get(_MASSAGE_MODE) != "wave"
            or not self._massage_running()
        ):
            raise invalid("lp_comfort_wave_inactive")
        await self._set_wave_speed(option)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return _MASSAGE_SELECTS


async def _timed_move(axis: str, controller: BedController, up: bool, duration_ms: int) -> None:
    await require_controller(controller, LPComfortController)._move(
        profile.MOVEMENT[f"{axis}_{'up' if up else 'down'}"],
        duration_ms,
    )


def _light_bucket(alpha: int) -> int | None:
    return profile.BRIGHTNESS.index(alpha) + 1 if alpha in profile.BRIGHTNESS else None


async def _save_error(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _save_snore(controller: BedController) -> None:
    await require_controller(controller, LPComfortController).save_snore()


_SAVE_SNORE = save_button(
    "save_anti_snore",
    "Save anti-snore",
    _save_error,
    enforce_confirmation=True,
    confirmed_press_fn=_save_snore,
)


async def _save_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


_SAVE_BUTTONS = (
    *(
        save_button(
            f"program_memory_{slot}",
            f"Save {name}",
            _save_error,
            meaning=f"Save Memory {slot}",
            requires_confirmation=True,
            enforce_confirmation=True,
            confirmed_press_fn=partial(_save_memory, slot),
            cancel_movement=False,
        )
        for slot, (name, _, _) in enumerate(profile.MEMORIES, 1)
    ),
    _SAVE_SNORE,
)


async def _set_control_lock(controller: BedController, enabled: bool) -> None:
    await controller.set_remote_control_lock(enabled)


_CONTROL_SWITCHES = (
    ControllerSwitchSpec(
        key="control_lock",
        translation_key="lp_comfort_control_lock",
        set_fn=_set_control_lock,
        state_key=REMOTE_CONTROL_LOCK,
        icon="mdi:remote-lock",
    ),
)


async def _select_massage_mode(controller: BedController, option: str) -> None:
    await require_controller(controller, LPComfortController).set_massage_mode(option)


async def _select_wave_speed(controller: BedController, option: str) -> None:
    await require_controller(controller, LPComfortController).set_wave_speed(option)


_MASSAGE_SELECTS = (
    ControllerSelectSpec(
        "massage_mode",
        "lp_comfort_massage_mode",
        _MASSAGE_MODE,
        tuple(profile.MASSAGE_MODES),
        _select_massage_mode,
        card=CARD_MASSAGE,
    ),
    ControllerSelectSpec(
        "massage_wave_speed",
        "lp_comfort_wave_speed",
        _WAVE_SPEED,
        tuple(profile.WAVE_SPEEDS),
        _select_wave_speed,
        card=CARD_MASSAGE,
    ),
)


async def build_controller(ctx: BuildContext) -> LPComfortController:
    """Allow offline entity creation, then bind each connected copy to its peer."""
    link = None
    if ctx.client is not None:
        link = resolve_link(
            ctx.client, ctx.coordinator.address, ctx.live_device_name, ctx.manufacturer_data
        )
    return LPComfortController(ctx.coordinator, link)
