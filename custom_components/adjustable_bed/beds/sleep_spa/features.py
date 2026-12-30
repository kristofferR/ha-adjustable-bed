"""S5000 and S9000 light, massage, speaker and memory controls."""

from __future__ import annotations

from abc import abstractmethod
from collections.abc import Callable, Sequence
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
from ...codec import okin_5a, okin_cb37, okin_nframe
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...profiles import sleep_spa as app
from ...profiles.easy_rest import AlarmStatus, Receiver, status_fields
from ...profiles.easy_rest_feedback import cb37_feedback
from ...state_keys import LIGHT_LEVEL, MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from ..base import BedController
from ..catalog_buttons import confirmed_memory_button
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
from .alarms import advanced_report_fields

if TYPE_CHECKING:
    import asyncio

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator

_REVISION: Final = StateKey[str | None]("sleep_spa_revision")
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
_BOTH: Final = StateKey[int | None]("sleep_spa_both_massage")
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

    receiver: Receiver
    product: str
    platform_name: str
    j47: bool
    f23: bool
    cb37: bool
    acoustic: bool
    sonic: bool
    normal_massage: bool
    star: bool
    model_key = _MODEL
    revision_key = _REVISION

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self.accessory_diagnostics: dict[str, object] = {}
        self._advanced_alarm_records: dict[int, bytes] = {}
        self._reported_alarm_enabled: dict[int, bool] = {}
        self._ordinary_alarm_record: bytes | None = None
        self._sonic_levels: dict[bool, int] = {}
        self._cb37_rgb: tuple[int, int, int] | None = None
        self._cb37_brightness_writes: set[bytes] = set()
        self._cb37_needs_light_refresh = False
        self._light_mode_changing = False
        self._cb37_peripherals: dict[int, tuple[int, ...]] = {}
        self._cb37_alarm_slots: dict[int, AlarmStatus] = {}
        self._audio_reply: asyncio.Future[str | None] | None = None

    @abstractmethod
    async def _send(
        self,
        frames: Sequence[bytes | Callable[[], bytes]],
        *,
        repeat_count: int = 1,
        cancel_event: asyncio.Event | None = None,
        track: bool = True,
        on_submit: Callable[[], None] | None = None,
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
    async def _request_status(
        self, frame: bytes, accepts: Callable[[bytes], bool], error_key: str,
        *, track: bool = False,
    ) -> None: ...

    @abstractmethod
    async def save_position(self, name: str) -> None: ...

    def _reset_accessory_state(self) -> None:
        self._advanced_alarm_records.clear()
        self._reported_alarm_enabled.clear()
        self._ordinary_alarm_record = None
        self._sonic_levels.clear()
        self._cb37_rgb = None
        self._cb37_brightness_writes.clear()
        self._cb37_needs_light_refresh = False
        self._cb37_peripherals.clear()
        self._cb37_alarm_slots.clear()

    @abstractmethod
    def _schedule_light_correction(self, mode: str) -> None: ...

    @property
    @abstractmethod
    def advanced_alarm_layout(self) -> bool: ...

    @property
    @abstractmethod
    def version(self) -> int: ...

    @property
    def supports_lights(self) -> bool:
        return self.receiver.cb25 or self.cb37

    supports_discrete_light_control = supports_lights
    supports_light_state_feedback = supports_lights
    supports_light_level_control = supports_lights

    @property
    def light_level_max(self) -> int:
        return 100 if self.cb37 else 6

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
        return self.receiver.cb25

    supports_memory_programming = supports_memory_presets
    memory_programming_requires_confirmation = supports_memory_presets
    supports_preset_zero_g = supports_memory_presets
    supports_preset_anti_snore = supports_memory_presets
    supports_preset_tv = supports_memory_presets

    @property
    def memory_slot_count(self) -> int:
        return 2 if self.supports_memory_presets else 0

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"program_memory_{slot}" for slot in self.memory_slots_programmed_by_presets)

    async def _set_light_power(self, enabled: bool) -> None:
        with self.sent_state(UNDER_BED_LIGHTS_ON(enabled)):
            if self.cb37:
                await self._send((okin_cb37.light(0, int(enabled)),))
                return
            code = 0x73 if enabled else 0x74
            if self.f23 or self.star:
                frame = okin_5a.command(code)
            else:
                frame = okin_nframe.frame(0x40 if enabled else 0x80, 8)
            await self._released(frame, 1 if self.f23 else 2, star=True if self.f23 else None)

    async def lights_on(self) -> None:
        await self._set_light_power(True)

    async def lights_off(self) -> None:
        await self._set_light_power(False)

    async def lights_cycle(self) -> None:
        if self.cb37:
            await self._send((okin_cb37.LIGHT_CYCLE,), on_submit=self._forget_custom_color)
        else:
            fixed_star = self.f23 or self.star
            await self._released(app.CYCLE.frame(fixed_star), 1 if self.f23 else 2, star=fixed_star)

    async def _rgb_setting(self, code: int, value: int) -> None:
        star = self.f23 or self.star
        builder = okin_5a.extended if star else okin_nframe.extended
        await self._released(builder(code, value), 1, star=star)

    def _forget_custom_color(self) -> None:
        # An old brightness echo can arrive after a palette or cycle command.
        self._cb37_rgb = None
        self._cb37_needs_light_refresh = True
        self.forward_controller_state_update(LIGHT_LEVEL, None)

    def _brightness_frame(self, level: int) -> bytes:
        if self._cb37_rgb is None:
            raise invalid("sleep_spa_light_color_unknown")
        self._cb37_brightness_writes.add(bytes((*self._cb37_rgb, level)))
        return okin_cb37.light(3, 0, self._cb37_rgb, level)

    def _old_brightness_echo(self, data: bytes) -> bool:
        # The receiver does not distinguish a write echo from a query reply.
        # An exact echo cannot establish a different color on this connection.
        return (
            len(data) >= 12 and data[3:5] == b"\x04\x81" and data[6] == 3
            and (data[8], data[9], data[10]) != self._cb37_rgb
            and bytes(data[8:12]) in self._cb37_brightness_writes
        )

    async def set_light_level(self, level: int) -> None:
        if level == 0:
            await self.lights_off()
        elif self.cb37:
            with self.sent_state(LIGHT_LEVEL(level)):
                await self._send((lambda: self._brightness_frame(level),))
        else:
            with self.sent_state(LIGHT_LEVEL(level)):
                await self._rgb_setting(0, level)

    async def _refresh_light(self) -> None:
        if self.cb37:
            query = okin_cb37.QUERY_LIGHT
            if self._cb37_needs_light_refresh:
                await self._request_status(
                    query, lambda data: "rgb" in cb37_feedback(data).get("rgb_light", {}),
                    "sleep_spa_light_color_unknown", track=True,
                )
                return
        else:
            query = okin_5a.request(0xB0) if self.f23 else self._query(0xB0)
        await self._send((query,))

    async def read_light_state(self) -> tuple[StateUpdate, ...]:
        await self._refresh_light()
        return ()

    async def _set_color(self, preset: str) -> None:
        with self.sent_state(_LIGHT_COLOR(preset)):
            index = _COLORS.index(preset)
            if self.cb37:
                await self._send((okin_cb37.light(2, index),), on_submit=self._forget_custom_color)
            else:
                await self._rgb_setting(1, index)

    async def _set_light_mode(self, mode: str) -> None:
        self._light_mode_changing = True
        try:
            with self.sent_state(_LIGHT_MODE(mode)):
                if self.cb37:
                    if mode == "palette":
                        # A layout correction is not a power report.
                        await self._send((okin_cb37.light(0, 1),))
                else:
                    frames = app.rgb_mode_frames(
                        "" if self.f23 else self.platform_name, self.star, mode == "palette",
                    )
                    if len(frames) == 2:
                        await self._released(frames[0], 1, star=True)
                    else:
                        await self._send(frames)
        finally:
            self._light_mode_changing = False

    async def _refresh_massage(self) -> None:
        await self._send((okin_cb37.QUERY_MASSAGE if self.cb37 else self._query(0xB0),))

    async def _refresh_sonic(self) -> None:
        await self._send(app.SONIC_ENTRY if self.acoustic else app.SONIC_STATUS)

    async def _refresh_alarm(self) -> None:
        await self._send((self._alarm_query(),))

    async def _set_massage_power(self, enabled: bool) -> None:
        with self.sent_state(MASSAGE_ACTIVE(enabled)):
            if self.cb37:
                await self._send((okin_cb37.massage(0x40 if enabled else 0x41),))
            elif self.acoustic:
                level = 3 if enabled else 0
                await self._released(okin_5a.extended(0x11, level, level), 2, star=True)
            elif self.sonic:
                await self._set_intensity(3 if enabled else 0, foot=None)
            else:
                await self._released(app.MASSAGE_POWER[enabled].frame(self.star), 2)

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in (0, 10, 20, 30):
            raise self.not_supported("massage timer")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            if self.cb37 and minutes:
                await self._send((okin_cb37.massage(0x48 + minutes // 10),))
            elif self.sonic:
                await self._released(okin_5a.extended(0x0B, minutes // 10), 2, star=True)
            elif minutes:
                await self._normal_setting(7, minutes // 10)
            else:
                await self._set_massage_power(False)

    async def _normal_setting(self, code: int, value: int) -> None:
        builder = okin_5a.extended if self.star else okin_nframe.extended
        await self._released(builder(code, value), 1)

    async def _set_intensity(self, value: int, *, foot: bool | None) -> None:
        state = _BOTH if foot is None else _FOOT if foot else _HEAD
        with self.sent_state(state(value)):
            if self.cb37:
                code = (0x54 if foot else 0x50) + (value - 1 if value else 3)
                await self._send((okin_cb37.massage(code),))
            elif self.acoustic:
                code = 0x11 if foot is None else 0x10 if foot else 0x0F
                args = (value, value) if foot is None else (value,)
                await self._released(okin_5a.extended(code, *args), 2, star=True)
            elif self.sonic:
                await self._step_sonic_intensity(value, foot=foot)
            else:
                await self._normal_setting(4 if foot else 3, value + 1 if value else 0)

    async def _step_sonic_intensity(self, value: int, *, foot: bool | None) -> None:
        zones = (False, True) if foot is None else (foot,)
        if any(zone not in self._sonic_levels for zone in zones):
            await self._request_status(
                app.SONIC_STATUS[0],
                lambda data: data.startswith(b"\xa5\x0b") and len(data) >= 20,
                "sleep_spa_sonic_level_unknown",
            )
        levels = self._sonic_levels.copy()
        cancel = self._coordinator.cancel_command
        generation = self._coordinator.connection_generation
        changed = False
        try:
            for zone in zones:
                difference = app.sonic_bucket(value) - app.sonic_bucket(levels[zone])
                code = 0x60 + 2 * int(zone) + int(difference < 0)
                for _ in range(abs(difference)):
                    if cancel.is_set():
                        return
                    changed = True
                    await self._released(okin_5a.command(code), 1, star=True)
        finally:
            if changed and generation == self._coordinator.connection_generation:
                # Reports received partway through a step list may be stale by its end.
                self._sonic_levels.clear()

    async def _set_mode(self, option: str) -> None:
        mode = int(option)
        with self.sent_state(_MODE(option)):
            if self.cb37:
                await self._send((okin_cb37.massage(0x41 + mode),))
            elif self.sonic:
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
                        MASSAGE_TIMER_MINUTES((seconds + 59) // 60),
                        _MODE(str(parsed[f"{prefix}_mode"])),
                        _HEAD(head),
                        _FOOT(foot),
                    )
            self._observe_light_mode(data[15] >> 4)
            if self.sonic:
                head, foot = parsed["sonic_head_level"], parsed["sonic_foot_level"]
                if isinstance(head, int) and isinstance(foot, int):
                    self._sonic_levels = {False: head, True: foot}
                    self.forward_controller_state_update(_BOTH, head if head == foot else None)
                self.forward_controller_state_updates(
                    _FREQUENCY(str(parsed["sonic_frequency"])),
                    _SONIC_TYPE("sonic" if parsed["sonic_massage_type"] else "normal"),
                )
        elif data.startswith(b"\xa5\x0c"):
            self._receive_alarm(data)
        elif self.acoustic and len(data) >= 23 and data.startswith(b"\xa5\x0e"):
            self._audio_report(data)
        elif self.receiver == Receiver.KNEADING and len(data) >= 8 and data.startswith(b"\xa5\x0f"):
            self.accessory_diagnostics["kneading"] = {
                "head": data[3] == 1, "foot": data[4] == 1,
                "intensity": min(data[5], 2), "time_seconds": int.from_bytes(data[6:8], "big"),
            }

    def _observe_light_mode(self, mode: int) -> None:
        if self._light_mode_changing:
            return
        if self.product == "s5000" and mode == 1:
            self._schedule_light_correction("palette")
        elif self.product != "s5000" and mode == 0 and not self.cb37:
            self._schedule_light_correction("custom")

    def _alarm_query(self) -> bytes:
        return okin_5a.request(0xC0) if self.advanced_alarm_layout else self._query(0xC0)

    def _publish_alarm(self, index: int, enabled: bool, hour: int, minute: int) -> None:
        if index in (0, 1):
            self._reported_alarm_enabled[index] = enabled
            self.forward_controller_state_updates(
                _ALARM_ENABLED[index](enabled),
                _ALARM_TIME[index](f"{hour:02d}:{minute:02d}"),
            )

    def _receive_alarm(self, data: bytes) -> None:
        if self.receiver in (Receiver.CB254202, Receiver.CB25_STAR) and len(data) >= 17:
            self._ordinary_alarm_record = data[4:8]
            self.accessory_diagnostics["ordinary_alarm"] = data[4:8].hex()
            if not self.advanced_alarm_layout:
                for index, start in enumerate((4, 11) if self.star else (4,)):
                    self._publish_alarm(index, data[start + 5] != 0, data[start + 2], data[start + 3])
        advanced_decoder = self.f23 or self.receiver == Receiver.CB254202 and 150 <= self.version < 200
        if len(data) < 25 or not advanced_decoder:
            return
        for index, start in enumerate((3, 14)):
            self._advanced_alarm_records[index] = advanced_report_fields(data[start:start + 9])
            if self.advanced_alarm_layout:
                self._publish_alarm(index, data[start + 10] != 0, data[start + 7], data[start + 8])
        self.accessory_diagnostics["alarm_fields"] = tuple(self._advanced_alarm_records.values())

    def _receive_cb24(self, data: bytes) -> None:
        status = status_fields(data)
        if "under_bed_light_on" in status:
            self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, status["under_bed_light_on"])
        if "massage" in status:
            massage = status["massage"]
            self.accessory_diagnostics["massage"] = massage
            self.forward_controller_state_updates(
                MASSAGE_ACTIVE(massage["timer_index"] != 0),
                MASSAGE_TIMER_MINUTES(10 * massage["timer_index"]),
                _HEAD(massage["head_intensity"]),
                _FOOT(massage["foot_intensity"]),
            )
        if "alarm" in status:
            alarm = status["alarm"]
            self._publish_alarm(0, alarm["enabled"], alarm["hour"], alarm["minute"])
            self.accessory_diagnostics["alarm"] = alarm

    def _accept_cb37_config(self, data: bytes, page: int) -> None:
        if page <= 1:
            self.accessory_diagnostics["configuration"] = cb37_feedback(data).get("configuration_pages")
            return
        end = 9 + 2 * data[8]
        if len(data) >= end:
            peripherals = tuple(int.from_bytes(data[index:index + 2], "little") for index in range(9, end, 2))
            self._cb37_peripherals[page] = peripherals
            self.accessory_diagnostics["peripherals"] = sorted({
                device for devices in self._cb37_peripherals.values() for device in devices
            })

    def _apply_cb37_report(self, data: bytes, *, requested: bool = False) -> None:
        status = cb37_feedback(data)
        if "software_version" in status:
            self.accessory_diagnostics["software_version_reply"] = data[3:19].decode("latin-1").strip()
            version = data[5:19].decode("latin-1").strip("\x00 \t\r\n")
            self.forward_controller_state_update(_REVISION, version)
        if light := status.get("rgb_light"):
            if data[6] == 3 and self._cb37_needs_light_refresh and not requested:
                return
            mode = light["mode"]
            self._observe_light_mode(int(mode == 1))
            if data[6] == 0:
                self.forward_controller_state_update(UNDER_BED_LIGHTS_ON, light["on"] is True)
            if isinstance(color := light.get("color_index"), int):
                self._cb37_rgb = None
                self.forward_controller_state_update(
                    _LIGHT_COLOR, _COLORS[color] if 0 <= color < len(_COLORS) else None,
                )
            if data[6] == 3:
                self._cb37_needs_light_refresh = False
                self._cb37_rgb = (data[8], data[9], data[10])
                self.forward_controller_state_update(LIGHT_LEVEL, data[11])
        if "massage_on" in status:
            self.forward_controller_state_update(MASSAGE_ACTIVE, status["massage_on"])
        for index, alarm in status.get("alarm_slots", {}).items():
            self._publish_alarm(index, alarm["enabled"], alarm["hour"], alarm["minute"])
            self._cb37_alarm_slots[index] = alarm
            self.accessory_diagnostics["alarms"] = dict(self._cb37_alarm_slots)
        if "memory_confirmed_code" in status:
            self.accessory_diagnostics["memory_confirmed"] = status["memory_confirmed_code"]
        elif len(data) >= 7 and data[3:5] in (b"\x01\x04", b"\x01\x05"):
            self.accessory_diagnostics["memory_result"] = (data[4], data[6])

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
        if not self.supports_lights:
            return ()
        if self.receiver.cb25:
            buttons += (
                *(confirmed_memory_button(slot) for slot in sorted(self.memory_slots_programmed_by_presets)),
                ControllerButtonSpec(
                    "sleep_spa_reading",
                    "Reading",
                    lambda c: c.preset_lounge(),
                    translation_key="sleep_spa_reading",
                    invalidates_position=True,
                    card=CARD_PRESETS,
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
                        key, title, save, translation_key=key,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        confirmed_press_fn=save,
                        entity_registry_enabled_default=name != "reset",
                        card=CARD_PRESET_SAVE,
                    ),
                )
        if self.advanced_alarm_layout or self.receiver == Receiver.CB254202 and self.product != "s9000ai":
            buttons += (
                ControllerButtonSpec(
                    "sleep_spa_refresh_alarm", "Refresh alarms",
                    lambda c: _features(c)._refresh_alarm(),
                    translation_key="sleep_spa_refresh_alarm", diagnostic=True, inspection=True,
                ),
            )
        if self.normal_massage:
            buttons += (
                ControllerButtonSpec(
                    "sleep_spa_refresh_massage",
                    "Refresh massage",
                    lambda c: _features(c)._refresh_massage(),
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
                lambda c: _features(c)._refresh_sonic(),
                translation_key="sleep_spa_refresh_sonic",
                diagnostic=True,
                inspection=True,
            ),
        )
        if not self.acoustic:
            return buttons
        buttons += (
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
                await target._released(okin_5a.command(code, 0x40), 1)

            buttons += (
                ControllerButtonSpec(
                    f"sleep_spa_{key}",
                    name,
                    send,
                    translation_key=f"sleep_spa_{key}",
                    card=CardPlacement(CardSection.AUDIO, role),
                    hold=ControllerHoldSpec(control=key, start_delay_ms=100, release_delay_ms=0),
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
        if not self.supports_lights:
            return ()
        specs = (
            ControllerSelectSpec(
                "sleep_spa_light_color", "sleep_spa_light_color", _LIGHT_COLOR, _COLORS,
                lambda c, v: _features(c)._set_color(v), card=CARD_LIGHT_MOOD,
            ),
        )
        if not self.cb37:
            specs += (
                ControllerSelectSpec(
                    "sleep_spa_light_mode", "sleep_spa_light_mode", _LIGHT_MODE, ("palette", "custom"),
                    lambda c, v: _features(c)._set_light_mode(v), card=CARD_LIGHT_MOOD,
                ),
            )
        if self.supports_massage:
            modes = range(5) if self.sonic else range(1, 5 if self.cb37 else 7)
            specs += (
                ControllerSelectSpec(
                    "sleep_spa_massage_mode", "sleep_spa_massage_mode", _MODE, tuple(map(str, modes)),
                    lambda c, v: _features(c)._set_mode(v), card=CARD_MASSAGE,
                ),
            )
        if not self.sonic:
            return specs
        specs += (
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
        )
        if not self.acoustic:
            return specs
        return specs + (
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
        maximum = 3 if self.cb37 else 6 if self.sonic else 7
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
                "sleep_spa_both", "sleep_spa_both", _BOTH, 0, maximum, 1,
                lambda c, v: _features(c)._set_intensity(int(v), foot=None), card=CARD_MASSAGE,
            ),
        )
        if not self.acoustic:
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
        specs = ()
        if self.j47:
            specs += (ControllerStateSensorSpec("sleep_spa_model", "sleep_spa_model", _MODEL, "mdi:bed"),)
        if self.cb37 or self.receiver == Receiver.ELEVATE:
            specs += (ControllerStateSensorSpec("sleep_spa_revision", "sleep_spa_revision", _REVISION, "mdi:information"),)
        if self.receiver == Receiver.DOT:
            specs += (
                ControllerStateSensorSpec(
                    "sleep_spa_reported_head_massage", "sleep_spa_head", _HEAD, "mdi:vibrate",
                ),
                ControllerStateSensorSpec(
                    "sleep_spa_reported_foot_massage", "sleep_spa_foot", _FOOT, "mdi:vibrate",
                ),
                ControllerStateSensorSpec(
                    "sleep_spa_massage_remaining", "sleep_spa_massage_remaining",
                    MASSAGE_TIMER_MINUTES, "mdi:timer-outline", native_unit_of_measurement="min",
                    entity_registry_enabled_default=True,
                ),
            )
        if self.acoustic:
            specs += (
                ControllerStateSensorSpec("sleep_spa_input", "sleep_spa_input", _INPUT, "mdi:speaker"),
                ControllerStateSensorSpec("sleep_spa_usb_track", "sleep_spa_usb_track", _USB_TRACK, "mdi:music"),
            )
        return specs

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        specs = ()
        if self.receiver.cb25:
            specs += (ControllerStateBinarySensorSpec(
                "sleep_spa_moving", "sleep_spa_moving", MOVING, "mdi:bed",
                entity_registry_enabled_default=True,
            ),)
        if self.receiver in (Receiver.DOT, Receiver.CB25_STAR):
            specs += (ControllerStateBinarySensorSpec(
                "sleep_spa_light_on", "sleep_spa_light_on", UNDER_BED_LIGHTS_ON, "mdi:lightbulb",
                entity_registry_enabled_default=True, card=CARD_LIGHTING,
            ),)
        if self.receiver in (Receiver.DOT, Receiver.CB37) and not self.supports_massage:
            specs += (ControllerStateBinarySensorSpec(
                "sleep_spa_massage_active", "sleep_spa_massage_active", MASSAGE_ACTIVE, "mdi:vibrate",
                entity_registry_enabled_default=True,
            ),)
        if self.receiver == Receiver.ELEVATE:
            return specs
        slots = 1 if self.receiver == Receiver.DOT else 2
        return specs + tuple(
            ControllerStateBinarySensorSpec(
                f"sleep_spa_alarm_{index + 1}", f"sleep_spa_alarm_{index + 1}",
                _ALARM_ENABLED[index], "mdi:alarm", attribute_keys=(_ALARM_TIME[index],),
                entity_registry_enabled_default=True,
            )
            for index in range(slots)
        )
