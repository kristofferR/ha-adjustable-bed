"""AxisDrive's qualified remote layouts on the Classic Richmat worker."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import replace
from functools import partial
from typing import Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from ...alarm import AlarmCapability, AlarmRequest
from ...command_scheduler import (
    CommandContext,
    command_frames_not_counted,
    current_command_context,
    note_frame_skipped,
)
from ...const import CONF_MOTOR_PULSE_COUNT, CONF_RICHMAT_CLASSIC_THIRD_SERVICE
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.axisdrive import LONG_PRESS_TICKS
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from ..cancellation import cancellable, settled
from ..catalog_buttons import massage_button
from ..entity_specs import ControllerButtonSpec, ControllerSelectSpec
from . import protocol as p
from . import rise
from .caller import Selection, effective_status, nordic_label, transition
from .controller import BEFORE_SETTINGS_WRITE, control_node
from .profiles import Control
from .receive import MalformedFrame, ReceiveState
from .requests import Request
from .resource_protocol import lamp_timeout
from .session import SessionController
from .transport import Transport, select

_HOLD_MODE_BY_BUTTON: Final = {"btnRelease": "release", "btnHold": "hold"}
_LIGHT_RESOURCE: Final = "@string/com_ubl_on_off"
_AXIS: Final = StateKey[str | None]("axisdrive_selected_motor")
_TIMER_NODES: Final = {"A3RM": {10: 23, 20: 24, 30: 25}, "YGRM": {15: 29, 30: 30}}
_SLIDER: Final = {0: 0x5E, 120: 0x5F, 180: 0x63, 300: 0x61}
_GVRM_NORDIC_SAVES: Final = {9: "Save memory 1", 13: "Save memory 2"}


def select_axisdrive(client: BleakClient, *, address: str, third_service: bool) -> Transport:
    """Verify both roles within the winning service, before any subscription or writes."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise invalid("axisdrive_gatt")
    try:
        session = select(client, third_service=third_service)
    except ValueError as err:
        raise invalid("axisdrive_gatt") from err
    if not {"read", "notify", "indicate"}.intersection(session.notify.properties):
        raise invalid("axisdrive_gatt")
    # AxisDrive uses Android's default write type, which prefers write without response.
    return replace(session, prefer_write_without_response=True)


async def _select_hold(controller: BedController, value: str) -> None:
    await require_controller(controller, AxisDriveController).select_hold(value)


