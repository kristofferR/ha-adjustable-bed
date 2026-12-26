"""Keeson controls bound to an admitted BLE connection."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, ClassVar, Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...address_lock import async_get_connect_lock
from ...codec import keeson as codec
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
)
from ...errors import BedNotConnectedError
from ...profiles import keeson_qualified as qualified
from ...profiles.keeson import PRESET_NAMES
from ...profiles.keeson_qualified import Receiver, Roles
from ..base import BedController
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec
from ..proxy_write import esphome_peer, write_proxy_response
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak_esphome.backend.client import ESPHomeClient

    from ..lifecycle import ControllerSession

WRITE_TIMEOUT: Final = 3.0


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    generation: int
    roles: Roles
    backend: object
    proxy: ESPHomeClient | None


class _HoldEnded(Exception):
    """The command lost admission before a write could be submitted."""


class _RefreshRejected(Exception):
    """BlueZ explicitly rejected this tick before transmitting it."""


def _preset_action(key: str) -> Callable[[BedController], Coroutine[object, object, None]]:
    async def recall(controller: BedController) -> None:
        await cast(QualifiedKeesonController, controller)._preset(key)

    return recall


class QualifiedKeesonController(BedController):
    """Write controls only on the receiver's qualified link."""

    receiver: ClassVar[Receiver]
    moves: ClassVar[Mapping[str, int]]
    presets: ClassVar[Mapping[str, tuple[int, str]]]
    word_order: ClassVar[codec.ByteOrder] = "little"
    _release_attempts: ClassVar[int] = 1
    _sync_clock_on_connect: ClassVar[bool] = True
    _skip_busy_refreshes: ClassVar[bool] = False
    _link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return KEESON_BASE_WRITE_CHAR_UUID

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({self.control_characteristic_uuid, KEESON_BASE_NOTIFY_CHAR_UUID})

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if (
            client is None
            or not session.is_current()
            or not self.receiver.is_confirmed(self._coordinator.entry.data, self._coordinator.address)
        ):
            raise BedNotConnectedError
        roles = self.receiver.resolve_roles(client, self._coordinator.address)
        link = self._link = _Link(
            client, self._coordinator.connection_generation, roles, getattr(client, "_backend", None),
            esphome_peer(client, self._coordinator.address) if self.receiver.proxy_response_writes else None,
        )
        if self.supports_clock_sync and self._sync_clock_on_connect:
            await self._write_clock(link, startup=True)
            await asyncio.sleep(qualified.CLOCK_SETTLE_S)
        self._require_current(link)

    def on_disconnect(self) -> None:
        self._link = None

    def _require_current(self, link: _Link) -> None:
        if (
            self._link is not link
            or self.client is not link.client
            or not link.client.is_connected
            or self._coordinator.connection_generation != link.generation
        ):
            raise BedNotConnectedError
        if self.receiver.proxy_response_writes and esphome_peer(
            link.client, self._coordinator.address,
        ) is not link.proxy:
            raise BedNotConnectedError
        if self.receiver.bounded_writes and (
            link.client.address.upper() != self._coordinator.address.upper()
            or getattr(link.client, "_backend", None) is not link.backend
        ):
            raise BedNotConnectedError

    def _connection(self) -> _Link:
        link = self._link
        if link is None:
            raise BedNotConnectedError
        self._require_current(link)
        return link

    async def _write(
        self,
        link: _Link,
        data: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        cleanup: bool = False,
        skip_bluez_busy: bool = False,
        command_factory: Callable[[], bytes] | None = None,
    ) -> None:
        guarded = deadline is not None or self.receiver.bounded_writes
        # A release owns its deadline and event even if the movement was cancelled.
        context = current_command_context() if guarded and not cleanup else None
        caller_is_cancelling = capture_caller_cancellation() if not cleanup else None
        write_deadline = (
            asyncio.get_running_loop().time() + WRITE_TIMEOUT
            if self.receiver.bounded_writes else None
        )

        def check() -> None:
            self._require_current(link)
            if not guarded:
                return
            now = asyncio.get_running_loop().time()
            if cancel.is_set() or (caller_is_cancelling is not None and caller_is_cancelling()) or (
                deadline is not None and now >= deadline
            ) or (
                context is not None
                and (
                    (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (
                        context.caller_is_cancelling is not None
                        and context.caller_is_cancelling()
                    )
                )
            ):
                note_frame_skipped()
                raise _HoldEnded
            if write_deadline is not None and now >= write_deadline:
                note_frame_skipped()
                raise TimeoutError

        def dispatch() -> None:
            check()
            if on_submit is not None:
                on_submit()

        backend = native_bluez_backend(link.client) if guarded else None
        proxy = link.proxy if link.roles.response else None
        owner = asyncio.current_task()

        def reject_refresh() -> None:
            # A definite InProgress reply ends this tick before BlueZ can retry it.
            raise _RefreshRejected

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.roles.writer, outbound, response=link.roles.response,
                admit=check, on_submit=on_submit,
                on_rejected=reject_refresh if skip_bluez_busy else None,
                track_command_write=track,
            )

        async def proxy_write(outbound: bytes) -> None:
            assert proxy is not None
            lock = async_get_connect_lock(self._coordinator.hass, self._coordinator.address)
            await write_proxy_response(
                link.client, proxy, lock, link.roles.writer, outbound,
                asyncio.get_running_loop().time() + WRITE_TIMEOUT,
                admit=check, on_submit=on_submit, owner=owner, release=cleanup,
            )

        writer = bluez_write if backend is not None else proxy_write if proxy is not None else None
        await self._write_gatt_with_retry(
            link.roles.writer.uuid,
            data,
            cancel_event=cancel,
            response=link.roles.response,
            characteristic=link.roles.writer,
            expected_client=link.client,
            before_write=check,
            command_factory=command_factory,
            track_command_write=track,
            settle_write=True,
            write_timeout=WRITE_TIMEOUT if proxy is None else None,
            on_submit=dispatch if writer is None else None,
            write_operation=writer,
        )

    async def _attempts(
        self,
        link: _Link,
        frame: bytes,
        count: int,
        cancel: asyncio.Event,
        *,
        cleanup: bool = False,
        track: bool = True,
        command_factory: Callable[[], bytes] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        failure: BleakError | TimeoutError | BedNotConnectedError | None = None
        for _ in range(count):
            try:
                await self._write(
                    link, frame, cancel, cleanup=cleanup, track=track,
                    command_factory=command_factory, on_submit=on_submit,
                )
            except (BleakError, TimeoutError) as err:
                # The other attempt is still useful on the original link.
                failure = failure or err
            except BedNotConnectedError as err:
                # So is a release after a write nobody confirmed there.
                if not cleanup:
                    raise
                failure = failure or err
        if failure is not None:
            raise failure

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = qualified.REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("unscoped repeated writes")
        try:
            await self._write(
                self._connection(), command, cancel_event or self._coordinator.cancel_command
            )
        except _HoldEnded:
            return

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side",
                    press_hold_ms=None, timed_move=False,
                ),
            )
            for spec in super().motor_control_specs
            if f"{spec.key}_up" in self.moves and f"{spec.key}_down" in self.moves
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.moves)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        raise self.not_supported("timed movement")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.moves:
            raise self.not_supported(control)
        await self._hold_word(self.moves[control], self.leased_hold_ms(duration_ms))

    def _control_frame(self, word: int) -> bytes:
        return codec.frame(word, order=self.word_order)

    async def _hold_word(self, word: int, duration_ms: int, *, motor: bool = True) -> None:
        context = current_command_context()
        if context is not None:
            context.hold_owns_release = True
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        link = self._connection()
        data = self._control_frame(word)
        loop = asyncio.get_running_loop()
        execution = self.execution
        streaming = execution.hold == "stream"
        duration_ms = min(duration_ms, execution.hold_ceiling_ms or qualified.TAP_MS)
        interval = qualified.REFRESH_MS / 1000
        started = loop.time()
        deadline = started + duration_ms / 1000
        # Long latched presses still have a short window for admitting the start.
        write_deadline = (
            min(deadline, started + qualified.TAP_MS / 1000)
            if execution.hold == "latched" else deadline
        )
        next_tick = started
        possibly_delivered = False

        def mark_submitted() -> None:
            nonlocal next_tick, possibly_delivered
            # Time spent waiting for the wire lane must not shorten the refresh interval.
            next_tick = loop.time() + interval
            possibly_delivered = True

        async def refresh() -> None:
            nonlocal possibly_delivered
            attempts = range(0, duration_ms, qualified.REFRESH_MS) if streaming else (0,)
            for offset in attempts:
                if self._skip_busy_refreshes and offset:
                    wait = started + offset / 1000 - loop.time()
                    if wait < 0:
                        note_frame_skipped()
                        continue
                    await asyncio.sleep(wait)
                earlier_delivery_possible = possibly_delivered
                try:
                    await self._write(
                        link, data, cancel, deadline=write_deadline, on_submit=mark_submitted,
                        skip_bluez_busy=self._skip_busy_refreshes,
                    )
                except _RefreshRejected:
                    possibly_delivered = earlier_delivery_possible
                    note_frame_skipped()
                    # The settled rejection can take precedence over cancellation.
                    task = asyncio.current_task()
                    if cancel.is_set() or (task is not None and task.cancelling()):
                        raise asyncio.CancelledError from None
                if not self._skip_busy_refreshes:
                    await asyncio.sleep(max(0, (min(deadline, next_tick) if streaming else deadline) - loop.time()))
            if self._skip_busy_refreshes and (wait := deadline - loop.time()) > 0:
                await asyncio.sleep(wait)

        async def release() -> None:
            if not motor or not possibly_delivered:
                return
            try:
                self._require_current(link)
                await self._release_movement(link, track=False)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            try:
                await self._await_hold_refresh(refresh(), cancel, deadline)
            except _HoldEnded:
                return

    async def _release_movement(self, link: _Link, *, track: bool) -> None:
        await self._attempts(
            link, self._movement_release_frame(), self._release_attempts, asyncio.Event(),
            track=track, cleanup=True,
        )

    def _movement_release_frame(self) -> bytes:
        return self._control_frame(codec.RELEASE)

    async def _await_hold_refresh(
        self, refresh: Coroutine[object, object, None], cancel: asyncio.Event, deadline: float,
    ) -> None:
        timeout = asyncio.timeout_at(deadline)
        try:
            async with timeout:
                await cancellable(refresh, cancel)
        except TimeoutError:
            if not timeout.expired():
                raise
        except asyncio.CancelledError:
            task = asyncio.current_task()
            if not cancel.is_set() or (task is not None and task.cancelling()):
                raise

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", qualified.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", qualified.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", qualified.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", qualified.TAP_MS)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        """The scheduler fences the hold, which owns the only release write."""

    async def _stop_link(self, *, require_completed_release: bool = False) -> None:
        """Release this link unless the active or preempted hold satisfies STOP."""
        if (context := current_command_context()) is not None and any(
            owner.cleanup_stop_sent if require_completed_release else owner.hold_owns_release
            for owner in (context, *context.preempted_contexts)
        ):
            return
        await self._release_movement(self._connection(), track=True)

    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_head_stop = stop_all
    move_feet_stop = stop_all

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"preset_{key}" for key in self.presets)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return unique_buttons(
            catalog_button(
                f"preset_{key}", label, _preset_action(key), kind=Kind.PRESET,
                invalidates_position=True,
            )
            for key, (_, label) in self.presets.items()
        )

    async def _send_word(self, word: int) -> None:
        await self.write_command(self._control_frame(word))

    async def _preset(self, key: str) -> None:
        preset = self.presets.get(key)
        if preset is None:
            raise self.not_supported(f"the {PRESET_NAMES.get(key, key)} preset")
        await self._send_word(preset[0])

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("programming memory presets")

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def _write_clock(self, link: _Link, *, startup: bool = False) -> None:
        cancel = asyncio.Event() if startup else self._coordinator.cancel_command
        await self._write(link, codec.clock(dt_util.now()), cancel, track=not startup)

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise self.not_supported("clock synchronization")
        await self._write_clock(self._connection())


