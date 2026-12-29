"""CheersSleep model-selected bed controls and immutable physical sessions."""

from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from collections.abc import Callable
from contextlib import nullcontext
from contextvars import Context
from dataclasses import dataclass, field
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Final, Literal, cast

from homeassistant.const import EntityCategory

from ...app_session import app_session
from ...card import CARD_LIGHT_TOGGLE, CARD_MASSAGE, CARD_UTILITY, memory_card
from ...codec import cheerssleep as codec
from ...command_scheduler import Delivery, command_frames_not_counted, delivered, note_frame_skipped
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import StateKey, sided
from ...errors import invalid
from ...profiles import cheerssleep as app
from ...state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import ProfileExecution, require_controller
from ..builder import BuildContext
from ..catalog_buttons import MUSIC_KEYS, Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerLightSpec,
    ControllerMediaPlayerSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    PositionNumberSpec,
    SleepRate,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from ..lifecycle import ControllerSession
from ..syndata import Link, SynDataController
from . import state_keys as keys
from .catalog import uses_extended_gatt

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator


# Standalone split entries control the left side, like the app's initial selection.
# Native Left/Right side devices target each side.
STANDALONE_SIDE: Final = 1
_LOGGER = logging.getLogger(__name__)

# The bed speaker's controls, named for the person at the bed.
_MUSIC_LABELS: Final = {
    "play_pause": MUSIC_KEYS[0xD7],
    "music_toggle": "Music on/off",
    "bass_toggle": "Music bass on/off",
    "volume_increase": MUSIC_KEYS[0xD4],
    "volume_decrease": MUSIC_KEYS[0xD5],
    "bass_increase": "Music bass up",
    "bass_decrease": "Music bass down",
}
# I/HI levels and their state; sonic and bass are sliders named by their
# state, the volume is the speaker's.
_LEVELS: Final = {"sonic": keys.SONIC_LEVEL, "volume": keys.VOLUME, "bass": keys.BASS}
_SLIDERS: Final = ("sonic", "bass")


@dataclass(slots=True)
class LocalState:
    counters: codec.Counters = field(default_factory=codec.Counters)
    light: bool = False
    presets: dict[int, str | None] = field(default_factory=dict)
    massage: dict[int, list[int]] = field(default_factory=lambda: {1: [0, 0, 0], 2: [0, 0, 0]})


@dataclass(slots=True)
class LightFeedback:
    reported: bool | None = None
    pending: bool | Literal["unknown"] | None = None
    revision: int = 0

    def observe(self, on: bool) -> None:
        self.revision += 1
        self.reported = on
        if self.pending in ("unknown", on):
            self.pending = None


class _TapAlreadySatisfied(Exception):
    """The requested power was reported before the toggle could be sent."""


@dataclass(frozen=True, slots=True)
class Request:
    operation: str
    value: int = 0
    rgb: tuple[int, int, int] = (255, 255, 255)
    brightness: int = 255
    duration_ms: int = 1000
    axis: str = "all"
    up: bool = True
    position: int = 1
    sleeper: str | None = None


_RATE_FIELDS: Final[tuple[tuple[str, SleepRate], ...]] = (
    ("heart", "heart_rate"),
    ("breath", "breathing_rate"),
)


