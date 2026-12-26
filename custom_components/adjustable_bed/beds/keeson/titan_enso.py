"""Titan by Enso's three-axis controls on the owner-selected receiver."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, cast

from bleak.exc import BleakError

from ...card import CARD_MASSAGE
from ...command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ...errors import BedNotConnectedError
from ...profiles import enso as app
from ...profiles.keeson_qualified import TITAN_RECEIVER
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable
from ..entity_specs import ControllerButtonSpec, ControllerHoldSpec
from ..gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from .enso import EnsoController, _Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_GATT_TIMEOUT = 3.0


class _CommandEnded(Exception):
    """An admitted control expired before crossing the write boundary."""


class TitanEnsoController(EnsoController):
    """Use the shared Enso controls with Titan's timing and link admission."""

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, "3")
        self.profile = app.TITAN
        self.position_frames = frozenset(self._build_command(word) for word in self.profile.presets.values())
        # Held memory keys also replace a preceding one-shot position.
        self.motor_frames = frozenset(
            self._build_command(word)
            for key, word in app.TITAN_HELD_WORDS.items() if key != "timer_memory_page"
        )

    @property
    def requires_notification_channel(self) -> bool:
        return False

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return True

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({app.WRITE_UUID, app.NOTIFY_UUID})

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(app.TITAN_HELD_WORDS)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return 1, app.REFRESH_MS

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *super().controller_button_specs,
            ControllerButtonSpec(
                "titan_enso_timer_hold",
                "Hold massage timer",
                lambda c: cast(TitanEnsoController, c).action("timer_memory_page"),
                translation_key="titan_enso_timer_hold",
                card=CARD_MASSAGE,
                hold=ControllerHoldSpec("timer_memory_page"),
            ),
        )

    async def rename_device(self, name: str) -> None:
        try:
            await super().rename_device(name)
        except _CommandEnded:
            return  # Cancelled before crossing the write boundary.

    async def _step(self, word: int) -> None:
        """Only the app's explicit massage buttons have Titan semantics."""
        raise self.not_supported("this massage control")

    async def async_discover_capabilities(self) -> None:
        """Bind in the startup hook after the coordinator assigns the connection generation."""

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError("titan_enso_receiver")
        address = self._coordinator.address.upper()
        TITAN_RECEIVER.require_confirmation(
            TITAN_RECEIVER.is_confirmed(self._coordinator.entry.data, address)
        )
        TITAN_RECEIVER.require_candidate(self._coordinator.hass, address)
        roles = TITAN_RECEIVER.resolve_roles(client, address)
        link = self._link = _Link(
            client, roles.writer, roles.notify, address, roles.response,
            self._coordinator.connection_generation, getattr(client, "_backend", None),
        )
        if roles.notify is not None:
            try:
                async with asyncio.timeout(_GATT_TIMEOUT):
                    await self.start_notify()
            except (BleakError, TimeoutError):
                _LOGGER.debug("Titan by Enso feedback subscription unavailable", exc_info=True)
        self._live(link)

    def _live(self, link: _Link | None = None) -> _Link:
        selected = self._link if link is None else link
        if selected is None or not self._is_live(selected):
            raise BedNotConnectedError("titan_enso_receiver")
        return selected

    def _handle_status_notification(self, uuid: str, data: bytes) -> None:
        if data:
            super()._handle_status_notification(uuid, data)

    async def _send(
        self, link: _Link, frame: bytes, cancel: asyncio.Event, *,
        cleanup: bool = False,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        context = current_command_context() if not cleanup else None
        caller_cancelling = capture_caller_cancellation()
        interrupted = False
        submitted = False

        def mark_interrupted() -> None:
            nonlocal interrupted
            interrupted = True

        def admit() -> None:
            self._live(link)
            now = asyncio.get_running_loop().time()
            if not cleanup and (
                cancel.is_set() or interrupted or caller_cancelling()
                or (deadline is not None and now >= deadline)
                or (
                    context is not None and (
                        (context.hold_deadline is not None and now >= context.hold_deadline)
                        or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                    )
                )
            ):
                note_frame_skipped()
                raise _CommandEnded

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if on_submit is not None:
                on_submit()

        def dispatch() -> None:
            admit()
            mark_submitted()

        def native_submitted() -> None:
            mark_submitted()
            self._frame_submitted(frame)

        backend = native_bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.write, outbound, response=link.response,
                admit=admit, on_submit=native_submitted, disconnected_key="titan_enso_receiver",
                track_command_write=not cleanup,
            )

        try:
            await self._write_gatt_with_retry(
                link.write.uuid, frame, cancel_event=cancel, response=link.response,
                characteristic=link.write, expected_client=link.client, before_write=admit,
                track_command_write=not cleanup, settle_write=True, write_timeout=_GATT_TIMEOUT,
                on_settled_write_cancel=mark_interrupted,
                on_submit=dispatch if backend is None else None,
                write_operation=bluez_write if backend is not None else None,
            )
        except asyncio.CancelledError:
            if deadline is not None and not submitted:
                note_frame_skipped()
            raise
        except ConnectionError as err:
            if not self._is_live(link):
                raise BedNotConnectedError("titan_enso_receiver") from err
            raise

    async def _run(
        self, word: int, *, held: bool = False, release: bool = False,
        duration_ms: int | None = None,
    ) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        frame = self._build_command(word)
        caller_cancelling = capture_caller_cancellation()
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        if cancel.is_set():
            note_frame_skipped()
            return
        if not held:
            async def single() -> None:
                await asyncio.sleep(app.TITAN_SINGLE_DELAY_MS / 1000)
                await self._send(link, frame, cancel, on_submit=mark_submitted)

            try:
                await cancellable(single(), cancel, preserve_error=True)
            except _CommandEnded:
                return
            except asyncio.CancelledError:
                if not submitted:
                    note_frame_skipped()
                if not cancel.is_set() or caller_cancelling():
                    raise
            return

        context = current_command_context()
        if context is not None:
            context.hold_owns_release = True
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.leased_hold_ms(duration_ms or app.TITAN_TAP_MS) / 1000

        async def refresh() -> None:
            interval = app.REFRESH_MS / 1000
            while loop.time() < deadline:
                await self._send(link, frame, cancel, deadline=deadline, on_submit=mark_submitted)
                # The app posts the next callback once this submission returns.
                next_refresh = loop.time() + interval
                try:
                    await asyncio.sleep(max(0, min(deadline, next_refresh) - loop.time()))
                except asyncio.CancelledError:
                    if next_refresh < deadline:
                        note_frame_skipped()
                    raise

        async def cleanup() -> None:
            if not submitted:
                return
            ((delay_ms, release_word),) = app.TITAN.release.steps
            assert isinstance(release_word, int)
            try:
                self._live(link)
                await asyncio.sleep(delay_ms / 1000)
                await self._send(
                    link, self._build_command(release_word), asyncio.Event(), cleanup=True,
                )
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(cleanup):
            try:
                async with gatt_write_deadline(deadline):
                    await cancellable(refresh(), cancel, preserve_error=True)
            except (_CommandEnded, GattWriteDeadlineExpired):
                return
            except asyncio.CancelledError:
                if not cancel.is_set() or caller_cancelling():
                    raise

    async def stop_all(self) -> None:
        if not self._position_may_run:
            return  # A held control owns its release.
        link = self._live()
        tap = self._build_command(app.TITAN_HELD_WORDS["head_up"])
        ((delay_ms, release_word),) = self.profile.release.steps
        assert isinstance(release_word, int)

        async def release() -> None:
            await asyncio.sleep(delay_ms / 1000)
            await self._send(link, self._build_command(release_word), asyncio.Event())

        await self._press_then_stop(
            lambda: self._send(link, tap, asyncio.Event()),
            release,
            repeat=True,
            interval_s=app.REFRESH_MS / 1000,
        )
