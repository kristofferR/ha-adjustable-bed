"""Limoss Remote 7.1.8 app profile over the Limoss DD codec, independent of legacy."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic

from ...codec import limoss as codec
from ...command_scheduler import note_frame_written, note_release_failed
from ...const import (
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_LIMOSS_REMOTE_STATE,
    CONF_LIMOSS_REMOTE_THEME,
    CONF_PRODUCT_TYPE,
    CONF_REVERSE_MOTORS,
    LIMOSS_CHAR_UUID,
    LIMOSS_SERVICE_UUID,
)
from ...controller_state import StateKey
from ...profiles.limoss import LIMOSS_REMOTE, REMOTE_CHANNELS, REMOTE_THEMES, LimossProfile
from ..base import BedController, ProfileExecution
from ..builder import BuildContext
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .remote_protocol import (
    APP_SEQUENCE,
    LimossRemoteCapabilities,
    LimossRemoteSequence,
    Product,
    integer,
)
from .remote_state import LIMOSS_REMOTE_MEMORY_NAMES, LimossRemoteSession

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)


def validate_limoss_remote_profile(
    product: Product | None,
    underbed_light: bool,
    massage: bool,
    reverse_motors: tuple[bool, bool, bool, bool],
    theme: str | None,
) -> None:
    """Validate selected local settings without any BLE or model inference."""
    if product not in (None, "bed", "chair"):
        raise ValueError("Select bed or chair")
    if type(underbed_light) is not bool or type(massage) is not bool:
        raise ValueError("Local feature selections must be booleans")
    if (
        not isinstance(reverse_motors, tuple)
        or len(reverse_motors) != 4
        or any(type(value) is not bool for value in reverse_motors)
    ):
        raise ValueError("Select exactly four reversal booleans")
    if theme is not None and theme not in REMOTE_THEMES:
        raise ValueError("Select a shipped app theme")


def _characteristic(client: BleakClient) -> BleakGATTCharacteristic:
    """The app's first exact service, then first exact member characteristic."""
    service = next(
        (item for item in client.services if item.uuid.lower() == LIMOSS_SERVICE_UUID), None
    )
    if service is None:
        raise ValueError("Limoss Remote service FFE0 is absent")
    char = next(
        (item for item in service.characteristics if item.uuid.lower() == LIMOSS_CHAR_UUID), None
    )
    if char is None:
        raise ValueError("Selected FFE0 service has no FFE1 characteristic")
    properties = set(char.properties)
    if "notify" not in properties or not properties.intersection(
        ("write", "write-without-response")
    ):
        raise ValueError("Selected FFE1 needs notify and a usable write property")
    return char


def _action(action: str) -> MotorCommandCallable:
    async def invoke(controller: BedController) -> None:
        if isinstance(controller, LimossRemoteController):
            await controller.execute_app_action(action)
        else:
            raise TypeError("Requires the explicit Limoss Remote profile")

    return invoke


async def apply_limoss_remote_features(
    controller: BedController,
    light: bool,
    massage: bool,
    *,
    persist: bool = True,
) -> None:
    """Use the live controller for an options transaction."""
    if isinstance(controller, LimossRemoteController):
        await controller.set_optional_features(light, massage, persist=persist)
        return
    raise ValueError("Requires the current Limoss Remote profile")


def _field_key(field: str) -> StateKey[str | int]:
    """Diagnostic fields, each a string or an integer."""
    return StateKey[str | int](f"limoss_remote_{field}")


_BUTTON_NAMES: Final[dict[str, str]] = {
    "combined_up": "Combined motors up",
    "combined_down": "Combined motors down",
    "lift_up": "Lift up",
    "lift_down": "Lift down",
    "shift_up": "Shift up",
    "shift_down": "Shift down",
    "massage_back_plus": "Increase back massage",
    "massage_back_minus": "Decrease back massage",
    "massage_foot_plus": "Increase foot massage",
    "massage_foot_minus": "Decrease foot massage",
    "massage_both_plus": "Increase back and foot massage",
    "massage_both_minus": "Decrease back and foot massage",
    "light": "Toggle light",
}

