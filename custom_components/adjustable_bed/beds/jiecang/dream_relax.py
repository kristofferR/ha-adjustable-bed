"""Dream Relax 1.0.1 on the bed the owner picks in the app."""

from __future__ import annotations

import asyncio
from contextlib import nullcontext
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...codec import jiecang as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    DREAM_RELAX,
    DREAM_RELAX_CLOCK_MS,
    DREAM_RELAX_DATA_NOTIFY_MS,
    DREAM_RELAX_LIGHT_RELEASES,
    DREAM_RELAX_MIDDLE_RAIL,
    DREAM_RELAX_MODE_RELEASES,
    DREAM_RELAX_MODELS,
    DREAM_RELAX_RECALL,
    DREAM_RELAX_RECALL_PRESS_MS,
    QUERY_VIBRATION,
    DreamRelaxModel,
    Schedule,
    memory_command,
)
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec
from .accessories import AccessoryController, AccessorySession
from .motion_app import select_last_receiver
from .qualified import Receiver, RenamesOnce

if TYPE_CHECKING:
    from collections.abc import Callable
    from contextlib import AbstractContextManager

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext

def select_receiver(client: BleakClient, address: str) -> Receiver:
    """The last service takes the commands, but 8812 alone never opens the app's controls."""
    receiver = select_last_receiver(
        client, address, DREAM_RELAX, address_error="dream_relax_address", gatt_error="dream_relax_gatt",
    )
    if receiver.name is None:
        raise BedNotConnectedError("dream_relax_gatt")
    return receiver


@dataclass(slots=True)
class _DreamRelaxSession(AccessorySession):
    middle_rail: bool = False
    """Whether the bed last said that it is a Middle Rail."""


