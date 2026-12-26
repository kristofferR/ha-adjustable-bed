"""SleepSpa S9000AI / SLEEPSTAR controller.

The SleepSpa app does not treat ``SLEEPSTAR`` as a normal CB25 controller.
It creates a CB37 sleep-monitor session over Nordic UART and tunnels StarCode
bed actions inside an ``AA 00 00 09 02`` transparent-transmission envelope.
The StarCode frames come from ``codec/okin_5a.py``.

Static behavior was recovered from SleepSpa 1.3.7
(``com.dot.bedding.sleepspa.sleep_spa``). Physical hardware validation remains
deferred, so the app's generic Part 4/Part 5 actuator labels are preserved.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import Callable
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..card import CARD_AUDIO, CARD_LIGHT_MOOD, CARD_MASSAGE, CARD_PRESET_SAVE, CARD_UTILITY
from ..codec import okin_5a as star
from ..codec.ff_frame import with_crc
from ..command_scheduler import Delivery, delivered, recheck_next_frame
from ..const import (
    NORDIC_UART_READ_CHAR_UUID,
    NORDIC_UART_WRITE_CHAR_UUID,
    SLEEPSTAR_DUAL_SUBTYPE,
    SLEEPSTAR_MANUFACTURER_ID,
    SLEEPSTAR_SINGLE_SUBTYPE,
)
from ..controller_state import StateKey, StateUpdate
from ..errors import invalid
from ..state_keys import (
    LIGHT_LEVEL,
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from .base import BedController, require_controller
from .builder import BuildContext
from .catalog_buttons import Kind, catalog_button, save_button
from .entity_specs import (
    POSITION_AXIS_ICONS,
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from .running_position import RunningPosition

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

_SENDER_CADENCE_SECONDS = 0.1
_CONFIG_RETRY_SECONDS = 12.0
_DUPLICATE_NOTIFICATION_SECONDS = 0.2
_PRESET_REPEAT_COUNT = 3
# Saves and the memory reset repeat 55 times (the app's sendRepeatData count).
_MEMORY_STORE_REPEAT_COUNT = 55
# The light page's seven swatches send palette indices 1-7: white, red,
# orange, yellow, green, blue and purple.
LIGHT_COLORS: Final = tuple(str(index) for index in range(1, 8))
# The sonic massage frequency slider's 30, 40 and 50 Hz stops and their values.
# Its first stop sends the massage timer off, which the timer already offers.
MASSAGE_FREQUENCIES: Final = {"30": 5, "40": 9, "50": 13}
# The noise page's NoiseType: none stops it (playNoise index 0, key 0x4023),
# then white, pink and brown noise (0x4020-0x4022).
NOISE_SOUNDS: Final = {
    "off": 0x03104023,
    "white": 0x03104020,
    "pink": 0x03104021,
    "brown": 0x03104022,
}
# The noise page's minus and plus buttons step its volume from 1 to 5.
NOISE_VOLUME_MAX: Final = 5
# The equalizer page's PresetEQMode 1-6 and their keys.
SOUND_PRESETS: Final = {
    "classical": 0x03104033,
    "jazz": 0x0310403A,
    "pop": 0x03104032,
    "rock": 0x03104034,
    "relax": 0x0310403B,
    "game": 0x0310403C,
}


# The alarm page's two advanced alarms: slot 1 is the sleep alarm (list index
# 0, ``5A 15``) and slot 2 the wake-up alarm (index 1, ``5A 16``).
ALARM_SLOT_CODES: Final = {1: 0x15, 2: 0x16}
# The S9000 page's positions: none, anti-snore and flat.
ALARM_WAKE_ACTION_CODES: Final = {"none": 99, "anti_snore": 4, "flat": 0}
ALARM_DURATION_CODES: Final = {10: 1, 20: 2, 30: 3}
_ALARM_NONE: Final = 99
# The S9000 page repeats every day and wakes with the normal massage off.
_ALARM_EVERY_DAY: Final = 0xFF
_ALARM_MASSAGE_OFF: Final = 0
_ALARM_LIGHT_WHITE: Final = 1
_ALARM_LIGHT_OFF: Final = 0
# The alarm report's nine fields per slot start here; the on flag is ten later.
_ALARM_REPORT_STARTS: Final = (3, 14)
_ALARM_REPORT_LENGTH: Final = 25
# Home Assistant's wait for the alarm report before changing an alarm.
_ALARM_REPORT_WAIT_SECONDS: Final = 2.0


def _reported_alarm_fields(raw: bytes) -> bytes:
    """Re-encode a reported alarm as the app does before turning it off."""
    repeat, preset, light, sonic, music, massage, duration, hour, minute = raw
    return bytes(
        (
            repeat,
            preset if preset <= 6 else _ALARM_NONE,
            light if light <= 7 else _ALARM_NONE,
            sonic if 1 <= sonic <= 6 else _ALARM_NONE,
            music,
            massage if massage <= 3 else _ALARM_NONE,
            duration if duration in (2, 3) else 1,
            hour,
            minute,
        )
    )


# Turning off an alarm the app has no report for sends its default state.
_DEFAULT_ALARM_FIELDS: Final = bytes(
    (0, _ALARM_NONE, _ALARM_NONE, _ALARM_NONE, _ALARM_NONE, _ALARM_NONE, 1, 0, 0)
)


def _as_local_datetime(now: datetime) -> datetime:
    """Localize naive values while preserving an explicit local timezone."""
    return now.astimezone() if now.tzinfo is None else now


def wrap_control_box(payload: bytes) -> bytes:
    """Wrap a StarCode payload for the SLEEPSTAR control-box route."""
    if len(payload) > 0xFF:
        raise ValueError("SLEEPSTAR control-box payload is too long")
    return bytes([0xAA, 0x00, 0x00, 0x09, 0x02, len(payload)]) + payload


def wrap_environment(payload: bytes) -> bytes:
    """Wrap a MODBUS payload for the SLEEPSTAR environment route."""
    if len(payload) > 0xFF:
        raise ValueError("SLEEPSTAR environment payload is too long")
    return bytes([0xAA, 0x00, 0x00, 0x09, 0x03, len(payload)]) + payload


def build_cb37_config_query(page: int) -> bytes:
    """Build the CB37 control-box configuration page query."""
    if not 1 <= page <= 8:
        raise ValueError("Choose a settings page from 1 to 8")
    return bytes([0x2A, 0, 0, 5, 0x81, 9, page, 0xFF, 0xFF, 0, 0, 0x22, 0x25, 0x12, 0x4B])


def build_cb37_time(now: datetime) -> bytes:
    """Build the unwrapped CB37 date/time calibration frame."""
    local = _as_local_datetime(now)
    offset = local.utcoffset()
    timezone_hours = int(offset.total_seconds() / 3600) if offset is not None else 0
    return bytes(
        [
            0xAA,
            0,
            0,
            3,
            1,
            8,
            (local.year - 2000) & 0xFF,
            local.month,
            local.day,
            local.isoweekday(),
            local.hour,
            local.minute,
            local.second,
            timezone_hours & 0xFF,
        ]
    )


def build_wrapped_star_time(now: datetime) -> bytes:
    """Build the demo device's StarCode clock. The app subtracts 2000 from the year twice."""
    local = _as_local_datetime(now)
    fields = (local.month, local.day, local.isoweekday(), local.hour, local.minute, local.second)
    return wrap_control_box(star.clock(((local.year - 4000) & 0xFF, *fields)))


def build_sleep_query_config() -> bytes:
    """Build the sleep-monitor configuration query."""
    return bytes.fromhex("2A0000078100")


def build_sensor_version_query() -> bytes:
    """Build the sleep-sensor firmware-version query."""
    return bytes.fromhex("2A0000088100")


def build_environment_duration_query() -> bytes:
    """Build the environment-sensor working-duration query."""
    return bytes.fromhex("2A000009810101")


