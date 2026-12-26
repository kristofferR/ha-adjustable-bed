"""ErgoGuest local Nordic UART remote subset."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakDBusError, BleakError
from homeassistant.components.sensor import SensorStateClass
from homeassistant.util import dt as dt_util

from ...ble_auth import is_ble_authentication_error
from ...card import CARD_MASSAGE_TIMER
from ...codec import sleep_assistant as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...detection import is_mac_like_name
from ...errors import BedGattAccessDeniedError, BedNotConnectedError, invalid
from ...execution import STREAM_HOLD, ExecutionCapabilities
from ...profiles import ergoguest as app
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, StateKey
from ..base import LIGHT_REPORT_WAIT_SECONDS, BedController
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, massage_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from ..running_position import RunningPosition
from .clock_reply import queue_clock_reply

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_IO_TIMEOUT: Final = 1.0
ANTI_SNORE_SENSITIVITY: Final = StateKey[str | None]("ergoguest_anti_snore_sensitivity")


@dataclass(frozen=True, slots=True)
class SleeperKeys:
    heart: StateKey[int | None]
    breathing: StateKey[int | None]
    presence: StateKey[bool | None]
    movement: StateKey[int | None]


SLEEPER_KEYS: Final = {
    side: SleeperKeys(
        StateKey[int | None](f"ergoguest_heart_rate{suffix}"),
        StateKey[int | None](f"ergoguest_breathing_rate{suffix}"),
        StateKey[bool | None](f"ergoguest_presence{suffix}"),
        StateKey[int | None](f"ergoguest_movement{suffix}"),
    )
    for side, suffix in ((None, ""), ("left", "_left"), ("right", "_right"))
}


class _ExpiredRefresh(Exception):
    """The motor refresh slot ended before transmission."""


@dataclass(frozen=True)
class _Link:
    client: BleakClient
    address: str
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic | None
    response: bool


def select_link(client: BleakClient, address: str, *, sleep: bool = False) -> _Link:
    """Resolve the selected receiver's write and status roles; the sleep page needs status."""
    address = address.upper()
    if not client.is_connected or client.address.upper() != address:
        raise BedNotConnectedError("ergoguest_gatt")
    service = client.services.get_service(codec.SERVICE)
    write = service.get_characteristic(codec.WRITE) if service else None
    notify = service.get_characteristic(codec.NOTIFY) if service else None
    if write is None or not {"write", "write-without-response"}.intersection(write.properties):
        raise BedNotConnectedError("ergoguest_gatt")
    if notify is not None and "notify" not in notify.properties:
        notify = None
    if sleep and notify is None:
        raise BedNotConnectedError("ergoguest_sleep_gatt")
    # FastBle uses Android's property-derived default write type.
    return _Link(client, address, write, notify, "write-without-response" not in write.properties)


def _action(action: str) -> MotorCommandCallable:
    async def run(controller: BedController) -> None:
        await cast(ErgoGuestController, controller).run_action(action)

    return run


