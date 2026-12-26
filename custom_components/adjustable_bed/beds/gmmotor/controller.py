"""GM Control 4.6.6 explicit P1 product/controller session.

No legacy Richmat profile is selected or changed by this controller. Primary
control admission and state transitions come from the generated GM catalog.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import countdown_minutes
from ...card import CARD_UTILITY
from ...codec import richmat as codec
from ...const import CONF_GMMOTOR_SIDE, CONF_PRODUCT_TYPE
from ...controller_state import StateKey, sided
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController
from ..builder import BuildContext
from ..catalog_buttons import (
    MUSIC_LOCK_CODE,
    Kind,
    catalog_button,
    classify,
    massage_timer_minutes,
    unique_buttons,
)
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..richmat.key_names import KeyNames, key_names
from ..richmat.labels import PRESS_SETTING, function_label, tap_saves
from ..richmat_stop import RichmatStop, ends_position
from .catalog_types import Phase
from .notifications import Event, Value, common, desk21, extra
from .profiles import Action, command_name, load_profile
from .protocol import (
    FrameBuffer,
    MalformedNotification,
    Material,
    clock_frames,
    countdown_frames,
    delete_alarm,
    light_color,
    light_timeout,
    query_alarm,
    query_sleep_name,
    query_snore,
    repeating_alarm,
    snore_config,
    snore_enabled,
    stop_packet,
)
from .requests import GmmotorActions, Request
from .sessions import product_ui_states
from .transport import Transport, native_write_lock, select_p1

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)
_WRITE_INTERVAL = 0.1
_MENU_INTERVAL = 0.3
_REMAINDER_TIMEOUT = 0.5
# HA action-readiness bound, not a protocol command interval.
_CAPABILITY_TIMEOUT = 5.0


def _name(action: Action) -> str:
    """The control's catalog name; an empty app slot sending one command takes its name."""
    name = action.material.name
    if name == "deviceFunctionItemNone" and len(sent := action.codes("normal") - {0}) == 1:
        name = command_name(next(iter(sent))) or name
    return name


def _label(action: Action) -> str:
    name = _name(action)
    if name in PRESS_SETTING and any(row[0] != row[2] for row in action.transitions):
        return PRESS_SETTING[name]
    return function_label(name.replace("VersionOne", ""))


def _is_flat(action: Action) -> bool:
    """A MotorReset button showing the app's flat icon that sends Flat (0x31) on both links."""
    material = action.material
    return (
        material.name == "deviceFunctionItemMotorReset"
        and action.gesture != 2
        and material.code(single=False) == material.code(single=True) == 0x31
    )


def _music_lock_tap(action: Action) -> bool:
    """Whether the control's tap is the speaker's music lock key, never offered."""
    return action.codes("normal") == {MUSIC_LOCK_CODE}


def _key_code(action: Action, *, long: bool) -> int | None:
    """The command byte of a tap or a long press, if it is one in every app mode."""
    codes = action.codes("long" if long else "normal") - {0}
    return next(iter(codes)) if len(codes) == 1 else None


def _tap_saves(action: Action) -> bool:
    """Whether every tap of the control saves its position, in any app mode."""
    codes = action.codes("normal") - {0}
    return bool(codes) and all(tap_saves(action.material.name, code) for code in codes)


def _long_saves(action: Action) -> bool | None:
    """Whether a long press saves the control's position; None if it sends nothing
    the short press does not.

    In this app's vocabulary a preset's or memory's own long operand saves it
    (``66`` saves zero gravity, ``2B`` memory 1). A zero operand saves nothing.
    """
    long, normal = action.codes("long"), action.codes("normal")
    if long <= normal:
        return None
    control = classify(_label(action))
    return (
        control is not None
        and control.kind in (Kind.PRESET, Kind.MEMORY)
        and 0 not in long
        and not long & normal
    )


PROFILE: Final = StateKey[str]("gmmotor_profile")
ALARM_CHOICES: Final = StateKey[dict[str, object]]("gmmotor_alarm_choices")
UI_STATE: Final = StateKey[object]("gmmotor_ui_state")
EVENT: Final = StateKey[str]("gmmotor_event")
EVENTS: Final = StateKey[dict[str, Value]]("gmmotor_events")
ALARMS: Final = StateKey[list[dict[str, Value]]]("gmmotor_alarms")
SLEEP_NAME: Final = StateKey[str]("gmmotor_sleep_name")
INVALID_NOTIFICATIONS: Final = StateKey[int]("gmmotor_invalid_notifications")


