"""One acknowledged GATT session. Never transfer a pending command to a new link."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import suppress
from dataclasses import asdict, dataclass, field, replace
from typing import TYPE_CHECKING, Any, Literal

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...codec import auto_pilot_2 as wire
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed
from ...profiles import auto_pilot_2 as app
from ..aireloom_adapt.mattress import MattressController
from ..base import ProfileExecution
from ..cancellation import cancellable
from ..entity_specs import (
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from .events import Events, Waiter, sides

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

SLEEPERS: tuple[Literal["left"], Literal["right"]] = ("left", "right")
PRESENCE = tuple(StateKey[bool | None](f"auto_pilot_2_presence_{s}") for s in ("left", "right"))
MOVING = tuple(StateKey[bool | None](f"auto_pilot_2_moving_{s}") for s in ("left", "right"))
HEART = tuple(StateKey[int | None](f"auto_pilot_2_heart_{s}") for s in ("left", "right"))
BREATH = tuple(StateKey[int | None](f"auto_pilot_2_breath_{s}") for s in ("left", "right"))
PROGRESS = StateKey[int | None]("auto_pilot_2_progress")


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    services: BleakGATTServiceCollection
    channels: dict[str, BleakGATTCharacteristic] = field(default_factory=dict)
    subscriptions: dict[str, object] = field(default_factory=dict)
    closed: asyncio.Event = field(default_factory=asyncio.Event)
    firmware: app.Firmware = app.Firmware()
    ble: str = ""
    status: wire.Status | None = None
    readings: dict[str, wire.Reading] = field(default_factory=dict)
    live: dict[str, wire.Pressure] = field(default_factory=dict)
    sample: wire.Pressure | None = None
    sampling: int | None = None
    events: Events = field(default_factory=Events)
    pending: Callable[[str, bytes], None] | None = None
    timers: dict[str, asyncio.TimerHandle] = field(default_factory=dict)
    expired: dict[str, Callable[[], Awaitable[None]]] = field(default_factory=dict)
    wake: asyncio.Event = field(default_factory=asyncio.Event)


class MattressLink(ProfileExecution[app.Model], MattressController):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, model: app.Model, layout: app.Layout
    ) -> None:
        super().__init__(coordinator)
        self.profile = model
        self.layout = layout
        self.link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.CLOCK

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return wire.PRIVATE

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            replace(spec, entity_registry_enabled_default=False)
            for i, side in enumerate(SLEEPERS)
            for spec in (
                sleep_flag_binary_sensor_spec("bed_presence", PRESENCE[i], PRESENCE[i], side),
                sleep_flag_binary_sensor_spec("body_movement", MOVING[i], MOVING[i], side),
            )
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = []
        if self.profile.bcg:
            for i, side in enumerate(SLEEPERS):
                if i and self.layout.mode != 0xAF:
                    break
                specs.extend(
                    (
                        sleep_rate_sensor_spec(
                            "heart_rate", HEART[i], HEART[i], side, has_unit=False
                        ),
                        sleep_rate_sensor_spec(
                            "breathing_rate", BREATH[i], BREATH[i], side, has_unit=False
                        ),
                    )
                )
        if self.profile.firmness or self.profile.legacy:
            specs.append(
                ControllerStateSensorSpec(PROGRESS, PROGRESS, PROGRESS, "mdi:progress-check", "%")
            )
        return tuple(replace(spec, entity_registry_enabled_default=False) for spec in specs)

    def current(self, link: Link) -> bool:
        try:
            return (
                self.link is link
                and link.client is self.client
                and link.client.is_connected
                and link.generation == self._coordinator.connection_generation
                and link.client.services is link.services
                and link.client.address.replace(":", "").upper()
                == self._coordinator.address.replace(":", "").upper()
            )
        except BleakError:
            return False

    def live(self, link: Link | None = None) -> Link:
        link = link or self.link
        if not link or link.closed.is_set() or not self.current(link):
            raise BedNotConnectedError
        return link

    def receive(self, link: Link, uuid: str, data: bytes) -> None:
        if uuid == wire.STATUS and (status := wire.status(data, self.profile.angles)):
            link.status = status
            self.forward_controller_state_updates(
                *(k(v) for k, v in zip(PRESENCE, status.presence, strict=True)),
                *(k(v) for k, v in zip(MOVING, status.moving, strict=True)),
            )
        elif uuid == wire.BCG and (reading := wire.bcg(data)):
            i = reading.side
            link.readings[wire.SIDES[i]] = reading
            self.forward_controller_state_updates(
                HEART[i](reading.heart_rate), BREATH[i](reading.respiratory_rate)
            )
        elif uuid == wire.PRESSURE and (sample := wire.pressure(data)):
            if link.sampling is None:
                for side in sides(sample.side):
                    link.live[wire.SIDES[side]] = sample
            elif sample.side == link.sampling:
                link.sample = sample
        elif uuid == wire.SERIAL and (progress := link.events.dispatch(data)) is not None:
            self.forward_controller_state_update(PROGRESS, progress)
        if link.pending:
            link.pending(uuid, data)
        link.wake.set()

    async def subscribe(self, link: Link, uuid: str) -> None:
        if uuid in self.live(link).subscriptions:
            return
        char = link.channels.get(uuid)
        if char is None or not {"notify", "indicate"}.intersection(char.properties):
            raise BedNotConnectedError("auto_pilot_2_channel")
        token = object()

        def notify(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if (
                sender is char
                and self.current(link)
                and not link.closed.is_set()
                and link.subscriptions.get(uuid) is token
            ):
                self.receive(link, uuid, bytes(payload))

        async with self._ble_lock:
            self.live(link).subscriptions[uuid] = token
            try:
                async with asyncio.timeout(app.GATT_SECONDS):
                    await link.client.start_notify(char, notify)
            except BaseException:
                link.subscriptions.pop(uuid, None)
                raise

    async def unsubscribe(self, link: Link, uuid: str) -> None:
        if link.subscriptions.pop(uuid, None) is None:
            return
        async with self._ble_lock:
            if self.current(link):
                with suppress(BleakError, TimeoutError):
                    async with asyncio.timeout(app.GATT_SECONDS):
                        await link.client.stop_notify(link.channels[uuid])

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self.link is not None:
            self.live()
            return
        if not (client := self.client) or not client.is_connected:
            raise BedNotConnectedError
        link = Link(client, self._coordinator.connection_generation, client.services)
        self.link = link
        for service in self.live(link).services:
            for char in service.characteristics:
                uuid = char.uuid.lower()
                if wire.SERVICES.get(uuid) != service.uuid.lower():
                    continue
                if uuid in link.channels:
                    raise BedNotConnectedError("auto_pilot_2_channel")
                link.channels[uuid] = char
        if not (wire.PRIVATE - {wire.CLOCK}).intersection(link.channels):
            raise BedNotConnectedError("auto_pilot_2_channel")
        with suppress(BleakError, TimeoutError, BedNotConnectedError):
            await self._clock(link, startup=True)
        for uuid in (wire.BLE, wire.PIC):
            if (channel := self.live(link).channels.get(uuid)) and "read" in channel.properties:
                with suppress(BleakError, TimeoutError):
                    async with asyncio.timeout(app.GATT_SECONDS):
                        data = bytes(await client.read_gatt_char(channel))
                    if uuid == wire.BLE:
                        link.ble = ".".join(map(str, data))
                    else:
                        link.firmware = app.Firmware(*wire.revision(data))
        for uuid in (wire.STATUS, wire.BCG) if self.profile.bcg else (wire.STATUS,):
            if uuid in self.live(link).channels:
                await self.subscribe(link, uuid)
        self.live(link)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def on_disconnect(self) -> None:
        if (link := self.link) is not None:
            link.closed.set()
            for timer in link.timers.values():
                timer.cancel()
            self.link = None

    async def stop_notify(self) -> None:
        if (link := self.link) is not None:
            link.closed.set()
            for uuid in tuple(link.subscriptions):
                await self.unsubscribe(link, uuid)
            if self.link is link:
                self.on_disconnect()

    async def send(
        self,
        link: Link,
        uuid: str,
        frame: bytes,
        *,
        cleanup: bool = False,
        startup: bool = False,
        admit: Callable[[], None] | None = None,
        sent: Callable[[], None] | None = None,
    ) -> None:
        char = self.live(link).channels.get(uuid)
        if char is None or "write" not in char.properties:
            raise BedNotConnectedError("auto_pilot_2_channel")

        def guard() -> None:
            self.live(link)
            if admit:
                admit()

        await self._write_gatt_with_retry(
            uuid,
            frame,
            characteristic=char,
            response=True,
            expected_client=link.client,
            before_write=guard,
            on_write=sent,
            settle_write=True,
            write_timeout=app.GATT_SECONDS,
            track_command_write=not (startup or cleanup),
            cancel_event=asyncio.Event() if cleanup or startup else None,
            log_errors=False,
        )
        self.live(link)
        if not (cleanup or startup) and self._coordinator.cancel_command.is_set():
            raise asyncio.CancelledError

    async def wait[T](self, link: Link, operation: Coroutine[Any, Any, T]) -> T:
        if self._coordinator.cancel_command.is_set() or link.closed.is_set():
            operation.close()
            raise asyncio.CancelledError
        return await cancellable(
            cancellable(operation, link.closed), self._coordinator.cancel_command
        )

    async def stop_all(self) -> None:
        # STOP invalidates queued work, including any unclaimed timer callbacks.
        if (link := self.link) and self.current(link) and not link.closed.is_set():
            while link.expired:
                _, expire = link.expired.popitem()
                await expire()

    async def reply(self, link: Link, done: asyncio.Event, timeout: int) -> None:
        async with asyncio.timeout(timeout):
            while not done.is_set():
                if link.expired:
                    # A requested stop takes precedence over the next timer.
                    _, expire = link.expired.popitem()
                    await expire()
                else:
                    link.wake.clear()
                    await self.wait(link, link.wake.wait())
        self.live(link)

    async def exchange(
        self,
        link: Link,
        uuid: str,
        frame: bytes,
        accept: Callable[[bytes], bool],
        timeout: int = app.REPLY_SECONDS,
    ) -> bytes:
        await self.subscribe(link, uuid)
        response = asyncio.Event()
        result = b""

        def receive(source: str, data: bytes) -> None:
            nonlocal result
            if source == uuid and not response.is_set() and accept(data):
                result = data
                response.set()

        def admit() -> None:
            link.pending = receive

        try:
            await self.send(link, uuid, frame, admit=admit)
            await self.reply(link, response, timeout)
            return result
        finally:
            link.pending = None
            if uuid != wire.SERIAL:
                await self.unsubscribe(link, uuid)

    async def command(
        self,
        link: Link,
        frame: bytes,
        waiter: Waiter,
        timeout: int,
    ) -> None:
        await self.subscribe(link, wire.SERIAL)
        if waiter.done.is_set():  # Stopped while enabling notifications.
            return
        try:
            await self.send(link, wire.SERIAL, frame, admit=lambda: link.events.register(waiter))
            await self.reply(link, waiter.done, timeout)
        except TimeoutError:
            raise failed("auto_pilot_2_reply") from None

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def _clock(self, link: Link, *, startup: bool) -> None:
        now = dt_util.now()
        offset = now.utcoffset()
        await self.send(
            link,
            wire.CLOCK,
            wire.clock(int(now.timestamp()), offset.total_seconds() if offset else 0),
            startup=startup,
        )

    async def sync_clock(self) -> None:
        await self._clock(self.live(), startup=False)

    def status(self) -> dict[str, Any]:
        link = self.live()
        return {
            "ble": link.ble,
            "pic": link.firmware.pic,
            "valve": link.firmware.valve,
            "status": asdict(link.status) if link.status else None,
            "pressures": {key: asdict(p) for key, p in link.live.items()},
            "sleep": {key: asdict(r) for key, r in link.readings.items()},
        }
