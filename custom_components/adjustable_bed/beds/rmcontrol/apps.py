"""SleepMor, 朗乐福 and other brands of Richmat's remote app, over RMControl's session.

The product's row in the profiles' catalogs supplies every button. These
apps differ from RMControl in their long frames, in the STOP that follows a tap
and in naming each motor by its picture.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final, Literal

from homeassistant.util import dt as dt_util

from ...alarm import WEEKDAYS, AlarmCapability, AlarmRequest
from ...card import CARD_CONTROLLED_SIDE, CARD_HIDDEN, memory_card
from ...codec import richmat as codec
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed, invalid
from ...execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities
from ...profiles import richmat_remote_apps as app
from ...profiles.richmat import Button
from ...profiles.richmat_remote_catalog import HOLD, ONCE, TAP, Control, Gesture
from ...state_keys import LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from ..cancellation import cancellable, settled
from ..catalog_buttons import (
    Kind,
    catalog_button,
    massage_timer_minutes,
    own_label,
    unique_buttons,
)
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..goodvibe.controller import light_option
from ..richmat.key_names import KeyNames, key_names
from ..richmat.labels import function_label, tap_saves
from ..richmat.transport import AppLink, select_app_link
from .controller import WRITE_SPACING_MS, RmcontrolController
from .profiles import (
    RichmatAction,
    RichmatGesture,
    RichmatProductProfile,
    RichmatProductSettings,
)
from .protocol import (
    Notification,
    RepeatAlarm,
    build_light_timer,
    build_repeat_alarm,
    query_repeat_alarms,
)

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext

_ITEM: Final = "deviceFunctionItem"
_PAGE: Final = "get _ detailsPageDisplayList"
_ALARMS: Final = "get _ alarmList"
_SIDES: Final = ("left", "right", "both")
_LIGHT_OFF: Final = 0x75
SIDE: Final = StateKey[str | None]("richmat_remote_side")
ALARM_COUNT: Final = StateKey[int | None]("richmat_remote_alarms")
ALARM_ROWS: Final = StateKey[list[dict[str, object]]]("alarms")
# "added" or "cancelled", as the bed answers a countdown alarm.
ALARM_RESULT: Final = StateKey[str | None]("rmcontrol_single_alarm_result")

# The body part each motor picture shows, as its shared cover name.
MOTORS: Final[Mapping[str, str]] = {
    "Head": "head",
    "Head2": "lp_control_second_head",
    "LeftHead": "left_head",
    "RightHead": "right_head",
    "BothHeads": "both_heads",
    "Back": "back",
    "Backrest": "back",
    "LeftBack": "back_left",
    "RightBack": "right_back",
    "BothBacks": "both_backs",
    "Foot": "feet",
    "LeftFoot": "left_feet",
    "RightFoot": "right_feet",
    "HeadAndFoot": "head_feet",
    "Thigh": "thighs",
    "LowerLeg": "lower_legs",
    "LegRest": "richmat_remote_leg_rest",
    "Leg": "legs",
    "Knee": "richmat_remote_knee",
    "Shoulder": "richmat_remote_shoulder",
    "Lumber": "lumbar",
    "LeftLumbar": "richmat_remote_left_lumbar",
    "RightLumbar": "richmat_remote_right_lumbar",
    "Lumber1": "lumbar",
    "Lumber2": "richmat_mh_lumbar_2",
    "Hip": "hip",
    "Pillow": "pillow",
    "Pillow2": "dorsal_second_pillow",
    "Neck": "neck",
    "Headrest": "ictrl_headrest",
    "Tilt": "tilt",
    "HeadEndTilt": "head_end_tilt",
    "FootEndTilt": "foot_end_tilt",
    "LeftTilt": "left_tilt",
    "RightTilt": "right_tilt",
    "SeatTilt": "richmat_remote_seat_tilt",
    "Recline": "ictrl_reclining",
    "Cradle": "richmat_remote_cradle",
    "BedHeight": "bed_height",
    "Lift": "lift",
    "ZeroGravityMotor": "dorsal_zero_gravity",
    "AllMotor": "all_motors",
    "Motor3": "motor_3",
    "Motor4": "motor_4",
    "Motor5": "motor_5",
    "Monitor": "richmat_remote_monitor",
    "MonitorLift": "richmat_remote_monitor_lift",
    "UpperArm": "richmat_remote_upper_arm",
    "LowerArm": "richmat_remote_lower_arm",
    **{f"Firmness{zone}": f"richmat_remote_firmness_{zone}" for zone in range(1, 5)},
}
_MOTOR_ITEMS: Final = frozenset(f"{motor}{end}" for motor in MOTORS for end in ("Up", "Down"))
# Items whose spelled-out name would mislead.
LABELS: Final[Mapping[str, str]] = {
    "PtPosition": "PT position",
    "SShapeSleepPosition": "S-shape sleep position",
    "MemoryModePosition": "Memory mode position",
    "Flat2": "Flat 2",
    "Fan1InstensityStrengthen": "Head fan intensity up",
    "Fan2InstensityStrengthen": "Foot fan intensity up",
    # UZRM draws a lock on this key, but the app binds it to its reset (code 62).
    "ChildLock": "Factory reset",
    "ControlBoxLock": "Control box lock",
    "Massage1OpenOrClose": "Head massage on/off",
    "Massage2OpenOrClose": "Foot massage on/off",
    "MassageHeadOff": "Head massage off",
    "MassageFootOff": "Foot massage off",
    "MotorAndMassageAllOff": "Motor and massage off",
    "FanForwardAndBackwardChange": "Fan direction",
    "RippleMode": "Ripple mode",
    "SleepSoothingSm": "Sleep soothing SM",
    "VoiceSwitch": "Voice on/off",
}
# What a button is, where its name does not say.
_KINDS: Final[Mapping[str, Kind]] = {"RippleMode": Kind.PRESET}
# These change how the control box behaves until someone changes it back.
_CONFIRM: Final = frozenset({"FactoryReset", "ChildLock", "ControlBoxLock"})
_OPERATE: Final[Mapping[Gesture, RichmatGesture]] = {HOLD: "sustainPress", TAP: "shortPress", ONCE: "shortAndLongPress"}


def _snake(item: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", item).lower()


def control_name(item: str) -> str:
    """A button's name; ``LABELS`` holds the few the shared words get wrong."""
    return LABELS.get(item) or function_label(_ITEM + item)