def build_anti_snore_config(*, enabled: bool, sensitivity: int, motor: int, duration: int) -> bytes:
    """Build the app's anti-snore configuration frame."""
    return bytes(
        [
            0xAA,
            0,
            0,
            7,
            1,
            8,
            sensitivity & 0xFF,
            duration & 0xFF,
            int(enabled),
            motor & 0xFF,
            0,
            0,
            0,
            0,
        ]
    )


def build_sleep_zone_config(*, zone_type: int, left: int, right: int) -> bytes:
    """Build the app's sleep-zone configuration frame."""
    return bytes([0xAA, 0, 0, 7, 4, 3, right & 0xFF, zone_type & 0xFF, left & 0xFF])


def build_monthly_report_query(*, side: int, year: int, month: int) -> bytes:
    """Build a left (0) or right (1) monthly sleep-report query."""
    if side not in (0, 1):
        raise ValueError("Sleep report side must be 0 (left) or 1 (right)")
    return bytes([0x2A, 0, 0, 7, 0x86 if side == 0 else 0x87, 2, year - 2000, month])


def build_daily_report_query(*, side: int, year: int, month: int, day: int) -> bytes:
    """Build a left (0) or right (1) daily sleep-report query."""
    if side not in (0, 1):
        raise ValueError("Sleep report side must be 0 (left) or 1 (right)")
    return bytes([0x2A, 0, 0, 7, 0x84 if side == 0 else 0x85, 3, year - 2000, month, day])


def build_environment_address_query() -> bytes:
    """Build the broadcast query for the environment-sensor MODBUS address."""
    return wrap_environment(with_crc(bytes.fromhex("000200000001")))


def build_environment_register_query(address: int) -> bytes:
    """Build the seven-register environment query for a discovered address."""
    return wrap_environment(with_crc(bytes([address & 0xFF, 3, 0, 2, 0, 7])))


VARIANT: Final = StateKey[str]("sleepstar_variant")
CONFIG_LOADED: Final = StateKey[bool]("sleepstar_config_loaded")
CONFIG_BITMAP: Final = StateKey[int]("sleepstar_config_bitmap")
CONFIG_PAGES: Final = StateKey[list[int]]("sleepstar_config_pages")
MOTOR_MASK: Final = StateKey[int]("sleepstar_motor_mask")
MOTOR_TYPE_MASK: Final = StateKey[int]("sleepstar_motor_type_mask")
SOFT_START_MASK: Final = StateKey[int]("sleepstar_soft_start_mask")
PERIPHERAL_INFO: Final = StateKey[list[int]]("sleepstar_peripheral_info")
PART6_POSITION: Final = StateKey[int]("sleepstar_part6_position")
POSITIONS: Final = StateKey[dict[str, int]]("sleepstar_positions")
# The commanded light color and massage frequency; the bed reports neither here.
LIGHT_COLOR: Final = StateKey[str | None]("sleepstar_light_color")
MASSAGE_FREQUENCY: Final = StateKey[str | None]("sleepstar_massage_frequency")
# The commanded noise sound, noise volume, sound preset, sonic mode and USB
# playback. The bed's 0x0B sonic and 0x0E sound reports are kept as raw state only.
NOISE_SOUND: Final = StateKey[str | None]("sleepstar_noise_sound")
NOISE_VOLUME: Final = StateKey[int | None]("sleepstar_noise_volume")
SOUND_PRESET: Final = StateKey[str | None]("sleepstar_sound_preset")
SONIC_MODE: Final = StateKey[str | None]("sleepstar_sonic_mode")
USB_MUSIC: Final = StateKey[bool | None]("sleepstar_usb_music")
# The two advanced alarms the bed reported: on, time and wake position.
_ALARM_NAMES: Final = {1: "sleep", 2: "wake_up"}
ALARM_ON: Final = {
    slot: StateKey[bool | None](f"sleepstar_{name}_alarm") for slot, name in _ALARM_NAMES.items()
}
ALARM_TIME: Final = {
    slot: StateKey[str | None](f"sleepstar_{name}_alarm_time")
    for slot, name in _ALARM_NAMES.items()
}
ALARM_WAKE_ACTION: Final = {
    slot: StateKey[str | None](f"sleepstar_{name}_alarm_wake_action")
    for slot, name in _ALARM_NAMES.items()
}


def _response_key(family: str) -> StateKey[str]:
    """The last raw response of one protocol family, as hex."""
    return StateKey[str](f"sleepstar_{family}_response")


def resolve_sleepstar_variant(manufacturer_data: dict[int, bytes] | None) -> str:
    """Resolve the app's single/dual class, including its dual fallback."""
    payload = (manufacturer_data or {}).get(SLEEPSTAR_MANUFACTURER_ID, b"")
    if len(payload) >= 7 and payload[6] == SLEEPSTAR_SINGLE_SUBTYPE:
        return "single"
    if len(payload) >= 7 and payload[6] == SLEEPSTAR_DUAL_SUBTYPE:
        return "dual"
    return "dual_fallback"


class SleepStarCommands:
    """Final SLEEPSTAR packets for integration-facing bed actions."""

    STOP = wrap_control_box(star.normal(0x0310300F))
    INTERRUPT = wrap_control_box(star.position_target(7, 0))

    HEAD_UP = wrap_control_box(star.normal(0x03103000))
    HEAD_DOWN = wrap_control_box(star.normal(0x03103001))
    FEET_UP = wrap_control_box(star.normal(0x03103002))
    FEET_DOWN = wrap_control_box(star.normal(0x03103003))
    LUMBAR_UP = wrap_control_box(star.normal(0x03103004))
    LUMBAR_DOWN = wrap_control_box(star.normal(0x03103005))
    PART4_UP = wrap_control_box(star.normal(0x03103008))
    PART4_DOWN = wrap_control_box(star.normal(0x03103009))
    PART5_UP = wrap_control_box(star.normal(0x0310300A))
    PART5_DOWN = wrap_control_box(star.normal(0x0310300B))
    HEAD_FEET_UP = wrap_control_box(star.normal(0x0310300C))
    HEAD_FEET_DOWN = wrap_control_box(star.normal(0x0310300D))

    PRESET_FLAT = wrap_control_box(star.normal(0x03103010))
    PRESET_TV = wrap_control_box(star.normal(0x03103011))
    PRESET_ZERO_G = wrap_control_box(star.normal(0x03103013))
    PRESET_ANTI_SNORE = wrap_control_box(star.normal(0x03103016))
    PRESET_LOUNGE = wrap_control_box(star.normal(0x03103017))
    PRESET_MEMORY_1 = wrap_control_box(star.normal(0x0310301A))
    PRESET_MEMORY_2 = wrap_control_box(star.normal(0x0310301B))
    MEMORY_PRESETS = (PRESET_MEMORY_1, PRESET_MEMORY_2)

    STORE_MEMORY_1 = wrap_control_box(star.normal(0x03103094))
    STORE_MEMORY_2 = wrap_control_box(star.normal(0x03103095))
    MEMORY_STORE = (STORE_MEMORY_1, STORE_MEMORY_2)
    # Flat held with TV, ZG or Reading (the lounge recall) saves that preset;
    # Reading held with ZG resets the saved positions.
    STORE_TV = wrap_control_box(star.normal(0x03103092))
    STORE_ZERO_G = wrap_control_box(star.normal(0x03103090))
    STORE_LOUNGE = wrap_control_box(star.normal(0x03103091))
    PRESET_STORE = {"tv": STORE_TV, "zero_g": STORE_ZERO_G, "lounge": STORE_LOUNGE}
    RESET_MEMORY = wrap_control_box(star.normal(0x03103096))

    # Sonic massage type: normal massage (0) or acoustic music playback (1).
    SONIC_MODES = {
        "massage": wrap_control_box(star.normal(0x03104012)),
        "music": wrap_control_box(star.normal(0x03104013)),
    }

    LIGHT_ON = wrap_control_box(star.normal(0x03103073))
    LIGHT_OFF = wrap_control_box(star.normal(0x03103074))
    LIGHT_COLOR_MODE = wrap_control_box(star.normal(0x0310308A))

    QUERY_LIGHT = wrap_control_box(star.request(0xB0))
    QUERY_MOTORS = wrap_control_box(star.request(0xD0))
    # queryAdvancedAlarmState, answered by the 0x0C alarm report.
    QUERY_ALARMS = wrap_control_box(star.request(0xC0))


