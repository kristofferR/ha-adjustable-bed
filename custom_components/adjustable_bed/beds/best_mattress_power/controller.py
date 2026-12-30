"""Direct BLE control for Best Mattress Power Base 2.0.1 receivers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from functools import partial
from math import ceil
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_CONTROLLED_SIDE, memory_card
from ...codec import richmat as codec
from ...command_scheduler import command_frames_counted, current_command_context, note_frame_skipped
from ...command_target import admitted_command_target
from ...controller_state import StateKey
from ...errors import BedModelMismatchError, BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import best_mattress as profile
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import BedController
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    POSITION_UNIT_DEGREES,
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from ..gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

from .accessories import Accessories
from .labels import item_label

_VERSION_REPLY_TIMEOUT_SECONDS = 1.0
_MOVEMENT_WRITE_TIMEOUT_SECONDS = 1.0
SIDE = StateKey[str | None]("best_mattress_side")
ALARM_STATUS = StateKey[str | None]("best_mattress_alarm_status")
_DISCOVERED = StateKey[tuple[int | None, bool, bool, bool, bool, bool]](
    "best_mattress_discovered_controls"
)
_PRESET_NAMES = {
    "flat": "Flat",
    "zero_g": "Zero gravity",
    "anti_snore": "Anti-snore",
    "tv": "TV",
    "lounge": "Lounge",
}
_SIDES = {"left": 0, "right": 1, "both": 2}
_SIDE_BY_OPTION = {str(value): side for side, value in _SIDES.items()}


class _MovementWindowFinished(Exception):
    """The bounded movement has no refresh time remaining."""


@dataclass(frozen=True)
class Transport:
    single: bool
    writer: BleakGATTCharacteristic | None
    notifier: BleakGATTCharacteristic | None

    @property
    def response(self) -> bool:
        return self.writer is not None and "write-without-response" not in self.writer.properties


def select_transport(client: BleakClient) -> Transport | None:
    """Keep the first eligible role and the last allowed service's framing."""
    writer = notifier = None
    selected = None
    for service in client.services:
        if (selected_service := profile.TRANSPORT_BY_UUID.get(service.uuid.lower())) is None:
            continue
        selected = selected_service
        for characteristic in service.characteristics:
            properties = characteristic.properties
            if notifier is None and "notify" in properties:
                notifier = characteristic
            if (
                writer is None
                and characteristic.uuid.lower() == selected.write_uuid
                and "write" in properties
            ):
                writer = characteristic
    return None if selected is None else Transport(selected.single, writer, notifier)


