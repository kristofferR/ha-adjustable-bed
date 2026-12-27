"""Luna's Jinyatu timed modes, reset worker and refresh-only motor keys."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final

from ...codec import jinyatu
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import luna as app
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec, ControllerNumberSpec
from .frames import LunaFrameController
from .transport import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..base import BedController

_DURATION_KEYS: Final = {
    name: StateKey[int | None](f"luna_{name}_minutes")
    for name, (_, duration) in app.JINYATU_PRESETS.items() if duration is not None
}


class LunaJinyatuController(LunaFrameController):
    tap_interrupts_position = True
    presets = app.JINYATU_PRESETS
    extra_presets = (
        ("lullaby", "Lullaby"), ("circulation", "Circulation"), ("yoga", "Yoga"),
        ("assist_rise", "Assist rise"), ("pregnancy", "Pregnancy"),
    )

    def __init__(self, coordinator: AdjustableBedCoordinator, route: app.Route) -> None:
        super().__init__(coordinator, route)
        self.position_frames = frozenset(jinyatu.command(key) for key, _ in app.JINYATU_PRESETS.values())
        self.motor_frames = frozenset(self._motor_frames(control)[0] for control in self.held_control_options)
        self._duration = dict.fromkeys(_DURATION_KEYS, app.JINYATU_DEFAULT_MINUTES)
        self._countdown: asyncio.Task[None] | None = None
        self._parser = jinyatu.Replies()
        self._programs = {
            jinyatu.command(key): name
            for name, (key, duration) in app.JINYATU_PRESETS.items() if duration is not None
        }

    @property
    def requires_persistent_connection(self) -> bool:
        return True

    def _motor_frames(self, control: str) -> tuple[bytes, None]:
        return jinyatu.command(app.JINYATU_KEYS[control]), None

    async def _startup(self, link: Link) -> None:
        for field in (0xE0, 0xE1):
            await self._send(link, jinyatu.query(field), asyncio.Event(), track=False)
        self.forward_controller_state_updates(*(
            key(self._duration[name]) for name, key in _DURATION_KEYS.items()
        ))

    @property
    def persisted_app_state(self) -> Mapping[str, int]:
        return dict(self._duration)

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        for name in self._duration:
            value = state.get(name)
            if type(value) is int and 1 <= value <= 60:
                self._duration[name] = value

    def _heartbeat_frame(self) -> bytes:
        return jinyatu.command(0x7F)

    def _receive(self, link: Link, payload: bytes) -> None:
        self.forward_raw_notification(link.rx.uuid if link.rx else link.tx.uuid, payload)
        for fields in self._parser.feed(payload):
            if fields[0] == 0xFB:
                self._details[f"reply_{fields[1]:02x}"] = fields[2:].hex()

    def _end_countdown(self) -> None:
        task, self._countdown = self._countdown, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    def _frame_submitted(self, frame: bytes) -> None:
        super()._frame_submitted(frame)
        if (program := self._programs.get(frame)) is not None:
            self._position_lasts(self._duration[program] * 60)

    async def stop_all(self) -> None:
        self._end_countdown()
        await self._interrupt_running_position()

    move_back_stop = move_head_stop = move_legs_stop = move_feet_stop = stop_all

    def on_disconnect(self) -> None:
        self._end_countdown()
        self._parser = jinyatu.Replies()
        super().on_disconnect()

    async def _preset(self, name: str) -> None:
        row = app.JINYATU_PRESETS.get(name)
        if row is None:
            raise self.not_supported("Preset")
        self._end_countdown()
        code, duration = row
        link = self._live()
        cancel = self._coordinator.cancel_command
        if duration is not None:
            await self._send(link, jinyatu.command(duration, self._duration[name]), cancel)
        await self._send(link, jinyatu.command(code), cancel)
        if (duration is not None or name == "movie") and not cancel.is_set():
            minutes = self._duration.get(name, app.JINYATU_DEFAULT_MINUTES)
            self._countdown = self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, self._reset_after_countdown(link, minutes),
                "Luna Jinyatu mode countdown",
            )

    async def _reset_after_countdown(self, link: Link, duration: int) -> None:
        task = asyncio.current_task()

        def pending() -> bool:
            return self._countdown is task and self._owns(link)

        async def lower(controller: BedController) -> None:
            if controller is self and pending():
                self._countdown = None
                await self._run_reset()

        try:
            await asyncio.sleep(duration * 60)
            await self._coordinator.async_execute_controller_command(
                lower, cancel_running=False, admit_if=pending,
            )
        except BedNotConnectedError:
            return
        finally:
            if self._countdown is task:
                self._countdown = None

    async def _run_reset(self) -> None:
        self._end_countdown()
        link = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        deadline = loop.time() + app.JINYATU_RESET_MS / 1000
        self._motion = True
        try:
            while not cancel.is_set() and loop.time() < deadline:
                tick = loop.time()
                for key in ("back_down", "legs_down"):
                    await self._send(link, jinyatu.command(app.JINYATU_KEYS[key]), cancel)
                await self._wait(cancel, tick + 0.4 - loop.time())
        finally:
            self._motion = False

    async def _set_duration(self, mode: str, value: float) -> None:
        if self._countdown is not None:
            raise invalid("luna_duration_while_active")
        minutes = min(60, max(1, round(value)))
        duration = app.JINYATU_PRESETS[mode][1]
        assert duration is not None
        with self.sent_state(_DURATION_KEYS[mode](minutes)):
            await self.write_command(jinyatu.command(duration, minutes))
        if not self._coordinator.cancel_command.is_set():
            self._duration[mode] = minutes
            self._coordinator.save_app_state(self)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                str(key), str(key), key, 1, 60, 1,
                lambda ctrl, value, name=name: require_controller(ctrl, LunaJinyatuController)._set_duration(name, value),
                native_unit_of_measurement="min", assumed_state=True,
            )
            for name, key in _DURATION_KEYS.items()
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (*super().controller_button_specs, ControllerButtonSpec(
            "luna_stop_and_reset", "Stop and lower the bed",
            lambda ctrl: require_controller(ctrl, LunaJinyatuController)._run_reset(),
        ))
