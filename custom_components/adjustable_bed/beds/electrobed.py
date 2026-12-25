"""ELECTROBED's name-selected movement, presets and shared controls."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from functools import partial
from operator import itemgetter
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..card import CARD_PRESETS
from ..codec import ff_frame as wire
from ..codec.ff_frame import CHARACTERISTIC_UUID
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import CONF_BLE_DEVICE_NAME
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..profiles import ff_frame as app
from ..profiles.ff_frame import ELECTROBED_S3_4, ElectrobedAxis, ElectrobedProfile
from ..profiles.ff_frame import SolaceCommands as C
from ..state_keys import (
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    SYNCHRO_MODE,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from .base import BedController, ProfileExecution
from .builder import BuildContext
from .catalog_buttons import Kind, catalog_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .base import ControllerSession

type _Link = tuple[BleakClient, BleakGATTCharacteristic]

_LOGGER = logging.getLogger(__name__)
_FREQUENCY: Final = StateKey[int | None]("electrobed_massage_frequency")
_ALARM_ENABLED: Final = StateKey[bool | None]("electrobed_alarm_enabled")
_ALARM_TIME: Final = StateKey[str | None]("electrobed_alarm_time")
_ALARM: Final = AlarmCapability(
    wake_actions=tuple(app.ELECTROBED_WAKE_MODES),
    weekdays=True,
    massage=True,
    sounds=("none", "alarm"),
    confirm_actions=frozenset({"memory_1"}),
)
_Q2_REPLY: Final = wire.HEADER + b"\x03\x06\x00"
_Q1_REPLY: Final = wire.HEADER + b"\x03\x12\x00"
_SLEEP_REPLY: Final = wire.HEADER + b"\x02\x00\x0e\x0b"
_LIGHT_REPLY: Final = wire.HEADER + b"\x05\x00\x01"
_SYNC_REPLIES: Final = (wire.HEADER + b"\x01\x00\x0a\x0b", wire.HEADER + b"\x01\x00\x09\x0b")


def select_link(client: BleakClient | None) -> _Link:
    """Require a unique writable characteristic on the connected receiver."""
    if client is None or not client.is_connected:
        raise BedNotConnectedError
    matches = [
        characteristic
        for characteristic in client.services.characteristics.values()
        if characteristic.uuid == CHARACTERISTIC_UUID
    ]
    if len(matches) == 1 and {"write", "write-without-response"}.intersection(
        matches[0].properties
    ):
        return client, matches[0]
    raise BedNotConnectedError("electrobed_write_characteristic")


class ElectrobedController(ProfileExecution[ElectrobedProfile], BedController):
    """Send one press frame and the shared release on the same BLE link."""

    def __init__(self, coordinator: AdjustableBedCoordinator, name: str | None = None) -> None:
        super().__init__(coordinator)
        # Earlier entries could select only S3-4 and may have no saved BLE name.
        self._title = "S3-4" if name is None else name
        self.profile = app.electrobed_layout(self._title)
        self._notify_link: _Link | None = None
        self._selected: set[str] = set()
        self._alarm: wire.ElectrobedAlarmReport | None = None
        self._sleep_timer: int | None = None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "layout": self.profile.key,
            "preset_query_family": "q2" if app.electrobed_q2(self.profile, self._title) else "q1",
            "selected_presets": sorted(self._selected),
            "alarm": asdict(self._alarm) if self._alarm is not None else None,
            "sleep_timer": self._sleep_timer,
        }

    @property
    def control_characteristic_uuid(self) -> str:
        return CHARACTERISTIC_UUID

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec] = []
        if self.profile in (ELECTROBED_S3_4, app.ELECTROBED_W13):
            specs.extend(
                (
                    ControllerButtonSpec(
                        "electrobed_rise",
                        "Rise",
                        lambda ctrl: cast(ElectrobedController, ctrl)._quick_lift(True),
                        "mdi:arrow-up-bold",
                        "electrobed_rise",
                        invalidates_position=True,
                        card=CARD_PRESETS,
                    ),
                    ControllerButtonSpec(
                        "electrobed_decline",
                        "Decline",
                        lambda ctrl: cast(ElectrobedController, ctrl)._quick_lift(False),
                        "mdi:arrow-down-bold",
                        "electrobed_decline",
                        invalidates_position=True,
                        card=CARD_PRESETS,
                    ),
                )
            )
        if self.profile is app.ELECTROBED_W13:
            for key, label, frame in (
                ("tilt_forward", "Tilt forward", C.MOTOR_TILT_UP),
                ("tilt_backward", "Tilt backward", C.MOTOR_TILT_DOWN),
                ("all_flat", "All flat", app.ELECTROBED_ALL_FLAT),
            ):
                specs.append(self._frame_button(key, label, frame))
        if self.profile is app.ELECTROBED_W3:
            for key, label in (
                ("cycle_all", "Whole bed movement loop"),
                ("cycle_back_legs", "Back and leg movement loop"),
                ("cycle_lumbar", "Lumbar movement loop"),
                ("cycle_legs", "Leg movement loop"),
            ):
                specs.append(self._frame_button(key, label, app.ELECTROBED_CYCLES[key]))
        if self.supports_massage:
            specs.extend(
                (
                    self._frame_button(
                        "frequency_up",
                        "Increase massage frequency",
                        C.MASSAGE_FREQUENCY_UP,
                        massage=True,
                    ),
                    self._frame_button(
                        "frequency_down",
                        "Decrease massage frequency",
                        C.MASSAGE_FREQUENCY_DOWN,
                        massage=True,
                    ),
                )
            )
        programmable = (("tv", "TV"), ("zero_g", "zero gravity"))
        if self.profile is not ELECTROBED_S3_4:
            programmable += (("anti_snore", "anti-snore"),)
        for key, label in programmable:
            specs.append(
                save_button(
                    f"electrobed_program_{key}",
                    f"Save or clear {label}",
                    partial(_program_preset, key=key),
                    icon="mdi:content-save",
                    enforce_confirmation=True,
                    confirmed_press_fn=partial(_program_preset, key=key),
                )
            )
        for slot in sorted(self.memory_slots_programmed_by_presets):
            specs.append(
                save_button(
                    f"program_memory_{slot}",
                    f"Save to memory {slot}",
                    lambda ctrl, slot=slot: ctrl.program_memory(slot),
                    confirmed_press_fn=lambda ctrl, slot=slot: ctrl.program_memory_confirmed(slot),
                    icon="mdi:content-save",
                    cancel_movement=False,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                )
            )
        return tuple(specs)

    @staticmethod
    def _frame_button(
        key: str, label: str, frame: bytes, *, massage: bool = False
    ) -> ControllerButtonSpec:
        button = catalog_button(
            f"electrobed_{key}",
            label,
            partial(_write_frame, frame=frame),
            kind=Kind.MASSAGE if massage else Kind.PRESET,
            invalidates_position=not massage,
        )
        assert button is not None
        return button

    async def _quick_lift(self, up: bool) -> None:
        if self.profile is ELECTROBED_S3_4:
            await self._move("lift", up)
        else:
            await self.write_command(self.profile.movement["lift"][0 if up else 1])

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(axis: ElectrobedAxis) -> MotorControlSpec:
            return MotorControlSpec(
                key=axis,
                translation_key=axis,
                open_fn=lambda ctrl: cast(ElectrobedController, ctrl)._move(axis, True),
                close_fn=lambda ctrl: cast(ElectrobedController, ctrl)._move(axis, False),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                stop_scope="side",
                timed_move_fn=lambda ctrl, up, duration_ms: cast(ElectrobedController, ctrl)._move(
                    axis, up, duration_ms
                ),
            )

        return tuple(spec(axis) for axis in self.profile.movement)

    async def async_discover_capabilities(self) -> None:
        select_link(self.client)

    async def async_on_connect(self, session: ControllerSession) -> None:
        link = select_link(self.client)
        try:
            await self.start_notify()
        except (BleakError, TimeoutError):
            _LOGGER.debug("Could not subscribe to ELECTROBED notifications", exc_info=True)
        queries = C.QUERY_Q2 if app.electrobed_q2(self.profile, self._title) else C.QUERY_Q1
        # Home, quick controls and lighting run on overlapping schedules. The
        # transport serializes writes, with Home's clock before a tied light query.
        timeline: list[tuple[int, bytes | None]] = [
            (500, app.ELECTROBED_SLEEP_QUERY),
            (1000, None),
            (1500, app.ELECTROBED_SYNC_QUERY),
            (1000, C.LIGHT_STATUS_QUERY),
            *((300 + index * 500, frame) for index, frame in enumerate(queries)),
        ]
        loop = asyncio.get_running_loop()
        start = loop.time()
        for delay, frame in sorted(timeline, key=itemgetter(0)):
            await asyncio.sleep(max(0, start + delay / 1000 - loop.time()))
            if self.client is not link[0] or not link[0].is_connected:
                return
            if frame is None:
                now = dt_util.now()
                frame = wire.clock(now, now.isoweekday())
            try:
                await self._write(link, frame, asyncio.Event(), cleanup=True)
            except BleakError, TimeoutError:
                _LOGGER.debug("ELECTROBED startup write failed", exc_info=True)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client, characteristic = select_link(self.client)
        link = (client, characteristic)
        if "notify" not in characteristic.properties or self._notify_link == link:
            return

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._notify_link == link and self.client is client and client.is_connected:
                packet = bytes(data)
                self.forward_raw_notification(CHARACTERISTIC_UUID, packet)
                self._receive(packet)

        self._notify_link = link
        try:
            await client.start_notify(characteristic, receive)
        except BaseException:
            if self._notify_link == link:
                self._notify_link = None
            raise

    def _receive(self, packet: bytes) -> None:
        if (alarm := wire.parse_electrobed_alarm(packet)) is not None:
            self._alarm = alarm
            self.forward_controller_state_updates(
                _ALARM_ENABLED(alarm.enabled), _ALARM_TIME(alarm.time)
            )
        elif len(packet) >= 9 and _SLEEP_REPLY in packet:
            self._sleep_timer = packet[8]
        elif len(packet) >= 9 and any(signature in packet for signature in _SYNC_REPLIES):
            self.forward_controller_state_updates(SYNCHRO_MODE(packet[8] == 1))
        elif len(packet) >= 8 and _LIGHT_REPLY in packet and packet[7] <= 10:
            level = packet[7]
            self.forward_controller_state_updates(
                LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(level > 0)
            )
            if level == 0:
                self.forward_controller_state_updates(LIGHT_TIMER_OPTION(None))
        elif (
            massage := app.ELECTROBED_MASSAGE_REPORTS.get(packet)
        ) is not None and self.supports_massage:
            zone, level = massage
            key = _FREQUENCY if zone == "frequency" else massage_intensity(zone)
            self.forward_controller_state_updates(key(level))
        self._receive_preset(packet)

    def _receive_preset(self, packet: bytes) -> None:
        q2 = app.electrobed_q2(self.profile, self._title)
        if len(packet) >= 8 and (_Q2_REPLY if q2 else _Q1_REPLY) in packet:
            tv = 0x05 if q2 else 0xA5 if self.profile is app.ELECTROBED_W13 else 0xAB
            codes = (0x0A, 0x0B, tv, 0x09, 0x0F) if q2 else (0xAA, 0xAB, tv, 0xA9, 0xAF)
            self._selected.update(
                key
                for key, code in zip(app.ELECTROBED_PRESETS, codes, strict=True)
                if packet[7] == code
            )
        for key, preset in app.ELECTROBED_PRESETS.items():
            if preset.save in packet:
                self._selected.add(key)
            elif preset.clear in packet:
                self._selected.discard(key)

    async def stop_notify(self) -> None:
        link, self._notify_link = self._notify_link, None
        if link is not None:
            client, characteristic = link
            if client is self.client and client.is_connected:
                await client.stop_notify(characteristic)

    def on_disconnect(self) -> None:
        self._notify_link = None
        self._selected.clear()
        self._alarm = None
        self._sleep_timer = None
        self.forward_controller_state_updates(
            SYNCHRO_MODE(None),
            LIGHT_LEVEL(None),
            LIGHT_TIMER_OPTION(None),
            MASSAGE_TIMER_MINUTES(None),
            UNDER_BED_LIGHTS_ON(None),
            massage_intensity("head")(None),
            massage_intensity("foot")(None),
            _FREQUENCY(None),
            _ALARM_ENABLED(None),
            _ALARM_TIME(None),
        )

    async def _write(
        self,
        link: _Link,
        command: bytes,
        cancel_event: asyncio.Event | None = None,
        *,
        cleanup: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        client, characteristic = link
        await self._write_gatt_with_retry(
            CHARACTERISTIC_UUID,
            command,
            repeat_delay_ms=0,
            cancel_event=cancel_event,
            # Android's characteristic default prefers write without response
            # whenever that property is present, including on dual-mode links.
            response="write-without-response" not in characteristic.properties,
            characteristic=characteristic,
            expected_client=client,
            track_command_write=not cleanup,
            settle_write=True,
            write_timeout=5,
            on_submit=on_submit,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("repeated writes")
        await self._write(select_link(self.client), command, cancel_event)

    async def _release(self, link: _Link) -> None:
        await self._write(link, self.profile.stop, asyncio.Event(), cleanup=True)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def _move(self, axis: ElectrobedAxis, up: bool, duration_ms: int | None = None) -> None:
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        link = select_link(self.client)
        duration = self.profile.press_ms if duration_ms is None else duration_ms
        loop = asyncio.get_running_loop()
        deadline: float | None = None

        def start_hold() -> None:
            nonlocal deadline
            deadline = loop.time() + duration / 1000

        async with self.releasing(lambda: self._release(link)):
            await self._write(
                link, self.profile.movement[axis][0 if up else 1], cancel, on_submit=start_hold
            )
            if deadline is not None and deadline > loop.time():
                with suppress(TimeoutError):
                    async with asyncio.timeout_at(deadline):
                        await cancel.wait()

    async def stop_all(self) -> None:
        await self._write(select_link(self.client), self.profile.stop, asyncio.Event())

    async def move_back_up(self) -> None:
        await self._move("back", True)

    async def move_back_down(self) -> None:
        await self._move("back", False)

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._move("legs", True)

    async def move_legs_down(self) -> None:
        await self._move("legs", False)

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_head_up(self) -> None:
        raise self.not_supported("head movement")

    async def move_head_down(self) -> None:
        raise self.not_supported("head movement")

    async def move_head_stop(self) -> None:
        raise self.not_supported("head movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("feet movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("feet movement")

    async def move_feet_stop(self) -> None:
        raise self.not_supported("feet movement")

    async def preset_flat(self) -> None:
        await self.write_command(self.profile.flat)

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def _recall(self, key: str) -> None:
        preset = app.ELECTROBED_PRESETS[key]
        frame = preset.recall if key in self._selected else preset.factory
        if frame is None:
            note_frame_skipped()
            return
        await self.write_command(frame)

    async def _program(self, key: str) -> None:
        preset = app.ELECTROBED_PRESETS[key]
        await self.write_command(preset.clear if key in self._selected else preset.save)

    async def preset_tv(self) -> None:
        await self._recall("tv")

    async def preset_zero_g(self) -> None:
        await self._recall("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._recall("anti_snore")

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise invalid("electrobed_invalid_setting")
        await self._recall(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise invalid("electrobed_invalid_setting")
        await self._program(f"memory_{memory_num}")

    @property
    def supports_synchro(self) -> bool:
        return True

    async def set_synchro(self, enabled: bool) -> None:
        if self._coordinator.controller_state.get(SYNCHRO_MODE) is None:
            raise invalid("electrobed_reply_required")
        await self.write_command(app.ELECTROBED_SYNC[int(enabled)])

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        now = dt_util.now()
        await self.write_command(wire.clock(now, now.isoweekday()))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return _ALARM if self._alarm is not None else None

    @property
    def alarm_capability_requires_live(self) -> bool:
        return True

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if self._alarm is None:
            raise invalid("electrobed_reply_required")
        if (mode := app.ELECTROBED_WAKE_MODES.get(alarm.wake_action)) is None:
            raise invalid("electrobed_invalid_setting")
        with self.sent_state(
            _ALARM_ENABLED(alarm.enabled), _ALARM_TIME(f"{alarm.hour:02d}:{alarm.minute:02d}")
        ):
            await self.write_command(
                wire.alarm(
                    switch=1 if alarm.enabled else 0xA1,
                    hour=alarm.hour,
                    minute=alarm.minute,
                    weekday_mask=sum(1 << (day + 1) for day in alarm.weekdays),
                    repeat=bool(alarm.weekdays),
                    mode=mode,
                    massage=alarm.massage,
                    sound=int(alarm.sound == "alarm"),
                )
            )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "electrobed_alarm_enabled",
                "electrobed_alarm_enabled",
                _ALARM_ENABLED,
                "mdi:alarm",
                attribute_keys=(_ALARM_TIME,),
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )

    @property
    def supports_massage(self) -> bool:
        return "QMS2" not in self._title.upper()

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self.supports_massage

    async def _massage_step(self, frame: bytes) -> None:
        if not self.supports_massage:
            raise invalid("electrobed_invalid_setting")
        await self.write_command(frame)

    async def massage_head_up(self) -> None:
        await self._massage_step(C.MASSAGE_HEAD_UP)

    async def massage_head_down(self) -> None:
        await self._massage_step(C.MASSAGE_HEAD_DOWN)

    async def massage_foot_up(self) -> None:
        await self._massage_step(C.MASSAGE_FOOT_UP)

    async def massage_foot_down(self) -> None:
        await self._massage_step(C.MASSAGE_FOOT_DOWN)

    @property
    def supports_massage_timer(self) -> bool:
        return self.supports_massage

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20, 30]

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage or minutes not in app.ELECTROBED_MASSAGE_TIMERS:
            raise invalid("electrobed_invalid_setting")
        updates = [MASSAGE_TIMER_MINUTES(minutes)]
        if minutes == 0:
            updates.extend((massage_intensity("head")(0), massage_intensity("foot")(0)))
        with self.sent_state(*updates):
            await self.write_command(app.ELECTROBED_MASSAGE_TIMERS[minutes])

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.supports_massage:
            return ()
        return (
            ControllerStateSensorSpec(
                "electrobed_head_level",
                "electrobed_head_level",
                massage_intensity("head"),
                "mdi:massage",
            ),
            ControllerStateSensorSpec(
                "electrobed_foot_level",
                "electrobed_foot_level",
                massage_intensity("foot"),
                "mdi:massage",
            ),
            ControllerStateSensorSpec(
                "electrobed_frequency", "electrobed_frequency", _FREQUENCY, "mdi:waveform"
            ),
        )

    @property
    def supports_light_level_control(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    @property
    def supports_under_bed_lights(self) -> bool:
        return True

    async def lights_on(self) -> None:
        if self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON):
            note_frame_skipped()
            return
        await self.set_light_level(1)

    async def lights_off(self) -> None:
        await self.set_light_level(0)

    async def set_light_level(self, level: int) -> None:
        if not 0 <= level <= self.light_level_max:
            raise invalid("electrobed_invalid_setting")
        if self._coordinator.controller_state.get(LIGHT_LEVEL) is None:
            raise invalid("electrobed_reply_required")
        updates = [LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(level > 0)]
        if level == 0:
            updates.append(LIGHT_TIMER_OPTION(None))
        with self.sent_state(*updates):
            await self.write_command(C.LIGHT_LEVELS[level])

    @property
    def supports_light_timer(self) -> bool:
        return True

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.ELECTROBED_LIGHT_TIMERS)

    async def set_light_timer(self, timer_option: str) -> None:
        if (frame := app.ELECTROBED_LIGHT_TIMERS.get(timer_option)) is None:
            raise invalid("electrobed_invalid_setting")
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option)):
            await self.write_command(frame)


async def _write_frame(controller: BedController, *, frame: bytes) -> None:
    await controller.write_command(frame)


async def _program_preset(controller: BedController, *, key: str) -> None:
    await cast(ElectrobedController, controller)._program(key)


async def build_controller(ctx: BuildContext) -> ElectrobedController:
    saved_name = ctx.data.get(CONF_BLE_DEVICE_NAME)
    name = next(
        (
            candidate
            for candidate in (
                ctx.live_device_name,
                ctx.advertisement_local_name,
                ctx.advertisement_name,
                saved_name,
            )
            if isinstance(candidate, str)
            and any(rule in candidate for rule in app.ELECTROBED_SCAN_NAMES)
        ),
        None,
    )
    return ElectrobedController(ctx.coordinator, name)
