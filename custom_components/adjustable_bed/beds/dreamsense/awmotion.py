"""AW MOTION product scope on the shared Richmat writer and session lifecycle."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import Final, Literal

from bleak.backends.characteristic import BleakGATTCharacteristic

from ...command_scheduler import note_frame_skipped
from ...const import CONF_BED_TYPE, CONF_PROTOCOL_VARIANT
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.awmotion import MUSIC_BUTTONS, MUSIC_SOURCE, MUSIC_SOURCE_DELAY_MS, PROFILES
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, ControllerSwitchSpec
from .awmotion_receive import AwMotionReceive
from .controller import DreamSenseController
from .transport import LIKIMIO_ROUTES, Session

# A fresh link's music reply can trail its startup query.
MUSIC_REPLY_WAIT_S: Final = 2.0
STATUS: Final = StateKey[str | None]("awmotion_status")
REPORTS: Final = StateKey[dict[str, object] | None]("awmotion_reports")
ZEN_MODE: Final = StateKey[bool | None]("awmotion_zen_mode")


class _AlreadyThere(Exception):
    """The bed reports the state a page toggle was for: the toggle is not sent."""


async def _press_music(controller: BedController, key: str) -> None:
    await require_controller(controller, AwMotionController).press_music(key)


async def _set_zen_mode(controller: BedController, on: bool) -> None:
    await require_controller(controller, AwMotionController).set_zen_mode(on)


class AwMotionController(DreamSenseController):
    _receive_type = AwMotionReceive
    _routes = LIKIMIO_ROUTES

    @property
    def _music_page(self) -> AwMotionReceive | None:
        """The music page's state once HC800 answered the music query on this link."""
        received = self._receive
        if not (isinstance(received, AwMotionReceive) and self._gate("music")):
            return None
        return received if self.command_side is None else None

    @property
    def _music_known(self) -> bool:
        # HC800's product flag: the vibration button shares the music page.
        return self.profile.vibration and "music" in self._known | self._receive.capabilities

    def _music_admitted(self) -> bool:
        """Offered from a proven reply while idle; a live link needs its own reply."""
        if self._session is None:
            return self._music_known and self.command_side is None
        return self._music_page is not None

    async def _live_music_page(self) -> AwMotionReceive:
        """The live page, waiting briefly for a proven bed's reply on a fresh link."""
        if self._music_page is None and self._music_known and self.command_side is None:

            async def reply() -> None:
                while self._music_page is None:
                    await asyncio.sleep(0.05)

            try:
                async with asyncio.timeout(MUSIC_REPLY_WAIT_S):
                    await cancellable(reply(), self._coordinator.cancel_command)
            except TimeoutError:
                pass
            except asyncio.CancelledError:
                # The command's frames are held back.
                note_frame_skipped()
                raise
        page = self._music_page
        if page is None:
            raise invalid("dreamsense_capability")
        return page

    async def _send_page(
        self,
        page: AwMotionReceive,
        frame: bytes,
        field: Literal["zen", "music_bluetooth"],
        value: bool | None = None,
        *,
        attempted: Callable[[], None] | None = None,
    ) -> bool:
        """Send a page toggle, changing the page as the app does when it sends.

        ``value`` is the state the toggle is for: the writer skips the frame when
        the bed already reports it. ``None`` flips whatever the page shows then.
        """
        counter = f"{field}_revision"
        before: tuple[bool | None, int] | None = None

        def check() -> None:
            if value is not None and bool(getattr(page, field)) is value:
                raise _AlreadyThere

        def attempt() -> None:
            nonlocal before
            current = getattr(page, field)
            before = (current, getattr(page, counter))
            setattr(page, field, (not current) if value is None else value)
            if attempted is not None:
                attempted()

        try:
            return await self._send(
                frame, self._coordinator.cancel_command, validate=check, on_attempt=attempt
            )
        except _AlreadyThere:
            return True
        except Exception:
            # A failed write leaves the page as it was, unless the bed reported it since.
            if before is not None and getattr(page, counter) == before[1]:
                setattr(page, field, before[0])
            raise

    async def vibration(self) -> None:
        self._physical()
        await self._live_music_page()
        await super().vibration()

    @property
    def has_dynamic_buttons(self) -> bool:
        # The music reply can arrive after the platforms are set up.
        return self.profile.vibration

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = super().controller_button_specs
        if not self._music_known:
            return specs
        return unique_buttons(
            (
                # The page's vibration key is per receiver too.
                *(
                    replace(spec, combine_sides=False) if spec.key == "dreamsense_vibration" else spec
                    for spec in specs
                ),
                *(
                    catalog_button(
                        key,
                        label,
                        partial(_press_music, key=key),
                        kind=Kind.EXTRA,
                        cancel_movement=False,
                        # The page has no side; each receiver's page is its own.
                        combine_sides=False,
                    )
                    for key, (label, _) in MUSIC_BUTTONS.items()
                ),
            )
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = super().controller_switch_specs
        if not self._music_known:
            return specs
        return (
            *specs,
            ControllerSwitchSpec(
                "awmotion_zen_mode",
                "awmotion_zen_mode",
                _set_zen_mode,
                ZEN_MODE,
                available_fn=lambda c: isinstance(c, AwMotionController) and c._music_admitted(),
                entity_registry_enabled_default=False,
            ),
        )

    async def press_music(self, key: str) -> None:
        if key not in MUSIC_BUTTONS:
            raise invalid("dreamsense_capability")
        page = await self._live_music_page()
        with self._transaction() as session:
            _, opcode = MUSIC_BUTTONS[key]
            # The page sends no side: the default left byte.
            frame = self.profile.frame(opcode, single=session.single)
            if key == "music_bluetooth":
                # The app flips its Bluetooth highlight as it sends, before any report.
                await self._send_page(page, frame, "music_bluetooth")
            else:
                await self._send(frame, self._coordinator.cancel_command)

    async def set_zen_mode(self, on: bool) -> None:
        page = await self._live_music_page()
        # The app's switch starts off until the bed reports it.
        if bool(page.zen) is on:
            return
        # A report of the switch stands over the requested value: any report while
        # nothing toggled it, and after the toggle only a later one.
        start = page.zen_revision
        cutoff = [start]

        def toggled() -> None:
            cutoff[0] = page.zen_revision

        with self._transaction() as session, self.sent_state(
            ZEN_MODE(on), is_current=lambda: page.zen_revision == cutoff[0]
        ):
            try:
                if not page.music_bluetooth:
                    # The switch first turns Bluetooth music on when the page shows it off.
                    frame = self.profile.frame(0xD8, single=session.single)
                    if not await self._send_page(page, frame, "music_bluetooth", True):
                        return
                await self._wait(MUSIC_SOURCE_DELAY_MS, self._coordinator.cancel_command)
            except asyncio.CancelledError:
                # The source toggle is held back.
                note_frame_skipped()
                raise
            # The same source toggle for on and off; skipped if the bed reported the
            # requested state meanwhile, as the toggle would undo it.
            try:
                await self._send_page(
                    page,
                    self.profile.frame(MUSIC_SOURCE, single=session.single),
                    "zen",
                    on,
                    attempted=toggled,
                )
            except Exception:
                # A failed toggle changed nothing: any report from the step stands.
                cutoff[0] = start
                raise

    def controller_button_available(self, key: str) -> bool:
        if key in MUSIC_BUTTONS or key == "dreamsense_vibration" and self.profile.vibration:
            return self._music_admitted()
        if key == "dreamsense_light_close" and self._session is None:
            return self._has_light and self.command_side is None
        return super().controller_button_available(key)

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
        zen_revision = before.zen_revision if isinstance(before, AwMotionReceive) else None
        had_page = self._music_page is not None
        super()._notification(session, sender, data)
        received = self._receive
        if isinstance(received, AwMotionReceive):
            updates = [STATUS(received.last_event), REPORTS(dict(received.values))]
            if received.zen_revision != zen_revision or (
                not had_page and self._music_page is not None
            ):
                # Only the bed's own report; a pending switch change publishes itself.
                updates.append(ZEN_MODE(received.zen if self._music_page is not None else None))
            self.forward_controller_state_updates(*updates)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self.forward_controller_state_updates(STATUS(None), REPORTS(None), ZEN_MODE(None))


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant not in PROFILES:
        raise invalid("dreamsense_product")
    return AwMotionController(
        ctx.coordinator,
        product=PROFILES[ctx.variant],
        capability_snapshot=ctx.stored_capabilities("awmotion"),
    )
