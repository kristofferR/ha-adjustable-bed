"""S5000 and S9000 light, massage, speaker and memory controls."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Sequence
from typing import TYPE_CHECKING, Final

from ...card import (
    CARD_AUDIO,
    CARD_LIGHT_MOOD,
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_PRESET_SAVE,
    CARD_PRESETS,
    CardPlacement,
    CardRole,
    CardSection,
)
from ...codec import okin_5a, okin_nframe
from ...controller_state import StateKey, StateUpdate
from ...profiles import sleep_spa as app
from ...state_keys import LIGHT_LEVEL, MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from ..base import BedController
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from ..running_position import RunningPosition
from ..starcode.m1x12_protocol import parse_notification

if TYPE_CHECKING:
    import asyncio

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator

_MODEL: Final = StateKey[str | None]("sleep_spa_model")
MOVING: Final = StateKey[bool | None]("sleep_spa_moving")
_LIGHT_MODE: Final = StateKey[str | None]("sleep_spa_light_mode")
_LIGHT_COLOR: Final = StateKey[str | None]("sleep_spa_light_color")
_NOISE: Final = StateKey[str | None]("sleep_spa_noise")
_INPUT: Final = StateKey[str | None]("sleep_spa_input")
_EQ_PRESET: Final = StateKey[str | None]("sleep_spa_eq_preset")
_SONIC_TYPE: Final = StateKey[str | None]("sleep_spa_sonic_type")
_FREQUENCY: Final = StateKey[str | None]("sleep_spa_sonic_frequency")
_MODE: Final = StateKey[str | None]("sleep_spa_massage_mode")
_HEAD: Final = StateKey[int | None]("sleep_spa_head_massage")
_FOOT: Final = StateKey[int | None]("sleep_spa_foot_massage")
_NOISE_VOLUME: Final = StateKey[int | None]("sleep_spa_noise_volume")
_USB_TRACK: Final = StateKey[int | None]("sleep_spa_usb_track")
_CUTOFF: Final = StateKey[int | None]("sleep_spa_cutoff")
_EQ_BANDS: Final = tuple(StateKey[int | None](f"sleep_spa_band_{band}") for band in range(1, 11))
_ALARM_ENABLED: Final = tuple(StateKey[bool | None](f"sleep_spa_alarm_{n}") for n in (1, 2))
_ALARM_TIME: Final = tuple(StateKey[str | None](f"sleep_spa_alarm_time_{n}") for n in (1, 2))
_COLORS = ("off", "white", "red", "orange", "yellow", "green", "blue", "purple")


def _features(controller: BedController) -> SleepSpaFeatures:
    if not isinstance(controller, SleepSpaFeatures):
        raise TypeError("Sleep Spa control requires the Sleep Spa profile")
    return controller


class SleepSpaFeatures(RunningPosition):
    """Map verified receiver controls onto the shared entity platforms."""

    j47: bool
    sonic: bool
    normal_massage: bool
    star: bool
    model_key = _MODEL

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self.accessory_diagnostics: dict[str, object] = {}
        self._audio_reply: asyncio.Future[str | None] | None = None

    @abstractmethod
    async def _send(
        self,
        frames: Sequence[bytes],
        *,
        repeat_count: int = 1,
        cancel_event: asyncio.Event | None = None,
        track: bool = True,
    ) -> None: ...

    @abstractmethod
    async def _released(
        self,
        frame: bytes,
        count: int,
        *,
        star: bool | None = None,
        duration_ms: int | None = None,
        owner: tuple[BleakClient, int] | None = None,
    ) -> None: ...

    @abstractmethod
    def _query(self, code: int) -> bytes: ...

    @abstractmethod
    async def save_position(self, name: str) -> None: ...

    @property
    def supports_lights(self) -> bool:
        return self.j47

    supports_discrete_light_control = supports_lights
    supports_light_state_feedback = supports_lights
    supports_light_level_control = supports_lights

    @property
    def light_level_max(self) -> int:
        return 6

    @property
    def supports_massage(self) -> bool:
        return self.normal_massage or self.sonic

    auto_enable_massage = supports_massage
    supports_massage_timer = supports_massage
    massage_timer_can_turn_off = supports_massage

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20, 30]

    @property
    def supports_memory_presets(self) -> bool:
        return self.j47

    supports_memory_programming = supports_memory_presets
    memory_programming_requires_confirmation = supports_memory_presets
    supports_preset_zero_g = supports_memory_presets
    supports_preset_anti_snore = supports_memory_presets
    supports_preset_tv = supports_memory_presets

    @property
    def memory_slot_count(self) -> int:
        return 2 if self.j47 else 0

    async def lights_on(self) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
            await self._released(okin_5a.command(0x73), 1, star=True)

    async def lights_off(self) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self._released(okin_5a.command(0x74), 1, star=True)

    async def lights_cycle(self) -> None:
        fixed_star = self.j47 or self.star
        await self._released(app.CYCLE.frame(fixed_star), 1 if self.j47 else 2, star=fixed_star)

    async def set_light_level(self, level: int) -> None:
        if level == 0:
            await self.lights_off()
        else:
            with self.sent_state(LIGHT_LEVEL(level)):
                await self._released(okin_5a.extended(0, level), 1, star=True)

    async def _refresh_light(self) -> None:
        await self._send((okin_5a.request(0xB0) if self.j47 else self._query(0xB0),))

    async def read_light_state(self) -> tuple[StateUpdate, ...]:
        await self._refresh_light()
        return ()

    async def _set_color(self, preset: str) -> None:
        with self.sent_state(_LIGHT_COLOR(preset)):
            await self._released(okin_5a.extended(1, _COLORS.index(preset)), 1, star=True)

    async def _set_light_mode(self, mode: str) -> None:
        with self.sent_state(_LIGHT_MODE(mode)):
            await self._released(okin_5a.command(0x89 if mode == "palette" else 0x8A), 1, star=True)

    async def _set_massage_power(self, enabled: bool) -> None:
        with self.sent_state(MASSAGE_ACTIVE(enabled)):
            if self.sonic:
                level = 3 if enabled else 0
                await self._released(okin_5a.extended(0x11, level, level), 2, star=True)
            else:
                await self._released(app.MASSAGE_POWER[enabled].frame(self.star), 2)

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in (0, 10, 20, 30):
            raise self.not_supported("massage timer")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes or "off")):
            if self.sonic:
                await self._released(okin_5a.extended(0x0B, minutes // 10), 2, star=True)
            elif minutes:
                await self._normal_setting(7, minutes // 10)
            else:
                await self._set_massage_power(False)

    async def _normal_setting(self, code: int, value: int) -> None:
        builder = okin_5a.extended if self.star else okin_nframe.extended
        await self._released(builder(code, value), 1)

    async def _set_intensity(self, value: int, *, foot: bool) -> None:
        with self.sent_state((_FOOT if foot else _HEAD)(value)):
            if self.sonic:
                await self._released(okin_5a.extended(0x10 if foot else 0x0F, value), 2, star=True)
            else:
                await self._normal_setting(4 if foot else 3, value + 1 if value else 0)

    async def _set_mode(self, option: str) -> None:
        mode = int(option)
        with self.sent_state(_MODE(option)):
            if self.sonic:
                await self._released(okin_5a.extended(8, mode), 1, star=True)
                await self._send(app.SONIC_STATUS, track=False)
            else:
                await self._normal_setting(5, mode)

    async def _set_frequency(self, option: str) -> None:
        frequency = int(option)
        with self.sent_state(_FREQUENCY(option)):
            code, value = (0x09, {30: 5, 40: 9, 50: 13}[frequency]) if frequency else (0x0B, 0)
            await self._released(okin_5a.extended(code, value), 2, star=True)
            await self._send(app.SONIC_STATUS, track=False)

    async def _set_sonic_type(self, option: str) -> None:
        with self.sent_state(_SONIC_TYPE(option)):
            await self._released(
                okin_5a.command(0x12 if option == "normal" else 0x13, 0x40), 1, star=True
            )

    async def _set_noise(
        self, option: str, *, owner: tuple[BleakClient, int] | None = None
    ) -> None:
        with self.sent_state(_NOISE(option)):
            await self._released(
                okin_5a.command(app.NOISE_KEYS[option], 0x40), 1, star=True, owner=owner
            )

    async def _select_eq(self, option: str) -> None:
        with self.sent_state(_EQ_PRESET(option)):
            await self._send((okin_5a.command(app.EQ_PRESET_KEYS[option], 0x40),))

    async def _set_noise_volume(self, level: int) -> None:
        with self.sent_state(_NOISE_VOLUME(level)):
            await self._released(okin_5a.extended(0x0A, level), 1, star=True)

    async def _set_cutoff(self, level: int) -> None:
        with self.sent_state(_CUTOFF(level)):
            await self._send((okin_5a.extended(0x0E, level),))

    async def _set_eq_band(self, index: int, level: int) -> None:
        with self.sent_state(_EQ_BANDS[index - 1](level)):
            await self._send((okin_5a.extended(0x0D, index, int(level >= 0), abs(level)),))

    async def _play_usb(self) -> None:
        await self._released(app.USB_SELECTION[0], 1, star=True)
        await self._send(app.SONIC_STATUS, track=False)

    @abstractmethod
    async def _use_bluetooth_input(self) -> None: ...

    def apply_accessory_report(self, data: bytes) -> None:
        if len(data) >= 20 and data.startswith(b"\xa5\x0b"):
            parsed = parse_notification(data, profile="f23", dialect="star")
            index, level = data[14] & 0xF, data[14] >> 4
            self.accessory_diagnostics["light_rgb"] = parsed["light_rgb"] if index > 7 else None
            self.forward_controller_state_updates(
                UNDER_BED_LIGHTS_ON(index > 0),
                LIGHT_LEVEL(level),
                _LIGHT_COLOR(_COLORS[index] if index < len(_COLORS) else None),
                _LIGHT_MODE("custom" if data[15] >> 4 else "palette"),
            )
            if self.normal_massage or self.sonic:
                prefix = "sonic" if self.sonic else "massage"
                seconds, head, foot = (
                    parsed[f"{prefix}_{suffix}"]
                    for suffix in ("time_raw", "head_level", "foot_level")
                )
                if isinstance(seconds, int) and isinstance(head, int) and isinstance(foot, int):
                    self.forward_controller_state_updates(
                        MASSAGE_ACTIVE(parsed[f"{prefix}_active"] is True),
                        MASSAGE_TIMER_MINUTES((seconds + 59) // 60 if seconds else "off"),
                        _MODE(str(parsed[f"{prefix}_mode"])),
                        _HEAD(head),
                        _FOOT(foot),
                    )
            if self.sonic:
                self.forward_controller_state_updates(
                    _FREQUENCY(str(parsed["sonic_frequency"])),
                    _SONIC_TYPE("sonic" if parsed["sonic_massage_type"] else "normal"),
                )
        elif self.j47 and len(data) >= 25 and data.startswith(b"\xa5\x0c"):
            self.accessory_diagnostics["alarm_fields"] = (tuple(data[3:12]), tuple(data[14:23]))
            for index, start in enumerate((3, 14)):
                hour, minute = data[start + 7], data[start + 8]
                self.forward_controller_state_updates(
                    _ALARM_ENABLED[index](bool(data[start + 10])),
                    _ALARM_TIME[index](f"{hour:02d}:{minute:02d}"),
                )
        elif self.sonic and len(data) >= 23 and data.startswith(b"\xa5\x0e"):
            self._audio_report(data)

    def _audio_report(self, data: bytes, *, duplicate: bool = False) -> None:
        noise = {1: "pink", 2: "white", 3: "brown"}.get(data[3] & 0x0F, "off")
        source = "usb" if data[11] & 2 else "internal" if noise != "off" else "bluetooth"
        if self._audio_reply is not None and not self._audio_reply.done():
            self._audio_reply.set_result(source)
        if duplicate:
            return
        gains = [
            ((data[7 + i // 2] >> (4 * (i % 2))) & 15) * (1 if data[13] & (1 << i) else -1)
            for i in range(8)
        ]
        gains.extend(
            (
                (data[19] & 15) * (1 if data[18] & 1 else -1),
                (data[19] >> 4) * (1 if data[18] & 128 else -1),
            )
        )
        preset = {1: "pop", 2: "classical", 3: "rock", 5: "jazz", 6: "relax", 7: "game"}
        self.forward_controller_state_updates(
            _NOISE(noise),
            _NOISE_VOLUME(min(data[4], 5)),
            _INPUT(source),
            _USB_TRACK(data[22]),
            _EQ_PRESET(preset.get(data[21])),
            _CUTOFF(data[20]),
            *(key(gain) for key, gain in zip(_EQ_BANDS, gains, strict=True)),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = (
            ControllerButtonSpec(
                "sleep_spa_cycle",
                "Cycle light color",
                lambda c: _features(c).lights_cycle(),
                translation_key="sleep_spa_cycle",
                card=CardPlacement(CardSection.LIGHTING, CardRole.CYCLE),
            ),
            ControllerButtonSpec(
                "sleep_spa_refresh_light",
                "Refresh light",
                lambda c: _features(c)._refresh_light(),
                translation_key="sleep_spa_refresh_light",
                diagnostic=True,
                inspection=True,
            ),
        )
        if not self.j47:
            return buttons
        buttons += (
            ControllerButtonSpec(
                "sleep_spa_reading",
                "Reading",
                lambda c: c.preset_lounge(),
                translation_key="sleep_spa_reading",
                invalidates_position=True,
                card=CARD_PRESETS,
            ),
            ControllerButtonSpec(
                "sleep_spa_refresh_alarm",
                "Refresh alarms",
                lambda c: _features(c)._send((okin_5a.request(0xC0),)),
                translation_key="sleep_spa_refresh_alarm",
                diagnostic=True,
                inspection=True,
            ),
        )
        for name, title in (
            ("zero_g", "Save zero gravity position"),
            ("reading", "Save reading position"),
            ("tv", "Save TV position"),
            ("reset", "Reset saved positions"),
        ):

            async def save(controller: BedController, choice: str = name) -> None:
                await _features(controller).save_position(choice)

            key = f"sleep_spa_save_{name}"
            buttons += (
                ControllerButtonSpec(
                    key,
                    title,
                    save,
                    translation_key=key,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    confirmed_press_fn=save,
                    entity_registry_enabled_default=name != "reset",
                    card=CARD_PRESET_SAVE,
                ),
            )
        if self.normal_massage:
            buttons += (
                ControllerButtonSpec(
                    "sleep_spa_refresh_massage",
                    "Refresh massage",
                    lambda c: _features(c)._send((_features(c)._query(0xB0),)),
                    translation_key="sleep_spa_refresh_massage",
                    diagnostic=True,
                    inspection=True,
                ),
            )
        if self.sonic:
            buttons += self._sonic_buttons()
        return buttons

    def _sonic_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        async def reset_equalizer(controller: BedController) -> None:
            await _features(controller)._send((okin_5a.command(0x35, 0x40),))

        buttons = (
            ControllerButtonSpec(
                "sleep_spa_refresh_sonic",
                "Refresh sonic massage and speaker",
                lambda c: _features(c)._send(app.SONIC_ENTRY),
                translation_key="sleep_spa_refresh_sonic",
                diagnostic=True,
                inspection=True,
            ),
            ControllerButtonSpec(
                "sleep_spa_refresh_speaker",
                "Refresh speaker",
                lambda c: _features(c)._send((okin_5a.request(0xE0),)),
                translation_key="sleep_spa_refresh_speaker",
                diagnostic=True,
                inspection=True,
            ),
            ControllerButtonSpec(
                "sleep_spa_usb",
                "Play USB audio",
                lambda c: _features(c)._play_usb(),
                translation_key="sleep_spa_usb",
                card=CARD_AUDIO,
            ),
            ControllerButtonSpec(
                "sleep_spa_bluetooth",
                "Use Bluetooth audio",
                lambda c: _features(c)._use_bluetooth_input(),
                translation_key="sleep_spa_bluetooth",
                card=CARD_AUDIO,
            ),
            ControllerButtonSpec(
                "sleep_spa_reset_eq",
                "Reset equalizer",
                reset_equalizer,
                translation_key="sleep_spa_reset_eq",
                requires_confirmation=True,
                enforce_confirmation=True,
                confirmed_press_fn=reset_equalizer,
                card=CARD_AUDIO,
            ),
        )
        for key, name, value, role in (
            ("play", "Play or pause audio", 0x1A, CardRole.PLAY_PAUSE),
            ("previous", "Previous track", 0x18, CardRole.PREVIOUS),
            ("next", "Next track", 0x19, CardRole.NEXT),
            (
                "volume_up",
                "Increase speaker volume",
                app.VOLUME_KEYS["volume_up"],
                CardRole.VOLUME_UP,
            ),
            (
                "volume_down",
                "Decrease speaker volume",
                app.VOLUME_KEYS["volume_down"],
                CardRole.VOLUME_DOWN,
            ),
        ):

            async def send(controller: BedController, code: int = value) -> None:
                target = _features(controller)
                await target._released(
                    okin_5a.command(code, 0x40), 1, star=None if code in (0x16, 0x17) else True
                )

            buttons += (
                ControllerButtonSpec(
                    f"sleep_spa_{key}",
                    name,
                    send,
                    translation_key=f"sleep_spa_{key}",
                    card=CardPlacement(CardSection.AUDIO, role),
                    hold=ControllerHoldSpec(control=key, start_delay_ms=100, release_delay_ms=0)
                    if key in app.VOLUME_KEYS
                    else None,
                ),
            )
        return buttons

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.supports_massage:
            return ()
        return (
            ControllerSwitchSpec(
                "sleep_spa_massage",
                "sleep_spa_massage",
                lambda c, enabled: _features(c)._set_massage_power(enabled),
                state_key=MASSAGE_ACTIVE,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.j47:
            return ()
        specs = (
            ControllerSelectSpec(
                "sleep_spa_light_mode",
                "sleep_spa_light_mode",
                _LIGHT_MODE,
                ("palette", "custom"),
                lambda c, v: _features(c)._set_light_mode(v),
                card=CARD_LIGHT_MOOD,
            ),
            ControllerSelectSpec(
                "sleep_spa_light_color",
                "sleep_spa_light_color",
                _LIGHT_COLOR,
                _COLORS,
                lambda c, v: _features(c)._set_color(v),
                card=CARD_LIGHT_MOOD,
            ),
            ControllerSelectSpec(
                "sleep_spa_massage_mode",
                "sleep_spa_massage_mode",
                _MODE,
                tuple(map(str, range(5) if self.sonic else range(1, 7))),
                lambda c, v: _features(c)._set_mode(v),
                card=CARD_MASSAGE,
            ),
        )
        if not self.sonic:
            return specs
        return specs + (
            ControllerSelectSpec(
                "sleep_spa_frequency",
                "sleep_spa_frequency",
                _FREQUENCY,
                ("0", "30", "40", "50"),
                lambda c, v: _features(c)._set_frequency(v),
                card=CARD_MASSAGE,
            ),
            ControllerSelectSpec(
                "sleep_spa_sonic_type",
                "sleep_spa_sonic_type",
                _SONIC_TYPE,
                ("normal", "sonic"),
                lambda c, v: _features(c)._set_sonic_type(v),
                card=CARD_MASSAGE,
            ),
            ControllerSelectSpec(
                "sleep_spa_noise",
                "sleep_spa_noise",
                _NOISE,
                tuple(app.NOISE_KEYS),
                lambda c, v: _features(c)._set_noise(v),
                card=CARD_AUDIO,
            ),
            ControllerSelectSpec(
                "sleep_spa_eq_preset",
                "sleep_spa_eq_preset",
                _EQ_PRESET,
                tuple(app.EQ_PRESET_KEYS),
                lambda c, v: _features(c)._select_eq(v),
                card=CARD_AUDIO,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self.supports_massage:
            return ()
        maximum = 6 if self.sonic else 7
        specs = (
            ControllerNumberSpec(
                "sleep_spa_head",
                "sleep_spa_head",
                _HEAD,
                0,
                maximum,
                1,
                lambda c, v: _features(c)._set_intensity(int(v), foot=False),
                card=CARD_MASSAGE,
            ),
            ControllerNumberSpec(
                "sleep_spa_foot",
                "sleep_spa_foot",
                _FOOT,
                0,
                maximum,
                1,
                lambda c, v: _features(c)._set_intensity(int(v), foot=True),
                card=CARD_MASSAGE,
            ),
        )
        if not self.sonic:
            return specs
        specs += (
            ControllerNumberSpec(
                "sleep_spa_noise_volume",
                "sleep_spa_noise_volume",
                _NOISE_VOLUME,
                0,
                5,
                1,
                lambda c, v: _features(c)._set_noise_volume(int(v)),
                card=CARD_AUDIO,
            ),
            ControllerNumberSpec(
                "sleep_spa_cutoff",
                "sleep_spa_cutoff",
                _CUTOFF,
                80,
                150,
                1,
                lambda c, v: _features(c)._set_cutoff(int(v)),
                native_unit_of_measurement="Hz",
                card=CARD_AUDIO,
            ),
        )
        for index, state in enumerate(_EQ_BANDS, 1):

            async def set_gain(controller: BedController, value: float, band: int = index) -> None:
                await _features(controller)._set_eq_band(band, int(value))

            key = f"sleep_spa_eq_band_{index}"
            specs += (
                ControllerNumberSpec(
                    key,
                    key,
                    state,
                    -15,
                    15,
                    1,
                    set_gain,
                    native_unit_of_measurement="dB",
                    card=CARD_AUDIO,
                ),
            )
        return specs

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.j47:
            return ()
        specs = (
            ControllerStateSensorSpec("sleep_spa_model", "sleep_spa_model", _MODEL, "mdi:bed"),
        )
        if self.sonic:
            specs += (
                ControllerStateSensorSpec(
                    "sleep_spa_input", "sleep_spa_input", _INPUT, "mdi:speaker"
                ),
                ControllerStateSensorSpec(
                    "sleep_spa_usb_track", "sleep_spa_usb_track", _USB_TRACK, "mdi:music"
                ),
            )
        return specs

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        motion = ControllerStateBinarySensorSpec(
            "sleep_spa_moving",
            "sleep_spa_moving",
            MOVING,
            "mdi:bed",
            entity_registry_enabled_default=True,
        )
        if not self.j47:
            return motion, ControllerStateBinarySensorSpec(
                "sleep_spa_light_on",
                "sleep_spa_light_on",
                UNDER_BED_LIGHTS_ON,
                "mdi:lightbulb",
                entity_registry_enabled_default=True,
                card=CARD_LIGHTING,
            )
        return (motion,) + tuple(
            ControllerStateBinarySensorSpec(
                f"sleep_spa_alarm_{n}",
                f"sleep_spa_alarm_{n}",
                enabled,
                "mdi:alarm",
                attribute_keys=(time,),
                entity_registry_enabled_default=True,
            )
            for n, (enabled, time) in enumerate(zip(_ALARM_ENABLED, _ALARM_TIME, strict=True), 1)
        )
