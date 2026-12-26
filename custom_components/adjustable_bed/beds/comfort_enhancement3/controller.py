"""Comfort Enhancement 3 1.4.0 app-specific gestures and wake-up sessions over the shared Okin controller."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Final

from homeassistant.components.sensor import SensorDeviceClass

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE, CARD_PRESETS
from ...codec import okin_nframe as codec
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.comfort_enhancement3 import (
    GROUP_NAMES,
    MASSAGE_KEYS,
    PROFILES,
    REMOTES,
    resolve,
)
from ..base import BedController
from ..builder import BuildContext
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..lifecycle import ControllerSession
from ..okin_wake import (
    FIRMWARE,
    OkinWakeController,
    _Link,
    _pause,
    delay_ticks,
    encode_wake,
    massage_axes,
    validate_massage,
)
from ..okin_wake import (
    FIRMWARE_UUID as FIRMWARE_UUID,
)
from ..okin_wake import (
    MODEL_UUID as MODEL_UUID,
)
from ..okin_wake import (
    NOTIFY_UUID as NOTIFY_UUID,
)
from ..okin_wake import (
    SERVICE_CHANGED as SERVICE_CHANGED,
)
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

MASSAGE_END: Final = StateKey[datetime | None]("apex_local_massage_end")


# Shared wake actions and the remote's preset labels, default first.
_WAKE_PRESETS: Final = {
    "none": "None",
    "memory_1": "M1",
    "memory_2": "M2",
    "zero_g": "Zero Gravity",
    "tv": "TV",
    "anti_snore": "QS",
}
# Wake-up programs are identified by a two-digit number; the app has no fixed count.
WAKE_SLOTS: Final = 99


def wake_frames(
    index: int,
    slot: int,
    ticks: int,
    *,
    massage: bool = False,
    duration: int = 10,
    intensity: int = 1,
    kind: str = "head",
    light: bool = False,
    preset: str = "None",
) -> tuple[bytes, ...]:
    remote = REMOTES[index]
    if type(massage) is not bool or type(light) is not bool:
        raise ValueError("Massage and light must be boolean")
    if (
        preset not in remote.wake_presets
        or light
        and not remote.light
        or massage
        and not remote.wake_massage
    ):
        raise ValueError("Wake-up effect is unavailable for this remote")
    return encode_wake(slot, ticks, massage=massage, duration=duration,
                       intensity=intensity, kind=kind, light=light, preset=preset)


_POSITION_KEYS: Final = frozenset({"memory_1", "memory_2", "zero_g", "tv", "qs", "flat"})


class ComfortEnhancement3Controller(OkinWakeController, RunningPosition):
    """Reuse the shared family movement/preset API, with this app's own session."""

    session_changed_message = "Comfort Enhancement 3 BLE session changed"

    def __init__(self, coordinator: AdjustableBedCoordinator, index: int = 0) -> None:
        super().__init__(coordinator)
        self.index = index
        self.remote = REMOTES[index]
        self.profile = PROFILES[f"apex_{index}"]
        self.position_frames = frozenset(
            self._key(key) for key in _POSITION_KEYS.intersection(self.profile.keys)
        )
        self.motor_frames = frozenset(self._key(key) for key in self.held_control_options)
        self._timers: dict[str, asyncio.TimerHandle] = {}
        self._callbacks: set[asyncio.Task[None]] = set()
        self._wakes: dict[str, dict[str, Any]] = {}
        self._massage_end: str | None = None

    @property
    def supports_preset_flat(self) -> bool:
        return self.remote.flat

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.remote.zg

    @property
    def supports_preset_tv(self) -> bool:
        return self.remote.tv

    @property
    def supports_preset_anti_snore(self) -> bool:
        return False  # QS/Zzz keeps its app label as a controller button.

    @property
    def supports_lights(self) -> bool:
        return self.remote.light

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return self.remote.massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.remote.massage

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.remote.light

    @property
    def supports_massage_toggle_control(self) -> bool:
        return self.remote.massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.remote.massage

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self.remote.massage

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self.remote.massage

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = []
        # Back/legs are HA's standard routes to the app's Head/Foot. Extra
        # app groups stay labelled buttons, not invented physical axes.
        for key, up, down in (("back", "head_up", "head_down"), ("legs", "feet_up", "feet_down")):
            specs.append(
                MotorControlSpec(
                    key,
                    key,
                    lambda c, k=up: _apex(c).move(k),
                    lambda c, k=down: _apex(c).move(k),
                    lambda c: c.stop_all(),
                    scheduler_resource="*",
                    hold=ControllerMotorHoldSpec(up, down, press_hold_ms=None, stop_scope="side"),
                )
            )
        return tuple(specs)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        # Favorites ZG has no proven renewable wire stream. Presets are safe
        # one-shot recalls. Relative massage steps are never held controls.
        # Tilt is a motor key: section 3 up and section 4 down together.
        return tuple(
            k for k in self.profile.keys if k.endswith(("_up", "_down")) or k == "tilt"
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec | None] = []
        for key, _, _, _ in self.remote.groups:
            for direction in ("up", "down"):
                control = f"{key}_{direction}"
                name = f"{GROUP_NAMES[key]} {direction}"
                buttons.append(
                    catalog_button(
                        f"apex_{control}",
                        name,
                        lambda c, k=control: _apex(c).move(k),
                        kind=Kind.MOTOR,
                        scheduler_resource="*",
                        hold=ControllerHoldSpec(control),
                        invalidates_position=True,
                    )
                )
        if self.remote.qs or self.remote.tv:
            buttons.append(
                ControllerButtonSpec(
                    "apex_qs",
                    "Quiet sleep" if self.remote.qs else "Sleep",
                    lambda c: _apex(c)._preset("qs"),
                    scheduler_resource="*",
                    translation_key="apex_qs",
                    translation_placeholders={
                        "action": "Quiet sleep" if self.remote.qs else "Sleep"
                    },
                    invalidates_position=True,
                    card=CARD_PRESETS,
                )
            )
        if self.remote.tilt:
            buttons.append(
                ControllerButtonSpec(
                    "apex_tilt",
                    "Tilt",
                    lambda c: _apex(c).move("tilt"),
                    scheduler_resource="*",
                    # A tap follows the movement per tap, like a press of the button.
                    hold=ControllerHoldSpec("tilt", 200, tap_before_hold=True),
                    invalidates_position=True,
                    card=CARD_PRESETS,
                    translation_key="apex_tilt",
                )
            )
        if self.remote.massage:
            buttons.append(
                ControllerButtonSpec(
                    "apex_massage_both",
                    "Step Head + Feet massage",
                    lambda c: _apex(c).massage_both_step(),
                    translation_key="apex_massage_both",
                    scheduler_resource="*",
                    card=CARD_MASSAGE,
                )
            )
            for key, label in (
                ("massage_duration", "Cycle massage duration"),
                ("massage_wave", "Wave massage"),
            ):
                buttons.append(
                    ControllerButtonSpec(
                        f"apex_{key}",
                        label,
                        lambda c, k=key: _apex(c).massage_step(k),
                        scheduler_resource="*",
                        card=CARD_MASSAGE,
                        translation_key=f"apex_{key}",
                    )
                )
        return tuple(button for button in buttons if button is not None)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        firmware = ControllerStateSensorSpec(
            "apex_firmware",
            "apex_firmware",
            FIRMWARE,
            "mdi:chip",
            entity_registry_enabled_default=False,
        )
        massage = (
            (
                ControllerStateSensorSpec(
                    "apex_local_massage_end",
                    "apex_local_massage_end",
                    MASSAGE_END,
                    "mdi:timer",
                    card=CARD_MASSAGE,
                    entity_registry_enabled_default=True,
                    device_class=SensorDeviceClass.TIMESTAMP,
                ),
            )
            if self.remote.massage
            else ()
        )
        return (firmware, *massage)

    @property
    def persisted_app_state_key(self) -> str:
        return self.profile.key

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {"wakes": self._wakes, "massage_end": self._massage_end}

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        wakes = state.get("wakes", {})
        if not isinstance(wakes, dict):
            raise ValueError("Invalid saved wake-ups")
        validated: dict[str, dict[str, Any]] = {}
        for slot, wake in wakes.items():
            if not isinstance(slot, str) or not slot.isdecimal() or not isinstance(wake, dict):
                raise ValueError("Invalid saved wake-up")
            target = datetime.fromisoformat(wake["target"])
            if target.tzinfo is None:
                raise ValueError("Wake-up requires a timezone")
            wake_frames(
                self.index, int(slot), 0, **{k: v for k, v in wake.items() if k != "target"}
            )
            validated[slot] = dict(wake)
        end = state.get("massage_end")
        if end is not None:
            if not isinstance(end, str) or datetime.fromisoformat(end).tzinfo is None:
                raise ValueError("Invalid local massage end")
        self._wakes, self._massage_end = validated, end

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        link = self._live()
        from homeassistant.util import dt as dt_util

        for slot, wake in self._wakes.items():
            self._arm(f"wake:{slot}", datetime.fromisoformat(wake["target"]), link, wake)
        if self._massage_end and datetime.fromisoformat(self._massage_end) > dt_util.now():
            self._arm("massage", datetime.fromisoformat(self._massage_end), link)
        else:
            self._massage_end = None
        self._publish()

    def on_disconnect(self) -> None:
        super().on_disconnect()
        for timer in self._timers.values():
            timer.cancel()
        self._timers.clear()
        for task in self._callbacks:
            task.cancel()
        self._callbacks.clear()

    async def _write(
        self,
        link: _Link,
        data: bytes | Callable[[], bytes],
        cancel: asyncio.Event,
        *,
        admit: Callable[[], None] | None = None,
    ) -> bool:
        frame = b""

        def build() -> bytes:
            nonlocal frame
            frame = data if isinstance(data, bytes) else data()
            self._frame_submitted(frame)
            return frame

        written = await super()._write(link, build, cancel, admit=admit)
        if written:
            self._frame_written(frame)
        return written

    async def stop_all(self) -> None:
        if not self._position_may_run:
            await self._send_stop()
            return
        link = self._live()
        direction = self._key("head_up")
        await self._press_then_stop(
            lambda: self._write(link, direction, asyncio.Event()),
            lambda: self._release(link),
            repeat=True,
        )

    move_head_stop = move_legs_stop = move_feet_stop = stop_all

    async def program_memory(self, memory_num: int) -> None:
        with self._no_recall():
            await super().program_memory(memory_num)

    async def _preset(self, name: str) -> None:
        if name not in self.profile.keys or name not in _POSITION_KEYS:
            raise ValueError("Unsupported preset")
        link = self._live()
        if name == "flat":
            self._cancel_timer("massage")
            self._massage_end = None  # Source's stopMassageFlat has no massage-stop write.
            self._publish()
        try:
            await self.write_command(self._key(name))
        finally:
            await self._release(link)

    async def lights_toggle(self) -> None:
        if not self.remote.light:
            raise ValueError("This remote has no UBL")
        link = self._live()
        try:
            await self.write_command(self._key("light"))
        finally:
            await self._release(link)

    async def massage_step(self, key: str, *, initial: bool = False) -> None:
        if not self.remote.massage or key not in MASSAGE_KEYS or key == "massage_stop":
            raise ValueError("Unsupported relative massage action")
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._write(link, codec.STOP, cancel)
        bracket = key == "massage_duration" or initial and key != "massage_wave"
        if bracket and await _pause(0.1, cancel):
            return
        await self._write(link, codec.frame(MASSAGE_KEYS[key]), cancel)
        if bracket:
            await _pause(0.1, cancel)

    async def massage_head_toggle(self) -> None:
        await self.massage_step("massage_head")

    async def massage_foot_toggle(self) -> None:
        await self.massage_step("massage_foot")

    async def massage_both_step(self) -> None:
        if not self.remote.massage:
            raise ValueError("Main massage is unavailable")
        link, cancel = self._live(), self._coordinator.cancel_command
        await self._write(link, codec.frame(MASSAGE_KEYS["massage_head"]), cancel)
        if not await _pause(0.1, cancel):
            await self._write(link, codec.STOP, cancel)
            await self._write(link, codec.frame(MASSAGE_KEYS["massage_foot"]), cancel)

    async def massage_toggle(self) -> None:
        await self.massage_step("massage_wave")

    async def massage_off(self) -> None:
        if not self.remote.massage:
            raise ValueError("Main massage is unavailable")
        self._cancel_timer("massage")
        self._massage_end = None
        await self._massage_stop(self._live())
        self._publish()

    async def start_massage(self, duration: int, intensity: int, kind: str) -> None:
        validate_massage(duration, intensity, kind)
        if not self.remote.massage:
            raise ValueError("Main massage is unavailable")
        link = self._live()
        completed = False
        try:
            for _ in range(duration // 10):
                await self.massage_step("massage_duration")
            for key in massage_axes(kind):
                for _ in range(1 if kind == "wave" else intensity):
                    await self.massage_step(key, initial=True)
            if self._coordinator.cancel_command.is_set():
                return
            from homeassistant.util import dt as dt_util

            end = dt_util.now() + timedelta(minutes=duration)
            self._cancel_timer("massage")
            self._massage_end = end.isoformat()
            self._arm("massage", end, link)
            self._publish()
            completed = True
        finally:
            if not completed or self._coordinator.cancel_command.is_set():
                await self._massage_stop(link)

    @property
    def alarm_capability(self) -> AlarmCapability:
        remote = self.remote
        return AlarmCapability(
            wake_actions=tuple(
                action for action, preset in _WAKE_PRESETS.items() if preset in remote.wake_presets
            ),
            slots=WAKE_SLOTS,
            # Only to clear a wake-up an earlier version put there; see validate_alarm.
            first_slot=0,
            massage=remote.wake_massage,
            massage_intensities=3 if remote.wake_massage else 0,
            massage_durations=(10, 20, 30) if remote.wake_massage else (),
            massage_zones=("head", "feet", "both", "wave") if remote.wake_massage else (),
            light=remote.light,
            cancel_running=True,
            resource="*",
        )

    def _wake_target(self, alarm: AlarmRequest) -> datetime:
        # The next occurrence of the time: today, or tomorrow once it has passed.
        return alarm.occurrence()

    def _wake_effects(self, alarm: AlarmRequest) -> dict[str, Any]:
        return {
            "massage": alarm.massage,
            "duration": alarm.massage_duration or 10,
            "intensity": alarm.massage_intensity,
            "kind": alarm.massage_zone or "head",
            "light": alarm.light,
            "preset": _WAKE_PRESETS[alarm.wake_action],
        }

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            if alarm.slot == 0:
                # Every massage stop overwrites program 0, so a wake-up there would not go off.
                raise invalid(
                    "alarm_value_out_of_range",
                    device_name=self._coordinator.name, option="slot", min="1", max=str(WAKE_SLOTS),
                )
            self.validate_wakeup(alarm.slot, self._wake_target(alarm), **self._wake_effects(alarm))
        else:
            codec.schedule_step(alarm.slot, 0, 0, 0, 0)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            await self.set_wakeup(alarm.slot, self._wake_target(alarm), **self._wake_effects(alarm))
        else:
            await self.delete_wakeup(alarm.slot)

    def validate_wakeup(self, slot: int, target: datetime, **effects: Any) -> tuple[bytes, ...]:
        from homeassistant.util import dt as dt_util

        if target.tzinfo is None:
            raise ValueError("Enter the wake-up time with its time zone")
        ticks = delay_ticks(target, dt_util.now())
        if ticks < 0:
            raise ValueError("The selected wake-up time has passed")
        return wake_frames(self.index, slot, ticks, **effects)

    async def set_wakeup(self, slot: int, target: datetime, **effects: Any) -> None:
        frames = self.validate_wakeup(slot, target, **effects)
        link, cancel = self._live(), self._coordinator.cancel_command
        if cancel.is_set():
            return
        # Editing removes the old bed program before rebuilding it.
        if not await self._write(link, codec.schedule_step(slot, 0, 0, 0, 0), cancel):
            return
        self._cancel_timer(f"wake:{slot}")
        self._wakes.pop(str(slot), None)
        if cancel.is_set():
            self._publish()
            return
        completed = False
        try:
            for frame in frames:
                if cancel.is_set():
                    return
                await self._write(link, frame, cancel)
            if cancel.is_set():
                return
            self._wakes[str(slot)] = {"target": target.isoformat(), **effects}
            self._arm(f"wake:{slot}", target, link, self._wakes[str(slot)], due_now=True)
            completed = True
        finally:
            if not completed or cancel.is_set():
                await self._write(link, codec.schedule_step(slot, 0, 0, 0, 0), asyncio.Event())
            self._publish()

    async def delete_wakeup(self, slot: int) -> None:
        frame = codec.schedule_step(slot, 0, 0, 0, 0)
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            return
        if not await self._write(self._live(), frame, cancel):
            return
        self._cancel_timer(f"wake:{slot}")
        self._wakes.pop(str(slot), None)
        self._publish()

    def _cancel_timer(self, key: str) -> None:
        if timer := self._timers.pop(key, None):
            timer.cancel()

    def _arm(
        self,
        key: str,
        target: datetime,
        link: _Link,
        wake: Mapping[str, Any] | None = None,
        *,
        due_now: bool = False,
    ) -> None:
        from homeassistant.util import dt as dt_util

        remaining = target.timestamp() - dt_util.now().timestamp()
        if remaining < 0 and not due_now:
            return
        self._cancel_timer(key)
        handle: asyncio.TimerHandle

        async def due() -> None:
            def current() -> bool:
                return self._link is link and self._timers.get(key) is handle

            async def effect(controller: BedController) -> None:
                if not current() or controller is not self:
                    return
                # This is the retained bed effect of the app's due timer, not
                # its phone reminders/music. It cannot cross session or edit.
                await self._massage_stop(link)
                self._timers.pop(key, None)
                self._cancel_timer("massage")
                self._massage_end = None
                if wake is not None and wake.get("massage"):
                    end = target + timedelta(minutes=wake.get("duration", 10))
                    if end > dt_util.now():
                        self._massage_end = end.isoformat()
                        self._arm("massage", end, link)
                self._publish()

            if current():
                await self._coordinator.async_execute_controller_query(
                    effect, cancel_running=False, run_if=current
                )

        def fired() -> None:
            task = self._coordinator.hass.async_create_task(due())
            self._callbacks.add(task)
            task.add_done_callback(self._callbacks.discard)

        handle = asyncio.get_running_loop().call_later(max(0.0, remaining), fired)
        self._timers[key] = handle

    def _publish(self) -> None:
        end = self._massage_end
        self.forward_controller_state_updates(
            MASSAGE_END(datetime.fromisoformat(end) if end else None)
        )


def _apex(controller: BedController) -> ComfortEnhancement3Controller:
    if not isinstance(controller, ComfortEnhancement3Controller):
        raise TypeError("This action requires Comfort Enhancement 3")
    return controller


async def build_controller(ctx: BuildContext) -> BedController:
    from ...const import CONF_PROTOCOL_VARIANT
    from ...profiles.comfort_enhancement3 import REMOTE_CODE

    variant = ctx.data.get(CONF_PROTOCOL_VARIANT) if ctx.variant in (None, "auto") else ctx.variant
    index = resolve(variant, ctx.data.get(REMOTE_CODE, ""))
    return ComfortEnhancement3Controller(ctx.coordinator, index)
