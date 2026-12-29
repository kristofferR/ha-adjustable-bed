"""Explicit Eshine Sleep product controls."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE, CARD_UTILITY
from ...command_scheduler import (
    admit_frame,
    command_frames_not_counted,
    note_frame_skipped,
    note_frame_written,
    recheck_next_frame,
)
from ...controller_state import StateKey
from ...errors import invalid
from ...execution import ExecutionCapabilities
from ...profiles.okin_nframe import (
    ESHINE_MEMORY_RECALL_MAX_MS,
    ESHINE_MEMORY_SAVE_MS,
    ESHINE_PROFILES,
    ESHINE_REFRESH_MS,
)
from ...state_keys import UNDER_BED_LIGHTS_ON
from ..base import BedController
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import EXTRA_KEY, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from ..running_position import RunningPosition
from .protocol import (
    ALARM_TYPES,
    COMMANDS,
    HELD,
    MOTORS,
    NOTIFY_UUID,
    POSITIONS,
    SERVICE_UUID,
    WRITE_UUID,
    StateValue,
    alarm_frame,
    clock_frame,
    parse_notification,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator


@dataclass(frozen=True, slots=True)
class Session:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    address: str


@dataclass(slots=True)
class _StatusQuery:
    session: Session
    report: dict[str, StateValue] | None = None


def _action(action: str) -> MotorCommandCallable:
    async def invoke(controller: BedController) -> None:
        target = controller
        if not isinstance(target, EshineOkinController):
            raise TypeError("This action requires the Eshine Sleep app")
        await target.execute_action(action)

    return invoke


def _group_key(group: str) -> StateKey[str | None]:
    return StateKey[str | None](f"eshine_okin_{group}")


def _group_data_key(group: str) -> StateKey[dict[str, StateValue] | None]:
    return StateKey[dict[str, StateValue] | None](f"eshine_okin_{group}_data")


class EshineOkinController(RunningPosition):
    """App-selected capabilities with connection-bound writes and receive state."""

    position_frames = frozenset(COMMANDS[key] for key in POSITIONS)
    motor_frames = frozenset(COMMANDS[key] for key in MOTORS)
    held_frames = frozenset(COMMANDS[key] for key in HELD)
    tap_hold_s = 0  # The app's STOP follows its key by 200 ms anyway.

    def __init__(self, coordinator: AdjustableBedCoordinator, *, profile: str) -> None:
        super().__init__(coordinator)
        if profile not in ESHINE_PROFILES:
            raise ValueError("Choose E2000, E3000/E3100, E3101G or E5000 from the eShine app")
        self.profile = ESHINE_PROFILES[profile]
        self._session: Session | None = None
        self._pressed_session: Session | None = None
        self._notifying = False
        self._accept_light_report = True
        self._status_query: _StatusQuery | None = None
        self._observed: dict[str, dict[str, StateValue]] = {}

    @property
    def execution(self) -> ExecutionCapabilities:
        """Held keys refresh until release, then STOP after the profile's delay (#483)."""
        return self.profile.execution

    @property
    def control_characteristic_uuid(self) -> str:
        return WRITE_UUID

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app": "com.okin.eshine",
            "profile": self.profile.key,
            # Tested on hardware in discussion #1011.
            "hardware_verified": self.profile.key == "eshine_e30003100",
        }

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                _action(f"{axis}_up"),
                _action(f"{axis}_down"),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(f"{axis}_up", f"{axis}_down"),
            )
            for axis in self.profile.axes
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, ESHINE_REFRESH_MS

    @property
    def has_pillow_support(self) -> bool:
        return "pillow" in self.profile.axes

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.profile.keys

    @property
    def supports_preset_reading(self) -> bool:
        return "reading" in self.profile.keys

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def memory_slot_count(self) -> int:
        return self.profile.memory_slots

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return ("Memory",) if self.supports_memory_presets else ()

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self.supports_memory_programming

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1}) if self.supports_memory_programming else frozenset()

    @property
    def supports_massage(self) -> bool:
        return "massage_on" in self.profile.keys

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_lights(self) -> bool:
        return "light" in self.profile.keys

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    async def _set_light(self, desired: bool) -> None:
        if not self.supports_lights:
            raise ValueError("E2000 has no Night Light control")
        if (state := await self._comfort_state("light")) is None:
            return
        observed = state.get("light")
        if observed is None:
            raise ValueError(
                "Refresh light state before using turn_on or turn_off; toggle is available"
            )
        if observed != desired:
            await self.lights_toggle()

    @property
    def supports_clock_alarm(self) -> bool:
        return True

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @property
    def clock_alarm_preset_options(self) -> tuple[str, ...]:
        return tuple(k for k in ALARM_TYPES if k != "massage" or self.supports_massage)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(k for k in self.profile.keys if k in HELD)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        return ControllerHoldSpec(control) if control in self.held_control_options else None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # The alarm is read on connect and after every alarm change.
        labels = {
            "flat_zero_g": "Flat and zero gravity",
            "query_state": "Refresh bed state",
        }
        if self.supports_massage:
            labels.update(
                {
                    "massage_on": "Massage on",
                    "massage_head_strength": "Cycle head massage strength",
                    "massage_foot_strength": "Cycle foot massage strength",
                    "massage_timer": "Cycle massage timer",
                }
            )
        buttons = tuple(
            ControllerButtonSpec(
                f"eshine_okin_{key}",
                name,
                _action(key),
                # The remote's Flat and Zero G chord does no proven one thing: an extra.
                translation_key=EXTRA_KEY if key == "flat_zero_g" else f"eshine_okin_{key}",
                translation_placeholders={"action": name} if key == "flat_zero_g" else None,
                hold=ControllerHoldSpec(key) if key in HELD else None,
                diagnostic=key == "query_state",
                entity_registry_enabled_default=key != "flat_zero_g",
                card=CARD_MASSAGE if key.startswith("massage_") else CARD_UTILITY,
            )
            for key, name in labels.items()
        )
        if not self.supports_memory_programming:
            return buttons
        return (
            *buttons,
            save_button(
                "program_memory_1",
                "Save memory",
                lambda ctrl: ctrl.program_memory(1),
                meaning="Save memory 1",
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(1),
                icon="mdi:content-save",
                requires_confirmation=True,
                enforce_confirmation=True,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                f"eshine_okin_{group}",
                f"eshine_okin_{group}",
                _group_key(group),
                "mdi:alarm" if group == "alarm" else "mdi:vibrate",
                attribute_keys=(_group_data_key(group),),
                card=CARD_MASSAGE if group == "massage" else CARD_UTILITY,
                entity_registry_enabled_default=True,
                entity_category=None,
            )
            for group in (("massage", "alarm") if self.supports_massage else ("alarm",))
        )

    async def _comfort_state(self, field: str = "enabled") -> dict[str, StateValue] | None:
        """Return the comfort report, asking the bed when the needed field is unknown.

        A disconnect clears it, so the first control after a reconnect can run
        before the bed has answered the query sent on connect. A light press
        also invalidates its cached value. None means STOP ended the wait; an
        empty dict means the bed did not answer.
        """
        session = self._live()

        async def refresh() -> None:
            await self.write_command(COMMANDS["query_state"], expected_session=session)

        if not await self.await_report(
            lambda: field in self._observed.get("massage", {}),
            refresh,
        ):
            return None if self._coordinator.cancel_command.is_set() else {}
        self._live(session)
        return self._observed["massage"]

    def invalidate_diagnostics(self) -> None:
        if self._session is None:
            self._accept_light_report = True
        self._status_query = None
        self._observed.clear()
        self.forward_controller_state_updates(
            _group_key("massage")(None),
            _group_data_key("massage")(None),
            _group_key("alarm")(None),
            _group_data_key("alarm")(None),
            UNDER_BED_LIGHTS_ON(None),
        )

    def on_disconnect(self) -> None:
        self._session = None
        self._pressed_session = None
        self._notifying = False
        self._notify_callback = None
        self.invalidate_diagnostics()

    def _live(self, expected: Session | None = None) -> Session:
        session = self._session
        if (
            session is None
            or (expected is not None and session is not expected)
            or self.client is not session.client
            or not session.client.is_connected
            or self._coordinator.address != session.address
        ):
            raise ConnectionError("The eShine BLE session changed or disconnected")
        return session

    async def async_discover_capabilities(self) -> None:
        self._session = None
        self._pressed_session = None
        self._notifying = False
        self.invalidate_diagnostics()
        client = self.client
        if client is None:
            raise ConnectionError("eShine is not connected")
        for service in client.services:
            if service.uuid.lower() != SERVICE_UUID:
                continue
            write = next((c for c in service.characteristics if c.uuid.lower() == WRITE_UUID), None)
            notify = next(
                (c for c in service.characteristics if c.uuid.lower() == NOTIFY_UUID), None
            )
            if (
                write is not None
                and "write-without-response" in write.properties
                and notify is not None
                and {"notify", "indicate"}.intersection(notify.properties)
            ):
                self._session = Session(client, write, notify, self._coordinator.address)
                return
        raise ValueError(
            "eShine requires its exact UART write-without-response and notify/indicate roles"
        )

    @staticmethod
    async def _pause(seconds: float, cancel: asyncio.Event) -> bool:
        if cancel.is_set():
            return True
        try:
            await asyncio.wait_for(cancel.wait(), seconds)
        except TimeoutError:
            return False
        return True

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = ESHINE_REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
        *,
        expected_session: Session | None = None,
        deadline: float | None = None,
    ) -> None:
        session = self._live(expected_session)
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        # Even a manual refresh needs a successful release before its light
        # report can be trusted. Never transfer the retry or query to a new link.
        if command == COMMANDS["query_state"] and self._pressed_session is session:
            with command_frames_not_counted():
                await settled(self._release(session))
        loop = asyncio.get_running_loop()
        for index in range(repeat_count):
            if cancel.is_set():
                note_frame_skipped()
                return
            if index:
                delay = repeat_delay_ms / 1000
                if deadline is not None:
                    delay = min(delay, max(0, deadline - loop.time()))
                if await self._pause(delay, cancel):
                    note_frame_skipped()
                    return
                if deadline is not None and loop.time() >= deadline:
                    return
            # Finishing the gap between refreshes is routine. Expiring while
            # acquiring the writer or handing off a key is a command timeout.
            async with asyncio.timeout_at(deadline), self._ble_lock:
                self._live(session)
                if cancel.is_set():
                    note_frame_skipped()
                    return
                if deadline is not None and loop.time() >= deadline:
                    raise TimeoutError("eShine hold expired during a key write")
                admit_frame(cancel)
                if command in self.held_frames:
                    # A failed write can have reached the receiver. Only a
                    # completed STOP or a retired link clears the pending key.
                    self._pressed_session = session
                query = None
                if command == COMMANDS["light"]:
                    # Reports already on their way can still describe the
                    # pre-toggle state. Require a successful query after release.
                    self._accept_light_report = False
                    self._observed.get("massage", {}).pop("light", None)
                elif (
                    command == COMMANDS["query_state"]
                    and self.supports_lights
                    and self._pressed_session is None
                ):
                    # A notification can arrive before the GATT write settles.
                    self._accept_light_report = False
                    query = self._status_query = _StatusQuery(session)
                try:
                    self._frame_submitted(command)
                    await session.client.write_gatt_char(session.write, command, response=False)
                    self._live(session)
                    if query is not None and self._status_query is query and not cancel.is_set():
                        self._accept_light_report = True
                        if query.report is not None:
                            self._publish_report("massage", query.report)
                finally:
                    if query is not None and self._status_query is query:
                        self._status_query = None
                        if not self._accept_light_report:
                            self._observed.get("massage", {}).pop("light", None)
                if command == COMMANDS["stop"]:
                    self._pressed_session = None
                note_frame_written(cancel)
                self._frame_written(command)

    def _publish_report(self, group: str, state: dict[str, StateValue]) -> None:
        if group == "massage" and self.supports_lights and not self.supports_massage:
            # E3101G uses only the night-light field of the combined report.
            if "light" in state:
                self._observed[group] = {"light": state["light"]}
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(state["light"] is True))
            return
        self._observed[group] = state
        updates = [
            _group_key(group)("on" if state["enabled"] else "off"),
            _group_data_key(group)(dict(state)),
        ]
        if group == "massage" and self.supports_lights and "light" in state:
            updates.append(UNDER_BED_LIGHTS_ON(state["light"] is True))
        self.forward_controller_state_updates(*updates)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        session = self._live()
        if self._notifying:
            return

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._session is not session
                or self.client is not session.client
                or not session.client.is_connected
                or self._coordinator.address != session.address
            ):
                return
            self.forward_raw_notification(sender.uuid, bytes(data))
            result = parse_notification(bytes(data), dt_util.now())
            if result is None:
                return
            group, state = result
            if group == "massage":
                if (query := self._status_query) is not None and query.session is session:
                    query.report = state
                    return
                if not self._accept_light_report:
                    state.pop("light")
            self._publish_report(group, state)

        try:
            async with self._ble_lock:
                self._live(session)
                await session.client.start_notify(session.notify, receive)
            self._live(session)
            self._notifying = True
            await self.write_command(COMMANDS["query_state"])
            if not await self._pause(0.2, self._coordinator.cancel_command):
                self._live(session)
                await self.write_command(COMMANDS["query_alarm"])
        except BaseException:
            if self._session is session:
                await self.stop_notify()
            raise

    async def stop_notify(self) -> None:
        session, self._session = self._session, None
        notifying, self._notifying = self._notifying, False
        self._pressed_session = None
        self._notify_callback = None
        self.invalidate_diagnostics()
        if notifying and session is not None:
            async with self._ble_lock:
                if self._session is None and self.client is session.client and session.client.is_connected:
                    await session.client.stop_notify(session.notify)

    async def _release(self, session: Session) -> None:
        # Preserve the app's release delay, capturing STOP and the current session.
        cancel = asyncio.Event()
        await self._pause(self.profile.hold.release_after_ms / 1000, cancel)
        await self.write_command(COMMANDS["stop"], cancel_event=cancel, expected_session=session)

    async def _held_press(
        self, control: str, count: int, *, duration_ms: int | None = None
    ) -> None:
        session = self._live()
        # A quick second press must get a real release even if the first
        # STOP failed while this link stayed up.
        if self._pressed_session is session:
            await settled(self._release(session))
        deadline = (
            asyncio.get_running_loop().time() + duration_ms / 1000
            if duration_ms is not None else None
        )
        try:
            await self.write_command(
                COMMANDS[control], repeat_count=count, expected_session=session, deadline=deadline
            )
        finally:
            released = self._pressed_session is session or self._session is not session
            if released:
                await settled(self._release(session))
        if released and control == "light":
            cancel = self._hold_interrupted()
            if not await self._pause(0.1, cancel):
                with command_frames_not_counted():
                    await cancellable(self.write_command(
                        COMMANDS["query_state"], cancel_event=cancel, expected_session=session
                    ), cancel)

    async def execute_action(self, action: str) -> None:
        if action == "sync_clock":
            await self.sync_clock()
            return
        if action not in COMMANDS:
            raise ValueError("Unknown eShine action")
        if action.startswith("massage_") and not self.supports_massage:
            if self.supports_memory_presets:
                raise self.not_supported("massage")
            raise ValueError("E2000 has no massage controls")
        if action.startswith("pillow_") and not self.has_pillow_support:
            raise ValueError("Head Tilt is only exposed by E5000")
        if action == "light" and not self.supports_lights:
            raise ValueError("E2000 has no Night Light control")
        if action in HELD and action not in self.profile.keys:
            raise self.not_supported(action)
        if action == "massage_wave":
            if (state := await self._comfort_state()) is None:
                return
            if not state.get("enabled"):
                raise ValueError("Refresh massage state and enable massage before changing the wave")
        if action == "stop":
            await settled(self._release(self._live()))
        elif action in HELD:
            count, _ = self.motor_pulse_settings()
            duration = None
            if action == "memory_1":
                duration = ESHINE_MEMORY_RECALL_MAX_MS
                count = min(count, self.timed_move_repeat_count(duration, ESHINE_REFRESH_MS) - 1)
            await self._held_press(action, count, duration_ms=duration)
        else:
            session = self._live()
            await self.write_command(COMMANDS[action])
            if action.startswith("massage_"):
                if not await self._pause(0.05, self._coordinator.cancel_command):
                    self._live(session)
                    await self.write_command(COMMANDS["query_state"])

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise ValueError("Unsupported eShine held control")
        if type(duration_ms) is not int or not 0 < duration_ms <= 60000:
            raise ValueError("Choose a duration of up to 60 seconds")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if control == "memory_1":
            duration_ms = min(duration_ms, ESHINE_MEMORY_RECALL_MAX_MS)
        await self._held_press(
            control, self.timed_move_repeat_count(duration_ms, ESHINE_REFRESH_MS),
            duration_ms=duration_ms,
        )

    @property
    def alarm_capability(self) -> AlarmCapability:
        return AlarmCapability(
            wake_actions=self.clock_alarm_preset_options, cancel_running=True, resource=None
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        # The app sets the bed clock before an alarm it turns on.
        if alarm.enabled:
            await self.sync_clock()
            recheck_next_frame()
        await super().configure_alarm(alarm)

    async def configure_clock_alarm(
        self,
        *,
        enabled: bool,
        weekdays: Sequence[int],
        hour: int,
        minute: int,
        preset: str,
        head_level: int = 0,
        foot_level: int = 0,
    ) -> None:
        if weekdays or head_level or foot_level:
            raise ValueError("This bed's alarm rings once, at the next matching time, and has no massage. Remove the weekdays and massage levels")
        if enabled and (
            preset not in self.clock_alarm_preset_options
            or type(hour) is not int
            or not 0 <= hour <= 23
            or type(minute) is not int
            or not 0 <= minute <= 59
        ):
            raise ValueError("Choose a wake action this bed offers and an alarm time")
        session = self._live()
        now = dt_util.now()
        packet = alarm_frame(now, hour, minute, preset) if enabled else COMMANDS["disable_alarm"]
        # The app alarm UI writes twice, querying before the second write.
        for _index in range(2 if enabled else 1):
            self._live(session)
            await self.write_command(packet)
            if await self._pause(0.2, self._coordinator.cancel_command):
                return
            self._live(session)
            await self.write_command(COMMANDS["query_alarm"])

    async def sync_clock(self) -> None:
        session = self._live()
        if await self._pause(0.1, self._coordinator.cancel_command):
            return
        self._live(session)
        await self.write_command(clock_frame(dt_util.now()))
        if not await self._pause(0.2, self._coordinator.cancel_command):
            self._live(session)
            await self.write_command(COMMANDS["query_alarm"])

    async def move_head_up(self) -> None:
        await self.execute_action("head_up")

    async def move_head_down(self) -> None:
        await self.execute_action("head_down")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self.execute_action("feet_up")

    async def move_feet_down(self) -> None:
        await self.execute_action("feet_down")

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    async def move_pillow_up(self) -> None:
        await self.execute_action("pillow_up")

    async def move_pillow_down(self) -> None:
        await self.execute_action("pillow_down")

    async def move_pillow_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self.move_head_up()

    async def move_back_down(self) -> None:
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        await self.move_feet_stop()

    async def preset_flat(self) -> None:
        await self.execute_action("flat")

    async def preset_zero_g(self) -> None:
        await self.execute_action("zero_g")

    async def preset_anti_snore(self) -> None:
        await self.execute_action("anti_snore")

    async def preset_tv(self) -> None:
        await self.execute_action("tv")

    async def preset_reading(self) -> None:
        await self.execute_action("reading")

    async def preset_memory(self, memory_num: int) -> None:
        if not self.supports_memory_presets:
            raise NotImplementedError("eShine has named presets, not numbered memory slots")
        self.validate_memory_recall(memory_num)
        await self.execute_action("memory_1")

    async def program_memory(self, memory_num: int) -> None:
        if not self.supports_memory_programming:
            raise NotImplementedError("Use a sustained named preset; no separate save packet is proven")
        self.validate_memory_recall(memory_num)
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._held_press(
            "memory_1", self.timed_move_repeat_count(ESHINE_MEMORY_SAVE_MS, ESHINE_REFRESH_MS),
            duration_ms=ESHINE_MEMORY_SAVE_MS,
        )

    @property
    def _position_may_run(self) -> bool:
        # E3101G evidence establishes the release key. The motor nudge used
        # to interrupt a running position belongs to the released profiles.
        return self.profile.key != "eshine_e3101g" and super()._position_may_run

    async def stop_all(self) -> None:
        """Stop, and end a position the bed runs by itself.

        The app has no STOP button and no interrupt. Its STOP only lets a key go: an
        owner saw no effect on a moving bed (discussion #1011). So a motor key goes first.
        """
        session = self._live()
        await self._press_then_stop(
            lambda: self.write_command(
                COMMANDS["head_up"], cancel_event=asyncio.Event(), expected_session=session
            ),
            lambda: settled(self._release(session)),
        )

    async def lights_toggle(self) -> None:
        await self.execute_action("light")

    async def massage_off(self) -> None:
        await self.execute_action("massage_off")

    async def massage_on(self) -> None:
        await self.execute_action("massage_on")

    async def massage_toggle(self) -> None:
        if not self.supports_massage:
            if self.supports_memory_presets:
                raise self.not_supported("massage")
            raise ValueError("E2000 has no massage controls")
        if (state := await self._comfort_state()) is None:
            return
        if "enabled" not in state:
            raise ValueError("Refresh massage state before toggling massage")
        await self.execute_action("massage_off" if state["enabled"] else "massage_on")

    async def massage_mode_step(self) -> None:
        await self.execute_action("massage_wave")


async def build_controller(ctx: BuildContext) -> EshineOkinController:
    """Build the controller for the selected profile."""
    return EshineOkinController(ctx.coordinator, profile=ctx.variant or "")
