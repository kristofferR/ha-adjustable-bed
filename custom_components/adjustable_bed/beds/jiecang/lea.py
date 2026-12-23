"""Smart Bed LEA 1.2 and Smart Bed 1.2 controls on an FF12 receiver.

The app has no stop frame. Ending the 200 ms refresh is the only stop it
performs, and lifting a finger then writes its status query.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from ...card import CARD_MASSAGE
from ...codec import jiecang as codec
from ...command_scheduler import note_frame_skipped
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    LEA_CONNECT_TIMEOUT_S,
    LEA_LIGHT_TOGGLE,
    LEA_MASSAGE_PAGE,
    LEA_MASSAGE_TIMER,
    LEA_MODELS,
    LEA_QUERY_ACTUATORS,
    LEA_QUERY_TIMER,
    LEA_STRENGTH_SETTLE_MS,
    LEA_TIMER_QUERY_MS,
    LEA_TOUCH_UP,
    SMART_BED_LEA,
    LeaModel,
    Tap,
    memory_command,
)
from ...state_keys import UNDER_BED_LIGHTS_ON, StateKey, massage_intensity
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec
from .qualified import QualifiedJiecangController, Receiver, _Session, receiver_roles

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext

_ZONES: Final[dict[str, codec.MassageZone]] = {"head": "back", "foot": "legs"}
_BACK_STEP: Final = StateKey[int]("lea_back_step")
_LEGS_STEP: Final = StateKey[int]("lea_legs_step")
_TIMER: Final = StateKey[int]("lea_massage_timer")


def select_receiver(client: BleakClient, address: str) -> Receiver:
    """Use the last complete FF12 service, as the app does, and ignore the others."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("lea_address")
    receivers = [
        receiver for service in client.services
        if service.uuid.lower() == codec.TRANSPORTS["g1"].service_uuid
        and (receiver := receiver_roles(service, "g1", notify_only=True)) is not None
    ]
    if not receivers:
        raise BedNotConnectedError("lea_gatt")
    return receivers[-1]