def _controls(remote: app.Remote) -> dict[str, Control]:
    """The remote's buttons, each with its recall as ``code`` and its save as ``save``.

    FIRM and FRRM save two positions on a tap and recall them on a long press.
    """
    return {
        item: control._replace(
            code=control.save, nordic=control.nordic_save, gesture=control.save_gesture,
            save=control.code, nordic_save=control.nordic, save_gesture=control.gesture,
        )
        if control.save and tap_saves(_ITEM + item, control.code)
        else control
        for item, control in app.controls(remote).items()
    }


def _product_profile(code: str, remote: app.Remote) -> RichmatProductProfile:
    """The product in the form RMControl's own helpers read."""

    def action(getter: str, index: int, name: str, control: Control) -> RichmatAction:
        return RichmatAction(
            getter, index, _ITEM + name, 0, control.code, control.save,
            control.code if control.nordic is None else control.nordic,
            _OPERATE[control.gesture], "", None, None, None,
        )

    return RichmatProductProfile(
        code,
        (
            *(
                action(_PAGE, index, item, control)
                for index, (item, control) in enumerate(_controls(remote).items())
            ),
            *(
                action(_ALARMS, index, name, Control(name, ONCE, key))
                for index, (name, key) in enumerate(app.alarm_codes(code, remote).items())
            ),
        ),
        RichmatProductSettings(
            "deviceSleepMonitoringNone",
            *(False,) * 10,
            bool(remote.light),
            "deviceBedLightDisplayCircleEightColorValue"
            if remote.light in ("eight", "long")
            else "deviceBedLightDisplayCirclePanchromaticGamut",
            remote.repeat_alarm,
            "deviceSleepMonitoringBle" if remote.sleep_sensor else "deviceSleepMonitoringNone",
            False,
        ),
    )


