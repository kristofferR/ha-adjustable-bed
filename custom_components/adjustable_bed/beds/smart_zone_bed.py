"""PV20 pump transport and Smart Zone Bed controls."""

from __future__ import annotations

import asyncio
import logging
from abc import abstractmethod
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.const import PERCENTAGE

from ..card import CARD_FIRMNESS, CARD_HIDDEN
from ..codec import smart_zone_bed as codec
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import CONF_PRODUCT_TYPE
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import smart_zone_bed as app
from .base import BedController, require_controller
from .cancellation import cancellable
from .catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from .entity_specs import ControllerButtonSpec, ControllerHoldSpec, ControllerStateSensorSpec

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .entity_specs import MotorCommandCallable

_LOGGER = logging.getLogger(__name__)
RECEIVER_ERROR: Final = app.SMART_ZONE.receiver_error
GATT_ERROR: Final = app.SMART_ZONE.gatt_error
_PRESS_MS: Final = 400
_WRITE_TIMEOUT: Final = 2.0
_STATUS_EXPIRY: Final = 2.0
_RELEASE: Final = "release_held_control"
PRESSURE_KEYS: Final = {
    zone.key: StateKey[int | None](f"smart_zone_bed_{zone.key}_pressure")
    for model in app.MODELS.values() for zone in model.zones
}
TARGET_KEYS: Final = {
    key: StateKey[int | None](f"smart_zone_bed_{key}_memory_target") for key in PRESSURE_KEYS
}
PUMP_ACTIVITY: Final = StateKey[str | None]("smart_zone_bed_pump_activity")
PUMP_ID: Final = StateKey[str | None]("smart_zone_bed_pump_id")
MOVEMENT_COUNT: Final = StateKey[int | None]("smart_zone_bed_movement_count")
PUMP_TIME: Final = StateKey[str | None]("smart_zone_bed_pump_time")


def _pump_activity(status: int) -> str:
    if status & 1:
        return "inflating"
    if status & 2:
        return "deflating"
    if status & 15:
        return "adjusting"
    return "idle"


@dataclass(frozen=True, slots=True)
class GattRoles:
    writer: BleakGATTCharacteristic
    notifiers: tuple[BleakGATTCharacteristic, ...]
    response: bool