class ErgoGuestController(RunningPosition):
    """Fixed remote controls bound to one authorized receiver."""

    _link: _Link | None = None
    _subscription: tuple[int, object] | None = None
    _pending_subscription: tuple[int, object] | None = None

    position_frames = frozenset(app.frame(action) for action in ("flat", "zero_g", "tv", "anti_snore"))
    motor_frames = frozenset(app.frame(action) for action in app.MOTORS)

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._notify_lock = asyncio.Lock()
        self._clock_reply: asyncio.Task[None] | None = None
        self._layout = app.sensor_layout(coordinator.entry.data.get(CONF_PRODUCT_TYPE))
        self._sleepers = {side: codec.ErgoSportiveSensor() for side, _ in self._layout.channels}

    def _receive_sleep_sample(self, frame: bytes) -> None:
        """The app's live page: each configured sleeper's rates, presence and movement."""
        for side, tag in self._layout.channels:
            if tag is not None and (len(frame) < 16 or frame[15] != tag):
                continue
            sample = self._sleepers[side]
            single = len(self._layout.channels) == 1
            if sample.feed(frame, new_dsp=self._layout.new_dsp, single=single):
                keys = SLEEPER_KEYS[side]
                self.forward_controller_state_updates(
                    keys.heart(sample.heart),
                    keys.breathing(sample.respiration),
                    keys.presence(sample.presence),
                    keys.movement(sample.twitch),
                )

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.controller is self
            and self._coordinator.address.upper() == link.address == link.client.address.upper()
        )

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._link = select_link(client, self._coordinator.address)

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def requires_persistent_connection(self) -> bool:
        # The app's sleep page holds the link while it shows live readings,
        # which arrive only once the status channel is subscribed.
        return super().requires_persistent_connection or (
            bool(self._layout.channels) and self._subscription is not None
        )

    @property
    def requests_connection_recovery(self) -> bool:
        # Without recovery a dropped link ends the live readings until the next command.
        return bool(self._layout.channels)

    @property
    def startup_verifies_control_access(self) -> bool:
        # A discovered GATT route or a subscription does not prove command acceptance.
        return False

    async def async_on_connect(self, session: ControllerSession) -> None:
        try:
            await session.async_start_notify()
        except (BleakError, OSError, RuntimeError) as error:
            if is_ble_authentication_error(error) or (
                isinstance(error, BleakDBusError)
                and (
                    error.dbus_error == "org.bluez.Error.NotAuthorized"
                    or (
                        error.dbus_error == "org.bluez.Error.NotPermitted"
                        and "not paired" in (error.dbus_error_details or "").lower()
                    )
                )
            ):
                raise BedGattAccessDeniedError from error
            _LOGGER.debug("ErgoGuest feedback channel unavailable", exc_info=True)
            # The app sends its identity only after a successful subscription.
            return
        # The app's bed ID is the receiver's Bluetooth name. An address-like name is
        # none, so the raw name saved at setup applies.
        name = self._coordinator.observed_ble_device_name
        if is_mac_like_name(name):
            name = self._coordinator.entry.data.get(CONF_BLE_DEVICE_NAME)
        frame = app.identity(name)
        link, generation, token = self._session()
        if frame is None or token is None:
            return
        # Connection setup, not a command: a STOP does not withhold it.
        await asyncio.sleep(app.IDENTITY_DELAY_MS / 1000)
        try:
            await self._send(link, generation, frame, asyncio.Event(), token=token, cleanup=True)
        except (BleakError, OSError):
            # The app only logs a failed identity write and keeps the connection.
            _LOGGER.debug("ErgoGuest identity write failed", exc_info=True)

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        # The identity frame carries the bed ID's digits.
        if command.startswith(b"7D0E00"):
            return {"hex": "**REDACTED**", "length": len(command)}
        return super()._format_command_trace_payload(command)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link, generation, _ = self._session()
        notify = link.notify
        if notify is None:
            raise BedNotConnectedError
        if any(
            item is not None and item[0] == generation
            for item in (self._subscription, self._pending_subscription)
        ):
            return
        token = (generation, object())
        self._pending_subscription = token
        staged: list[bytes] = []

        def current() -> bool:
            return self._current(link) and generation == self._coordinator.connection_generation

        def publish(packet: bytes) -> None:
            # Live sleep samples are health data: log their length only.
            self.forward_raw_notification(
                notify.uuid, packet, log_payload=not codec.private_notification(packet)
            )
            self._receive_sleep_sample(packet)
            timer, light = codec.ergoguest_remote_fields(packet)
            if timer is not None:
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(timer))
            if light is not None:
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(light))
            if (sensitivity := codec.ergoguest_anti_snore_sensitivity(packet)) is not None:
                self.forward_controller_state_updates(ANTI_SNORE_SENSITIVITY(sensitivity))
            if (
                packet[:1] in (b"\x88", b"\x8e")
                and (self._clock_reply is None or self._clock_reply.done())
            ):
                def subscribed() -> bool:
                    return current() and self._subscription is token

                async def reply(controller: BedController) -> None:
                    if controller is self and subscribed():
                        await self._send(
                            link, generation, codec.local_clock(dt_util.now()),
                            self._coordinator.cancel_command, token=token, cleanup=True,
                        )

                self._clock_reply = queue_clock_reply(
                    self._coordinator, subscribed, reply, delay=0.1 if packet[0] == 0x8E else 0,
                )

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if not current() or sender.handle != notify.handle:
                return
            if self._subscription is token:
                publish(bytes(data))
            elif self._pending_subscription is token:
                staged.append(bytes(data))

        async def subscribe() -> None:
            async with self._notify_lock:
                if not current() or self._pending_subscription is not token:
                    raise BedNotConnectedError
                async with asyncio.timeout(_IO_TIMEOUT):
                    await link.client.start_notify(notify, receive)

        try:
            await settled(subscribe(), eager_start=True)
            if not current() or self._pending_subscription is not token:
                raise BedNotConnectedError
            self._subscription = token
            for packet in staged:
                publish(packet)
        finally:
            if self._pending_subscription is token:
                self._pending_subscription = None
            staged.clear()

    def _clear_feedback(self) -> None:
        self._subscription = self._pending_subscription = None
        self._clock_reply = None
        self._sleepers = {side: codec.ErgoSportiveSensor() for side in self._sleepers}
        self.forward_controller_state_updates(
            MASSAGE_TIMER_MINUTES(None),
            UNDER_BED_LIGHTS_ON(None),
            ANTI_SNORE_SENSITIVITY(None),
            *(
                key(None)
                for side in self._sleepers
                for key in (
                    SLEEPER_KEYS[side].heart,
                    SLEEPER_KEYS[side].breathing,
                    SLEEPER_KEYS[side].presence,
                    SLEEPER_KEYS[side].movement,
                )
            ),
        )

    async def stop_notify(self) -> None:
        link = self._link
        generation = self._coordinator.connection_generation
        subscribed = self._subscription is not None or self._pending_subscription is not None
        self._clear_feedback()
        if link is not None and link.notify is not None and subscribed and self._current(link):
            notify = link.notify

            async def unsubscribe() -> None:
                async with self._notify_lock:
                    if (
                        not self._current(link)
                        or generation != self._coordinator.connection_generation
                    ):
                        return
                    async with asyncio.timeout(_IO_TIMEOUT):
                        await link.client.stop_notify(notify)

            await settled(unsubscribe(), eager_start=True)

    def on_disconnect(self) -> None:
        self._link = None
        self._clear_feedback()

    async def _send(
        self,
        link: _Link,
        generation: int,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        token: object | None,
        cleanup: bool = False,
        on_dispatch: Callable[[], None] | None = None,
        deadline: float | None = None,
    ) -> None:
        def admit() -> None:
            if not self._current(link) or generation != self._coordinator.connection_generation:
                raise BedNotConnectedError
            if token is not None and self._subscription is not token:
                raise BedNotConnectedError
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                note_frame_skipped()
                raise _ExpiredRefresh

        await self._write_gatt_with_retry(
            link.write.uuid,
            frame,
            cancel_event=cancel,
            characteristic=link.write,
            expected_client=link.client,
            response=link.response,
            before_write=admit,
            on_submit=on_dispatch,
            track_command_write=not cleanup,
            settle_write=True,
            write_timeout=_IO_TIMEOUT,
        )

    def _session(self, *, gated: bool = False) -> tuple[_Link, int, object | None]:
        link, token = self._link, self._subscription
        generation = self._coordinator.connection_generation
        if token is not None and token[0] != generation:
            token = None
        if link is None or not self._current(link) or (gated and token is None):
            raise BedNotConnectedError
        return link, generation, token

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link, generation, token = self._session(gated=True)
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        for index in range(repeat_count):
            if index:
                await cancellable(asyncio.sleep(repeat_delay_ms / 1000), cancel)
            await self._send(link, generation, command, cancel, token=token)

    async def _release(
        self,
        link: _Link,
        generation: int,
        token: object | None,
        delays: tuple[int, ...],
        *,
        cleanup: bool = True,
        cancellable_inquiry: bool = False,
        anchor: float | None = None,
        continue_on_error: bool = False,
    ) -> None:
        loop = asyncio.get_running_loop()
        start = loop.time() if anchor is None else anchor
        first_error: Exception | None = None
        cancel = self._coordinator.cancel_command if cancellable_inquiry else asyncio.Event()
        for delay in delays:
            await cancellable(asyncio.sleep(max(0, start + delay / 1000 - loop.time())), cancel)
            if (
                not self._current(link)
                or generation != self._coordinator.connection_generation
                or token is not None
                and self._subscription is not token
            ):
                if not cleanup:
                    note_frame_skipped()
                break
            try:
                await self._send(
                    link, generation, app.frame("release"), cancel, token=token, cleanup=cleanup
                )
            except Exception as err:
                if not continue_on_error:
                    if isinstance(err, BedNotConnectedError) and (
                        not self._current(link)
                        or generation != self._coordinator.connection_generation
                    ):
                        break
                    raise
                if first_error is None:
                    first_error = err
            else:
                if cleanup and (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True
        if first_error is not None:
            raise first_error

    async def run_action(self, action: str, *, duration_ms: int | None = None) -> None:
        motion = action in app.MOTORS
        try:
            link, generation, token = self._session(gated=not motion)
        except BedNotConnectedError:
            note_frame_skipped()
            raise
        if action == "inquiry":
            await self._release(
                link, generation, token, app.INQUIRY_MS, cleanup=False, cancellable_inquiry=True
            )
            return
        if action == "anti_snore_query":
            await self._send(
                link, generation, codec.ANTI_SNORE_QUERY, self._coordinator.cancel_command,
                token=token,
            )
            return

        loop = asyncio.get_running_loop()
        dispatched_at: float | None = None

        def dispatched() -> None:
            nonlocal dispatched_at
            if dispatched_at is None:
                dispatched_at = loop.time()
                if action == "light":
                    self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))
                elif action == "massage_timer":
                    self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(None))

        cancel = self._coordinator.cancel_command
        if not motion:

            async def release_touch() -> None:
                if dispatched_at is not None:
                    await self._release(
                        link,
                        generation,
                        token,
                        app.INQUIRY_MS if action == "flat" else (app.TOUCH_RELEASE_MS,),
                        anchor=dispatched_at if action == "flat" else None,
                        continue_on_error=action == "flat",
                    )

            async with self.releasing(release_touch):
                await self._send(
                    link, generation, app.frame(action), cancel, token=token, on_dispatch=dispatched
                )
            return

        refreshes = self.leased_hold_refreshes(app.REFRESH_MS)
        hold_ms = (
            refreshes * app.REFRESH_MS
            if refreshes is not None
            else self._coordinator.motor_pulse_count * app.REFRESH_MS
            if duration_ms is None
            else duration_ms
        )

        context = current_command_context()

        async def release_motor() -> None:
            if dispatched_at is not None:
                # An interrupted hold ends now. Slow writes cannot extend a finished hold.
                ended_at = context.cancellation_started_at if context is not None else None
                anchor = min(
                    dispatched_at + hold_ms / 1000,
                    loop.time() if ended_at is None else ended_at,
                )
                await self._release(link, generation, None, (app.MOTOR_RELEASE_MS,), anchor=anchor)

        frame = app.frame(action)
        async with self.releasing(release_motor):
            await self._send(link, generation, frame, cancel, token=None, on_dispatch=dispatched)
            if dispatched_at is None:
                return
            end = dispatched_at + hold_ms / 1000
            for offset in range(app.REFRESH_MS, hold_ms, app.REFRESH_MS):
                due = dispatched_at + offset / 1000
                # The next slot supersedes this refresh, including while waiting on GATT.
                deadline = min(end, dispatched_at + (offset + app.REFRESH_MS) / 1000)
                await cancellable(asyncio.sleep(max(0, due - loop.time())), cancel)
                try:
                    await self._send(link, generation, frame, cancel, token=None, deadline=deadline)
                except _ExpiredRefresh:
                    continue
            await cancellable(asyncio.sleep(max(0, end - loop.time())), cancel)

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    async def async_validate_linked_readiness(self) -> None:
        self._session()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return app.MOTORS

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        await self.run_action(control, duration_ms=duration_ms)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, app.REFRESH_MS

    async def stop_all(self) -> None:
        if not self._position_may_run and (context := current_command_context()) is not None:
            for previous in context.preempted_contexts:
                if previous.cleanup_stop_sent:
                    previous.cleanup_stop_sent = False
                    return
        link, generation, _ = self._session()
        await self._press_then_stop(
            lambda: self._send(
                link, generation, app.frame("head_up"), asyncio.Event(), token=None,
            ),
            lambda: self._release(link, generation, None, (app.MOTOR_RELEASE_MS,), cleanup=False),
            repeat=True,
            interval_s=app.REFRESH_MS / 1000,
        )

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    async def move_head_up(self) -> None:
        await self.run_action("head_up")

    async def move_head_down(self) -> None:
        await self.run_action("head_down")

    async def move_feet_up(self) -> None:
        await self.run_action("feet_up")

    async def move_feet_down(self) -> None:
        await self.run_action("feet_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self.write_command(codec.local_clock(dt_util.now()))

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self.run_action("light")

    async def _toggle_light_to(self, on: bool) -> None:
        """Use observed state to decide whether the relative key is needed."""
        link, generation, token = self._session(gated=True)
        state = self._coordinator.controller_state
        cancel = self._coordinator.cancel_command
        if state.get(UNDER_BED_LIGHTS_ON) is None:
            await self.run_action("inquiry")
            loop = asyncio.get_running_loop()
            deadline = loop.time() + LIGHT_REPORT_WAIT_SECONDS
            while state.get(UNDER_BED_LIGHTS_ON) is None and loop.time() < deadline:
                if self._session(gated=True) != (link, generation, token):
                    raise BedNotConnectedError
                await cancellable(asyncio.sleep(0.05), cancel)
        if self._session(gated=True) != (link, generation, token):
            raise BedNotConnectedError
        reported = state.get(UNDER_BED_LIGHTS_ON)
        if reported is None:
            raise invalid("light_state_unknown")
        if reported is not on:
            await self.lights_toggle()

    async def preset_flat(self) -> None:
        await self.run_action("flat")

    async def preset_zero_g(self) -> None:
        await self.run_action("zero_g")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("programming memory presets")

    @property
    def supports_preset_flat(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                _action(f"{wire}_up"),
                _action(f"{wire}_down"),
                lambda controller: controller.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{wire}_up",
                    f"{wire}_down",
                    stop_scope="side",
                    press_is_native=True,
                    release_delay_ms=0,
                    press_hold_ms=None,
                ),
            )
            for axis, wire in (("back", "head"), ("legs", "feet"))
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons(
            (
                catalog_button("ergoguest_tv", "TV", _action("tv"), kind=Kind.PRESET),
                catalog_button(
                    "ergoguest_anti_snore", "Anti-snore", _action("anti_snore"), kind=Kind.PRESET
                ),
                catalog_button(
                    "ergoguest_light", "Toggle under-bed light", _action("light"), kind=Kind.LIGHT
                ),
                *(
                    massage_button(f"ergoguest_{action}", name, _action(action))
                    for action, name in (
                        ("massage_all", "All-zone massage"),
                        ("massage_timer", "Cycle massage timer"),
                        ("massage_head_up", "Increase head massage"),
                        ("massage_head_down", "Decrease head massage"),
                        ("massage_foot_up", "Increase foot massage"),
                        ("massage_foot_down", "Decrease foot massage"),
                    )
                ),
                ControllerButtonSpec(
                    "ergoguest_inquiry",
                    "Refresh remote status",
                    _action("inquiry"),
                    diagnostic=True,
                    cancel_movement=False,
                    scheduler_resource="*",
                ),
                ControllerButtonSpec(
                    "ergoguest_anti_snore_query",
                    "Refresh anti-snore sensitivity",
                    _action("anti_snore_query"),
                    diagnostic=True,
                    cancel_movement=False,
                    scheduler_resource="*",
                ),
            )
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app": "ErgoGuest 2.1.1",
            "massage_timer_minutes": self._coordinator.controller_state.get(MASSAGE_TIMER_MINUTES),
            "under_bed_light": self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON),
            "anti_snore_sensitivity": self._coordinator.controller_state.get(ANTI_SNORE_SENSITIVITY),
            "sleep_sensor": self._coordinator.entry.data.get(CONF_PRODUCT_TYPE, "remote_only"),
        }

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            massage_timer_sensor_spec(
                "massage_timer", "massage_timer", MASSAGE_TIMER_MINUTES, card=CARD_MASSAGE_TIMER
            ),
            ControllerStateSensorSpec(
                str(ANTI_SNORE_SENSITIVITY),
                str(ANTI_SNORE_SENSITIVITY),
                ANTI_SNORE_SENSITIVITY,
                "mdi:sleep",
            ),
            *(
                spec
                for side in self._sleepers
                for keys in (SLEEPER_KEYS[side],)
                for spec in (
                    sleep_rate_sensor_spec("heart_rate", str(keys.heart), keys.heart, side),
                    sleep_rate_sensor_spec(
                        "breathing_rate", str(keys.breathing), keys.breathing, side
                    ),
                    ControllerStateSensorSpec(
                        str(keys.movement),
                        "ergosportive_twitch" + (f"_{side}" if side else ""),
                        keys.movement,
                        "mdi:motion-sensor",
                        state_class=SensorStateClass.MEASUREMENT,
                        entity_registry_enabled_default=True,
                        entity_category=None,
                    ),
                )
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            sleep_flag_binary_sensor_spec(
                "bed_presence", str(SLEEPER_KEYS[side].presence), SLEEPER_KEYS[side].presence, side
            )
            for side in self._sleepers
        )