class AxisDriveController(SessionController):
    """One explicit remote layout and a fresh pair of endpoints per connection."""

    _alarm_reply_expected: str | None = None
    _alarm_reply: asyncio.Event | None = None
    _release_owner: tuple[CommandContext, Transport] | None = None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("The bed is disconnected")
        self._session = None
        self._reset_session_state()
        session = select_axisdrive(
            client,
            address=self._coordinator.address,
            third_service=self._coordinator.entry.data.get(CONF_RICHMAT_CLASSIC_THIRD_SERVICE)
            is True,
        )

        name = (self._device_name or "").strip().upper()
        self._worker.set_interval(
            170 if session.wire == "RAW" and name.startswith("6BRM") else p.TICK_MS
        )
        self._session = session
        try:
            with self._transaction():
                if session.has_notifications:

                    async def subscribe() -> None:
                        result = await client.start_notify(
                            session.notify, partial(self._notification, session)
                        )
                        if self._session is session:
                            self._notifications_started = result is not False

                    try:
                        await settled(subscribe())
                    except BleakError:
                        if self._session is session:
                            self._rejection = "Notification registration failed"
                if self.settings_transport is not session:
                    raise ConnectionError("The bed session ended during notification setup")
                if session.wire == "FRAMED" and self._notifications_started:
                    await asyncio.sleep(p.STARTUP_MS / 1000)
                    await self._send(p.INITIALIZE)
        except BaseException:
            if self._session is session:
                with suppress(BleakError):
                    await settled(self.stop_notify())
            raise
        self._wire = session.wire
        self._publish()

    def _reset_session_state(self) -> None:
        self._worker.cancel()
        self._receive = ReceiveState()
        self._pending_alarm = None
        if self._alarm_reply is not None:
            self._alarm_reply.set()
        self._alarm_reply = None
        self._alarm_reply_expected = None
        self._release_owner = None
        self._notifications_started = False
        self._rejection = None
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None), UNDER_BED_LIGHTS_RGB(None), MASSAGE_TIMER_MINUTES(None)
        )

    def _publish(self) -> None:
        super()._publish()
        if self.layout == "U3RM":
            self.forward_controller_state_update(_AXIS, self._selection.press_flag[-1])

    def on_disconnect(self) -> None:
        self._reset_session_state()
        super().on_disconnect()

    def _notification(
        self, session: Transport, sender: BleakGATTCharacteristic, data: bytearray, /
    ) -> None:
        if self.settings_transport is not session:
            return
        self.forward_raw_notification(session.notify.uuid, bytes(data))
        try:
            self._receive.feed(
                bytes(data),
                app=self.app,
                layout=self.layout,
                desk_bound=False,
                table_controls_bound=False,
            )
            self._rejection = None
            event = self._receive.value_event
            if event in ("6e0e00017d", "6e0e00037f"):
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(event == "6e0e00037f"))
            if (
                event is not None
                and event == self._alarm_reply_expected
                and self._alarm_reply is not None
            ):
                self._preferences["alarm_selection"] = self._pending_alarm
                self._alarm_reply.set()
        except MalformedFrame as err:
            self._rejection = str(err)
        self._publish()

    def _apply(self, button: Control, event: str, selection: Selection) -> Selection:
        selection = super()._apply(button, event, selection)
        if event == "DOWN" and self._worker.mode == 3:
            # setTheme sets the worker count after the interval-based startup calculation.
            self._worker.count = LONG_PRESS_TICKS.get(self.layout, 20)
        return selection

    async def execute_action(
        self, node: int, *, long: bool = False, hold_ms: int | None = None
    ) -> None:
        button = self._button(node)
        selection = self._selection
        status = effective_status(button, self.layout, selection)
        if (
            status not in (1, 2, 3)
            or self._hidden(button)
            and not (button.hold_affected and selection.hold is True)
            or long
            and status != 3
            or (button.excluded_long if long else button.excluded_short)
        ):
            raise invalid("axisdrive_control")
        if self.layout == "GVRM" and status == 1:
            session = self._captured_session()
            if session is None:
                raise invalid("axisdrive_gatt")
            if transition(button, self.layout, session.wire, selection, "DOWN", app=self.app).payload is None:
                note_frame_skipped()
                return
        context = current_command_context()
        leased = context is not None and context.lease is not None
        if leased and not self._keeps(button, selection):
            raise invalid("control_hold_renewal_not_supported")

        cancel = self._coordinator.cancel_command
        tick = self._worker.tick_ms
        clock = asyncio.get_running_loop().time
        deadline = None
        if status == 1 and not leased:
            duration = (
                hold_ms
                if hold_ms is not None
                else int(self._coordinator.entry.data.get(CONF_MOTOR_PULSE_COUNT, 10)) * tick
            )
            deadline = clock() + duration / 1000

        def can_write() -> bool:
            return deadline is None or clock() < deadline

        with self._transaction() as session:
            hold_mode = _HOLD_MODE_BY_BUTTON.get(button.view_id)

            def selected() -> None:
                if hold_mode is not None and self.settings_transport is session:
                    self._select("hold", hold_mode)

            self._worker.cancel()
            selection = self._apply(button, "DOWN", selection)
            if status == 3 and not long:
                self._apply(button, "UP", selection)
            try:
                while not cancel.is_set() and can_write():
                    for emission in self._worker.tick():
                        if emission.payload in (None, p.RELEASE):
                            continue
                        await self._send_at(
                            p.control(emission.payload, session.wire),
                            cancel=cancel,
                            before_write=can_write,
                            on_written=selected if hold_mode is not None else None,
                        )
                    if self._worker.mode == -1:
                        break
                    wait_ms = tick if deadline is None else min(tick, (deadline - clock()) * 1000)
                    if wait_ms <= 0 or not await self._wait(wait_ms, cancel):
                        break
                if status == 3 and long and not cancel.is_set():
                    self._apply(button, "UP", selection)
            finally:
                if self.settings_transport is session:
                    self._worker.cancel()
                    # All gestures own exactly one END, including cancellation while it is in flight.
                    delay = p.HELD_RELEASE_MS if status == 1 else p.TAP_RELEASE_MS
                    try:
                        await self._release_gesture(session, delay, context)
                    finally:
                        if self.settings_transport is session:
                            self._publish()

    async def _release_gesture(
        self, session: Transport, delay: int, context: CommandContext | None
    ) -> None:
        if context is not None:
            self._release_owner = (context, session)

        async def cleanup() -> None:
            await asyncio.sleep(delay / 1000)
            if self.settings_transport is session:
                await self._send_at(p.release(session.wire))
                if context is not None:
                    context.cleanup_stop_sent = True

        await settled(cleanup())

    async def stop_all(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            return
        context, owner = current_command_context(), self._release_owner
        self._release_owner = None
        if context is not None and owner is not None:
            previous, session = owner
            if (
                self.settings_transport is session
                and any(interrupted is previous for interrupted in context.preempted_contexts)
                and previous.cleanup_stop_sent
            ):
                return
        await super().stop_all()

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    def _nordic_label(self, button: Control) -> str | None:
        if self.layout == "GVRM" and self._resolved_wire == "RAW" and button.node in _GVRM_NORDIC_SAVES:
            return _GVRM_NORDIC_SAVES[button.node]
        return super()._nordic_label(button)

    def _control_label(self, button: Control) -> str:
        if button.short == "23" and self.layout in ("YFRM", "YGRM"):
            return "Sync bed movement"
        if self.layout == "U3RM" and button.tag in ("51", "52"):
            return "Selected motor up" if button.tag == "51" else "Selected motor down"
        if self.layout == "GVRM":
            if label := {5: "Selected motor up", 7: "Flat", 8: "Off", 11: "Lounge", 12: "Selected motor down"}.get(button.node):
                return label
        if self.layout == "YGRM" and button.node in (29, 30):
            return f"Massage timer {15 if button.node == 29 else 30} minutes"
        label = super()._control_label(button)
        for source, part in (
            ("Motor 1+2 ", "Head and foot "),
            ("Motor 1 ", "Head "),
            ("Motor 2 ", "Foot "),
        ):
            if label.startswith(source):
                return part + label.removeprefix(source)
        return label

    def _light_button(self) -> Control | None:
        return next(
            (
                button
                for button in self._controls
                if button.resource_keys.get("press_short") == _LIGHT_RESOURCE
                # On Nordic UART the legacy operand is still the light unless the
                # layout gives it another function (A3RM, BERM, MMRM, R2RM).
                and (
                    button.short_old is None
                    or self._resolved_wire == "FRAMED"
                    or nordic_label(button) is None
                )
            ),
            None,
        )

    @property
    def supports_lights(self) -> bool:
        return self._light_button() is not None

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_discrete_light_control(self) -> bool:
        return False

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        # ONRM/THRM's Nordic light is a legacy toggle (43): until the bed reports
        # power, the native toggle is the only action the card can offer.
        button = self._light_button()
        return button is not None and button.short_old is not None and nordic_label(button) is None

    @property
    def supports_light_color_control(self) -> bool:
        return self.supports_lights and self._receive.light_capable

    @property
    def has_dynamic_light_color_modes(self) -> bool:
        return True

    @property
    def uses_native_rgb_power(self) -> bool:
        return True

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return True

    @property
    def supported_color_mode(self) -> str | None:
        if not self.supports_lights:
            return None
        return "rgb" if self.supports_light_color_control else "onoff"

    @property
    def supported_color_modes(self) -> frozenset[str]:
        return frozenset((mode,)) if (mode := self.supported_color_mode) is not None else frozenset()

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return () if self.supports_lights else ("under_bed_lights",)

    async def lights_toggle(self) -> None:
        if (button := self._light_button()) is None:
            raise invalid("axisdrive_control")
        await self.execute_action(button.node)
        # The app has a toggle but no guaranteed unsolicited post-toggle reply.
        self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

    async def set_light_color(
        self, rgb_color: tuple[int, int, int], *, before_write: Callable[[], bool] | None = None
    ) -> None:
        self.validate_richmat_classic_request(Request("rgb", color=rgb_color))
        with (
            self._transaction() as session,
            self.sent_state(
                UNDER_BED_LIGHTS_RGB(rgb_color),
                is_current=lambda: self.settings_transport is session,
            ),
        ):
            await self._send_at(
                p.rgb(*rgb_color),
                cancel=self._coordinator.cancel_command,
                before_write=before_write or BEFORE_SETTINGS_WRITE.get(),
            )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        excluded = {
            str(button.node)
            for button in self._controls
            if button.view_id in _HOLD_MODE_BY_BUTTON
            or button.resource_keys.get("press_short") == _LIGHT_RESOURCE
            and not self._nordic_label(button)
        }
        confirmed = {c.node for c in self._controls if c.resource_keys.get("press_short") == "@string/com_reset"}
        if self.layout == "GVRM":
            if self._resolved_wire == "RAW":
                confirmed.update(_GVRM_NORDIC_SAVES)
            else:
                excluded.update(map(str, _GVRM_NORDIC_SAVES))
        controls = [
            replace(spec, requires_confirmation=True, enforce_confirmation=True, hold=None)
            if spec.key != "richmat_classic_release" and control_node(spec.key) in confirmed else spec
            for spec in super().controller_button_specs
            if spec.key.removeprefix("richmat_classic_") not in excluded
        ]
        if self.layout == "Y6RM":
            controls.append(massage_button("axisdrive_massage_toggle", "Toggle massage", self._toggle_popup_massage))
        return (
            *controls,
            ControllerButtonSpec(
                "axisdrive_query",
                "Read bed settings",
                lambda ctrl: ctrl.async_refresh_diagnostics(),
                translation_key="axisdrive_query",
                diagnostic=True,
                cancel_movement=False,
                scheduler_resource="configuration",
            ),
        )

    def controller_button_available(self, key: str) -> bool:
        if key in ("axisdrive_query", "axisdrive_massage_toggle", "richmat_classic_release"):
            return True
        try:
            button = self._button(control_node(key))
        except ValueError:
            return False
        if self.layout == "GVRM" and button.node in _GVRM_NORDIC_SAVES:
            return self._resolved_wire == "RAW" and key == f"richmat_classic_{button.node}_raw"
        if self.layout == "GVRM" and self._resolved_wire:
            if transition(button, self.layout, self._resolved_wire, self._selection, "DOWN", app=self.app).payload is None:
                return False
        if button.view_id.endswith("Long") and self._selection.hold is None:
            # Before either selector is pressed, Android uses XML visibility.
            return not self._hidden(button)
        return super().controller_button_available(key)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        shared = tuple(
            replace(spec, select_fn=_select_hold, local_select_fn=None)
            if spec.key == "richmat_classic_hold"
            else spec
            for spec in super().controller_select_specs
        )
        if self.layout != "U3RM":
            return shared
        return (*shared, ControllerSelectSpec(
            "axisdrive_selected_motor", "dreamlab_axis", _AXIS,
            ("3", "4", "5"), self._set_motor,
        ))

    @staticmethod
    async def _set_motor(controller: BedController, choice: str) -> None:
        target = require_controller(controller, AxisDriveController)
        target._selection = replace(target._selection, press_flag={"3": "53", "4": "54", "5": "55"}[choice])
        target._publish()

    @staticmethod
    async def _toggle_popup_massage(controller: BedController) -> None:
        await require_controller(controller, AxisDriveController).write_command(p.massage_popup("toggle"))

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.massage_timer_options)

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage_timer

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        if self.layout == "D1RM":
            return [120, 180, 300]
        if self.layout == "Y6RM":
            return [15, 30, 45]
        return list(_TIMER_NODES.get(self.layout, {}))

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self.layout == "D1RM"

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.massage_timer_options and (minutes != 0 or not self.massage_timer_can_turn_off):
            raise NotImplementedError
        with self._transaction() as session, self.sent_state(
            MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self.settings_transport is session,
        ):
            if self.layout == "D1RM":
                await self.write_command(p.control(bytes((_SLIDER[minutes],)), "FRAMED"))
            elif self.layout == "Y6RM":
                await self.write_command(p.massage_popup(str(minutes)))
            else:
                await self.execute_action(_TIMER_NODES[self.layout][minutes])

    async def select_hold(self, value: str) -> None:
        button = next(
            (b for b in self._controls if _HOLD_MODE_BY_BUTTON.get(b.view_id) == value), None
        )
        if button is None:
            raise invalid("axisdrive_control")
        await self.execute_action(button.node)

    async def async_refresh_diagnostics(self) -> None:
        with self._transaction():
            if self._alarm_actions():
                await self.write_command(p.ALARM_QUERY)
                if not await self._wait(p.QUERY_SPACING_MS, self._coordinator.cancel_command):
                    note_frame_skipped()
                    return
            await self.write_command(p.LAMP_QUERY)

    def validate_richmat_classic_request(self, request: Request) -> None:
        if request.operation == "query":
            return
        if request.operation == "aroma":
            # The save asks for the accessory itself (_prepare_aroma).
            try:
                p.aroma_settings(request.aroma_values)
            except ValueError as err:
                raise invalid("axisdrive_control") from err
            return
        if self._receive.light_capable:
            if (
                request.operation == "rgb"
                and request.color is not None
                and len(request.color) == 3
                and all(0 <= value <= 255 for value in request.color)
            ):
                return
            if request.operation == "lamp_timeout" and request.seconds is not None:
                try:
                    lamp_timeout(request.seconds)
                except ValueError as err:
                    raise invalid("axisdrive_control") from err
                return
        raise invalid("axisdrive_control")

    async def _prepare_aroma(self) -> Transport:
        """Ask for the aroma accessory unless this connection has reported it."""
        with self._transaction() as session:
            if not self._receive.aroma_capable:

                async def probe() -> None:
                    with command_frames_not_counted():
                        await self.write_command(p.AROMA_QUERY)
                    # The app's settings worker pauses 500 ms after its aroma question
                    # and shows the aroma row whenever the report arrives.
                    await asyncio.sleep(p.QUERY_SPACING_MS / 1000)
                    while self.settings_transport is session and not self._receive.aroma_capable:
                        await asyncio.sleep(0.05)

                try:
                    async with asyncio.timeout(2):
                        await cancellable(probe(), self._coordinator.cancel_command)
                except TimeoutError as err:
                    raise invalid("axisdrive_aroma") from err
            if self.settings_transport is not session or not self._receive.aroma_capable:
                raise invalid("axisdrive_aroma")
            return session

    def settings_session(self, request: Request) -> Transport:
        link = super().settings_session(request)
        if request.operation == "aroma" and not self._receive.aroma_capable:
            # A batch rechecks before each receiver's save that its report still stands.
            raise invalid("axisdrive_aroma")
        return link

    async def async_prepare_settings(self, request: Request) -> Transport:
        if request.operation != "aroma":
            return await super().async_prepare_settings(request)
        self.validate_richmat_classic_request(request)
        return await self._prepare_aroma()

    async def async_execute_richmat_classic_request(self, request: Request) -> None:
        self.validate_richmat_classic_request(request)
        with self._transaction():
            if request.operation == "query":
                await self.async_refresh_diagnostics()
            elif request.operation == "rgb":
                assert request.color is not None
                await self.set_light_color(request.color)
            elif request.operation == "aroma":
                await self._prepare_aroma()
                # Save sends the three times 150 ms apart.
                for index, frame in enumerate(p.aroma_settings(request.aroma_values)):
                    if self._coordinator.cancel_command.is_set() or (
                        index
                        and not await self._wait(p.SETTINGS_SPACING_MS, self._coordinator.cancel_command)
                    ):
                        note_frame_skipped()
                        return
                    await self.write_command(frame)
            else:
                assert request.seconds is not None
                await self.write_command(lamp_timeout(request.seconds))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = p.alarm_capability(self._alarm_actions())
        return replace(capability, live_check=True) if capability else None

    def _validate_saved_alarm_selection(self, selected: object) -> None:
        if not isinstance(selected, str):
            raise ValueError("Invalid saved alarm selection")
        rise.alarm_action(self._alarm_actions(), tuple(selected.split("+")))

    def _alarm_operation(self, alarm: AlarmRequest) -> tuple[str | None, tuple[bytes, bytes]]:
        available = self._alarm_actions()
        if not available:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        if not alarm.enabled:
            return None, p.alarm(0, 0)
        try:
            choices = p.alarm_choices(available, alarm)
            operand = rise.alarm_action(available, choices)
        except ValueError as err:
            capability = p.alarm_capability(available)
            raise invalid(
                "alarm_wake_action_not_supported",
                device_name=self._coordinator.name,
                wake_action=alarm.wake_action,
                wake_actions=", ".join(capability.wake_actions) if capability else "",
            ) from err
        return "+".join(choices), p.alarm(alarm.minutes_until(), operand)

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._alarm_operation(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        with self._transaction() as session:
            if self._receive.alarm_capable:
                return
            cancel = self._coordinator.cancel_command

            async def probe() -> None:
                with command_frames_not_counted():
                    await self.write_command(p.ALARM_QUERY)
                while self.settings_transport is session and not self._receive.alarm_capable:
                    await asyncio.sleep(0.05)

            try:
                async with asyncio.timeout(2):
                    await cancellable(probe(), cancel)
            except TimeoutError as err:
                raise invalid("alarm_not_supported", device_name=self._coordinator.name) from err
            if self.settings_transport is not session:
                raise ConnectionError("The alarm probe's session has ended")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        action, (first, second) = self._alarm_operation(alarm)
        with self._transaction() as session:
            await self.check_alarm(alarm)
            cancel = self._coordinator.cancel_command
            await self.write_command(first)
            if not await self._wait(p.ALARM_SPACING_MS, cancel):
                note_frame_skipped()
                return
            reply = asyncio.Event()
            self._pending_alarm = action
            self._alarm_reply = reply
            self._alarm_reply_expected = "6e07010177" if alarm.enabled else "6e07010278"
            try:
                await self.write_command(second)
                try:
                    async with asyncio.timeout(2):
                        await cancellable(reply.wait(), cancel)
                except TimeoutError as err:
                    raise invalid("axisdrive_alarm_reply") from err
                if self.settings_transport is not session:
                    raise ConnectionError("The alarm write's session has ended")
            finally:
                if self._alarm_reply is reply:
                    self._pending_alarm = None
                    self._alarm_reply = None
                    self._alarm_reply_expected = None
