"""The Smart Life Base profile of the Sleep Assist Nordic UART family."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_PRESETS
from ...codec import sleep_assistant as codec
from ...command_scheduler import note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import sleep_assistant as base_app
from ...profiles import smart_life_base as app
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    SleepSide,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from ..keeson.clock_reply import queue_clock_reply
from ..lifecycle import ControllerSession
from . import state_keys as keys
from .controller import Link, SleepAssistantController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_HEART: Final = StateKey[int | None]("smart_life_heart")
_BREATH: Final = StateKey[int | None]("smart_life_breath")
_PRESENT: Final = StateKey[bool | None]("smart_life_occupancy")
_MOVEMENT: Final = StateKey[bool | None]("smart_life_body_movement")


async def _clock_reply(controller: BedController, *, link: Link) -> None:
    ctrl = require_controller(controller, SmartLifeBaseController)
    await ctrl.reply_clock(link)


class SmartLifeBaseController(SleepAssistantController):
    """Keep the known receiver, role pair and releases on their original link."""

    tap_hold_s = 0.1

    _light_query = codec.instruction(0)

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        profile: base_app.SleepAssistantProfile,
        sleep_layout: str,
    ) -> None:
        super().__init__(coordinator, profile)
        self._sleep_layout = sleep_layout
        self._port_report: bytes | None = None

    def _configuration_signature(self) -> str:
        data = self._coordinator.entry.data
        return f"{super()._configuration_signature()}:{data.get(CONF_BLE_DEVICE_NAME)!r}:{data.get(app.CONF_SLEEP_LAYOUT)!r}"

    @property
    def _visible(self) -> tuple[str, ...]:
        return self.profile.presets

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return False

    @property
    def has_dynamic_buttons(self) -> bool:
        return False

    @property
    def supports_massage(self) -> bool:
        return bool(self.profile.controls)

    @property
    def supports_memory_presets(self) -> bool:
        return "o2" in self.profile.presets

    @property
    def memory_slot_count(self) -> int:
        return int(self.supports_memory_presets)

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.run_action("memory")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            replace(
                spec, translation_key="smart_life_massage_timer_cycle", translation_placeholders=None,
            )
            if spec.key == "sleep_assistant_massage_timer_cycle"
            else replace(spec, hold=None, invalidates_position=spec.card == CARD_PRESETS)
            for spec in super().controller_button_specs
            if spec.key != "sleep_assistant_memory"
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return ()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return app.DIRECTIONS

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, app.REFRESH_MS

    async def async_discover_capabilities(self) -> None:
        await super().async_discover_capabilities()
        link = self._live()
        # FastBle leaves the characteristic's Android write type in place.
        self._link = replace(link, response="write-without-response" not in link.write.properties)

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if command.startswith((b"7D0E00", b"7413", b"7504")):
            return {"hex": "**REDACTED**", "length": len(command)}
        return super()._format_command_trace_payload(command)

    def _notification_frames(self, packet: bytes) -> list[bytes]:
        return [packet]

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self._live()
        cancel = self._coordinator.cancel_command
        if self.profile.identity is not None:
            await cancellable(asyncio.sleep(0.1), cancel)
            await self._async_send(
                codec.serial_identity(self.profile.identity), link=link, track=False
            )
        if self.profile.calibration is not None:
            await self._async_send(
                codec.bed_calibration(*self.profile.calibration), link=link, track=False
            )
        await self._async_send(codec.ANTI_SNORE_QUERY, link=link, track=False)
        await self._async_send(codec.ALARM_QUERY, link=link, track=False)
        # The remote screen sends zeros to query state without ending a hold.
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        for delay in app.PRESS_RELEASE:
            deadline += delay / 1000
            await cancellable(asyncio.sleep(max(0, deadline - loop.time())), cancel)
            await self._async_send(codec.instruction(0), link=link, cancel=cancel, track=False)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._port_report = None
        self.forward_controller_state_updates(
            _HEART(None),
            _BREATH(None),
            _PRESENT(None),
            _MOVEMENT(None),
        )

    async def run_action(
        self, action: str, *, held: bool = False, duration_ms: int | None = None
    ) -> None:
        moving = action in app.DIRECTIONS
        if action not in self.available_actions or (held and not moving):
            raise invalid("sleep_assistant_control_unavailable")
        if not moving:
            await self._press(action, app.PRESS_RELEASE)
            return
        link = self._live()
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        frame = app.key_frame(base_app.WORDS[action])
        try:
            taps, refresh_ms = self.motor_pulse_settings()
            duration = self.leased_hold_ms(
                duration_ms if duration_ms is not None else taps * refresh_ms
            )
            loop = asyncio.get_running_loop()
            deadline = loop.time() + duration / 1000
            for _ in range((duration + refresh_ms - 1) // refresh_ms):
                if loop.time() >= deadline:
                    break
                tick = min(deadline, loop.time() + refresh_ms / 1000)
                await self._async_send(frame, link=link, cancel=cancel)
                await cancellable(asyncio.sleep(max(0, tick - loop.time())), cancel)
        finally:
            await self._cleanup(link, app.MOTOR_RELEASE)

    async def _press(self, action: str, release: tuple[int, ...]) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        try:
            # A toggle makes the previous report stale. Invalidate at submission
            # so a fresh report arriving during the write is kept.
            on_submit = None
            if action == "light_toggle":
                on_submit = partial(self._publish_light, None)
            elif action in self._position_actions:
                on_submit = self._position_started
            await self._async_send(
                app.key_frame(base_app.WORDS[action]), link=link, cancel=cancel, on_submit=on_submit,
            )
        finally:
            await self._cleanup(link, release)

    def _publish_light(self, state: bool | None) -> None:
        self._light_on = state
        self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(state))

    async def lights_toggle(self) -> None:
        await self.run_action("light_toggle")

    async def _set_light(self, on: bool) -> None:
        if not await self._await_light():
            return
        if self._light_on != on:
            if not self.supports_lights:
                raise invalid("sleep_assistant_control_unavailable")
            # Turn on/off uses the toolbar route once the desired state is known.
            await self._press("light_toggle", app.TOOLBAR_RELEASE)

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(slots=6, weekdays=True, wake_actions=("zero_g", "massage"))

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        # Unlike Sleep Assist, the sixth slot is another wake alarm.
        return None

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        await cancellable(asyncio.sleep(0.2), cancel)
        mask = sum(1 << ((day + 1) % 7) for day in alarm.weekdays)
        position = "0" if alarm.wake_action == "zero_g" else "1"
        frame = (
            codec.alarm(alarm.slot, alarm.hour, alarm.minute, position, mask, True)
            if alarm.enabled
            else codec.clear_alarm(alarm.slot)
        )
        with self.sent_state(keys.ALARMS[alarm.slot - 1](None)):
            await self._async_send(frame, link=link, cancel=cancel)
        self._alarm_row = 0
        await self._async_send(codec.ALARM_QUERY, link=link, cancel=cancel, track=False)

    def _receive(self, frame: bytes) -> None:
        if not frame:
            return
        if frame[0] in (0x88, 0x8E):
            link = self._live()
            queue_clock_reply(
                self._coordinator,
                lambda: self._link is link and self.client is link.client,
                partial(_clock_reply, link=link),
                delay=0.1 if frame[0] == 0x8E else 0,
            )
            return
        if frame[0] == 0x8B and len(frame) >= 11:
            self._version_at = asyncio.get_running_loop().time()
            for part, index in (("bt", 3), ("dsp", 7), ("mcu", 9)):
                self._versions[part] = (
                    f"{codec.signed(frame[index])}.{codec.signed(frame[index + 1]) & 0xFFFFFFFF:02x}"
                )
            return
        if frame[0] == 0x8D and len(frame) == 22:
            self._port_report = frame
            return
        if frame[0] == 0x8A:
            self._receive_sleep(frame)
            return
        if frame[0] == 0x90 and len(frame) == 7:
            self.forward_controller_state_updates(keys.STORAGE(frame[5] != 0))
            return
        scalar = codec.scalar_fields(frame.hex())
        if "time" in scalar:
            key = keys.ALARMS[self._alarm_row % len(keys.ALARMS)]
            self._alarm_row += 1
            value = " ".join(str(scalar[field]) for field in ("time", "position", "state", "week"))
            self.forward_controller_state_updates(key(value.strip() or None))
        elif "level" in scalar:
            self.forward_controller_state_updates(keys.ANTI_SNORE(str(scalar["level"]).lower()))
        timer, light = codec.ergoguest_remote_fields(frame)
        if timer is not None:
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(timer))
        if light is not None:
            self._publish_light(light)

    async def reply_clock(self, link: Link) -> None:
        if self._link is link and self.client is link.client and link.client.is_connected:
            await self._async_send(codec.local_clock(dt_util.now()), link=link, track=False)

    async def async_refresh_diagnostics(self) -> None:
        link = self._live()
        if self._port_report is not None:
            report, self._port_report = self._port_report, None
            await self._reconcile_ports(link, report)
        if (
            self._version_at is not None
            and not self._anti_initialized
            and (self.profile.anti_snore is not None or self._intent.anti_snore_level is not None)
            and asyncio.get_running_loop().time() >= self._version_at + 2
        ):
            await self._async_send(
                codec.anti_snore(*self._anti_parameters[self._desired_anti_level]),
                link=link,
                track=False,
                on_write=lambda: setattr(self, "_anti_initialized", True),
            )

    async def _reconcile_ports(self, link: Link, report: bytes) -> None:
        # The app compares the two reversed fields in this order; it does not
        # establish how either field maps to a physical bed side.
        if self.profile.out_of_bed is not None:
            queue, king = self.profile.out_of_bed
            cached = (queue.upper(), king.upper())
            raw = codec.raw_fields(report.hex())
            received = (str(raw["queue"]).upper(), str(raw["king"]).upper())
            if all(int(value, 16) for value in (*cached, *received)) and cached != received:
                await self._async_send(
                    codec.out_of_bed(*cached, opcode=0x74), link=link, track=False
                )
        if self.profile.gain is not None and report[2] in (1, 2):
            observed = report[3 if report[2] == 2 else 4]
            if observed and observed != self.profile.gain:
                await self._async_send(
                    codec.gain("0", f"{self.profile.gain:02X}"), link=link, track=False
                )
        await self._async_send(codec.storage_query(), link=link, track=False)

    @property
    def _reading_sides(self) -> tuple[SleepSide, ...]:
        if self._sleep_layout == "dual":
            return ("left", "right")
        if self._sleep_layout == "left":
            return ("left",)
        if self._sleep_layout == "right":
            return ("right",)
        return (None,) if self._sleep_layout == "normal" else ()

    def _receive_sleep(self, frame: bytes) -> None:
        if not self._reading_sides or len(frame) < 15 or frame[14] not in (0, 1):
            return
        side = self._reading_sides[0]
        if self._sleep_layout == "dual":
            if len(frame) < 16 or frame[15] not in (0, 1):
                return
            side = "left" if frame[15] == 1 else "right"
        present = frame[14] == 0
        heart, breath = codec.signed(frame[9]), codec.signed(frame[10])
        self.forward_controller_state_updates(
            (_PRESENT if side is None else keys.OCCUPIED[side])(present),
            (_HEART if side is None else keys.HEART[side])(
                heart if present and heart >= 0 else None
            ),
            (_BREATH if side is None else keys.BREATH[side])(
                breath if present and breath >= 0 else None
            ),
            (_MOVEMENT if side is None else keys.MOVEMENT[side])(
                bool(frame[12]) if present else None
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        excluded = {
            key
            for side in ("left", "right")
            if side not in self._reading_sides
            for key in (keys.HEART[side], keys.BREATH[side])
        }
        rates = {*keys.HEART.values(), *keys.BREATH.values()}
        specs = tuple(
            replace(spec, native_unit_of_measurement=None) if spec.state_key in rates else spec
            for spec in super().controller_state_sensor_specs
            if spec.state_key not in excluded
        )
        if self._sleep_layout == "normal":
            return specs + (
                sleep_rate_sensor_spec("heart_rate", _HEART, _HEART, has_unit=False),
                sleep_rate_sensor_spec("breathing_rate", _BREATH, _BREATH, has_unit=False),
            )
        return specs

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        specs = []
        for side in self._reading_sides:
            presence = _PRESENT if side is None else keys.OCCUPIED[side]
            movement = _MOVEMENT if side is None else keys.MOVEMENT[side]
            specs.extend(
                (
                    sleep_flag_binary_sensor_spec("bed_presence", presence, presence, side),
                    sleep_flag_binary_sensor_spec("body_movement", movement, movement, side),
                )
            )
        return tuple(specs)


async def build_controller(ctx: BuildContext) -> SmartLifeBaseController:
    try:
        profile = app.selected(ctx.data)
    except ValueError as error:
        raise invalid("smart_life_base_settings") from error
    layout = ctx.data.get(app.CONF_SLEEP_LAYOUT, "off")
    if not isinstance(layout, str) or layout not in app.SLEEP_LAYOUTS:
        raise invalid("smart_life_base_settings")
    return SmartLifeBaseController(ctx.coordinator, profile, layout)
