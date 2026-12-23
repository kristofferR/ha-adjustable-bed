"""Session and serialized gestures for Okin N-frame wake-up remotes."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..codec import okin_nframe as codec
from ..command_scheduler import (
    admit_frame,
    current_command_context,
    note_frame_skipped,
    note_frame_written,
)
from ..controller_state import StateKey
from ..profiles.okin_wake import MASSAGE_KEYS
from .entity_specs import PositionNumberSpec
from .lifecycle import ControllerSession
from .okin_handle import OkinHandleController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
NOTIFY_UUID: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"
SERVICE_CHANGED: Final = "00002a05-0000-1000-8000-00805f9b34fb"
MODEL_UUID: Final = "00002a24-0000-1000-8000-00805f9b34fb"
FIRMWARE_UUID: Final = "00002a26-0000-1000-8000-00805f9b34fb"
FIRMWARE: Final = StateKey[str | None]("apex_firmware")


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    changed: BleakGATTCharacteristic | None
    info: tuple[BleakGATTCharacteristic, ...]


def delay_ticks(target: datetime, now: datetime) -> int:
    """Dart truncates whole seconds toward zero before checking the sign."""
    delta = target.astimezone(UTC) - now.astimezone(UTC)
    micros = (delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds
    seconds = abs(micros) // 1000000
    return (-seconds if micros < 0 else seconds) * 10


def validate_massage(duration: int, intensity: int, kind: str) -> None:
    if (
        type(duration) is not int
        or duration not in (10, 20, 30)
        or type(intensity) is not int
        or intensity not in (1, 2, 3)
        or kind not in ("head", "feet", "both", "wave")
    ):
        raise ValueError(
            "Choose 10, 20 or 30 minutes, intensity 1, 2 or 3, and head, feet, both or wave"
        )


def massage_axes(kind: str) -> tuple[str, ...]:
    return {
        "head": ("massage_head",),
        "feet": ("massage_foot",),
        "both": ("massage_head", "massage_foot"),
        "wave": ("massage_wave",),
    }[kind]


async def _pause(seconds: float, cancel: asyncio.Event) -> bool:
    if cancel.is_set():
        return True
    try:
        await asyncio.wait_for(cancel.wait(), seconds)
    except TimeoutError:
        return False
    return True


def encode_wake(
    slot: int,
    ticks: int,
    *,
    massage: bool,
    duration: int,
    intensity: int,
    kind: str,
    light: bool,
    preset: str,
) -> tuple[bytes, ...]:
    validate_massage(duration, intensity, kind)
    frames = [codec.schedule_step(slot, 0, ticks, 0, 5)]
    words: list[tuple[int, int]] = []
    if massage:
        words += [(MASSAGE_KEYS["massage_duration"], 0)] * (duration // 10)
        for key in massage_axes(kind):
            words += [(MASSAGE_KEYS[key], 0)] * (1 if kind == "wave" else intensity)
    if light:
        words.append((0x20000, 0))
    if preset != "None":
        words.append(
            (
                {"M1": 0x1000, "M2": 0x2000, "Zero Gravity": 0x4000, "TV": 0x3000, "QS": 0x8000}[
                    preset
                ],
                5,
            )
        )
    for word, last in words:
        frames.append(codec.schedule_step(slot, len(frames), 0, 0, 5))
        frames.append(codec.schedule_step(slot, len(frames), 0, word, last))
    return tuple(frames)


class OkinWakeController(OkinHandleController):
    """Bind writes and release cleanup to the session that admitted a gesture."""

    session_changed_message = "Okin BLE session changed"
    service_changed_optional = False

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._link: _Link | None = None
        self._subscriptions: list[BleakGATTCharacteristic] = []

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self._live()
        if link.info:
            await asyncio.sleep(1)
        for char in link.info:
            try:
                async with self._ble_lock:
                    self._live(link)
                    async with asyncio.timeout(5):
                        data = await link.client.read_gatt_char(char)
                self._live(link)
                if char.uuid.lower() == MODEL_UUID:
                    session.store_device_info(None, bytes(data).decode("latin1"))
                else:
                    self.forward_controller_state_updates(
                        FIRMWARE("V." + bytes(data).decode("latin1"))
                    )
            except BleakError, TimeoutError:
                _LOGGER.debug("Optional device information unavailable", exc_info=True)
        # MTU512 is an Android request, not a prerequisite or known negotiated
        # value. These 6/13-byte frames use HA/Bleak's normal transport sizing.

    def on_disconnect(self) -> None:
        self.forward_controller_state_updates(FIRMWARE(None))
        self._link = None
        self._subscriptions = []
        self._notify_callback = None

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, 100

    def _live(self, link: _Link | None = None) -> _Link:
        current = self._link
        if (
            current is None
            or link is not None
            and current is not link
            or self.client is not current.client
            or not current.client.is_connected
        ):
            raise ConnectionError(self.session_changed_message)
        return current

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise ConnectionError("Bed is disconnected")

        def roles(service_uuid: str) -> dict[str, BleakGATTCharacteristic]:
            return {
                c.uuid.lower(): c
                for s in client.services
                if s.uuid.lower() == service_uuid
                for c in s.characteristics
            }

        standard = roles("00001801-0000-1000-8000-00805f9b34fb")
        info = roles("0000180a-0000-1000-8000-00805f9b34fb")
        exact = self._vendor_roles(client)
        write, notify = exact.get(codec.WRITE_UUID), exact.get(NOTIFY_UUID)
        if (
            write is None
            or "write" not in write.properties
            or notify is None
            or not {"notify", "indicate"}.intersection(notify.properties)
        ):
            raise ValueError("Bed requires the exact writable 1525 and notifying 1625 roles")
        changed = standard.get(SERVICE_CHANGED)
        if changed and not {"notify", "indicate"}.intersection(changed.properties):
            changed = None
        self._link = _Link(
            client,
            write,
            notify,
            changed,
            tuple(
                c
                for uuid in (MODEL_UUID, FIRMWARE_UUID)
                if (c := info.get(uuid)) and "read" in c.properties
            ),
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        self._notify_callback = callback

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._link is link and self.client is link.client and link.client.is_connected:
                self.forward_raw_notification(sender.uuid, bytes(data))
                # Every app branch only logs. No ACK/notification is telemetry.

        for char in (link.changed, link.notify):
            if char is None or char in self._subscriptions:
                continue
            for attempt in range(2):
                try:
                    async with self._ble_lock:
                        self._live(link)
                        await link.client.start_notify(char, receive)
                    self._live(link)
                    self._subscriptions.append(char)
                    break
                except BleakError:
                    if attempt:
                        if char is link.changed and self.service_changed_optional:
                            self._live(link)
                            _LOGGER.debug(
                                "Optional Service Changed subscription failed", exc_info=True
                            )
                            break
                        raise
                    await asyncio.sleep(1)

    async def stop_notify(self) -> None:
        link, subscriptions = self._link, tuple(self._subscriptions)
        self.on_disconnect()
        if link and self.client is link.client and link.client.is_connected:
            for char in subscriptions:
                async with self._ble_lock:
                    await link.client.stop_notify(char)

    async def _write(
        self,
        link: _Link,
        data: bytes | Callable[[], bytes],
        cancel: asyncio.Event,
        *,
        admit: Callable[[], None] | None = None,
    ) -> bool:
        async with self._ble_lock:
            self._live(link)
            if cancel.is_set():
                note_frame_skipped()
                return False
            admit_frame(cancel)
            if admit is not None:
                admit()
            frame = data if isinstance(data, bytes) else data()
            self._record_command_trace(
                link.write.uuid, frame, response=True, characteristic=link.write
            )
            await link.client.write_gatt_char(link.write, frame, response=True)
            note_frame_written(cancel)
            return True

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started = loop.time()
        for i in range(repeat_count):
            delay = max(0.0, started + i * repeat_delay_ms / 1000 - loop.time())
            if cancel.is_set() or i and await _pause(delay, cancel):
                note_frame_skipped()
                return
            await self._write(link, command, cancel)

    async def _release(self, link: _Link) -> None:
        async def cleanup() -> None:
            failure: Exception | None = None
            loop = asyncio.get_running_loop()
            started = loop.time()
            for offset in (0.2, 0.3):
                await asyncio.sleep(max(0.0, started + offset - loop.time()))
                try:
                    await self._write(link, codec.STOP, asyncio.Event())
                except Exception as error:
                    failure = failure or error
            if failure:
                raise failure

        task = asyncio.create_task(cleanup())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise
        context = current_command_context()
        if context is not None:
            context.cleanup_stop_sent = True

    async def _send_stop(self) -> None:
        context = current_command_context()
        if context is not None and context.cleanup_stop_sent:
            return
        await self._release(self._live())

    async def _move_with_stop(self, command: bytes) -> None:
        link = self._live()
        try:
            await self.write_command(
                command, self.leased_hold_refreshes(100) or self._coordinator.motor_pulse_count
            )
        finally:
            await self._release(link)

    async def move(self, key: str) -> None:
        if key not in self.held_control_options:
            raise ValueError("Unsupported movement")
        await self._move_with_stop(self._key(key))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in self.held_control_options
            or type(duration_ms) is not int
            or not 0 < duration_ms <= 60000
        ):
            raise ValueError("Choose a control this bed offers and a duration of up to 60 seconds")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        duration = self.leased_hold_ms(duration_ms)
        try:
            deadline = asyncio.timeout(duration / 1000)
            try:
                async with deadline:
                    await self.write_command(
                        self._key(control), self.timed_move_repeat_count(duration, 100)
                    )
                    await self._coordinator.cancel_command.wait()
            except TimeoutError:
                if not deadline.expired():
                    raise
        finally:
            # The captured link survives generic timed-move/card task boundaries.
            # Cleanup is awaited here; no mutable cache or delayed callbacks escape.
            await self._release(link)

    async def program_memory(self, memory_num: int) -> None:
        if type(memory_num) is not int or not 1 <= memory_num <= self.memory_slot_count:
            raise ValueError("Unsupported memory slot")
        link, cancel = self._live(), self._coordinator.cancel_command
        completed = False
        loop = asyncio.get_running_loop()
        started, tick = loop.time(), 0
        try:
            for word, count in ((0x10000, 40), (self.profile.keys[f"memory_{memory_num}"], 3)):
                for _ in range(count):
                    tick += 1
                    if await _pause(max(0.0, started + tick / 10 - loop.time()), cancel):
                        return
                    await self._write(link, codec.frame(word), cancel)
            completed = True
        finally:
            if not completed or cancel.is_set():
                await self._release(link)

    async def _massage_stop(self, link: _Link) -> None:
        async def cleanup() -> None:
            failure: Exception | None = None
            loop = asyncio.get_running_loop()
            started = loop.time()
            for i in range(2):
                if i:
                    await asyncio.sleep(max(0.0, started + 0.1 - loop.time()))
                for data in (codec.frame(0x400), codec.schedule_step(0, 0, 0, 0x400, 5)):
                    try:
                        await self._write(link, data, asyncio.Event())
                    except Exception as error:
                        failure = failure or error
            if failure:
                raise failure

        task = asyncio.create_task(cleanup())
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            await task
            raise

    def _vendor_roles(self, client: BleakClient) -> dict[str, BleakGATTCharacteristic]:
        bed = next((s for s in client.services if s.uuid.lower() == codec.SERVICE_UUID), None)
        return {c.uuid.lower(): c for c in bed.characteristics} if bed else {}
