"""Direct BLE control for Best Mattress Power Base 2.0.1 receivers."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import richmat as codec
from ...command_scheduler import command_frames_counted, current_command_context, note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedModelMismatchError, BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import best_mattress as profile
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_VERSION_REPLY_TIMEOUT_SECONDS = 1.0
ALARM_STATUS = StateKey[str | None]("best_mattress_alarm_status")
_PRESET_NAMES = {
    "zero_g": "Zero gravity",
    "anti_snore": "Anti-snore",
    "tv": "TV",
    "lounge": "Lounge",
}
_SIDES = {"left": 0, "right": 1, "both": 2}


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

    @property
    def execution(self) -> ExecutionCapabilities:
        return profile.EXECUTION

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"product": self.code, "protocol_version": self._version}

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

    def timed_movement_requires_live(self, motor: str) -> bool:
        return motor in self.model.extra_axes

    def command_capabilities_require_live(self, action: str) -> bool:
        if action == "memory":
            return self.memory_slot_count > 0
        return action in ("clock", "alarm") and bool(self.model.alarm_actions)

    @property
    def command_capability_session(self) -> Transport | None:
        client = self.client
        return self._transport if client is not None and client.is_connected else None

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self._require_motor(motor)

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """Report motion through covers without offering a position target."""
        return ()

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

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self.client is client and self._notify_characteristic is transport.notifier:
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
        self._notify_characteristic = None
        self._version = None
        self._version_ready.clear()
        self._clock_available = False
        self._last_write = None
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        self._buffer.expire()

    def _notification(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        packet = bytes(data)
        self.forward_raw_notification(sender.uuid, packet, log_payload=False)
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
            elif len(frame) >= 4 and frame[1] == 0x90:
                self._common_reply(frame[2], frame[3])
        if self._buffer.pending:
            self._expiry = asyncio.get_running_loop().call_later(0.5, self._buffer.expire)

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
        selected_side = _SIDES[self.command_side or "left"] if side is None else side
        return codec.function(key, selected_side, action=action, single=single)

    async def _send(
        self,
        frame: bytes,
        *,
        client: BleakClient | None = None,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        count: int = 1,
        before_write: Callable[[], None] | None = None,
        submitted: Callable[[], None] | None = None,
    ) -> bool:
        client = client or self.client
        if client is None or self._transport is None or (writer := self._transport.writer) is None:
            raise BedNotConnectedError
        loop = asyncio.get_running_loop()
        if self._last_write is not None:
            remaining = self._last_write + profile.WRITE_MS / 1000 - loop.time()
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
            repeat_delay_ms=profile.WRITE_MS,
            cancel_event=cancel,
            response=self._transport.response,
            characteristic=writer,
            expected_client=client,
            before_write=before_write,
            on_submit=on_submit,
            on_write=on_write,
            track_command_write=track,
            wall_clock_pacing=True,
            settle_write=True,
        )
        return written

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = profile.WRITE_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(command, cancel=cancel_event, count=repeat_count)

    async def _send_setting(
        self, frames: tuple[bytes, bytes], *, check: Callable[[], None],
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
        # Preserve the app's pre-probe sync if the receiver already reported
        # its normal menu. An unknown version cannot admit the clock write.
        clock_synced = self._normal_menu and self.supports_clock_sync
        if clock_synced:
            await self._sync_clock(track=False)
        for action, key in profile.PROBES:
            await self._probe(key, action)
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
        elif self._normal_menu and self.supports_clock_sync and not clock_synced:
            await self._sync_clock(track=False)

    @property
    def _normal_menu(self) -> bool:
        return self._version is not None and self._version != 1

    @property
    def _axes(self) -> tuple[profile.Axis, ...]:
        return ("back", "legs", *self.model.extra_axes)

    def _keys(self, axis: profile.Axis) -> tuple[int, int]:
        if axis == "lumbar" and self.model.distinct_lumbar:
            return 0x41, 0x42
        return profile.MOTOR_KEYS[axis]

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key=axis,
                translation_key=axis,
                position_key=axis if axis != "head_feet" else None,
                open_fn=partial(_move_axis, axis, False),
                close_fn=partial(_move_axis, axis, True),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                key_codes=self._keys(axis),
            )
            for axis in self._axes
        )

    def _require_motor(self, axis: str) -> None:
        if axis not in self._axes or (not self._normal_menu and axis in self.model.extra_axes):
            raise invalid("best_mattress_control_unavailable")

    async def move_axis(self, axis: profile.Axis, down: bool) -> None:
        self._require_motor(axis)
        key = self._keys(axis)[int(down)]
        client = self.client
        movement, stop = self._frame(key), self._frame(codec.STOP)
        cancel = self._coordinator.cancel_command
        leased = self.leased_hold_refreshes(profile.WRITE_MS)
        count = leased or self._coordinator.motor_pulse_count
        started = False

        def submitted() -> None:
            nonlocal started
            started = True

        if leased is not None:
            with suppress(TimeoutError):
                await asyncio.wait_for(cancel.wait(), profile.WRITE_MS / 1000)
        if cancel.is_set():
            note_frame_skipped()
            return

        async def release() -> None:
            if not started:
                return
            await self._send(stop, client=client, cancel=asyncio.Event())
            if (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            await self._send(
                movement,
                client=client,
                cancel=cancel,
                count=count,
                before_write=partial(self._require_motor, axis),
                submitted=submitted,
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
        await self._send(self._frame(codec.STOP), cancel=asyncio.Event())

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    def _require_normal_menu(self) -> None:
        if not self._normal_menu:
            raise invalid("best_mattress_control_unavailable")

    async def _key(self, key: int) -> None:
        self._require_normal_menu()
        await self._send(self._frame(key), before_write=self._require_normal_menu)

    async def preset_flat(self) -> None:
        await self._key(0x31)

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.model.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.model.presets

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.model.presets

    @property
    def supports_preset_lounge(self) -> bool:
        return "lounge" in self.model.presets

    async def _preset(self, name: str, *, save: bool = False) -> None:
        if name not in self.model.presets:
            raise invalid("best_mattress_control_unavailable")
        await self._key(profile.PRESETS[name][int(save)])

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
        return sum(name.startswith("memory_") for name in self.model.presets)

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0 and (
            self.command_capability_session is None or self._normal_menu
        )

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def preset_memory(self, memory_num: int) -> None:
        await self._preset(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        await self._preset(f"memory_{memory_num}", save=True)

    @property
    def supports_lights(self) -> bool:
        return self.model.light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.model.light

    async def lights_toggle(self) -> None:
        if not self.model.light:
            raise invalid("best_mattress_control_unavailable")
        await self._key(0x3C)

    @property
    def supports_massage(self) -> bool:
        return self.model.massage

    @property
    def supports_massage_timer(self) -> bool:
        return self.model.massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.model.massage

    @property
    def massage_timer_options(self) -> list[int]:
        if not self.model.massage:
            return []
        return [minute for minute, code in profile.TIMERS.items() if code != self.model.massage_off]

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return (
            self.model.massage_off is not None
            and self.model.massage_off not in profile.TIMERS.values()
        )

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.massage_timer_options and not (
            minutes == 0 and self.massage_timer_can_turn_off
        ):
            raise invalid("best_mattress_control_unavailable")
        key = self.model.massage_off if minutes == 0 else profile.TIMERS.get(minutes)
        assert key is not None
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._key(key)

    async def accessory(self, key: int) -> None:
        if self.model.massage and key == self.model.massage_off:
            minutes = 0 if self.massage_timer_can_turn_off else None
            with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
                await self._key(key)
        else:
            await self._key(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec] = []
        for name, label in _PRESET_NAMES.items():
            if name in self.model.presets:
                button = catalog_button(
                    f"best_mattress_save_{name}",
                    f"Save {label}",
                    partial(_save_preset, name),
                    kind=Kind.SAVE,
                    enforce_confirmation=True,
                )
                if button is not None:
                    buttons.append(button)
        actions: list[tuple[int, str, Kind]] = []
        if self.model.massage:
            actions.extend(
                (
                    (0x4C, "Increase head massage", Kind.MASSAGE),
                    (0x4E, "Increase foot massage", Kind.MASSAGE),
                    (0x48, "Cycle massage mode", Kind.MASSAGE),
                )
            )
        if self.model.massage_off is not None:
            actions.append((self.model.massage_off, "Stop massage", Kind.MASSAGE))
        if self.model.speaker:
            actions.append((0xD8, "Bluetooth music on/off", Kind.AUDIO))
        for key, label, kind in actions:
            slug = label.lower().replace("/", "_").replace(" ", "_")
            button = catalog_button(
                f"best_mattress_{slug}", label, partial(_accessory, key), kind=kind
            )
            if button is not None:
                buttons.append(button)
        return tuple(buttons)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.model.alarm_actions:
            return ()
        return (
            ControllerStateSensorSpec(
                key=ALARM_STATUS,
                translation_key="richmat_mh_alarm",
                state_key=ALARM_STATUS,
                icon="mdi:alarm",
            ),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return bool(self.model.alarm_actions) and self._version != 1

    async def _sync_clock(self, *, track: bool) -> None:
        epoch, _ = codec.time_sync(dt_util.now(), dt_util.now())
        calendar = codec.calendar(dt_util.now())
        if track:
            await self._send_setting((epoch, calendar), check=self.validate_clock_sync)
        else:
            await self._send(epoch, track=False)
            await self._send(calendar, track=False)

    def validate_clock_sync(self) -> None:
        if not self._normal_menu or not self.supports_clock_sync:
            raise invalid("best_mattress_control_unavailable")

    async def sync_clock(self) -> None:
        self.validate_clock_sync()
        await self._sync_clock(track=True)

    @property
    def alarm_capability_requires_live(self) -> bool:
        return bool(self.model.alarm_actions)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._normal_menu or not self.supports_clock_sync or not self._clock_available:
            return None
        return AlarmCapability(wake_actions=self.model.alarm_actions, requires_wake_action=True)

    def _require_alarm(self) -> None:
        if self.alarm_capability is None:
            raise invalid("best_mattress_control_unavailable")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self._require_alarm()
        minutes = alarm.minutes_until(dt_util.now()) if alarm.enabled else 0
        action = profile.PRESETS[alarm.wake_action][0] if alarm.enabled else 0
        await self._send_setting(codec.countdown(minutes, action), check=self._require_alarm)


async def _move_axis(axis: profile.Axis, down: bool, controller: BedController) -> None:
    assert isinstance(controller, BestMattressController)
    await controller.move_axis(axis, down)


async def _save_preset(name: str, controller: BedController) -> None:
    assert isinstance(controller, BestMattressController)
    await controller._preset(name, save=True)


async def _accessory(key: int, controller: BedController) -> None:
    assert isinstance(controller, BestMattressController)
    await controller.accessory(key)


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant is None or ctx.variant not in profile.MODELS:
        raise BedModelMismatchError
    return BestMattressController(ctx.coordinator, ctx.variant)