def select_roles(
    client: BleakClient, address: str, profile: app.PumpProfile = app.SMART_ZONE,
) -> GattRoles:
    """Resolve only the app's unambiguous roles from the selected receiver."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError(profile.receiver_error)
    table = client.services
    services = [service for service in table if service.uuid == app.SERVICE]
    if len(services) != 1 or len(table.characteristics) < profile.min_characteristics:
        raise BedNotConnectedError(profile.gatt_error)
    roles: dict[str, BleakGATTCharacteristic] = {}
    for char in services[0].characteristics:
        if char.uuid not in profile.notifiers:
            continue
        if char.uuid in roles or table.get_characteristic(char.handle) is not char:
            raise BedNotConnectedError(profile.gatt_error)
        roles[char.uuid] = char

    writer = roles.get(app.WRITE)
    if writer is None or not {"write", "write-without-response"}.intersection(writer.properties):
        raise BedNotConnectedError(profile.gatt_error)

    exposes_descriptors = any(char.descriptors for char in table.characteristics.values())
    notifiers = []
    for uuid in profile.notifiers:
        char = roles.get(uuid)
        if char is None or "notify" not in char.properties:
            continue
        if exposes_descriptors:
            descriptors = [desc for desc in char.descriptors if desc.uuid == app.CCCD]
            if len(descriptors) != 1 or descriptors[0].characteristic_handle != char.handle:
                continue
        notifiers.append(char)
    if not notifiers:
        raise BedNotConnectedError(profile.gatt_error)

    # The APK leaves writeType at Android's characteristic default.
    return GattRoles(writer, tuple(notifiers), "write-without-response" not in writer.properties)


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    roles: GattRoles
    streams: dict[int, codec.StatusStream | codec.SolaireStream] = field(default_factory=dict)


def _send_frame(frame: bytes) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await require_controller(controller, SmartZoneBedController)._send_action(frame)

    return press


def _press_control(control: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await controller.hold_control(control, _PRESS_MS)

    return press


class PV20Controller(BedController):
    """One pump link. Profiles choose their own notifiers, parser and actions."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.PumpProfile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._link: _Link | None = None
        self._status: codec.PressureStatus | None = None
        self._extended_ret: codec.ExtendedRetStatus | None = None
        self._extended_rbd: codec.ExtendedRbdStatus | None = None
        self._status_source: str | None = None
        self._status_expiry: asyncio.TimerHandle | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return app.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                str(PUMP_ACTIVITY), str(PUMP_ACTIVITY), PUMP_ACTIVITY, "mdi:pump",
                entity_registry_enabled_default=True, entity_category=None,
            ),
            ControllerStateSensorSpec(str(PUMP_ID), str(PUMP_ID), PUMP_ID, "mdi:identifier"),
            ControllerStateSensorSpec(
                str(MOVEMENT_COUNT), str(MOVEMENT_COUNT), MOVEMENT_COUNT, "mdi:counter",
            ),
            ControllerStateSensorSpec(str(PUMP_TIME), str(PUMP_TIME), PUMP_TIME, "mdi:clock-outline"),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "status_source": self._status_source,
            "pressure_status": asdict(self._status) if self._status is not None else None,
            "extended_ret_status": asdict(self._extended_ret) if self._extended_ret is not None else None,
        }

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _ready_link(self) -> _Link:
        link = self._link
        if link is None or not self._is_current(link) or not link.streams:
            note_frame_skipped()
            raise BedNotConnectedError(self.profile.gatt_error)
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._is_current(self._link) and self._link.streams:
                return
            client = self.client
            if client is None:
                raise BedNotConnectedError(self.profile.receiver_error)
            if self._link is not None:
                self.on_disconnect()
            link = _Link(
                client, self._coordinator.connection_generation,
                select_roles(client, self._coordinator.address, self.profile),
            )
            self._link = link
            for char in link.roles.notifiers:
                try:
                    receive = self._callback(link, char)
                    try:
                        await client.start_notify(char, receive)
                    except (BleakError, TimeoutError):
                        # Bleak owns the CCCD. Only repeat a failed subscription.
                        if self.profile.subscribe_retry is None:
                            raise
                        await asyncio.sleep(self.profile.subscribe_retry)
                        if not self._is_current(link):
                            raise BedNotConnectedError(self.profile.gatt_error) from None
                        await client.start_notify(char, receive)
                except (BleakError, TimeoutError):
                    _LOGGER.debug("PV20 subscription failed on %s", char.uuid, exc_info=True)
                    continue
                if not self._is_current(link):
                    raise BedNotConnectedError(self.profile.gatt_error)
                link.streams[char.handle] = self.profile.stream()
            if not link.streams:
                self._link = None
                raise BedNotConnectedError(self.profile.gatt_error)

    def _callback(
        self, link: _Link, characteristic: BleakGATTCharacteristic,
    ) -> Callable[[BleakGATTCharacteristic, bytearray], None]:
        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._is_current(link) and sender.handle == characteristic.handle
                and sender.uuid == characteristic.uuid
                and (stream := link.streams.get(sender.handle)) is not None
            ):
                chunk = bytes(data)
                # Pump ID frames can arrive in several chunks. Suppress raw
                # payloads in logs, then redact them in support bundle exports.
                self.forward_raw_notification(sender.uuid, chunk, log_payload=False)
                reply = stream.feed(chunk)
                if isinstance(reply, codec.ExtendedRbdStatus):
                    self._extended_rbd = reply
                    self._publish_status(reply.ordinary, sender.uuid)
                elif isinstance(reply, codec.ExtendedRetStatus):
                    self._extended_ret = reply
                    self._publish_status(reply.ordinary, sender.uuid)
                elif isinstance(reply, codec.PressureStatus):
                    self._publish_status(reply, sender.uuid)
                elif isinstance(reply, codec.UnreadableStatus):
                    self._on_unreadable_status()
                elif isinstance(reply, codec.PumpId):
                    self.forward_controller_state_updates(PUMP_ID(reply.value))
                elif isinstance(reply, codec.MovementCount):
                    self.forward_controller_state_updates(MOVEMENT_COUNT(reply.value))
                elif isinstance(reply, codec.PumpTime):
                    self.forward_controller_state_updates(PUMP_TIME(reply.value))

        return receive

    def _publish_status(self, status: codec.PressureStatus, source: str) -> None:
        self._clear_status_timer()
        self._status, self._status_source = status, source
        self._publish_pressure_state(status)
        self._status_expiry = asyncio.get_running_loop().call_later(
            _STATUS_EXPIRY, self.invalidate_diagnostics,
        )

    @abstractmethod
    def _publish_pressure_state(self, status: codec.PressureStatus | None) -> None:
        """Publish this app's readings, or clear them on link loss and expiry."""

    def _on_unreadable_status(self) -> None:
        """The pump answered the pressure query in a form the app cannot read."""

    def _clear_status_timer(self) -> None:
        if self._status_expiry is not None:
            self._status_expiry.cancel()
            self._status_expiry = None

    def invalidate_diagnostics(self) -> None:
        self._clear_status_timer()
        self._status = self._status_source = None
        self._publish_pressure_state(None)

    def on_disconnect(self) -> None:
        self._link = None
        self._extended_ret = self._extended_rbd = None
        self.invalidate_diagnostics()
        self.forward_controller_state_updates(PUMP_ID(None), MOVEMENT_COUNT(None), PUMP_TIME(None))

    async def stop_notify(self) -> None:
        link = self._link
        if link is None:
            return
        async with self.ble_lock:
            if self._is_current(link):
                for char in link.roles.notifiers:
                    if link.streams.pop(char.handle, None) is not None:
                        try:
                            await link.client.stop_notify(char)
                        except BleakError:
                            _LOGGER.debug("Unable to unsubscribe from %s", char.uuid, exc_info=True)
        if self._link is link:
            self.on_disconnect()

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL_INTERVAL

    async def async_refresh_diagnostics(self) -> None:
        await self._send(
            self._ready_link(), codec.STATUS_QUERY, self._coordinator.cancel_command,
            track=False,
        )

    async def _send(
        self, link: _Link, frame: bytes, cancel: asyncio.Event, *,
        track: bool = True, on_submit: Callable[[], None] | None = None,
        deadline: float | None = None, on_write: Callable[[], None] | None = None,
    ) -> None:
        def require_current() -> None:
            if not self._is_current(link) or not link.streams:
                if track:
                    note_frame_skipped()
                raise BedNotConnectedError(self.profile.gatt_error)

        require_current()
        await self._write_gatt_with_retry(
            app.WRITE, frame, response=link.roles.response, characteristic=link.roles.writer,
            expected_client=link.client, before_write=require_current, on_submit=on_submit, on_write=on_write,
            cancel_event=cancel, track_command_write=track, settle_write=track,
            write_timeout=_WRITE_TIMEOUT, write_deadline=deadline,
        )

    async def _send_action(self, frame: bytes) -> None:
        await self._send(self._ready_link(), frame, self._coordinator.cancel_command)

    async def stop_all(self) -> None:
        """One-shot commands have no release. A hold owns its own cleanup."""

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    async def _unsupported(self, memory_num: int | None = None) -> None:
        note_frame_skipped()
        raise self.not_supported("adjustable base motors or position presets")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported


class SmartZoneBedController(PV20Controller):
    """Pressure controls and readings for a single Smart Zone Bed air unit."""

    def __init__(self, coordinator: AdjustableBedCoordinator, model: app.Model) -> None:
        super().__init__(coordinator, app.SMART_ZONE)
        self.model = model
        self._holds = {
            f"{direction}_{zone.key}_pressure": codec.channel_frame(command, zone.channel)
            for zone in model.zones
            for direction, command in (
                ("increase", codec.ChannelCommand.FILL), ("decrease", codec.ChannelCommand.DEFLATE),
            )
        }

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(
            hold="latched", hold_controls=frozenset(self._holds), max_hold_ms=LATCHED_HOLD_CEILING_MS,
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._holds)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._holds or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise self.not_supported("this pressure adjustment")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def cancel_hold(_: BedController) -> None:
            pass  # The release entity cancels the hold before any controller call.

        release_button = ControllerButtonSpec(
            _RELEASE, "Release held control", cancel_hold, translation_key=_RELEASE,
            release_only=True, combine_sides=False, card=CARD_HIDDEN,
        )
        channel_buttons = (
            catalog_button(
                f"smart_zone_bed_{direction}_{zone.key}_pressure",
                f"{label} {zone.label.lower()} pressure",
                _press_control(f"{direction}_{zone.key}_pressure"),
                kind=Kind.EXTRA,
                hold=ControllerHoldSpec(
                    f"{direction}_{zone.key}_pressure",
                    release_button_key=_RELEASE,
                ),
                combine_sides=False,
            )
            for zone in self.model.zones
            for direction, label in (("increase", "Increase"), ("decrease", "Decrease"))
        )
        side_buttons = []
        for side, selector in zip(("left", "right"), self.model.side_selectors, strict=True):
            auto_fill = _send_frame(codec.side_frame(codec.SideCommand.AUTO_FILL, selector))
            recall = _send_frame(codec.side_frame(codec.SideCommand.RECALL, selector))
            save = _send_frame(codec.side_frame(codec.SideCommand.SAVE, selector))
            side_buttons.extend((
                catalog_button(
                    f"smart_zone_bed_auto_fill_{side}", f"Auto-fill {side} side",
                    auto_fill, kind=Kind.PRESET, combine_sides=False,
                ),
                catalog_button(
                    f"smart_zone_bed_recall_{side}", f"Recall {side} pressure memory",
                    recall, kind=Kind.PRESET, combine_sides=False,
                ),
                save_button(
                    f"smart_zone_bed_save_{side}", f"Save {side} pressure memory",
                    save, combine_sides=False, enforce_confirmation=True, confirmed_press_fn=save,
                ),
            ))
        pressure_buttons = (
            replace(button, entity_registry_enabled_default=True)
            for button in channel_buttons if button is not None
        )
        return unique_buttons((*pressure_buttons, *side_buttons, release_button))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        pressures = (
            ControllerStateSensorSpec(
                str(key), str(key), key, "mdi:gauge", native_unit_of_measurement=PERCENTAGE,
                entity_registry_enabled_default=True, entity_category=None, card=CARD_FIRMNESS,
            )
            for key in (PRESSURE_KEYS[zone.key] for zone in self.model.zones)
        )
        targets = (
            ControllerStateSensorSpec(
                str(key), str(key), key, "mdi:target", native_unit_of_measurement=PERCENTAGE,
                entity_registry_enabled_default=False, entity_category=None,
            )
            for key in (TARGET_KEYS[zone.key] for zone in self.model.zones)
        )
        return (*pressures, *targets, *super().controller_state_sensor_specs)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"model": self.model.name, **super().protocol_diagnostics}

    def _publish_status(self, status: codec.PressureStatus, source: str) -> None:
        if len(status.pressures) == len(self.model.zones):
            super()._publish_status(status, source)

    def _publish_pressure_state(self, status: codec.PressureStatus | None) -> None:
        selection, activity = status.flags if status is not None else (0, 0)
        target_channel = self.model.memory_target_channel(selection) if activity & 0x0C == 0x0C else None
        updates: list[StateUpdate] = [PUMP_ACTIVITY(_pump_activity(activity) if status else None)]
        for zone in self.model.zones:
            channel = zone.channel
            pressure = target = None
            if status is not None and status.maximum:
                pressure = 100 * min(status.pressures[channel], 99) // status.maximum
                if channel == target_channel:
                    target = 100 * status.memory[channel] // status.maximum
            updates.extend((PRESSURE_KEYS[zone.key](pressure), TARGET_KEYS[zone.key](target)))
        self.forward_controller_state_updates(*updates)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._ready_link()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        submitted_at: float | None = None
        context = current_command_context()

        def mark_submitted() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()

        async def release() -> None:
            if submitted_at is None:
                return
            try:
                await self._send(link, codec.STOP, asyncio.Event())
            except Exception as error:
                if context is not None:
                    context.hold_cleanup_error = error
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            hold_seconds = self.leased_hold_ms(duration_ms) / 1000
            await self._send(link, self._holds[control], cancel, on_submit=mark_submitted)
            if submitted_at is not None:
                await self._poll_while_held(link, cancel, submitted_at, submitted_at + hold_seconds)

    async def _poll_while_held(
        self, link: _Link, cancel: asyncio.Event, started: float, deadline: float,
    ) -> None:
        loop = asyncio.get_running_loop()
        next_poll = started + app.POLL_INTERVAL
        while not cancel.is_set() and self._is_current(link):
            try:
                async with asyncio.timeout_at(min(next_poll, deadline)):
                    await cancel.wait()
                return
            except TimeoutError:
                pass
            now = loop.time()
            if now >= deadline or next_poll >= deadline or cancel.is_set():
                return
            next_poll = now + app.POLL_INTERVAL
            try:
                poll_deadline = min(next_poll, deadline)
                async with asyncio.timeout_at(poll_deadline):
                    await cancellable(
                        self._send(
                            link, codec.STATUS_QUERY, cancel, track=False, deadline=poll_deadline,
                        ),
                        cancel,
                    )
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if cancel.is_set() and task is not None and not task.cancelling():
                    return
                raise
            except (BleakError, OSError, TimeoutError):
                _LOGGER.debug("Smart Zone Bed pressure poll interrupted", exc_info=True)


async def build_controller(ctx: BuildContext) -> SmartZoneBedController:
    name = ctx.data.get(CONF_PRODUCT_TYPE)
    model = app.MODELS.get(name) if isinstance(name, str) else None
    if model is None or (ctx.client is not None and not model.accepts_name(ctx.live_device_name)):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return SmartZoneBedController(ctx.coordinator, model)
