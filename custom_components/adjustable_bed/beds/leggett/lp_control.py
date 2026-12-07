"""LP Control's Richmat receiver: the ``lp_control`` profile over the Richmat 6E codec.

LP Control finds this receiver by its ``FEE9`` service and writes classic
``6E 01 00 code`` keys to the WiLinke characteristic. The user's choice of
motors, massage and light sets the controls, as the app's setup does. A
receiver with a Device Information model number is "enhanced": its model is a
capability mask, and the app adds massage levels and modes, sonic massage, a
colour light, settings, alarms and the clock as ``6E 20`` records. See
``profiles/lp_control.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import replace
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_LIGHTING, CARD_MASSAGE
from ...codec import richmat as codec
from ...const import DEVICE_INFO_READ_TIMEOUT, LEGGETT_RICHMAT_CHAR_UUID
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import lp_control
from ...state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB, massage_intensity
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, massage_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..lifecycle import CapabilitySnapshotPolicy
from ..richmat.controller import RichmatProfileController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

# Each motor's entity key; the head and foot keep the MlRM route's keys.
_SPECS: dict[str, tuple[str, str]] = {
    "head": ("back", "back"),
    "feet": ("legs", "legs"),
    "pillow": ("pillow", "pillow"),
    "lumbar": ("lumbar", "lumbar"),
    "head_2": ("second_head", "lp_control_second_head"),
}
_MASSAGE_ON: Final = StateKey[bool | None]("lp_control_massage")
_MASSAGE_MODE: Final = StateKey[str | None]("lp_control_massage_mode")
_SONIC_LEVEL: Final = StateKey[str | None]("lp_control_sonic_level")
_SONIC_FREQUENCY: Final = StateKey[str | None]("lp_control_sonic_frequency")
_MOTION_LIGHT: Final = StateKey[bool | None]("lp_control_motion_light")
_BED_DETECTION: Final = StateKey[bool | None]("lp_control_bed_detection")
_PRESS_AND_HOLD: Final = StateKey[bool | None]("lp_control_press_and_hold")
_SPECIAL_MEMORY: Final = StateKey[bool | None]("lp_control_special_memory")
_SPEAKER_PAIRING: Final = StateKey[bool | None]("lp_control_speaker_pairing")
# The massage page's Audio tab: (key, name, frame).
_AUDIO_BUTTONS: Final = (
    ("lp_control_audio_play", "Play audio", lp_control.audio_play(True)),
    ("lp_control_audio_pause", "Pause audio", lp_control.audio_play(False)),
    ("lp_control_audio_volume_up", "Audio volume up", lp_control.audio_volume(True)),
    ("lp_control_audio_volume_down", "Audio volume down", lp_control.audio_volume(False)),
    ("lp_control_audio_next", "Next audio track", lp_control.audio_track(True)),
    ("lp_control_audio_previous", "Previous audio track", lp_control.audio_track(False)),
)
_ANY_MASSAGE: Final = (
    lp_control.HEAD_MASSAGE
    | lp_control.FOOT_MASSAGE
    | lp_control.SONIC_HEAD_MASSAGE
    | lp_control.SONIC_FOOT_MASSAGE
)
_SONIC: Final = lp_control.SONIC_HEAD_MASSAGE | lp_control.SONIC_FOOT_MASSAGE


class LpControlRichmatController(RichmatProfileController):
    """LP Control on a Richmat receiver, with the motors and pages the user chose."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        motors: str | None,
        massage: bool,
        light: bool,
        enhanced: bool = False,
        capabilities: int = 0,
    ) -> None:
        super().__init__(
            coordinator,
            lp_control.profile(motors, massage=massage, light=light, enhanced=enhanced),
            char_uuid=LEGGETT_RICHMAT_CHAR_UUID,
        )
        self._motors = lp_control.motors(motors)
        self._enhanced = enhanced
        self._caps = capabilities if enhanced else 0

    def _has(self, capability: int) -> bool:
        return bool(self._caps & capability)

    def _offers(self, button: str, capability: int) -> bool:
        """A legacy key the user's pages, or an enhanced receiver's model, offer.

        An enhanced receiver's profile carries every key; its model, which can
        change on a link that stays up, decides which of them are shown.
        """
        if self._enhanced:
            return self._has(capability) and button in (self.profile.codes or {})
        return button in (self.profile.codes or {})

    def _light_power(self) -> bool | None:
        """The last delivered power state, kept by the coordinator across links."""
        return self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON)

    # --- Motors and memories ------------------------------------------------

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        moves = {
            "head": ("move_head_up", "move_head_down", "move_head_stop"),
            "feet": ("move_feet_up", "move_feet_down", "move_feet_stop"),
            "pillow": ("move_pillow_up", "move_pillow_down", "move_pillow_stop"),
            "lumbar": ("move_lumbar_up", "move_lumbar_down", "move_lumbar_stop"),
            "head_2": ("move_second_head_up", "move_second_head_down", "move_second_head_stop"),
        }
        return tuple(
            MotorControlSpec(
                key=_SPECS[motor][0],
                translation_key=_SPECS[motor][1],
                open_fn=lambda ctrl, name=moves[motor][0]: getattr(ctrl, name)(),
                close_fn=lambda ctrl, name=moves[motor][1]: getattr(ctrl, name)(),
                stop_fn=lambda ctrl, name=moves[motor][2]: getattr(ctrl, name)(),
                max_angle=45 if motor == "feet" else 68,
            )
            for motor in self._motors
        )

    async def move_second_head_up(self) -> None:
        await self._move_with_stop(lp_control.SECOND_HEAD_UP)

    async def move_second_head_down(self) -> None:
        await self._move_with_stop(lp_control.SECOND_HEAD_DOWN)

    async def move_second_head_stop(self) -> None:
        await self._send_stop()

    async def program_memory(self, memory_num: int) -> None:
        """Repeat the slot's save key for about six seconds, as the app does."""
        if not 1 <= memory_num <= len(self.profile.memory):
            raise self.not_supported(f"saving memory {memory_num}")
        await self.write_command(
            self._build_command(self.profile.memory[memory_num - 1][1]),
            repeat_count=lp_control.SAVE_REPEATS,
            repeat_delay_ms=lp_control.REFRESH_MS,
        )

    async def recall_sleep_position(self, number: int) -> None:
        """A Frame7 base's Sleep 1 to 3, streamed like the other positions."""
        if not self._has(lp_control.FRAME7) or not 1 <= number <= 3:
            raise self.not_supported(f"Sleep {number}")
        side, code = lp_control.SLEEP_POSITIONS[number - 1]
        recall = self.profile.recall
        await self.write_command(
            codec.command(code, side),
            repeat_count=recall.repeats,
            repeat_delay_ms=recall.repeat_ms,
        )

    # --- The enhanced receiver's capabilities --------------------------------

    async def async_after_connect(self, session: ControllerSession) -> None:
        """Read a model the connection's device-information read missed, then store it."""
        client = self.client
        if self._enhanced and self._coordinator.ble_model is None and client is not None:
            # A failed read keeps the saved mask.
            with contextlib.suppress(BleakError, TimeoutError, OSError):
                async with asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                    model = bytes(await client.read_gatt_char(lp_control.MODEL_NUMBER))
                self._caps = lp_control.capabilities(model.decode("utf-8", "replace").strip("\x00 "))
        session.persist_capability_snapshot()

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        # A model learned on a link that stays up reconciles in place.
        return CapabilitySnapshotPolicy(deferred_reload=True, reconcile_on_persistent_link=True)

    def capability_snapshot(self) -> dict[str, object]:
        return {"enhanced": self._enhanced, "capabilities": self._caps}

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {"enhanced": self._enhanced, "capabilities": f"{self._caps:05X}"}

    # --- Lights -------------------------------------------------------------

    @property
    def supports_lights(self) -> bool:
        return self._offers("light_toggle", lp_control.UNDER_BED_LIGHT | lp_control.RGB_LIGHT)

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_color_control(self) -> bool:
        return self._has(lp_control.RGB_LIGHT)

    @property
    def supports_explicit_light_on_control(self) -> bool:
        """No: the receiver shows a colour light as on while its colour is not black.

        The app's light report decodes a non-black colour as on, so a colour write
        lights it, and the toggle key, which cannot know a restored state, is never
        sent as an "on".
        """
        return False

    @property
    def supports_explicit_light_off_control(self) -> bool:
        """Turn-off goes through lights_off, which publishes off even when power is unknown."""
        return self.supports_light_color_control

    @property
    def publishes_rgb_light_state(self) -> bool:
        """Power and colour of a colour light are published with each delivered command."""
        return self.supports_light_color_control

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return (255, 255, 255) if self.supports_light_color_control else None

    async def lights_toggle(self) -> None:
        power = self._light_power()
        updates = () if power is None else (UNDER_BED_LIGHTS_ON(not power),)
        with self.sent_state(*updates):
            await self.write_command(self._build_command(lp_control.LIGHT_TOGGLE))

    async def lights_on(self) -> None:
        """The power key only toggles, so on and off follow the last delivered command.

        A colour light lights by its colour instead: the last real one, or white.
        """
        if self.supports_light_color_control:
            shown = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_RGB)
            await self.set_light_color(shown if shown and any(shown) else (255, 255, 255))
            return
        if self._light_power() is not True:
            with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
                await self.write_command(self._build_command(lp_control.LIGHT_TOGGLE))

    async def lights_off(self) -> None:
        """A colour light goes off with black, as the app's brightness at zero sends.

        That needs no knowledge of the current power, unlike the toggle key.
        """
        if self.supports_light_color_control:
            await self.set_light_color((0, 0, 0))
            return
        if self._light_power() is not False:
            with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
                await self.write_command(self._build_command(lp_control.LIGHT_TOGGLE))

    # The app's brightness slider scales the colour it sends (c * level / 255).
    @property
    def supports_light_level_control(self) -> bool:
        return self.supports_light_color_control

    @property
    def light_level_min(self) -> int:
        return 1

    @property
    def light_level_max(self) -> int:
        return 255

    @property
    def light_color_carries_level(self) -> bool:
        return self.supports_light_color_control

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        level = self._coordinator.controller_state.get(LIGHT_LEVEL)
        await self.set_light_color_with_level(rgb_color, level if level else 255)

    async def set_light_level(self, level: int) -> None:
        shown = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_RGB)
        await self.set_light_color_with_level(shown if shown and any(shown) else (255, 255, 255), level)

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        if not self.supports_light_color_control:
            raise self.not_supported("light colour")
        if not all(0 <= value <= 255 for value in (*rgb_color, level)):
            raise invalid("lp_control_light_color")
        sent = tuple(value * level // 255 for value in rgb_color)
        # The receiver shows a black colour as off; the last real colour and
        # brightness stay the ones a later turn-on without them lights again.
        updates = [UNDER_BED_LIGHTS_ON(any(sent))]
        if any(sent):
            updates += (UNDER_BED_LIGHTS_RGB(rgb_color), LIGHT_LEVEL(level))
        with self.sent_state(*updates):
            await self.write_command(lp_control.light_color(*sent))

    # --- Massage --------------------------------------------------------------
    # The page the user chose has head and foot up and down, Wave and Stop; an
    # enhanced receiver's page adds levels, modes and sonic massage.

    @property
    def supports_massage(self) -> bool:
        return self._offers("massage_off", _ANY_MASSAGE)

    @property
    def auto_enable_massage(self) -> bool:
        return self._has(_ANY_MASSAGE)

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self._offers("massage_head_up", lp_control.HEAD_MASSAGE)

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self._offers("massage_foot_up", lp_control.FOOT_MASSAGE)

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return False

    @property
    def supports_massage_intensity_control(self) -> bool:
        return bool(self.massage_intensity_zones)

    @property
    def massage_intensity_zones(self) -> list[str]:
        zones = (("head", lp_control.HEAD_MASSAGE), ("foot", lp_control.FOOT_MASSAGE))
        return [zone for zone, capability in zones if self._has(capability)]

    @property
    def massage_intensity_max(self) -> int:
        return 3

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in self.massage_intensity_zones or not 0 <= level <= 3:
            raise self.not_supported(f"{zone} massage level {level}")
        with self.sent_state(massage_intensity(zone)(level)):
            await self.write_command(lp_control.massage_level(zone, level))

    async def massage_off(self) -> None:
        """The app's Stop: the receiver's massage stop key, which also ends the Massage switch."""
        with self.sent_state(_MASSAGE_ON(False)):
            await self.write_command(self._build_command(lp_control.MASSAGE_STOP))

    async def massage_head_up(self) -> None:
        await self._send("massage_head_up")

    async def massage_head_down(self) -> None:
        await self._send("massage_head_down")

    async def massage_foot_up(self) -> None:
        await self._send("massage_foot_up")

    async def massage_foot_down(self) -> None:
        await self._send("massage_foot_down")

    async def massage_wave_toggle(self) -> None:
        await self._send("massage_wave")

    async def set_massage(self, on: bool) -> None:
        with self.sent_state(_MASSAGE_ON(on)):
            await self.write_command(lp_control.massage_switch(on))

    async def set_massage_mode(self, mode: str) -> None:
        if mode not in lp_control.MASSAGE_MODES:
            raise self.not_supported(f"massage mode {mode}")
        with self.sent_state(_MASSAGE_MODE(mode)):
            await self.write_command(lp_control.massage_mode(mode))

    async def set_sonic_level(self, level: str) -> None:
        if level not in lp_control.SONIC_LEVELS:
            raise self.not_supported(f"sonic massage level {level}")
        with self.sent_state(_SONIC_LEVEL(level)):
            await self.write_command(lp_control.sonic_level(level))

    async def set_sonic_frequency(self, frequency: str) -> None:
        if frequency not in lp_control.SONIC_FREQUENCIES:
            raise self.not_supported(f"sonic massage frequency {frequency}")
        with self.sent_state(_SONIC_FREQUENCY(frequency)):
            await self.write_command(lp_control.sonic_frequency(frequency))

    # --- Settings -------------------------------------------------------------

    @property
    def _has_audio(self) -> bool:
        """The Audio tab sits on an enhanced receiver's massage page."""
        return self._enhanced and self._has(_ANY_MASSAGE)

    async def send_audio(self, frame: bytes) -> None:
        if not self._has_audio:
            raise self.not_supported("the bed's speaker")
        await self.write_command(frame)

    async def set_speaker_pairing(self, on: bool) -> None:
        if not self._has_audio:
            raise self.not_supported("the bed's speaker")
        with self.sent_state(_SPEAKER_PAIRING(on)):
            await self.write_command(lp_control.speaker_pairing(on))

    async def set_setting(self, key: StateKey[bool | None], on: bool) -> None:
        frames = {
            _MOTION_LIGHT: lp_control.motion_light,
            _BED_DETECTION: lp_control.bed_detection,
            _PRESS_AND_HOLD: lp_control.press_and_hold,
            _SPECIAL_MEMORY: lp_control.special_memory,
        }
        with self.sent_state(key(on)):
            await self.write_command(frames[key](on))

    # --- Alarms and the clock ------------------------------------------------

    @property
    def supports_clock_sync(self) -> bool:
        return self._enhanced

    async def sync_clock(self) -> None:
        if not self._enhanced:
            raise invalid("clock_sync_not_supported", device_name=self._coordinator.name)
        await self.write_command(lp_control.set_time(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._enhanced:
            return None
        return AlarmCapability(
            wake_actions=tuple(lp_control.ALARM_ACTIONS),
            weekdays=True,
            slots=lp_control.ALARM_SLOTS,
            # Each slot is a record on the box: name the one to set or delete.
            requires_slot=True,
            requires_wake_action=True,
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Set the clock, then the slot, as the app's alarm page does.

        Turning an alarm off deletes its slot, as the app's delete does; the
        box keeps no other record of it that Home Assistant could restore.
        """
        if not self._enhanced:
            raise self.not_supported("alarms")
        if not alarm.enabled:
            await self.write_command(lp_control.delete_alarm(alarm.slot))
            return
        if alarm.wake_action not in lp_control.ALARM_ACTIONS:
            raise self.not_supported(f"wake action {alarm.wake_action}")
        await self.write_command(lp_control.set_time(dt_util.now()))
        await self.write_command(
            lp_control.alarm(
                alarm.slot,
                alarm.hour,
                alarm.minute,
                alarm.wake_action,
                alarm.weekdays,
                enabled=True,
            )
        )

    # --- Extra entities ---------------------------------------------------------

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec] = []
        if self._offers("massage_wave", lp_control.HEAD_MASSAGE | lp_control.FOOT_MASSAGE):
            specs.append(massage_button("lp_control_massage_wave", "Wave massage", _massage_wave))
        if self._has_audio:
            for key, label, frame in _AUDIO_BUTTONS:
                spec = catalog_button(
                    key, label, lambda ctrl, frame=frame: _lp_control(ctrl).send_audio(frame)
                )
                if spec is not None:
                    specs.append(spec)
        if self._has(lp_control.FRAME7):
            for number in (1, 2, 3):
                spec = catalog_button(
                    f"lp_control_sleep_{number}",
                    f"Sleep {number}",
                    lambda ctrl, number=number: _sleep_position(ctrl, number),
                    kind=Kind.PRESET,
                )
                if spec is not None:
                    specs.append(spec)
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._enhanced:
            return ()
        specs: list[ControllerSwitchSpec] = []
        if self._has(_ANY_MASSAGE):
            specs += (_MASSAGE_SWITCH, _SPEAKER_PAIRING_SWITCH)
        if self._has(lp_control.RGB_LIGHT):
            specs.append(_MOTION_LIGHT_SWITCH)
        if self._has(lp_control.SLEEP_METRIC_A | lp_control.SLEEP_METRIC_B):
            specs.append(_BED_DETECTION_SWITCH)
        specs += (_PRESS_AND_HOLD_SWITCH, _SPECIAL_MEMORY_SWITCH)
        return tuple(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        if self._has(lp_control.HEAD_MASSAGE | lp_control.FOOT_MASSAGE):
            specs.append(_MASSAGE_MODE_SELECT)
        if self._has(_SONIC):
            specs += (_SONIC_LEVEL_SELECT, _SONIC_FREQUENCY_SELECT)
        return tuple(specs)


def _lp_control(controller: BedController) -> LpControlRichmatController:
    return require_controller(controller, LpControlRichmatController)


async def _massage_wave(controller: BedController) -> None:
    await _lp_control(controller).massage_wave_toggle()


async def _sleep_position(controller: BedController, number: int) -> None:
    await _lp_control(controller).recall_sleep_position(number)


async def _set_massage(controller: BedController, on: bool) -> None:
    await _lp_control(controller).set_massage(on)


async def _select_massage_mode(controller: BedController, option: str) -> None:
    await _lp_control(controller).set_massage_mode(option)


async def _select_sonic_level(controller: BedController, option: str) -> None:
    await _lp_control(controller).set_sonic_level(option)


async def _select_sonic_frequency(controller: BedController, option: str) -> None:
    await _lp_control(controller).set_sonic_frequency(option)


def _setting(key: StateKey[bool | None]) -> Any:
    async def set_fn(controller: BedController, on: bool) -> None:
        await _lp_control(controller).set_setting(key, on)

    return set_fn


_MASSAGE_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_massage",
    translation_key="lp_control_massage",
    set_fn=_set_massage,
    state_key=_MASSAGE_ON,
    card=CARD_MASSAGE,
)
async def _set_speaker_pairing(controller: BedController, on: bool) -> None:
    await _lp_control(controller).set_speaker_pairing(on)


_SPEAKER_PAIRING_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_speaker_pairing",
    translation_key="lp_control_speaker_pairing",
    set_fn=_set_speaker_pairing,
    state_key=_SPEAKER_PAIRING,
    icon="mdi:speaker-bluetooth",
)
_MOTION_LIGHT_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_motion_light",
    translation_key="lp_control_motion_light",
    set_fn=_setting(_MOTION_LIGHT),
    state_key=_MOTION_LIGHT,
    card=CARD_LIGHTING,
)
_BED_DETECTION_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_bed_detection",
    translation_key="lp_control_bed_detection",
    set_fn=_setting(_BED_DETECTION),
    state_key=_BED_DETECTION,
)
_PRESS_AND_HOLD_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_press_and_hold",
    translation_key="lp_control_press_and_hold",
    set_fn=_setting(_PRESS_AND_HOLD),
    state_key=_PRESS_AND_HOLD,
)
_SPECIAL_MEMORY_SWITCH: Final = ControllerSwitchSpec(
    key="lp_control_special_memory",
    translation_key="lp_control_special_memory",
    set_fn=_setting(_SPECIAL_MEMORY),
    state_key=_SPECIAL_MEMORY,
)
_MASSAGE_MODE_SELECT: Final = ControllerSelectSpec(
    "lp_control_massage_mode",
    "lp_control_massage_mode",
    _MASSAGE_MODE,
    tuple(lp_control.MASSAGE_MODES),
    _select_massage_mode,
    card=CARD_MASSAGE,
)
_SONIC_LEVEL_SELECT: Final = ControllerSelectSpec(
    "lp_control_sonic_level",
    "lp_control_sonic_level",
    _SONIC_LEVEL,
    tuple(lp_control.SONIC_LEVELS),
    _select_sonic_level,
    card=CARD_MASSAGE,
)
_SONIC_FREQUENCY_SELECT: Final = replace(
    _SONIC_LEVEL_SELECT,
    key="lp_control_sonic_frequency",
    translation_key="lp_control_sonic_frequency",
    state_key=_SONIC_FREQUENCY,
    options=tuple(lp_control.SONIC_FREQUENCIES),
    select_fn=_select_sonic_frequency,
)
