"""AW MOTION product scope on the shared Richmat writer and session lifecycle."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import suppress
from typing import TYPE_CHECKING, Final

from bleak.backends.characteristic import BleakGATTCharacteristic

from ...command_scheduler import Delivery, delivered, note_frame_skipped
from ...const import CONF_BED_TYPE, CONF_PROTOCOL_VARIANT
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.awmotion import PROFILES
from ...profiles.dreamsense import (
    MUSIC_BLUETOOTH,
    MUSIC_SOURCE,
    MUSIC_SOURCE_DELAY_S,
    MUSIC_SOURCE_GUARD_S,
    DreamSenseProfile,
)
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..entity_specs import ControllerButtonSpec, ControllerSwitchSpec
from .awmotion_receive import AwMotionReceive
from .controller import DreamSenseController
from .transport import LIKIMIO_ROUTES, Session

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

STATUS: Final = StateKey[str | None]("awmotion_status")
REPORTS: Final = StateKey[dict[str, object] | None]("awmotion_reports")
ZEN_MODE: Final = StateKey[bool | None]("awmotion_zen_mode")
# How long a Zen mode change waits for a fresh link's music status report.
ZEN_REPORT_WAIT_S: Final = 1.0


class _AlreadyThere(Exception):
    """The bed reports the state a page toggle is for: sending it would undo it."""


async def _set_zen_mode(controller: BedController, on: bool) -> None:
    await require_controller(controller, AwMotionController).set_zen_mode(on)


class AwMotionController(DreamSenseController):
    _receive_type = AwMotionReceive
    _routes = LIKIMIO_ROUTES

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        product: DreamSenseProfile,
        capability_snapshot: Mapping[str, object] | None = None,
    ) -> None:
        super().__init__(coordinator, product=product, capability_snapshot=capability_snapshot)
        # Set by this connection's music status report, which a Zen change waits for.
        self._zen_report = asyncio.Event()

    def validate_light(
        self, color: tuple[int, int, int] | None = None, seconds: int | None = None
    ) -> None:
        super().validate_light(color, seconds)
        # Offline admission uses only a saved capability. Execution still checks
        # the freshly connected session in light_settings before any write.
        if not (self._has_light if self._session is None else self._gate("light")):
            raise invalid("dreamsense_capability")

    def _matches_product(self, product: str) -> bool:
        data = self._coordinator.entry.data
        return data.get(CONF_BED_TYPE) == "awmotion" and data.get(CONF_PROTOCOL_VARIANT) == product

    @property
    def requires_notification_channel(self) -> bool:
        return True

    def controller_button_available(self, key: str) -> bool:
        if key == "dreamsense_light_close" and self._session is None:
            return self._has_light and self.command_side is None
        return super().controller_button_available(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # The page's source switch is the Zen mode switch, not a button.
        return tuple(s for s in super().controller_button_specs if s.key != "music_source")

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = super().controller_switch_specs
        if not (self.profile.vibration and "music" in self._known | self._receive.capabilities):
            return specs
        return (
            *specs,
            ControllerSwitchSpec(
                "awmotion_zen_mode",
                "awmotion_zen_mode",
                _set_zen_mode,
                ZEN_MODE,
                # Offered with the rest of the page; a change waits for the bed's report.
                available_fn=lambda c: c.controller_button_available("dreamsense_vibration"),
                cancel_running=False,
                # Off by default, like the page's other music controls.
                entity_registry_enabled_default=False,
            ),
        )

    async def set_zen_mode(self, on: bool) -> None:
        """Toggle the source, as the page's switch does, only to change what it shows."""
        self._physical()
        await self._require_music()
        if not self._zen_report.is_set():
            # C4 toggles the source, so a change needs the bed's report of it,
            # which can trail a fresh link's music reply.
            with suppress(TimeoutError):
                await asyncio.wait_for(self._zen_report.wait(), ZEN_REPORT_WAIT_S)
        receive = self._receive
        if not isinstance(receive, AwMotionReceive) or receive.zen is None:
            raise invalid("motionflex_music_source_unknown")
        if receive.zen is on:
            return
        loop = asyncio.get_running_loop()
        now = loop.time()
        if now < self._music_source_after:
            return  # The page ignores a change for 2 s after the last one.
        self._music_source_after = now + MUSIC_SOURCE_GUARD_S
        cancel = self._coordinator.cancel_command
        reports: int | None = None

        def check() -> None:
            # A report since the press already shows the requested state.
            if receive.zen is on:
                raise _AlreadyThere

        def bluetooth_off() -> None:
            # Not needed once a report shows Bluetooth audio on or the requested state.
            if self._selection.music_bluetooth or receive.zen is on:
                raise _AlreadyThere

        def attempt() -> None:
            nonlocal reports
            reports = receive.zen_reports

        def show(delivery: Delivery) -> None:
            # Only a toggle that went out; a report from the bed since then stands.
            if reports is None or self._receive is not receive or receive.zen_reports != reports:
                return
            if delivery is Delivery.SENT:
                receive.zen = on
                self.forward_controller_state_updates(ZEN_MODE(on))
            elif delivery is Delivery.PARTIAL:
                # Unknown until the bed reports it again.
                receive.zen = None
                self.forward_controller_state_updates(ZEN_MODE(None))

        with self._transaction() as session:
            try:
                if not self._selection.music_bluetooth:
                    # The switch turns Bluetooth audio on first, unless a report has since.
                    with suppress(_AlreadyThere), delivered(self._music_bluetooth_sent(True)):
                        await self._send(
                            self.profile.frame(MUSIC_BLUETOOTH, single=session.single),
                            cancel,
                            validate=bluetooth_off,
                        )
                await asyncio.sleep(max(0.0, now + MUSIC_SOURCE_DELAY_S - loop.time()))
            except asyncio.CancelledError:
                # The source toggle is held back.
                note_frame_skipped()
                raise
            # The same toggle turns it on and off.
            with suppress(_AlreadyThere), delivered(show):
                await self._send(
                    self.profile.frame(MUSIC_SOURCE, single=session.single),
                    cancel,
                    validate=check,
                    on_attempt=attempt,
                )

    @property
    def supports_clock_sync(self) -> bool:
        # All current products use a single countdown, without timezone setup.
        return False

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        received = self._receive
        if not isinstance(received, AwMotionReceive):
            return super().protocol_diagnostics
        return {
            **super().protocol_diagnostics,
            "last_event": received.last_event,
            "reports": dict(received.values),
        }

    def _notification(
        self, session: Session, sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        if not self._current(session):
            return
        before = self._receive
        reports = before.zen_reports if isinstance(before, AwMotionReceive) else None
        super()._notification(session, sender, data)
        received = self._receive
        if isinstance(received, AwMotionReceive):
            updates = [STATUS(received.last_event), REPORTS(dict(received.values))]
            if received.zen_reports != reports:
                updates.append(ZEN_MODE(received.zen))
                self._zen_report.set()
            self.forward_controller_state_updates(*updates)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._zen_report.clear()
        self.forward_controller_state_updates(STATUS(None), REPORTS(None), ZEN_MODE(None))


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant not in PROFILES:
        raise invalid("dreamsense_product")
    return AwMotionController(
        ctx.coordinator,
        product=PROFILES[ctx.variant],
        capability_snapshot=ctx.stored_capabilities("awmotion"),
    )