class SleepStarController(RunningPosition):
    """Controller for SleepSpa S9000AI ``SLEEPSTAR`` devices."""

    # The wrapper adds eight bytes. A wrapped state query is shorter than a key.
    shortest_key = 13
    position_frames = frozenset(
        {
            SleepStarCommands.PRESET_FLAT,
            SleepStarCommands.PRESET_TV,
            SleepStarCommands.PRESET_ZERO_G,
            SleepStarCommands.PRESET_ANTI_SNORE,
            SleepStarCommands.PRESET_LOUNGE,
            *SleepStarCommands.MEMORY_PRESETS,
            *(
                wrap_control_box(star.position_target(zone, target))
                for zone in range(5)
                for target in range(101)
            ),
        }
    )
    motor_frames = frozenset(
        {
            SleepStarCommands.HEAD_UP,
            SleepStarCommands.HEAD_DOWN,
            SleepStarCommands.FEET_UP,
            SleepStarCommands.FEET_DOWN,
            SleepStarCommands.LUMBAR_UP,
            SleepStarCommands.LUMBAR_DOWN,
            SleepStarCommands.PART4_UP,
            SleepStarCommands.PART4_DOWN,
            SleepStarCommands.PART5_UP,
            SleepStarCommands.PART5_DOWN,
            SleepStarCommands.HEAD_FEET_UP,
            SleepStarCommands.HEAD_FEET_DOWN,
        }
    )

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        manufacturer_data: dict[int, bytes] | None = None,
    ) -> None:
        """Initialize SLEEPSTAR session, capability, and state caches."""
        super().__init__(coordinator)
        self.sleep_monitor_variant = resolve_sleepstar_variant(manufacturer_data)
        self._session_lock = asyncio.Lock()
        self._sender_lock = asyncio.Lock()
        self._session_initialized = False
        self._notify_started = False
        self._background_tasks: set[asyncio.Task[Any]] = set()
        self._config_retry_task: asyncio.Task[None] | None = None
        self._config_pages_task: asyncio.Task[Any] | None = None
        self._config_bitmap: int | None = None
        self._config_pages: dict[int, bytes] = {}
        self._received_config_pages: set[int] = set()
        self._config_loaded = False
        self._motor_mask: int | None = None
        self._motor_type_mask: int | None = None
        self._soft_start_mask: int | None = None
        self._peripheral_info: tuple[int, int] | None = None
        self._positions: dict[str, float] = {}
        self._last_notification: bytes | None = None
        self._last_notification_time = 0.0
        self._massage_mode = -1
        # Each slot's reported fields, for its off frame, and whether it is on.
        self._alarms: dict[int, tuple[bytes, bool]] = {}
        # Set once this session's bed reported its alarms.
        self._alarm_report = asyncio.Event()
        # Sonic levels and timer are tracked from this session's commands.
        self.forward_controller_state_updates(
            *(massage_intensity(zone)(0) for zone in ("head", "foot", "all")),
            MASSAGE_TIMER_MINUTES(0),
        )
        self._light_level = 0

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the Nordic UART TX characteristic."""
        return NORDIC_UART_WRITE_CHAR_UUID

    @property
    def requires_notification_channel(self) -> bool:
        """Return True because CB37 startup and state require RX notifications."""
        return True

    @property
    def supports_direct_position_control(self) -> bool:
        """Return True for the five app-addressable position zones."""
        return True

    @property
    def allow_position_polling_during_commands(self) -> bool:
        """Disable polling while commands share the serialized CB37 sender."""
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        """Return True for the Zero-G preset."""
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        """Return True for the anti-snore preset."""
        return True

    @property
    def supports_preset_tv(self) -> bool:
        """Return True for the TV preset."""
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        """Return True for the lounge preset."""
        return True

    @property
    def supports_preset_both_up(self) -> bool:
        """Return True for the combined head-and-feet movement."""
        return True

    @property
    def supports_memory_presets(self) -> bool:
        """Return True for the two app-visible memory recalls."""
        return True

    @property
    def memory_slot_count(self) -> int:
        """Return the two app-visible programmable memory slots."""
        return 2

    @property
    def supports_memory_programming(self) -> bool:
        """Return True for the proven memory-store commands."""
        return True

    @property
    def supports_lights(self) -> bool:
        """Return True for RGB light control."""
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        """Return True for separate light-on and light-off packets."""
        return True

    @property
    def supports_light_level_control(self) -> bool:
        """Return True for direct brightness control."""
        return True

    @property
    def light_level_max(self) -> int:
        """Return the app-proven maximum brightness level."""
        return 6

    @property
    def auto_enable_massage(self) -> bool:
        """Expose sonic controls without the legacy manual feature toggle."""
        return True

    @property
    def supports_massage(self) -> bool:
        """Return True for S9000AI sonic massage."""
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        """Return True for direct sonic intensity control."""
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        """Return the head, foot, and combined sonic zones."""
        return ["head", "foot", "all"]

    @property
    def massage_intensity_max(self) -> int:
        """Return the app-proven maximum sonic intensity."""
        return 6

    @property
    def supports_massage_timer(self) -> bool:
        """Return True for direct sonic timer selection."""
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        """Return the app's timer durations in minutes."""
        return [10, 20, 30]

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """Expose a percentage slider per motor that reports a position.

        Unlike other controllers this tracks motor_control_specs directly: the
        app-addressable motor list is the same set SLEEPSTAR reports positions
        for, including the unproven Part4/Part5 axes.
        """
        return tuple(
            PositionNumberSpec(
                key=f"{spec.key}_position",
                translation_key=f"{spec.translation_key}_position",
                position_key=spec.position_key,
                icon=POSITION_AXIS_ICONS.get(spec.key, "mdi:bed-outline"),
                native_max_value=float(spec.max_angle),
                native_unit_of_measurement=POSITION_UNIT_PERCENT,
                open_fn=spec.open_fn,
                close_fn=spec.close_fn,
                stop_fn=spec.stop_fn,
                motor=spec.translation_key,
            )
            for spec in self.motor_control_specs
            if spec.position_key is not None
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """The app's four sliders, and the fifth motor its protocol also has."""
        return (
            MotorControlSpec(
                key="head",
                translation_key="head",
                open_fn=lambda ctrl: ctrl.move_head_up(),
                close_fn=lambda ctrl: ctrl.move_head_down(),
                stop_fn=lambda ctrl: ctrl.move_head_stop(),
                position_key="head",
                max_angle=100,
            ),
            MotorControlSpec(
                key="feet",
                translation_key="feet",
                open_fn=lambda ctrl: ctrl.move_feet_up(),
                close_fn=lambda ctrl: ctrl.move_feet_down(),
                stop_fn=lambda ctrl: ctrl.move_feet_stop(),
                position_key="feet",
                max_angle=100,
            ),
            MotorControlSpec(
                key="lumbar",
                translation_key="lumbar",
                open_fn=lambda ctrl: ctrl.move_lumbar_up(),
                close_fn=lambda ctrl: ctrl.move_lumbar_down(),
                stop_fn=lambda ctrl: ctrl.move_lumbar_stop(),
                position_key="lumbar",
                max_angle=100,
            ),
            MotorControlSpec(
                key="sleepstar_part4",
                translation_key="neck",
                open_fn=lambda ctrl: ctrl.move_neck_up(),
                close_fn=lambda ctrl: ctrl.move_neck_down(),
                stop_fn=lambda ctrl: ctrl.move_neck_stop(),
                position_key="sleepstar_part4",
                max_angle=100,
            ),
            MotorControlSpec(
                key="sleepstar_part5",
                translation_key="auxiliary_2",
                open_fn=lambda ctrl: ctrl.move_pillow_up(),
                close_fn=lambda ctrl: ctrl.move_pillow_down(),
                stop_fn=lambda ctrl: ctrl.move_pillow_stop(),
                position_key="sleepstar_part5",
                max_angle=100,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        """The position page's save and reset chords, and the acoustic page's keys."""
        saves = (
            save_button(
                f"sleepstar_save_{preset}",
                label,
                lambda c, p=preset: require_controller(c, SleepStarController).save_preset(p),
            )
            for preset, label in (
                ("tv", "Save TV position"),
                ("zero_g", "Save zero gravity position"),
                ("lounge", "Save lounge position"),
            )
        )
        return (
            *saves,
            ControllerButtonSpec(
                "sleepstar_reset_memory",
                "Reset saved positions",
                lambda c: require_controller(c, SleepStarController).reset_memory(),
                "mdi:restore",
                translation_key="sleepstar_reset_memory",
                requires_confirmation=True,
                enforce_confirmation=True,
                # Clearing every saved position is maintenance: there to enable.
                entity_registry_enabled_default=False,
                card=CARD_PRESET_SAVE,
            ),
            *self._audio_button_specs(),
        )

    @staticmethod
    def _audio_button_specs() -> tuple[ControllerButtonSpec, ...]:
        """The acoustic page's track, volume and sound keys."""
        specs = (
            catalog_button(
                f"sleepstar_{key}",
                label,
                lambda c, method=method: method(require_controller(c, SleepStarController)),
                kind=Kind.EXTRA,
                # Resetting discards the bed's sound settings: it asks first.
                requires_confirmation=key == "reset_sound",
                enforce_confirmation=key == "reset_sound",
            )
            for key, label, method in (
                ("previous_track", "Previous music track", SleepStarController.media_previous),
                ("play_pause", "Play or pause music", SleepStarController.media_play_pause),
                ("next_track", "Next music track", SleepStarController.media_next),
                ("volume_up", "Music volume up", SleepStarController.media_volume_up),
                ("volume_down", "Music volume down", SleepStarController.media_volume_down),
                ("reset_sound", "Reset sound settings", SleepStarController.reset_sound),
            )
        )
        return tuple(spec for spec in specs if spec is not None)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        """The acoustic page's USB playback, which shows what was last sent."""

        async def usb_music(c: BedController, on: bool) -> None:
            await require_controller(c, SleepStarController).set_usb_music(on)

        return (
            ControllerSwitchSpec(
                "sleepstar_usb_music",
                "sleepstar_usb_music",
                usb_music,
                state_key=USB_MUSIC,
                icon="mdi:usb",
                assumed_state=True,
                # A speaker key, like the acoustic page's other keys: there to enable.
                entity_registry_enabled_default=False,
                card=CARD_AUDIO,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        """The light colors, massage frequency, sonic mode, white noise and sound presets."""

        async def color(c: BedController, option: str) -> None:
            await require_controller(c, SleepStarController).set_light_swatch(option)

        async def frequency(c: BedController, option: str) -> None:
            await require_controller(c, SleepStarController).set_massage_frequency(option)

        async def noise(c: BedController, option: str) -> None:
            await require_controller(c, SleepStarController).set_noise_sound(option)

        async def preset(c: BedController, option: str) -> None:
            await require_controller(c, SleepStarController).select_sound_preset(option)

        async def sonic_mode(c: BedController, option: str) -> None:
            await require_controller(c, SleepStarController).set_sonic_mode(option)

        return (
            ControllerSelectSpec(
                "sleepstar_noise_sound",
                "sleepstar_noise_sound",
                NOISE_SOUND,
                tuple(NOISE_SOUNDS),
                noise,
                card=CARD_AUDIO,
            ),
            ControllerSelectSpec(
                "sleepstar_sound_preset",
                "sleepstar_sound_preset",
                SOUND_PRESET,
                tuple(SOUND_PRESETS),
                preset,
            ),
            ControllerSelectSpec(
                "sleepstar_light_color",
                # The same StarCode palette and swatch order as the StarCode boxes.
                "starcode_color",
                LIGHT_COLOR,
                LIGHT_COLORS,
                color,
                card=CARD_LIGHT_MOOD,
            ),
            ControllerSelectSpec(
                "sleepstar_massage_frequency",
                "sleepstar_massage_frequency",
                MASSAGE_FREQUENCY,
                tuple(MASSAGE_FREQUENCIES),
                frequency,
                card=CARD_MASSAGE,
            ),
            ControllerSelectSpec(
                "sleepstar_sonic_mode",
                "sleepstar_sonic_mode",
                SONIC_MODE,
                tuple(SleepStarCommands.SONIC_MODES),
                sonic_mode,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        """The noise page's volume, stepped from 1 to 5."""

        async def volume(c: BedController, value: float) -> None:
            await require_controller(c, SleepStarController).set_noise_volume(int(value))

        return (
            ControllerNumberSpec(
                "sleepstar_noise_volume",
                "sleepstar_noise_volume",
                NOISE_VOLUME,
                1,
                NOISE_VOLUME_MAX,
                1,
                volume,
                card=CARD_AUDIO,
            ),
        )

    def _track_task(self, coroutine: Any, *, name: str) -> asyncio.Task[Any]:
        """Create and retain a session-owned background task."""
        task = asyncio.create_task(coroutine, name=name)
        self._background_tasks.add(task)
        task.add_done_callback(self._background_tasks.discard)
        return task

    async def _write_frame(
        self,
        frame: bytes,
        *,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        """Write one CB37 family frame without a GATT response."""
        async with self._sender_lock:
            await self._write_gatt_with_retry(
                self.control_characteristic_uuid,
                frame,
                repeat_count=repeat_count,
                repeat_delay_ms=repeat_delay_ms,
                cancel_event=cancel_event,
                response=False,
                before_write=before_write,
            )

    async def _initialize_session_locked(self) -> None:
        """Subscribe and send the complete one-time CB37 startup sequence."""
        if self._session_initialized:
            return

        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Cannot initialize SLEEPSTAR while disconnected")

        if not self._notify_started:
            await client.start_notify(NORDIC_UART_READ_CHAR_UUID, self._on_notification)
            self._notify_started = True

        fresh_event = asyncio.Event()
        now = dt_util.now()
        # Cb37BaseBleDevice startup followed by the demo subclass startup.
        startup_frames = (
            build_cb37_config_query(1),
            build_cb37_time(now),
            build_wrapped_star_time(now),
            build_sensor_version_query(),
        )
        for index, frame in enumerate(startup_frames):
            await self._write_frame(frame, cancel_event=fresh_event)
            if index < len(startup_frames) - 1:
                await asyncio.sleep(_SENDER_CADENCE_SECONDS)

        self._session_initialized = True
        self.forward_controller_state_update(VARIANT, self.sleep_monitor_variant)
        self._config_retry_task = self._track_task(
            self._retry_config_once(), name="sleepstar_config_retry"
        )

        # These are the app's view-state queries. They hydrate all reachable
        # protocol families while the notification route is already active.
        await asyncio.sleep(_SENDER_CADENCE_SECONDS)
        await self.refresh_protocol_state()

    async def _ensure_session(self) -> None:
        """Initialize the session once under its serialization lock."""
        async with self._session_lock:
            await self._initialize_session_locked()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Register a position callback and initialize RX plus CB37 state."""
        self._notify_callback = callback
        await self._ensure_session()

    async def stop_notify(self) -> None:
        """Cancel session tasks and unsubscribe from Nordic UART RX."""
        self._notify_callback = None
        if self._config_retry_task is not None:
            self._config_retry_task.cancel()
            self._config_retry_task = None
        for task in tuple(self._background_tasks):
            task.cancel()
        for task in tuple(self._background_tasks):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._background_tasks.clear()
        self._config_pages_task = None

        client = self.client
        if self._notify_started and client is not None and client.is_connected:
            with contextlib.suppress(BleakError):
                await client.stop_notify(NORDIC_UART_READ_CHAR_UUID)
        self._notify_started = False
        self._session_initialized = False
        self._alarms.clear()
        self._alarm_report.clear()

    async def stop_keepalive(self) -> None:
        """Cancel session-owned tasks during an unexpected disconnect."""
        for task in tuple(self._background_tasks):
            task.cancel()
        for task in tuple(self._background_tasks):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._background_tasks.clear()
        self._config_retry_task = None
        self._config_pages_task = None

    async def _retry_config_once(self) -> None:
        """Run the app's single delayed configuration recovery query."""
        try:
            await asyncio.sleep(_CONFIG_RETRY_SECONDS)
            client = self.client
            if client is not None and client.is_connected:
                await self._query_device_config(reset=True)
        except BleakError, ConnectionError:
            _LOGGER.debug("SLEEPSTAR config recovery query failed", exc_info=True)

    async def _query_device_config(self, *, reset: bool) -> None:
        """Request CB37 configuration page 1, optionally clearing cached pages."""
        if reset:
            self._config_bitmap = None
            self._config_pages.clear()
            self._received_config_pages.clear()
            self._config_loaded = False
            self.forward_controller_state_update(CONFIG_LOADED, False)
        await self._write_frame(build_cb37_config_query(1), cancel_event=asyncio.Event())

    async def refresh_protocol_state(self) -> None:
        """Query motor, RGB, sleep, and environment state using proven frames."""
        frames = (
            SleepStarCommands.QUERY_MOTORS,
            SleepStarCommands.QUERY_LIGHT,
            build_sleep_query_config(),
            build_environment_duration_query(),
            build_environment_address_query(),
            SleepStarCommands.QUERY_ALARMS,
        )
        for index, frame in enumerate(frames):
            await self._write_frame(frame, cancel_event=asyncio.Event())
            if index < len(frames) - 1:
                await asyncio.sleep(_SENDER_CADENCE_SECONDS)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Ensure the CB37 session, then send a protocol frame."""
        await self._ensure_session()
        await self._write_frame(
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
        )

    def _on_notification(
        self, characteristic: BleakGATTCharacteristic | int, data: bytearray
    ) -> None:
        """De-duplicate and route direct, wrapped, sleep, and environment data."""
        raw = bytes(data)
        uuid = getattr(characteristic, "uuid", NORDIC_UART_READ_CHAR_UUID)
        self.forward_raw_notification(str(uuid), raw)

        now = time.monotonic()
        if (
            raw == self._last_notification
            and now - self._last_notification_time < _DUPLICATE_NOTIFICATION_SECONDS
        ):
            return
        self._last_notification = raw
        self._last_notification_time = now

        if len(raw) >= 20 and raw[0] == 0x2A and raw[3] == 5 and raw[4] == 0x81:
            self._handle_config_response(raw)
            return

        # The box answers in a 2A envelope, although it takes commands in an AA one
        # (SleepMonitorDemoBleDevice.onReceivedData).
        inner: bytes | None = None
        if raw[:1] == b"\xa5":
            inner = raw
        elif len(raw) >= 6 and raw[0] == 0x2A and raw[3:5] == b"\x09\x02":
            inner = raw[6:]  # The app doesn't look at the length byte before it.
        if inner is not None:
            self._handle_star_notification(inner)
            return

        if len(raw) >= 5 and raw[0] == 0x2A and raw[3] == 9 and raw[4] in (3, 0x81):
            self.forward_controller_state_update(_response_key("environment"), raw.hex())
            return

        if len(raw) >= 5 and raw[0] in (0x2A, 0xEA):
            command = raw[4]
            family = (
                "daily_report"
                if command in (0x84, 0x85)
                else "monthly_report"
                if command in (0x86, 0x87)
                else "config"
                if command == 0x81
                else "ota"
                if command in (1, 3)
                else "protocol"
            )
            self.forward_controller_state_update(_response_key(family), raw.hex())

    def _handle_config_response(self, raw: bytes) -> None:
        """Cache a configuration page and schedule advertised missing pages."""
        bitmap = raw[6]
        page = raw[7]
        self._config_bitmap = bitmap
        self._config_pages[page] = raw
        self._received_config_pages.add(page)

        updates = [
            CONFIG_BITMAP(bitmap),
            CONFIG_PAGES(sorted(self._received_config_pages)),
        ]
        if page in (0, 1):
            self._motor_mask = raw[8]
            self._motor_type_mask = raw[9]
            self._soft_start_mask = raw[10]
            self._peripheral_info = (raw[11], raw[12])
            updates += [
                MOTOR_MASK(self._motor_mask),
                MOTOR_TYPE_MASK(self._motor_type_mask),
                SOFT_START_MASK(self._soft_start_mask),
                PERIPHERAL_INFO(list(self._peripheral_info)),
            ]

            missing_pages = [
                bit + 1
                for bit in range(1, 8)
                if bitmap & (1 << bit) and bit + 1 not in self._received_config_pages
            ]
            if missing_pages and (
                self._config_pages_task is None or self._config_pages_task.done()
            ):
                self._config_pages_task = self._track_task(
                    self._query_missing_config_pages(missing_pages),
                    name="sleepstar_config_pages",
                )

        expected_pages = bitmap.bit_count()
        self._config_loaded = len(self._received_config_pages) >= expected_pages
        updates.append(CONFIG_LOADED(self._config_loaded))
        self.forward_controller_state_updates(*updates)

    async def _query_missing_config_pages(self, pages: list[int]) -> None:
        """Request each still-missing configuration page at sender cadence."""
        async with self._session_lock:
            for index, page in enumerate(pages):
                if page not in self._received_config_pages:
                    await self._write_frame(
                        build_cb37_config_query(page),
                        cancel_event=asyncio.Event(),
                    )
                if index < len(pages) - 1:
                    await asyncio.sleep(_SENDER_CADENCE_SECONDS)

    def _handle_star_notification(self, data: bytes) -> None:
        """Route Star status families and normalize motor positions."""
        if len(data) < 3 or data[0] != 0xA5:
            return

        family = {0x0B: "sonic", 0x0C: "alarm", 0x0E: "eq"}.get(data[1])
        if family is not None:
            self.forward_controller_state_update(_response_key(family), data.hex())
            if family == "alarm" and len(data) >= _ALARM_REPORT_LENGTH:
                self._handle_alarm_report(data)
            return

        if len(data) < 11 or data[1] != 0x0D:
            return

        values = {
            "head": float(min(100, data[4])),
            "feet": float(min(100, data[6])),
            "lumbar": float(min(100, data[8])),
            "sleepstar_part4": float(min(100, data[10])),
            "sleepstar_part5": float(min(100, data[5])),
        }
        self._positions.update(values)
        if self._notify_callback is not None:
            for key, value in values.items():
                self._notify_callback(key, value)
        self.forward_controller_state_updates(
            PART6_POSITION(min(100, data[7])),
            POSITIONS({key: int(value) for key, value in values.items()}),
        )

    def _handle_alarm_report(self, data: bytes) -> None:
        """Keep both reported alarms (SleepMonitorDemoBleDevice._handleAlarmFeedback)."""
        actions = {code: name for name, code in ALARM_WAKE_ACTION_CODES.items()}
        updates: list[StateUpdate] = []
        for slot, start in zip(ALARM_SLOT_CODES, _ALARM_REPORT_STARTS, strict=True):
            raw = data[start : start + 9]
            enabled = data[start + 10] != 0
            self._alarms[slot] = (raw, enabled)
            updates += (
                ALARM_ON[slot](enabled),
                ALARM_TIME[slot](f"{raw[7]:02d}:{raw[8]:02d}"),
                ALARM_WAKE_ACTION[slot](actions.get(raw[1])),
            )
        self._alarm_report.set()
        self.forward_controller_state_updates(*updates)

    def _alarm_state(self, slot: int, fields: bytes, enabled: bool) -> tuple[StateUpdate, ...]:
        actions = {code: name for name, code in ALARM_WAKE_ACTION_CODES.items()}
        return (
            ALARM_ON[slot](enabled),
            ALARM_TIME[slot](f"{fields[7]:02d}:{fields[8]:02d}"),
            ALARM_WAKE_ACTION[slot](actions.get(fields[1])),
        )

    @property
    def alarm_capability(self) -> AlarmCapability:
        """The S9000 alarm page: two daily alarms with position, light and massage."""
        return AlarmCapability(
            wake_actions=tuple(ALARM_WAKE_ACTION_CODES),
            slots=len(ALARM_SLOT_CODES),
            massage=True,
            massage_intensities=3,
            durations=tuple(ALARM_DURATION_CODES),
            light=True,
            light_effects=("turn_off",),
            # Every selected bed reports its alarms before any of them changes.
            live_check=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if not alarm.enabled:
            return
        if alarm.light and alarm.light_effect == "turn_off":
            raise ValueError("Choose either the light on or turning it off")
        other = self._alarms.get(3 - alarm.slot)
        # The app refuses two alarms that are on at the same time.
        if other is not None and other[1] and (other[0][7], other[0][8]) == (alarm.hour, alarm.minute):
            raise invalid("sleepstar_alarm_same_time")

    def _alarm_fields(self, alarm: AlarmRequest) -> bytes:
        """The nine field bytes turnOnAdvancedAlarm sends from the S9000 page."""
        light = (
            _ALARM_LIGHT_WHITE
            if alarm.light
            else _ALARM_LIGHT_OFF
            if alarm.light_effect == "turn_off"
            else _ALARM_NONE
        )
        return bytes(
            (
                _ALARM_EVERY_DAY,
                ALARM_WAKE_ACTION_CODES[alarm.wake_action],
                light,
                alarm.massage_intensity if alarm.massage else _ALARM_NONE,
                _ALARM_NONE,  # The wake sound is audio, outside the bed controls.
                _ALARM_MASSAGE_OFF,
                ALARM_DURATION_CODES[alarm.duration or 10],
                alarm.hour,
                alarm.minute,
            )
        )

    async def _await_alarm_report(self) -> None:
        """Ask for the alarms as queryAdvancedAlarmState does unless this session has them."""
        if self._alarm_report.is_set():
            return
        # Accept the reply even when it repeats an earlier report.
        self._last_notification = None
        await self.write_command(SleepStarCommands.QUERY_ALARMS, repeat_count=2, repeat_delay_ms=100)
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(_ALARM_REPORT_WAIT_SECONDS):
                await self._alarm_report.wait()

    def _require_report(self, alarm: AlarmRequest) -> None:
        # The app checks the other alarm before turning one on; without this
        # connection's report there is nothing to check against.
        if alarm.enabled and not self._alarm_report.is_set():
            raise invalid("sleepstar_alarm_unreported")
        self.validate_alarm(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        """Read the bed's alarms on the live link, then check the request against them."""
        await self._await_alarm_report()
        self._require_report(alarm)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        """Turn an alarm on after a clock calibration, or off from its last report."""
        await self._ensure_session()
        # The live check asked on its own link; a sequential pair writes on a new
        # one. Turning off also needs the report, for the fields it resends.
        await self._await_alarm_report()
        self._require_report(alarm)
        if alarm.enabled:
            await self._write_frame(
                build_wrapped_star_time(dt_util.now()),
                cancel_event=self._coordinator.cancel_command,
            )
            await asyncio.sleep(_SENDER_CADENCE_SECONDS)
            fields = self._alarm_fields(alarm)
        else:
            reported = self._alarms.get(alarm.slot)
            fields = _reported_alarm_fields(reported[0]) if reported else _DEFAULT_ALARM_FIELDS
        frame = star.alarm_setting(ALARM_SLOT_CODES[alarm.slot], fields, enabled=alarm.enabled)

        def settle(delivery: Delivery) -> None:
            # A held-back frame leaves the bed's alarm as it was; a partial
            # change leaves it unknown until the next report.
            if delivery is Delivery.SENT:
                self._alarms[alarm.slot] = (fields, alarm.enabled)
            elif delivery is Delivery.PARTIAL:
                # The next change asks the bed again.
                self._alarms.pop(alarm.slot, None)
                self._alarm_report.clear()

        recheck_next_frame()
        with self.sent_state(*self._alarm_state(alarm.slot, fields, alarm.enabled)), delivered(settle):
            await self._write_frame(
                wrap_control_box(frame),
                repeat_count=2,
                cancel_event=self._coordinator.cancel_command,
                # A report during the clock calibration can show a conflict.
                before_write=lambda: self.validate_alarm(alarm),
            )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            ControllerStateBinarySensorSpec(
                f"sleepstar_{name}_alarm",
                f"sleepstar_{name}_alarm",
                ALARM_ON[slot],
                "mdi:alarm",
                attribute_keys=(ALARM_TIME[slot], ALARM_WAKE_ACTION[slot]),
                entity_registry_enabled_default=True,
                card=CARD_UTILITY,
                entity_category=None,
            )
            for slot, name in _ALARM_NAMES.items()
        )

    async def read_positions(self, motor_count: int = 2) -> None:
        """Request the current multi-part motor position report."""
        await self.write_command(SleepStarCommands.QUERY_MOTORS)

    async def set_motor_position(self, motor: str, position: int) -> None:
        """Move one app-addressable zone to a 0-100 target."""
        zone_map = {
            "head": 0,
            "back": 0,
            "feet": 1,
            "legs": 1,
            "lumbar": 2,
            "sleepstar_part4": 3,
            "sleepstar_part5": 4,
        }
        try:
            zone = zone_map[motor]
        except KeyError as err:
            raise ValueError(f"Unknown SLEEPSTAR motor: {motor}") from err
        await self.write_command(
            wrap_control_box(star.position_target(zone, max(0, min(100, int(position)))))
        )
        await self.follow_autonomous_move()

    def angle_to_native_position(self, motor: str, angle: float) -> int:
        """Clamp an integration percentage to the native 0-100 range."""
        return int(max(0, min(100, angle)))

    async def _send_stop(self) -> None:
        """Send STOP with a fresh cancellation event."""
        if self._interrupted:
            return
        await self.write_command(SleepStarCommands.STOP, cancel_event=asyncio.Event())

    async def stop_all(self) -> None:
        """Stop, and end a position the bed runs by itself.

        The app's STOP only lets a key go. For the spoken "stop", and before it gives a
        moving section a new target, it sends a position command for no section.
        """

        async def interrupt() -> None:
            await self.write_command(SleepStarCommands.INTERRUPT, cancel_event=asyncio.Event())

        # A position frame could move a bed that stands still.
        await self._stop_then_interrupt(
            self._send_stop, interrupt if self._position_may_run else None
        )

    async def move_head_up(self) -> None:
        """Raise the head actuator and guarantee STOP."""
        await self._move_with_stop(SleepStarCommands.HEAD_UP)

    async def move_head_down(self) -> None:
        """Lower the head actuator and guarantee STOP."""
        await self._move_with_stop(SleepStarCommands.HEAD_DOWN)

    async def move_head_stop(self) -> None:
        """Stop head movement through the shared STOP packet."""
        await self.stop_all()

    async def move_back_up(self) -> None:
        """Raise the head actuator through the legacy back alias."""
        await self.move_head_up()

    async def move_back_down(self) -> None:
        """Lower the head actuator through the legacy back alias."""
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        """Stop the legacy back alias through shared STOP."""
        await self.stop_all()

    async def move_feet_up(self) -> None:
        """Raise the feet actuator and guarantee STOP."""
        await self._move_with_stop(SleepStarCommands.FEET_UP)

    async def move_feet_down(self) -> None:
        """Lower the feet actuator and guarantee STOP."""
        await self._move_with_stop(SleepStarCommands.FEET_DOWN)

    async def move_feet_stop(self) -> None:
        """Stop feet movement through the shared STOP packet."""
        await self.stop_all()

    async def move_legs_up(self) -> None:
        """Raise the feet actuator through the legacy legs alias."""
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        """Lower the feet actuator through the legacy legs alias."""
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        """Stop the legacy legs alias through shared STOP."""
        await self.stop_all()

    async def move_lumbar_up(self) -> None:
        """Raise the lumbar actuator and guarantee STOP."""
        await self._move_with_stop(SleepStarCommands.LUMBAR_UP)

    async def move_lumbar_down(self) -> None:
        """Lower the lumbar actuator and guarantee STOP."""
        await self._move_with_stop(SleepStarCommands.LUMBAR_DOWN)

    async def move_lumbar_stop(self) -> None:
        """Stop lumbar movement through the shared STOP packet."""
        await self.stop_all()

    async def move_part4_up(self) -> None:
        """Raise the app's generic Part 4 actuator."""
        await self._move_with_stop(SleepStarCommands.PART4_UP)

    async def move_part4_down(self) -> None:
        """Lower the app's generic Part 4 actuator."""
        await self._move_with_stop(SleepStarCommands.PART4_DOWN)

    async def move_part4_stop(self) -> None:
        """Stop Part 4 through the shared STOP packet."""
        await self.stop_all()

    async def move_part5_up(self) -> None:
        """Raise the app's generic Part 5 actuator."""
        await self._move_with_stop(SleepStarCommands.PART5_UP)

    async def move_part5_down(self) -> None:
        """Lower the app's generic Part 5 actuator."""
        await self._move_with_stop(SleepStarCommands.PART5_DOWN)

    async def move_part5_stop(self) -> None:
        """Stop Part 5 through the shared STOP packet."""
        await self.stop_all()

    # Use base-class optional method names for generic motor entity dispatch,
    # without claiming physical neck/pillow semantics in the exposed labels.
    async def move_neck_up(self) -> None:
        """Raise the neck."""
        await self.move_part4_up()

    async def move_neck_down(self) -> None:
        """Lower the neck."""
        await self.move_part4_down()

    async def move_neck_stop(self) -> None:
        """Stop the neck."""
        await self.move_part4_stop()

    async def move_pillow_up(self) -> None:
        """Dispatch Auxiliary 2 up without claiming physical semantics."""
        await self.move_part5_up()

    async def move_pillow_down(self) -> None:
        """Dispatch Auxiliary 2 down without claiming physical semantics."""
        await self.move_part5_down()

    async def move_pillow_stop(self) -> None:
        """Dispatch Auxiliary 2 STOP through the generic entity hook."""
        await self.move_part5_stop()

    async def preset_both_up(self) -> None:
        """Raise head and feet together and guarantee STOP."""
        await self._move_with_stop(SleepStarCommands.HEAD_FEET_UP)

    async def _send_preset(self, command: bytes) -> None:
        """Repeat a recall three times, then guarantee STOP."""
        async with self.releasing(self._send_stop):
            await self.write_command(
                command,
                repeat_count=_PRESET_REPEAT_COUNT,
                repeat_delay_ms=100,
            )
            await asyncio.sleep(_SENDER_CADENCE_SECONDS)
        # The recall runs on after its STOP; the app only listens from here.
        await self.follow_autonomous_move()

    async def preset_flat(self) -> None:
        """Recall the flat preset."""
        await self._send_preset(SleepStarCommands.PRESET_FLAT)

    async def preset_tv(self) -> None:
        """Recall the TV preset."""
        await self._send_preset(SleepStarCommands.PRESET_TV)

    async def preset_zero_g(self) -> None:
        """Recall the Zero-G preset."""
        await self._send_preset(SleepStarCommands.PRESET_ZERO_G)

    async def preset_anti_snore(self) -> None:
        """Recall the anti-snore preset."""
        await self._send_preset(SleepStarCommands.PRESET_ANTI_SNORE)

    async def preset_lounge(self) -> None:
        """Recall the lounge preset."""
        await self._send_preset(SleepStarCommands.PRESET_LOUNGE)

    async def preset_memory(self, memory_num: int) -> None:
        """Recall one of two app-visible memory presets."""
        if not 1 <= memory_num <= len(SleepStarCommands.MEMORY_PRESETS):
            raise ValueError("SLEEPSTAR memory slot must be 1 or 2")
        await self._send_preset(SleepStarCommands.MEMORY_PRESETS[memory_num - 1])

    async def program_memory(self, memory_num: int) -> None:
        """Store one of two memory slots using the proven long press count."""
        if not 1 <= memory_num <= len(SleepStarCommands.MEMORY_STORE):
            raise ValueError("SLEEPSTAR memory slot must be 1 or 2")
        await self.write_command(
            SleepStarCommands.MEMORY_STORE[memory_num - 1],
            repeat_count=_MEMORY_STORE_REPEAT_COUNT,
            repeat_delay_ms=100,
        )

    async def save_preset(self, preset: str) -> None:
        """Store the current position as the TV, Zero-G or lounge preset."""
        try:
            command = SleepStarCommands.PRESET_STORE[preset]
        except KeyError as err:
            raise ValueError(f"Unknown SLEEPSTAR preset: {preset}") from err
        await self.write_command(
            command, repeat_count=_MEMORY_STORE_REPEAT_COUNT, repeat_delay_ms=100
        )

    async def reset_memory(self) -> None:
        """Reset the saved positions with the app's Reading and ZG chord."""
        await self.write_command(
            SleepStarCommands.RESET_MEMORY,
            repeat_count=_MEMORY_STORE_REPEAT_COUNT,
            repeat_delay_ms=100,
        )

    async def lights_on(self) -> None:
        """Turn the RGB light on with the dedicated command."""
        await self._send_twice_then_stop(SleepStarCommands.LIGHT_ON, UNDER_BED_LIGHTS_ON(True))

    async def lights_off(self) -> None:
        """Turn the RGB light off and clear cached brightness."""
        await self._send_twice_then_stop(
            SleepStarCommands.LIGHT_OFF, UNDER_BED_LIGHTS_ON(False), LIGHT_LEVEL(0)
        )
        self._light_level = 0

    async def _send_twice_then_stop(
        self, command: bytes, *updates: StateUpdate, count: int = 2
    ) -> None:
        """Send a dynamic control twice, then guarantee STOP.

        ``updates`` show once both frames reached the bed, whatever STOP does.
        """
        try:
            with self.sent_state(*updates):
                await self.write_command(command, repeat_count=count, repeat_delay_ms=100)
            await asyncio.sleep(_SENDER_CADENCE_SECONDS)
        finally:
            with contextlib.suppress(BleakError, ConnectionError):
                await self._send_stop()

    async def set_light_level(self, level: int) -> None:
        """Set brightness in the app-proven 0-6 range."""
        normalized = max(0, min(self.light_level_max, int(level)))
        if normalized == 0:
            await self.lights_off()
            return
        await self._send_twice_then_stop(wrap_control_box(star.extended(0x00, normalized)))
        self._light_level = normalized
        self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(True), LIGHT_LEVEL(normalized))

    async def set_light_color_index(self, index: int) -> None:
        """Set one of the app's eight palette indices (0..7)."""
        if not 0 <= index <= 7:
            raise ValueError("Choose a color from 0 to 7")
        await self._send_color(index)

    async def set_light_swatch(self, option: str) -> None:
        """Select one of the light page's seven swatches."""
        if option not in LIGHT_COLORS:
            raise ValueError("Choose a light color from 1 to 7")
        await self._send_color(int(option), LIGHT_COLOR(option))

    async def _send_color(self, index: int, *updates: StateUpdate) -> None:
        """Leave white mode, in which the light takes no color, then send one."""
        await self._send_twice_then_stop(SleepStarCommands.LIGHT_COLOR_MODE, count=1)
        await asyncio.sleep(_SENDER_CADENCE_SECONDS)
        await self._send_twice_then_stop(wrap_control_box(star.extended(0x01, index)), *updates)

    async def massage_off(self) -> None:
        """Stop sonic massage by selecting the zero timer value."""
        await self.set_massage_timer(0)

    async def set_massage_frequency(self, hertz: str) -> None:
        """Set the sonic massage frequency to 30, 40 or 50 Hz."""
        try:
            value = MASSAGE_FREQUENCIES[hertz]
        except KeyError as err:
            raise ValueError("SLEEPSTAR massage frequency must be 30, 40 or 50 Hz") from err
        await self._send_twice_then_stop(
            wrap_control_box(star.extended(0x09, value)), MASSAGE_FREQUENCY(hertz)
        )

    async def massage_mode_step(self) -> None:
        """Cycle through the five app-visible sonic modes."""
        self._massage_mode = (self._massage_mode + 1) % 5
        await self._send_twice_then_stop(wrap_control_box(star.extended(0x08, self._massage_mode)))

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        """Set head, foot, or combined sonic intensity from 0 through 6."""
        normalized = max(0, min(self.massage_intensity_max, int(level)))
        if zone == "head":
            command = star.extended(0x0F, normalized)
        elif zone == "foot":
            command = star.extended(0x10, normalized)
        elif zone == "all":
            command = star.extended(0x11, normalized, normalized)
        else:
            raise ValueError(f"Unsupported SLEEPSTAR sonic zone: {zone}")
        await self._send_twice_then_stop(wrap_control_box(command))
        self.forward_controller_state_updates(massage_intensity(zone)(normalized))

    async def set_massage_timer(self, minutes: int) -> None:
        """Set the sonic timer to off, 10, 20, or 30 minutes."""
        if minutes == 0:
            encoded = 0
        else:
            try:
                encoded = self.massage_timer_options.index(int(minutes)) + 1
            except ValueError as err:
                raise ValueError("SLEEPSTAR sonic timer must be 0, 10, 20, or 30 minutes") from err
        await self._send_twice_then_stop(wrap_control_box(star.extended(0x0B, encoded)))
        self.forward_controller_state_updates(
            MASSAGE_TIMER_MINUTES(int(minutes)), MASSAGE_ACTIVE(int(minutes) > 0)
        )

    async def query_sleep_config(self) -> None:
        """Query sleep-monitor configuration state."""
        await self.write_command(build_sleep_query_config())

    async def set_anti_snore_config(
        self, *, enabled: bool, sensitivity: int, motor: int, duration: int
    ) -> None:
        """Write anti-snore monitor configuration."""
        await self.write_command(
            build_anti_snore_config(
                enabled=enabled,
                sensitivity=sensitivity,
                motor=motor,
                duration=duration,
            )
        )

    async def set_sleep_zone_config(self, *, zone_type: int, left: int, right: int) -> None:
        """Write the left/right sleep-zone thresholds."""
        await self.write_command(
            build_sleep_zone_config(zone_type=zone_type, left=left, right=right)
        )

    async def query_monthly_report(self, *, side: int, year: int, month: int) -> None:
        """Request a monthly report for the selected side."""
        await self.write_command(build_monthly_report_query(side=side, year=year, month=month))

    async def query_daily_report(self, *, side: int, year: int, month: int, day: int) -> None:
        """Request a daily report for the selected side."""
        await self.write_command(
            build_daily_report_query(side=side, year=year, month=month, day=day)
        )

    async def query_environment_address(self) -> None:
        """Discover the environment sensor's MODBUS address."""
        await self.write_command(build_environment_address_query())

    async def query_environment_registers(self, address: int) -> None:
        """Read seven environment registers from a discovered address."""
        await self.write_command(build_environment_register_query(address))

    async def media_previous(self) -> None:
        """Select the previous track (``prev``: the key twice, then STOP)."""
        await self._send_twice_then_stop(wrap_control_box(star.normal(0x03104018)))

    async def media_play_pause(self) -> None:
        """Play or pause the bed's music (``play``: the key twice, then STOP)."""
        await self._send_twice_then_stop(wrap_control_box(star.normal(0x0310401A)))

    async def media_next(self) -> None:
        """Select the next track (``next``: the key twice, then STOP)."""
        await self._send_twice_then_stop(wrap_control_box(star.normal(0x03104019)))

    async def _volume_tap(self, key: int) -> None:
        """One tap of a volume key, which the app repeats while it is held.

        Releasing it stops the repeat and sends STOP, as the app's button-up does.
        """
        try:
            await self.write_command(wrap_control_box(star.normal(key)))
            await asyncio.sleep(_SENDER_CADENCE_SECONDS)
        finally:
            with contextlib.suppress(BleakError, ConnectionError):
                await self._send_stop()

    async def media_volume_up(self) -> None:
        """Raise the speaker volume by one tap."""
        await self._volume_tap(0x03104016)

    async def media_volume_down(self) -> None:
        """Lower the speaker volume by one tap."""
        await self._volume_tap(0x03104017)

    async def set_usb_music(self, on: bool) -> None:
        """Play the bed's USB music (``playUSBMusic``: the key twice, then STOP)
        or leave USB playback (``exitUSBMode``: the key twice)."""
        if on:
            await self._send_twice_then_stop(
                wrap_control_box(star.normal(0x03105003)), USB_MUSIC(True)
            )
            return
        with self.sent_state(USB_MUSIC(False)):
            await self.write_command(
                wrap_control_box(star.normal(0x03104031)), repeat_count=2, repeat_delay_ms=100
            )

    async def set_noise_sound(self, option: str) -> None:
        """Play white, pink or brown noise, or stop it (``playNoise``: twice, then STOP)."""
        try:
            key = NOISE_SOUNDS[option]
        except KeyError as err:
            raise ValueError("Choose off, white, pink or brown noise") from err
        await self._send_twice_then_stop(wrap_control_box(star.normal(key)), NOISE_SOUND(option))

    async def set_noise_volume(self, level: int) -> None:
        """Set the noise volume from 1 to 5 (``noiseVolumeSet``: twice, then STOP)."""
        if not 1 <= int(level) <= NOISE_VOLUME_MAX:
            raise ValueError("Choose a noise volume from 1 to 5")
        await self._send_twice_then_stop(
            wrap_control_box(star.extended(0x0A, int(level))), NOISE_VOLUME(int(level))
        )

    async def set_sonic_mode(self, option: str) -> None:
        """Select sonic massage or acoustic (music) playback, twice then STOP."""
        try:
            frame = SleepStarCommands.SONIC_MODES[option]
        except KeyError as err:
            raise ValueError("Choose massage or music") from err
        await self._send_twice_then_stop(frame, SONIC_MODE(option))

    async def reset_sound(self) -> None:
        """Reset the sound settings (``resetSoundEffect``: the key twice).

        The chosen preset no longer applies once the reset reached the bed.
        """
        with self.sent_state(SOUND_PRESET(None)):
            await self.write_command(
                wrap_control_box(star.normal(0x03104035)), repeat_count=2, repeat_delay_ms=100
            )

    async def select_sound_preset(self, option: str) -> None:
        """Select one of the six sound presets (``changeSoundEffectPresetMode``: twice)."""
        try:
            key = SOUND_PRESETS[option]
        except KeyError as err:
            raise ValueError("Choose classical, jazz, pop, rock, relax or game") from err
        with self.sent_state(SOUND_PRESET(option)):
            await self.write_command(
                wrap_control_box(star.normal(key)), repeat_count=2, repeat_delay_ms=100
            )

    async def set_sound_cutoff(self, value: int) -> None:
        """Set the raw sound-cutoff value."""
        await self.write_command(wrap_control_box(star.extended(14, max(0, min(255, int(value))))))

    async def set_eq_profile_value(self, value: int) -> None:
        """Set one of the app's eight EQ brands or two band selectors."""
        if not 1 <= value <= 10:
            raise ValueError("Choose an equalizer value from 1 to 10")
        await self.write_command(wrap_control_box(star.extended(13, value)))


async def build_controller(ctx: BuildContext) -> SleepStarController:
    """Build the controller with the advertised data."""
    _LOGGER.debug("Using SleepSpa S9000AI SLEEPSTAR controller")
    return SleepStarController(ctx.coordinator, manufacturer_data=ctx.manufacturer_data)