class QualifiedPresetStopController(QualifiedKeesonController, RunningPosition):
    """Interrupt one-shot presets on receivers with a direction-key release."""

    _stop_on_idle: ClassVar[bool] = False
    tap_hold_s = qualified.REFRESH_MS / 1000

    def _supersedes_position(self, frame: bytes) -> bool:
        return any(
            frame == self._control_frame(word)
            for key, word in self.moves.items()
            if key.endswith(("_up", "_down"))
        )

    def _recalls_word(self, word: int) -> bool:
        return any(word == preset for preset, _ in self.presets.values())

    async def _send_word(self, word: int) -> None:
        if not self._recalls_word(word):
            await super()._send_word(word)
            return
        try:
            await self._write(
                self._connection(),
                self._control_frame(word),
                self._coordinator.cancel_command,
                on_submit=self._position_started,
            )
        except _HoldEnded:
            return

    async def stop_all(self) -> None:
        if not self._position_may_run:
            if self._stop_on_idle:
                await self._stop_link()
            return
        link = self._connection()
        frame = self._control_frame(self.moves["back_up"])
        await self._press_then_stop(
            lambda: self._write(link, frame, asyncio.Event(), cleanup=True),
            lambda: self._release_movement(link, track=True),
            repeat=True,
        )

    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all