class BestMattressController(BedController):
    """Control a receiver selected explicitly by its Best Mattress product code."""

    def __init__(self, coordinator: AdjustableBedCoordinator, code: str) -> None:
        super().__init__(coordinator)
        self.code = code
        self.model = profile.MODELS[code]
        self._transport: Transport | None = None
        self._notify_characteristic: BleakGATTCharacteristic | None = None
        self._buffer = codec.NextHeaderBuffer()
        self._expiry: asyncio.TimerHandle | None = None
        self._version: int | None = None
        self._version_ready = asyncio.Event()
        self._clock_available = False
        self._last_write: float | None = None
        prior = _SIDE_BY_OPTION.get(coordinator.controller_state.get(SIDE) or "")
        if prior is not None and len(self.model.sides) > 1 and _SIDES[prior] in self.model.sides:
            self._framed_side, self._side = True, prior
        else:
            self._framed_side = False
            self._side = "right" if "right_default" in self.model.capabilities else "left"
        self._notify_session: object | None = None
        self._accessories = Accessories(self)
        self._startup_complete = False

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self._startup_complete

    @property
    def execution(self) -> ExecutionCapabilities:
        return profile.EXECUTION

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "product": self.code,
            "protocol_version": self._version,
            **self._accessories.diagnostics,
        }

    @property
    def control_characteristic_uuid(self) -> str:
        if self._transport is not None and (writer := self._transport.writer) is not None:
            return writer.uuid
        return codec.TRANSPORTS["w1"].write_uuid

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def timed_move_owns_release(self) -> bool:
        return True

    def timed_movement_requires_live(self, motor: str, direction: str) -> bool:
        return motor != "back" and any(
            motor == axis for axis in self.model.normal_axes | self.model.version_one_axes
        )

    def command_capabilities_require_live(self, action: str) -> bool:
        if action == "memory":
            return any(
                item.name.startswith("MemoryPosition")
                for item in (*self.model.presets, *self.model.version_one_presets)
            )
        return action in ("clock", "alarm") and bool(
            self.model.alarms or self.model.version_one_alarms
        )

    @property
    def command_capability_session(self) -> Transport | None:
        client = self.client
        return self._transport if client is not None and client.is_connected else None

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self._require_motor(motor, direction == "down")

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(
            build_position_number_spec(axis, max_value=limit, unit=POSITION_UNIT_DEGREES)
            for axis, limit in self._angle_limits.items()
        )

    @property
    def _angle_limits(self) -> dict[profile.Axis, int]:
        return profile.ANGLE_LIMITS.get(self.code, {}) if self._version == 1 else {}

    @property
    def supports_direct_position_control(self) -> bool:
        return bool(self._angle_limits)

    @property
    def position_validation_requires_connection(self) -> bool:
        return self.code in profile.ANGLE_LIMITS

    def validate_position_request(self, motor: str, position: float) -> None:
        if not any(
            axis == motor and 0 <= position <= limit for axis, limit in self._angle_limits.items()
        ):
            raise invalid("best_mattress_control_unavailable")

    async def set_motor_position(self, motor: str, position: int) -> None:
        self.validate_position_request(motor, position)
        await self._send(
            codec.packed_motor(profile.POSITION_AXES.index(motor), position),
            before_write=partial(self.validate_position_request, motor, position),
        )

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._transport = select_transport(client)
        if self._transport is None or self._transport.writer is None:
            raise BedNotConnectedError("best_mattress_write_unavailable")

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        client, transport = self.client, self._transport
        if client is None or transport is None or transport.notifier is None:
            return

        token = self._notify_session = object()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self.client is client and client.is_connected and self._notify_session is token:
                self._notification(sender, data)

        self._buffer.expire()
        self._notify_characteristic = transport.notifier
        try:
            await client.start_notify(transport.notifier, receive)
        except BaseException:
            self.on_disconnect()
            raise

    async def stop_notify(self) -> None:
        client, notifier = self.client, self._notify_characteristic
        self.on_disconnect()
        if client is not None and client.is_connected and notifier is not None:
            with suppress(BleakError):
                await client.stop_notify(notifier)
        await super().stop_notify()

    def on_disconnect(self) -> None:
        self._startup_complete = False
        self._notify_characteristic = None
        self._notify_session = None
        self._accessories.clear_session()
        self._version = None
        self._version_ready.clear()
        self._clock_available = False
        self._last_write = None
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        self._buffer.expire()

    def _discovery_state(self) -> tuple[int | None, bool, bool, bool, bool, bool]:
        return (
            self._version,
            self._clock_available,
            self._accessories.light_seen,
            self._accessories.detection_seen,
            self._accessories.snore_seen,
            self._accessories.blanket_seen,
        )

    def _notification(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        packet = bytes(data)
        self.forward_raw_notification(sender.uuid, packet, log_payload=False)
        previous = self._discovery_state()
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        for frame in self._buffer.feed(packet):
            if frame == bytes.fromhex("6e09010078"):
                self._clock_available = True
            elif frame == bytes.fromhex("6e07010177"):
                self.forward_controller_state_updates(ALARM_STATUS("set"))
            elif frame == bytes.fromhex("6e07010278"):
                self.forward_controller_state_updates(ALARM_STATUS("cancelled"))
            elif len(frame) == 5 and frame[1] == 0x90:
                self._common_reply(frame[2], frame[3])
            self._accessories.receive(frame)
        if self._buffer.pending:
            self._expiry = asyncio.get_running_loop().call_later(0.5, self._buffer.expire)
        if self._startup_complete and (current := self._discovery_state()) != previous:
            self.forward_controller_state_updates(_DISCOVERED(current))

    def _common_reply(self, selector: int, value: int) -> None:
        if selector == 0:
            self._version = value
            self._version_ready.set()
        elif selector >> 4 == 3:
            axis = profile.POSITION_AXES[(selector >> 2) & 3]
            if axis in self._axes and self._notify_callback is not None:
                self._notify_callback(axis, float(value))

    def _frame(self, key: int, action: str = "", *, side: int | None = None) -> bytes:
        single = self._transport is not None and self._transport.single
        if side is None:
            target = self.command_side or admitted_command_target(self._coordinator)
            if single and (target is not None or self._framed_side):
                raise invalid("best_mattress_control_unavailable")
            side = _SIDES[target or self._side]
        return codec.function(key, side, action=action, single=single)

    async def _send(
        self,
        frame: bytes,
        *,
        client: BleakClient | None = None,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        count: int = 1,
        before_write: Callable[[], None] | None = None,
        command_factory: Callable[[], bytes] | None = None,
        submitted: Callable[[], None] | None = None,
        pacing_ms: int | None = None,
        write_timeout: float | None = None,
        write_deadline: float | None = None,
    ) -> bool:
        client = client or self.client
        transport = self._transport
        if client is None or transport is None or (writer := transport.writer) is None:
            raise BedNotConnectedError
        loop = asyncio.get_running_loop()
        pacing = profile.WRITE_MS if pacing_ms is None else pacing_ms
        if self._last_write is not None:
            remaining = self._last_write + pacing / 1000 - loop.time()
            if remaining > 0:
                await asyncio.sleep(remaining)

        def on_submit() -> None:
            self._last_write = loop.time()
            if submitted is not None:
                submitted()

        written = False

        def on_write() -> None:
            nonlocal written
            written = True

        await self._write_gatt_with_retry(
            writer.uuid,
            frame,
            repeat_count=count,
            repeat_delay_ms=max(profile.WRITE_MS, pacing),
            cancel_event=cancel,
            response=transport.response,
            characteristic=writer,
            expected_client=client,
            before_write=before_write,
            command_factory=command_factory,
            on_submit=on_submit,
            on_write=on_write,
            track_command_write=track,
            wall_clock_pacing=True,
            settle_write=True,
            write_timeout=write_timeout,
            write_deadline=write_deadline,
        )
        return written

    async def _send_bounded_stop(
        self,
        frame: bytes,
        *,
        client: BleakClient | None = None,
        pacing_ms: int | None = None,
        before_write: Callable[[], None] | None = None,
    ) -> bool:
        loop = asyncio.get_running_loop()
        end = loop.time() + _MOVEMENT_WRITE_TIMEOUT_SECONDS

        def check_stop() -> None:
            if loop.time() >= end:
                note_frame_skipped()
                raise GattWriteDeadlineExpired
            if before_write is not None:
                before_write()

        # Both the wait for the writer and the shielded acknowledgement share
        # this deadline. An uncertain STOP must reach the caller as a failure.
        async with asyncio.timeout_at(end):
            return await self._send(
                frame, client=client, cancel=asyncio.Event(), pacing_ms=pacing_ms,
                before_write=check_stop, write_deadline=end,
            )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = profile.WRITE_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(command, cancel=cancel_event, count=repeat_count)

    async def _send_setting(
        self,
        frames: tuple[bytes, bytes],
        *,
        check: Callable[[], None],
    ) -> None:
        """Complete a started setting on its original link or report a write failure."""
        first, second = frames
        client = self.client

        async def write_setting() -> None:
            if not await self._send(first, client=client, before_write=check):
                return
            # STOP still owns admission to the first frame. Once the receiver
            # accepted it, finish the setting before handing back the writer.
            with command_frames_counted():
                await self._send(second, client=client, cancel=asyncio.Event(), before_write=check)

        await settled(write_setting(), eager_start=True)

    async def _probe(self, key: int, action: str) -> None:
        await self._send(self._frame(key, action, side=0), cancel=asyncio.Event(), track=False)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        await self._probe(0, profile.EXIT_LIMIT)
        if len(self.model.sides) > 1 and self._transport is not None and not self._transport.single:
            self._framed_side = True
            self.forward_controller_state_updates(SIDE(str(_SIDES[self._side])))
        # Preserve the app's pre-probe sync if the receiver already reported
        # its normal menu. An unknown version cannot admit the clock write.
        clock_synced = self._version is not None and self.supports_clock_sync
        if clock_synced:
            await self._sync_clock(track=False)
        if "blanket" in self.model.capabilities:
            await self._accessories.probe_blanket()
        for action, key in profile.PROBES:
            await self._probe(key, action)
        if self.model.snore:
            await self._accessories.probe_snore()
        if self._notify_characteristic is not None and self._version is None:
            try:
                async with asyncio.timeout(_VERSION_REPLY_TIMEOUT_SECONDS):
                    await self._version_ready.wait()
            except TimeoutError as err:
                await self.stop_notify()
                raise BedNotConnectedError("best_mattress_version_unavailable") from err
        if not session.is_current():
            raise BedNotConnectedError
        if self._version == 1:
            for action, key in profile.VERSION_ONE_PROBES:
                await self._probe(key, action)
        if self.supports_clock_sync and not clock_synced:
            await self._sync_clock(track=False)
        self._startup_complete = True
        self.forward_controller_state_updates(_DISCOVERED(self._discovery_state()))

    @property
    def _axes(self) -> profile.Motors:
        return self.model.version_one_axes if self._version == 1 else self.model.normal_axes

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key=axis,
                translation_key=axis,
                position_key=axis if axis in profile.POSITION_AXES else None,
                max_angle=self._angle_limits.get(axis, 68),
                open_fn=partial(_move_axis, axis, False),
                close_fn=partial(_move_axis, axis, True),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                opens_only=keys[1] is None,
                scheduler_resource="*",
                key_codes=keys,
                entity_registry_enabled_default=axis in self._axes,
                available_fn=partial(_axis_available, axis),
                timed_move_fn=partial(_timed_axis, axis),
            )
            for axis, keys in (self.model.normal_axes | self._axes).items()
            if keys[0] is not None
        )

    def _require_motor(self, axis: str, down: bool) -> int:
        for name, keys in self._axes.items():
            if name == axis and (key := keys[int(down)]) is not None:
                if axis == "back" or self._version is not None:
                    return key
        raise invalid("best_mattress_control_unavailable")

    async def _sustain(
        self,
        frame: bytes,
        check: Callable[[], object],
        *,
        pacing_ms: int | None = None,
        duration_ms: int | None = None,
        side: int | None = None,
    ) -> None:
        client = self.client
        token = self._transport
        generation = self._coordinator.connection_generation
        stop = self._frame(codec.STOP, side=side)
        cancel = self._coordinator.cancel_command
        leased = self.leased_hold_refreshes(profile.WRITE_MS)
        if leased is not None:
            duration_ms = None
        count = leased or (
            ceil(duration_ms / profile.WRITE_MS) if duration_ms is not None
            else self._coordinator.motor_pulse_count
        )
        if count == 0:
            note_frame_skipped()
            return
        started = False
        loop = asyncio.get_running_loop()
        deadline = asyncio.timeout(None)

        def submitted() -> None:
            nonlocal started
            if not started:
                started = True
                if duration_ms is not None:
                    deadline.reschedule(loop.time() + duration_ms / 1000)

        with suppress(TimeoutError):
            await asyncio.wait_for(cancel.wait(), profile.WRITE_MS / 1000)
        if cancel.is_set():
            note_frame_skipped()
            return

        def same_link() -> bool:
            return token is self._transport and generation == self._coordinator.connection_generation

        def check_link() -> None:
            if not same_link():
                raise BedNotConnectedError

        async def release() -> None:
            if not started or not same_link():
                return
            sent = await self._send_bounded_stop(stop, client=client, pacing_ms=pacing_ms, before_write=check_link)
            if sent and (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True

        def recheck() -> None:
            check_link()
            if (end := deadline.when()) is not None and loop.time() >= end:
                note_frame_skipped()
                raise _MovementWindowFinished
            check()

        # The first tick and GATT lane wait are cancellable but do not use the
        # movement budget. Once submitted, every refresh shares one deadline.
        async with self.releasing(release):
            write_timed_out = False
            try:
                async with deadline:
                    try:
                        await self._send(
                            frame,
                            client=client,
                            cancel=cancel,
                            count=count,
                            before_write=recheck,
                            submitted=submitted,
                            pacing_ms=pacing_ms,
                            write_timeout=_MOVEMENT_WRITE_TIMEOUT_SECONDS,
                        )
                    except TimeoutError:
                        # Settlement can deliver a backend failure after the
                        # movement timer already requested cancellation.
                        write_timed_out = True
                        raise
                    if duration_ms is not None:
                        await cancel.wait()
            except _MovementWindowFinished:
                pass
            except TimeoutError:
                if write_timed_out or not deadline.expired():
                    raise

    async def move_axis(
        self, axis: profile.Axis, down: bool, *, duration_ms: int | None = None
    ) -> None:
        key = self._require_motor(axis, down)

        def check() -> None:
            if self._require_motor(axis, down) != key:
                raise invalid("best_mattress_control_unavailable")

        await self._sustain(
            self._frame(key),
            check,
            pacing_ms=50 if self.code == "KKRN" else None,
            duration_ms=duration_ms,
        )

    async def move_back_up(self) -> None:
        await self.move_axis("back", False)

    async def move_back_down(self) -> None:
        await self.move_axis("back", True)

    async def move_legs_up(self) -> None:
        await self.move_axis("legs", False)

    async def move_legs_down(self) -> None:
        await self.move_axis("legs", True)

    async def stop_all(self) -> None:
        await self._send_bounded_stop(self._frame(codec.STOP))

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    def _require_ready(self) -> None:
        if self._version is None:
            raise invalid("best_mattress_control_unavailable")

    def validate_after_sales(self) -> None:
        self._require_ready()
        self._frame(0)

    async def after_sales(self, operation: str) -> None:
        self.validate_after_sales()
        key, sustained = profile.AFTER_SALES[operation]
        frame = self._frame(key)
        if sustained:
            await self._sustain(frame, self._require_ready)
        else:
            await self._send(frame, before_write=self._require_ready)

    @property
    def selected_command_target(self) -> str | None:
        return self._side if self._framed_side else None

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = self._accessories.select_specs()
        if len(self.model.sides) <= 1 or (self._transport is not None and self._transport.single):
            return specs
        return (
            *specs,
            ControllerSelectSpec(
                "best_mattress_side",
                "goodvibe_side",
                SIDE,
                tuple(str(side) for side in self.model.sides),
                _select_side,
                local_select_fn=self._select_side,
                card=CARD_CONTROLLED_SIDE,
            ),
        )

    def _select_side(self, value: str) -> None:
        if (side := _SIDE_BY_OPTION.get(value)) is None or _SIDES[side] not in self.model.sides:
            raise invalid("best_mattress_control_unavailable")
        if self._transport is not None and self._transport.single:
            raise invalid("best_mattress_control_unavailable")
        self._framed_side = True
        self._side = side
        self.forward_controller_state_updates(SIDE(value))

    @property
    def _presets(self) -> tuple[profile.Item, ...]:
        return self.model.version_one_presets if self._version == 1 else self.model.presets

    @property
    def _massage(self) -> tuple[profile.Item, ...]:
        return self.model.version_one_massage if self._version == 1 else self.model.massage

    def _preset_item(self, name: str) -> profile.Item | None:
        return next(
            (item for item in self._presets if profile.PRESET_ITEMS.get(item.name) == name), None
        )

    @property
    def _held_presets(self) -> dict[str, tuple[profile.Item, str]]:
        controls = {
            profile.PRESET_ITEMS[item.name]: (item, "preset")
            for item in self._presets
            if item.sustained and item.name in profile.PRESET_ITEMS
        }
        if (flat := self._motor_item("MotorReset")) is not None and flat.sustained:
            controls["flat"] = (flat, "motor")
        return controls

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._held_presets)

    @property
    def held_control_options_require_live(self) -> bool:
        return True

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._held_presets or duration_ms < 100:
            raise invalid("best_mattress_control_unavailable")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        item, menu = self._held_presets[control]
        await self._send_item(item, menu, duration_ms=duration_ms)

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return self.combined_standard_button_keys | frozenset(
            f"program_memory_{slot}" for slot in range(1, self.memory_slot_count + 1)
        )

    @property
    def combined_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"preset_{name}" for name in self._held_presets)

    async def _send_item(
        self,
        item: profile.Item,
        menu: str,
        *,
        save: bool = False,
        side: int | None = None,
        duration_ms: int | None = None,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        def check() -> None:
            active = {
                "preset": self._presets,
                "massage": self._massage,
                "motor": self.model.motor_utilities,
            }[menu]
            if self._version is None or item not in active:
                raise invalid("best_mattress_control_unavailable")
            if before_write is not None:
                before_write()

        check()
        key = item.save if save else item.key
        if key is None:
            raise invalid("best_mattress_control_unavailable")
        frame = self._frame(key, side=side)
        if item.sustained and not save:
            await self._sustain(frame, check, duration_ms=duration_ms, side=side)
        else:
            await self._send(frame, before_write=check)

    def _motor_item(self, name: str) -> profile.Item | None:
        return next((item for item in self.model.motor_utilities if item.name == name), None)

    @property
    def supports_preset_flat(self) -> bool:
        return self._motor_item("MotorReset") is not None

    async def preset_flat(self) -> None:
        item = self._motor_item("MotorReset")
        if item is None:
            raise invalid("best_mattress_control_unavailable")
        await self._send_item(item, "motor")

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._preset_item("zero_g") is not None

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._preset_item("anti_snore") is not None

    @property
    def supports_preset_tv(self) -> bool:
        return self._preset_item("tv") is not None

    @property
    def supports_preset_lounge(self) -> bool:
        return self._preset_item("lounge") is not None

    async def _preset(self, name: str, *, save: bool = False) -> None:
        item = self._preset_item(name)
        if item is None:
            raise invalid("best_mattress_control_unavailable")
        await self._send_item(item, "preset", save=save)

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_lounge(self) -> None:
        await self._preset("lounge")

    @property
    def memory_slot_count(self) -> int:
        return max(
            (slot for slot in range(1, 6) if self._preset_item(f"memory_{slot}") is not None),
            default=0,
        )

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return any(
            item.save is not None and item.name.startswith("MemoryPosition")
            for item in self._presets
        )

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return self._preset_item(f"memory_{memory_num}") is not None

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        item = self._preset_item(f"memory_{memory_num}")
        return item is not None and item.save is not None

    def validate_memory_programming(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise invalid("best_mattress_control_unavailable")

    @property
    def supports_held_memory_recall(self) -> bool:
        return any(
            item.sustained and item.name.startswith("MemoryPosition") for item in self._presets
        )

    def supports_memory_recall_duration(self, slot: int) -> bool:
        item = self._preset_item(f"memory_{slot}")
        return item is not None and item.sustained

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        name = f"memory_{slot}"
        item = self._preset_item(name)

        def check() -> None:
            if self._version is None or self._preset_item(name) != item:
                raise invalid("best_mattress_control_unavailable")

        if item is None or not item.sustained:
            raise invalid("best_mattress_control_unavailable")
        check()
        await self._sustain(self._frame(item.key), check, duration_ms=hold_ms)

    async def preset_memory(self, memory_num: int) -> None:
        await self._preset(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self._preset(f"memory_{memory_num}", save=True)

    @property
    def supports_lights(self) -> bool:
        return self._motor_item("BedLight") is not None or self._accessories.has_strip

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._motor_item("BedLight") is not None

    async def lights_toggle(self) -> None:
        item = self._motor_item("BedLight")
        if item is None:
            raise invalid("best_mattress_control_unavailable")
        await self._send_item(item, "motor")

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return self.supports_light_toggle_control

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return self.supports_light_toggle_control

    @property
    def supports_light_color_control(self) -> bool:
        return self._accessories.has_strip and not self._accessories.has_cold_warm

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.supports_light_color_control else None

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return (255, 255, 255) if self.supports_light_color_control else None

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_explicit_light_on_control

    @property
    def supports_light_level_control(self) -> bool:
        return self._accessories.has_cold_warm

    @property
    def light_level_max(self) -> int:
        return 255

    async def set_light_level(self, level: int) -> None:
        await self._accessories.set_strip_level(level)

    @property
    def supports_explicit_light_off_control(self) -> bool:
        return self._accessories.has_strip

    @property
    def supports_light_state_feedback(self) -> bool:
        return self._accessories.has_strip

    def _require_strip(self) -> None:
        if not self._accessories.has_strip:
            raise invalid("best_mattress_control_unavailable")

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if not self.supports_light_color_control:
            raise invalid("best_mattress_control_unavailable")
        frame = (
            codec.record_20_len(4, 1, 1, (0, *rgb_color))
            if self._accessories.has_groove
            else codec.rgb(*rgb_color)
        )
        with self.sent_state(UNDER_BED_LIGHTS_RGB(rgb_color), UNDER_BED_LIGHTS_ON(True)):
            await self._send(frame, before_write=self._require_strip)

    async def lights_off(self) -> None:
        self._require_strip()
        frame = (
            codec.record_20_len(4, 4, 1, (0, 0))
            if self._accessories.has_groove
            else self._frame(0x75, side=0)
        )
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self._send(frame, before_write=self._require_strip)

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return self._accessories.has_groove or self._accessories.has_cold_warm

    async def lights_on(self) -> None:
        if self._accessories.has_cold_warm:
            await self._accessories.set_strip_level(self._accessories.strip_level or 255)
            return
        if not self._accessories.has_groove:
            raise invalid("best_mattress_control_unavailable")
        with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
            await self._send(codec.record_20_len(4, 4, 1, (0, 1)), before_write=self._require_strip)

    @property
    def supports_massage(self) -> bool:
        return any(item.name.startswith("Massage") for item in self._massage)

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.massage_timer_options)

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def _massage_off(self) -> profile.Item | None:
        return next((item for item in self._massage if item.name == "MassageModeAllOff"), None)

    @property
    def _timer_items(self) -> dict[int, tuple[profile.Item, str]]:
        return {
            minutes: (item, menu)
            for minutes in (10, 15, 20, 30)
            for menu, items in (("preset", self._presets), ("massage", self._massage))
            for item in items
            if item.name == f"Massage{minutes}MinuteTimer"
        }

    @property
    def massage_timer_options(self) -> list[int]:
        off = self._massage_off
        return [
            minutes for minutes, (item, _) in self._timer_items.items()
            if off is None or item.key != off.key
        ]

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self._massage_off is not None and self._massage_off.key not in (
            item.key for item, _ in self._timer_items.values()
        )

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes == 0 and self.massage_timer_can_turn_off and (off := self._massage_off) is not None:
            item, menu = off, "massage"
        elif minutes in self.massage_timer_options:
            item, menu = self._timer_items[minutes]
        else:
            raise invalid("best_mattress_control_unavailable")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._send_item(item, menu)

    async def accessory(self, item: profile.Item) -> None:
        if item.name == "MusicSwitchSoundTrack":
            await self._accessories.track(item)
        elif item == self._massage_off:
            minutes = 0 if self.massage_timer_can_turn_off else None
            with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
                await self._send_item(item, "massage")
        else:
            await self._send_item(
                item, "massage", side=0 if item.name == "MusicBlueToothSwitch" else None
            )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            replace(spec, press_fn=partial(_press_discovered_accessory, spec.key))
            for spec in self._accessories.button_specs()
        ]
        for slot in range(1, self.memory_slot_count + 1):
            if self.is_memory_slot_programmable(slot):
                key = f"program_memory_{slot}"
                buttons.append(ControllerButtonSpec(
                    key,
                    f"Save to memory {slot}",
                    partial(_program_memory, slot),
                    icon="mdi:content-save",
                    translation_key=key,
                    card=memory_card(slot, save=True),
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    combine_confirmed=True,
                    save_preset_slot=slot,
                ))
        for name, (item, menu) in self._held_presets.items():
            button = catalog_button(
                f"preset_{name}",
                _PRESET_NAMES[name] if name in _PRESET_NAMES else name.replace("_", " "),
                partial(_press_item, item, menu),
                kind=Kind.MEMORY if name.startswith("memory_") else Kind.PRESET,
                hold=ControllerHoldSpec(name),
                invalidates_position=True,
            )
            if button is not None:
                buttons.append(button)
        for item in self._presets:
            name = profile.PRESET_ITEMS.get(item.name)
            label = _PRESET_NAMES.get(name or "") or item_label(item.name)
            if label is None:
                continue
            if name is None:
                hold = (
                    ControllerHoldSpec("best_mattress_" + item.name)
                    if item.sustained
                    else None
                )
                button = catalog_button(
                    "best_mattress_" + item.name,
                    label,
                    partial(_press_item, item, "preset"),
                    kind=Kind.PRESET,
                    hold=hold,
                    invalidates_position=True,
                    enforce_confirmation=item.name.startswith("Relieve"),
                )
                if button is not None:
                    buttons.append(button)
            if item.save is not None and (name is None or not name.startswith("memory_")):
                button = catalog_button(
                    f"best_mattress_save_{name or item.name}",
                    f"Save {label}",
                    partial(_press_item, item, "preset", save=True),
                    kind=Kind.SAVE,
                    enforce_confirmation=True,
                )
                if button is not None:
                    buttons.append(button)

        for item in self._massage:
            if item.name in {"MusicPausePlay", "MusicNextSong", "MusicPreviousSong"}:
                continue
            if item.name in {"MusicVolumuUp", "MusicVolumuDown"} and {
                "MusicVolumuUp",
                "MusicVolumuDown",
            } <= {entry.name for entry in self._massage}:
                continue
            if item.name.endswith("MinuteTimer") or (
                self._version == 1
                and self.code in profile.GEAR_MODELS
                and item.name
                in {"MassageHeadInstensityStrengthen", "MassageFootInstensityStrengthen"}
            ):
                continue
            label = item_label(item.name)
            if label is None:
                continue
            slug = label.lower().replace("/", "_").replace(" ", "_")
            kind = Kind.AUDIO if item.name.startswith(("Music", "AdjustVolume")) else Kind.MASSAGE
            button = catalog_button(
                f"best_mattress_{slug}", label, partial(_accessory, item), kind=kind
            )
            if button is not None and button.key not in {existing.key for existing in buttons}:
                buttons.append(button)
        for name, label in (
            ("LightBoard", "Control panel light"),
            ("SyncOn", "Synchronize bed sides"),
            ("ControlBoxLock", "Control box lock"),
        ):
            if (item := self._motor_item(name)) is not None:
                button = catalog_button(
                    "best_mattress_" + name,
                    label,
                    partial(_press_item, item, "motor"),
                    locks=name == "ControlBoxLock",
                )
                if button is not None:
                    buttons.append(button)
        return tuple(buttons)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return self._accessories.switch_specs(_blanket_mask_ready)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return self._accessories.number_specs()

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        return self._accessories.media_specs()

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        sensors = self._accessories.sensor_specs()
        if not (self.model.alarms or self.model.version_one_alarms):
            return sensors
        return (
            *sensors,
            ControllerStateSensorSpec(
                key=ALARM_STATUS,
                translation_key="richmat_mh_alarm",
                state_key=ALARM_STATUS,
                icon="mdi:alarm",
            ),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return bool(self._alarms)

    async def _sync_clock(self, *, track: bool) -> None:
        epoch, _ = codec.time_sync(dt_util.now(), dt_util.now())
        calendar = codec.calendar(dt_util.now())
        if track:
            await self._send_setting((epoch, calendar), check=self.validate_clock_sync)
        else:
            await self._send(epoch, track=False)
            await self._send(calendar, track=False)

    def validate_clock_sync(self) -> None:
        if self._version is None or not self.supports_clock_sync:
            raise invalid("best_mattress_control_unavailable")

    async def sync_clock(self) -> None:
        self.validate_clock_sync()
        await self._sync_clock(track=True)

    @property
    def alarm_capability_requires_live(self) -> bool:
        return bool(self.model.alarms or self.model.version_one_alarms)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self._version is None or not self._clock_available or not self._alarm_actions:
            return None
        repeat = self.repeat_alarms
        return AlarmCapability(
            wake_actions=tuple(self._alarm_actions),
            requires_wake_action=True,
            weekdays=repeat,
            slots=7 if repeat else 1,
            requires_slot=repeat,
            allows_slot_overwrite=repeat,
            writes_disabled_schedule=repeat,
            live_check=repeat,
        )

    @property
    def _alarms(self) -> tuple[profile.Item, ...]:
        return self.model.version_one_alarms if self._version == 1 else self.model.alarms

    @property
    def _alarm_actions(self) -> dict[str, int]:
        return {
            action: item.key
            for item in self._alarms
            if (action := profile.ALARM_ITEMS.get(item.name)) is not None
        }

    @property
    def repeat_alarms(self) -> bool:
        return "repeat_alarm" in self.model.capabilities and bool(self._alarm_actions)

    def _require_alarm(self) -> None:
        if self.alarm_capability is None:
            raise invalid("best_mattress_control_unavailable")

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self._require_alarm()
        if (
            self.repeat_alarms
            and (alarm.enabled or alarm.time_provided)
            and not alarm.confirm_slot_overwrite
        ):
            raise invalid("best_mattress_alarm_confirm_slot")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        await self.check_alarm(alarm)
        if self.repeat_alarms:
            action = (
                self._alarm_actions[alarm.wake_action]
                if alarm.enabled or alarm.time_provided
                else 0
            )
            await self._accessories.set_repeat_alarm(alarm, action)
            return
        action = self._alarm_actions[alarm.wake_action] if alarm.enabled else 0
        minutes = alarm.minutes_until(dt_util.now()) if alarm.enabled else 0
        await self._send_setting(codec.countdown(minutes, action), check=self._require_alarm)


async def _move_axis(axis: profile.Axis, down: bool, controller: BedController) -> None:
    assert isinstance(controller, BestMattressController)
    await controller.move_axis(axis, down)


async def _timed_axis(
    axis: profile.Axis, controller: BedController, up: bool, duration_ms: int
) -> None:
    assert isinstance(controller, BestMattressController)
    await controller.move_axis(axis, not up, duration_ms=duration_ms)


def _axis_available(axis: profile.Axis, controller: BedController) -> bool:
    return isinstance(controller, BestMattressController) and axis in controller._axes


async def _select_side(controller: BedController, side: str) -> None:
    assert isinstance(controller, BestMattressController)
    controller._select_side(side)


async def _press_item(
    item: profile.Item,
    menu: str,
    controller: BedController,
    *,
    save: bool = False,
) -> None:
    assert isinstance(controller, BestMattressController)
    await controller._send_item(item, menu, save=save)


async def _accessory(item: profile.Item, controller: BedController) -> None:
    assert isinstance(controller, BestMattressController)
    await controller.accessory(item)


async def _program_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


async def _press_discovered_accessory(key: str, controller: BedController) -> None:
    assert isinstance(controller, BestMattressController)
    for spec in controller._accessories.button_specs():
        if spec.key == key:
            await spec.press_fn(controller)
            return
    raise invalid("best_mattress_control_unavailable")


def _blanket_mask_ready(controller: BedController) -> bool:
    return (
        isinstance(controller, BestMattressController)
        and controller._accessories.blanket_mask is not None
    )


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant is None or ctx.variant not in profile.MODELS:
        raise BedModelMismatchError
    return BestMattressController(ctx.coordinator, ctx.variant)