class LeaController(QualifiedJiecangController[_Session]):
    address_error = "lea_address"
    gatt_error = "lea_gatt"
    layout_error = "lea_model"
    readiness_error = "lea_status_report"
    use_android_write_type = True
    startup_timeout = LEA_CONNECT_TIMEOUT_S

    def __init__(self, coordinator: AdjustableBedCoordinator, model: LeaModel) -> None:
        super().__init__(coordinator, SMART_BED_LEA, "standard_2", _Session)
        self._has_massage = model.massage
        self._has_light = model.light
        self._light_on: bool | None = None
        # When the last massage or light change was submitted, on the loop clock.
        self._changed_at: dict[str, float] = {}

    def _select_receiver(self, client: BleakClient) -> Receiver:
        return select_receiver(client, self._coordinator.address)

    # Status

    def _receive_report(self, session: _Session, payload: bytes) -> None:
        report = codec.parse_level_report(payload)
        if report is None:
            return
        if report.actuators:
            session.layout_seen.set()
        updates = [
            key(value)
            for key, value in ((_BACK_STEP, report.back_step), (_LEGS_STEP, report.legs_step))
            if value is not None
        ]
        if self._has_massage:
            if report.timer_minutes is not None:
                updates.append(_TIMER(report.timer_minutes))
            for zone, level in (("head", report.head_level), ("foot", report.foot_level)):
                if level is not None and not self._settling_ms(zone):
                    updates.append(massage_intensity(zone)(level))
        if self._has_light and not self._settling_ms("light"):
            self._light_on = report.light_on
            updates.append(UNDER_BED_LIGHTS_ON(report.light_on))
        self.forward_controller_state_updates(*updates)

    def _settling_ms(self, control: str) -> float:
        """How much longer a report can still be older than the last change of ``control``.

        The app ignores old massage strengths this way. The light needs it too,
        because the touch-up before its toggle asks for the state being replaced.
        """
        changed = self._changed_at.get(control)
        if changed is None:
            return 0
        return max(0, LEA_STRENGTH_SETTLE_MS - (asyncio.get_running_loop().time() - changed) * 1000)

    async def _finish_startup(self, session: _Session, cancel: asyncio.Event) -> None:
        if not self._has_massage:
            return
        loop = asyncio.get_running_loop()
        start = loop.time()
        for offset, frame in LEA_MASSAGE_PAGE:
            if await self._pause(offset - (loop.time() - start) * 1000, cancel):
                raise BedNotConnectedError(self.readiness_error)
            if not await self._write(session, frame, cancel, command_frame=False):
                raise BedNotConnectedError(self.readiness_error)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._light_on = None
        self._changed_at.clear()

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        def sensor(key: str, state_key: StateKey[int], icon: str, unit: str | None = None) -> ControllerStateSensorSpec:
            return ControllerStateSensorSpec(
                key, key, state_key, icon, unit, entity_registry_enabled_default=True, entity_category=None,
            )

        steps = (
            sensor("lea_back_step", _BACK_STEP, "mdi:human-handsup"),
            sensor("lea_legs_step", _LEGS_STEP, "mdi:foot-print"),
        )
        if not self._has_massage:
            return steps
        return (*steps, sensor("lea_massage_timer", _TIMER, "mdi:timer-outline", "min"))

    # Movement, presets and memory

    @property
    def supports_stop_all(self) -> bool:
        # A Stop button would write nothing: the app has no stop frame.
        return False

    async def stop_all(self) -> None:
        """The scheduler ends the refresh, whose cleanup writes the touch-up frame."""

    async def _move_axis(self, axis: codec.Axis, up: bool, *, duration_ms: int | None = None) -> None:
        # A press lifts one refresh after its last frame, like a finger holding the button.
        held = self._coordinator.motor_pulse_count * self.profile.hold.repeat_ms
        await super()._move_axis(axis, up, duration_ms=held if duration_ms is None else duration_ms)

    async def move_head_up(self) -> None:
        await self.move_back_up()

    async def move_head_down(self) -> None:
        await self.move_back_down()

    async def _tap(self, command: bytes, tap: Tap) -> None:
        """The app's touch-up frame comes before the tapped command, not after it."""
        session = self._live()
        cancel = self._coordinator.cancel_command
        await self._write(session, LEA_TOUCH_UP, cancel, command_frame=False)
        await self._write(session, command, cancel)

    async def program_memory_confirmed(self, memory_num: int) -> None:
        # Saving happens during a long press, so here the touch-up follows.
        await super()._tap(memory_command(self.profile, memory_num, save=True), self.profile.memory_save)

    # Massage

    @property
    def supports_massage(self) -> bool:
        return self._layout_verified and self._has_massage

    supports_massage_intensity_control = supports_massage
    supports_massage_mode_step_control = supports_massage
    supports_massage_off_control = supports_massage

    @property
    def massage_intensity_max(self) -> int:
        return len(self.profile.massage_levels) - 1

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(_ZONES)

    def _require_massage(self) -> None:
        if not self._has_massage:
            raise self.not_supported("massage")

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        self._require_massage()
        if zone not in _ZONES or not 0 <= level <= self.massage_intensity_max:
            raise self.not_supported("massage level")
        session = self._live()

        def submitted() -> None:
            self._changed_at[zone] = asyncio.get_running_loop().time()

        with self.sent_state(massage_intensity(zone)(level), is_current=lambda: self._current(session)):
            await self._write(
                session, codec.massage(_ZONES[zone], self.profile.massage_levels[level]),
                self._coordinator.cancel_command, on_submit=submitted,
            )

    async def massage_mode_step(self) -> None:
        self._require_massage()
        await self.write_command(codec.massage_mode())

    async def massage_off(self) -> None:
        self._require_massage()
        await self.write_command(codec.massage_stop())

    async def _step_massage_timer(self) -> None:
        session = self._live()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        if not await self._write(session, LEA_MASSAGE_TIMER, cancel):
            return
        if not await self._pause(LEA_TIMER_QUERY_MS - (loop.time() - start) * 1000, cancel):
            await self._write(session, LEA_QUERY_TIMER, cancel, command_frame=False)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = super().controller_button_specs
        if not self.supports_massage:
            return buttons
        return (
            *buttons,
            ControllerButtonSpec(
                "lea_massage_start", "Start massage", lambda c: c.write_command(codec.massage_start()),
                icon="mdi:vibrate", translation_key="lea_massage_start", cancel_movement=False, card=CARD_MASSAGE,
            ),
            ControllerButtonSpec(
                "lea_massage_timer", "Cycle massage timer",
                lambda c: require_controller(c, LeaController)._step_massage_timer(),
                icon="mdi:timer-outline", translation_key="lea_massage_timer", cancel_movement=False, card=CARD_MASSAGE,
            ),
        )

    # Light

    @property
    def supports_lights(self) -> bool:
        return self._layout_verified and self._has_light

    supports_light_toggle_control = supports_light_state_feedback = supports_lights

    async def lights_toggle(self) -> None:
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        session = self._live()
        cancel = self._coordinator.cancel_command
        target = None if self._light_on is None else not self._light_on

        def submitted() -> None:
            # A write that fails may still have reached the bed, so the next command asks.
            self._light_on = None
            self._changed_at["light"] = asyncio.get_running_loop().time()

        def written() -> None:
            self._light_on = target

        with self.sent_state(
            UNDER_BED_LIGHTS_ON(target), is_current=lambda: self._current(session) and self._light_on is target,
        ):
            await self._write(session, LEA_TOUCH_UP, cancel, command_frame=False)
            try:
                await self._write(session, LEA_LIGHT_TOGGLE, cancel, on_submit=submitted, on_written=written)
            except BaseException:
                # Unknown until the next report, unless a newer connection already asked.
                if self._light_on is None and self._coordinator.connection_generation == session.generation:
                    self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))
                raise

    async def _set_light(self, on: bool) -> None:
        session = self._live()
        if not self.supports_lights:
            raise self.not_supported("under-bed light")
        cancel = self._coordinator.cancel_command
        settling = self._settling_ms("light")
        if self._light_on is None or not settling:
            # Someone else may have changed it, and the only frame is a toggle.
            if await self._pause(settling, cancel):
                note_frame_skipped()
                return
            self._light_on = None
            known = await self.await_report(
                lambda: self._light_on is not None,
                lambda: self._write(session, LEA_QUERY_ACTUATORS, cancel, command_frame=False),
            )
            if cancel.is_set():
                note_frame_skipped()
                return
            if not known:
                raise invalid("neomotion_light_state")
        if self._light_on != on:
            await self.lights_toggle()

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    # Rename

    @property
    def supports_device_rename(self) -> bool:
        session = self._session
        return session is not None and session.receiver.name is not None and bool(
            {"write", "write-without-response"}.intersection(session.receiver.name.properties)
        )

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return True

    def validate_device_rename(self, name: str) -> None:
        self._live()
        if not self.supports_device_rename:
            raise self.not_supported("changing the Bluetooth name")
        try:
            self._name_rule.encode(name)
        except ValueError as error:
            raise invalid("lea_name") from error

    async def rename_device(self, name: str) -> None:
        self.validate_device_rename(name)
        session = self._live()
        await self._write(
            session, self._name_rule.encode(name), self._coordinator.cancel_command,
            characteristic=session.receiver.name,
        )

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if not command.startswith(b"\xf1\xf1"):
            return {"redacted": True, "length": len(command), "command": "rename"}
        return super()._format_command_trace_payload(command)


async def build_controller(ctx: BuildContext) -> LeaController:
    model = LEA_MODELS.get(ctx.variant or "")
    if model is None:
        raise BedNotConnectedError("lea_model")
    return LeaController(ctx.coordinator, model)