class GmmotorController(RichmatStop, GmmotorActions):
    """One physical P1 session with an explicitly selected app product."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, profile: str, side: str = "left"
    ) -> None:
        super().__init__(coordinator)
        self.profile = load_profile(profile)
        if side not in ("left", "right", "both"):
            raise ValueError("Invalid GM Control bed side")
        self._side = side
        self._ui_states = product_ui_states(
            coordinator.hass, str(coordinator.address), self.profile.key
        )
        self._transport: Transport | None = None
        self._subscribed = False
        self._last_write: float | None = None
        self._buffer = FrameBuffer()
        self._remainder_timer: asyncio.TimerHandle | None = None
        self._events: dict[str, Value] = {}
        self._capability_changed = asyncio.Event()
        self._alarms: list[dict[str, Value]] = []
        self._invalid_notifications = 0
        self._write_lock = native_write_lock(coordinator.hass)
        self.forward_controller_state_updates(
            PROFILE(self.profile.key),
            ALARM_CHOICES(dict(self.profile.alarm_choices)),
            UI_STATE(self._ui_state),
        )

    @property
    def key_names(self) -> KeyNames | None:
        return key_names(self.profile.key, words=True)

    @property
    def control_characteristic_uuid(self) -> str:
        return self._transport.write.uuid if self._transport else ""

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_motor_control(self) -> bool:
        # Physical axes are not inferred from catalog button names. Every app
        # control is exposed by the generic held/button contract instead.
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_single_address_pairing(self) -> bool:
        return 1 in self.profile.sides

    @property
    def memory_slot_count(self) -> int:
        return 0

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def _side_value(self) -> int:
        return {"left": 0, "right": 1, "both": 2}[self.command_side or self._side]

    @property
    def _ui_state(self) -> int:
        return self._ui_states.get(self._side_value, self.profile.initial_state)

    @_ui_state.setter
    def _ui_state(self, state: int) -> None:
        self._ui_states[self._side_value] = state

    @property
    def _single(self) -> bool:
        return self._transport.single if self._transport else False

    @property
    def held_control_options(self) -> tuple[str, ...]:
        # A hold carries no confirmation, so it never reaches the control box lock.
        return tuple(
            f"gm_{i}" for i, a in enumerate(self.profile.controls)
            if not a.phone_only and "ControlBoxLock" not in a.material.name
        )

    def _control(self, control: str) -> Action:
        for i, action in enumerate(self.profile.controls):
            if control == f"gm_{i}" and not action.phone_only:
                return action
        raise ValueError("This GM Control action is not in the selected product")

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        action = self._control(control)
        if type(duration_ms) is not int or not 0 <= duration_ms <= 60000:
            raise ValueError("Choose a duration of up to 60 seconds")
        phase = "long" if action.gesture in (2, 3, 4) and duration_ms >= 3000 else "normal"
        if action.gesture == 2 and duration_ms < 3000:
            return  # The source releases a long-only control without sending.
        if phase == "normal" and _music_lock_tap(action):
            raise ValueError("The music lock key's tap is not offered")
        action.apply(self._ui_state, phase, side=self._side_value, single=self._single)

    def controller_button_available(self, key: str) -> bool:
        control = key.removesuffix("_long")
        try:
            action = self._control(control)
        except ValueError:
            return False
        phase: Phase = "long" if key.endswith("_long") or action.gesture == 2 else "normal"
        if phase == "normal" and action.codes(phase, self._ui_state) == {0}:
            # BRRM, YFRM and YGRM save only after Press and hold; until
            # then the key sends an empty command.
            return not _tap_saves(action)
        return any(row[0] == self._ui_state and row[1] == phase for row in action.transitions)

    @property
    def _massage_timer_controls(self) -> dict[int, str]:
        """The product's fixed-duration massage timer controls, by their minutes.

        A product with a single duration keeps its button.
        """
        timers: dict[int, str] = {}
        for i, action in enumerate(self.profile.controls):
            minutes = massage_timer_minutes(action.material.name)
            if minutes is not None and not action.phone_only:
                timers.setdefault(minutes, f"gm_{i}")
        return timers if len(timers) > 1 else {}

    # Each timer control sets its duration, so they are one timer select.
    @property
    def supports_massage_timer(self) -> bool:
        return bool(self._massage_timer_controls)

    @property
    def auto_enable_massage(self) -> bool:
        # The app always shows a product's massage timers.
        return super().auto_enable_massage or self.supports_massage_timer

    @property
    def massage_timer_options(self) -> list[int]:
        return sorted(self._massage_timer_controls)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        # No timer control turns the timer off.
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        control = self._massage_timer_controls.get(minutes)
        if control is None:
            raise ValueError("Choose a massage timer this product offers")
        # The bed reports no timer.
        # A one-address pair's sides each have a timer.
        with self.sent_state(sided(MASSAGE_TIMER_MINUTES, self.command_side)(minutes)):
            await self.hold_control(control, 0)

    @property
    def newly_enabled_entities(self) -> frozenset[tuple[str, str]]:
        # The Motor reset button was a disabled extra before it became Flat.
        return frozenset(
            ("button", f"gm_{i}")
            for i, action in enumerate(self.profile.controls)
            if _is_flat(action)
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec | None] = []
        timed = bool(self._massage_timer_controls)
        listed: set[tuple[object, ...]] = set()
        for i, action in enumerate(self.profile.controls):
            if action.phone_only:
                continue
            # A control the app lists twice (DWRN's pillow) gets one button.
            signature = (action.material.name, action.gesture, tuple(action.transitions))
            if signature in listed:
                continue
            listed.add(signature)
            if timed and massage_timer_minutes(_name(action)) is not None:
                continue  # The massage timer select sends these.
            control = f"gm_{i}"
            label = _label(action)
            duration = 1000 if action.gesture == 1 else 3000 if action.gesture == 2 else 0
            tap_save = _tap_saves(action)
            # A tap that saves and a long press that recalls trade buttons.
            swapped = tap_save and action.gesture in (3, 4) and _long_saves(action) is not None
            if swapped:
                duration = 3000
            # A long-press-only control's one gesture may be its save.
            saves = action.gesture == 2 and _long_saves(action) or tap_save and not swapped
            if not _music_lock_tap(action):
                specs.append(
                    catalog_button(
                        control,
                        "Save " + label if saves else "Flat" if _is_flat(action) else label,
                        lambda ctrl, c=control, d=duration: ctrl.hold_control(c, d),
                        kind=Kind.SAVE if saves else None,
                        hold=ControllerHoldSpec(control, 100, 0)
                        if action.gesture == 1 and not saves
                        else None,
                        key_code=_key_code(action, long=swapped or action.gesture == 2),
                    )
                )
            if action.gesture in (3, 4) and (saves := _long_saves(action)) is not None:
                specs.append(
                    catalog_button(
                        control + "_long",
                        "Save " + label if saves else label + " (long press)",
                        lambda ctrl, c=control, d=0 if swapped else 3000: ctrl.hold_control(c, d),
                        kind=Kind.SAVE if saves else None,
                        # Another long operand's effect is unnamed: there to enable.
                        enabled=saves,
                        key_code=_key_code(action, long=not swapped),
                    )
                )
        return unique_buttons(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                key="gmmotor_state",
                translation_key="gmmotor_state",
                state_key=EVENT,
                icon="mdi:bed",
                attribute_keys=(
                    EVENTS,
                    ALARMS,
                    UI_STATE,
                    PROFILE,
                    ALARM_CHOICES,
                    SLEEP_NAME,
                    INVALID_NOTIFICATIONS,
                ),
                card=CARD_UTILITY,
                entity_registry_enabled_default=False,
            ),
        )

    async def _pause(self, seconds: float, cancel: asyncio.Event) -> bool:
        if cancel.is_set():
            return False
        try:
            async with asyncio.timeout(max(0, seconds)):
                await cancel.wait()
        except TimeoutError:
            return True
        return False

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        transport, client = self._transport, self.client
        if transport is None or client is None or not client.is_connected:
            raise ConnectionError("GM Control session is not ready")
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        # Native rejects oversize P1 writes, rather than silently fragmenting.
        if len(command) > min(client.mtu_size - 3, 512):
            raise ValueError("GM Control command exceeds this connection's ATT payload")
        for index in range(repeat_count):
            if cancel.is_set():
                return
            now = asyncio.get_running_loop().time()
            if self._last_write is not None:
                interval = (
                    _WRITE_INTERVAL if index == 0 else max(_WRITE_INTERVAL, repeat_delay_ms / 1000)
                )
                if not await self._pause(max(0, self._last_write + interval - now), cancel):
                    return
            async with self._write_lock:
                self._last_write = asyncio.get_running_loop().time()
                async with asyncio.timeout(15):
                    # The base helper does not retry failed writes. It retains
                    # production tracing and checks cancellation after its lane.
                    await self._write_gatt_with_retry(
                        transport.write.uuid,
                        command,
                        cancel_event=cancel,
                        response=transport.response,
                        characteristic=transport.write,
                    )

    async def _phase(self, action: Action, phase: Phase, cancel: asyncio.Event) -> None:
        state, packet = action.apply(
            self._ui_state, phase, side=self._side_value, single=self._single
        )
        self._ui_state = state
        self.forward_controller_state_update(UI_STATE, state)
        if packet:
            await self.write_command(packet, cancel_event=cancel)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        action = self._control(control)
        cancel = self._coordinator.cancel_command
        sent = False
        # While Memory is armed, the app turns a held position into one saving tap.
        gesture = 0 if action.gesture == 1 and action.saves_from(self._ui_state) else action.gesture
        try:
            if gesture == 1:
                # Sustain first fires at 100ms, then every 100ms. A sub-tick
                # release emits neither the command nor its bound release.
                for _ in range(duration_ms // 100):
                    if not await self._pause(_WRITE_INTERVAL, cancel):
                        return
                    sent = True
                    await self._phase(action, "normal", cancel)
            elif gesture in (2, 3, 4) and duration_ms >= 3000:
                if await self._pause(3, cancel):
                    await self._phase(action, "long", cancel)
                    if duration_ms > 3000:
                        await self._pause((duration_ms - 3000) / 1000, cancel)
            elif gesture != 2:
                if gesture in (3, 4) and duration_ms:
                    if not await self._pause(duration_ms / 1000, cancel):
                        return
                sent = True
                await self._phase(action, "normal", cancel)
                if gesture == 0 and duration_ms:
                    await self._pause(duration_ms / 1000, cancel)
        finally:
            if sent and action.gesture in (0, 1) and "release" in action.phases:
                await self._phase(action, "release", asyncio.Event())

    @property
    def stop_keys(self) -> StopKeys | None:
        single = self._single
        materials = [action.material for action in self.profile.controls if not action.phone_only]
        return stop_keys(
            {item.code(single=False): item.code(single=single) for item in materials},
            sends_all_off=True, remote=self.profile.key, one_byte=single,
        )

    @property
    def _stopped_side(self) -> int | None:
        return None if self._single else self._side_value

    async def _write_stop_key(self, code: int) -> None:
        await self.write_command(
            codec.function(code, self._side_value, single=self._single),
            cancel_event=asyncio.Event(),
        )

    @ends_position
    async def stop_all(self) -> None:
        await self.write_command(
            stop_packet(side=self._side_value, single=self._single), cancel_event=asyncio.Event()
        )

    def _expire_remainder(self) -> None:
        self._remainder_timer = None
        self._buffer.clear()

    def _cancel_remainder(self) -> None:
        if self._remainder_timer:
            self._remainder_timer.cancel()
            self._remainder_timer = None

    def _receive(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        self.forward_raw_notification(sender.uuid, bytes(data))
        self._cancel_remainder()
        try:
            for kind, frame in self._buffer.extract(bytes(data)):
                if kind == 64:
                    continue  # OTA payload excluded; shared extraction/CRC retained.
                for event in (
                    extra(frame) if kind == 32 else desk21(frame) if kind == 33 else common(frame)
                ):
                    self._accept(event)
        except MalformedNotification:
            self._invalid_notifications += 1
            self._buffer.clear()
            self.forward_controller_state_update(INVALID_NOTIFICATIONS, self._invalid_notifications)
            _LOGGER.debug("Rejected malformed GM Control notification", exc_info=True)
        finally:
            # HA intentionally guarantees cleanup after malformed input, unlike
            # the source's stalled extraction/aborted async-handler paths.
            if self._buffer.pending:
                self._remainder_timer = asyncio.get_running_loop().call_later(
                    _REMAINDER_TIMEOUT, self._expire_remainder
                )

    def _accept(self, event: Event) -> None:
        self._events[event.name] = event.value
        if event.name in ("clock_capability", "light_capability"):
            self._capability_changed.set()
        if (
            event.name == "sleep_name"
            and isinstance(event.value, list)
            and all(type(value) is int and 0 <= value <= 255 for value in event.value)
        ):
            # String.fromCharCodes of the source's List<int>, not UTF-8 decode.
            self.forward_controller_state_update(
                SLEEP_NAME, "".join(chr(value) for value in event.value if isinstance(value, int))
            )
        if event.name == "alarm_list" and isinstance(event.value, dict):
            if event.value not in self._alarms:
                self._alarms.append(event.value)
        if event.name == "alarm_escalation" and isinstance(event.value, dict):
            for index, record in enumerate(self._alarms):
                if record.get("id") == event.value.get("id"):
                    self._alarms[index] = event.value
                    break
        self.forward_controller_state_updates(
            EVENT(event.name), EVENTS(dict(self._events)), ALARMS(list(self._alarms))
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._subscribed:
            return
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to GM Control")
        self._transport = select_p1(client.services)
        notify = self._transport.notifications[0]
        self._buffer.clear()
        self._cancel_remainder()
        try:
            async with self.ble_lock:
                await client.start_notify(notify, self._receive)
            self._subscribed = True
            # HA's configured product is the concrete setup context. The source
            # context guard is not an authentication/model capability flag.
            await self.write_command(
                Material("deviceFunctionItemExitLimit", 0).packet(
                    side=self._side_value, single=self._single
                )
            )
            await self._setup_menu()
        except BaseException:
            await self.stop_notify()
            raise

    async def _setup_menu(self) -> None:
        if self.profile.alarm_choices:
            for packet in clock_frames(dt_util.now()):
                await self.write_command(packet)
        if self.profile.sleep_kind == "ble":
            await self.write_command(query_sleep_name())
        for name in ("deviceFunctionItemCheckClock", "deviceFunctionItemCheckLight"):
            await self._pause(_MENU_INTERVAL, self._coordinator.cancel_command)
            await self.write_command(
                Material(name, 1).packet(side=self._side_value, single=self._single)
            )

    async def stop_notify(self) -> None:
        transport, subscribed = self._transport, self._subscribed
        self.on_disconnect()
        client = self.client
        if subscribed and transport is not None and client is not None and client.is_connected:
            async with self.ble_lock:
                await client.stop_notify(transport.notifications[0])

    def on_disconnect(self) -> None:
        self._cancel_remainder()
        self._buffer.clear()
        self._transport = None
        self._subscribed = False
        self._last_write = None
        for name in ("clock_capability", "light_capability"):
            self._events.pop(name, None)
        self._capability_changed.set()

    def validate_gmmotor_request(self, request: Request) -> None:
        """Preflight product/input gates without trusting a cached session's ACKs."""
        op = request.operation
        if op.startswith(("sensor_", "desk_")):
            raise ValueError("This action belongs to the separate desk or sleep sensor. Target that device instead")
        if op == "massage_timer" and (
            not self.profile.massage_timer or request.value not in range(4)
        ):
            raise ValueError("Choose a massage timer this bed offers")
        if op in ("alarm", "alarm_at", "repeat_alarm") and request.mode not in dict(
            self.profile.alarm_choices
        ):
            raise ValueError("Choose an alarm action this bed offers")
        if op.startswith("repeat_") and not self.profile.repeat_alarm:
            raise ValueError("This bed model has no repeating alarms")
        if op in ("alarm", "alarm_at", "alarm_cancel") and self.profile.repeat_alarm:
            raise ValueError("This bed model sets alarms with the repeating alarm operation")
        if (
            op in ("alarm", "alarm_at", "alarm_cancel", "clock_sync")
            and not self.profile.alarm_choices
        ):
            raise ValueError("This bed model has no alarms")
        if op.startswith("light_") and not self.profile.has_light:
            raise ValueError("This bed model has no light settings")
        if op == "light_timeout" and request.value > 900:
            raise ValueError("Choose a light timeout from 0 to 900 seconds")
        if op == "light_color" and self.profile.eight_colors:
            from .profiles import EIGHT_COLORS

            if request.rgb not in EIGHT_COLORS:
                raise ValueError("Choose one of the eight light colors this bed offers")
        if op.startswith("snore_") and self.profile.key not in (
            "HNRN",
            "HQRN",
            "HSRN",
            "HURN",
            "M7RN",
            "MJRN",
        ):
            # isShowSleepSnoreSettingWidget (0x817ec4) selects this page by
            # product. Its status listener updates the switch after admission.
            raise ValueError("This bed model has no anti-snore settings")
        if (op == "snore_time" and request.value not in range(5, 31)) or (
            op == "snore_count" and request.value not in range(1, 31)
        ):
            raise ValueError("Choose an anti-snore value this bed offers")
        if op == "sleep_name" and self.profile.sleep_kind != "ble":
            raise ValueError("This bed model has no sleep sensor")

    async def async_execute_gmmotor_request(self, request: Request) -> None:
        self.validate_gmmotor_request(request)
        op = request.operation
        capability = (
            "light_capability"
            if op.startswith("light_")
            else "clock_capability"
            if op.startswith("repeat_") or op in ("alarm", "alarm_at", "alarm_cancel")
            else None
        )
        if capability is not None:
            # Startup sends the queries, but BLE replies can arrive after it
            # returns. Only the executing connection can admit this action.
            try:
                async with asyncio.timeout(_CAPABILITY_TIMEOUT):
                    while capability not in self._events and self._subscribed:
                        self._capability_changed.clear()
                        await self._capability_changed.wait()
            except TimeoutError:
                pass
            if capability not in self._events:
                raise ValueError(f"GM Control action requires a live {capability} reply")
        packets: tuple[bytes, ...]
        if op == "clock_sync":
            packets = clock_frames(dt_util.now())
        elif op in ("alarm", "alarm_at", "alarm_cancel"):
            now = dt_util.now()
            minutes = (
                countdown_minutes(now.replace(hour=request.hour, minute=request.minute), now)
                if op == "alarm_at"
                else request.value
            )
            packets = (
                countdown_frames(minutes, dict(self.profile.alarm_choices)[request.mode])
                if op != "alarm_cancel"
                else countdown_frames(0, 0)
            )
        elif op == "repeat_alarm":
            packets = (
                repeating_alarm(
                    (
                        request.slot,
                        request.repeat,
                        request.hour,
                        request.minute,
                        dict(self.profile.alarm_choices)[request.mode],
                        request.status,
                    )
                ),
            )
        elif op == "repeat_delete":
            packets = (delete_alarm(request.slot),)
        elif op == "repeat_query":
            self._alarms.clear()
            self.forward_controller_state_update(ALARMS, [])
            packets = (query_alarm(),)
        elif op == "light_color":
            packets = (light_color(request.rgb),)
        elif op == "light_timeout":
            packets = (light_timeout(request.value),)
        elif op == "light_off":
            packets = (
                Material("deviceFunctionItemBedLightClose", 117).packet(
                    side=self._side_value, single=self._single
                ),
            )
        elif op == "massage_timer":
            codes = (139 if self.profile.key == "D9RM" else 94, 95, 99, 97)
            packets = (
                Material("deviceFunctionItemMassageModeAllOff", codes[request.value]).packet(
                    side=self._side_value, single=self._single
                ),
            )
        elif op == "snore_enabled":
            packets = (snore_enabled(request.enabled),)
        elif op in ("snore_count", "snore_time"):
            packets = (snore_config("count" if op == "snore_count" else "time", request.value),)
        elif op == "snore_query":
            packets = (query_snore(), query_snore(configuration=True))
        elif op == "sleep_name":
            packets = (query_sleep_name(),)
        elif op == "refresh":
            packets = tuple(
                Material(name, 1).packet(side=self._side_value, single=self._single)
                for name in ("deviceFunctionItemCheckClock", "deviceFunctionItemCheckLight")
            )
        else:
            raise ValueError("Unknown GM Control operation")
        for packet in packets:
            await self.write_command(packet)

    @property
    def supports_clock_sync(self) -> bool:
        return bool(self.profile.alarm_choices)

    async def sync_clock(self) -> None:
        await self.async_execute_gmmotor_request(Request("clock_sync"))

    async def _unmapped_axis(self) -> None:
        raise NotImplementedError("Use this product's named GM Control actions")

    move_head_up = move_head_down = move_back_up = move_back_down = _unmapped_axis
    move_legs_up = move_legs_down = move_feet_up = move_feet_down = _unmapped_axis
    async def move_back_stop(self) -> None:
        """A class that extends Stop extends this one too."""
        await self.stop_all()

    move_head_stop = move_legs_stop = move_feet_stop = move_back_stop
    preset_flat = _unmapped_axis

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError("Use this product's named GM Control memory action")

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError("Use this product's named GM Control long-press action")


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the bed or desk controller for the stored GMmotor profile."""
    from .profiles import profile_choices

    profile = ctx.data.get(CONF_PRODUCT_TYPE, "")
    if profile not in profile_choices():
        profile = ""  # Source factory's unsupported-selector fallback.
    if profile in ("FWRM", "WFRM"):
        await ctx.preload("gmmotor.desk")
        from .desk import GmmotorDeskController

        return GmmotorDeskController(ctx.coordinator, profile=profile)
    return GmmotorController(
        ctx.coordinator, profile=profile, side=ctx.data.get(CONF_GMMOTOR_SIDE, "left")
    )
