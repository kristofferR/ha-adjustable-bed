"""Ordinary LP Comfort Bluetooth controls for a verified Gen2 receiver."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...card import CARD_LIGHTING, CARD_MASSAGE
from ...codec.leggett_gen2 import (
    LP_ESP_VERSION,
    LP_LIGHT_DEFAULT,
    LP_LIGHT_TIMEOUT,
    LP_SECONDARY_ESP_VERSION,
    LP_SECONDARY_SERIAL,
    LP_SECONDARY_STM_VERSION,
    LP_STM_VERSION,
    LP_SYNC_DATA,
    LP_SYNC_STATUS,
    control_lock,
    lp_comfort_legacy_secondary,
    lp_comfort_light_default,
    lp_comfort_light_flags,
    lp_comfort_light_timeout,
    lp_comfort_massage_level,
    lp_comfort_timer,
    lp_comfort_version,
    massage_wave_speed,
    rgb_enable,
    rgb_save,
)
from ...codec.leggett_gen2 import LeggettGen2Commands as Gen2
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import BED_TYPE_LP_COMFORT, CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import lp_comfort as profile
from ...state_keys import (
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    REMOTE_CONTROL_LOCK,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..gatt_write import GattWriteDeadlineExpired
from ..lifecycle import CapabilitySnapshotPolicy

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LINK_TIMEOUT = 2.0
_MASSAGE_MODE = StateKey[str | None]("lp_comfort_massage_mode")
_WAVE_SPEED = StateKey[str | None]("lp_comfort_wave_speed")
_MASSAGE_PATTERN = StateKey[str | None]("lp_comfort_massage_pattern")
_MASSAGE_PATTERN_ON = StateKey[bool | None]("lp_comfort_massage_pattern_on")
_LIGHT_PRESET = StateKey[str | None]("lp_comfort_light_preset")
_LIGHT_DEFAULT = StateKey[tuple[int, int, int] | None]("lp_comfort_light_default")
_SNORE_TIMER = StateKey[int | None]("lp_comfort_snore_timer")
_TIMER_MINUTES = range(1, 61)


@dataclass(frozen=True, slots=True)
class Link:
    """Exact GATT endpoints bound to the original client."""

    client: BleakClient
    product: int
    write: BleakGATTCharacteristic
    ack: BleakGATTCharacteristic
    state: BleakGATTCharacteristic

    @property
    def light_preview(self) -> bool:
        return "write-without-response" in self.write.properties


def resolve_link(
    client: BleakClient,
    address: str,
    name: str | None,
    manufacturer_data: Mapping[int, bytes] | None,
) -> Link:
    """Admit only a matching peer with one usable instance of each role."""
    product = profile.receiver_product(name, manufacturer_data)
    if (
        not client.is_connected
        or client.address.casefold() != address.casefold()
        or product is None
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
    return Link(client, product, write, ack, state)


class LPComfortController(BedController):
    """Use the existing Gen2 ASCII grammar with LP Comfort's own session rules."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, link: Link | None, catalog_id: int,
        *, advanced_lights: bool = False, light_preview: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self._link = link
        self._catalog_id = catalog_id
        self._catalog = profile.CATALOG[catalog_id]
        self._memories = self._catalog.memories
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
        self._light_preview = link.light_preview if link is not None else light_preview
        self._stored_advanced_lights = advanced_lights
        self._advanced_lights = link is None and advanced_lights and self._light_preview
        self._firmware: dict[str, str] = {}
        self._versions_observed = False
        self._info_reply: tuple[Callable[[bytes], bool], asyncio.Future[bytes]] | None = None
        self._has_secondary = False
        self._secondary_requested = False
        self._startup_complete = False
        self._secondary_serial_reported = False
        self._secondary_task: asyncio.Task[None] | None = None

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
        response: bool = True,
    ) -> None:
        link = self._current_link()
        if not response and not link.light_preview:
            raise self.not_supported("light color")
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
            response=response,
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

    async def async_after_connect(self, session: ControllerSession) -> None:
        link = self._current_link()
        if self._catalog.light and self._catalog.light.advanced:
            with contextlib.suppress(BedNotConnectedError, BleakError):
                await self._read_primary_versions()
                await self._send(LP_LIGHT_TIMEOUT, track=False)
                await asyncio.sleep(profile.ADVANCED_READ_INTERVAL)
                if self._is_current(link):
                    await self._send(LP_LIGHT_DEFAULT, track=False)
            if self._is_current(link):
                session.persist_capability_snapshot()
        self._startup_complete = True
        if self._has_secondary:
            self._queue_secondary(link)

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        if self._catalog.light and self._catalog.light.advanced:
            return CapabilitySnapshotPolicy(deferred_reload=True)
        return None

    def capability_snapshot(self) -> dict[str, object]:
        advanced = self._advanced_lights if self._versions_observed else self._stored_advanced_lights
        return {
            "advanced_lights": advanced and self._light_preview,
            "light_preview": self._light_preview,
        }

    async def _request_info(
        self, frame: bytes, accepts: Callable[[bytes], bool],
    ) -> bytes | None:
        response: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
        self._info_reply = (accepts, response)
        try:
            await self._send(frame, track=False)
            async def wait_for_reply() -> bytes:
                async with asyncio.timeout(_LINK_TIMEOUT):
                    return await response

            return await cancellable(wait_for_reply(), self._coordinator.cancel_command)
        except TimeoutError:
            return None
        finally:
            self._info_reply = None

    async def _read_primary_versions(self) -> None:
        clock = asyncio.get_running_loop()
        next_request = clock.time() + profile.VERSION_INTERVAL
        first = await self._request_info(LP_ESP_VERSION, _is_version)
        if first is None or (esp := lp_comfort_version(first)) is None:
            return
        self._firmware["primary_esp"] = first.decode()
        await asyncio.sleep(max(0, next_request - clock.time()))
        second = await self._request_info(LP_STM_VERSION, _is_version)
        if second is None or (stm := lp_comfort_version(second)) is None:
            return
        self._firmware["primary_stm"] = second.decode()
        self._versions_observed = True
        self._advanced_lights = (
            esp >= profile.ADVANCED_ESP_MIN and stm >= profile.ADVANCED_STM_MIN
            and self._light_preview
        )

    def _queue_secondary(self, link: Link) -> None:
        if self._secondary_requested:
            return
        self._secondary_requested = True

        async def inspect(controller: BedController) -> None:
            if controller is self and self._is_current(link):
                await self._read_secondary()

        async def run() -> None:
            with contextlib.suppress(BedNotConnectedError, BleakError):
                await self._coordinator.async_execute_controller_inspection(inspect)

        self._secondary_task = self._coordinator.entry.async_create_background_task(
            self._coordinator.hass, run(), "LP Comfort split-king information",
        )

    async def _read_secondary(self) -> None:
        queries = (
            (LP_SYNC_STATUS, lambda data: b"SYNC STATUS ACK" in data.upper(), None),
            (LP_SECONDARY_ESP_VERSION, _is_version, "secondary_esp"),
            (LP_SECONDARY_STM_VERSION, _is_version, "secondary_stm"),
            (LP_SECONDARY_SERIAL, _is_serial, None),
        )
        for frame, accepts, field in queries:
            reply = await self._request_info(frame, accepts)
            if reply is None:
                break
            if b"NACK" in reply.upper():
                legacy = await self._request_info(
                    LP_SYNC_DATA, lambda data: lp_comfort_legacy_secondary(data) is not None,
                )
                if legacy and (info := lp_comfort_legacy_secondary(legacy)) is not None:
                    self._secondary_serial_reported = True
                    self._firmware["secondary_esp"] = info[1]
                    self._firmware.pop("secondary_stm", None)
                break
            if field is not None:
                self._firmware[field] = reply.decode()
            elif frame == LP_SECONDARY_SERIAL:
                self._secondary_serial_reported = True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "catalog": self._catalog_id,
            "has_secondary_bed": self._has_secondary,
            "secondary_serial_reported": self._secondary_serial_reported,
            "firmware": dict(self._firmware),
            "default_light_rgb": self.default_light_rgb_color,
        }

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
        if self._info_reply is not None:
            self._info_reply[1].cancel()
        if self._secondary_task is not None:
            self._secondary_task.cancel()
            self._secondary_task = None

    def _receive_ack(self, link: Link, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._is_current(link):
            return
        reply = bytes(data)
        ack = reply.upper()
        if self._info_reply is not None:
            accepts, response = self._info_reply
            if not response.done() and (b"NACK" in ack or accepts(reply)):
                response.set_result(reply)
                # Secondary replies can contain a device serial.
                return
        if not _is_serial(reply) and lp_comfort_legacy_secondary(reply) is None:
            self.forward_raw_notification(profile.ACK, reply)
        if (minutes := lp_comfort_light_timeout(reply)) in _TIMER_MINUTES:
            self.forward_controller_state_updates(LIGHT_TIMER_OPTION(f"{minutes} min"))
        if (rgb := lp_comfort_light_default(reply)) is not None:
            self.forward_controller_state_updates(_LIGHT_DEFAULT(rgb))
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
        self._has_secondary = bool(data[11] & 0x80)
        flags = lp_comfort_light_flags(data[6])
        self._control_locked = bool(data[12] & 0x80)
        mode_code, speed_code = data[0] >> 4, data[0] & 0x0F
        mode = next((key for key in self._catalog.modes if profile.MASSAGE_MODES[key] == mode_code), None)
        speed = next((key for key, code in profile.WAVE_SPEEDS.items() if code == speed_code), None)
        updates = [
            REMOTE_CONTROL_LOCK(self._control_locked),
            _MASSAGE_MODE(mode),
            _MASSAGE_PATTERN_ON(mode != "regular" if mode is not None else None),
            _WAVE_SPEED(speed),
            *(
                massage_intensity(zone)(
                    lp_comfort_massage_level(data[2 + profile.MASSAGE_CHANNELS[zone]])
                )
                for zone in self._catalog.zones
            ),
        ]
        if flags is not None:
            self._light_on = flags[0]
            updates.append(UNDER_BED_LIGHTS_ON(self._light_on))
        self._light_alpha = data[10]
        rgb = (data[7], data[8], data[9])
        updates.extend((UNDER_BED_LIGHTS_RGB(rgb), _LIGHT_PRESET(self._palette_value(rgb))))
        updates.append(LIGHT_LEVEL(_light_bucket(self._light_alpha)))
        if self._control_locked:
            self._moving = False
        self.forward_controller_state_updates(*updates)
        self._lock_report.set()
        if self._startup_complete and self._has_secondary:
            self._queue_secondary(link)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, timed_move_fn=partial(_timed_move, spec.key), stop_scope="side")
            for spec in super().motor_control_specs
            if spec.key in self._catalog.axes
        )

    @property
    def has_pillow_support(self) -> bool:
        return "pillow" in self._catalog.axes

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self._catalog.axes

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

    async def _move_axis(self, axis: str, up: bool, duration_ms: int | None = None) -> None:
        if axis not in self._catalog.axes:
            raise self.not_supported(f"{axis} movement")
        await self._move(profile.MOVEMENT[f"{axis}_{'up' if up else 'down'}"], duration_ms)

    async def move_back_up(self) -> None:
        await self._move_axis("back", True)

    async def move_back_down(self) -> None:
        await self._move_axis("back", False)

    async def move_legs_up(self) -> None:
        await self._move_axis("legs", True)

    async def move_legs_down(self) -> None:
        await self._move_axis("legs", False)

    async def move_pillow_up(self) -> None:
        await self._move_axis("pillow", True)

    async def move_pillow_down(self) -> None:
        await self._move_axis("pillow", False)

    async def move_lumbar_up(self) -> None:
        await self._move_axis("lumbar", True)

    async def move_lumbar_down(self) -> None:
        await self._move_axis("lumbar", False)

    async def stop_all(self) -> None:
        await self._send(Gen2.STOP, cancel_event=asyncio.Event(), allowed_while_locked=True)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all
    move_pillow_stop = move_lumbar_stop = stop_all

    @property
    def memory_slot_count(self) -> int:
        return len(self._memories)

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return tuple(name for name, _, _ in self._memories)

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self._memories)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self._memories)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._catalog.has_snore

    @property
    def supports_preset_flat(self) -> bool:
        return self._catalog.has_flat

    async def preset_flat(self) -> None:
        if not self.supports_preset_flat:
            raise self.not_supported("flat preset")
        await self._send(Gen2.PRESET_FLAT)

    async def preset_anti_snore(self) -> None:
        if not self.supports_preset_anti_snore:
            raise self.not_supported("anti-snore preset")
        await self._send(Gen2.PRESET_ANTI_SNORE)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"memory preset {memory_num}")
        await self._send(self._memories[memory_num - 1][1])

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported(f"saving memory preset {memory_num}")
        await self._send(self._memories[memory_num - 1][2])

    async def save_snore(self) -> None:
        if not self.supports_preset_anti_snore:
            raise self.not_supported("saving anti-snore")
        await self._send(profile.SNORE_SAVE)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            _memory_button(slot, name) for slot, (name, _, _) in enumerate(self._memories, 1)
        ]
        if self.supports_preset_anti_snore:
            buttons.append(_SAVE_SNORE)
        light = self._catalog.light
        if light is not None and light.saves_default and _SAVE_LIGHT_DEFAULT is not None:
            buttons.append(_SAVE_LIGHT_DEFAULT)
        return tuple(buttons)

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
        if len(self._catalog.modes) == 3:
            return (*_CONTROL_SWITCHES, _MASSAGE_PATTERN_SWITCH)
        return _CONTROL_SWITCHES

    @property
    def supports_lights(self) -> bool:
        return self._catalog.light is not None

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_color_control(self) -> bool:
        return self._catalog_id == profile.PRODUCT_ID or self._advanced_lights

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        return self._catalog.light is not None and self._catalog.light.advanced

    @property
    def supported_color_modes(self) -> frozenset[str]:
        return frozenset(("rgb",)) if self.supports_light_color_control else frozenset(("onoff",))

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return self._coordinator.controller_state.get(_LIGHT_DEFAULT)

    @property
    def supports_light_level_control(self) -> bool:
        light = self._catalog.light
        return light is not None and light.brightness and not self._advanced_lights

    @property
    def light_level_min(self) -> int:
        return 1

    @property
    def light_level_max(self) -> int:
        return len(profile.BRIGHTNESS)

    async def lights_on(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
            await self._send(rgb_enable(True))

    async def lights_off(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self._send(rgb_enable(False))

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if not self.supports_light_color_control:
            raise self.not_supported("light color")
        await self._set_color(rgb_color)

    def _palette_value(self, rgb: tuple[int, int, int]) -> str | None:
        light = self._catalog.light
        if light is None:
            return None
        return next((color for color in light.colors if profile.PALETTE[color] == rgb), None)

    async def set_light_preset(self, option: str) -> None:
        light = self._catalog.light
        if not self._supports_palette or light is None or option not in light.colors:
            raise self.not_supported("light color preset")
        await self._set_color(profile.PALETTE[option])

    async def _set_color(self, rgb: tuple[int, int, int]) -> None:
        await self._await_unlocked(self._current_link())
        light = self._catalog.light
        assert light is not None
        alpha = 0xFF if light.advanced or self._light_on else self._saved_alpha()
        updates = [UNDER_BED_LIGHTS_RGB(rgb), _LIGHT_PRESET(self._palette_value(rgb))]
        if not light.advanced:
            updates.append(LIGHT_LEVEL(_light_bucket(alpha)))
        with self.sent_state(*updates):
            await self._send(Gen2.rgb_set(*rgb, alpha), response=not light.advanced)

    def _saved_alpha(self) -> int:
        level = self._coordinator.controller_state.get(LIGHT_LEVEL)
        return profile.BRIGHTNESS[level - 1] if level is not None else self._light_alpha

    async def set_light_level(self, level: int) -> None:
        if not self.supports_light_level_control or not 1 <= level <= self.light_level_max:
            raise self.not_supported(f"light level {level}")
        with self.sent_state(LIGHT_LEVEL(level)):
            await self._send(Gen2.brightness_set(profile.BRIGHTNESS[level - 1]))

    async def save_light_default(self) -> None:
        light = self._catalog.light
        if light is None or not light.saves_default:
            raise self.not_supported("saving the light default")
        link = self._current_link()
        await self._await_unlocked(link)
        rgb = (
            profile.PALETTE[light.colors[0]] if len(light.colors) == 1
            else self._coordinator.controller_state.get(UNDER_BED_LIGHTS_RGB)
        )
        if rgb is None:
            raise self.not_supported("saving an unknown light color")
        if self._advanced_lights:
            await self._set_color(rgb)
            if not await self._command_delay(link, profile.ADVANCED_SAVE_DELAY):
                return
            frame = rgb_save(rgb)
        else:
            frame = rgb_save(rgb, self._saved_alpha())
        with self.sent_state(_LIGHT_DEFAULT(rgb)):
            await self._send(frame)

    @property
    def supports_light_timer(self) -> bool:
        return self._catalog.settings_timers or self._advanced_lights

    @property
    def light_timer_options(self) -> list[str]:
        return [f"{minutes} min" for minutes in _TIMER_MINUTES] if self.supports_light_timer else []

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise self.not_supported("light timer duration")
        minutes = int(timer_option.removesuffix(" min"))
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option)):
            await self._send(lp_comfort_timer("light", minutes))

    @property
    def supports_massage(self) -> bool:
        return bool(self._catalog.zones)

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(self._catalog.zones)

    @property
    def massage_intensity_max(self) -> int:
        return 3

    @property
    def supports_massage_timer(self) -> bool:
        return self._catalog.settings_timers

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def massage_timer_options(self) -> list[int]:
        return list(_TIMER_MINUTES) if self.supports_massage_timer else []

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer or minutes not in _TIMER_MINUTES:
            raise self.not_supported("massage timer duration")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._send(lp_comfort_timer("massage", minutes))

    async def set_snore_timer(self, minutes: float) -> None:
        if not self._catalog.settings_timers or minutes not in _TIMER_MINUTES:
            raise self.not_supported("anti-snore timer duration")
        with self.sent_state(_SNORE_TIMER(int(minutes))):
            await self._send(lp_comfort_timer("snore", int(minutes)))

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (_SNORE_TIMER_SPEC,) if self._catalog.settings_timers else ()

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in self._catalog.zones or not 0 <= level <= self.massage_intensity_max:
            raise self.not_supported(f"{zone} massage level {level}")
        link = self._current_link()
        await self._set_massage_level(zone, level)
        if level == 0 and self._catalog.modes and all(
            self._coordinator.controller_state.get(massage_intensity(other)) == 0
            for other in self._catalog.zones
            if other != zone
        ):
            await self._reset_massage_mode(link)

    async def _set_massage_level(self, zone: str, level: int) -> None:
        with self.sent_state(massage_intensity(zone)(level)):
            await self._send(Gen2.massage_set(profile.MASSAGE_CHANNELS[zone], level))

    async def _command_delay(self, link: Link, seconds: float) -> bool:
        cancel = self._coordinator.cancel_command
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(seconds):
                await cancel.wait()
        if cancel.is_set() or not self._is_current(link):
            note_frame_skipped()
            return False
        return True

    async def _reset_massage_mode(self, link: Link) -> None:
        if await self._command_delay(link, profile.MASSAGE_RESET_DELAY):
            await self._set_massage_mode("regular")

    async def massage_off(self) -> None:
        link = self._current_link()
        if not self.supports_massage:
            raise self.not_supported("massage")
        for zone in self._catalog.zones:
            await self._set_massage_level(zone, 0)
        if self._catalog.modes:
            await self._reset_massage_mode(link)

    def _massage_running(self) -> bool:
        return any(
            (self._coordinator.controller_state.get(massage_intensity(zone)) or 0) > 0
            for zone in self._catalog.zones
        )

    async def _set_massage_mode(self, option: str) -> None:
        with self.sent_state(_MASSAGE_MODE(option), _MASSAGE_PATTERN_ON(option != "regular")):
            await self._send(Gen2.massage_mode(profile.MASSAGE_MODES[option]))

    async def set_massage_mode(self, option: str) -> None:
        if option not in self._catalog.modes:
            raise self.not_supported("massage mode")
        link = self._current_link()
        await self._await_unlocked(link)
        if not self._massage_running():
            raise invalid("lp_comfort_massage_inactive")
        await self._set_massage_mode(option)
        if option != "regular" and await self._command_delay(link, profile.WAVE_START_DELAY):
            await self._set_wave_speed(profile.WAVE_DEFAULT_SPEED)

    async def _set_wave_speed(self, option: str) -> None:
        with self.sent_state(_WAVE_SPEED(option)):
            await self._send(massage_wave_speed(profile.WAVE_SPEEDS[option]))

    async def set_wave_speed(self, option: str) -> None:
        if option not in profile.WAVE_SPEEDS:
            raise self.not_supported("massage speed")
        await self._await_unlocked(self._current_link())
        if (
            self._coordinator.controller_state.get(_MASSAGE_MODE)
            not in self._catalog.modes[1:]
            or not self._massage_running()
        ):
            raise invalid("lp_comfort_wave_inactive")
        await self._set_wave_speed(option)

    def choose_massage_pattern(self, option: str) -> None:
        self.forward_controller_state_updates(_MASSAGE_PATTERN(option))

    async def set_massage_pattern_enabled(self, enabled: bool) -> None:
        if enabled:
            state = self._coordinator.controller_state
            chosen = state.get(_MASSAGE_PATTERN) or state.get(_MASSAGE_MODE)
            await self.set_massage_mode(chosen if chosen in ("wave", "pulse") else "wave")
        else:
            await self._set_massage_mode("regular")

    @property
    def _supports_palette(self) -> bool:
        light = self._catalog.light
        return (
            light is not None and len(light.colors) > 1 and not self._advanced_lights
            and (not light.advanced or self._light_preview)
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = []
        light = self._catalog.light
        if light is not None and self._supports_palette:
            specs.append(replace(_LIGHT_PRESET_SPEC, options=light.colors))
        if self._catalog.modes:
            if len(self._catalog.modes) == 3:
                specs.append(replace(_PATTERN_SPEC, local_select_fn=self.choose_massage_pattern))
            else:
                specs.append(replace(_MODE_SPEC, options=self._catalog.modes))
            speed_translation = (
                "lp_comfort_massage_speed"
                if "pulse" in self._catalog.modes else _SPEED_SPEC.translation_key
            )
            specs.append(replace(_SPEED_SPEC, translation_key=speed_translation))
        return tuple(specs)


async def _timed_move(axis: str, controller: BedController, up: bool, duration_ms: int) -> None:
    await require_controller(controller, LPComfortController)._move_axis(axis, up, duration_ms)


def _is_version(reply: bytes) -> bool:
    return lp_comfort_version(reply) is not None


def _is_serial(reply: bytes) -> bool:
    return bool(reply) and reply.isascii() and reply.isalnum()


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


def _memory_button(slot: int, name: str) -> ControllerButtonSpec:
    return save_button(
        f"program_memory_{slot}",
        f"Save {name}",
        _save_error,
        meaning=f"Save Memory {slot}",
        requires_confirmation=True,
        enforce_confirmation=True,
        confirmed_press_fn=partial(_save_memory, slot),
        cancel_movement=False,
    )


async def _save_light_default(controller: BedController) -> None:
    await require_controller(controller, LPComfortController).save_light_default()


_SAVE_LIGHT_DEFAULT = catalog_button(
    "save_light_default", "Save light default", _save_light_default,
    kind=Kind.LIGHT, cancel_movement=False,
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


async def _choose_massage_pattern(controller: BedController, option: str) -> None:
    require_controller(controller, LPComfortController).choose_massage_pattern(option)


async def _toggle_massage_pattern(controller: BedController, enabled: bool) -> None:
    await require_controller(controller, LPComfortController).set_massage_pattern_enabled(enabled)


async def _select_light_preset(controller: BedController, option: str) -> None:
    await require_controller(controller, LPComfortController).set_light_preset(option)


async def _set_snore_timer(controller: BedController, minutes: float) -> None:
    await require_controller(controller, LPComfortController).set_snore_timer(minutes)


_MODE_SPEC = ControllerSelectSpec(
    "massage_mode", "lp_comfort_massage_mode", _MASSAGE_MODE, (), _select_massage_mode,
    card=CARD_MASSAGE,
)
_SPEED_SPEC = ControllerSelectSpec(
    "massage_wave_speed", "lp_comfort_wave_speed", _WAVE_SPEED,
    tuple(profile.WAVE_SPEEDS), _select_wave_speed, card=CARD_MASSAGE,
)
_PATTERN_SPEC = ControllerSelectSpec(
    "massage_pattern", "lp_comfort_massage_pattern", _MASSAGE_PATTERN, ("wave", "pulse"),
    _choose_massage_pattern, card=CARD_MASSAGE,
)
_MASSAGE_PATTERN_SWITCH = ControllerSwitchSpec(
    key="massage_pattern_on", translation_key="lp_comfort_massage_pattern",
    set_fn=_toggle_massage_pattern, state_key=_MASSAGE_PATTERN_ON, card=CARD_MASSAGE,
)
_LIGHT_PRESET_SPEC = ControllerSelectSpec(
    "light_color_preset", "lp_comfort_light_preset", _LIGHT_PRESET, (), _select_light_preset,
    card=CARD_LIGHTING,
)
_SNORE_TIMER_SPEC = ControllerNumberSpec(
    "snore_timer", "lp_comfort_snore_timer", _SNORE_TIMER, 1, 60, 1, _set_snore_timer,
    native_unit_of_measurement="min", assumed_state=True,
)


async def build_controller(ctx: BuildContext) -> LPComfortController:
    """Allow offline entity creation, then bind each connected copy to its peer."""
    # The released route had no saved LP Comfort product and always used 10000.
    saved = ctx.data.get(CONF_PRODUCT_TYPE)
    product = saved if type(saved) is int else profile.PRODUCT_ID
    catalog_id = profile.catalog_id(product)
    if catalog_id is None:
        raise BedNotConnectedError("lp_comfort_receiver")
    link = None
    if ctx.client is not None:
        link = resolve_link(
            ctx.client, ctx.coordinator.address, ctx.live_device_name, ctx.manufacturer_data
        )
        if link.product != product:
            raise BedNotConnectedError("lp_comfort_receiver")
    stored = ctx.stored_capabilities(BED_TYPE_LP_COMFORT)
    advanced_lights = stored is not None and stored.get("advanced_lights") is True
    return LPComfortController(
        ctx.coordinator, link, catalog_id,
        advanced_lights=advanced_lights,
        light_preview=stored is not None and stored.get("light_preview", advanced_lights) is True,
    )
