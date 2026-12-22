"""Authenticated Sleeptracker processor control, separate from UART bases."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Literal

from ...card import (
    CARD_CLIMATE,
    CARD_LIGHT_TOGGLE,
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_PRESET_SAVE,
    CARD_UTILITY,
    CardPlacement,
)
from ...const import (
    CONF_PRODUCT_TYPE,
    CONF_SLEEPTRACKER_FOUNDATION,
    CONF_SLEEPTRACKER_PROCESSOR_TYPE,
    CONF_SLEEPTRACKER_RESTRICTED,
    CONF_SLEEPTRACKER_SNAPSHOT_SIDE,
    CONF_SLEEPTRACKER_UNIT,
)
from ...controller_state import StateKey, StateUpdate
from ..base import BedController
from ..builder import BuildContext
from ..cancellation import settled as settle_cancellation
from ..catalog_buttons import as_save
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
    MotorControlSpec,
    PositionNumberSpec,
)
from . import protocol as p

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

REPLY_TIMEOUT = 60.0
# STOP waits for a command's own release. Past this, a new link serves it sooner.
RELEASE_TIMEOUT = 10.0
# The processor reports positions only when asked (#1668), so a target move
# reads status until the motor settles. Home Assistant timing, not the app's.
SEEK_POLL_SECONDS = 2.0
SEEK_TIMEOUT_SECONDS = 120.0


@dataclass(slots=True)
class SleeptrackerWaveSettings:
    """Local builder choices shared by offline and connected controllers."""

    frequency: int = 52
    minutes: int = 30


SPEAKER_SYNC: Final = StateKey[bool | None]("sleeptracker_speaker_sync")
"""SoundScape mode, as the processor's single snapshot reports it."""


def _controller(controller: BedController) -> SleeptrackerController:
    if not isinstance(controller, SleeptrackerController):
        raise TypeError("Sleeptracker control requires the Sleeptracker processor")
    return controller


def _request_button(
    key: str, name: str, request: p.Request, card: CardPlacement = CARD_UTILITY
) -> ControllerButtonSpec:
    async def press(controller: BedController) -> None:
        await _controller(controller).async_execute_sleeptracker_request(request)

    save = card is CARD_PRESET_SAVE
    # Saving overwrites the stored preset, so the card asks first.
    return ControllerButtonSpec(
        key, name, press, translation_key=key, requires_confirmation=save, card=card
    )


def _axis_command(axis: p.Axis, action: str) -> MotorCommandCallable:
    async def execute(controller: BedController) -> None:
        selected = _controller(controller)
        if action == "stop":
            await selected._release(axis)
        else:
            await selected._move(axis, action)

    return execute


# Fields select and number entities read; the rest are diagnostic JSON.
_OPTION_FIELDS: Final = frozenset(
    {
        "wave_frequency",
        "massage_head_level",
        "massage_foot_level",
        "massage_pattern_option",
        *(side + suffix for side in ("left", "right") for suffix in ("_mode", "_curve")),
    }
)
_NUMBER_FIELDS: Final = frozenset(
    {"wave_minutes", "left_level", "right_level"}
    | {axis + "_pulse_count" for axis in ("head", "foot", "lumbar")}
)


def _option_key(field: str) -> StateKey[str | None]:
    return StateKey[str | None]("sleeptracker_" + field)


def _number_key(field: str) -> StateKey[int | None]:
    return StateKey[int | None]("sleeptracker_" + field)


def _field_key(field: str) -> StateKey[p.Json]:
    return StateKey[p.Json]("sleeptracker_" + field)


def _state_update(field: str, value: p.Json) -> StateUpdate:
    if field in _OPTION_FIELDS:
        return _option_key(field)(value if isinstance(value, str) else None)
    if field in _NUMBER_FIELDS:
        number = value if isinstance(value, int) and not isinstance(value, bool) else None
        return _number_key(field)(number)
    return _field_key(field)(value)


