"""One SleepyQ connection: two-part writes, answers and what the bed has reported."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.util import dt as dt_util

from ...codec import shus
from ...codec import sleepyq as wire
from ...codec.sleepyq import Record
from ...command_scheduler import note_frame_skipped
from ...diagnostic_payloads import format_payload
from ...errors import BedCommandTimedOutError, BedNotConnectedError
from ...profiles import sleepyq as app
from ..aireloom_adapt.mattress import MattressController
from ..cancellation import cancellable
from . import state

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_PLAIN = (shus.WRITE_UUID, shus.NOTIFY_UUID)
_ENCRYPTED = (wire.WRITE_UUID, wire.NOTIFY_UUID)


def find_route(
    client: BleakClient, name: str | None
) -> tuple[bool, BleakGATTCharacteristic, BleakGATTCharacteristic] | None:
    """Whether the plain protocol applies, with its write and notify characteristics.

    The name decides, as in the app. A receiver that only has the other
    protocol's characteristics gets that one.
    """
    found: dict[str, BleakGATTCharacteristic] = {}
    for service in client.services:
        for characteristic in service.characteristics:
            found.setdefault(characteristic.uuid.lower(), characteristic)
    plain_first = name is not None and not app.encrypted(name)
    for plain in (plain_first, not plain_first):
        write, notify = _PLAIN if plain else _ENCRYPTED
        if write in found and notify in found:
            return plain, found[write], found[notify]
    return None


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    plain: bool
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    encrypted_stream: wire.Stream = field(default_factory=wire.Stream)
    plain_stream: shus.Stream = field(default_factory=shus.Stream)
    changed: asyncio.Event = field(default_factory=asyncio.Event)
    answered: asyncio.Event = field(default_factory=asyncio.Event)
    # What this connection's bed has reported. None is not reported yet.
    mode: int | None = None
    lift: tuple[int, ...] | None = None
    positions: dict[str, int | None] = field(default_factory=dict)
    # Accepted targets the bed has not reported yet, and when they were sent.
    targets: dict[str, tuple[int, float]] = field(default_factory=dict)
    # The last head and foot sent, to recognise a report that repeats them.
    sent: tuple[int, int] | None = None
    firmness: tuple[int, ...] | None = None
    automatic: tuple[int, int] | None = None
    snore: tuple[wire.Snore, wire.Snore] | None = None
    alarms: tuple[int, int] | None = None
    top_up: tuple[int, int, int] | None = None
    started: bool = False
    automatic_read: bool = False


class SleepyQLink(MattressController):
    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        lift: app.Lift,
        name: str | None,
        account: bytes | None,
        *,
        plain: bool,
    ) -> None:
        super().__init__(coordinator)
        self.lift = lift
        self.plain = plain
        self._ble_name = name
        self._account = account
        self._link: Link | None = None
        self._private = False

    @property
    def control_characteristic_uuid(self) -> str:
        return (_PLAIN if self.plain else _ENCRYPTED)[0]

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({shus.NOTIFY_UUID, wire.NOTIFY_UUID})

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        """The key is public, so a frame with personal data stays out of traces."""
        return None if self._private else format_payload(command)

    # --- Session -------------------------------------------------------------

    def current(self, link: Link) -> bool:
        return (
            self._link is link
            and link.client is self.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def check(self, link: Link) -> None:
        if not self.current(link):
            note_frame_skipped()
            raise BedNotConnectedError

    @property
    def link(self) -> Link:
        if self._link is None or not self.current(self._link):
            note_frame_skipped()
            raise BedNotConnectedError
        return self._link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            self._notify_callback = callback
            if self._link is not None and self.current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            if (found := find_route(client, self._ble_name)) is None:
                raise BedNotConnectedError("sleepyq_receiver")
            link = self._link = Link(client, self._coordinator.connection_generation, *found)
            self.plain = link.plain

            def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self.current(link):
                    self._receive(link, bytes(data))

            try:
                await client.start_notify(link.notify, receive)
                self.check(link)
            except BaseException:
                self.on_disconnect()
                raise

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is None:
            return
        link.changed.set()
        link.answered.set()
        self.forward_controller_state_updates(*(key(None) for key in state.LIVE))

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            self.on_disconnect()
            if link is not None and link.client.is_connected:
                await link.client.stop_notify(link.notify)

    # --- Writes --------------------------------------------------------------

    async def _write(
        self,
        link: Link,
        data: bytes,
        *,
        track: bool,
        sent: Callable[[], None] | None = None,
        guard: Callable[[Link], None] | None = None,
    ) -> None:
        def check() -> None:
            self.check(link)
            if guard is not None:
                guard(link)

        await self._write_gatt_with_retry(
            link.write.uuid,
            data,
            # The app leaves the write type to the characteristic.
            response="write-without-response" not in link.write.properties,
            characteristic=link.write,
            expected_client=link.client,
            before_write=check,
            track_command_write=track,
            settle_write=True,
            write_timeout=app.WRITE_TIMEOUT,
            on_submit=sent,
        )
        if self._coordinator.cancel_command.is_set():
            raise asyncio.CancelledError

    async def _wait_until(self, link: Link, event: asyncio.Event, deadline: float) -> bool:
        """Whether ``event`` came before the deadline. Stop and a lost link end the wait."""
        try:
            async with asyncio.timeout_at(deadline):
                await cancellable(event.wait(), self._coordinator.cancel_command)
        except TimeoutError:
            pass
        self.check(link)
        return event.is_set()

    async def _write_frame(
        self,
        link: Link,
        frame: bytes,
        tail_delay: float,
        *,
        track: bool,
        sent: Callable[[], None] | None = None,
        guard: Callable[[Link], None] | None = None,
    ) -> None:
        """Send one encrypted frame in the app's two parts.

        Stopping between them leaves the second unsent. The bed then never has a
        complete frame, so it does not act on it.
        """
        tail_at = asyncio.get_running_loop().time() + tail_delay
        try:
            await self._write(link, frame[: wire.FIRST_WRITE], track=track, guard=guard)
            await self._wait_until(link, asyncio.Event(), tail_at)
        except BaseException:
            if track:
                note_frame_skipped()
            raise
        await self._write(link, frame[wire.FIRST_WRITE :], track=track, sent=sent, guard=guard)

    async def send(
        self,
        link: Link,
        frame: bytes,
        *,
        track: bool = True,
        private: bool = False,
        sent: Callable[[], None] | None = None,
        guard: Callable[[Link], None] | None = None,
    ) -> float:
        """Send one command and return when it started.

        ``sent`` runs just before its last write, since the bed can report before
        that write returns. ``guard`` can refuse each write right before it goes out.

        An encrypted command is repeated until the bed accepts it, at most five
        times. Unlike the app, each command has its own five tries. A waiting
        command ends the repeats, so none can bring back an older setting.
        """

        def last_write() -> None:
            # An answer that came before the frame was whole belongs to another one.
            link.answered.clear()
            if sent is not None:
                sent()

        self.check(link)
        loop = asyncio.get_running_loop()
        started = loop.time()
        self._private = private
        try:
            if link.plain:
                await self._write(link, frame, track=track, sent=sent, guard=guard)
                return started
            for attempt in range(app.ATTEMPTS):
                if attempt and self._coordinator.command_scheduler.has_pending:
                    break
                started = loop.time()
                await self._write_frame(
                    link, frame, app.TAIL_DELAY, track=track, sent=last_write, guard=guard
                )
                if await self._wait_until(link, link.answered, started + app.ANSWER_SECONDS):
                    return started
        finally:
            self._private = False
        raise BedCommandTimedOutError

    async def read_automatic(self, link: Link) -> None:
        """Ask for the automatic modes. The app sends this once and awaits no answer."""
        await self._write_frame(
            link, wire.AUTOMATIC_QUERY, app.QUERY_TAIL_DELAY, track=False
        )

    async def reported(self, link: Link, ready: Callable[[], bool], seconds: float) -> bool:
        """Wait for the bed to report something this connection does not know yet."""
        deadline = asyncio.get_running_loop().time() + seconds
        while not ready():
            link.changed.clear()
            if not await self._wait_until(link, link.changed, deadline):
                return False
        return True

    async def send_clock(self, link: Link, *, track: bool = False) -> None:
        if self._account is None:
            return
        frame = (
            shus.clock(dt_util.now(), self._account)
            if link.plain
            else wire.clock(int(dt_util.utcnow().timestamp()), self._account)
        )
        await self.send(link, frame, track=track, private=True)

    # --- Reports -------------------------------------------------------------

    def _receive(self, link: Link, data: bytes) -> None:
        # Both protocols mix heart and breathing rates into their reports.
        self.forward_raw_notification(link.notify.uuid, data, log_payload=False)
        if link.plain:
            for event in link.plain_stream.feed(data):
                self._plain_report(link, event)
        else:
            for kind, value in link.encrypted_stream.feed(data):
                self._encrypted_report(link, kind, value)
        link.changed.set()

    def _plain_report(self, link: Link, event: shus.Notification) -> None:
        match event:
            case shus.Body():
                self.forward_controller_state_updates(
                    *state.rates((event.heart, event.breath), None)
                )
            case shus.Vitals():
                self.forward_controller_state_updates(
                    *state.rates(None, (event.heart, event.breath))
                )
            case shus.Settings(positions=positions, mode=mode, inflation=inflation):
                self._lift_report(link, positions)
                link.mode = mode
                link.top_up = (inflation.hour, inflation.minute, inflation.days)
                self.forward_controller_state_updates(
                    *state.modes(mode), *state.top_up(*link.top_up)
                )
            case shus.Waist(anti_snore=int() as strength):
                label = next((k for k, v in app.STRENGTHS.items() if v == strength), None)
                self.forward_controller_state_updates(state.STRENGTH["left"](label))

    def _encrypted_report(self, link: Link, kind: int, value: bytes) -> None:
        size = len(value)
        match kind:
            case Record.ACK if size and value[0]:
                link.answered.set()
            case Record.LIFT if size >= 4:
                self._lift_report(link, tuple(value[:4]))
            case Record.MODE if size:
                link.mode = value[0]
                self.forward_controller_state_updates(*state.modes(value[0]))
            case Record.TOP_UP if size >= 3:
                link.top_up = (value[0], value[1], value[2])
                self.forward_controller_state_updates(*state.top_up(*link.top_up))
            case Record.WAKE if size >= 2:
                link.alarms = (value[0], value[1])
                self.forward_controller_state_updates(
                    *(state.ALARMS[s](n) for s, n in zip(app.SIDES, link.alarms, strict=True))
                )
            case Record.SNORE if size >= 8:
                self.show_snore(
                    link,
                    (value[0], value[1], int.from_bytes(value[2:4], "big")),
                    (value[4], value[5], int.from_bytes(value[6:8], "big")),
                )
            case Record.ZONES if size >= 16:
                link.firmness = tuple(min(100, level) for level in wire.words(value[:16]))
                self.forward_controller_state_updates(
                    *(
                        key(level or None)
                        for key, level in zip(state.FIRMNESS.values(), link.firmness, strict=True)
                    )
                )
            case Record.PRESSURES if size >= 16:
                self.forward_controller_state_updates(
                    *(
                        key(0 if level > 30000 else level)
                        for key, level in zip(
                            state.PRESSURE.values(), wire.words(value[:16]), strict=True
                        )
                    )
                )
            case Record.PUMP if size >= 10:
                self.forward_controller_state_updates(
                    *(state.ADJUSTING[s](step != 0) for s, step in zip(app.SIDES, value[8:10], strict=True))
                )
            case Record.EXPERIENCE if size:
                self.forward_controller_state_updates(state.EXPERIENCE(value[0] == 1))
            case Record.AUTOMATIC if size >= 2:
                link.automatic = (value[0], value[1])
                self.forward_controller_state_updates(
                    *(
                        state.AUTOMATIC[s](app.AUTOMATIC_REPORTED.get(mode))
                        for s, mode in zip(app.SIDES, link.automatic, strict=True)
                    )
                )
            case Record.MAINBOARD | Record.BLUETOOTH if size:
                key = state.MAINBOARD if kind == Record.MAINBOARD else state.BLUETOOTH
                text = value.decode("ascii", "replace").strip("\x00 ")
                self.forward_controller_state_updates(key(text if text.isprintable() else None))
            case Record.RATES if size >= 2:
                both = (value[0], value[1])
                self.forward_controller_state_updates(*state.rates(both, both))
            case Record.VITALS | Record.VITALS_2 if size >= 5:
                self.forward_controller_state_updates(
                    *state.rates((value[0], value[1]), (value[3], value[4]))
                )
            case Record.VITALS_WIDE if size >= 27:
                self.forward_controller_state_updates(
                    *state.rates((value[0], value[1]), (value[25], value[26]))
                )

    def show_snore(self, link: Link, left: wire.Snore, right: wire.Snore) -> None:
        link.snore = (left, right)
        self.forward_controller_state_updates(
            *state.snore("left", left, self._ble_name),
            *state.snore("right", right, self._ble_name),
        )

    def _lift_report(self, link: Link, report: tuple[int, ...]) -> None:
        if self.lift is app.Lift.NONE:
            return
        link.lift = report
        found = app.positions(report, self.lift, plain=link.plain)
        if "back" in found and found["back"] is None and report[0] <= 20:
            ordered = app.command_order(report)
            if ordered == link.sent:
                found["back"] = ordered[0]
        link.positions = found
        link.targets = {
            axis: target for axis, target in link.targets.items() if target[0] != found.get(axis)
        }
        self._coordinator.clear_position_feedback(
            [axis for axis, value in found.items() if value is None]
        )
        if self._notify_callback is not None:
            for axis, value in found.items():
                if value is not None:
                    self._notify_callback(axis, float(value))

    def lift_values(self, link: Link) -> Mapping[str, int]:
        """Where each part is or is going, as far as this connection knows.

        A report can show a part on its way, so a recent target counts until the
        bed reports it. After that the bed may have been moved by its remote.
        """
        now = asyncio.get_running_loop().time()
        known = {axis: value for axis, value in link.positions.items() if value is not None}
        for axis, (target, sent_at) in link.targets.items():
            if link.lift is None or now - sent_at <= app.TARGET_SECONDS:
                known[axis] = target
        return known
