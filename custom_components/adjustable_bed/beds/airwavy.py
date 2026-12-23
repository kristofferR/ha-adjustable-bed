"""AirWavy mattress: an air pump with a pressure target, vibration and an amplifier.

The pump runs from PON until the device ends it or gets POFF. Losing or closing the
link stops nothing, so a cancelled change always sends POFF.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakSet

from ..card import CARD_FIRMNESS, CARD_MASSAGE
from ..codec import airwavy as wire
from ..command_scheduler import note_frame_skipped
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, failed, invalid
from ..profiles import airwavy as app
from .aireloom_adapt.mattress import MattressController
from .base import BedController, require_controller
from .cancellation import cancellable, settled
from .entity_specs import (
    ControllerMediaPlayerSpec,
    ControllerNumberSpec,
    ControllerStateSensorSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

TARGET: Final = StateKey[int | None]("airwavy_target")
PRESSURE: Final = StateKey[int | None]("airwavy_pressure")
PUMP: Final = StateKey[str | None]("airwavy_pump")
VIBRATION: Final = StateKey[int | None]("airwavy_vibration")
AMPLIFIER: Final = StateKey[bool | None]("airwavy_amplifier")
VOLUME: Final = StateKey[int | None]("airwavy_volume")
PLAYING: Final = StateKey[bool | None]("airwavy_playing")
SOURCE: Final = StateKey[str | None]("airwavy_source")
TRACK: Final = StateKey[str | None]("airwavy_track")
USB, BLUETOOTH = app.SOURCES
# Pumps that still need POFF, because the link was lost while starting or stopping one.
_STOP_OWED: WeakSet[AdjustableBedCoordinator] = WeakSet()


@dataclass(slots=True)
class Link:
    client: BleakClient
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    current: Callable[[], bool]
    ready: bool = False
    # A level report ends the hello repeats.
    greeted: asyncio.Event = field(default_factory=asyncio.Event)
    pump_idle: asyncio.Event = field(default_factory=asyncio.Event)
    # The last pressure the pump reported on this link, None before the first report.
    pressure: int | None = None
    available: set[str] = field(default_factory=set)


class AirWavyController(MattressController):
    _link: Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    @property
    def supports_stop_all(self) -> bool:
        return True

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        return BedController._format_command_trace_payload(self, command)

    # Session

    @property
    def requests_connection_recovery(self) -> bool:
        """Reconnect by itself while the pump may be running without a way to stop it."""
        return (
            self._coordinator in _STOP_OWED
            or self._coordinator.controller_state.get(PUMP) == "running"
        )

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def live(self) -> Link:
        link = self._link
        if link is None or not self._owns(link):
            raise BedNotConnectedError()
        return link

    def _owns(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and link.current()
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError()
        service = client.services.get_service(wire.SERVICE)
        writer = service.get_characteristic(wire.WRITE) if service else None
        notifier = service.get_characteristic(wire.NOTIFY) if service else None
        if (
            writer is None
            or notifier is None
            or not {"write", "write-without-response"}.intersection(writer.properties)
            or "notify" not in notifier.properties
        ):
            raise BedNotConnectedError("airwavy_receiver")
        self._link = link = Link(client, writer, notifier, session.is_current)
        await session.async_start_notify()
        if self._coordinator in _STOP_OWED:
            # Before the hello: a mattress that never answers it may still have its pump running.
            await self._pump_off(link, track=False)
        await asyncio.sleep(app.HELLO_DELAY)
        for _ in range(app.HELLO_ATTEMPTS):
            await self.send(link, wire.HELLO, cancel=asyncio.Event(), track=False)
            try:
                async with asyncio.timeout(app.HELLO_INTERVAL):
                    await link.greeted.wait()
                break
            except TimeoutError:
                continue
        else:
            raise BedNotConnectedError("airwavy_receiver")
        if self._coordinator in _STOP_OWED:
            await self._pump_off(link, track=False)
            # Sent again once at most, for a mattress that reports nothing.
            _STOP_OWED.discard(self._coordinator)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self.live()
        if callback is not None:
            self._notify_callback = callback
        if link.ready:
            return

        def receive(_sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if self._owns(link):
                self.forward_raw_notification(wire.NOTIFY, bytes(payload))
                self._receive(link, bytes(payload))

        async with self._ble_lock:
            await link.client.start_notify(link.notifier, receive)
        link.ready = True

    async def stop_notify(self) -> None:
        self._notify_callback = None
        if (link := self._link) and link.ready and self._owns(link):
            link.ready = False
            async with self._ble_lock:
                await link.client.stop_notify(link.notifier)

    def on_disconnect(self) -> None:
        self._link = None

    # Reports

    def _receive(self, link: Link, data: bytes) -> None:
        if (report := wire.report(data)) is None:
            return
        kind, value = report
        updates: list[StateUpdate] = []
        if isinstance(value, int):
            link.greeted.set()
            if kind == wire.PRESSURE:
                link.pressure = value
                updates.append(PRESSURE(value))
                # The target stands while the pump works towards it.
                if self._coordinator.controller_state.get(PUMP) != "running":
                    updates.append(TARGET(value))
            else:
                updates.append((VOLUME if kind == wire.VOLUME else VIBRATION)(value))
        elif kind == wire.TRACK:
            # A late USB report must not replace the Bluetooth source.
            if self._coordinator.controller_state.get(SOURCE) != BLUETOOTH:
                updates += [TRACK(str(value)), PLAYING(True)]
        elif kind.startswith("pump_"):
            running = kind == "pump_running"
            if not running:
                link.pump_idle.set()
                _STOP_OWED.discard(self._coordinator)
            updates.append(PUMP("running" if running else "idle"))
            if kind == "pump_stopped" and link.pressure is not None:
                # Stopped on the way, so the target is where the pressure got to.
                updates.append(TARGET(link.pressure))
        elif kind.startswith("amplifier_"):
            updates.append(AMPLIFIER(kind == "amplifier_on"))
        else:
            source = USB if kind.startswith("usb") else BLUETOOTH
            if kind.endswith("_available"):
                link.available.add(source)
            else:
                link.available.discard(source)
                if source == USB:
                    updates += [TRACK(None), PLAYING(None)]
        self.forward_controller_state_updates(*updates)

    # Commands

    async def send(
        self,
        link: Link,
        frame: bytes,
        *,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        def admit() -> None:
            if not self._owns(link):
                raise BedNotConnectedError()

        await self._write_gatt_with_retry(
            wire.WRITE,
            frame,
            characteristic=link.writer,
            response="write-without-response" not in link.writer.properties,
            expected_client=link.client,
            before_write=admit,
            cancel_event=cancel,
            settle_write=True,
            write_timeout=5,
            track_command_write=track,
            on_submit=on_submit,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            note_frame_skipped()
            raise self.not_supported("Repeat")
        await self.send(self.live(), command, cancel=cancel_event)

    async def _pump_off(self, link: Link, *, track: bool = True) -> None:
        """Stop the pump whatever cancelled the change it was working on."""
        link.pump_idle.clear()
        _STOP_OWED.add(self._coordinator)
        # The write alone does not prove it arrived. The pump's own report clears the debt.
        await self.send(link, wire.PUMP_OFF, cancel=asyncio.Event(), track=track)

    async def stop_all(self) -> None:
        await self._pump_off(self.live())

    async def set_pressure(self, value: int) -> None:
        link = self.live()
        if self._coordinator.controller_state.get(PUMP) == "running":
            await self._pump_off(link)
            try:
                async with asyncio.timeout(app.PUMP_STOP_WAIT):
                    await cancellable(link.pump_idle.wait(), self._coordinator.cancel_command)
            except TimeoutError:
                raise failed("airwavy_pump") from None
        if value == link.pressure:
            # The app sends nothing for the pressure the mattress already has.
            self.forward_controller_state_update(TARGET, value)
            return
        cancelled = self._coordinator.cancel_command
        if cancelled.is_set():
            note_frame_skipped()
            return

        def running() -> None:
            _STOP_OWED.add(self._coordinator)
            # Before the write settles: the pump can report its end by then.
            self.forward_controller_state_updates(TARGET(value), PUMP("running"))

        started = False
        try:
            await self.send(link, wire.level(wire.PRESSURE, value))
            await cancellable(asyncio.sleep(app.PUMP_DELAY), cancelled)
            await self.send(link, wire.PUMP_ON, on_submit=running)
            started = not cancelled.is_set()
        finally:
            if started:
                _STOP_OWED.discard(self._coordinator)
            elif self._owns(link):
                await settled(self._pump_off(link))

    async def set_vibration(self, value: int) -> None:
        with self.sent_state(VIBRATION(value)):
            await self.send(self.live(), wire.level(wire.VIBRATION, value))

    # Speaker

    async def set_volume(self, value: int) -> None:
        with self.sent_state(VOLUME(value)):
            await self.send(self.live(), wire.level(wire.VOLUME, value))

    async def set_amplifier(self, on: bool) -> None:
        # The mattress confirms this one itself.
        await self.send(self.live(), wire.AMPLIFIER_ON if on else wire.AMPLIFIER_OFF)

    async def set_source(self, source: str) -> None:
        link = self.live()
        if source not in link.available:
            raise invalid("airwavy_source", source=source)
        # The track and playback reports are about USB only.
        cleared = () if source == USB else (TRACK(None), PLAYING(None))
        with self.sent_state(SOURCE(source), *cleared):
            await self.send(link, wire.SOURCE_USB if source == USB else wire.SOURCE_BLUETOOTH)

    async def playback(self, frame: bytes, playing: bool | None = None) -> None:
        """The app has these keys for the USB source only, and starts on it."""
        link = self.live()
        source = self._coordinator.controller_state.get(SOURCE)
        if source == BLUETOOTH or USB not in link.available:
            raise invalid("airwavy_source", source=USB)
        with self.sent_state(*(() if playing is None else (PLAYING(playing),))):
            await self.send(link, frame)

    # Entities

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        async def pressure(controller: BedController, value: float) -> None:
            await require_controller(controller, AirWavyController).set_pressure(int(value))

        async def vibration(controller: BedController, value: float) -> None:
            await require_controller(controller, AirWavyController).set_vibration(int(value))

        return (
            ControllerNumberSpec(
                TARGET,
                TARGET,
                TARGET,
                0,
                wire.LIMITS[wire.PRESSURE],
                1,
                pressure,
                card=CARD_FIRMNESS,
            ),
            ControllerNumberSpec(
                VIBRATION,
                VIBRATION,
                VIBRATION,
                0,
                wire.LIMITS[wire.VIBRATION],
                1,
                vibration,
                cancel_running=False,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                key,
                key,
                key,
                icon,
                entity_registry_enabled_default=True,
                entity_category=None,
                card=CARD_FIRMNESS,
            )
            for key, icon in ((PRESSURE, "mdi:gauge"), (PUMP, "mdi:pump"))
        )

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        async def power(controller: BedController, on: bool) -> None:
            await require_controller(controller, AirWavyController).set_amplifier(on)

        async def volume(controller: BedController, value: int) -> None:
            await require_controller(controller, AirWavyController).set_volume(value)

        async def source(controller: BedController, value: str) -> None:
            await require_controller(controller, AirWavyController).set_source(value)

        async def key(
            controller: BedController, *, frame: bytes, playing: bool | None = None
        ) -> None:
            await require_controller(controller, AirWavyController).playback(frame, playing)

        return (
            ControllerMediaPlayerSpec(
                "airwavy_speaker",
                power_key=AMPLIFIER,
                playing_key=PLAYING,
                title_key=TRACK,
                volume_key=VOLUME,
                volume_max=wire.LIMITS[wire.VOLUME],
                source_key=SOURCE,
                sources=app.SOURCES,
                set_power_fn=power,
                set_volume_fn=volume,
                select_source_fn=source,
                play_fn=partial(key, frame=wire.PLAY, playing=True),
                pause_fn=partial(key, frame=wire.PAUSE, playing=False),
                next_fn=partial(key, frame=wire.NEXT),
                previous_fn=partial(key, frame=wire.PREVIOUS),
            ),
        )