class CheersSleepController(ProfileExecution[app.CheersSleepProfile], SynDataController):
    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        model: app.Model = app.MODELS[45],
        *,
        extended_gatt: bool = False,
    ) -> None:
        super().__init__(coordinator)
        self.model = model
        self.profile = app.PROFILES[model.format]
        self.extended_gatt = extended_gatt
        self._link: Link | None = None
        self.local = app_session(
            coordinator.hass, coordinator.address, ("cheerssleep", str(model.key)), LocalState
        )
        self._counters = self.local.counters
        self._presets = self.local.presets
        self._massage = self.local.massage
        self._rgb: tuple[int, int, int] | None = None
        self._brightness: int | None = None
        self._lights: defaultdict[int, LightFeedback] = defaultdict(LightFeedback)
        self._secondary_light = LightFeedback()
        self._mac: str | None = None
        self._sonic_release: asyncio.Task[None] | None = None
        self._sonic_query: asyncio.Task[None] | None = None
        self._sonic_state: codec.SonicState | None = None
        self._audio_state: codec.AudioState | None = None
        self._as_playing = False
        self._as_playback_revision = 0
        self._last_track = float("-inf")
        self._color_edit_until = 0.0
        self._audio_edit_until: dict[str, float] = {}
        if self.supports_light_state_feedback:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))
            if model.split and not model.rgb:
                self.forward_controller_state_updates(
                    sided(UNDER_BED_LIGHTS_ON, "left")(None),
                    sided(UNDER_BED_LIGHTS_ON, "right")(None),
                )

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def commands_share_timer(self) -> bool:
        return self.model.format != "p1"

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.model.split

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def auto_stops_on_idle(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return self.model.memory

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.model.memory)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self.model.memory)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self.model.format == "p3" and self.supports_memory_programming

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        # These slots have a confirmed controller button in place of the stock save button.
        return (
            frozenset(range(1, self.model.memory + 1))
            if self.memory_programming_requires_confirmation
            else frozenset()
        )

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.model.presets

    @property
    def supports_preset_tv(self) -> bool:
        return self.model.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.model.presets

    @property
    def supports_preset_flat(self) -> bool:
        return self.model.key != 288

    @property
    def supports_massage(self) -> bool:
        return self.model.massage or self.model.sonic or self.model.as_layout

    @property
    def supports_lights(self) -> bool:
        return self.model.light and (self.model.format != "p3" or self.model.rgb)

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        return self.model.key == 289

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return self.exposes_light_toggle_with_feedback

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return self.model.key == 289

    @property
    def publishes_rgb_light_state(self) -> bool:
        return self.model.key == 289

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.model.light and self.model.format == "p1"

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights and self.model.format != "p1"

    @property
    def supports_light_color_control(self) -> bool:
        return self.model.rgb

    @property
    def supports_light_level_control(self) -> bool:
        return self.model.rgb

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def current_light_rgb_color(self) -> tuple[int, int, int] | None:
        return self._rgb

    @property
    def light_intensity(self) -> int | None:
        return self._brightness

    def _side(self) -> int:
        if not self.model.split:
            return 0
        return {"left": 1, "right": 2}.get(self.command_side or "", STANDALONE_SIDE)

    def _invalidate_preset(self, selected: int) -> None:
        if selected == 0:
            self._presets.clear()
        else:
            self._presets.pop(selected, None)

    async def _hold(
        self, frame: bytes, release: bytes, duration_ms: int, *, latched: bool = False
    ) -> None:
        link = self._live()
        duration_ms = self.leased_hold_ms(duration_ms)
        deadline = monotonic() + duration_ms / 1000
        cancel = self._coordinator.cancel_command
        timer = asyncio.timeout(duration_ms / 1000)
        try:
            try:
                async with timer:
                    if self.model.format == "p3":
                        await self._press(
                            link,
                            lambda: frame,
                            duration_ms,
                            self.profile.refresh_ms,
                            pace_from_submission=True,
                        )
                        return
                    while not cancel.is_set() and monotonic() < deadline:
                        await self._send(frame, link)
                        remaining = deadline - monotonic()
                        if remaining <= 0:
                            break
                        interval = self.profile.refresh_ms / 1000
                        if latched or remaining <= interval:
                            await _pause(remaining, cancel)
                            break
                        if not await _pause(interval, cancel):
                            break
            except TimeoutError:
                if not timer.expired():
                    raise
        finally:
            await self._release(link, release, self.profile.release_ms if latched else 0)

    async def _tap(
        self,
        command: bytes | Callable[[], bytes | None],
        release: bytes | None = None,
        *,
        on_first_delivery: Callable[[], None] | None = None,
    ) -> bool:
        link = self._live()
        cancel = self._coordinator.cancel_command
        submitted: bytes | None = None
        finished = False
        last_submission = 0.0

        def stamp(frame: bytes) -> bytes:
            # The writer calls this after acquiring the GATT lock. A delayed
            # press moves the next tick, it never causes a catch-up burst.
            nonlocal last_submission
            last_submission = monotonic()
            return frame

        def select_frame() -> bytes:
            nonlocal submitted
            submitted = command if isinstance(command, bytes) else command()
            if submitted is None:
                raise _TapAlreadySatisfied
            return stamp(submitted)

        def complete(delivery: Delivery) -> None:
            if (
                delivery is Delivery.SENT
                and submitted is not None
                and self._current(link)
                and on_first_delivery is not None
            ):
                on_first_delivery()

        try:
            if cancel.is_set():
                note_frame_skipped()
                return False
            with delivered(complete) if on_first_delivery is not None else nullcontext():
                await self._send(select_frame, link)
            pressed = submitted
            if pressed is None:
                return False
            if release is not None:
                interval = self.profile.refresh_ms / 1000
                paced = self.model.format == "p3"
                for frame in (pressed, pressed, release, release, release):
                    delay = last_submission + interval - monotonic() if paced else interval
                    if delay > 0:
                        await _pause(delay, cancel)
                    if cancel.is_set():
                        note_frame_skipped()
                        return False
                    await self._send(partial(stamp, frame) if paced else frame, link)
            finished = True
            return True
        except _TapAlreadySatisfied:
            return False
        finally:
            if release is not None and not finished and (submitted is not None or cancel.is_set()):
                await self._release(link, release)

    def _motion(
        self,
        axis: str,
        up: bool,
        *,
        auxiliary: bool = False,
        split: bool = False,
        selected_side: int | None = None,
    ) -> tuple[bytes, bytes]:
        if not auxiliary and (
            axis not in (*self.model.axes, "all") or axis == "all" and not self.model.combined
        ):
            raise NotImplementedError("This model does not expose that actuator")
        selected = self._side() if selected_side is None else selected_side
        if self.model.format == "p1" or auxiliary:
            mapping = (
                app.P1_SPLIT[selected or 1]
                if split or self.model.split and not auxiliary
                else app.P1_AXES
            )
            values = mapping[axis]
            return self._counters.control(
                values[0 if up else 1], held=True
            ), self._counters.control(values[2], held=True)
        if self.model.format == "p3":
            axes = (
                app.P3_LEFT_AXES
                if self.model.split and selected == 1
                else app.P3_AXES[self.model.key]
            )
            return self._p3_key(axes[axis][0 if up else 1], selected), self.profile.normal(0)
        if axis == "all":
            values = (21, 42) if "lumbar" in self.model.axes else (5, 10)
        elif axis == "head":
            values = (1024, 2048) if self.model.key == 174 else (64, 128)
        else:
            values = app.P2_AXES[axis]
        return codec.normal(values[0 if up else 1], selected), codec.normal(0)

    def _p3_key(self, word: int, selected: int = 0) -> bytes:
        return self.profile.normal(word | (app.LEFT_KEY_BIT if selected == 1 else 0))

    async def move_axis(self, axis: str, up: bool, duration_ms: int | None = None) -> None:
        if duration_ms is None:
            duration_ms = min(
                self.execution.hold_ceiling_ms or 30000,
                max(1, self._coordinator.motor_pulse_count) * self.profile.refresh_ms,
            )
        command, release = self._motion(axis, up)
        self._invalidate_preset(0 if self.model.format == "p1" and axis == "legs" else self._side())
        await self._hold(command, release, duration_ms, latched=self.model.format == "p1")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        if (
            motor not in self.model.axes
            or direction not in ("up", "down")
            or not 1 <= duration_ms <= 30000
        ):
            raise ValueError("Choose a motor this bed offers and a duration of up to 30 seconds")

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                app.AXIS_LABELS[axis],
                lambda ctrl, axis=axis: require_controller(ctrl, CheersSleepController).move_axis(
                    axis, True
                ),
                lambda ctrl, axis=axis: require_controller(ctrl, CheersSleepController).move_axis(
                    axis, False
                ),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(f"{axis}_up", f"{axis}_down", press_hold_ms=None),
                shared_across_sides=self.model.format == "p1"
                and self.model.split
                and axis == "legs",
            )
            for axis in self.model.axes
        )

    async def move_head_up(self) -> None:
        await self.move_axis("head" if "head" in self.model.axes else "back", True)

    async def move_head_down(self) -> None:
        await self.move_axis("head" if "head" in self.model.axes else "back", False)

    async def move_back_up(self) -> None:
        await self.move_axis("back", True)

    async def move_back_down(self) -> None:
        await self.move_axis("back", False)

    async def move_legs_up(self) -> None:
        await self.move_axis("legs", True)

    async def move_legs_down(self) -> None:
        await self.move_axis("legs", False)

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        link = self._live()
        selected = 0 if self.model.format == "p1" else self._side()
        if self.model.format == "p1":
            frame = self._counters.control(1)
        elif self.model.format == "p3":
            frame = self.profile.normal(0)
        else:
            frame = codec.normal(0x40000000, selected)
        self._invalidate_preset(selected)
        await self._release(link, frame)

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    async def preset_flat(self) -> None:
        if not self.supports_preset_flat:
            raise NotImplementedError("This model does not expose a flat preset")
        if self.model.format == "p3":
            await self._tap(self._p3_key(0x08000000, self._side()))
            return
        self._invalidate_preset(0 if self.model.format == "p1" else self._side())
        await self._tap(
            self._counters.control(0x111)
            if self.model.format == "p1"
            else codec.normal(0x08000000, self._side()),
            None if self.model.format == "p1" else codec.normal(0, self._side()),
        )

    async def preset_memory(self, memory_num: int) -> None:
        if not self.model.memory:
            raise NotImplementedError("This model has no memory controls")
        self.validate_memory_recall(memory_num)
        selected = self._side()
        if self.model.format == "p3":
            await self._tap(codec.setting(8, memory_num, int(selected == 1)))
            return
        self._invalidate_preset(selected)
        command = (
            (0x6530 if selected == 1 else 0x6538) + memory_num - 1
            if self.model.split
            else (0x311 if memory_num == 1 else 0x313)
        )
        await self._tap(
            self._counters.control(command)
            if self.model.format == "p1"
            else codec.normal(0x10000 if memory_num == 1 else 0x40000, selected),
            None if self.model.format == "p1" else codec.normal(0, selected),
        )

    async def program_memory(self, memory_num: int) -> None:
        if self.memory_programming_requires_confirmation:
            raise invalid("button_confirmation_required")
        await self.program_memory_confirmed(memory_num)

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.model.memory:
            raise NotImplementedError("This model has no memory controls")
        self.validate_memory_recall(memory_num)
        selected = self._side()
        if self.model.format == "p3":
            await self._tap(codec.setting(6, memory_num, int(selected == 1)))
            return
        command = (
            (0x6540 if selected == 1 else 0x6548) + memory_num - 1
            if self.model.split
            else (0x310 if memory_num == 1 else 0x312)
        )
        await self._tap(
            self._counters.control(command)
            if self.model.format == "p1"
            else codec.setting(6, memory_num + 4, selected=selected),
            None if self.model.format == "p1" else codec.setting(0xAA, selected=selected),
        )

    async def _preset(self, name: str) -> None:
        if not self.model.presets:
            raise NotImplementedError("This model has no ZZ/TV/ZG controls")
        legacy, modern = app.PRESETS[name]
        if self.model.format == "p3":
            await self._tap(self.profile.normal(modern))
            return
        selected = self._side()
        if self._presets.get(selected) == name:
            self._invalidate_preset(selected)
            await self._tap(
                self._counters.control(1)
                if self.model.format == "p1"
                else codec.normal(0x40000000, selected)
            )
            return
        if self.model.split:
            legacy = (0x6511 if selected == 1 else 0x6521) + (legacy - 0x301)
        await self._tap(
            self._counters.control(legacy)
            if self.model.format == "p1"
            else codec.normal(modern, selected),
            None if self.model.format == "p1" else codec.normal(0, selected),
        )
        self._presets[selected] = name

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def lights_toggle(self) -> None:
        if not self.model.light:
            raise NotImplementedError("This model has no light controls")
        if self.model.format == "p1":
            await self._light(not self.local.light)
        elif self.model.format == "p3" and not self.model.rgb:
            await self._tap(codec.setting(4, 1))
        else:
            await self._toggle_light(0 if self.model.rgb else self._side())

    async def _toggle_light(self, selected: int, requested: bool | None = None) -> None:
        if self.model.key in (288, 289):
            command, release = codec.setting(4, 1), None
        elif self.model.key == 293:
            command, release = self.profile.normal(0x20000), codec.setting(0xAA)
        elif self.model.rgb:
            command, release = codec.normal(0x20000), codec.setting(0xAA)
        else:
            command, release = codec.normal(0x20000, selected), codec.normal(0, selected)
        await self._tap_light(
            self._lights[selected],
            command,
            release,
            requested,
            codec.query(self.model.shared or self.model.rgb, selected),
        )

    async def _tap_light(
        self,
        light: LightFeedback,
        command: bytes,
        release: bytes | None,
        requested: bool | None,
        query: bytes,
    ) -> None:
        link = self._live()
        if requested is not None:
            if light.pending is not None:
                raise invalid("light_state_unknown")
            if not await self.await_report(
                lambda: light.reported is not None, lambda: self._send(query, link)
            ):
                if self._coordinator.cancel_command.is_set():
                    return
                raise invalid("light_state_unknown")
            self._live(link)

        submitted_revision = 0
        expected: bool | Literal["unknown"] = "unknown"

        def prepare() -> bytes | None:
            nonlocal expected, submitted_revision
            current = light.reported
            if requested is not None:
                if current is None or light.pending is not None:
                    raise invalid("light_state_unknown")
                if current == requested:
                    return None
            expected = "unknown" if current is None or light.pending is not None else not current
            submitted_revision = light.revision
            return command

        def acknowledge() -> None:
            # A delayed report of the old power cannot acknowledge the new toggle.
            confirmed = light.revision != submitted_revision and expected in (
                "unknown",
                light.reported,
            )
            light.pending = None if confirmed else expected

        if (
            await self._tap(prepare, release, on_first_delivery=acknowledge)
            and self.model.format == "p3"
        ):
            with command_frames_not_counted():
                await self._send(query, link)

    def _observe_light(self, selected: int, enabled: bool) -> None:
        self._lights[selected].observe(enabled)
        updates = (
            [sided(UNDER_BED_LIGHTS_ON, {1: "left", 2: "right"}[selected])(enabled)]
            if selected
            else []
        )
        if not selected or selected == STANDALONE_SIDE:
            updates.append(UNDER_BED_LIGHTS_ON(enabled))
        self.forward_controller_state_updates(*updates)

    async def _light(self, enabled: bool) -> None:
        if not self.supports_lights:
            raise NotImplementedError("This model has no light controls")
        if self.model.format != "p1":
            selected = 0 if self.model.rgb else self._side()
            await self._toggle_light(selected, enabled)
            return
        await self._tap(self._counters.control(0x501 if enabled else 0x500))
        self.local.light = enabled
        self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(enabled))

    async def lights_on(self) -> None:
        await self._light(True)

    async def lights_off(self) -> None:
        await self._light(False)

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if not self.model.rgb:
            raise NotImplementedError("This model has no RGB controls")
        if any(not 0 <= v <= 255 for v in rgb_color):
            raise ValueError(
                "This bed model has no color light, or a color value is outside 0 to 255"
            )
        await self._set_color_value(codec.setting(5, *rgb_color), rgb=rgb_color)

    async def set_light_level(self, level: int) -> None:
        if not self.model.rgb:
            raise NotImplementedError("This model has no brightness control")
        if not 0 <= level <= 100:
            raise ValueError("Choose a brightness from 0 to 100")
        await self._set_color_value(codec.setting(10, level), level=level)

    @property
    def controller_light_specs(self) -> tuple[ControllerLightSpec, ...]:
        key = (
            keys.FOOT_LIGHT
            if self.model.key == 289
            else keys.POSITION_LIGHT
            if self.model.as_layout
            else None
        )
        if key is None:
            return ()
        return (
            ControllerLightSpec(
                str(key),
                key,
                lambda ctrl, on: require_controller(
                    ctrl, CheersSleepController
                ).set_secondary_light(on),
                lambda ctrl: require_controller(
                    ctrl, CheersSleepController
                ).toggle_secondary_light(),
            ),
        )

    async def set_secondary_light(self, on: bool) -> None:
        await self.toggle_secondary_light(on)

    async def toggle_secondary_light(self, requested: bool | None = None) -> None:
        if self.model.key != 289 and not self.model.as_layout:
            raise NotImplementedError("This model has no separate light")
        if self.model.key == 289:
            command, release = codec.setting(4, 2), None
        else:
            command, release = codec.normal(0x20000), codec.normal(0)
        await self._tap_light(
            self._secondary_light, command, release, requested, codec.query(self.model.as_layout)
        )

    def _observe_secondary_light(self, key: StateKey[bool | None], on: bool) -> None:
        self._secondary_light.observe(on)
        self.forward_controller_state_updates(key(on))

    async def _set_color_value(
        self, frame: bytes, *, rgb: tuple[int, int, int] | None = None, level: int | None = None
    ) -> None:
        if self.model.format == "p2":
            await self._tap(frame, codec.setting(0xAA))
            return
        link = self._live()
        light = self._lights[0]
        if not await self.await_report(
            lambda: light.reported is True and light.pending is None,
            lambda: self._send(codec.query(True), link),
        ):
            if self._coordinator.cancel_command.is_set():
                note_frame_skipped()
                return
            raise invalid("cheerssleep_color_light_required")
        self._color_edit_until = monotonic() + app.COLOR_EDIT_MS / 1000
        update = UNDER_BED_LIGHTS_RGB(rgb) if rgb is not None else LIGHT_LEVEL(level)

        def commit() -> None:
            if rgb is not None:
                self._rgb = rgb
            else:
                self._brightness = level

        with self._sent(update, commit=commit):
            await self._tap(frame, codec.setting(0xAA) if self.model.key == 293 else None)

    async def massage_action(self, action: str, value: int = 0) -> None:
        if not self.model.massage:
            raise ValueError("This model has no conventional vibration controls")
        selected = self._side()
        if self.model.format == "p3":
            await self._tap(self._p3_key(app.P2_MASSAGE[action], selected))
            return
        state = self._massage[selected or 1]
        if self.model.format == "p2":
            word = app.P2_MASSAGE[action]
            await self._tap(codec.normal(word, selected), codec.normal(0, selected))
            return
        if action == "mode":
            mode = (state[2] + 1) % 3
            command = app.P1_WAVE_MODE[selected][mode]
            next_state = (
                [1, 1, 1] if mode == 1 else [state[0], state[1], 2] if mode == 2 else [0, 0, 0]
            )
        else:
            index = 0 if action == "head" else 1
            level = (state[index] % 3 + 1) if state[2] else (state[index] + 1) % 4
            if value in range(1, 5):
                level = value - 1  # Explicit service levels0..3, encoded as1..4.
            command = (
                app.P1_WAVE[selected][action][level - 1]
                if state[2] and level
                else app.P1_STEADY[selected][action][level]
            )
            next_state = list(state)
            next_state[index] = level
        await self._tap(self._counters.control(command))
        self._massage[selected or 1] = next_state
        self._publish_massage(selected, next_state)

    def _publish_massage(self, selected: int, state: list[int] | tuple[int, int, int]) -> None:
        side = {1: "left", 2: "right"}.get(selected)
        updates = [
            sided(key, side)(value)
            for key, value in zip((keys.HEAD, keys.FOOT, keys.MODE), state, strict=True)
        ]
        if not selected or selected == STANDALONE_SIDE:
            updates.extend(
                key(value)
                for key, value in zip((keys.HEAD, keys.FOOT, keys.MODE), state, strict=True)
            )
        self.forward_controller_state_updates(*updates)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            tuple(
                f"{axis}_{direction}"
                for axis in (
                    *self.model.axes,
                    *(("all",) if self.model.combined and "all" not in self.model.axes else ()),
                )
                for direction in ("up", "down")
            )
            + (("sonic_switch",) if self.model.sonic else ())
            + (
                tuple(
                    f"{name}_{step}" for name in app.AS_STEPS for step in ("increase", "decrease")
                )
                if self.model.as_layout
                else ()
            )
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 1 <= duration_ms <= 30000:
            raise ValueError("Choose a control this bed offers and a duration of up to 30 seconds")
        if self.model.format == "p1" and duration_ms > 10000:
            raise ValueError(
                "This bed holds a control for at most 10 seconds. Choose a shorter duration"
            )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        name, direction = control.rsplit("_", 1)
        if control == "sonic_switch":
            link = self._live()
            if self.model.key == 293:
                cancel = self._coordinator.cancel_command
                try:
                    if duration_ms < app.SONIC_MODE_HOLD_MS:
                        await _pause(duration_ms / 1000, cancel)
                    elif await _pause(app.SONIC_MODE_HOLD_MS / 1000, cancel):
                        await self._sonic_key(control, query=False)
                        if duration_ms > app.SONIC_MODE_HOLD_MS:
                            await _pause((duration_ms - app.SONIC_MODE_HOLD_MS) / 1000, cancel)
                finally:
                    self._queue_sonic_query(link)
                return
            try:
                await self._hold(
                    codec.normal(app.SONIC[control], self._side()), codec.normal(0), duration_ms
                )
            finally:
                if self.model.key != 172:  # OBS-098-02: split handler omits follow-up.
                    await self._release(link, codec.query(True), 200)
        elif name in app.AS_STEPS:
            await self._hold(
                codec.setting(11, app.AS_STEPS[name], int(direction == "increase")),
                codec.normal(0),
                duration_ms,
            )
        else:
            await self.move_axis(name, direction == "up", duration_ms)

    async def sonic_action(self, action: str) -> None:
        if self.model.sonic and action in app.SONIC and action != "sonic_switch":
            if self.model.key == 293:
                state = self._sonic_state
                if state and (
                    (action in ("sonic_back", "sonic_foot") and state.mode in (1, 2))
                    or (action in ("sonic_mode_1", "sonic_mode_2") and state.bluetooth)
                ):
                    note_frame_skipped()
                    return
                await self._sonic_key(action)
                return
            await self._tap(
                codec.normal(app.SONIC[action], self._side()), codec.normal(0, self._side())
            )
        elif self.model.as_layout and action == "sonic_toggle":
            await self._tap(codec.setting(11, 2, 3), codec.setting(0xAA))
        else:
            raise ValueError("This sonic control is unavailable on the chosen model")

    def _delayed_frame(self, link: Link, frame: bytes, delay_ms: int) -> asyncio.Task[None]:
        async def send() -> None:
            await asyncio.sleep(delay_ms / 1000)
            if self._current(link):
                try:
                    await self._send(frame, link, cleanup=True)
                except Exception:
                    _LOGGER.debug("CheersSleep delayed write failed", exc_info=True)

        # This callback can outlive the request that queued it. It never inherits
        # that request's delivery accounting or resets another command's STOP.
        return asyncio.create_task(send(), context=Context())

    def _queue_sonic_query(self, link: Link) -> None:
        if self._sonic_query is not None:
            self._sonic_query.cancel()
        self._sonic_query = self._delayed_frame(link, codec.query(True), app.SONIC_QUERY_MS)

    async def _sonic_key(self, action: str, *, query: bool = True) -> None:
        link = self._live()

        def press() -> bytes:
            if self._sonic_release is not None:
                self._sonic_release.cancel()
            self._sonic_release = self._delayed_frame(
                link, self.profile.normal(0), app.SONIC_RELEASE_MS
            )
            if query:
                self._queue_sonic_query(link)
            return self.profile.normal(app.SONIC[action])

        await self._send(press, link)

    async def _require_music_mode(self, link: Link) -> None:
        if not await self.await_report(
            lambda: self._audio_state is not None, lambda: self._send(codec.query(True), link)
        ):
            raise invalid("cheerssleep_music_mode_required")
        self._check_music_mode()

    def _check_music_mode(self) -> None:
        if self._audio_state is None or not self._audio_state.music:
            raise invalid("cheerssleep_music_mode_required")

    async def music_action(self, action: str) -> None:
        """Tap a bed speaker key with side 0, as both music pages do."""
        if self.model.key == 293 and action in app.I_MUSIC:
            link = self._live()
            await self._require_music_mode(link)
            if monotonic() - self._last_track < app.TRACK_INTERVAL_MS / 1000:
                note_frame_skipped()
                return
            started: float | None = None

            def press() -> bytes:
                nonlocal started
                self._check_music_mode()
                started = self._last_track = monotonic()
                return self.profile.normal(app.I_MUSIC[action])

            try:
                await self._send(press, link)
            finally:
                if started is not None:
                    remaining_ms = max(0, round(app.SONIC_RELEASE_MS - (monotonic() - started) * 1000))
                    await self._release(link, self.profile.normal(0), remaining_ms)
            return
        if self.model.as_layout and action in app.AS_MUSIC:
            command = codec.setting(11, *app.AS_MUSIC[action])
        elif self.model.sonic and action in app.I_MUSIC:
            command = codec.normal(app.I_MUSIC[action])
        else:
            raise ValueError("This bed model's speaker has no such control")
        await self._tap(command, codec.setting(0xAA))

    async def set_playing(self, playing: bool) -> None:
        """Play or pause on an AS music page, which has a key for each."""
        if not self.model.as_layout:
            raise ValueError("This bed model's speaker has no such control")
        await self._tap_as_playback(playing)

    async def _tap_as_playback(self, requested: bool | None) -> None:
        link = self._live()
        submitted_revision = 0
        playing = False

        def prepare() -> bytes:
            nonlocal playing, submitted_revision
            playing = not self._as_playing if requested is None else requested
            submitted_revision = self._as_playback_revision
            return codec.setting(11, *(app.AS_PLAY if playing else app.AS_PAUSE))

        def acknowledge() -> None:
            if self._as_playback_revision == submitted_revision:
                self._as_playing = playing

        if await self._tap(prepare, codec.setting(0xAA), on_first_delivery=acknowledge):
            # The speaker shows only the playback state the bed reports.
            await self._send(codec.query(True), link)

    async def toggle_as_playback(self) -> None:
        """The AS music page has one key driven by byte 9 of D0."""
        if not self.model.as_layout:
            raise NotImplementedError("This model has no playback toggle")
        await self._tap_as_playback(None)

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        """The bed speaker: AS models report playback, I/HI models the volume."""

        def music(action: str) -> MotorCommandCallable:
            return lambda ctrl: require_controller(ctrl, CheersSleepController).music_action(action)

        if self.model.as_layout:
            return (
                ControllerMediaPlayerSpec(
                    "cheerssleep_speaker",
                    playing_key=keys.PLAYING,
                    play_fn=lambda ctrl: require_controller(
                        ctrl, CheersSleepController
                    ).set_playing(True),
                    pause_fn=lambda ctrl: require_controller(
                        ctrl, CheersSleepController
                    ).set_playing(False),
                    play_pause_fn=lambda ctrl: require_controller(
                        ctrl, CheersSleepController
                    ).toggle_as_playback(),
                    # The music page's keys it replaces are off by default.
                    entity_registry_enabled_default=False,
                    next_fn=music("next_track"),
                    previous_fn=music("previous_track"),
                ),
            )
        if self.model.sonic:
            return (
                ControllerMediaPlayerSpec(
                    "cheerssleep_speaker",
                    volume_key=keys.VOLUME,
                    volume_max=100,
                    set_volume_fn=lambda ctrl, level: require_controller(
                        ctrl, CheersSleepController
                    ).set_level("volume", level),
                    next_fn=music("next_track"),
                    previous_fn=music("previous_track"),
                ),
            )
        return ()

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        result: list[ControllerButtonSpec] = []
        if self.model.format == "p3":
            result.extend(self._new_model_buttons())
        if self.model.format == "p3" or (self.model.light and self.model.format == "p2"):
            result.append(
                ControllerButtonSpec(
                    "cheerssleep_refresh",
                    "Refresh bed state",
                    lambda ctrl: require_controller(ctrl, CheersSleepController).refresh_state(),
                    translation_key="cheerssleep_refresh",
                    # Connect queries one side, so a split bed's other side
                    # only gets light feedback from this button.
                    diagnostic=self.model.format == "p3"
                    or not (self.model.split and not self.model.rgb),
                    card=CARD_UTILITY,
                )
            )
        if self.model.combined and "all" not in self.model.axes:
            for direction in ("up", "down"):
                # Every section together: the shared all-motors row.
                spec = catalog_button(
                    f"cheerssleep_all_{direction}",
                    f"All motors {direction}",
                    lambda ctrl, direction=direction: require_controller(
                        ctrl, CheersSleepController
                    ).move_axis("all", direction == "up"),
                    kind=Kind.MOTOR,
                    hold=ControllerHoldSpec(f"all_{direction}"),
                )
                assert spec is not None
                result.append(spec)
        if self.model.massage:
            for action in ("head", "foot", "mode"):
                result.append(
                    ControllerButtonSpec(
                        f"cheerssleep_massage_{action}",
                        f"Massage {action}",
                        lambda ctrl, action=action: require_controller(
                            ctrl, CheersSleepController
                        ).massage_action(action),
                        translation_key=f"cheerssleep_massage_{action}",
                        card=CARD_MASSAGE,
                    )
                )
        for action in (
            tuple(app.SONIC)
            if self.model.sonic
            else ("sonic_toggle", "sonic_increase", "sonic_decrease")
            if self.model.as_layout
            else ()
        ):
            held = action in ("sonic_switch", "sonic_increase", "sonic_decrease")
            result.append(
                ControllerButtonSpec(
                    f"cheerssleep_{action}",
                    action.replace("_", " "),
                    lambda ctrl, action=action, held=held: (
                        require_controller(ctrl, CheersSleepController).hold_control(
                            action, app.SONIC_MODE_HOLD_MS if self.model.key == 293 else 1000
                        )
                        if held
                        else require_controller(ctrl, CheersSleepController).sonic_action(action)
                    ),
                    translation_key=f"cheerssleep_{action}",
                    hold=ControllerHoldSpec(action) if held and self.model.key != 293 else None,
                    cancel_movement=self.model.key != 293 or held,
                    card=CARD_MASSAGE,
                )
            )
        if self.model.as_layout:
            # Playback and tracks are the speaker's.
            music: tuple[str, ...] = (
                "music_toggle",
                "bass_toggle",
                *(
                    f"{name}_{step}"
                    for name in ("volume", "bass")
                    for step in ("increase", "decrease")
                ),
            )
        else:
            # The I/HI play/pause key only toggles, and the bed never reports playback.
            music = ("play_pause",) if self.model.sonic else ()
        for action in music:
            held = action in self.held_control_options
            spec = catalog_button(
                f"cheerssleep_{action}",
                _MUSIC_LABELS[action],
                lambda ctrl, action=action, held=held: (
                    require_controller(ctrl, CheersSleepController).hold_control(action, 1000)
                    if held
                    else require_controller(ctrl, CheersSleepController).music_action(action)
                ),
                kind=Kind.EXTRA,
                hold=ControllerHoldSpec(action) if held else None,
            )
            assert spec is not None
            result.append(spec)
        return tuple(result)

    def _new_model_buttons(self) -> list[ControllerButtonSpec]:
        result = [
            ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda ctrl, slot=slot: ctrl.program_memory(slot),
                translation_key=f"program_memory_{slot}",
                icon="mdi:content-save",
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmed_press_fn=lambda ctrl, slot=slot: ctrl.program_memory_confirmed(slot),
                card=memory_card(slot, save=True),
            )
            for slot in range(1, self.model.memory + 1)
        ]
        lamps: tuple[tuple[int, str, str], ...] = ()
        if self.model.key in (291, 292, 294, 295, 296):
            lamps = ((1, "toggle_light", "Toggle light"),)
        elif self.model.key == 293:
            lamps = (
                (1, "cheerssleep_ambient_light_toggle", "Toggle ambient light"),
                (2, "cheerssleep_strip_light_toggle", "Toggle light strip"),
            )
        for selector, key, name in lamps:
            result.append(
                ControllerButtonSpec(
                    key,
                    name,
                    lambda ctrl, selector=selector: require_controller(
                        ctrl, CheersSleepController
                    ).toggle_position_light(selector),
                    translation_key=key,
                    icon="mdi:lightbulb",
                    card=CARD_LIGHT_TOGGLE,
                )
            )
        return result

    async def toggle_position_light(self, selector: int) -> None:
        options = (1, 2) if self.model.key == 293 else (2,) if self.model.key == 289 else (1,)
        if self.model.format != "p3" or not self.model.light or selector not in options:
            raise NotImplementedError("This model does not expose that light")
        await self._tap(codec.setting(4, selector))
        if self.model.key == 288:
            with command_frames_not_counted():
                await self.refresh_state()

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self.model.sonic:
            return ()
        return tuple(
            ControllerNumberSpec(
                str(_LEVELS[name]),
                str(_LEVELS[name]),
                _LEVELS[name],
                0,
                100,
                1,
                lambda ctrl, value, name=name: require_controller(
                    ctrl, CheersSleepController
                ).set_level(name, int(value)),
                card=CARD_MASSAGE if name == "sonic" else CARD_UTILITY,
            )
            for name in _SLIDERS
        )

    async def set_level(self, name: str, value: int) -> None:
        """Set an I/HI level: sonic massage, speaker volume or bass, 0 to 100."""
        if not self.model.sonic or name not in app.I_LEVELS or not 0 <= value <= 100:
            raise ValueError(
                "Only the I and HI models have this slider. Choose a level from 0 to 100"
            )
        link = self._live()
        if self.model.key == 293:
            await self._require_music_mode(link)

        def prepare() -> bytes:
            if self.model.key == 293:
                self._check_music_mode()
            return codec.setting(11, app.I_LEVELS[name], value)

        def protect_slider() -> None:
            if self.model.key == 293 and name in _SLIDERS:
                self._audio_edit_until[name] = monotonic() + app.AUDIO_EDIT_MS / 1000

        # The bed reports levels only when queried. The sliders show what was
        # sent; the speaker shows only the volume the bed reports, so ask it.
        shown = (_LEVELS[name](value),) if name != "volume" else ()
        with self.sent_state(*shown, is_current=lambda: self._link is link):
            sent = await self._tap(prepare, codec.setting(0xAA), on_first_delivery=protect_slider)
        if sent and name == "volume":
            await self._send(codec.query(True), link)

    def validate_request(self, request: Request) -> None:
        op = request.operation
        if request.sleeper is not None:
            if op != "seven_motion" or request.sleeper not in ("left", "right"):
                raise ValueError("Only the Seven Motion model has a second sleeper setting")
            if self.command_side in ("left", "right") and self.command_side != request.sleeper:
                raise ValueError(
                    "The sleeper you chose is on the other side of the bed. Target that side instead"
                )
        if op in ("position_light_toggle", "color_light_toggle"):
            if (
                self.model.format == "p1"
                or not self.model.light
                or op == "color_light_toggle"
                and not self.model.rgb
            ):
                raise ValueError("This bed model has no such light")
        elif op == "light_brightness":
            if self.model.format != "p3" or not self.model.rgb or not 0 <= request.value <= 100:
                raise ValueError("Choose a brightness from 0 to 100 on a model with a color light")
        elif op in ("query", "query_shared"):
            valid = (
                (self.model.rgb if op == "query_shared" else self.model.key not in (288, 293))
                if self.model.format == "p3"
                else self.model.format == "p2" and self.model.light
            )
            if not valid:
                raise ValueError("This bed model cannot report that")
        elif op in (
            "rgb_preview",
            "rgb2_preview",
            "rgb_commit",
            "rgb2_commit",
            "snore_setting",
            "out_of_bed_setting",
            "yb_massage",
            "seven_motion",
            "ten_motion",
            "ten_recall",
            "ten_save",
            "newten_motion",
            "newten_recall",
            "newten_save",
        ):
            if self.model.format != "p1":
                raise ValueError("This bed model does not offer that")
            if op.endswith("motion") and (
                request.axis not in app.P1_AXES
                or not 1 <= request.position <= 4
                or not 1 <= request.duration_ms <= 10000
            ):
                raise ValueError(
                    "Choose a motor, a position from 1 to 4 and a duration of up to 10000 milliseconds"
                )
            if op.endswith(("recall", "save")) and request.value not in (1, 2):
                raise ValueError("Choose memory position 1 or 2")
            if op in ("snore_setting", "out_of_bed_setting") and request.value not in (0, 1):
                raise ValueError("Choose 0 or 1")
            if op == "yb_massage" and (
                request.value not in (1, 2, 3) or request.duration_ms not in app.YB_TIMERS
            ):
                raise ValueError("Choose a speed from 1 to 3 and a timer of 300 or 900")
            if op.endswith("commit") and not 10 <= request.value <= 120:
                raise ValueError("Choose a delay from 10 to 120")
            if any(not 0 <= v <= 255 for v in (*request.rgb, request.brightness)):
                raise ValueError("Enter red, green, blue and brightness values from 0 to 255")
        elif op.startswith("massage_"):
            if (
                not self.model.massage
                or op[8:] not in ("head", "foot", "mode")
                or not 0 <= request.value <= 4
            ):
                raise ValueError("Choose a massage control this bed offers")
            if self.model.format != "p1" and request.value:
                raise ValueError(
                    "This bed steps through massage settings and cannot set a level directly. Leave the value empty or set it to 0 to step to the next setting"
                )
        elif op == "sonic_level":
            if not self.model.sonic or not 0 <= request.value <= 100:
                raise ValueError("Choose a sound level from 0 to 100")
        elif op in ("sonic_switch", "sonic_increase", "sonic_decrease"):
            self.validate_hold_control(op, request.duration_ms)
        elif op in app.SONIC:
            if not self.model.sonic and not (self.model.as_layout and op == "sonic_toggle"):
                raise ValueError("This model has no such sonic action")
        else:
            raise ValueError("Unknown CheersSleep action")

    async def execute_request(self, request: Request) -> None:
        self.validate_request(request)
        op = request.operation
        link = self._live()
        if op in ("position_light_toggle", "color_light_toggle"):
            selected = 0 if op == "color_light_toggle" else self._side()
            if op == "position_light_toggle" and (self.model.key == 289 or self.model.as_layout):
                await self.toggle_secondary_light()
            elif self.model.format == "p3" and op == "position_light_toggle":
                await self.toggle_position_light(1)
            elif op == "position_light_toggle" and self.model.rgb:
                # This position-page light is separate from the shared RGB light.
                await self._tap(codec.normal(0x20000, selected), codec.normal(0, selected))
            else:
                await self._toggle_light(selected)
        elif op == "light_brightness":
            await self.set_light_level(request.value)
        elif op in ("query", "query_shared"):
            selected = 0 if self.model.format == "p3" else self._side()
            await self._send(codec.query(op == "query_shared", selected), link)
        elif op.startswith("massage_"):
            await self.massage_action(op[8:], request.value)
        elif op == "sonic_level":
            await self.set_level("sonic", request.value)
        elif op in ("sonic_switch", "sonic_increase", "sonic_decrease"):
            await self.hold_control(op, request.duration_ms)
        elif op in app.SONIC:
            await self.sonic_action(op)
        elif op in ("snore_setting", "out_of_bed_setting"):
            await self._send(
                self._counters.configure(app.P1_SETTINGS[op], request.value),
                link,
            )
        elif op == "yb_massage":
            await self._tap(
                self._counters.control(app.YB_SPEEDS[request.value - 1], request.duration_ms)
            )
        elif op.endswith("motion"):
            axis = (
                request.axis
                if op == "seven_motion"
                else ("all", "back", "legs", "lumbar")[request.position - 1]
            )
            command, release = self._motion(
                axis,
                request.up,
                auxiliary=True,
                split=op == "seven_motion",
                selected_side={"left": 1, "right": 2}.get(request.sleeper)
                if request.sleeper
                else None,
            )
            self._invalidate_preset(
                {"left": 1, "right": 2}.get(request.sleeper or "", self._side())
                if self.model.split and op == "seven_motion" and axis != "legs"
                else 0
            )
            await self._hold(command, release, request.duration_ms, latched=True)
        elif op.endswith(("recall", "save")):
            if op.endswith("recall"):
                self._invalidate_preset(0)
            await self._tap(
                self._counters.control(
                    (0x310 if op.endswith("save") else 0x311) + 2 * (request.value - 1)
                )
            )
        else:
            rgb = (255, 255, 255) if op.startswith("rgb2") else request.rgb
            parameter = codec.rgb_parameter(*rgb, request.brightness)
            if op.endswith("commit"):
                await self._send(
                    self._counters.configure(app.P1_SETTINGS["delay"], request.value), link
                )
                if await _pause(app.RGB_SAVE_MS / 1000, self._coordinator.cancel_command):
                    await self._send(self._counters.control(0x50F, parameter), link)
            elif await _pause(app.RGB_PREVIEW_MS[op] / 1000, self._coordinator.cancel_command):
                await self._send(self._counters.control(0x501, parameter), link)

    async def refresh_state(self) -> None:
        link = self._live()
        if self.model.format == "p3":
            if self.model.key not in (288, 293):
                await self._send(codec.query(), link)
            if self.model.rgb:
                await self._send(codec.query(True), link)
        elif self.model.format == "p2":
            await self._send(codec.query(self.model.shared, self._side()), link)
        elif self.model.key in (45, 53):
            await self._send(self._counters.mac_query(), link)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # No Device Information read in the accepted app session.

    @property
    def diagnostic_poll_interval(self) -> float | None:
        # HA has no active tab. Follow the app's tab cadence only on a live, idle link.
        return app.TAB_POLL_SECONDS if self.model.format == "p3" and self.model.rgb else None

    async def async_refresh_diagnostics(self) -> None:
        if self.diagnostic_poll_interval is not None:
            await self._send(codec.query(True), self._live())

    async def async_on_connect(self, session: ControllerSession) -> None:
        await self.start_notify()
        if self.model.format == "p3":
            await self.refresh_state()
        elif self.model.format == "p2" and self.model.light:
            # Parent navigation resume is unscoped even on Position500i.
            if self.model.shared:
                await self._send(codec.query(True), self._live())
                await self._send(codec.query(True), self._live())
            else:
                await self.refresh_state()
        elif self.model.key in (45, 53):
            for _ in range(app.MAC_QUERY_ATTEMPTS):
                if self._mac or not await _pause(
                    app.MAC_QUERY_INTERVAL_MS / 1000, self._coordinator.cancel_command
                ):
                    break
                await self.refresh_state()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link is not None:
            return
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("CheersSleep is disconnected")
        service = next((s for s in client.services if s.uuid.lower() == codec.SERVICE), None)
        if service is None and self.extended_gatt:
            service = next((s for s in client.services if "3587" in s.uuid.lower()), None)
        write = service.get_characteristic(codec.WRITE) if service is not None else None
        notify = service.get_characteristic(codec.NOTIFY) if service is not None else None
        if service is not None and self.extended_gatt:
            if write is None:
                write = next(
                    (
                        c
                        for c in service.characteristics
                        if codec.matches_characteristic(c.uuid, "3588")
                    ),
                    None,
                )
            if notify is None:
                notify = next(
                    (
                        c
                        for c in service.characteristics
                        if codec.matches_characteristic(c.uuid, "3589")
                    ),
                    None,
                )
        if (
            write is None
            or notify is None
            or "write" not in write.properties
            or "notify" not in notify.properties
        ):
            raise ConnectionError(
                "CheersSleep requires its writable and notifying bed characteristics"
            )
        link = Link(client, write, notify)
        self._link = link
        try:
            await client.start_notify(notify, lambda sender, data: self._receive(link, data))
            # Bleak owns the notify CCCD. Android also registers WRITE locally
            # on legacy scans, but never writes its CCCD. No second subscription.
        except BaseException:
            self.on_disconnect()
            raise

    def _receive(self, link: Link, data: bytearray) -> None:
        if (
            self._coordinator.controller is not self
            or self._link is not link
            or self.client is not link.client
            or not link.client.is_connected
        ):
            return
        raw = bytes(data)
        self.forward_raw_notification(link.notify.uuid, raw)
        if self.model.format == "p1":
            if (mac := codec.sleep_mac(raw)) is not None:
                self._mac = mac
            if (sleep := codec.sleep_state(raw)) is not None:
                self.forward_controller_state_updates(
                    *(
                        key(getattr(sleep, name))
                        for name, key in keys.SLEEP_KEYS[sleep.side].items()
                    )
                )
            return
        if self.model.format == "p3":
            self._receive_new_model(raw)
            return
        if self.model.as_layout and (playing := codec.playback_state(raw)) is not None:
            self._as_playback_revision += 1
            self._as_playing = playing
            self.forward_controller_state_updates(keys.PLAYING(playing))
        basic = codec.basic_state(raw, massage=self.model.massage)
        if basic:
            if not self.model.rgb:
                selected = {0xAA: 1, 0xBB: 2}.get(raw[3]) if self.model.split else 0
                if selected is not None:
                    self._observe_light(selected, basic.light)
            for selected in (1, 2) if self.model.split else (0,):
                state = codec.basic_state(raw, massage=self.model.massage, selected=selected)
                if (
                    state
                    and state.mode is not None
                    and state.head is not None
                    and state.foot is not None
                ):
                    self._publish_massage(selected, [state.head, state.foot, state.mode])
        if not self.model.shared:
            return
        if self.model.rgb and (color := codec.color_state(raw)) is not None:
            self._rgb, self._brightness = color.rgb, color.brightness
            self._observe_light(0, color.light)
            self.forward_controller_state_updates(
                UNDER_BED_LIGHTS_RGB(color.rgb), LIGHT_LEVEL(color.brightness)
            )
        if self.model.sonic and (audio := codec.audio_state(raw)) is not None:
            self.forward_controller_state_updates(
                keys.SONIC_LEVEL(audio.sonic),
                keys.VOLUME(audio.volume),
                keys.BASS(audio.bass),
                keys.MUSIC_MODE(audio.music),
            )
        shared = codec.shared_state(raw, as_layout=self.model.as_layout)
        if shared:
            if self.model.as_layout:
                self._observe_secondary_light(keys.POSITION_LIGHT, shared.light)
            elif not self.model.rgb:
                selected = {0xAA: 1, 0xBB: 2}.get(raw[3]) if self.model.split else 0
                if selected is not None:
                    self._observe_light(selected, shared.light)
            if self.model.sonic:
                for selected in (1, 2) if self.model.split else (0,):
                    state = codec.shared_state(raw, selected=selected)
                    if state:
                        self.forward_controller_state_updates(
                            sided(keys.MODE, {1: "left", 2: "right"}.get(selected))(state.mode)
                        )
                        if selected == STANDALONE_SIDE:
                            self.forward_controller_state_updates(keys.MODE(state.mode))

    def _receive_new_model(self, raw: bytes) -> None:
        if self.model.massage and (cycle := codec.cycle_state(raw)) is not None:
            self._publish_massage(0, cycle)
        if self.model.key == 289 and (basic := codec.basic_state(raw, massage=False)):
            self._observe_secondary_light(keys.FOOT_LIGHT, basic.light)
        if self.model.rgb and (color := codec.color_state(raw)) is not None:
            empty = not color.light and color.rgb == (0, 0, 0) and color.brightness == 0
            if self.model.key == 288 or (self.model.key == 293 or not empty):
                self._observe_light(0, color.light)
            if monotonic() >= self._color_edit_until and (self.model.key == 293 or not empty):
                self._rgb, self._brightness = color.rgb, color.brightness
                self.forward_controller_state_updates(
                    UNDER_BED_LIGHTS_RGB(color.rgb), LIGHT_LEVEL(color.brightness)
                )
        if self.model.key != 293:
            return
        if (sonic := codec.sonic_state(raw)) is not None:
            self._sonic_state = sonic
            self._publish_massage(0, (sonic.head, sonic.foot, sonic.mode))
            self.forward_controller_state_updates(keys.BLUETOOTH_AUDIO(sonic.bluetooth))
        if (audio := codec.audio_state(raw)) is not None:
            self._audio_state = audio
            now = monotonic()
            levels = [
                _LEVELS[name](value)
                for name, value in (("bass", audio.bass), ("sonic", audio.sonic))
                if now >= self._audio_edit_until.get(name, 0.0)
            ]
            self.forward_controller_state_updates(
                keys.MUSIC_MODE(audio.music), keys.VOLUME(audio.volume), *levels
            )

    def on_disconnect(self) -> None:
        self._link = None
        self._mac = None
        self._rgb = None
        self._brightness = None
        self._lights.clear()
        self._secondary_light = LightFeedback()
        for task in (self._sonic_release, self._sonic_query):
            if task is not None:
                task.cancel()
        self._sonic_release = self._sonic_query = None
        self._sonic_state = self._audio_state = None
        self._as_playing = False
        self._last_track = float("-inf")
        self._color_edit_until = 0.0
        self._audio_edit_until.clear()
        if self.model.split and not self.model.rgb and self.model.format == "p2":
            self.forward_controller_state_updates(
                sided(UNDER_BED_LIGHTS_ON, "left")(None),
                sided(UNDER_BED_LIGHTS_ON, "right")(None),
            )
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None),
            UNDER_BED_LIGHTS_RGB(None),
            LIGHT_LEVEL(None),
            keys.SONIC_LEVEL(None),
            keys.VOLUME(None),
            keys.BASS(None),
            keys.PLAYING(None),
            keys.FOOT_LIGHT(None),
            keys.POSITION_LIGHT(None),
            keys.MUSIC_MODE(None),
            keys.BLUETOOTH_AUDIO(None),
        )
        for side in (None, "left", "right"):
            self.forward_controller_state_updates(
                *(sided(key, side)(None) for key in (keys.HEAD, keys.FOOT, keys.MODE))
            )
        self.forward_controller_state_updates(
            *(key(None) for fields in keys.SLEEP_KEYS.values() for key in fields.values())
        )

    async def stop_notify(self) -> None:
        link = self._link
        self.on_disconnect()
        if link and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.notify)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        result = [
            ControllerStateSensorSpec(
                str(key),
                str(key).removesuffix("_left").removesuffix("_right"),
                key,
                "mdi:vibrate",
                # Massage levels are dashboard state.
                entity_registry_enabled_default=level,
                entity_category=None if level else EntityCategory.DIAGNOSTIC,
            )
            for key, level in (
                ((keys.HEAD, True), (keys.FOOT, True), (keys.MODE, False))
                if self.model.massage or self.model.key == 293
                else ((keys.MODE, False),)
                if self.model.sonic
                else ()
            )
            for key in (sided(key, self.command_side if self.model.format != "p3" else None),)
        ]
        # Sleep notifications name their side; a native side device shows only its own.
        for side, fields in self._sleep_fields():
            result.extend(
                sleep_rate_sensor_spec(
                    kind,
                    str(fields[name]),
                    fields[name],
                    side,
                    has_unit=False,
                )
                for name, kind in _RATE_FIELDS
            )
            result.extend(
                ControllerStateSensorSpec(
                    str(fields[name]),
                    str(fields[name]),
                    fields[name],
                    "mdi:bed",
                    entity_registry_enabled_default=False,
                )
                for name in ("snore_count", "snore_power")
            )
        return tuple(result)

    def _sleep_fields(
        self,
    ) -> list[tuple[Literal["left", "right"], dict[str, StateKey[int | bool | None]]]]:
        if self.model.format != "p1":
            return []
        return [
            (side, keys.SLEEP_KEYS[side])
            for side in keys.SIDES
            if self.command_side not in keys.SIDES or side == self.command_side
        ]

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        specs: list[ControllerStateBinarySensorSpec] = []
        indicators = ((keys.MUSIC_MODE, "mdi:music"),) if self.model.sonic else ()
        if self.model.key == 293:
            indicators += ((keys.BLUETOOTH_AUDIO, "mdi:bluetooth"),)
        for state_key, icon in indicators:
            specs.append(
                ControllerStateBinarySensorSpec(str(state_key), str(state_key), state_key, icon)
            )
        for side, fields in self._sleep_fields():
            specs.append(
                sleep_flag_binary_sensor_spec(
                    "bed_presence",
                    str(fields["on_bed"]),
                    cast(StateKey[bool | None], fields["on_bed"]),
                    side,
                )
            )
            specs.append(
                ControllerStateBinarySensorSpec(
                    str(fields["asleep"]),
                    str(fields["asleep"]),
                    fields["asleep"],
                    "mdi:sleep",
                    entity_registry_enabled_default=False,
                )
            )
        return tuple(specs)


async def _pause(seconds: float, cancel: asyncio.Event) -> bool:
    try:
        await asyncio.wait_for(cancel.wait(), seconds)
        return False
    except TimeoutError:
        return True


async def build_controller(ctx: BuildContext) -> CheersSleepController:
    manufacturer = ctx.manufacturer_data or {}
    found = app.advertisement(manufacturer)
    key = int(
        ctx.data.get(
            CONF_PRODUCT_TYPE, found[0].key if found else 134 if ctx.variant == "p2" else 45
        )
    )
    if key not in app.MODELS:
        raise ValueError("Choose an accepted CheersSleep model key")
    return CheersSleepController(
        ctx.coordinator, app.MODELS[key], extended_gatt=uses_extended_gatt(manufacturer)
    )
