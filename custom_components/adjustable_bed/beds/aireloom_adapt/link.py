"""One selected mattress, its subscriptions and one admitted transaction at a time."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ...codec import aireloom_adapt as wire
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import aireloom_adapt as app
from ..base import BedController, ProfileExecution
from ..cancellation import cancellable
from ..entity_specs import (
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    sleep_flag_binary_sensor_spec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

PRESSURES = tuple(StateKey[int | None](f"aireloom_adapt_pressure_{i + 1}") for i in range(12))
RECORDING = tuple(StateKey[str | None](f"aireloom_adapt_session_{i}") for i in ("left", "right"))
MOVEMENT = StateKey[bool | None]("aireloom_adapt_body_movement")
PRESENCE = tuple(StateKey[bool | None](f"aireloom_adapt_presence_{i}") for i in ("left", "right"))
STATES = ("standby", "starting", "recording", "ending")


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    services: BleakGATTServiceCollection
    channels: dict[str, BleakGATTCharacteristic] = field(default_factory=dict)
    subscriptions: set[str] = field(default_factory=set)
    pending: Callable[[str, bytes], None] | None = None
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    revision: str = ""
    extra: str = "-"
    firmware: str = ""
    hardware: str = ""
    device_date: int | None = None
    epoch: int | None = None
    targets: tuple[wire.Value, ...] = ()
    latest: wire.Status | None = None
    activity: int = 0
    samples: asyncio.Queue[wire.Status] | None = None

    def decode(self, uuid: str, data: bytes) -> None:
        if uuid == wire.SOFTWARE:
            self.revision, self.extra = wire.revision(data)
        elif uuid == wire.HARDWARE:
            self.hardware = data.decode("utf-8", errors="replace")
        elif uuid == wire.FIRMWARE:
            self.firmware = wire.dotted(data)
        elif uuid == wire.DATE and len(data) == 4 and any(data[2:]):
            self.device_date = int.from_bytes(data, "little")
        elif uuid == wire.CLOCK:
            self.epoch = wire.clock_reply(data)[1]
        elif uuid == wire.PROFILE:
            self.targets = wire.cached_profile(data) or self.targets
        elif uuid == wire.STATUS:
            self.latest = wire.status(data)
            if any(self.latest.states):
                self.activity += 1
            if self.samples is not None and not self.samples.full():
                self.samples.put_nowait(self.latest)


class MattressLink(ProfileExecution[app.Layout], BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Layout) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.PROFILE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return wire.PRIVATE

    def _format_command_trace_payload(self, command: bytes) -> None:
        return None

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            *(
                ControllerStateSensorSpec(
                    PRESSURES[i], PRESSURES[i], PRESSURES[i], "mdi:gauge", "mbar"
                )
                for i in self.profile.zones
            ),
            *(ControllerStateSensorSpec(k, k, k, "mdi:bed-clock") for k in RECORDING),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        flags = (
            sleep_flag_binary_sensor_spec("body_movement", MOVEMENT, MOVEMENT),
            sleep_flag_binary_sensor_spec("bed_presence", PRESENCE[0], PRESENCE[0], "left"),
            sleep_flag_binary_sensor_spec("bed_presence", PRESENCE[1], PRESENCE[1], "right"),
        )
        return tuple(replace(flag, entity_registry_enabled_default=False) for flag in flags)

    def _current(self, link: Link) -> bool:
        try:
            return (
                self._link is link
                and link.client is self.client
                and link.client.is_connected
                and link.generation == self._coordinator.connection_generation
                and link.client.services is link.services
                and link.client.address.upper().replace(":", "")
                == self._coordinator.address.upper().replace(":", "")
            )
        except BleakError:
            return False

    def live(self, link: Link | None = None) -> Link:
        link = link or self._link
        if link is None or link.closed.is_set() or not self._current(link):
            raise BedNotConnectedError
        return link

    def _receive(self, link: Link, uuid: str, data: bytes) -> None:
        previous = link.revision
        try:
            link.decode(uuid, data)
        except ValueError:
            if uuid == wire.STATUS:
                link.latest = None
                link.activity += 1
            return
        if uuid != wire.STATUS and link.revision == previous:
            return
        if (sample := link.latest) is not None:
            eligible = app.eligible(link.revision)
            self.forward_controller_state_updates(
                *(
                    PRESSURES[i](sample.pressures[i] if eligible else None)
                    for i in self.profile.zones
                ),
                *(
                    key(STATES[s] if eligible else None)
                    for key, s in zip(RECORDING, sample.states, strict=True)
                ),
                *(
                    key(p if eligible else None)
                    for key, p in zip(PRESENCE, sample.presence, strict=True)
                ),
                MOVEMENT(sample.moving if eligible else None),
            )

    async def read(self, link: Link, uuid: str) -> None:
        char = self.live(link).channels.get(uuid)
        if char and "read" in char.properties:
            async with self._ble_lock:
                self.live(link)
                async with asyncio.timeout(app.CHANNEL_SECONDS):
                    data = await link.client.read_gatt_char(char)
                self._receive(self.live(link), uuid, bytes(data))

    async def refresh(self, link: Link) -> None:
        for uuid in link.channels:
            with suppress(BleakError, TimeoutError):
                await self.read(link, uuid)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link is not None:
            self.live()
            return
        if (client := self.client) is None or not client.is_connected:
            raise BedNotConnectedError
        link = Link(client, self._coordinator.connection_generation, client.services)
        self._link = link
        self.live(link)
        await asyncio.sleep(app.SETTLE_SECONDS)
        for service in self.live(link).services:
            for char in service.characteristics:
                uuid = char.uuid.lower()
                if wire.SERVICES.get(uuid) != service.uuid.lower():
                    continue
                if uuid in link.channels:
                    raise BedNotConnectedError("aireloom_adapt_channel")
                link.channels[uuid] = char
        if wire.STATUS not in link.channels or wire.PROFILE not in link.channels:
            raise BedNotConnectedError("aireloom_adapt_channel")
        await self.refresh(link)

        def notify(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            uuid = sender.uuid.lower()
            if (
                link.closed.is_set()
                or not self._current(link)
                or uuid not in link.subscriptions
                or sender is not link.channels.get(uuid)
            ):
                return
            data = bytes(payload)
            self._receive(link, uuid, data)
            if link.pending:
                link.pending(uuid, data)

        async with self._ble_lock:
            for uuid, char in link.channels.items():
                if {"notify", "indicate"}.intersection(char.properties):
                    self.live(link)
                    link.subscriptions.add(uuid)
                    try:
                        async with asyncio.timeout(app.CHANNEL_SECONDS):
                            await client.start_notify(char, notify)
                    except BleakError, TimeoutError:
                        link.subscriptions.discard(uuid)
        self.live(link)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def stop_notify(self) -> None:
        link = self._link
        if not link:
            return
        link.closed.set()
        async with self._ble_lock:
            while link.subscriptions and self._current(link):
                with suppress(BleakError, TimeoutError):
                    async with asyncio.timeout(app.CHANNEL_SECONDS):
                        await link.client.stop_notify(link.channels[link.subscriptions.pop()])
        if self._link is link:
            self._link = None

    def on_disconnect(self) -> None:
        if self._link:
            self._link.closed.set()
            self._link = None

    def _retire(self, link: Link) -> None:
        # No sequence IDs. Late replies after an interrupted write must not
        # satisfy a second command on the same subscription.
        if self._current(link) and not link.closed.is_set():
            link.closed.set()
            self._coordinator.entry.async_create_background_task(
                self._coordinator.hass,
                self._coordinator.async_recover_unresponsive_session(lambda: self._current(link)),
                name="aireloom_adapt_incomplete_reply",
            )

    @staticmethod
    def require(link: Link, *channels: str) -> None:
        for uuid in channels:
            if uuid not in link.subscriptions or not {
                "write",
                "write-without-response",
            }.intersection(link.channels[uuid].properties):
                raise BedNotConnectedError("aireloom_adapt_channel")

    async def exchange[T](
        self,
        link: Link,
        uuid: str,
        frame: bytes,
        parse: Callable[[bytes], T | None],
        *,
        guard: Callable[[Link], None] | None = None,
    ) -> T:
        self.require(self.live(link), uuid)
        char = link.channels[uuid]
        if "read" in char.properties:
            with suppress(BleakError, TimeoutError):
                await self.read(link, uuid)
        done = asyncio.Event()
        result: T | None = None

        def receive(source: str, data: bytes) -> None:
            nonlocal result
            if source != uuid or done.is_set():
                return
            try:
                result = parse(data)
            except ValueError:
                done.set()
                return
            if result is not None:
                done.set()

        def admit() -> None:
            self.live(link)
            if link.pending is not None:
                raise invalid("aireloom_adapt_busy")
            if guard is not None:
                guard(link)
            link.pending = receive

        try:
            await self._write_gatt_with_retry(
                uuid,
                frame,
                characteristic=char,
                response="write" in char.properties,
                expected_client=link.client,
                before_write=admit,
                settle_write=True,
                write_timeout=10,
            )
            self.live(link)
            if link.pending is not receive or self._coordinator.cancel_command.is_set():
                raise asyncio.CancelledError
            timeout = app.ERASE_SECONDS if frame == wire.ERASE else app.RESPONSE_SECONDS[uuid]
            async with asyncio.timeout(timeout):
                await cancellable(done.wait(), link.closed)
            self.live(link)
            if result is None:
                raise failed("aireloom_adapt_reply")
            return result
        except BaseException:
            if link.pending is receive:
                self._retire(link)
            raise
        finally:
            if link.pending is receive:
                link.pending = None

    async def serial(
        self,
        link: Link,
        frame: bytes,
        *,
        guard: Callable[[Link], None] | None = None,
    ) -> dict[str, object]:
        if len(frame) > 16:  # Header, opcode and at most eleven data bytes.
            raise ValueError
        return await self.exchange(
            link,
            wire.SERIAL,
            frame,
            lambda data: wire.serial_reply(frame[4], data),
            guard=guard,
        )

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        link = self.live()
        for _ in range(app.ATTEMPTS):
            if await self.exchange(
                link,
                wire.CLOCK,
                app.clock_frame(int(time.time())),
                lambda data: wire.clock_reply(data)[0],
            ):
                return
        raise failed("aireloom_adapt_reply")

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[()]:
        return ()

    async def stop_all(self) -> None:
        """Cancellation only. Session termination is a separate, confirmed action."""

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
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
