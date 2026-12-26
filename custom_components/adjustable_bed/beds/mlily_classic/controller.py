"""Current-link control for the MLILY 1.0.3 app."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_LIGHTING, CARD_MASSAGE
from ...codec import richmat
from ...command_scheduler import Delivery, current_command_context, delivered, note_frame_skipped
from ...const import BED_TYPE_MLILY_CLASSIC, CONF_RICHMAT_CLASSIC_THIRD_SERVICE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import mlily_classic as app
from ...profiles.mlily_classic import Action, Faceplate, Preset
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import MASSAGE_TIMER_MINUTES, SYNCHRO_MODE
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import (
    Kind,
    catalog_button,
    child_lock_button,
    on_off_switch,
    save_button,
)
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..richmat.key_names import KeyNames, key_names
from ..richmat_classic import protocol, rise
from ..richmat_classic.transport import Transport
from ..richmat_stop import RichmatStop, ends_position
from .receive import SettingsReplies
from .transport import select_link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LED_TIMEOUT: Final = StateKey[int | None]("mlily_classic_led_timeout")
_SIDE: Final = StateKey[str | None]("mlily_classic_side")
_SIDE_MODES: Final = {"left": 0, "right": 1}
_CONTROL_MODES: Final = {"mode_1": 0, "mode_2": 1, "mode_3": 2}
_PRESET_GESTURE: Final = StateKey[str | None]("mlily_classic_preset_gesture")
_GESTURE_COMMANDS: Final = {"release": Action(0x21), "hold": Action(0x22)}
_AUX_SECTION: Final = "auxiliary"
_AUX_PRESETS: Final = {"head_lumbar": 0, "zero_g": 1, "tv": 1, "anti_snore": 1, "lounge": 2}
_LED_REPLIES: Final = ("led_on", "led_off")


class MlilyClassicController(RichmatStop):
    """Faceplate choices and GATT encoding are independent."""

    tap_repeat_s = 0.15

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        faceplate: str,
        device_name: str | None = None,
        third_service: bool = False,
    ) -> None:
        super().__init__(coordinator)
        if faceplate not in app.FACEPLATES:
            raise invalid("mlily_classic_faceplate")
        self.faceplate = faceplate
        self.profile: Faceplate = app.FACEPLATES[faceplate]
        self._device_name = device_name
        self._third_service = third_service
        self._link: Transport | None = None
        self._subscribed = False
        self._replies = SettingsReplies()
        self._seen: set[str] = set()
        self._side = next(iter(self._p1_choices))
        self._preset_gesture = "release"
        self._auxiliary = 0

    @property
    def key_names(self) -> KeyNames | None:
        saves = {
            f"program_memory_{slot}": preset.save
            for slot, preset in enumerate(self.profile.memories, 1) if preset is not None
        }
        actions = {f"preset_{key}": action for key, action in self._preset_actions().items()} | saves
        return key_names(self.faceplate, drawn=True, presets=tuple(
            (key, action.opcode) for key, action in actions.items() if action is not None
        ))

    @property
    def _p1_choices(self) -> Mapping[str, int]:
        return _CONTROL_MODES if self.faceplate in app.P1_MODE_LAYOUTS else _SIDE_MODES

    @property
    def _p1_mode(self) -> int:
        return self._p1_choices[self._side]

    @property
    def persisted_app_state_key(self) -> str:
        return f"{BED_TYPE_MLILY_CLASSIC}:{self.faceplate}"

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        return {"side": self._side} if self.faceplate == "FNRM" else None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        side = state.get("side", "left")
        if not isinstance(side, str) or side not in self._p1_choices:
            raise ValueError("Invalid saved control side")
        self._side = side

    @property
    def _side_available(self) -> bool:
        link = self._link
        return (
            self.faceplate in (app.P1_SIDE_LAYOUTS | app.P1_MODE_LAYOUTS) and link is not None
            and link.wire == "FRAMED" and self._is_current(link)
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = []
        if self.faceplate in app.P1_SIDE_LAYOUTS:
            specs.append(ControllerSelectSpec(
                "mlily_classic_side", "comfort_bed_side", _SIDE, tuple(_SIDE_MODES), self._select_side,
                available_fn=lambda ctrl: require_controller(ctrl, MlilyClassicController)._side_available,
            ))
        if self.faceplate in app.P1_MODE_LAYOUTS:
            specs.append(ControllerSelectSpec(
                "mlily_classic_mode", "mlily_classic_mode", _SIDE, tuple(_CONTROL_MODES), self._select_side,
                available_fn=lambda ctrl: require_controller(ctrl, MlilyClassicController)._side_available,
            ))
        if self.faceplate in app.RELEASE_HOLD_LAYOUTS:
            specs.append(ControllerSelectSpec(
                "mlily_classic_preset_gesture", _PRESET_GESTURE, _PRESET_GESTURE,
                tuple(_GESTURE_COMMANDS), self._select_gesture,
            ))
        return tuple(specs)

    @staticmethod
    async def _select_side(controller: BedController, side: str) -> None:
        target = require_controller(controller, MlilyClassicController)
        if not target._side_available or side not in target._p1_choices:
            raise invalid("option_unavailable")
        target._side = side
        target.forward_controller_state_updates(_SIDE(side))

    @staticmethod
    async def _select_gesture(controller: BedController, option: str) -> None:
        target = require_controller(controller, MlilyClassicController)
        if target.faceplate not in app.RELEASE_HOLD_LAYOUTS or option not in _GESTURE_COMMANDS:
            raise invalid("option_unavailable")
        link = target._current()

        def publish(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                target._preset_gesture = option
                if target._is_current(link):
                    target.forward_controller_state_updates(_PRESET_GESTURE(option))

        with delivered(publish):
            await target._press(_GESTURE_COMMANDS[option])

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.profile.execution

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.write.uuid if self._link else ""

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "faceplate": self.faceplate,
            "route": self._link.wire if self._link else None,
            "settings_replies": sorted(self._seen),
        }

    def _is_current(self, link: Transport) -> bool:
        return self._link is link and self.client is link.client and link.client.is_connected

    def _check_link(self, link: Transport) -> None:
        if not self._is_current(link):
            raise BedNotConnectedError

    def _current(self) -> Transport:
        if self.command_side is not None:
            raise invalid("side_not_supported")
        if self._link is None:
            raise BedNotConnectedError
        self._check_link(self._link)
        return self._link

    def _notification(
        self, link: Transport, sender: BleakGATTCharacteristic, data: bytearray
    ) -> None:
        if self._is_current(link):
            packet = bytes(data)
            self.forward_raw_notification(sender.uuid, packet)
            self._seen.update(self._replies.feed(packet))

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        link = self._link
        first_subscription = link is None or not self._is_current(link)
        if first_subscription:
            link = select_link(client, third_service=self._third_service)
            self._replies = SettingsReplies()
            self._seen.clear()
            self._subscribed = False
            self._link = link
        assert link is not None
        if self._subscribed or not link.has_notifications:
            return
        try:
            result = await client.start_notify(link.notify, partial(self._notification, link))
            self._check_link(link)
            self._subscribed = result is not False
            if first_subscription and self._subscribed and link.wire == "FRAMED":
                await asyncio.sleep(protocol.STARTUP_MS / 1000)
                await self._write(link, protocol.INITIALIZE, asyncio.Event(), tracked=False)
            if first_subscription and self._side_available:
                self.forward_controller_state_updates(_SIDE(self._side))
            if first_subscription and self.faceplate in app.RELEASE_HOLD_LAYOUTS:
                self.forward_controller_state_updates(_PRESET_GESTURE(self._preset_gesture))
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise

    async def stop_notify(self) -> None:
        link = self._link
        if self._subscribed and link is not None and self._is_current(link):
            await link.client.stop_notify(link.notify)
            if self._is_current(link):
                self._subscribed = False

    def on_disconnect(self) -> None:
        self._link = None
        self._subscribed = False
        self._replies = SettingsReplies()
        self._seen.clear()
        if self.faceplate in (app.P1_SIDE_LAYOUTS | app.P1_MODE_LAYOUTS):
            self.forward_controller_state_updates(_SIDE(None))
        if self.faceplate in app.RELEASE_HOLD_LAYOUTS:
            self.forward_controller_state_updates(_PRESET_GESTURE(None))
        if self.supports_massage_timer and not self._slider:
            # A slider stop keeps running, and the shared select shows a cleared value as Off.
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(None))
        super().on_disconnect()

    async def _write(
        self, link: Transport, packet: bytes, cancel: asyncio.Event, *,
        tracked: bool = True, on_submit: Callable[[], None] | None = None,
        command_factory: Callable[[], bytes] | None = None,
        repeat_count: int = 1, repeat_delay_ms: int = 100,
    ) -> None:
        await self._write_gatt_with_retry(
            link.write.uuid,
            packet,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            response=link.response,
            characteristic=link.write,
            expected_client=link.client,
            before_write=partial(self._check_link, link),
            command_factory=command_factory,
            track_command_write=tracked,
            settle_write=True,
            write_timeout=10,
            on_submit=on_submit,
        )

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write(
            self._current(),
            command,
            cancel_event if cancel_event is not None else self._coordinator.cancel_command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
        )

    async def _release(self, link: Transport, delay_ms: int, *, cleanup: bool, mode: int) -> None:
        await asyncio.sleep(delay_ms / 1000)
        if not self._is_current(link):
            return
        try:
            await self._write(link, protocol.release(link.wire, mode), asyncio.Event(), tracked=not cleanup)
        except ConnectionError:
            if self._is_current(link):
                raise
            return
        if cleanup and (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    def motor_pulse_settings(self) -> tuple[int, int]:
        name, link = self._device_name, self._link
        tick_ms = (
            protocol.worker_interval(name, link.wire, rise=True)
            if link is not None and name is not None and len(name.strip()) >= 4
            else protocol.TICK_MS
        )
        return self._coordinator.motor_pulse_count, tick_ms

    async def _press(
        self, action: Action | None, *, held: bool | None = None,
        duration_ms: int | None = None, release_ms: int | None = None, long_only: bool = False,
    ) -> None:
        """Send one control; ``long_only`` is a key the handset sends only on a long press."""
        if action is None:
            raise self.not_supported("this remote control")
        held = action.repeat if held is None else held
        link = self._current()
        if action.raw_only and link.wire != "RAW":
            raise self.not_supported("this remote control on a P1 receiver")
        if long_only:
            # Releasing a long-press-only key ends it after 50 ms on framed links; bare links send nothing.
            release_ms = protocol.HELD_RELEASE_MS
        mode = self._p1_mode
        packet = protocol.control(action.payload(raw=link.wire == "RAW"), link.wire, mode)
        cancel = self._coordinator.cancel_command
        count, tick_ms = self.motor_pulse_settings()
        repeats = (self.leased_hold_refreshes(tick_ms) or count) if held else 1
        loop = asyncio.get_running_loop()
        deadline = None
        if duration_ms is not None:
            deadline = loop.time() + duration_ms / 1000
            repeats = (duration_ms + tick_ms - 1) // tick_ms
        submitted_at: float | None = None

        def submit() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()

        async def release() -> None:
            if submitted_at is not None and not (long_only and link.wire == "RAW"):
                delay = release_ms or (protocol.HELD_RELEASE_MS if held else protocol.TAP_RELEASE_MS)
                await self._release(link, delay, cleanup=True, mode=mode)

        async with self.releasing(release):
            for index in range(repeats):
                if cancel.is_set():
                    note_frame_skipped()
                    break
                if deadline is not None and loop.time() + 1e-9 >= deadline:
                    if submitted_at is None:
                        note_frame_skipped()
                    break
                await self._write(link, packet, cancel, on_submit=submit)
                if index + 1 < repeats and submitted_at is not None:
                    # Time spent waiting for a writer cannot advance its interval.
                    remaining_ms = tick_ms - (loop.time() - submitted_at) * 1000
                    if remaining_ms > 0:
                        await self._wait_for_cancel(cancel, remaining_ms)
            if deadline is not None and (remaining := deadline - loop.time()) > 0:
                await self._wait_for_cancel(cancel, remaining * 1000)

    async def move_back_up(self) -> None:
        await self._press(self.profile.back[0])

    async def move_back_down(self) -> None:
        await self._press(self.profile.back[1])

    async def move_legs_up(self) -> None:
        await self._press(self.profile.legs[0])

    async def move_legs_down(self) -> None:
        await self._press(self.profile.legs[1])

    @property
    def stop_keys(self) -> StopKeys | None:
        profile, raw = self.profile, self._link is not None and self._link.wire == "RAW"
        presets = (profile.zero_g, profile.anti_snore, profile.tv, profile.lounge, *profile.memories)
        actions = (
            *profile.back, *profile.legs, *(profile.both or ()), profile.flat,
            *(preset.recall for preset in presets if preset is not None),
            *(action for _name, action in profile.additional),
        )
        return stop_keys(
            {
                action.opcode: action.payload(raw=raw)[0]
                for action in actions
                if action is not None and not action.raw_only
            },
            # The app's spoken "stop" is 47, whichever remote is open.
            sends_all_off=True, remote=self.faceplate, one_byte=raw,
        )

    async def _write_stop_key(self, code: int) -> None:
        link = self._current()
        frame = protocol.control(bytes((code,)), link.wire, self._p1_mode)
        await self._write(link, frame, asyncio.Event())

    @ends_position
    async def stop_all(self) -> None:
        context = current_command_context()
        if CONTROLLER_GESTURE_RELEASE.get() or (
            context is not None
            and any(owner.cleanup_stop_sent for owner in context.preempted_contexts)
        ):
            return
        mode = self._p1_mode
        await settled(self._release(self._current(), protocol.HELD_RELEASE_MS, cleanup=False, mode=mode))

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    async def _move_both(self, up: bool) -> None:
        both = self.profile.both
        await self._press(both[0 if up else 1] if both is not None else None)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # A numbered motor only gets a cover when the faceplate names its role.
        axes = [
            replace(axis, stop_scope="side", key_codes=(up.opcode, down.opcode))
            for axis, (up, down) in zip(super().motor_control_specs[:2], (self.profile.back, self.profile.legs), strict=True)
            if up is not None and down is not None
        ]
        up, down = self.profile.both or (None, None)
        if up is not None and down is not None:
            axes.append(MotorControlSpec(
                key="back_legs", translation_key="back_legs",
                open_fn=lambda controller: require_controller(controller, MlilyClassicController)._move_both(True),
                close_fn=lambda controller: require_controller(controller, MlilyClassicController)._move_both(False),
                stop_fn=lambda controller: controller.stop_all(), scheduler_resource="motor:*", stop_scope="side",
                key_codes=(up.opcode, down.opcode),
            ))
        extras = dict(self.profile.additional)
        for key in app.EXTRA_AXES:
            if f"{key}_up" in extras and f"{key}_down" in extras:
                axes.append(MotorControlSpec(
                    key, key,
                    partial(self._extra_press, key=f"{key}_up"),
                    partial(self._extra_press, key=f"{key}_down"),
                    lambda controller: controller.stop_all(), scheduler_resource="motor:*", stop_scope="side",
                    key_codes=(extras[f"{key}_up"].opcode, extras[f"{key}_down"].opcode),
                ))
        if self.faceplate == "U3RM":
            axes.append(MotorControlSpec(
                _AUX_SECTION, "mlily_classic_selected_section",
                partial(self._aux_press, up=True), partial(self._aux_press, up=False),
                lambda controller: controller.stop_all(), scheduler_resource="motor:*", stop_scope="side",
                hold=ControllerMotorHoldSpec("selected_up", "selected_down", stop_scope="side"),
            ))
        return tuple(axes)

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.motor_control_specs)

    @staticmethod
    async def _extra_press(controller: BedController, *, key: str) -> None:
        target = require_controller(controller, MlilyClassicController)
        await target._press(target._extra(key), long_only=key in target.profile.long_only)

    def _extra(self, key: str) -> Action | None:
        return dict(self.profile.additional).get(key)

    def _single_axis_actions(self) -> dict[str, Action]:
        extras = dict(self.profile.additional)
        single = {}
        for axis in app.EXTRA_AXES:
            up, down = f"{axis}_up", f"{axis}_down"
            if up in extras and down not in extras:
                single[up] = extras[up]
            elif down in extras and up not in extras:
                single[down] = extras[down]
        return single

    @staticmethod
    async def _aux_press(controller: BedController, *, up: bool) -> None:
        target = require_controller(controller, MlilyClassicController)
        await target._press(app.U3RM_ARROWS[target._auxiliary][not up])

    @property
    def supports_preset_flat(self) -> bool:
        return self.profile.flat is not None

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.profile.zero_g is not None

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.profile.anti_snore is not None

    @property
    def supports_preset_tv(self) -> bool:
        return self.profile.tv is not None and self.faceplate != "U3RM"

    @property
    def supports_preset_lounge(self) -> bool:
        return self.profile.lounge is not None

    @property
    def memory_slot_count(self) -> int:
        return len(self.profile.memories)

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return any(preset is not None and preset.save is not None for preset in self.profile.memories)

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return (
            super().is_memory_slot_recallable(memory_num)
            and self.profile.memories[memory_num - 1] is not None
        )

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        if not self.is_memory_slot_recallable(memory_num):
            return False
        preset = self.profile.memories[memory_num - 1]
        return preset is not None and preset.save is not None

    def _preset_actions(self) -> dict[str, Action]:
        presets = {
            key: preset.recall for key, preset in (
                ("zero_g", self.profile.zero_g), ("anti_snore", self.profile.anti_snore),
                ("tv", self.profile.tv), ("lounge", self.profile.lounge),
                *((f"memory_{i}", p) for i, p in enumerate(self.profile.memories, 1)),
            ) if preset is not None
        }
        if self.profile.flat is not None:
            presets["flat"] = self.profile.flat
        return presets

    def _repeat_preset(self, key: str, action: Action) -> bool:
        if key in app.MUTABLE_GESTURES.get(self.faceplate, ()):
            return self._preset_gesture == "hold"
        if self.faceplate == "E3RM" and key in app.E3RM_MEMORIES:
            return True
        return action.repeat

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            *(key for key, action in self._preset_actions().items() if self._repeat_preset(key, action)),
            *(key for key, action in self._single_axis_actions().items() if action.repeat),
            *(("selected_up", "selected_down") if self.faceplate == "U3RM" else ()),
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        return ControllerHoldSpec(control) if control in self.held_control_options else None

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or type(duration_ms) is not int or not 0 < duration_ms <= 60_000:
            raise invalid("option_unavailable")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        duration_ms = self.leased_hold_ms(duration_ms)
        if control in ("selected_up", "selected_down"):
            action = app.U3RM_ARROWS[self._auxiliary][control == "selected_down"]
            await self._press(action, duration_ms=duration_ms)
        elif (action := self._single_axis_actions().get(control)) is not None:
            await self._press(action, duration_ms=duration_ms)
        else:
            await self._recall_preset(control, duration_ms=duration_ms)

    async def _recall_preset(self, key: str, *, duration_ms: int | None = None) -> None:
        action = self._preset_actions().get(key)
        if action is None:
            raise self.not_supported(key)
        await self._press_preset(
            key, action, held=self._repeat_preset(key, action), duration_ms=duration_ms,
        )

    async def _press_preset(
        self, key: str, action: Action | None, *,
        held: bool | None = None, duration_ms: int | None = None,
    ) -> None:
        def select_auxiliary(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and self.faceplate == "U3RM" and key in _AUX_PRESETS:
                self._auxiliary = _AUX_PRESETS[key]

        with delivered(select_auxiliary):
            await self._press(action, held=held, duration_ms=duration_ms)

    async def preset_flat(self) -> None:
        await self._recall_preset("flat")

    async def preset_zero_g(self) -> None:
        await self._recall_preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._recall_preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._recall_preset("tv")

    async def preset_lounge(self) -> None:
        await self._recall_preset("lounge")

    def _memory(self, memory_num: int) -> Preset:
        self.validate_memory_recall(memory_num)
        preset = self.profile.memories[memory_num - 1]
        assert preset is not None
        return preset

    async def preset_memory(self, memory_num: int) -> None:
        await self._recall_preset(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        await self._press(
            self._memory(memory_num).save,
            release_ms=protocol.HELD_RELEASE_MS if self.faceplate == "E3RM" else None,
        )

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.light is not None

    @property
    def supports_lights(self) -> bool:
        return self.supports_light_toggle_control

    async def lights_toggle(self) -> None:
        await self._press(self.profile.light)

    @property
    def supports_massage(self) -> bool:
        return self.profile.has_massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.profile.massage_off is not None and not self._has_massage_switch

    @property
    def _has_massage_switch(self) -> bool:
        return self.profile.massage_off is not None and "massage_on" in dict(self.profile.additional)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._has_massage_switch:
            return ()
        return (on_off_switch(
            "mlily_classic_massage", "massage",
            partial(self._extra_press, key="massage_on"),
            lambda controller: controller.massage_off(),
            card=CARD_MASSAGE,
        ),)

    @property
    def supports_massage_toggle_control(self) -> bool:
        return self.profile.popup or self._extra("massage_toggle") is not None

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.profile.massage_mode is not None

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self.profile.massage_down is not None and self.profile.massage_down[0] is not None

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self.profile.massage_down is not None and self.profile.massage_down[1] is not None

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return self.profile.massage_up is not None and self.profile.massage_up[0] is not None

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return self.profile.massage_up is not None and self.profile.massage_up[1] is not None

    @property
    def supports_massage_timer(self) -> bool:
        return self.profile.popup or bool(self.profile.timer) or self._slider

    @property
    def _slider(self) -> bool:
        return self.faceplate in app.SLIDER_OFF

    @property
    def massage_timer_options(self) -> list[int]:
        if self._slider:
            return list(app.SLIDER_TIMERS)
        return list(app.Y6RM_TIMERS) if self.profile.popup else [minutes for minutes, _ in self.profile.timer]

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self._slider

    @property
    def massage_timer_is_assumed(self) -> bool:
        return self.supports_massage_timer

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.massage_timer_options and not (minutes == 0 and self._slider):
            raise invalid("option_unavailable")
        if self._slider:
            # The slider writes the framed command on either link, with no end.
            code = app.SLIDER_TIMERS.get(minutes, app.SLIDER_OFF[self.faceplate])
            await self._write_popup(richmat.command(code), minutes)
        elif self.profile.popup:
            await self._write_popup(richmat.command(app.Y6RM_TIMERS[minutes]), minutes)
        else:
            link = self._current()
            with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=partial(self._is_current, link)):
                await self._press(dict(self.profile.timer)[minutes])

    async def _write_popup(self, frame: bytes, minutes: int | None) -> None:
        link = self._current()
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=partial(self._is_current, link)):
            await self._write(link, frame, self._coordinator.cancel_command)

    async def massage_off(self) -> None:
        await self._press(self.profile.massage_off)

    async def massage_toggle(self) -> None:
        if not self.profile.popup:
            await self._press(self._extra("massage_toggle"))
            return
        await self._write_popup(protocol.massage_popup("toggle"), None)

    @property
    def supports_massage_intensity_step_control(self) -> bool:
        return self.supports_massage_intensity_up_control and self._extra("intensity_down") is not None

    @property
    def supports_massage_intensity_up_control(self) -> bool:
        return self._extra("intensity_up") is not None

    async def massage_intensity_up(self) -> None:
        await self._press(self._extra("intensity_up"))

    async def massage_intensity_down(self) -> None:
        await self._press(self._extra("intensity_down"))

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self._extra("head_toggle") is not None

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self._extra("foot_toggle") is not None

    async def massage_head_toggle(self) -> None:
        await self._press(self._extra("head_toggle"))

    async def massage_foot_toggle(self) -> None:
        await self._press(self._extra("foot_toggle"))

    @property
    def supports_child_lock(self) -> bool:
        return self._extra("child_lock") is not None

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return super().replaced_standard_button_keys | {"child_lock_toggle"}

    async def child_lock_toggle(self) -> None:
        await self._extra_press(self, key="child_lock")

    @property
    def supports_synchro(self) -> bool:
        return self._extra("sync_on") is not None and self._extra("sync_off") is not None

    async def set_synchro(self, enabled: bool) -> None:
        link = self._current()
        with self.sent_state(SYNCHRO_MODE(enabled), is_current=partial(self._is_current, link)):
            await self._extra_press(self, key="sync_on" if enabled else "sync_off")

    async def massage_mode_step(self) -> None:
        await self._press(self.profile.massage_mode)

    async def _massage_step(self, zone: int, up: bool) -> None:
        actions = self.profile.massage_up if up else self.profile.massage_down
        await self._press(actions[zone] if actions is not None else None)

    async def massage_head_up(self) -> None:
        await self._massage_step(0, True)

    async def massage_head_down(self) -> None:
        await self._massage_step(0, False)

    async def massage_foot_up(self) -> None:
        await self._massage_step(1, True)

    async def massage_foot_down(self) -> None:
        await self._massage_step(1, False)

    @staticmethod
    async def _reset_settings(controller: BedController) -> None:
        target = require_controller(controller, MlilyClassicController)
        await target._press(target.profile.reset)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec] = []

        async def save(controller: BedController, *, preset: Preset, key: str) -> None:
            target = require_controller(controller, MlilyClassicController)
            await target._press_preset(key, preset.save)

        for key, label, preset in (
            ("zero_g", "Save zero gravity", self.profile.zero_g),
            ("anti_snore", "Save anti-snore", self.profile.anti_snore),
            ("tv", "Save tilt position" if self.faceplate == "U3RM" else "Save TV position", self.profile.tv),
            ("lounge", "Save lounge position", self.profile.lounge),
        ):
            if preset is not None and preset.save is not None:
                specs.append(save_button(
                    f"mlily_classic_save_{key}", label, partial(save, preset=preset, key=key),
                    key_code=preset.save.opcode,
                ))
        if self.faceplate == "U3RM":
            async def head_lumbar(controller: BedController) -> None:
                target = require_controller(controller, MlilyClassicController)
                await target._press_preset("head_lumbar", app.U3RM_HEAD_LUMBAR.recall)

            for key, label, press in (
                ("mlily_classic_head_lumbar", "Head lumbar position", head_lumbar),
                ("mlily_classic_tilt_position", "Tilt position", lambda ctrl: ctrl.preset_tv()),
            ):
                preset_button = catalog_button(key, label, press, kind=Kind.PRESET, invalidates_position=True)
                assert preset_button is not None
                specs.append(preset_button)
            specs.append(save_button(
                "mlily_classic_save_head_lumbar", "Save head lumbar position",
                partial(save, preset=app.U3RM_HEAD_LUMBAR, key="head_lumbar"),
            ))
        extras = dict(self.profile.additional)
        for key, (label, kind) in app.EXTRA_LABELS.items():
            if key not in extras or key == "massage_on" and self._has_massage_switch:
                continue
            control = catalog_button(
                f"mlily_classic_{key}", label, partial(self._extra_press, key=key), kind=kind,
                key_code=extras[key].opcode,
            )
            assert control is not None
            specs.append(control)
            if (save_key := f"{key}_save") in extras:
                specs.append(save_button(
                    f"mlily_classic_save_{key}", f"Save {label.lower()}",
                    partial(self._extra_press, key=save_key), key_code=extras[save_key].opcode,
                ))
        for key, action in self._single_axis_actions().items():
            axis, way = key.rsplit("_", 1)
            direction = catalog_button(
                f"mlily_classic_{key}", f"{app.AXIS_LABELS[axis]} {way}",
                partial(self._extra_press, key=key), kind=Kind.MOTOR, invalidates_position=True,
                hold=ControllerHoldSpec(key) if action.repeat else None,
            )
            assert direction is not None
            specs.append(direction)
        if self.supports_child_lock:
            specs.append(child_lock_button())
        if self.profile.reset is not None:
            reset = catalog_button(
                "mlily_classic_reset", "Reset bed settings",
                self._reset_settings,
                requires_confirmation=True, enforce_confirmation=True,
            )
            assert reset is not None
            specs.append(reset)
        if self.profile.both is not None and None in self.profile.both:
            up = self.profile.both[0] is not None
            direction = "up" if up else "down"
            combined = catalog_button(
                f"mlily_classic_back_legs_{direction}", f"Back and legs {direction}",
                lambda controller: require_controller(controller, MlilyClassicController)._move_both(up),
                cancel_movement=True,
            )
            assert combined is not None
            specs.append(combined)
        refresh = catalog_button(
            "mlily_classic_refresh_settings", "Refresh available settings",
            lambda controller: controller.async_refresh_diagnostics(), diagnostic=True, enabled=False,
        )
        assert refresh is not None
        return (*specs, refresh)

    async def async_refresh_diagnostics(self) -> None:
        link = self._current()
        cancel = self._coordinator.cancel_command
        probes = [protocol.LAMP_QUERY, protocol.AROMA_QUERY]
        if self.profile.alarm:
            probes.insert(0, protocol.ALARM_QUERY)
        for index, packet in enumerate(probes):
            if index and await self._wait_for_cancel(cancel, protocol.QUERY_SPACING_MS):
                return
            await self._write(link, packet, cancel)

    @staticmethod
    async def _wait_for_cancel(cancel: asyncio.Event, delay_ms: float) -> bool:
        try:
            await asyncio.wait_for(cancel.wait(), delay_ms / 1000)
        except TimeoutError:
            return False
        return True

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = protocol.alarm_capability(self._available_alarm_codes)
        return replace(capability, live_check=not self.profile.alarm_shortcut) if capability is not None else None

    @property
    def _available_alarm_codes(self) -> dict[str, int]:
        return {f"{code:02x}": code for code in self.profile.alarm_codes}

    def _alarm_code(self, alarm: AlarmRequest) -> int:
        capability = self.alarm_capability
        if capability is None:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        if not alarm.enabled:
            return 0
        if alarm.wake_action not in capability.wake_actions:
            raise invalid("mlily_classic_alarm_action")
        available = self._available_alarm_codes
        try:
            return rise.alarm_action(available, protocol.alarm_choices(available, alarm))
        except (KeyError, ValueError) as err:
            raise invalid("mlily_classic_alarm_action") from err

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._alarm_code(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link = self._current()
        if self.profile.alarm_shortcut:
            return
        if "alarm_capable" not in self._seen:
            await self._query_setting(link, protocol.ALARM_QUERY)
        if "alarm_capable" not in self._seen:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)

    async def _query_setting(self, link: Transport, probe: bytes) -> None:
        cancel = self._coordinator.cancel_command
        await self._write(link, probe, cancel, tracked=False)
        if await self._wait_for_cancel(cancel, protocol.QUERY_SPACING_MS):
            raise asyncio.CancelledError
        self._check_link(link)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (ControllerNumberSpec(
            "mlily_classic_led_timeout",
            "richmat_resource_lamp_timeout",
            _LED_TIMEOUT,
            0, 300, 1,
            lambda controller, value: require_controller(controller, MlilyClassicController)._set_led_timeout(value),
            "s",
            assumed_state=True,
            entity_registry_enabled_default=False,
            card=CARD_LIGHTING,
        ),)

    async def _set_led_timeout(self, value: float) -> None:
        if not 0 <= value <= 300 or value != int(value):
            raise invalid("mlily_classic_led_timeout")
        link = self._current()
        await self._require_led(link)
        seconds = int(value)
        with self.sent_state(_LED_TIMEOUT(seconds), is_current=partial(self._is_current, link)):
            await self._write(
                link, richmat.light_timer(seconds >> 8, seconds),
                self._coordinator.cancel_command,
            )

    async def _require_led(self, link: Transport) -> None:
        if self._seen.isdisjoint(_LED_REPLIES):
            await self._query_setting(link, protocol.LAMP_QUERY)
        if self._seen.isdisjoint(_LED_REPLIES):
            raise invalid("mlily_classic_led_missing")

    async def set_led_color(self, rgb: tuple[int, int, int]) -> None:
        """Set the Settings accessory's color independently of the handset's light button."""
        link = self._current()
        await self._require_led(link)
        cancel = self._coordinator.cancel_command
        await self._write(link, richmat.rgb(*rgb), cancel)
        await self._wait_for_cancel(cancel, protocol.SETTINGS_SPACING_MS)

    async def set_aroma_timers(self, times: tuple[int, int, int]) -> None:
        link = self._current()
        if "aroma_capable" not in self._seen:
            await self._query_setting(link, protocol.AROMA_QUERY)
        if "aroma_capable" not in self._seen:
            raise invalid("mlily_classic_aroma_missing")
        cancel = self._coordinator.cancel_command
        for index, value in enumerate(times):
            if index and await self._wait_for_cancel(cancel, protocol.SETTINGS_SPACING_MS):
                note_frame_skipped()
                return
            await self._write(link, protocol.aroma(0x1B + index, value), cancel)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._current()
        action = self._alarm_code(alarm)
        await self.check_alarm(alarm)
        self._check_link(link)
        cancel = self._coordinator.cancel_command
        second: bytes | None = None

        def first_frame() -> bytes:
            nonlocal second
            minutes = 0
            if alarm.enabled:
                minutes = alarm.minutes_until(dt_util.now()) if alarm.time_provided else 24 * 60
            self._seen.discard("alarm_set_ack")
            self._seen.discard("alarm_cancel_ack")
            first, second = richmat.countdown(minutes, action)
            return first

        await self._write(link, b"", cancel, command_factory=first_frame)
        if second is None:
            return
        if await self._wait_for_cancel(cancel, protocol.ALARM_SPACING_MS):
            note_frame_skipped()
            return
        await self._write(link, second, cancel)


async def build_controller(ctx: BuildContext) -> MlilyClassicController:
    return MlilyClassicController(
        ctx.coordinator,
        faceplate=ctx.variant or "",
        device_name=ctx.live_device_name,
        third_service=ctx.data.get(CONF_RICHMAT_CLASSIC_THIRD_SERVICE) is True,
    )