class SleeptrackerController(BedController):
    """One physical processor, one serialized request/reply session."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        model: str,
        unit_number: int = 0,
        snapshot_side: int = 0,
        restricted: bool = False,
        processor_type: int = 0,
        manufacturer_data: Mapping[int, bytes] | None = None,
        foundation: str = "Unspecified",
        wave_settings: SleeptrackerWaveSettings | None = None,
    ) -> None:
        super().__init__(coordinator)
        if (
            model not in p.MODELS
            or type(unit_number) is not int
            or not -(2**31) <= unit_number < 2**31
            or (restricted and unit_number != 0)
            or foundation not in p.FOUNDATIONS
            or type(snapshot_side) is not int
            or snapshot_side not in range(4)
            or type(processor_type) is not int
            or not -(2**31) <= processor_type < 2**31
            or type(restricted) is not bool
        ):
            raise ValueError("Select a Sleeptracker app layout and processor unit/snapshot side")
        self._model = p.MODELS[model]
        self._unit = unit_number
        self._snapshot_side = snapshot_side
        self._restricted = restricted
        self._processor_type = processor_type
        self._foundation = foundation
        self._characteristics: dict[str, BleakGATTCharacteristic] = {}
        self._subscribed: list[BleakGATTCharacteristic] = []
        self._session_client: BleakClient | None = None
        self._generation = 0
        self._token: str | None = None
        self._ready = False
        self._tainted = False
        self._transaction_lock = asyncio.Lock()
        self._pending: dict[str, asyncio.Future[bytes]] = {}
        self._buffers: dict[str, p.Reassembler] = {}
        self._reads: dict[str, asyncio.Task[None]] = {}
        # Frames notified while a read is in flight on their channel. BlueZ
        # reports a read's value as a notification too, before the read returns.
        self._reading: dict[str, list[bytes]] = {}
        self._state: dict[str, p.Json] = {}
        self._wave_settings = wave_settings or SleeptrackerWaveSettings()
        self._advertisement_metadata = p.manufacturer_metadata(
            manufacturer_data or {}, coordinator.address
        )
        self._metadata: dict[str, p.Json] = dict(self._advertisement_metadata)

    @property
    def control_characteristic_uuid(self) -> str:
        return p.CONTROL_UUID

    @property
    def supports_single_address_pairing(self) -> bool:
        # The artifact does not prove how unitNumber maps to physical halves.
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def persisted_app_state_key(self) -> str:
        return str(self._model.id)

    @property
    def persisted_app_state(self) -> dict[str, int]:
        return {
            "wave_frequency": self._wave_settings.frequency,
            "wave_minutes": self._wave_settings.minutes,
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        frequency = state.get("wave_frequency", 52)
        minutes = state.get("wave_minutes", 30)
        if (
            set(state) - {"wave_frequency", "wave_minutes"}
            or type(frequency) is not int
            or frequency not in p.FREQUENCIES
            or type(minutes) is not int
            or minutes not in range(5, 106, 5)
        ):
            raise ValueError("Invalid saved Sleeptracker wave settings")
        self._wave_settings.frequency = frequency
        self._wave_settings.minutes = minutes
        self._publish()

    def _choose_wave_frequency(self, option: str) -> None:
        frequency = int(option)
        if frequency not in p.FREQUENCIES:
            raise ValueError("Unsupported wave frequency")
        self._wave_settings.frequency = frequency
        self._coordinator.save_app_state(self)
        self._publish()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "transport": "sleeptracker_framed_json",
            "layout_id": self._model.id,
            "unit_number": self._unit,
            "snapshot_side": self._snapshot_side,
            "foundation": self._foundation,
            "restricted": self._restricted,
            "session_ready": self._ready,
            "authenticated": self._token is not None,
            **self._metadata,
        }

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object]:
        return {"hex": "**REDACTED**", "length": len(command)}

    def _publish(self) -> None:
        # Each connection gets a fresh controller. Derive only what this session
        # knows, so values published by an earlier session are not reset.
        for side in ("left", "right"):
            level = self._state.get(side + "_level")
            heating = self._state.get(side + "_heating")
            if level is not None and heating is not None:
                self._state[side + "_mode"] = "off" if level == 0 else "heat" if heating else "cool"
            constant = self._state.get(side + "_commanded_constant")
            if constant is not None:
                self._state[side + "_curve"] = "constant" if constant else "curve"
        values = dict(self._state)
        # HA select options are strings; retain the numeric builder setting locally.
        values["wave_frequency"] = str(self._wave_settings.frequency)
        values["wave_minutes"] = self._wave_settings.minutes
        self.forward_controller_state_updates(
            *(_state_update(field, value) for field, value in values.items())
        )

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Sleeptracker processor is disconnected")
        if client is self._session_client:
            return
        service = next(
            (
                found
                for uuid in p.SERVICES
                if (found := client.services.get_service(uuid)) is not None
            ),
            None,
        )
        if service is None:
            raise ConnectionError(
                "Sleeptracker processor service is absent; select its processor, not a UART base"
            )
        characteristics = {char.uuid.lower(): char for char in service.characteristics}
        required = (
            (p.HELLO_UUID, p.CONTROL_UUID)
            if self._restricted
            else (p.HELLO_UUID, p.AUTH_UUID, p.CONTROL_UUID)
        )
        if any(uuid not in characteristics for uuid in required):
            raise ConnectionError("Selected service lacks the Sleeptracker hello/auth/control path")
        self._session_client = client
        self._characteristics = characteristics
        self._generation += 1

    def _current(self) -> BleakClient:
        client = self.client
        if client is None or client is not self._session_client or not client.is_connected:
            raise ConnectionError("Sleeptracker session ended")
        return client

    def _accept(self, uuid: str, data: bytes) -> None:
        # Raw chunks can carry authentication challenges or tokens. Forward only
        # byte counts to capture callbacks, with no raw logging.
        if self._raw_notify_callback is not None:
            self._raw_notify_callback(uuid, bytes(len(data)))
        if uuid not in self._pending and (uuid != p.CONTROL_UUID or not self._ready):
            return
        buffer = self._buffers.setdefault(uuid, p.Reassembler())
        try:
            result = buffer.feed(data)
        except ValueError as err:
            if (future := self._pending.get(uuid)) is not None and not future.done():
                future.set_exception(err)
            return
        if result is not None:
            if (future := self._pending.get(uuid)) is not None and not future.done():
                future.set_result(result)
            elif uuid == p.CONTROL_UUID and self._ready:
                with suppress(ValueError):
                    self._update_status(p.json_object(result))
        elif uuid not in self._reads:
            generation = self._generation
            self._reads[uuid] = self._coordinator.hass.async_create_task(
                self._continue_read(uuid, generation), eager_start=False
            )

    async def _read(self, uuid: str) -> None:
        generation = self._generation
        async with self._ble_lock:
            if generation != self._generation:
                return
            client = self._current()
            self._reading[uuid] = []
            try:
                data = bytes(await client.read_gatt_char(self._characteristics[uuid]))
            finally:
                notified = self._reading.pop(uuid)
        if (
            data not in notified
            and generation == self._generation
            and self.client is client
            and client.is_connected
        ):
            self._accept(uuid, data)

    async def _continue_read(self, uuid: str, generation: int) -> None:
        try:
            async with asyncio.timeout(REPLY_TIMEOUT):
                while generation == self._generation and self._buffers[uuid].buffer is not None:
                    await self._read(uuid)
        except (Exception, asyncio.CancelledError) as err:
            future = self._pending.get(uuid) if generation == self._generation else None
            if future is not None and not future.done():
                future.set_exception(
                    ConnectionError("Sleeptracker continuation ended")
                    if isinstance(err, asyncio.CancelledError)
                    else err
                )
        finally:
            if generation == self._generation:
                self._reads.pop(uuid, None)

    async def _write(self, uuid: str, payload: bytes, *, fast: bool, cancel: asyncio.Event) -> None:
        char = self._characteristics[uuid]
        response = not (fast and "write-without-response" in char.properties)
        # ATT write payload is MTU - 3, with another two bytes for this header.
        limit = min(500, max(1, self._current().mtu_size - 5))
        if not response:
            limit = min(limit, max(1, char.max_write_without_response_size - 2))
        for frame in p.frames(payload, limit):
            if cancel.is_set():
                raise asyncio.CancelledError
            await self._write_gatt_with_retry(
                uuid, frame, cancel_event=cancel, response=response, characteristic=char
            )
            if cancel.is_set():
                raise asyncio.CancelledError

    async def _exchange(
        self,
        uuid: str,
        payload: bytes | None = None,
        *,
        fast: bool = False,
        cancel: asyncio.Event | None = None,
    ) -> dict[str, p.Json]:
        effective_cancel = cancel if cancel is not None else self._coordinator.cancel_command
        async with self._transaction_lock:
            self._current()
            if effective_cancel.is_set():
                raise asyncio.CancelledError
            future: asyncio.Future[bytes] = asyncio.get_running_loop().create_future()
            self._pending[uuid] = future
            self._buffers[uuid] = p.Reassembler()
            cancelled = asyncio.create_task(effective_cancel.wait())
            try:
                async with asyncio.timeout(REPLY_TIMEOUT):
                    if payload is None:
                        await self._read(uuid)
                    else:
                        await self._write(uuid, payload, fast=fast, cancel=effective_cancel)
                    done, _ = await asyncio.wait(
                        (future, cancelled), return_when=asyncio.FIRST_COMPLETED
                    )
                    if cancelled in done:
                        raise asyncio.CancelledError
                    return p.json_object(future.result())
            except BaseException:
                # A late reply has no request ID. Never reuse that session for
                # another command after cancellation, malformed data or timeout.
                self._tainted = True
                raise
            finally:
                cancelled.cancel()
                with suppress(asyncio.CancelledError):
                    await cancelled
                self._pending.pop(uuid, None)
                if not future.done():
                    future.cancel()
                elif not future.cancelled():
                    future.exception()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._ready and not self._tainted and self.client is self._session_client:
            self._notify_callback = callback
            return
        await self.async_discover_capabilities()
        client = self._current()
        generation = self._generation
        self._notify_callback = callback
        try:
            for uuid in (p.HELLO_UUID, p.AUTH_UUID, p.CONTROL_UUID):
                if (char := self._characteristics.get(uuid)) is None:
                    continue

                def receive(
                    sender: BleakGATTCharacteristic, data: bytearray, channel: str = uuid
                ) -> None:
                    if (
                        generation == self._generation
                        and self.client is client
                        and client.is_connected
                    ):
                        frame = bytes(data)
                        if (notified := self._reading.get(channel)) is not None:
                            notified.append(frame)
                        self._accept(channel, frame)

                if "notify" in char.properties or "indicate" in char.properties:
                    await client.start_notify(char, receive)
                    self._subscribed.append(char)
            hello = await self._exchange(p.HELLO_UUID)
            self._parse_hello(hello)
            if not self._restricted:
                challenge = hello.get("authCode", "")
                if not isinstance(challenge, str):
                    raise ValueError("Sleeptracker auth challenge must be text")
                mac = p.hello_mac(hello)
                self._metadata["auth_identifier_source"] = "hello" if mac else "configured_address"
                payload = await self._coordinator.hass.async_add_executor_job(
                    p.authentication, mac or self._coordinator.address, challenge
                )
                self._token = p.session_token(await self._exchange(p.AUTH_UUID, payload))
            self._update_status(
                await self._exchange(
                    p.CONTROL_UUID, p.envelope(None, self._token, operation="motor-status")
                )
            )
            if p.FIRMWARE_UUID in self._characteristics:
                with suppress(Exception):
                    async with asyncio.timeout(REPLY_TIMEOUT), self._ble_lock:
                        firmware = bytes(
                            await client.read_gatt_char(self._characteristics[p.FIRMWARE_UUID])
                        ).decode(errors="replace")
                    self._metadata["firmware_revision"] = firmware[:128]
            self._current()
            self._ready = True
            self._publish()
        except BaseException:
            await self.stop_notify()
            if client.is_connected:
                await client.disconnect()
            raise

    def _parse_hello(self, hello: dict[str, p.Json]) -> None:
        # A whitelist prevents new firmware fields from leaking credentials.
        for key in (
            "FSPVersion",
            "Hardware",
            "SensorBoardFirmware",
            "product",
            "productModel",
            "productFeatures",
            "SystemType",
        ):
            if key in hello:
                self._metadata[key] = hello[key]
        capabilities = p.child(hello, "motorMeta").get("capabilities", [])
        if (
            isinstance(capabilities, list)
            and capabilities
            and isinstance(first := capabilities[0], dict)
        ):
            model = first.get("controllerModel")
            if isinstance(model, str):
                self._metadata["hello_controller_model"] = model
                self._metadata["hello_layout_alias"] = p.HELLO_MODELS.get(model)
        for side in ("left", "right"):
            sensor = p.child(hello, side + "Sensor")
            for key in ("motors_bitfield", "massagers_bitfield", "sample_range", "status"):
                if key in sensor:
                    self._metadata[side + "_sensor_" + key] = sensor[key]
        left = p.child(hello, "leftSensor")
        right = p.child(hello, "rightSensor")
        if left and right:
            left_connected = str(left.get("status", "")).lower() == "connected"
            right_connected = str(right.get("status", "")).lower() == "connected"
            special = str(hello.get("product", "")).lower() == "sleeptracker" or p.boolean(
                hello.get("FailsafeMode")
            )
            self._metadata["connected_sensor_count"] = int(left_connected) + int(right_connected)
            self._metadata["setup_connected_sensor_count"] = int(left_connected) + (
                int(right_connected) if not (special and not left_connected) else 0
            )
        self._state["layout"] = self._model.label
        self._state["metadata"] = dict(self._metadata)

    def _update_status(self, value: dict[str, p.Json]) -> None:
        # A result envelope may carry the motor status under details. The app
        # cannot consume non-object details either; it is the processor's refusal.
        if (details := value.get("details")) is not None and not isinstance(details, dict):
            unauthenticated = not self._restricted and self._token is None
            raise ValueError(
                "Sleeptracker processor rejected the request"
                + (" after authentication returned no session token" if unauthenticated else "")
                + f": {p.rejection(details)}"
            )
        details = p.child(value, "details")
        body = details if details else value
        _LOGGER.debug("Sleeptracker %s reply: %s", self._coordinator.address, p.reply_shape(body))
        running = p.wind_down_running(details)
        try:
            self._state = p.status(body, self._snapshot_side, self._state)
        except p.RemoteSnapshotError:
            if not self._model.premium or running is None:
                raise
            # Wind Down ignores later scalar entries. Preserve the last remote
            # and climate state when that independent consumer cannot parse them.
        if running is not None:
            self._state["wind_down_running"] = running
        invariants = p.child(body, "body").get("invariants", [])
        if isinstance(invariants, list):
            for item in invariants:
                if isinstance(item, dict) and item.get("type") == "controller":
                    self._metadata["reported_controller_model"] = item.get("model", "NONE")
                    self._metadata["reported_controller_version"] = item.get("version")
                    thresholds = {18: 66, 19: 83, 20: 97, 21: 113}
                    version = p.integer(item.get("version"))
                    required = thresholds.get(self._model.id, 0)
                    self._metadata["app_firmware_threshold"] = required
                    self._metadata["app_firmware_below_threshold"] = 0 < version < required
                    self._metadata["layout_matches_report"] = (
                        item.get("model", "NONE") == self._model.controller_model
                    )
                    break
        self._state["metadata"] = dict(self._metadata)
        self._publish()

    def on_disconnect(self) -> None:
        self._generation += 1
        self._ready = False
        self._tainted = False
        self._token = None
        self._session_client = None
        self._subscribed.clear()
        self._characteristics.clear()
        for future in self._pending.values():
            if not future.done():
                future.set_exception(ConnectionError("Sleeptracker disconnected"))
        for task in self._reads.values():
            task.cancel()
        self._reads.clear()
        self._buffers.clear()
        # Keep the last reported state: the processor drops the link shortly
        # after each command, and the next session's status replaces it.
        self._metadata = dict(self._advertisement_metadata)

    async def stop_notify(self) -> None:
        client = self._session_client
        subscribed = tuple(self._subscribed)
        self.on_disconnect()
        if client is not None and client.is_connected:
            for char in subscribed:
                with suppress(Exception):
                    await client.stop_notify(char)

    async def _release(self, axis: p.Axis | None = None, *, massage_only: bool = False) -> None:
        if self._session_client is None or self.client is None or not self.client.is_connected:
            return
        payload = (
            p.movement(axis, "stop", self._unit, self._token)
            if axis is not None
            else p.stop(self._unit, self._token, all_features=not massage_only)
        )
        try:
            if self._tainted:
                # A cancelled request may still reply. Deliver cleanup without
                # accepting its reply, then end the ambiguous session.
                async with self._transaction_lock:
                    await self._write(p.CONTROL_UUID, payload, fast=True, cancel=asyncio.Event())
            else:
                reply = await self._exchange(
                    p.CONTROL_UUID, payload, fast=True, cancel=asyncio.Event()
                )
                self._update_status(reply)
        except BaseException:
            self._tainted = True
            raise
        finally:
            if self._tainted and self.client is not None:
                await self.client.disconnect()

    async def _finish_release(self, axis: p.Axis | None = None) -> None:
        """Send a command's own release in full, even when STOP cancels the command.

        A release is many frames. STOP can wake the command, which starts one, and
        cancel it a moment later. STOP then waits for it, so a dead link must not
        hold it up.
        """

        async def release() -> None:
            async with asyncio.timeout(RELEASE_TIMEOUT):
                await self._release(axis)

        await settle_cancellation(release())

    async def _control(
        self, payload: bytes, *, fast: bool = False, cancel: asyncio.Event | None = None
    ) -> None:
        if not self._ready or self._tainted:
            raise ConnectionError("Sleeptracker session is not ready")
        try:
            result = await self._exchange(p.CONTROL_UUID, payload, fast=fast, cancel=cancel)
            self._update_status(result)
        except BaseException:
            self._tainted = True
            await self._finish_release()
            raise

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # Public BedController entry point; each request is one transaction.
        if cancel_event is not None and cancel_event.is_set():
            return
        await self._control(command, cancel=cancel_event)

    async def read_positions(self, motor_count: int = 2) -> None:
        await self._control(p.envelope(None, self._token, operation="motor-status"))

    async def async_refresh_diagnostics(self) -> None:
        await self.read_positions()

    async def _move(self, axis: p.Axis, action: str) -> None:
        if axis == "lumbar" and not self._model.lumbar:
            raise ValueError("This bed model has no lumbar control")
        if not self._ready:
            raise ConnectionError("Sleeptracker session is not ready")
        count, planning_delay = self.motor_pulse_settings()
        # HA bounds a button/timed hold; this is not a BLE refresh interval.
        loop = asyncio.get_running_loop()
        budget = count * planning_delay / 1000
        hold_end = loop.time() + budget
        # Increments start only before hold_end. The last one may still await
        # its reply for one more budget: abandoning it would leave a reply with
        # no request ID, so the session could not acknowledge the axis stop and
        # would have to disconnect after every hold.
        bound = asyncio.timeout_at(hold_end + budget)
        try:
            async with bound:
                while not self._coordinator.cancel_command.is_set() and loop.time() < hold_end:
                    self._update_status(
                        await self._exchange(
                            p.CONTROL_UUID,
                            p.movement(axis, action, self._unit, self._token),
                            fast=True,
                        )
                    )
        except TimeoutError:
            # The abandoned exchange tainted the session; release closes it.
            if not bound.expired():
                self._tainted = True
                raise
        except BaseException:
            self._tainted = True
            raise
        finally:
            await self._finish_release(axis)

    async def _seek(self, axis: p.Axis, count: int) -> None:
        """Send an absolute target, then read status until the motor stops.

        A command sent mid-move ends the move and is itself ignored (#1668),
        so the move holds the command lane until it settles.
        """
        await self._control(
            p.seek(axis, count, self._unit, None if self._restricted else self._token)
        )
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SEEK_TIMEOUT_SECONDS
        previous = None
        settled = False
        try:
            while (remaining := deadline - loop.time()) > 0:
                with suppress(TimeoutError):
                    await asyncio.wait_for(cancel.wait(), min(SEEK_POLL_SECONDS, remaining))
                if cancel.is_set() or (remaining := deadline - loop.time()) <= 0:
                    break
                try:
                    async with asyncio.timeout(remaining):
                        await self.read_positions()
                except TimeoutError:
                    break
                current = self._state.get(axis + "_pulse_count")
                # An unchanged reading means the motor stopped short, e.g. at its end limit.
                if current in (count, previous):
                    settled = True
                    break
                previous = current
        finally:
            # STOP, another command, cancellation or the deadline ended the wait
            # while the motor may still travel. Stop it so the next command is
            # not ignored.
            if not settled:
                await self._finish_release()

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def has_lumbar_support(self) -> bool:
        return self._model.lumbar

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                "back" if axis == "head" else "legs" if axis == "foot" else axis,
                "back" if axis == "head" else "legs" if axis == "foot" else axis,
                _axis_command(axis, "up"),
                _axis_command(axis, "down"),
                _axis_command(axis, "stop"),
            )
            for axis in self._model.axes
        )

    async def move_head_up(self) -> None:
        await self._move("head", "up")

    async def move_head_down(self) -> None:
        await self._move("head", "down")

    async def move_head_stop(self) -> None:
        await self._release("head")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_back_stop = move_head_stop

    async def move_legs_up(self) -> None:
        await self._move("foot", "up")

    async def move_legs_down(self) -> None:
        await self._move("foot", "down")

    async def move_legs_stop(self) -> None:
        await self._release("foot")

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_feet_stop = move_legs_stop

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar", "up")

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar", "down")

    async def move_lumbar_stop(self) -> None:
        await self._release("lumbar")

    async def stop_all(self) -> None:
        await self._release()

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return self._model.extra_presets

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2 if self._model.extra_presets and self._model.id != 0 else 1

    @property
    def supports_memory_programming(self) -> bool:
        return self._processor_type not in (5, 6, 7)

    async def preset_flat(self) -> None:
        await self.async_execute_sleeptracker_request(p.Request("preset"))

    async def preset_zero_g(self) -> None:
        await self.async_execute_sleeptracker_request(p.Request("preset", preset="zero_g"))

    async def preset_anti_snore(self) -> None:
        await self.async_execute_sleeptracker_request(p.Request("preset", preset="anti_snore"))

    async def preset_tv(self) -> None:
        await self.async_execute_sleeptracker_request(p.Request("preset", preset="tv_pc"))

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.async_execute_sleeptracker_request(
            p.Request("preset", preset="user_favorite" if memory_num == 1 else "favorite_2")
        )

    async def program_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.async_execute_sleeptracker_request(
            p.Request(
                "preset", preset="user_favorite" if memory_num == 1 else "favorite_2", save=True
            )
        )

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self._model.zones

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self._model.zones

    async def massage_head_toggle(self) -> None:
        await self.async_execute_sleeptracker_request(p.Request("massage", massage_action="head"))

    async def massage_foot_toggle(self) -> None:
        await self.async_execute_sleeptracker_request(p.Request("massage", massage_action="foot"))

    async def massage_mode_step(self) -> None:
        await self.async_execute_sleeptracker_request(
            p.Request("massage", massage_action="pattern")
        )

    async def massage_off(self) -> None:
        await self._release(massage_only=True)

    async def _step_massage_to(
        self, key: str, option: str, action: Literal["head", "foot", "pattern"]
    ) -> None:
        """Step to a reported choice, or stop massage for pattern Off.

        Strength and pattern each cycle through four states, so three steps
        reach any of them.
        """
        if action == "pattern" and option == "off":
            # The proven massage-domain stop avoids cycling through active patterns.
            await self.massage_off()
            return
        for _ in range(3):
            current = self._state.get(key)
            if current == option:
                return
            if current is None:
                raise ValueError("The Sleeptracker processor has not reported this massage setting")
            await self.async_execute_sleeptracker_request(
                p.Request("massage", massage_action=action)
            )
        if self._state.get(key) != option:
            raise ValueError(f"The Sleeptracker processor did not report {option} after stepping")

    async def lights_toggle(self) -> None:
        await self._control(
            p.light(self._unit, self._token, restricted=self._restricted), fast=True
        )

    @property
    def supports_light_toggle_control(self) -> bool:
        """Use the app action and reported sensor instead of an assumed light."""
        return False

    def validate_sleeptracker_request(self, request: p.Request) -> None:
        p.validate_request(request, self._model)
        if request.kind == "identify" and request.mode == 2 and not self._restricted:
            raise ValueError("This bed cannot be identified from Home Assistant")
        if request.save and not self.supports_memory_programming:
            raise ValueError("This bed model cannot save presets")

    async def async_execute_sleeptracker_request(self, request: p.Request) -> None:
        self.validate_sleeptracker_request(request)
        if request.kind == "preset":
            await self._control(
                p.preset(request.preset, self._unit, self._token, save=request.save),
                fast=not request.save,
            )
        elif request.kind == "climate":
            if request.heating or request.level == 0:
                # Only the app's cooling levels choose constant; heat and off send false.
                request = replace(request, constant=False)
            await self._control(p.fan(request, None if self._restricted else self._token))
            for side in ("left", "right") if request.fan_side == "both" else (request.fan_side,):
                self._state[side + "_commanded_constant"] = request.constant
                self._state[side + "_commanded_timer_seconds"] = 3600 if request.heating else 36000
            self._publish()
        elif request.kind == "wave":
            await self._control(
                p.wave(request, self._unit, None if self._restricted else self._token)
            )
        elif request.kind == "wind_down":
            await self._control(
                p.envelope(
                    {"windDown": {"position": {"side": self._unit}, "mode": request.mode}},
                    self._token,
                )
            )
        elif request.kind == "local_animation":
            await self._control(
                p.local_animation(self._unit, None if self._restricted else self._token)
            )
        elif request.kind == "massage":
            if request.massage_action == "off":
                await self.massage_off()
            else:
                zone = (
                    request.massage_action if request.massage_action in ("head", "foot") else None
                )
                await self._control(
                    p.massage(
                        "step" if zone else request.massage_action,
                        self._unit,
                        self._token,
                        location=zone,
                    )
                )
        else:
            split = request.mode == 1
            try:
                # Split-setup identification is a literal side1 request, not a
                # physical-side mapping or regular authenticated light command.
                for index in range(4):
                    reply = await self._exchange(
                        p.CONTROL_UUID,
                        p.light(
                            1,
                            None,
                            restricted=True,
                            identify=split,
                            off=not split and index % 2 == 1,
                        ),
                    )
                    self._update_status(reply)
                    if not split:
                        continue
                    try:
                        await asyncio.wait_for(self._coordinator.cancel_command.wait(), timeout=1.5)
                    except TimeoutError:
                        continue
                    raise asyncio.CancelledError
            except BaseException:
                self._tainted = True
                raise
            finally:
                if (
                    self._session_client is not None
                    and self.client is not None
                    and self.client.is_connected
                ):
                    try:
                        payload = p.light(1, None, restricted=True, identify=split, off=True)
                        if self._tainted:
                            await self._write(
                                p.CONTROL_UUID, payload, fast=False, cancel=asyncio.Event()
                            )
                        else:
                            await self._exchange(p.CONTROL_UUID, payload, cancel=asyncio.Event())
                    finally:
                        if self._tainted and self.client is not None:
                            await self.client.disconnect()

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            ControllerButtonSpec(
                "sleeptracker_light_toggle",
                "Toggle safety light",
                lambda ctrl: ctrl.lights_toggle(),
                translation_key="sleeptracker_light_toggle",
                card=CARD_LIGHT_TOGGLE,
            ),
            ControllerButtonSpec(
                "sleeptracker_refresh",
                "Refresh bed state",
                lambda ctrl: ctrl.read_positions(),
                translation_key="sleeptracker_refresh",
                cancel_movement=False,
                diagnostic=True,
            ),
            _request_button(
                "sleeptracker_identify", "Identify split light (unit 1)", p.Request("identify")
            ),
        ]
        if self.supports_memory_programming:
            saves = {"zero_g": "zero gravity", "anti_snore": "anti-snore", "tv_pc": "TV position"}
            for name, label in saves.items():
                if name != "tv_pc" or self.supports_preset_tv:
                    buttons.append(
                        as_save(
                            _request_button(
                                "sleeptracker_save_" + name,
                                "Save " + label,
                                p.Request("preset", preset=name, save=True),
                                CARD_PRESET_SAVE,
                            )
                        )
                    )
        if self._restricted:
            buttons.append(
                _request_button(
                    "sleeptracker_identify_local",
                    "Identify local light",
                    p.Request("identify", mode=2),
                )
            )

            async def off(ctrl: BedController) -> None:
                selected = _controller(ctrl)
                await selected._control(
                    p.light(selected._unit, selected._token, restricted=True, off=True), fast=True
                )

            buttons.append(
                ControllerButtonSpec(
                    "sleeptracker_light_off",
                    "Safety light off",
                    off,
                    translation_key="sleeptracker_light_off",
                    card=CARD_LIGHTING,
                )
            )
        if self._model.premium:
            buttons.append(
                _request_button(
                    "sleeptracker_massage_28hz",
                    "28 Hz massage",
                    p.Request("massage", massage_action="28Hz"),
                    CARD_MASSAGE,
                )
            )
            buttons.append(
                _request_button(
                    "sleeptracker_massage_40hz",
                    "40 Hz massage",
                    p.Request("massage", massage_action="40Hz"),
                    CARD_MASSAGE,
                )
            )
            for mode in (1, 2):
                buttons.append(
                    _request_button(
                        f"sleeptracker_wind_down_{mode}",
                        f"Wind down {mode}",
                        p.Request("wind_down", mode=mode),
                        CARD_MASSAGE,
                    )
                )
            buttons.append(
                _request_button(
                    "sleeptracker_local_animation",
                    "Local bed animation",
                    p.Request("local_animation"),
                    CARD_MASSAGE,
                )
            )

            async def wave_start(ctrl: BedController) -> None:
                selected = _controller(ctrl)
                await selected.async_execute_sleeptracker_request(
                    p.Request(
                        "wave",
                        frequency=selected._wave_settings.frequency,
                        minutes=selected._wave_settings.minutes,
                    )
                )

            buttons.append(
                ControllerButtonSpec(
                    "sleeptracker_wave_start",
                    "Start relaxation wave",
                    wave_start,
                    translation_key="sleeptracker_wave_start",
                    card=CARD_MASSAGE,
                )
            )
        return tuple(buttons)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        if self._model.premium:

            async def choose_connected(ctrl: BedController, option: str) -> None:
                _controller(ctrl)._choose_wave_frequency(option)

            specs.append(
                ControllerSelectSpec(
                    "sleeptracker_wave_frequency",
                    "sleeptracker_wave_frequency",
                    _option_key("wave_frequency"),
                    tuple(str(hz) for hz in p.FREQUENCIES),
                    choose_connected,
                    local_select_fn=self._choose_wave_frequency,
                    card=CARD_MASSAGE,
                )
            )
            steps: tuple[tuple[str, tuple[str, ...], Literal["head", "foot", "pattern"]], ...] = (
                ("massage_head_level", ("off", *p.STRENGTH_LEVELS.values()), "head"),
                ("massage_foot_level", ("off", *p.STRENGTH_LEVELS.values()), "foot"),
                ("massage_pattern_option", ("off", *p.PATTERNS.values()), "pattern"),
            )
            for key, options, action in steps:

                async def step_to(
                    ctrl: BedController,
                    option: str,
                    key: str = key,
                    action: Literal["head", "foot", "pattern"] = action,
                ) -> None:
                    await _controller(ctrl)._step_massage_to(key, option, action)

                specs.append(
                    ControllerSelectSpec(
                        "sleeptracker_" + key,
                        "sleeptracker_" + key,
                        _option_key(key),
                        options,
                        step_to,
                        card=CARD_MASSAGE,
                    )
                )
        if self._model.breeze:
            fan_sides: tuple[p.FanSide, ...] = ("left", "right")
            for side in fan_sides:

                async def select_mode(
                    ctrl: BedController, option: str, zone: p.FanSide = side
                ) -> None:
                    selected = _controller(ctrl)
                    level = p.integer(selected._state.get(zone + "_level"), 1)
                    await selected.async_execute_sleeptracker_request(
                        p.Request(
                            "climate",
                            fan_side=zone,
                            heating=option == "heat",
                            level=0 if option == "off" else max(1, level),
                            constant=selected._state.get(zone + "_commanded_constant", True)
                            is True,
                        )
                    )

                specs.append(
                    ControllerSelectSpec(
                        "sleeptracker_" + side + "_mode",
                        "sleeptracker_" + side + "_mode",
                        _option_key(side + "_mode"),
                        ("off", "cool", "heat"),
                        select_mode,
                        card=CARD_CLIMATE,
                    )
                )

                async def select_curve(
                    ctrl: BedController, option: str, zone: p.FanSide = side
                ) -> None:
                    selected = _controller(ctrl)
                    await selected.async_execute_sleeptracker_request(
                        p.Request(
                            "climate",
                            fan_side=zone,
                            heating=selected._state.get(zone + "_heating") is True,
                            level=p.integer(selected._state.get(zone + "_level")),
                            constant=option == "constant",
                        )
                    )

                specs.append(
                    ControllerSelectSpec(
                        "sleeptracker_" + side + "_curve",
                        "sleeptracker_" + side + "_curve",
                        _option_key(side + "_curve"),
                        ("constant", "curve"),
                        select_curve,
                        card=CARD_CLIMATE,
                    )
                )
        return tuple(specs)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs: list[ControllerNumberSpec] = []
        if self._model.premium:

            async def minutes(ctrl: BedController, value: float) -> None:
                selected = _controller(ctrl)
                if value not in range(5, 106, 5):
                    raise ValueError("Wave duration must be 5–105 minutes in steps of 5")
                selected._wave_settings.minutes = int(value)
                selected._coordinator.save_app_state(selected)
                selected._publish()

            specs.append(
                ControllerNumberSpec(
                    "sleeptracker_wave_minutes",
                    "sleeptracker_wave_minutes",
                    _number_key("wave_minutes"),
                    5,
                    105,
                    5,
                    minutes,
                    "min",
                    card=CARD_MASSAGE,
                )
            )
        for axis in self._seek_axes:

            async def seek(ctrl: BedController, value: float, target: p.Axis = axis) -> None:
                await _controller(ctrl)._seek(target, round(value))

            # Shows the last reported count; setting it moves the motor there.
            # A command sent mid-move ends the move and is itself ignored
            # (#1668), so a new target waits for the running one.
            name = "sleeptracker_" + ("back" if axis == "head" else "legs") + "_position"
            specs.append(
                ControllerNumberSpec(
                    name,
                    name,
                    _number_key(axis + "_pulse_count"),
                    0,
                    p.MAX_PULSE_COUNT,
                    1,
                    seek,
                    "pulses",
                    cancel_running=False,
                )
            )
        if self._model.breeze:
            fan_sides: tuple[p.FanSide, ...] = ("left", "right")
            for side in fan_sides:

                async def level(ctrl: BedController, value: float, zone: p.FanSide = side) -> None:
                    selected = _controller(ctrl)
                    if value not in range(4):
                        raise ValueError("ActiveBreeze level must be 0 through 3")
                    await selected.async_execute_sleeptracker_request(
                        p.Request(
                            "climate",
                            fan_side=zone,
                            level=int(value),
                            heating=selected._state.get(zone + "_heating") is True,
                            constant=selected._state.get(zone + "_commanded_constant", True)
                            is True,
                        )
                    )

                specs.append(
                    ControllerNumberSpec(
                        "sleeptracker_" + side + "_level",
                        "sleeptracker_" + side + "_level",
                        _number_key(side + "_level"),
                        0,
                        3,
                        1,
                        level,
                        card=CARD_CLIMATE,
                    )
                )
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        # Massage pattern and strengths are the massage selects' state.
        keys = ["layout"]
        if self._model.breeze:
            keys.extend(side + "_commanded_timer_seconds" for side in ("left", "right"))
        return tuple(
            ControllerStateSensorSpec(
                "sleeptracker_" + key,
                "sleeptracker_" + key,
                _field_key(key),
                "mdi:bed-outline",
                attribute_keys=(_field_key("metadata"),) if key == "layout" else (),
                entity_registry_enabled_default=False,
            )
            for key in keys
        ) + tuple(
            ControllerStateSensorSpec(
                "sleeptracker_" + axis + "_pulse_count",
                "sleeptracker_" + axis + "_pulse_count",
                _number_key(axis + "_pulse_count"),
                "mdi:counter",
                native_unit_of_measurement="pulses",
            )
            for axis in self._model.axes
            if axis not in self._seek_axes
        )

    @property
    def _seek_axes(self) -> tuple[p.Axis, ...]:
        # The app sends pulseCounts only in the premium layouts' video sequence.
        return p.SEEK_AXES if self._model.premium else ()

    async def set_sound_massage(self, on: bool) -> None:
        """Switch SoundScape mode, whose massage follows the audio the base plays."""
        if not self._model.premium:
            raise ValueError("Only ProSmart and ActiveBreeze bed models have sound massage")
        await self._control(p.speaker_sync(on, self._unit, self._token))

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._model.premium:
            return ()

        async def set_on(controller: BedController, on: bool) -> None:
            await _controller(controller).set_sound_massage(on)

        return (
            ControllerSwitchSpec(
                "sleeptracker_sound_massage",
                "sleeptracker_sound_massage",
                set_on,
                SPEAKER_SYNC,
                icon="mdi:speaker-wireless",
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "sleeptracker_light_on",
                "sleeptracker_light_on",
                _field_key("light_on"),
                "mdi:lightbulb",
                entity_registry_enabled_default=True,
                card=CARD_LIGHTING,
            ),
            ControllerStateBinarySensorSpec(
                "sleeptracker_wireless_sync",
                "sleeptracker_wireless_sync",
                _field_key("wireless_sync"),
                "mdi:link-variant",
            ),
        ) + (
            (
                ControllerStateBinarySensorSpec(
                    "sleeptracker_wind_down_running",
                    "sleeptracker_wind_down_running",
                    _field_key("wind_down_running"),
                    "mdi:bed-clock",
                    entity_registry_enabled_default=True,
                    card=CARD_MASSAGE,
                ),
            )
            if self._model.premium
            else ()
        )


async def build_controller(ctx: BuildContext) -> SleeptrackerController:
    """Build the controller for the stored foundation settings."""
    from ...app_session import app_session

    coordinator = ctx.coordinator
    data = ctx.data
    model = data.get(CONF_PRODUCT_TYPE, "unknown")
    return SleeptrackerController(
        coordinator,
        model=model,
        unit_number=data.get(CONF_SLEEPTRACKER_UNIT, 0),
        snapshot_side=data.get(CONF_SLEEPTRACKER_SNAPSHOT_SIDE, 0),
        restricted=data.get(CONF_SLEEPTRACKER_RESTRICTED, False),
        processor_type=data.get(CONF_SLEEPTRACKER_PROCESSOR_TYPE, 0),
        manufacturer_data=ctx.manufacturer_data,
        foundation=data.get(CONF_SLEEPTRACKER_FOUNDATION, "Unspecified"),
        wave_settings=app_session(
            coordinator.hass, coordinator.address, ("sleeptracker", model), SleeptrackerWaveSettings
        ),
    )
