"""Ergomotion Sync 1.1 movement and status on a session-bound UART link."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final
from weakref import WeakSet

from bleak.exc import BleakError

from ..bluetooth_transport import async_connected_ble_device
from ..card import CARD_MASSAGE_TIMER
from ..codec import axis, keeson
from ..codec import ergomotion_sync as wire
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import CONF_BLE_DEVICE_NAME
from ..controller_state import StateUpdate
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS
from ..profiles import ergomotion_sync as app
from ..state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, StateKey
from .base import BedController, ProfileExecution, require_controller
from .builder import BuildContext
from .cancellation import cancellable
from .catalog_buttons import massage_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from .gatt_write import GattWriteDeadlineExpired

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_UNAVAILABLE = "ergomotion_sync_control_unavailable"

SNORE_ON: Final = StateKey[bool | None]("ergomotion_sync_automatic_anti_snore")
SNORE_LEVEL: Final = StateKey[str | None]("ergomotion_sync_anti_snore_sensitivity")
FIRMWARE: Final = tuple(
    StateKey[str | None](f"ergomotion_sync_{component}_firmware")
    for component in ("base", "snore", "voice")
)

# The app attempts the flag once per remote screen, including across reconnects.
# HA remints the controller per link, so the loaded entry's coordinator owns it.
_FLAG_ATTEMPTED: WeakSet[AdjustableBedCoordinator] = WeakSet()

_MOTOR_LABELS: Final = {
    "head": "head_tilt",
    "head_extension": "ergo_wellness_head_extension",
    "side_a_head": "ergomotion_sync_side_a_head",
    "side_b_head": "ergomotion_sync_side_b_head",
}


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    receiver: BleakGATTCharacteristic | None


def resolve_receiver_name(
    hass: HomeAssistant, client: BleakClient, address: str, device_name: str | None,
) -> str | None:
    """Identify the live GATT peer and use its name to select the transport."""
    peer = async_connected_ble_device(hass, client)
    if client.address.casefold() != address.casefold() or (
        peer is not None and peer.address.casefold() != address.casefold()
    ):
        raise BedNotConnectedError
    return peer.name if peer is not None else device_name


def resolve_link(client: BleakClient, transport: keeson.Transport) -> _Link:
    """Check the exact write role. Notification is best effort."""
    if not client.is_connected:
        raise BedNotConnectedError
    service = client.services.get_service(transport.service_uuid)
    writer = service.get_characteristic(transport.write_uuid) if service else None
    if writer is None or not {"write", "write-without-response"}.intersection(writer.properties):
        raise BedNotConnectedError("ergomotion_sync_missing_writer")
    receiver = service.get_characteristic(transport.notify_uuid) if service else None
    if receiver is not None and "notify" not in receiver.properties:
        receiver = None
    return _Link(client, writer, receiver)


class ErgomotionSyncController(ProfileExecution[app.Remote], BedController):
    """Drive the chosen remote independently of the live receiver's GATT roles."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, remote: app.Remote,
        *, cached_dock: bool, transport: keeson.Transport,
    ) -> None:
        super().__init__(coordinator)
        self.profile = remote
        self._cached_dock = cached_dock
        self._transport = transport
        self._link: _Link | None = None
        self._subscription: object | None = None
        self._timer_seconds: int | None = None
        self._light_reports = 0
        self._snore_reports = 0

    @property
    def control_characteristic_uuid(self) -> str:
        return self._transport.write_uuid

    @property
    def requires_notification_channel(self) -> bool:
        """Keep timer, light and dock settings feedback active without position reads."""
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    def _link_is_current(self, link: _Link) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _live(self) -> _Link:
        link = self._link
        if link is None or not self._link_is_current(link):
            raise BedNotConnectedError
        return link

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._link = resolve_link(client, self._transport)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if (receiver := link.receiver) is None or self._subscription is not None:
            return
        token = self._subscription = object()

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._subscription is token and self._link_is_current(link):
                raw = bytes(data)
                self.forward_raw_notification(receiver.uuid, raw)
                self._receive(raw)

        subscribed = False
        try:
            async with asyncio.timeout(app.GATT_TIMEOUT):
                await link.client.start_notify(receiver, receive)
            subscribed = True
        except (BleakError, TimeoutError):
            _LOGGER.debug("Ergomotion Sync status subscription failed", exc_info=True)
        finally:
            if not subscribed and self._subscription is token:
                self._subscription = None

    async def stop_notify(self) -> None:
        link, token = self._link, self._subscription
        self._subscription = None
        if (
            token is not None and link is not None and link.receiver is not None
            and self.client is link.client and link.client.is_connected
        ):
            await link.client.stop_notify(link.receiver)

    def on_disconnect(self) -> None:
        if self._link is None:
            return
        self._link = None
        self._subscription = None
        self._timer_seconds = None

        updates = [key(None) for key in FIRMWARE]
        if self.profile.feedback != "none":
            updates.append(MASSAGE_TIMER_MINUTES(None))
        if self.supports_light_state_feedback:
            updates.append(UNDER_BED_LIGHTS_ON(None))
        if self._cached_dock:
            updates.extend((SNORE_ON(None), SNORE_LEVEL(None)))
        self.forward_controller_state_updates(*updates)

    def _receive(self, data: bytes) -> None:
        if self.profile.feedback != "none":
            status = wire.massage_status(
                data, skin=self.profile.feedback == "skin", dock=self._cached_dock,
            )
            if status is not None:
                self._timer_seconds = status.seconds
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(wire.timer_bucket(status.seconds)))
                if status.light is not None:
                    self._light_reports += 1
                    self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(status.light))
        if self._cached_dock and (level := wire.snore_level(data)) is not None:
            self._snore_reports += 1
            self.forward_controller_state_updates(*_snore_state(level))
        if (versions := wire.firmware_versions(data)) is not None:
            self.forward_controller_state_updates(*(key(version) for key, version in zip(FIRMWARE, versions, strict=True)))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "remote": self.profile.label,
            "service": self._transport.service_uuid,
            "type_flag_attempted": self._coordinator in _FLAG_ATTEMPTED,
            "massage_timer_seconds": self._timer_seconds,
            **{str(key): self._coordinator.controller_state.get(key) for key in FIRMWARE},
        }

    async def _write(
        self, link: _Link, frame: bytes, cancel: asyncio.Event, *, track: bool = True,
        deadline: float | None = None, on_submit: Callable[[], None] | None = None,
    ) -> None:
        if self._link is not link:
            raise BedNotConnectedError

        def submitted() -> None:
            if self._link is not link:
                raise BedNotConnectedError
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                raise GattWriteDeadlineExpired
            if on_submit is not None:
                on_submit()

        await self._write_gatt_with_retry(
            link.writer.uuid,
            frame,
            cancel_event=cancel,
            response="write-without-response" not in link.writer.properties,
            characteristic=link.writer,
            expected_client=link.client,
            track_command_write=track,
            settle_write=True,
            write_timeout=app.GATT_TIMEOUT,
            write_deadline=deadline,
            on_submit=submitted,
        )

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        for index in range(repeat_count):
            if index:
                await cancellable(asyncio.sleep(repeat_delay_ms / 1000), cancel)
            await self._write(link, command, cancel)

    async def _tap(self, mask: int) -> None:
        await self.write_command(self.profile.key(mask, self._cached_dock))

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_INTERVAL

    async def async_refresh_diagnostics(self) -> None:
        """An idle query batch. User commands preempt it in the coordinator."""
        link = self._live()
        cancel = self._coordinator.cancel_command
        query = self.profile.query(self._cached_dock)
        for _ in range(self.profile.poll_count):
            await cancellable(asyncio.sleep(self.profile.poll_delay_s), cancel)
            if self._coordinator not in _FLAG_ATTEMPTED:
                with suppress(BleakError, TimeoutError):
                    await self._write(
                        link, axis.model_flag(self.profile.bed_type_flag), cancel, track=False,
                        on_submit=lambda: _FLAG_ATTEMPTED.add(self._coordinator),
                    )
            with suppress(BleakError, TimeoutError):
                await self._write(link, query, cancel, track=False)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"{motor}_{direction}"
            for motor in self.profile.motors
            for direction in ("up", "down")
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                motor, _MOTOR_LABELS.get(motor, motor),
                _motor_command(motor, down=False), _motor_command(motor, down=True),
                lambda ctrl: ctrl.stop_all(), scheduler_resource="motor:*",
                hold=ControllerMotorHoldSpec(
                    f"{motor}_up", f"{motor}_down", press_hold_ms=None, stop_scope="side",
                ),
            )
            for motor in self.profile.motors
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid(_UNAVAILABLE)
        motor, direction = control.rsplit("_", 1)
        await self._move(motor, down=direction == "down", duration_ms=duration_ms)

    async def _move(
        self, motor: str, *, down: bool = False, duration_ms: int | None = None,
    ) -> None:
        if (directions := self.profile.motors.get(motor)) is None:
            raise invalid(_UNAVAILABLE)
        link = self._live()
        cancel = self._coordinator.cancel_command
        frame = self.profile.key(directions[int(down)], self._cached_dock)
        press_ms = self._coordinator.motor_pulse_count * app.REPEAT_MS if duration_ms is None else duration_ms
        loop = asyncio.get_running_loop()
        async def release() -> None:
            # Link identity is checked again under the shared GATT write lock.
            await self._write(link, wire.CLEAR, asyncio.Event(), track=False)
            if (context := current_command_context()) is not None:
                context.cleanup_stop_sent = True
                context.cleanup_stop_session = (self._coordinator.connection_generation, link)

        async with self.releasing(release):
            try:
                await cancellable(asyncio.sleep(app.MOVE_DELAY_S), cancel)
                await self._write(link, wire.CLEAR, cancel, track=False)
                budget_ms = min(self.leased_hold_ms(press_ms), HOLD_CEILING_MS)
                deadline = loop.time() + budget_ms / 1000
                while not cancel.is_set() and loop.time() < deadline:
                    next_write = loop.time() + app.REPEAT_MS / 1000
                    await self._write(link, frame, cancel, deadline=deadline)
                    if (delay := min(next_write, deadline) - loop.time()) > 0:
                        await cancellable(asyncio.sleep(delay), cancel)
                if cancel.is_set():
                    note_frame_skipped()
            except GattWriteDeadlineExpired:
                note_frame_skipped()
            except asyncio.CancelledError:
                note_frame_skipped()
                raise

    async def move_back_up(self) -> None:
        await self._move("back")

    async def move_back_down(self) -> None:
        await self._move("back", down=True)

    async def move_head_up(self) -> None:
        await self._move("head" if "head" in self.profile.motors else "back")

    async def move_head_down(self) -> None:
        await self._move("head" if "head" in self.profile.motors else "back", down=True)

    async def move_legs_up(self) -> None:
        await self._move("legs")

    async def move_legs_down(self) -> None:
        await self._move("legs", down=True)

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar")

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar", down=True)

    async def stop_all(self) -> None:
        await self._write(self._live(), wire.CLEAR, asyncio.Event())

    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = move_lumbar_stop = stop_all

    async def read_positions(self, motor_count: int = 2) -> None:
        """This remote's reports carry no motor positions."""

    async def preset_flat(self) -> None:
        link = self._live()
        try:
            await self._tap(app.FLAT)
        finally:
            # This is the remote's local indicator reset, independent of delivery.
            if self.profile.flat_clears_timer and self._link is link:
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(0))

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    async def preset_zero_g(self) -> None:
        await self._tap(app.ZERO_G)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.profile.anti_snore is not None

    async def preset_anti_snore(self) -> None:
        if (mask := self.profile.anti_snore) is None:
            raise invalid(_UNAVAILABLE)
        await self._tap(mask)

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.profile.memory)

    @property
    def memory_slot_count(self) -> int:
        return len(self.profile.memory)

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        return self.profile.memory_names

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._tap(self.profile.memory[memory_num - 1])

    async def program_memory(self, memory_num: int) -> None:
        raise invalid(_UNAVAILABLE)

    @property
    def supports_lights(self) -> bool:
        return self.profile.light is not None

    supports_light_toggle_control = supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.profile.feedback == "skin"

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return self.supports_light_state_feedback

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        # Without a new report, the native toggle invalidates the cached state.
        await self._write_light_toggle(None)

    async def _apply_light_toggle(self, on: bool) -> None:
        await self._write_light_toggle(on)

    async def _write_light_toggle(self, on: bool | None) -> None:
        if (mask := self.profile.light) is None:
            raise invalid(_UNAVAILABLE)
        if not self.supports_light_state_feedback:
            await self._tap(mask)
            return
        link = self._live()
        reports = self._light_reports
        with self.sent_state(
            UNDER_BED_LIGHTS_ON(on),
            is_current=lambda: self._link_is_current(link) and self._light_reports == reports,
        ):
            await self._tap(mask)

    @property
    def supports_massage(self) -> bool:
        return self.profile.massage

    supports_head_massage_toggle_control = supports_massage
    supports_foot_massage_toggle_control = supports_massage
    supports_massage_mode_step_control = supports_massage

    @property
    def massage_mode_step_is_timer(self) -> bool:
        return self.profile.massage

    async def massage_head_toggle(self) -> None:
        await self._massage_key(app.HEAD_MASSAGE)

    async def massage_foot_toggle(self) -> None:
        await self._massage_key(app.FOOT_MASSAGE)

    async def massage_mode_step(self) -> None:
        await self._massage_key(app.TIMER_KEY)

    async def _massage_key(self, mask: int) -> None:
        if not self.profile.massage:
            raise invalid(_UNAVAILABLE)
        await self._tap(mask)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self.profile.massage_icons:
            return ()
        return tuple(
            massage_button(
                f"ergomotion_sync_massage_{number}", f"Massage preset {number}",
                _massage_icon(mask), cancel_movement=False,
            )
            for number, mask in zip((10, 20, 30), app.MASSAGE_ICONS, strict=True)
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        sensors: list[ControllerStateSensorSpec] = []
        if self.profile.feedback != "none":
            sensors.append(massage_timer_sensor_spec(
                "massage_timer", "massage_timer", MASSAGE_TIMER_MINUTES, card=CARD_MASSAGE_TIMER,
            ))
        if self._cached_dock:
            sensors.extend(ControllerStateSensorSpec(key, key, key, "mdi:chip") for key in FIRMWARE)
        return tuple(sensors)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._cached_dock:
            return ()
        return (ControllerSwitchSpec(
            SNORE_ON, SNORE_ON,
            lambda ctrl, enabled: _sync(ctrl)._set_snore_level(int(enabled)),
            SNORE_ON, icon="mdi:sleep", cancel_running=False,
        ),)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self._cached_dock:
            return ()
        return (ControllerSelectSpec(
            SNORE_LEVEL, SNORE_LEVEL, SNORE_LEVEL, app.SNORE_LEVELS,
            lambda ctrl, value: _sync(ctrl)._set_sensitivity(value),
            available_fn=lambda ctrl: _sync(ctrl)._snore_on() is not False,
            cancel_running=False,
        ),)

    def _snore_on(self) -> bool | None:
        return self._coordinator.controller_state.get(SNORE_ON)

    def _require_snore_enabled(self) -> None:
        if self._snore_on() is not True:
            note_frame_skipped()
            raise invalid("ergomotion_sync_anti_snore_disabled")

    async def _set_sensitivity(self, sensitivity: str) -> None:
        await self._set_snore_level(app.SNORE_LEVELS.index(sensitivity) + 1, require_enabled=True)

    async def _set_snore_level(self, level: int, *, require_enabled: bool = False) -> None:
        if not self._cached_dock:
            raise invalid(_UNAVAILABLE)
        link = self._live()
        cancel = self._coordinator.cancel_command
        if require_enabled:
            if not await self.await_report(lambda: self._snore_on() is not None, self.async_refresh_diagnostics):
                note_frame_skipped()
                if cancel.is_set():
                    return
                raise invalid("ergomotion_sync_anti_snore_unknown")
            self._require_snore_enabled()
        reports = self._snore_reports
        with self.sent_state(
            *_snore_state(level),
            is_current=lambda: self._link_is_current(link) and self._snore_reports == reports,
        ):
            await self._write(
                link, wire.snore_setting(level), cancel,
                on_submit=self._require_snore_enabled if require_enabled else None,
            )


def _snore_state(level: int) -> tuple[StateUpdate, StateUpdate]:
    return SNORE_ON(bool(level)), SNORE_LEVEL(app.SNORE_LEVELS[level - 1] if level else None)


def _sync(controller: BedController) -> ErgomotionSyncController:
    return require_controller(controller, ErgomotionSyncController)


def _motor_command(motor: str, *, down: bool) -> MotorCommandCallable:
    async def move(controller: BedController) -> None:
        await _sync(controller)._move(motor, down=down)

    return move


def _massage_icon(mask: int) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        sync = _sync(controller)
        if not sync.profile.massage_icons:
            raise invalid(_UNAVAILABLE)
        await sync._massage_key(mask)

    return press


async def build_controller(ctx: BuildContext) -> ErgomotionSyncController:
    if (remote := app.REMOTES.get(ctx.variant or "")) is None:
        raise invalid(_UNAVAILABLE)
    live_name = resolve_receiver_name(
        ctx.coordinator.hass, ctx.client, ctx.coordinator.address, ctx.live_device_name,
    ) if ctx.client is not None else None
    cached_name = ctx.data.get(CONF_BLE_DEVICE_NAME) or remote.prefix
    return ErgomotionSyncController(
        ctx.coordinator, remote, cached_dock=app.receiver_prefix(cached_name) == app.DOCK_NAME,
        transport=app.transport_for_name(live_name),
    )