class _ReplyWaitTimeout(TimeoutError):
    """No matching notification before the reply-wait deadline, excluding ATT errors."""


_INFORMATION_TIMEOUT_SECONDS = 10


class LimossRemoteController(ProfileExecution[LimossProfile], BedController):
    """Native rendered controls and local eight-slot position capture/recall."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        product: Product | None = None,
        underbed_light: bool = False,
        massage: bool = False,
        reverse_motors: tuple[bool, bool, bool, bool] = (False, False, False, False),
        theme: str | None = None,
        cached_capabilities: LimossRemoteCapabilities | None = None,
        session: LimossRemoteSession,
        sequence: LimossRemoteSequence | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.profile = LIMOSS_REMOTE
        validate_limoss_remote_profile(product, underbed_light, massage, reverse_motors, theme)
        if not isinstance(session, LimossRemoteSession):
            raise TypeError("A persistent per-target session is required")
        self.product_selection: Product | None = product
        self.underbed_light, self.massage = underbed_light, massage
        self.reverse_motors, self.theme = reverse_motors, theme
        self.capabilities = cached_capabilities
        self.session = session
        self.memories = session.memories
        self.sequence = sequence if sequence is not None else APP_SEQUENCE
        self._metadata = session.metadata
        self._observed: dict[str, str | int] = {}
        self._parser = codec.StreamParser(verify=False)
        self._notify_client: BleakClient | None = None
        self._notify_char: BleakGATTCharacteristic | None = None
        self._notify_generation = 0
        self._notify_ready: asyncio.Future[None] | None = None
        self._notify_startup_done: asyncio.Future[None] | None = None
        self._request_reply: tuple[int, asyncio.Future[bytes]] | None = None
        self._request_active: asyncio.Future[bytes] | None = None
        self._progress: dict[str, dict[str, int]] | None = None
        self._last_write_started = float("-inf")
        self._publish_metadata()
        self._publish_capabilities()

    @property
    def control_characteristic_uuid(self) -> str:
        return LIMOSS_CHAR_UUID

    @property
    def _tick(self) -> float:
        assert self.profile.tick_ms is not None
        return self.profile.tick_ms / 1000

    @property
    def persisted_app_state(self) -> dict[str, object]:
        return self.session.persisted()

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self.session.restore(state)
        self._publish_metadata()

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def memory_slot_names_allow_blank(self) -> bool:
        return True

    @property
    def position_number_specs(self) -> tuple:
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_lights(self) -> bool:
        return False  # The app exposes a held lamp action, no measured ON/OFF.

    @property
    def supports_massage(self) -> bool:
        return False  # Exact +/- actions are custom controls, not intensity state.

    @property
    def layout(self) -> str | None:
        if self.capabilities is None or (
            self.capabilities.reported_product is None and self.product_selection is None
        ):
            return None
        return self.capabilities.layout(self.product_selection, self.underbed_light, self.massage)

    @property
    def visible_opcodes(self) -> tuple[int, ...]:
        layout = self.layout
        return (
            tuple(op for op in self.profile.layouts[layout] if op is not None) if layout else ()
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            action for action, opcode in REMOTE_CHANNELS.items() if opcode in self.visible_opcodes
        )

    @property
    def memory_slot_count(self) -> int:
        if self.capabilities is None or self.capabilities.memory_count > 8:
            return 0
        return self.capabilities.memory_count

    @property
    def supports_memory_programming(self) -> bool:
        if not self.memory_slot_count or self.capabilities is None or self.layout is None:
            return False
        return 1 <= self.capabilities.effective_motor_count(self.product_selection) <= 4

    @property
    def supports_memory_presets(self) -> bool:
        return self.supports_memory_programming

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        return tuple(
            self.memories.slots[slot].name if slot in self.memories.slots else None
            for slot in range(1, self.memory_slot_count + 1)
        )

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self.capabilities is not None

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key=f"motor_{index}",
                translation_key=f"limoss_remote_motor_{index}",
                open_fn=_action(f"motor_{index}_up"),
                close_fn=_action(f"motor_{index}_down"),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
            )
            for index in range(1, 5)
            if f"motor_{index}_up" in self.held_control_options
            and f"motor_{index}_down" in self.held_control_options
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # Motor channel covers already carry their up and down buttons.
        actions = [
            (action, _BUTTON_NAMES[action])
            for action in self.held_control_options
            if not action.startswith("motor_")
        ]
        actions += [("refresh_info", "Refresh bed information")]
        if self.underbed_light:
            actions += [("light_off", "Light off")]
        if self.massage:
            actions += [("massage_off", "Massage off")]
        return tuple(
            ControllerButtonSpec(
                f"limoss_remote_{action}",
                name,
                _action(action),
                # Versions and capabilities arrive on connect; this re-reads them.
                diagnostic=action == "refresh_info",
            )
            for action, name in actions
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        # Capability counts, calibration replies and raw positions without
        # units stay in diagnostics.
        fields = ("hardware_version", "software_version", "serial")
        return tuple(
            ControllerStateSensorSpec(
                f"limoss_remote_{field}",
                f"limoss_remote_{field}",
                _field_key(field),
                "mdi:information-outline",
            )
            for field in fields
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "profile": "com.limoss.limossremote 7.1.8",
            "selected_product": self.product_selection,
            "capabilities": asdict(self.capabilities) if self.capabilities else None,
            "layout": self.layout,
            "visible_opcodes": self.visible_opcodes,
            "reversal": self.reverse_motors,
            "theme": self.theme,
            "local_features": {"light": self.underbed_light, "massage": self.massage},
            "metadata": dict(self._metadata),
            # Raw replies that are no entity: positions without units, calibration.
            "observed": dict(self._observed),
            "memories": self.memories.serialize(),
            "sequence": self.sequence.value,
            "position_units": "opaque_signed_int32",
            "hardware_validation": "unverified",
        }

    async def async_discover_capabilities(self) -> None:
        if self.client is None or not self.client.is_connected:
            raise ConnectionError("Not connected")
        _characteristic(self.client)

    def _construct(self, payload: bytes, event: asyncio.Event | None = None) -> bytes:
        event = event if event is not None else self._coordinator.cancel_command
        if event.is_set():
            raise asyncio.CancelledError
        if len(payload) != 5:
            raise ValueError("Logical command needs five bytes")
        return codec.frame(payload, self.sequence.take())

    async def _write(
        self, payload: bytes, event: asyncio.Event | None = None, *,
        reply: tuple[int, asyncio.Future[bytes]] | None = None,
    ) -> None:
        await self._send(self._construct(payload, event), event, reply=reply)

    async def _send(
        self, packet: bytes, event: asyncio.Event | None = None, *,
        reply: tuple[int, asyncio.Future[bytes]] | None = None,
    ) -> None:
        event = event if event is not None else self._coordinator.cancel_command
        async with self._ble_lock:
            wait = self._last_write_started + self._tick - asyncio.get_running_loop().time()
            if wait > 0:
                await self._sleep(wait, event)
            if event.is_set():
                raise asyncio.CancelledError
            client = self.client
            if client is None or not client.is_connected:
                raise ConnectionError("Not connected")
            char = _characteristic(client)
            # The app leaves the write type to Android, which waits for no reply
            # where the receiver takes writes without one. Waiting for it can slow
            # down a held key and its release.
            response = "write-without-response" not in char.properties
            self._coordinator.record_command_trace(
                payload={"hex": packet.hex(), "length": len(packet)},
                characteristic_uuid=char.uuid,
                characteristic_handle=char.handle,
                response=response,
                repeat_count=1,
                repeat_delay_ms=round(self._tick * 1000),
                command_origin="limoss_remote",
                controller_class=type(self).__name__,
            )
            # Host deadline prevents a stalled ATT call retaining the command lane.
            async with asyncio.timeout(2):
                # Pre-query frames cannot satisfy a request waiting for the lane/pacing.
                # After emission, same-opcode replies have no native correlation ID.
                if reply is not None:
                    if reply[1].done():
                        reply[1].result()  # Teardown can fail a reserved, not-yet-emitted query.
                    self._request_reply = reply
                self._last_write_started = asyncio.get_running_loop().time()
                await client.write_gatt_char(char, packet, response=response)
                note_frame_written(event)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int | None = None,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_delay_ms is None:
            repeat_delay_ms = round(self._tick * 1000)
        integer(repeat_count, 1, 1000, "Repeat count")
        integer(repeat_delay_ms, 0, 60000, "Repeat delay")
        for index in range(repeat_count):
            if index:
                await self._sleep(repeat_delay_ms / 1000, cancel_event)
            await self._write(command, cancel_event)

    async def _sleep(self, seconds: float, event: asyncio.Event | None = None) -> None:
        event = event if event is not None else self._coordinator.cancel_command
        if event.is_set():
            raise asyncio.CancelledError
        try:
            await asyncio.wait_for(event.wait(), timeout=max(0, seconds))
        except TimeoutError:
            return
        raise asyncio.CancelledError

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if (
            self._notify_client is self.client
            and self._notify_client is not None
            and self._notify_client.is_connected
            and self._notify_char is not None
            and _characteristic(self._notify_client) is self._notify_char
            and self._notify_ready is not None
        ):
            # Notification admission precedes fresh capability completion.
            # A cancelled waiter cannot cancel the shared startup generation.
            ready, client, char, generation = (
                self._notify_ready, self._notify_client, self._notify_char, self._notify_generation
            )
            await asyncio.shield(ready)
            if (
                self._notify_ready is not ready
                or self._notify_generation != generation
                or self.client is not client
                or not client.is_connected
                or self._notify_client is not client
                or self._notify_char is not char
                or _characteristic(client) is not char
            ):
                raise ConnectionError("App startup notification owner changed")
            if self._coordinator.cancel_command.is_set():
                raise asyncio.CancelledError
            return
        await self.stop_notify()
        draining = self._notify_startup_done
        if draining is not None and not draining.done():
            # Retiring a subscription wakes its waiters immediately, but its
            # ATT/request cleanup must finish before a new info transaction.
            await asyncio.shield(draining)
            await self.start_notify(callback)
            return
        if self._notify_ready is not None:
            await self.start_notify(callback)
            return
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected")
        char = _characteristic(client)
        self._parser.clear()
        self._notify_client, self._notify_char = client, char
        generation = self._notify_generation
        ready: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._notify_ready = ready
        drained: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._notify_startup_done = drained
        ready.add_done_callback(lambda result: None if result.cancelled() else result.exception())

        def notification(sender: BleakGATTCharacteristic, raw: bytearray) -> None:
            if (
                self._notify_generation != generation
                or self.client is not client
                or not client.is_connected
                or self._notify_client is not client
                or self._notify_char is not char
                or sender.handle != char.handle
                or sender.uuid.lower() != LIMOSS_CHAR_UUID
            ):
                return
            try:
                if _characteristic(client) is not char:
                    return
            except ValueError:
                return
            self._notification(sender, raw)

        try:
            await client.start_notify(char, notification)
            await self.refresh_device_info(allow_incomplete_versions=True)
            if (
                self._notify_generation != generation
                or self._notify_ready is not ready
                or self.client is not client
                or not client.is_connected
                or self._notify_client is not client
                or self._notify_char is not char
                or _characteristic(client) is not char
            ):
                raise ConnectionError("App startup notification owner changed")
            if self._coordinator.cancel_command.is_set():
                raise asyncio.CancelledError
            ready.set_result(None)
        except BaseException as error:
            if not ready.done():
                ready.set_exception(error)

            async def cleanup_owner() -> None:
                if self._notify_ready is ready and self._notify_client is client:
                    await self.stop_notify()

            cleanup = asyncio.create_task(cleanup_owner())
            while not cleanup.done():
                try:
                    await asyncio.shield(cleanup)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            try:
                cleanup.result()
            except Exception:
                _LOGGER.debug("Notification cleanup failed after startup error", exc_info=True)
            raise
        finally:
            drained.set_result(None)
            if self._notify_startup_done is drained:
                self._notify_startup_done = None

    def _invalidate_notification_channel(
        self,
    ) -> tuple[BleakClient | None, BleakGATTCharacteristic | None]:
        client, char = self._notify_client, self._notify_char
        self._notify_generation += 1
        self._notify_client, self._notify_char = None, None
        ready, self._notify_ready = self._notify_ready, None
        if ready is not None and not ready.done():
            ready.set_exception(ConnectionError("App notification startup stopped"))
        self._parser.clear()
        pending = self._request_active or (self._request_reply[1] if self._request_reply else None)
        if pending is not None and not pending.done():
            pending.set_exception(
                ConnectionError("App notification channel stopped")
            )
        return client, char

    def on_disconnect(self) -> None:
        self._invalidate_notification_channel()

    async def stop_notify(self) -> None:
        client, char = self._invalidate_notification_channel()
        if client is not None and char is not None and client.is_connected:
            async with asyncio.timeout(2):
                await client.stop_notify(char)

    def _notification(self, sender: BleakGATTCharacteristic, raw: bytearray) -> None:
        self.forward_raw_notification(sender.uuid, bytes(raw))
        for payload in self._parser.feed(bytes(raw)):
            opcode, parameters = payload[0], payload[1:]
            if opcode in (codec.QUERY_HARDWARE, codec.QUERY_SOFTWARE):
                field = "hardware_version" if opcode == codec.QUERY_HARDWARE else "software_version"
                value = codec.version(parameters)
                self._metadata[field] = value
                self._coordinator.save_app_state(self)
                self.forward_controller_state_update(_field_key(field), value)
            elif opcode == codec.QUERY_CAPABILITIES:
                self.capabilities = LimossRemoteCapabilities.from_parameters(parameters)
                self._publish_capabilities()
                # The information phase persists its result once, when it ends.
                if self._progress is not None:
                    self._progress["capabilities"] = asdict(self.capabilities)
                else:
                    self._coordinator.remember_limoss_remote_capabilities(asdict(self.capabilities))
            elif opcode == codec.CALIBRATE:
                self._observed["calibration_result"] = "reply_received"
                self.forward_controller_state_update(
                    _field_key("calibration_result"), "reply_received"
                )
            elif opcode == codec.SERIAL:
                value = str(int.from_bytes(parameters, "big", signed=True))
                self._metadata["serial"] = value
                self._coordinator.save_app_state(self)
                self.forward_controller_state_update(_field_key("serial"), value)
            elif opcode in codec.POSITION_OPCODES:
                position = int.from_bytes(parameters, "big", signed=True)
                self._observed[f"motor_{opcode // 16}_position_raw"] = position
                self.forward_controller_state_update(
                    _field_key(f"motor_{opcode // 16}_position_raw"), position
                )
            if self._request_reply is not None:
                expected, future = self._request_reply
                if expected == opcode and not future.done():
                    future.set_result(parameters)

    def _publish_capabilities(self) -> None:
        if self.capabilities is not None:
            self.forward_controller_state_updates(
                _field_key("key_count")(self.capabilities.key_count),
                _field_key("motor_count")(self.capabilities.system & 15),
                _field_key("configuration")(self.capabilities.configuration),
                _field_key("memory_slots")(self.capabilities.memory_count),
                _field_key("reported_entry")(self.capabilities.reported_product or "unknown"),
            )

    def _publish_metadata(self) -> None:
        for field, value in self._metadata.items():
            self.forward_controller_state_update(_field_key(field), value)

    async def _reply(self, future: asyncio.Future[bytes], timeout: float) -> bytes:
        event_task = asyncio.create_task(self._coordinator.cancel_command.wait())
        try:
            done, _ = await asyncio.wait(
                (future, event_task), timeout=timeout, return_when=asyncio.FIRST_COMPLETED
            )
            if event_task in done:
                raise asyncio.CancelledError
            if future in done:
                return future.result()
            raise _ReplyWaitTimeout("No matching app reply")
        finally:
            event_task.cancel()
            await asyncio.gather(event_task, return_exceptions=True)

    async def _request(
        self, opcode: int, payload: bytes, *, retry_capabilities: bool = False,
        deadline: float | None = None,
    ) -> bytes:
        if self._request_active or self._request_reply is not None:
            raise RuntimeError("Another app information transaction is active")
        future = asyncio.get_running_loop().create_future()
        self._request_active = future
        try:
            while True:
                self._request_reply = None
                # The information budget also bounds lane, pacing and ATT waits.
                async with asyncio.timeout_at(deadline):
                    await self._write(payload, reply=(opcode, future))
                try:
                    wait = 1 if retry_capabilities else 10
                    if deadline is not None:
                        wait = min(wait, max(0, deadline - asyncio.get_running_loop().time()))
                    return await self._reply(future, wait)
                except _ReplyWaitTimeout:
                    if not retry_capabilities or (
                        deadline is not None and asyncio.get_running_loop().time() >= deadline
                    ):
                        raise
        finally:
            self._request_reply = None
            self._request_active = None
            if not future.done():
                future.cancel()
            elif not future.cancelled():
                future.exception()  # Consume a teardown error even if the preceding write failed.

    async def refresh_device_info(self, *, allow_incomplete_versions: bool = False) -> None:
        self._progress = {}
        owner = (self._notify_client, self._notify_char, self._notify_generation)
        try:
            deadline = asyncio.get_running_loop().time() + _INFORMATION_TIMEOUT_SECONDS
            await self._request(
                codec.QUERY_CAPABILITIES,
                codec.query(codec.QUERY_CAPABILITIES),
                retry_capabilities=True,
                deadline=deadline,
            )
            try:
                for opcode in (codec.QUERY_HARDWARE, codec.QUERY_SOFTWARE):
                    if allow_incomplete_versions:
                        task = asyncio.current_task()
                        if self._coordinator.cancel_command.is_set() or (
                            task is not None and task.cancelling()
                        ):
                            raise asyncio.CancelledError
                        client, char, generation = owner
                        if (
                            client is None or not client.is_connected
                            or self.client is not client or self._notify_client is not client
                            or self._notify_char is not char
                            or self._notify_generation != generation
                            or _characteristic(client) is not char
                        ):
                            raise ConnectionError("App notification channel changed")
                        # Admit optional phases only if a legal native write can still start.
                        # Once admitted, lane/pacing/ATT failures remain fatal.
                        if max(
                            asyncio.get_running_loop().time(), self._last_write_started + self._tick
                        ) >= deadline:
                            break
                    await self._request(opcode, codec.query(opcode), deadline=deadline)
            except _ReplyWaitTimeout:
                # The app opens controls on fresh02; version replies are optional metadata.
                if not allow_incomplete_versions:
                    raise
                _LOGGER.debug("Version metadata incomplete within the information budget")
        finally:
            completed, self._progress = self._progress, None
            if completed:
                self._coordinator.remember_limoss_remote_capabilities(completed["capabilities"])

    def _slot(self, slot: int) -> int:
        integer(slot, 1, 8, "Memory slot")
        if slot > self.memory_slot_count:
            raise ValueError("This memory slot is unavailable")
        return slot

    async def program_memory(self, memory_num: int) -> None:
        slot = self._slot(memory_num)
        if not self.supports_memory_programming:
            raise ValueError("The bed has not reported its motors yet. Reconnect it and try again")
        assert self.capabilities is not None
        count = self.capabilities.effective_motor_count(self.product_selection)
        positions: list[tuple[int, int]] = []
        async with asyncio.timeout(10):
            for motor in range(count):
                query = codec.ask_position(motor + 1)
                raw = await self._request(query[0], query)
                positions.append((motor, int.from_bytes(raw, "big", signed=True)))
        self.memories.save(slot, tuple(positions))
        self._coordinator.save_app_state(self)

    async def rename_memory(self, memory_num: int, name: str) -> None:
        self._slot(memory_num)
        if not isinstance(name, str):
            raise ValueError("Memory name must be a string")
        self.memories.rename(memory_num, name)
        self._coordinator.save_app_state(self)
        self.forward_controller_state_update(LIMOSS_REMOTE_MEMORY_NAMES, self.memory_slot_names)

    async def _release(self, *, calibration: bool = False) -> None:
        burst = self.profile.stop
        if calibration:
            assert self.profile.calibration is not None
            assert self.profile.calibration.release is not None
            burst = self.profile.calibration.release
        payload = codec.release(burst.opcode, self.reverse_motors)

        async def cleanup() -> None:
            error: Exception | None = None
            packets = tuple(
                self._construct(payload, asyncio.Event()) for _ in range(burst.frames)
            )
            for packet in packets:
                try:
                    async with asyncio.timeout(2):
                        await self._send(packet, asyncio.Event())
                except Exception as failure:
                    error = error or failure
            if error is not None:
                raise error

        task = asyncio.create_task(cleanup())
        interrupted = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                interrupted = True
        task.result()
        if interrupted:
            raise asyncio.CancelledError

    async def _cleanup(self, *, calibration: bool = False) -> None:
        original = sys.exception()
        try:
            await self._release(calibration=calibration)
        except Exception as err:
            if original is None:
                raise
            note_release_failed(err)
            _LOGGER.debug("Release failed after an earlier command error", exc_info=True)

    async def stop_all(self) -> None:
        await self._release()

    async def _held(
        self,
        payloads: tuple[bytes, ...],
        duration_ms: int,
        *,
        interval: float,
        initial_delay: float = 0,
        calibration: bool = False,
    ) -> None:
        integer(duration_ms, 1, 60000, "Hold duration")
        if self._coordinator.cancel_command.is_set():
            return
        timer = asyncio.timeout(duration_ms / 1000)
        attempted = False
        try:
            async with timer:
                if initial_delay:
                    await self._sleep(initial_delay)
                while True:
                    started = asyncio.get_running_loop().time()
                    packets = tuple(self._construct(payload) for payload in payloads)
                    attempted = True
                    for packet in packets:
                        await self._send(packet)
                    await self._sleep(
                        max(0, started + interval - asyncio.get_running_loop().time())
                    )
        except TimeoutError:
            if not timer.expired():
                raise
        finally:
            if attempted:
                await self._cleanup(calibration=calibration)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise ValueError("This remote does not offer that control")
        await self._held(
            (codec.flagged(REMOTE_CHANNELS[control], self.reverse_motors),),
            duration_ms,
            interval=self._tick,
            initial_delay=self._tick,
        )

    async def preset_memory(self, memory_num: int) -> None:
        await self.hold_memory(memory_num, 1000)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        await self.hold_memory(slot, hold_ms)

    async def hold_memory(self, memory_num: int, duration_ms: int) -> None:
        self.validate_memory_recall(memory_num)
        memory = self.memories.slots[memory_num]
        assert self.capabilities is not None
        count = self.capabilities.effective_motor_count(self.product_selection)
        # The source recalls present rows; retained sparse memories are valid.
        payloads = tuple(
            codec.set_position(motor + 1, value) for motor, value in memory.positions if motor < count
        )
        await self._held(payloads, duration_ms, interval=self.profile.recall_ms / 1000)

    def validate_memory_recall(self, memory_num: int) -> None:
        slot = self._slot(memory_num)
        if not self.supports_memory_presets:
            raise ValueError("The bed has not reported its motors yet. Reconnect it and try again")
        memory = self.memories.slots.get(slot)
        if memory is None or not any(motor == 0 for motor, _ in memory.positions):
            raise ValueError("Save this memory position before recalling it")
        assert self.capabilities is not None
        count = self.capabilities.effective_motor_count(self.product_selection)
        if any(motor >= count for motor, _ in memory.positions):
            raise ValueError("This memory position was saved with a different motor setup. Save it again first")

    async def hold_calibration(self, duration_ms: int, *, confirmed: bool) -> None:
        if confirmed is not True or self.memory_slot_count == 0:
            raise ValueError("Calibration needs explicit confirmation and a memory-capable profile")
        calibration = self.profile.calibration
        assert calibration is not None and calibration.refresh_ms is not None
        await self._held(
            (codec.flagged(codec.CALIBRATE, self.reverse_motors),),
            duration_ms,
            interval=calibration.refresh_ms / 1000,
            calibration=True,
        )

    async def _feature_off(self, opcode: int) -> None:
        packets = tuple(
            self._construct(codec.body(opcode)) for _ in range(self.profile.feature_off_frames)
        )
        for packet in packets:
            await self._send(packet)

    async def set_optional_features(
        self, underbed_light: bool, massage: bool, *, persist: bool = True
    ) -> None:
        validate_limoss_remote_profile(
            self.product_selection, underbed_light, massage, self.reverse_motors, self.theme
        )
        if self.underbed_light and not underbed_light:
            await self._feature_off(codec.LIGHT_OFF)
        if self.massage and not massage:
            await self._feature_off(codec.MASSAGE_OFF)
        self.underbed_light, self.massage = underbed_light, massage
        if persist:
            self._coordinator.remember_limoss_remote_features(underbed_light, massage)

    async def execute_app_action(self, action: str) -> None:
        if action in self.held_control_options:
            await self.hold_control(action, 1000)
        elif action == "refresh_info":
            await self.refresh_device_info()
        elif action == "light_off" and self.underbed_light:
            await self._feature_off(codec.LIGHT_OFF)
        elif action == "massage_off" and self.massage:
            await self._feature_off(codec.MASSAGE_OFF)
        else:
            raise ValueError("Action is unavailable in this profile")

    async def read_positions(self, motor_count: int = 2) -> None:
        # Save gates matching replies at query emission; there is no idle telemetry poll.
        return

    async def preset_flat(self) -> None:
        raise ValueError("There is no flat preset in this app")

    async def move_head_up(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_head_down(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_back_up(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_back_down(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_legs_up(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_legs_down(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_feet_up(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_feet_down(self) -> None:
        raise ValueError("Use this remote's own channel controls instead")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_feet_stop(self) -> None:
        await self.stop_all()


def require_app_route(client: BleakClient) -> None:
    """Raise unless the link has the app's service and notifying command characteristic.

    The controller's own lookup, so a guided change requires what the runtime does.
    """
    _characteristic(client)


async def build_controller(ctx: BuildContext) -> LimossRemoteController:
    """Build the controller from the stored setup and cached capabilities."""
    from .remote_state import get_limoss_remote_session, validate_limoss_remote_state

    coordinator = ctx.coordinator
    data = ctx.data
    state = validate_limoss_remote_state(data.get(CONF_LIMOSS_REMOTE_STATE, {}))
    cached = state.get("capabilities")
    reverse = tuple(data.get(key, False) for key in CONF_REVERSE_MOTORS)
    return LimossRemoteController(
        coordinator,
        product=data.get(CONF_PRODUCT_TYPE),
        underbed_light=data.get(CONF_HAS_LIGHT, False),
        massage=data.get(CONF_HAS_MASSAGE, False),
        theme=data.get(CONF_LIMOSS_REMOTE_THEME),
        reverse_motors=(reverse[0], reverse[1], reverse[2], reverse[3]),
        cached_capabilities=(
            LimossRemoteCapabilities(**cached) if isinstance(cached, dict) else None
        ),
        session=get_limoss_remote_session(coordinator.hass, coordinator.address),
    )
