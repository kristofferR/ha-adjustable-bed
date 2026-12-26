"""Sealy Smart Life China ordinary BLE session and remote controls."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak.backends.device import BLEDevice

from ..card import CARD_MASSAGE_TIMER
from ..codec import sealy_smart_life as wire
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import CONF_BLE_DEVICE_NAME
from ..diagnostic_payloads import format_payload
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import sealy_smart_life as app
from ..profiles.sleep_assist_pro import EE00
from ..state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from .base import LIGHT_REPORT_WAIT_SECONDS, BedController, require_controller
from .catalog_buttons import Kind, catalog_button, massage_button, save_button, unique_buttons
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from .running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext

_WRITE_TIMEOUT_S: Final = 5.0


@dataclass(slots=True)
class _Link:
    client: BleakClient
    peer: BLEDevice
    writer: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool
    ready: bool = False
    next_write: float = 0.0
    first_poll: float = 0.0
    feedback: wire.Feedback | None = None
    report_received: asyncio.Event = field(default_factory=asyncio.Event)


def select_link(
    client: BleakClient,
    address: str,
    receiver: str | None,
) -> _Link:
    """Require the exact name and roles on the selected live BLE address."""
    # Home Assistant may choose a different scanner when connect() opens the link.
    peer = getattr(client, "_connected_device", None)
    if (
        receiver is None
        or not client.is_connected
        or client.address.casefold() != address.casefold()
        or not isinstance(peer, BLEDevice)
        or peer.address.casefold() != address.casefold()
        or peer.name != receiver
    ):
        raise BedNotConnectedError("sealy_smart_life_receiver")
    services = [service for service in client.services if service.uuid == EE00.service_uuid]
    if len(services) != 1:
        raise BedNotConnectedError("sealy_smart_life_gatt")
    chars = services[0].characteristics
    writers = [char for char in chars if char.uuid == EE00.write_uuid]
    notifiers = [char for char in chars if char.uuid == EE00.notify_uuid]
    if (
        len(writers) != 1
        or len(notifiers) != 1
        or not {"write", "write-without-response"}.intersection(writers[0].properties)
        or "notify" not in notifiers[0].properties
    ):
        raise BedNotConnectedError("sealy_smart_life_gatt")
    # The Android app leaves the characteristic's default write type in place.
    return _Link(
        client,
        peer,
        writers[0],
        notifiers[0],
        "write-without-response" not in writers[0].properties,
    )


class SealySmartLifeController(RunningPosition):
    """Keep notification admission and remote releases on their original link."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        receiver: str,
    ) -> None:
        super().__init__(coordinator)
        self._receiver = receiver
        self._link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return EE00.write_uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_INTERVAL_S

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def held(spec: MotorControlSpec) -> MotorControlSpec:
            async def timed(controller: BedController, up: bool, duration_ms: int) -> None:
                await controller.hold_control(f"{spec.key}_{'up' if up else 'down'}", duration_ms)

            return replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up",
                    f"{spec.key}_down",
                    stop_scope="side",
                    press_hold_ms=None,
                ),
                scheduler_resource="motor:*",
                timed_move_fn=timed,
            )

        return tuple(held(spec) for spec in super().motor_control_specs[:2])

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENT)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOVEMENT or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("sealy_smart_life_hold")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._gesture(
            app.MOVEMENT[control], held=True, duration_ms=self.leased_hold_ms(duration_ms)
        )

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and getattr(link.client, "_connected_device", None) is link.peer
        )

    def _require_current(self, link: _Link) -> None:
        if not self._is_current(link):
            raise BedNotConnectedError()

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or not link.ready:
            raise BedNotConnectedError()
        self._require_current(link)
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link is not None and self._link.ready and self._is_current(self._link):
            return
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        link = self._link = select_link(client, self._coordinator.address, self._receiver)
        try:
            await client.start_notify(link.notify, partial(self._notification, link))
            self._require_current(link)
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise
        link.first_poll = asyncio.get_running_loop().time() + app.FIRST_POLL_S
        link.ready = True

    def _notification(
        self,
        link: _Link,
        sender: BleakGATTCharacteristic,
        data: bytearray,
    ) -> None:
        if link.ready and self._is_current(link) and sender.handle == link.notify.handle:
            packet = bytes(data)
            self.forward_raw_notification(sender.uuid, packet, log_payload=False)
            if (feedback := wire.feedback(packet)) is not None:
                link.feedback = feedback
                link.report_received.set()
                self.forward_controller_state_updates(
                    UNDER_BED_LIGHTS_ON(feedback.light),
                    MASSAGE_TIMER_MINUTES(
                        feedback.timer_minutes if feedback.timer_minutes >= 0 else None
                    ),
                )

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            link.report_received.set()
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None), MASSAGE_TIMER_MINUTES(None)
        )

    async def stop_notify(self) -> None:
        link = self._link
        owned = link is not None and self._is_current(link)
        self.on_disconnect()
        if owned and link is not None:
            await link.client.stop_notify(link.notify)

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        link = self._link
        feedback = link.feedback if link is not None and self._is_current(link) else None
        if feedback is None:
            return {}
        return {
            "head_massage_level": feedback.head_level,
            "leg_massage_level": feedback.foot_level,
            "massage_mode": feedback.mode,
        }

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        return format_payload(command.replace(self._receiver.encode(), b"REDACTED"))

    @staticmethod
    def _require_capacity(link: _Link, size: int) -> None:
        # The limit is the short ATT payload capacity. Long writes and splitting
        # a JSON record are both outside this app's transport.
        if size > link.writer.max_write_without_response_size:
            raise BedNotConnectedError("sealy_smart_life_mtu")

    @staticmethod
    async def _wait_for_spacing(link: _Link) -> None:
        if (delay := link.next_write - asyncio.get_running_loop().time()) > 0:
            await asyncio.sleep(delay)

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track_command_write: bool,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        loop = asyncio.get_running_loop()
        await self._wait_for_spacing(link)
        self._require_current(link)

        def before_write() -> None:
            self._require_current(link)
            self._require_capacity(link, len(frame))
            link.next_write = loop.time() + app.WRITE_SPACING_S

        await self._write_gatt_with_retry(
            EE00.write_uuid,
            frame,
            response=link.response,
            characteristic=link.writer,
            expected_client=link.client,
            cancel_event=cancel,
            track_command_write=track_command_write,
            before_write=before_write,
            on_submit=on_submit,
            on_write=on_write,
            settle_write=True,
            write_timeout=_WRITE_TIMEOUT_S,
        )

    async def async_refresh_diagnostics(self) -> None:
        await self._poll(self._ready_link())

    async def _poll(self, link: _Link, *, on_submit: Callable[[], None] | None = None) -> None:
        if (delay := link.first_poll - asyncio.get_running_loop().time()) > 0:
            await asyncio.sleep(delay)
        await self._write(
            link,
            wire.status(self._receiver),
            self._coordinator.cancel_command,
            track_command_write=False,
            on_submit=on_submit,
        )

    async def _gesture(
        self,
        command: int | str,
        *,
        held: bool = False,
        duration_ms: int = 1,
        on_press: Callable[[], None] | None = None,
    ) -> None:
        link = self._ready_link()
        cancel = self._coordinator.cancel_command
        timestamp = int(time.time())
        frame = (
            wire.key(command, self._receiver, timestamp)
            if isinstance(command, int)
            else wire.literal(command, self._receiver)
        )
        release = (
            wire.literal(wire.STOP, self._receiver)
            if held
            else wire.key(0, self._receiver, timestamp)
        )
        self._require_capacity(link, max(len(frame), len(release)))
        loop = asyncio.get_running_loop()
        first_write: float | None = None
        last_write = 0.0
        position = command in app.RECALL.values() or command in (
            app.TAPS["flat"], app.TAPS["pressure_relief"], app.TAPS["sleep"], app.TAPS["pre_relax"],
        )
        motor = command in app.MOVEMENT.values()

        def started() -> None:
            nonlocal first_write, last_write
            last_write = loop.time()
            if position:
                self._position_started()
            if first_write is None:
                first_write = last_write
                if on_press is not None:
                    on_press()

        async def cleanup() -> None:
            if first_write is not None:
                followup = release if held else wire.key(0, self._receiver, int(time.time()))
                await self._write(link, followup, asyncio.Event(), track_command_write=False)
                if held and (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True

        count = (duration_ms + app.REFRESH_MS - 1) // app.REFRESH_MS if held else 1
        async with self.releasing(cleanup):
            with self._save_hold(app.PRESET_SAVE_MS if held and command in app.RECALL.values() else None):
                for index in range(count):
                    if cancel.is_set():
                        note_frame_skipped()
                        return
                    await self._write(
                        link, frame, cancel, track_command_write=True, on_submit=started,
                        on_write=self._position_ended if motor else None,
                    )
                    if not held or first_write is None:
                        return
                    end = first_write + duration_ms / 1000
                    next_tick = (
                        end if index == count - 1 else min(end, last_write + app.REFRESH_MS / 1000)
                    )
                    try:
                        async with asyncio.timeout_at(next_tick):
                            await cancel.wait()
                    except TimeoutError:
                        if loop.time() >= end:
                            if duration_ms >= app.PRESET_SAVE_MS and command in app.RECALL.values():
                                self._position_saved(cancel)
                            return
                        continue
                    if index < count - 1:
                        note_frame_skipped()
                    return

    async def _move(self, control: str) -> None:
        duration = min(HOLD_CEILING_MS, self._coordinator.motor_pulse_count * app.REFRESH_MS)
        await self.hold_control(control, duration)

    async def move_head_up(self) -> None:
        await self._move("back_up")

    async def move_head_down(self) -> None:
        await self._move("back_down")

    async def move_feet_up(self) -> None:
        await self._move("legs_up")

    async def move_feet_down(self) -> None:
        await self._move("legs_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    async def stop_all(self) -> None:
        link = self._ready_link()
        direction = wire.key(app.MOVEMENT["back_up"], self._receiver, int(time.time()))
        stop = wire.literal(wire.STOP, self._receiver)
        await self._press_then_stop(
            lambda: self._write(link, direction, asyncio.Event(), track_command_write=True),
            lambda: self._write(link, stop, asyncio.Event(), track_command_write=False),
            repeat=True,
            interval_s=app.REFRESH_MS / 1000,
            prepare=lambda: self._wait_for_spacing(link),
        )

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    async def preset_flat(self) -> None:
        await self._gesture(app.TAPS["flat"])

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 1

    async def preset_memory(self, memory_num: int) -> None:
        if memory_num != 1:
            raise self.not_supported("memory preset")
        await self._gesture(app.RECALL["memory"], held=True)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1})

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if memory_num != 1:
            raise self.not_supported("memory preset")
        await self._save_preset("memory")

    async def _save_preset(self, preset: str) -> None:
        await self._gesture(app.RECALL[preset], held=True, duration_ms=app.PRESET_SAVE_MS)

    @property
    def supports_preset_tv(self) -> bool:
        return True

    async def preset_tv(self) -> None:
        await self._gesture(app.RECALL["tv"], held=True)

    @property
    def supports_preset_reading(self) -> bool:
        return True

    async def preset_reading(self) -> None:
        await self._gesture(app.RECALL["reading"], held=True)

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self._gesture(
            app.TAPS["light"],
            on_press=lambda: self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None)),
        )

    async def _toggle_light_to(self, on: bool) -> None:
        link = self._ready_link()
        await self._poll(link, on_submit=link.report_received.clear)
        if self._coordinator.cancel_command.is_set():
            return
        try:
            async with asyncio.timeout(LIGHT_REPORT_WAIT_SECONDS):
                await link.report_received.wait()
        except TimeoutError as err:
            self._require_current(link)
            raise invalid("light_state_unknown") from err
        self._require_current(link)
        if link.feedback is not None and link.feedback.light != on:
            await self.lights_toggle()

    @property
    def supports_massage(self) -> bool:
        return True

    async def massage_off(self) -> None:
        await self._gesture(wire.MASSAGE_OFF)

    async def massage_mode_step(self) -> None:
        await self._gesture(app.TAPS["massage_mode"])

    async def _demo(self, height: wire.DemoHeight) -> None:
        await self._write(
            self._ready_link(),
            wire.demo(height, self._receiver, int(time.time())),
            self._coordinator.cancel_command,
            track_command_write=True,
            on_submit=self._position_started,
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def require_confirmation(_controller: BedController) -> None:
            raise invalid("button_confirmation_required")

        def tap(action: str) -> MotorCommandCallable:
            return lambda ctrl: require_controller(ctrl, SealySmartLifeController)._gesture(
                app.TAPS[action]
            )

        def demo(height: wire.DemoHeight) -> ControllerButtonSpec | None:
            async def press(ctrl: BedController) -> None:
                await require_controller(ctrl, SealySmartLifeController)._demo(height)

            return catalog_button(
                f"anti_snore_demo_{height}",
                f"Anti-snore demo ({height} lift)",
                require_confirmation,
                confirmed_press_fn=press,
                kind=Kind.EXTRA,
                requires_confirmation=True,
                enforce_confirmation=True,
                combine_sides=False,
                invalidates_position=True,
                scheduler_resource="motor:*",
            )

        def save(key: str, preset: str, label: str) -> ControllerButtonSpec:
            async def press(ctrl: BedController) -> None:
                await require_controller(ctrl, SealySmartLifeController)._save_preset(preset)

            return save_button(
                key,
                label,
                require_confirmation,
                confirmed_press_fn=press,
                requires_confirmation=True,
                enforce_confirmation=True,
                invalidates_position=True,
                scheduler_resource="motor:*",
            )

        return unique_buttons(
            (
                catalog_button(
                    "pressure_relief",
                    "Pressure relief position",
                    tap("pressure_relief"),
                    invalidates_position=True,
                ),
                catalog_button("sleep", "Sleep position", tap("sleep"), invalidates_position=True),
                catalog_button(
                    "pre_relax",
                    "Pre-sleep relaxation position",
                    tap("pre_relax"),
                    invalidates_position=True,
                ),
                save("program_memory_1", "memory", "Save memory 1"),
                save("program_tv", "tv", "Save TV position"),
                save("program_reading", "reading", "Save reading position"),
                massage_button("leg_massage", "Cycle leg massage intensity", tap("leg_massage")),
                massage_button("massage_timer", "Cycle massage timer", tap("massage_timer")),
                *(demo(height) for height in wire.DEMO_ENDINGS),
            )
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            massage_timer_sensor_spec(
                "sealy_smart_life_massage_timer",
                "sealy_smart_life_massage_timer",
                MASSAGE_TIMER_MINUTES,
                card=CARD_MASSAGE_TIMER,
            ),
        )


async def build_controller(ctx: BuildContext) -> SealySmartLifeController:
    receiver = app.receiver_id(ctx.data.get(CONF_BLE_DEVICE_NAME))
    if receiver is None:
        raise BedNotConnectedError("sealy_smart_life_receiver")
    return SealySmartLifeController(ctx.coordinator, receiver)