class DreamRelaxController(AccessoryController[_DreamRelaxSession], RenamesOnce[_DreamRelaxSession]):
    address_error = "dream_relax_address"
    gatt_error = "dream_relax_gatt"
    layout_error = "dream_relax_model"
    readiness_error = "dream_relax_ready_report"
    name_error = "neomotion_name"
    use_android_write_type = True
    data_notify_ms = DREAM_RELAX_DATA_NOTIFY_MS
    # Room on a slow link for the clock writes that end the app's startup.
    startup_timeout = 8.0

    def __init__(self, coordinator: AdjustableBedCoordinator, model: DreamRelaxModel) -> None:
        super().__init__(
            coordinator, model.profile, "standard_2", _DreamRelaxSession,
            has_light=model.light, has_massage=model.massage, massage_zones={"head": "back", "foot": "legs"},
        )
        self._is_middle_rail = model.profile is DREAM_RELAX_MIDDLE_RAIL

    def _select_receiver(self, client: BleakClient) -> Receiver:
        return select_receiver(client, self._coordinator.address)

    # Reports. A bed on the wrong setup choice is refused, as the app does.

    def _receive_report(self, session: _DreamRelaxSession, payload: bytes) -> None:
        if (middle_rail := codec.parse_middle_rail(payload)) is not None:
            session.middle_rail = middle_rail
            if middle_rail != self._is_middle_rail:
                self._refuse(session, "dream_relax_is_middle_rail" if middle_rail else "dream_relax_not_middle_rail")
        super()._receive_report(session, payload)

    def _on_report(self, session: _DreamRelaxSession, report: codec.Notification) -> None:
        if report.reapply_layout and self._is_middle_rail and not session.middle_rail:
            self._refuse(session, "dream_relax_not_middle_rail")
        super()._on_report(session, report)

    @staticmethod
    def _refuse(session: _DreamRelaxSession, error: str) -> None:
        session.mismatch = error
        session.layout_seen.set()  # Startup need not wait for a ready report.

    def _receive_name(self, session: _DreamRelaxSession, payload: bytes) -> None:
        # The app reads its reports from either subscription. Never trace name data.
        self._receive_report(session, payload)

    async def _finish_queries(self, session: _DreamRelaxSession, cancel: asyncio.Event) -> None:
        assert session.started_at is not None
        loop = asyncio.get_running_loop()
        for offset in DREAM_RELAX_CLOCK_MS:
            self._check_model(session)
            if await self._pause(offset - (loop.time() - session.started_at) * 1000, cancel):
                raise BedNotConnectedError(self.readiness_error)
            if not await self._write(session, codec.clock(dt_util.now()), cancel, command_frame=False):
                raise BedNotConnectedError(self.readiness_error)

    @property
    def supports_clock_sync(self) -> bool:
        return self._layout_verified

    # Flat and memory recall

    @property
    def supports_preset_zero_g(self) -> bool:
        return False

    @property
    def supports_preset_anti_snore(self) -> bool:
        return False

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return ("flat", "memory_1", "memory_2") if self._layout_verified else ()

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self._live()
        if control not in self.held_control_options:
            raise self.not_supported(f"holding {control}")
        self.validate_hold_control(control, duration_ms)
        if control == "flat":
            frame = codec.preset("flat", self.profile.memory_payload)
        else:
            frame = memory_command(self.profile, int(control[-1]))
        await self._hold_frame(frame, DREAM_RELAX_RECALL, duration_ms)

    async def _preset(self, preset: codec.Preset) -> None:
        await self.hold_control(preset, DREAM_RELAX_RECALL_PRESS_MS)

    async def preset_memory(self, memory_num: int) -> None:
        await self.hold_control(f"memory_{memory_num}", DREAM_RELAX_RECALL_PRESS_MS)

    # Light and massage mode, whose releases follow at fixed times

    async def _press(
        self, session: _DreamRelaxSession, frame: bytes, releases: Schedule, *,
        on_submit: Callable[[], None] | None = None, on_written: Callable[[], None] | None = None,
        shown: AbstractContextManager[None] | None = None,
    ) -> None:
        """``shown`` publishes what the frame sets. The releases after it change no state."""
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        first = releases[0][0] / 1000
        sent: float | None = None

        def submitted() -> None:
            nonlocal sent
            sent = loop.time()
            if on_submit is not None:
                on_submit()

        try:
            with shown or nullcontext():
                await self._write(session, frame, cancel, on_submit=submitted, on_written=on_written)
            if sent is not None:
                await self._pause((sent + first - loop.time()) * 1000, cancel)
        finally:
            if sent is not None:
                # A STOP during the wait releases at once.
                await self._release_schedule(
                    session, releases, min(sent, loop.time() - first), current_command_context(),
                )

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        # The app's own button is a toggle, and works before the bed reports its light.
        return self.supports_lights

    async def lights_toggle(self) -> None:
        session = self._live()
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        target = None if session.light is None else not session.light
        predicted = False

        def submitted() -> None:
            # A write that fails may still have reached the bed.
            session.light = None
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

        def written() -> None:
            nonlocal predicted
            if session.light is None:  # A report during the write knows better.
                session.light = target
                predicted = True

        await self._press(
            session, codec.light_toggle(), DREAM_RELAX_LIGHT_RELEASES, on_submit=submitted, on_written=written,
            shown=self.sent_state(
                UNDER_BED_LIGHTS_ON(target),
                is_current=lambda: self._current(session) and predicted and session.light is target,
            ),
        )

    async def _set_light(self, enabled: bool) -> None:
        session = self._live()
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        if session.light is None:
            cancel = self._coordinator.cancel_command
            known = await self.await_report(
                lambda: session.light is not None or not self._current(session),
                lambda: self._write(session, QUERY_VIBRATION, cancel, command_frame=False),
            )
            if cancel.is_set():
                note_frame_skipped()
                return
            self._live()
            if not known:
                raise invalid("neomotion_light_state")
        if session.light != enabled:
            await self.lights_toggle()

    async def massage_mode_step(self) -> None:
        session = self._live()
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self._press(session, codec.massage_mode(), DREAM_RELAX_MODE_RELEASES)

    # Settings

    def _name_frame(self, session: _DreamRelaxSession, name: bytes) -> bytes:
        # The app checks for the FF12 service first, whichever service it used last.
        bare = codec.TRANSPORTS["g1"].notify_uuid
        if any(data.uuid.lower() == bare for data in session.receiver.data_channels):
            return name
        return codec.g3_name(name)

    async def _reset(self) -> None:
        await self.write_command(codec.FACTORY_RESET)

    async def _refuse_unconfirmed_reset(self) -> None:
        raise invalid("button_confirmation_required")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if not self._layout_verified:
            return ()
        return (
            *super().controller_button_specs,
            ControllerButtonSpec(
                "dream_relax_factory_reset", "Factory reset",
                lambda c: require_controller(c, DreamRelaxController)._refuse_unconfirmed_reset(),
                confirmed_press_fn=lambda c: require_controller(c, DreamRelaxController)._reset(),
                translation_key="factory_reset", icon="mdi:restart-alert",
                requires_confirmation=True, enforce_confirmation=True, combine_sides=False,
                config=True, entity_registry_enabled_default=False,
            ),
        )


async def build_controller(ctx: BuildContext) -> DreamRelaxController:
    model = DREAM_RELAX_MODELS.get(ctx.variant or "")
    if model is None:
        raise BedNotConnectedError("dream_relax_model")
    return DreamRelaxController(ctx.coordinator, model)
