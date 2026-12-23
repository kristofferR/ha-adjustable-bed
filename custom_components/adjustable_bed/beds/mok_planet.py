"""The SDC100 anti-snoring bed of the 莫克星球 (Mok Planet) app."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..app_session import app_session
from ..codec import mok_planet as codec
from ..command_scheduler import note_frame_skipped
from ..const import BED_TYPE_MOK_PLANET
from ..errors import BedNotConnectedError, invalid
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import mok_planet as app
from .base import BedController, require_controller
from .cancellation import settled
from .catalog_buttons import Kind, catalog_button
from .entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_WRITE_TIMEOUT: Final = 5.0
_BUTTONS: Final = {
    "sleep_aid": "Sleep aid", "comfort": "Comfort", "sit_up": "Sit up", "stretch": "Stretch",
}


@dataclass
class _Session:
    """What the app keeps while it runs, across connections."""

    sequence: int = 0
    # The place Stop names: the last section pressed, or everything after a mode.
    place: int = codec.EVERYTHING
    # Frames that end something the bed may still be doing. Whichever link comes next sends them.
    owed: list[codec.Request] = field(default_factory=list)


def _characteristic(client: BleakClient, service: str, uuid: str) -> BleakGATTCharacteristic:
    for found in client.services:
        if found.uuid == service:
            for char in found.characteristics:
                if char.uuid == uuid:
                    return char
    raise BedNotConnectedError("mok_planet_receiver")


class MokPlanetController(BedController):
    """One start frame per press and one STOP per release. Modes run by themselves."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._session = app_session(
            coordinator.hass, str(coordinator.address), (BED_TYPE_MOK_PLANET,), _Session
        )
        self._writer: BleakGATTCharacteristic | None = None
        self._receiver = codec.Receiver()
        # The last frame's sequence and message, its reply, and when the wait for it ends.
        self._awaited: tuple[int, int] | None = None
        self._answered = asyncio.Event()
        self._wait_until = 0.0
        # The bed holds the start of a frame whose end was never written.
        self._cut = False
        # Set once. Each connection has its own controller.
        self._link_lost = asyncio.Event()

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    # Startup

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Listen for replies, as the app does, and end what a lost link left running."""
        client = self.client
        if client is None:
            raise BedNotConnectedError
        self._writer = _characteristic(client, codec.WRITE_SERVICE, codec.WRITE)
        await self.start_notify()
        await self._send_owed(track=False)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        if (client := self.client) is None:
            raise BedNotConnectedError
        notifier = _characteristic(client, codec.NOTIFY_SERVICE, codec.NOTIFY)
        async with self._ble_lock:
            await client.start_notify(notifier, self._on_notify)

    async def stop_notify(self) -> None:
        await super().stop_notify()
        client = self.client
        if client is not None and client.is_connected:
            notifier = _characteristic(client, codec.NOTIFY_SERVICE, codec.NOTIFY)
            async with self._ble_lock:
                await client.stop_notify(notifier)

    def on_disconnect(self) -> None:
        self._link_lost.set()

    def _on_notify(self, _char: BleakGATTCharacteristic, data: bytearray) -> None:
        for reply in self._receiver.feed(bytes(data)):
            if (reply.sequence, reply.message) != self._awaited:
                continue
            self._awaited = None
            self._answered.set()
            if reply.status:
                _LOGGER.debug("The bed answered message %#06x with status %d", reply.message, reply.status)

    # Writes

    async def _wait(self, seconds: float, *events: asyncio.Event) -> None:
        """Wait for the first of these events, at most this long."""
        endings = [asyncio.create_task(event.wait()) for event in events]
        try:
            await asyncio.wait(
                endings, timeout=max(0, seconds), return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for ending in endings:
                ending.cancel()

    async def _send(
        self,
        request: codec.Request,
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
        track: bool = True,
    ) -> None:
        """Write one frame once the bed answered the last one, or its wait is over."""
        if self._cut:
            # The bed joins the next frame to the half it holds, and drops both.
            await self._send_whole(codec.stop(self._session.place), asyncio.Event(), track=False)
        await self._send_whole(request, cancel, on_submit=on_submit, track=track)

    async def _send_whole(
        self,
        request: codec.Request,
        cancel: asyncio.Event,
        *,
        on_submit: Callable[[], None] | None = None,
        track: bool,
    ) -> None:
        if self._awaited is not None:
            await self._wait(
                self._wait_until - asyncio.get_running_loop().time(),
                self._answered, cancel, self._link_lost,
            )
        if cancel.is_set():
            note_frame_skipped()
            return
        # A cancelled caller must not leave half a frame: the bed would join STOP to it.
        await settled(self._write_frame(request, cancel, on_submit, track))

    async def _write_frame(
        self,
        request: codec.Request,
        cancel: asyncio.Event,
        on_submit: Callable[[], None] | None,
        track: bool,
    ) -> None:
        client, writer = self.client, self._writer
        if client is None or writer is None:
            raise BedNotConnectedError
        sequence = self._session.sequence
        frame = request.frame(sequence)
        submitted = False

        def submit() -> None:
            nonlocal submitted
            submitted = self._cut = True
            self._session.sequence = (sequence + 1) % codec.SEQUENCES
            self._awaited = (sequence, request.message)
            self._answered.clear()
            if on_submit is not None:
                on_submit()

        for index, piece in enumerate(codec.pieces(frame)):
            if index:
                await asyncio.sleep(codec.PIECE_GAP_MS / 1000)
            await self._write_gatt_with_retry(
                codec.WRITE, piece, cancel_event=asyncio.Event() if index else cancel,
                characteristic=writer, expected_client=client,
                # Android's default for the characteristic, which the app never changes.
                response="write-without-response" not in writer.properties,
                on_submit=None if index else submit, write_timeout=_WRITE_TIMEOUT,
                track_command_write=track,
            )
            if not submitted:
                return
        self._cut = False
        self._wait_until = (
            asyncio.get_running_loop().time() + codec.reply_wait_ms(frame) / 1000
        )

    async def _send_owed(self, *, track: bool) -> None:
        owed = self._session.owed
        for request in tuple(owed):
            await self._send(request, asyncio.Event(), track=track)
            if self._link_lost.is_set():
                # A write without response can return although the bed never got it.
                raise BedNotConnectedError
            if request in owed:
                owed.remove(request)

    async def _end(self, request: codec.Request, *, track: bool = False) -> None:
        """End something, on a new link if its own was lost.

        The bed moves until STOP, and nothing shows that a lost link ends it.
        """
        owed = self._session.owed
        if request not in owed:
            owed.append(request)
        try:
            await self._send_owed(track=track)
            return
        except (BleakError, OSError):
            _LOGGER.debug("Could not stop on the original link, reconnecting", exc_info=True)
        try:
            # A new connection starts by sending what is owed.
            if not await self._coordinator.async_ensure_connected(reset_timer=False):
                raise BedNotConnectedError
            if owed:
                controller = self._coordinator.controller
                if controller is None:
                    raise BedNotConnectedError
                await require_controller(controller, MokPlanetController)._send_owed(track=False)
        except (BleakError, OSError) as err:
            raise BedNotConnectedError("bed_stop_unconfirmed") from err

    async def _run(
        self,
        start: codec.Request,
        end: codec.Request,
        duration_ms: int | None = None,
        *,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        """Start something and always end it: when its time is up, and on any earlier ending.

        Without a duration the bed ends it itself, unless the press did not get through whole.
        """
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started: float | None = None
        finished = False

        def submitted() -> None:
            nonlocal started
            started = loop.time()
            if on_submit is not None:
                on_submit()

        async def release() -> None:
            if started is not None and not finished:
                await self._end(end)

        await self._send_owed(track=False)
        async with self.releasing(release):
            await self._send(start, cancel, on_submit=submitted)
            if started is None:
                return
            if duration_ms is None:
                finished = not cancel.is_set()
                return
            await self._wait(started + duration_ms / 1000 - loop.time(), cancel, self._link_lost)
            if self._link_lost.is_set():
                raise BedNotConnectedError

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    # Movement

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.MOVEMENTS)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in app.MOVEMENTS:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("hold_lease_duration", min=1, max=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    def _pressed(self, place: int) -> None:
        self._session.place = place

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        place, up = app.MOVEMENTS[control]
        await self._run(
            codec.movement(place, up=up), codec.stop(place), self.leased_hold_ms(duration_ms),
            on_submit=partial(self._pressed, place),
        )

    async def stop_all(self) -> None:
        await self._end(codec.stop(self._session.place), track=True)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                motor, motor,
                lambda ctrl: ctrl.hold_control(up, app.TAP_MS),
                lambda ctrl: ctrl.hold_control(down, app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=app.TAP_MS),
                timed_move_fn=lambda ctrl, raises, ms: ctrl.hold_control(up if raises else down, ms),
            )

        return tuple(spec(motor) for motor in app.PLACES)

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.TAP_MS)

    async def move_head_up(self) -> None:
        raise self.not_supported("independent head movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("independent foot movement")

    move_head_down = move_head_up
    move_feet_down = move_feet_up
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    # Modes

    async def start_mode(self, name: str) -> None:
        """Send a mode's one frame. The bed runs it until it is done or gets STOP."""
        await self._run(
            codec.mode(app.MODES[name]), codec.stop(codec.EVERYTHING),
            on_submit=partial(self._pressed, codec.EVERYTHING),
        )

    async def preset_flat(self) -> None:
        await self.start_mode("flat")

    @property
    def supports_preset_reading(self) -> bool:
        return True

    async def preset_reading(self) -> None:
        await self.start_mode("reading")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("saved positions")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("saved positions")

    async def demonstrate_anti_snore(self) -> None:
        """Run the app's demonstration for a while. The app itself never times it out."""
        await self._run(
            codec.anti_snore_demo(True), codec.anti_snore_demo(False), app.ANTI_SNORE_DEMO_MS
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def mode(ctrl: BedController, *, name: str) -> None:
            await require_controller(ctrl, MokPlanetController).start_mode(name)

        buttons = [
            catalog_button(
                f"mok_planet_{name}", label, partial(mode, name=name), kind=Kind.PRESET,
                invalidates_position=True,
            )
            for name, label in _BUTTONS.items()
        ]
        # A demonstration is there to try once, not for the dashboard.
        buttons.append(catalog_button(
            "mok_planet_anti_snore_demo", "Demonstrate anti-snore",
            lambda ctrl: require_controller(ctrl, MokPlanetController).demonstrate_anti_snore(),
            kind=Kind.EXTRA, invalidates_position=True,
        ))
        return tuple(button for button in buttons if button is not None)