async def _press(
    controller: BedController, *, item: str, save: bool = False, duration_ms: int = 1000
) -> None:
    await require_controller(controller, RemoteAppController).press(
        item, save=save, duration_ms=duration_ms
    )


async def _release(_controller: BedController) -> None:
    # STOP admission cancels the hold; its own cleanup sends the release.
    return


async def _light_off(controller: BedController) -> None:
    await require_controller(controller, RemoteAppController).lights_off()


async def _refresh_alarms(controller: BedController) -> None:
    await require_controller(controller, RemoteAppController).refresh_alarms()


class RemoteAppController(RmcontrolController):
    """One product of one brand of the app."""

    _record = staticmethod(codec.record_20_len)

    def __init__(self, coordinator: AdjustableBedCoordinator, app_key: str, product: str) -> None:
        remote = app.products(app_key).get(product)
        if remote is None:
            raise ValueError("Choose a product this app offers")
        super().__init__(
            coordinator, rmcontrol_product=product, profile=_product_profile(product, remote)
        )
        self._app = app.APPS[app_key]
        self._remote = remote
        self._controls = _controls(remote)
        self._alarm_keys = app.alarm_codes(product, remote)
        self._link: AppLink | None = None

    # --- Session ----------------------------------------------------------

    def _current_link(self, expected: AppLink | None = None) -> AppLink:
        link = self._link
        if (
            link is None
            or expected is not None and link is not expected
            or self.client is not link.client
            or not link.client.is_connected
        ):
            raise BedNotConnectedError
        return link

    def _require_link(self, link: AppLink) -> None:
        self._current_link(link)

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.tx.uuid if self._link else codec.TRANSPORTS["w1"].write_uuid

    @property
    def _nordic(self) -> bool:
        return self._link is not None and self._link.query_single

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        if self._link is not None and self._link.client is self.client:
            return
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        try:
            # The app takes the first writer and notifier, and its key form from
            # the last service it knows.
            link = select_app_link(client, self._app.wire.transports)
        except ValueError as err:
            raise failed("richmat_remote_gatt") from err
        self._link = link
        self._last_write_at = None
        self._reset_session()
        self._publish()
        if link.rx is not None:

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._link is not link or self.client is not client or not client.is_connected:
                    return
                self.forward_raw_notification(sender.uuid, bytes(data))
                for notification in self._notification_buffer.feed(bytes(data)):
                    self._accept_notification(notification)

            try:
                async with self.ble_lock:
                    await client.start_notify(link.rx, receive)
            except BaseException:
                # A retry on this connection has to subscribe again.
                self._link = None
                raise
        else:
            self._pending_capabilities.clear()
            self._capabilities_ready.set()
        await self._probe_menus()
        if self._remote.repeat_alarm and self.supports_rmcontrol_alarm:
            await self.write_command(query_repeat_alarms(build=self._record))

    async def stop_notify(self) -> None:
        link, self._link = self._link, None
        self._notify_callback = None
        self._notification_buffer.clear()
        if link is not None and link.rx is not None and link.client.is_connected:
            async with self.ble_lock:
                await link.client.stop_notify(link.rx)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._link = None
        self._notification_buffer.clear()

    async def _write_on(self, link: AppLink, command: bytes, cancel: asyncio.Event) -> None:
        """One frame on this connection, at least 100 ms after the previous one."""
        loop = asyncio.get_running_loop()
        if self._last_write_at is not None:
            await asyncio.sleep(
                max(0.0, self._last_write_at + WRITE_SPACING_MS / 1000 - loop.time())
            )
        if cancel.is_set():
            note_frame_skipped()
            return
        self._last_write_at = loop.time()
        # An in-flight write settles before the caller can send STOP.
        await settled(
            self._write_gatt_with_retry(
                link.tx.uuid,
                command,
                cancel_event=cancel,
                response="write-without-response" not in link.tx.properties,
                characteristic=link.tx,
                expected_client=link.client,
                before_write=partial(self._require_link, link),
            ),
            eager_start=True,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._current_link()
        cancel = cancel_event or self._coordinator.cancel_command
        for index in range(repeat_count):
            if index:
                await cancellable(asyncio.sleep(repeat_delay_ms / 1000), cancel)
            await self._write_on(link, command, cancel)

    # --- Buttons ----------------------------------------------------------

    @property
    def _misdirected(self) -> frozenset[str]:
        """Buttons whose Nordic key is one of the product's motors.

        A6RM's and ACRN's zero gravity and MMRM's light carry a motor's key by
        mistake. Pressing them would move the bed, zero gravity without a STOP.
        """
        if not self._nordic:
            return frozenset()
        keys = {
            item: control.code if control.nordic is None else control.nordic
            for item, control in self._controls.items()
        }
        motors = {key for item, key in keys.items() if item in _MOTOR_ITEMS}
        return frozenset(
            item for item, key in keys.items() if item not in _MOTOR_ITEMS and key in motors
        )

    def _has(self, name: str, *, long_press: bool = False) -> bool:
        control = self._controls.get(name)
        if control is None:
            return False
        return bool(control.save) if long_press else name not in self._misdirected

    async def _send(self, button: Button) -> None:
        # The classic remotes' own keys: only a product's buttons are sent here.
        raise invalid("richmat_remote_control")

    async def _execute(self, name: str, *, long_press: bool = False) -> None:
        await self.press(name, save=long_press)

    async def async_execute_product_action(
        self,
        action: str,
        *,
        long_press: bool = False,
        getter: str | None = None,
        occurrence: int | None = None,
    ) -> None:
        await self.press(action.removeprefix(_ITEM), save=long_press)

    async def press(self, item: str, *, save: bool = False, duration_ms: int = 1000) -> None:
        """Press one button as the app does, and hold it when its gesture is a hold."""
        control = self._controls.get(item)
        if control is None or not self._has(item, long_press=save):
            raise invalid("richmat_remote_control")
        link = self._current_link()
        if save:
            code, nordic, gesture = control.save, control.nordic_save, control.save_gesture
        else:
            code, nordic, gesture = control.code, control.nordic, control.gesture
        single = link.query_single
        frame = codec.function(
            nordic if single and nordic is not None else code, self._side_value, single=single
        )
        await self._gesture(link, frame, gesture, duration_ms, motor=item in _MOTOR_ITEMS)

    async def _gesture(
        self, link: AppLink, frame: bytes, gesture: Gesture, duration_ms: int, *, motor: bool
    ) -> None:
        cancel = self._coordinator.cancel_command
        if gesture == ONCE:
            await self._write_on(link, frame, cancel)
            return
        stop = codec.function(codec.STOP, self._side_value, single=link.query_single)
        release = partial(self._write_on, link, stop, asyncio.Event())
        loop = asyncio.get_running_loop()
        tick = WRITE_SPACING_MS / 1000
        if gesture == TAP:
            async with self.releasing(release):
                await self._write_on(link, frame, cancel)
                if motor:
                    # The motor runs until the button is released.
                    await cancellable(asyncio.sleep(duration_ms / 1000), cancel)
            return
        until = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        # The app sends its first frame one tick after the touch. A press that
        # ends before that sends nothing, and then no STOP either.
        await cancellable(asyncio.sleep(tick), cancel)
        if cancel.is_set():
            note_frame_skipped()
            return
        async with self.releasing(release):
            while not cancel.is_set():
                started = loop.time()
                await self._write_on(link, frame, cancel)
                if (wait := started + tick - loop.time()) > 0:
                    await cancellable(asyncio.sleep(wait), cancel)
                if loop.time() + 1e-6 >= until:
                    break

    @property
    def _app_sends_all_off(self) -> bool:
        # The brands with products of their own never send 47 to end a movement.
        return self._app.own is None

    async def _send_stop(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            return
        link = self._current_link()
        await self._write_on(
            link,
            codec.function(codec.STOP, self._side_value, single=link.query_single),
            asyncio.Event(),
        )

    # --- Motors -----------------------------------------------------------

    @property
    def _motor_pairs(self) -> tuple[str, ...]:
        """The motors with both directions, in the shared order."""
        return tuple(
            motor for motor in MOTORS
            if self._runs_until_released(f"{motor}Up") and self._runs_until_released(f"{motor}Down")
        )

    def _runs_until_released(self, item: str) -> bool:
        """A motor button the app ends with STOP. OVRM's keys are sent once, without one."""
        control = self._controls.get(item)
        return item in _MOTOR_ITEMS and control is not None and control.gesture != ONCE

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                _snake(motor),
                MOTORS[motor],
                partial(_press, item=f"{motor}Up"),
                partial(_press, item=f"{motor}Down"),
                lambda controller: controller.stop_all(),
                hold=ControllerMotorHoldSpec(
                    f"richmat_remote_{_snake(motor)}_up",
                    f"richmat_remote_{_snake(motor)}_down",
                    stop_scope="side",
                    press_is_native=True,
                ),
            )
            for motor in self._motor_pairs
        )

    @property
    def supports_motor_control(self) -> bool:
        return bool(self._motor_pairs)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"richmat_remote_{_snake(item)}" for item, control in self._controls.items()
            if item not in _CONFIRM
            and (control.gesture == HOLD or self._runs_until_released(item))
        )

    @property
    def execution(self) -> ExecutionCapabilities:
        """Renewable holds where the app repeats a key until release (#483)."""
        held = frozenset(
            f"richmat_remote_{_snake(item)}" for item, control in self._controls.items()
            if control.gesture == HOLD and item not in _CONFIRM
        )
        return (
            ExecutionCapabilities(hold="stream", hold_controls=held)
            if held
            else NO_EXECUTION_CAPABILITIES
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("richmat_remote_control")
        self.validate_hold_control(control, duration_ms)
        item = next(
            item for item in self._controls if f"richmat_remote_{_snake(item)}" == control
        )
        await self.press(item, duration_ms=duration_ms)

    @property
    def supports_single_address_pairing(self) -> bool:
        # A Nordic key carries no side.
        return self._remote.sides > 1 and not self._nordic

    @property
    def _side_value(self) -> int:
        if self._nordic:
            if self.command_side in ("left", "right"):
                raise invalid("richmat_remote_side")
            return 0
        side = _SIDES.index(self.command_side or self._rmcontrol_side)
        if side >= self._remote.sides:
            raise invalid("richmat_remote_side")
        return side

    # --- Buttons without a shared entity ----------------------------------

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def key_names(self) -> KeyNames | None:
        """These apps lay each remote out by itself, so their own words stay."""
        return key_names(self.product_profile.code)

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        # The standard save buttons do not enforce the confirmation; these do.
        return frozenset(
            slot for slot in range(1, self.memory_slot_count + 1)
            if self.is_memory_slot_programmable(slot)
        )

    def _save_memory_button(self, slot: int) -> ControllerButtonSpec:
        return ControllerButtonSpec(
            f"program_memory_{slot}", f"Save memory {slot}",
            lambda ctrl: ctrl.program_memory(slot),
            translation_key=f"program_memory_{slot}",
            confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
            requires_confirmation=True, enforce_confirmation=True, combine_sides=False,
            card=memory_card(slot, save=True),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        standard = set(self._standard_frames())
        paired = {f"{motor}{end}" for motor in self._motor_pairs for end in ("Up", "Down")}
        specs: list[ControllerButtonSpec | None] = [
            self._save_memory_button(slot)
            for slot in sorted(self.memory_slots_programmed_by_presets)
        ]
        held = False
        misdirected = self._misdirected
        for item, control in self._controls.items():
            key = f"richmat_remote_{_snake(item)}"
            name = control_name(item)
            if (
                item not in paired and item not in misdirected
                # A motor without a cover has no standard entity either.
                and (item in _MOTOR_ITEMS or (_ITEM + item, False) not in standard)
            ):
                confirm = item in _CONFIRM
                hold = (
                    ControllerHoldSpec(key, 0, 0, "richmat_remote_release")
                    if control.gesture == HOLD and not confirm else None
                )
                held = held or hold is not None
                spec = catalog_button(
                    key, name, partial(_press, item=item), hold=hold, kind=_KINDS.get(item),
                    requires_confirmation=confirm, enforce_confirmation=confirm,
                )
                if spec is not None and item in _MOTOR_ITEMS and control.gesture == ONCE:
                    # The card repeats a motor's button while held; this key is sent once.
                    spec = replace(own_label(spec), entity_registry_enabled_default=True)
                specs.append(spec)
            if control.save and (_ITEM + item, True) not in standard:
                specs.append(
                    catalog_button(
                        key + "_save", "Save " + name, partial(_press, item=item, save=True),
                        kind=Kind.SAVE, requires_confirmation=True, enforce_confirmation=True,
                        combine_sides=False,
                    )
                )
        if self._remote.light == "timer":
            # This product's light page has no colors, so it has no light entity.
            specs.append(
                catalog_button("richmat_remote_light_off", "Light off", _light_off, kind=Kind.LIGHT)
            )
        if self._remote.repeat_alarm:
            specs.append(
                catalog_button(
                    "richmat_remote_refresh_alarms", "Refresh alarms", _refresh_alarms,
                    kind=Kind.EXTRA, diagnostic=True,
                )
            )
        if held:
            specs.append(
                ControllerButtonSpec(
                    "richmat_remote_release", "Release movement", _release,
                    translation_key="richmat_app_release", release_only=True, card=CARD_HIDDEN,
                )
            )
        return unique_buttons(specs)

    @property
    def supports_massage(self) -> bool:
        return any("Massage" in item for item in self._controls)

    @property
    def _massage_timer_actions(self) -> dict[int, RichmatAction]:
        timers: dict[int, RichmatAction] = {}
        for action in self.product_profile.actions:
            if action.getter == _PAGE and (minutes := massage_timer_minutes(action.action)) is not None:
                timers.setdefault(minutes, action)
        return timers if len(timers) > 1 else {}

    # --- Bed side ---------------------------------------------------------

    def _select_side(self, side: str) -> None:
        if side not in _SIDES[: self._remote.sides]:
            raise invalid("richmat_remote_side")
        self._rmcontrol_side = side
        self._publish()

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self._remote.sides == 1 or self._nordic:
            return ()

        async def select(controller: BedController, side: str) -> None:
            require_controller(controller, RemoteAppController)._select_side(side)

        return (
            ControllerSelectSpec(
                "richmat_remote_side", "richmat_app_side", SIDE, _SIDES[: self._remote.sides],
                select, local_select_fn=self._select_side, card=CARD_CONTROLLED_SIDE,
            ),
        )

    @property
    def persisted_app_state_key(self) -> str:
        return f"{self._app.key}:{self.rmcontrol_product}"

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {"side": self._rmcontrol_side} if self._remote.sides > 1 else {}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if (side := state.get("side")) in _SIDES[: self._remote.sides]:
            self._rmcontrol_side = str(side)

    # --- Light ------------------------------------------------------------

    @property
    def _light_page_open(self) -> bool:
        """Whether the app shows the light page: after the bed's reply, or always on VARN."""
        return self._remote.light == "timer" or (
            bool(self._remote.light) and "light" in self._reported_capabilities
        )

    @property
    def supports_light_color_control(self) -> bool:
        return self._light_page_open and self._remote.light != "timer"

    @property
    def light_color_control_pending(self) -> bool:
        return self._remote.light not in ("", "timer") and not self._light_page_open

    @property
    def supports_light_timer(self) -> bool:
        return self._light_page_open

    @property
    def light_timer_pending(self) -> bool:
        return bool(self._remote.light) and not self._light_page_open

    @property
    def light_timer_options(self) -> list[str]:
        if not self.supports_light_timer:
            return []
        return [light_option(seconds) for seconds in app.LIGHT_SECONDS[self._remote.light]]

    def _reported_light_timer(self, seconds: object) -> str | None:
        seconds = 0 if seconds == 65535 else seconds
        offered = app.LIGHT_SECONDS.get(self._remote.light, ())
        return light_option(seconds) if isinstance(seconds, int) and seconds in offered else None

    async def set_light_timer(self, timer_option: str) -> None:
        seconds = next(
            (
                value for value in app.LIGHT_SECONDS.get(self._remote.light, ())
                if light_option(value) == timer_option
            ),
            None,
        )
        if seconds is None or not self.supports_light_timer:
            raise invalid("richmat_remote_control")
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option)):
            await self.write_command(build_light_timer(seconds))

    @property
    def supports_lights(self) -> bool:
        return super().supports_lights or self.supports_light_color_control

    @property
    def supports_explicit_light_off_control(self) -> bool:
        # The page with eight fixed colors has no off button.
        return self._has("BedLightClose") or (
            self._light_page_open and self._remote.light in ("wheel", "steps")
        )

    async def lights_off(self) -> None:
        if self._light_page_open and self._remote.light in ("wheel", "steps", "timer"):
            link = self._current_link()
            # The light page never sends the selected side.
            await self.write_command(codec.function(_LIGHT_OFF, single=link.query_single))
            return
        await super().lights_off()

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        # The app's light page opens on white.
        return super().default_light_rgb_color or (
            None if self._has("BedLight") else (255, 255, 255)
        )

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_RGB(rgb_color), UNDER_BED_LIGHTS_ON(True)):
            await super().set_light_color(rgb_color)

    # --- Alarms -----------------------------------------------------------

    @property
    def _has_alarm_catalog(self) -> bool:
        return bool(self._alarm_keys)

    @property
    def supports_rmcontrol_alarm(self) -> bool:
        return self._has_alarm_catalog and (
            self.rmcontrol_product in app.ALARM_WITHOUT_REPLY
            or "alarm" in self._reported_capabilities
        )

    @property
    def _has_special_alarm(self) -> bool:
        return self.rmcontrol_product == app.SPECIAL_ALARM

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.supports_rmcontrol_alarm:
            return None
        special = self._has_special_alarm
        repeat = self._remote.repeat_alarm
        return AlarmCapability(
            wake_actions=(*self._alarm_keys, *(("wake_up", "none") if special else ())),
            weekdays=repeat,
            slots=7 if repeat else 1,
            massage=special,
            light=special,
            sounds=("music_1", "music_2", "music_3") if special else (),
            requires_wake_action=True,
            # A default slot would silently replace alarm 1.
            requires_slot=repeat,
            writes_disabled_schedule=repeat,
        )

    def _alarm_command(self, action: str) -> int:
        if self._has_special_alarm and action in ("wake_up", "none"):
            return app.SPECIAL_ALARM_CODE
        if action not in self._alarm_keys:
            raise invalid("richmat_remote_alarm_action")
        return self._alarm_keys[action]

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not alarm.enabled and not alarm.time_provided:
            return
        code = self._alarm_command(alarm.wake_action)
        if code != app.SPECIAL_ALARM_CODE and (
            alarm.massage or alarm.light or alarm.sound != "none"
        ):
            raise invalid("richmat_remote_alarm_extras")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if not self._remote.repeat_alarm:
            if alarm.enabled:
                await self.rmcontrol_single_alarm(
                    alarm.minutes_until(dt_util.now()), alarm.wake_action
                )
            else:
                await self.rmcontrol_single_alarm(0, None)
            return
        if not alarm.enabled and not alarm.time_provided:
            await self.rmcontrol_delete_alarm(alarm.slot)
        else:
            self._require_alarm(repeat=True)
            code = self._alarm_command(alarm.wake_action)
            extra, kind = b"", 0
            stored = self._alarm_records.get(alarm.slot, {})
            flag = stored.get("record_flag")
            mask = sum(1 << (7 - day) for day in set(alarm.weekdays)) | int(alarm.enabled)
            if self._app.own is not None:
                # These apps save an alarm with 00 here. Their on/off switch, which
                # changes nothing else, sends back the byte the bed stored.
                row = [stored.get(name) for name in ("hour", "minute", "command", "repeat_mask")]
                if isinstance(flag, int) and row == [alarm.hour, alarm.minute, code, mask ^ 1]:
                    kind = flag
            elif not alarm.enabled and flag == 1:
                # Turning off an alarm that another remote stored keeps its settings.
                kind, code = 1, 0
                if isinstance(kept := stored.get("extra"), tuple):
                    extra = bytes(kept)
            elif code == app.SPECIAL_ALARM_CODE:
                extra = bytes(
                    (
                        alarm.wake_action == "wake_up",
                        bool(alarm.massage),
                        bool(alarm.light),
                        1 if alarm.sound == "none" else int(alarm.sound.removeprefix("music_")),
                    )
                )
            await self.write_command(
                build_repeat_alarm(
                    RepeatAlarm(alarm.slot, alarm.hour, alarm.minute, code, mask, extra, kind),
                    build=self._record,
                )
            )
        await self.refresh_alarms()

    async def refresh_alarms(self) -> None:
        """Ask for the bed's stored alarms, as the app does when its list opens."""
        await self.rmcontrol_query_alarms()
        self._publish()

    def _accept_notification(self, notification: Notification) -> None:
        super()._accept_notification(notification)
        if notification.kind == "repeat_alarm":
            self._publish()

    def _alarm_rows(self) -> list[dict[str, object]]:
        actions = {code: action for action, code in reversed(self._alarm_keys.items())}
        rows: list[dict[str, object]] = []
        for slot, record in sorted(self._alarm_records.items()):
            hour, minute, code, mask = (
                value if isinstance(value := record.get(name), int) else 0
                for name in ("hour", "minute", "command", "repeat_mask")
            )
            row: dict[str, object] = {
                "alarm": slot,
                "time": f"{hour:02}:{minute:02}",
                "weekdays": [day for index, day in enumerate(WEEKDAYS) if mask >> (7 - index) & 1],
                "enabled": bool(mask & 1),
                "wake_action": actions.get(code),
            }
            extra = record.get("extra")
            if (
                self._has_special_alarm and code == app.SPECIAL_ALARM_CODE
                and isinstance(extra, tuple) and len(extra) >= 4
            ):
                position, vibration, light, sound = extra[:4]
                row["wake_action"] = "wake_up" if position else "none"
                row |= {"massage": bool(vibration), "light": bool(light), "sound": f"music_{sound}"}
            rows.append(row)
        return rows

    def _publish(self) -> None:
        self.forward_controller_state_updates(
            SIDE(self._rmcontrol_side),
            ALARM_COUNT(len(self._alarm_records)),
            ALARM_ROWS(self._alarm_rows()),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = super().controller_state_sensor_specs
        if not self._alarm_keys:
            return specs
        if not self._remote.repeat_alarm:
            return (
                *specs,
                ControllerStateSensorSpec(
                    "richmat_remote_alarm_result", "richmat_remote_alarm_result", ALARM_RESULT,
                    "mdi:alarm-check",
                ),
            )
        return (
            *specs,
            ControllerStateSensorSpec(
                "richmat_remote_alarms", "garvee_alarms", ALARM_COUNT, "mdi:alarm",
                attribute_keys=(ALARM_ROWS,),
            ),
        )

    async def rmcontrol_anti_snore_config(self, mode: Literal["count", "time"], value: int) -> None:
        # The app's sliders: 1 to 30 times, and 5 to 30 minutes in steps of 5.
        if not (1 <= value <= 30 if mode == "count" else value in range(5, 31, 5)):
            raise invalid("richmat_remote_anti_snore")
        await super().rmcontrol_anti_snore_config(mode, value)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            **super().protocol_diagnostics,
            "app": self._app.key,
            "alarm_actions": sorted(self._alarm_keys),
        }


async def build_controller(ctx: BuildContext) -> RemoteAppController:
    """The bed type is the app and its variant the product code."""
    return RemoteAppController(ctx.coordinator, ctx.bed_type, ctx.variant or "")
