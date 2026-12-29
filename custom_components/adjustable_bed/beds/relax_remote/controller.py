"""RMT-Relax, CHEERS Z series, GERBRSI and Enwo remotes on the shared serial/PID session."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Any, Final

from bleak import BleakClient
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...app_session import app_session
from ...card import CARD_CLIMATE, CARD_LIGHTING, CARD_MASSAGE
from ...codec import cheerssleep as carrier
from ...codec import easyctrl
from ...codec import relax_remote as codec
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import relax_remote as app
from ...state_keys import (
    LIGHT_LEVEL,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..base import BedController, ProfileExecution, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
    SleepRate,
    SleepSide,
    sleep_rate_sensor_spec,
)
from ..lifecycle import ControllerSession
from ..syndata import Link, SynDataController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

MASSAGE_MODE: Final = {
    zone: StateKey[str | None](f"relax_remote_{zone}_massage") for zone in ("all", "head", "foot", "left", "right")
}
MASSAGE_FORCE: Final = {
    zone: StateKey[int | None](f"relax_remote_{zone}_force") for zone in MASSAGE_MODE
}
HEAT: Final = {
    "all": StateKey[str | None]("relax_remote_heat"),
    "left": StateKey[str | None]("relax_remote_left_heat"),
    "right": StateKey[str | None]("relax_remote_right_heat"),
}
LIGHT_TIME: Final = StateKey[int | None]("relax_remote_light_time")
SLEEP_TIMER: Final = StateKey[bool | None]("relax_remote_sleep_timer")
SLEEP_MINUTES: Final = StateKey[int | None]("relax_remote_sleep_minutes")
TEMPERATURE: Final = StateKey[float | None]("relax_remote_temperature")
HUMIDITY: Final = StateKey[int | None]("relax_remote_humidity")
_SIDES: Final[tuple[SleepSide, ...]] = ("left", "right")
_RATES: Final[tuple[SleepRate, ...]] = ("heart_rate", "breathing_rate")
RATES: Final[dict[tuple[SleepSide, SleepRate], StateKey[int | None]]] = {
    (side, rate): StateKey[int | None](f"relax_remote_{side}_{rate}")
    for side in _SIDES
    for rate in _RATES
}

_MODE_NAMES: Final = {
    "all": "relax_remote_massage_mode",
    "head": "easyctrl_head_mode",
    "foot": "easyctrl_foot_mode",
    "left": "relax_remote_left_massage_mode",
    "right": "relax_remote_right_massage_mode",
}
_FORCE_NAMES: Final = {
    "all": "relax_remote_massage_strength",
    "head": "easyctrl_head_power",
    "foot": "easyctrl_foot_power",
    "left": "relax_remote_left_massage_strength",
    "right": "relax_remote_right_massage_strength",
}
_PRESET_BUTTONS: Final = {
    "deep_sleep": "Deep sleep",
    "sleep": "One-touch sleep",
    "lull": "Lull to sleep",
    "lull_left": "Left lull to sleep",
    "lull_right": "Right lull to sleep",
    "yoga": "Yoga",
}
_WHITE: Final = (255, 255, 255)
_FUNCTION: Final = {
    (False, False): 0,
    (False, True): 1,
    (True, False): 2,
    (True, True): 4,
}


@dataclass(slots=True)
class LocalState:
    """What the phone app keeps for one bed: serials and the last chosen settings."""

    counters: codec.Counters | easyctrl.Counters
    rgb: tuple[int, int, int] = _WHITE
    brightness: int = 255
    # The last level above 0, to turn on with.
    lit_level: int = 255
    light_time: int = app.LIGHT_TIMES[0]
    zone: str = "all"
    # The zone a timed massage runs in, and when its time is up.
    running: tuple[str, float] | None = None
    modes: dict[str, int] = field(default_factory=lambda: dict.fromkeys(MASSAGE_MODE, 1))
    forces: dict[str, int] = field(default_factory=lambda: dict.fromkeys(MASSAGE_MODE, 1))
    minutes: dict[str, int] = field(
        default_factory=lambda: dict.fromkeys(MASSAGE_MODE, app.MASSAGE_MINUTES[0])
    )
    sleep_minutes: int = app.SLEEP_MINUTES[0]


def _local_state(model: app.Model) -> LocalState:
    if model.app in (app.GERBRSI, app.ENWO):
        return LocalState(easyctrl.Counters(), brightness=128, lit_level=128)
    return LocalState(codec.Counters())


def select_link(client: BleakClient, remote: app.App) -> Link:
    """Require the characteristics the app opens on its service."""
    services = client.services
    service = (
        next((s for s in services if s.uuid.lower() == carrier.SERVICE), None) if services else None
    )
    write = service.get_characteristic(carrier.WRITE) if service else None
    # GERBRSI only ever opens the write characteristic.
    notify = service.get_characteristic(carrier.NOTIFY) if service and remote.subscribes else write
    if (
        not client.is_connected
        or write is None
        or notify is None
        or not {"write", "write-without-response"}.intersection(write.properties)
    ):
        raise BedNotConnectedError("relax_remote_gatt")
    return Link(client, write, notify)


# The status names EasyCtrl gives the two heat levels.
_HEAT_REPORTS: Final = {easyctrl.STATUS[code]: zone for zone, code in app.HEAT_STATUS.items()}


def _heat_option(level: int) -> str:
    return f"level_{level}" if level else "off"


async def _save_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


class RelaxRemoteController(ProfileExecution[app.Model], SynDataController):
    settle_writes = True

    def __init__(self, coordinator: AdjustableBedCoordinator, model: app.Model) -> None:
        super().__init__(coordinator)
        self.profile = model
        self._link = None
        self._subscribed = False
        self._password_replies: list[bool] = []
        self.local = app_session(
            coordinator.hass,
            coordinator.address,
            (model.app.bed_type, str(model.number)),
            lambda: _local_state(model),
        )
        if model.light_settings:
            self.forward_controller_state_updates(LIGHT_TIME(self.local.light_time))
        if self._sleep_timer:
            self.forward_controller_state_updates(SLEEP_MINUTES(self.local.sleep_minutes))

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def control_characteristic_uuid(self) -> str:
        return carrier.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        # Also captures the link every write needs.
        return True

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def auto_stops_on_idle(self) -> bool:
        return False

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return True

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return bool(self.profile.axes) and not self.profile.page.taps

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.profile.axes)

    @property
    def supports_stop_all(self) -> bool:
        return bool(self.profile.axes)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.profile.page.presets

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.profile.page.presets

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.profile.page.presets

    @property
    def memory_slot_count(self) -> int:
        return self.profile.page.memory

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.profile.page.memory)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self.profile.page.memory)

    @property
    def supports_massage(self) -> bool:
        return bool(self.profile.page.massage)

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage and self.profile.page.massage_off is not None

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def _color(self) -> bool:
        return self.profile.page.light == "color"

    @property
    def supports_lights(self) -> bool:
        return self.profile.page.light is not None or self.profile.light_settings

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.page.light == "button"

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        # The lamp button always sends one frame; the apps show no on or off.
        return False

    @property
    def supports_discrete_light_control(self) -> bool:
        return self._color

    @property
    def supports_light_color_control(self) -> bool:
        return self._color

    @property
    def supports_rgb_turn_on(self) -> bool:
        return self._color

    @property
    def publishes_rgb_light_state(self) -> bool:
        return self._color

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self._color else None

    @property
    def supports_light_level_control(self) -> bool:
        return self.profile.light_settings

    @property
    def light_level_max(self) -> int:
        return 255

    @property
    def current_light_rgb_color(self) -> tuple[int, int, int]:
        return self.local.rgb

    @property
    def light_intensity(self) -> int:
        return self.local.brightness

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app": self.profile.app.label,
            "model": self.profile.number,
            "page": self.profile.page_name,
        }

    def _unsupported(self) -> Exception:
        return invalid("relax_remote_control")

    async def _control(self, code: int, value: int = 0, *, link: Link | None = None) -> None:
        await self._command(lambda: self.local.counters.control(code, value), link=link)

    async def _stops(self, link: Link, *, primary_error: BaseException | None = None) -> bool:
        """Send the app's STOP frames for every motor, the first one right away."""
        timing = self.profile.app.release_ms
        offsets = (0,) if self.profile.page.stop_once else tuple(at - timing[0] for at in timing)
        cached = self.profile.app.refresh_ms is not None
        return await self._release_burst(
            link,
            lambda: self.local.counters.control(app.STOP, cached=cached),
            offsets,
            primary_error=primary_error,
        )

    async def _pause(self, delay_ms: int) -> None:
        await cancellable(asyncio.sleep(delay_ms / 1000), self._coordinator.cancel_command)

    # Movement

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        if (
            self.profile.axis(motor) is None
            or direction not in ("up", "down")
            or type(duration_ms) is not int
            or not 1 <= duration_ms <= 30000
        ):
            raise self._unsupported()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self._unsupported()
        key, direction = control.rsplit("_", 1)
        self.validate_timed_movement(key, direction, duration_ms)

    async def move_axis(self, key: str, up: bool, duration_ms: int | None = None) -> None:
        """Hold one motor, or tap it where the app has its own Stop button."""
        axis = self.profile.axis(key)
        if axis is None:
            raise self._unsupported()
        code = axis.up if up else axis.down
        if self.profile.page.taps and duration_ms is None:
            await self._control(code)
            return
        remote = self.profile.app
        duration = (
            duration_ms
            if duration_ms is not None
            else max(1, self._coordinator.motor_pulse_count) * 100
        )
        self.validate_timed_movement(key, "up" if up else "down", duration)
        link = self._live()
        duration = self.leased_hold_ms(duration)
        cached = remote.refresh_ms is not None
        offsets, stop = self.profile.release(axis, up=up)
        cancel = self._coordinator.cancel_command
        try:
            await self._press(
                link,
                lambda: self.local.counters.control(code, cached=cached),
                duration,
                remote.refresh_ms or duration,
            )
        finally:
            error = sys.exception()
            stopped = await self._release_burst(
                link,
                lambda: self.local.counters.control(stop, cached=cached),
                offsets,
                primary_error=error,
            )
            if not stopped and (error is None or cancel.is_set()):
                # A disconnect also ends the hold, but the bed may still be moving.
                raise BedNotConnectedError

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def move(key: str, up: bool) -> Callable[[Any], Any]:
            return lambda ctrl: require_controller(ctrl, RelaxRemoteController).move_axis(key, up)

        return tuple(
            MotorControlSpec(
                axis.key,
                axis.translation_key,
                move(axis.key, True),
                move(axis.key, False),
                lambda ctrl: ctrl.stop_all(),
                hold=None
                if self.profile.page.taps
                else ControllerMotorHoldSpec(
                    f"{axis.key}_up", f"{axis.key}_down", press_hold_ms=None, stop_scope="side"
                ),
                stop_scope="side",
                timed_move_fn=lambda ctrl, up, ms, key=axis.key: require_controller(
                    ctrl, RelaxRemoteController
                ).move_axis(key, up, ms),
            )
            for axis in self.profile.axes
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if self.profile.page.taps:
            return ()
        return tuple(
            f"{axis.key}_{direction}" for axis in self.profile.axes for direction in ("up", "down")
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        key, direction = control.rsplit("_", 1)
        await self.move_axis(key, direction == "up", duration_ms)

    async def _move_part(self, keys: tuple[str, ...], up: bool) -> None:
        axis = next(filter(None, map(self.profile.axis, keys)), None)
        if axis is None:
            raise self._unsupported()
        await self.move_axis(axis.key, up)

    async def move_head_up(self) -> None:
        await self._move_part(("head", "neck", "head_back", "back", "both_backs"), True)

    async def move_head_down(self) -> None:
        await self._move_part(("head", "neck", "head_back", "back", "both_backs"), False)

    async def move_back_up(self) -> None:
        await self._move_part(("back", "head_back", "both_backs"), True)

    async def move_back_down(self) -> None:
        await self._move_part(("back", "head_back", "both_backs"), False)

    async def move_legs_up(self) -> None:
        await self._move_part(("feet",), True)

    async def move_legs_down(self) -> None:
        await self._move_part(("feet",), False)

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        if not self.profile.axes:
            return  # The heated bed has nothing that moves, and its app no Stop.
        counters = self.local.counters
        if isinstance(counters, codec.Counters):
            # A repeated serial could pass for the last release's own STOP.
            counters.forget_held()
        if not await self._stops(self._live()):
            raise BedNotConnectedError

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    # Presets and memory

    async def preset_flat(self) -> None:
        if not self.supports_preset_flat:
            raise self._unsupported()
        link = self._live()
        if not self.profile.app.keeps:
            await self._control(app.FLAT, link=link)
            return
        try:
            await self._control(app.FLAT, link=link)
            for _ in range(self.profile.app.keeps):
                await self._pause(app.KEEP_DELAY_MS)
                await self._control(app.KEEP, link=link)
        except BaseException:
            # Only a finished tap may leave the bed moving.
            await self._stops(link, primary_error=sys.exception())
            raise

    async def preset(self, name: str) -> None:
        code = self.profile.page.presets.get(name)
        if code is None:
            raise self._unsupported()
        await self._control(code, app.PARAMETERS.get(code, 0))

    async def preset_zero_g(self) -> None:
        await self.preset("zero_g")

    async def preset_tv(self) -> None:
        await self.preset("tv")

    async def preset_anti_snore(self) -> None:
        await self.preset("anti_snore")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._control(app.MEMORY_RECALL[memory_num - 1])

    # The apps save after a long press and an OK, so a save here asks first.
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self._control(app.MEMORY_SAVE[memory_num - 1])

    # Light

    async def lights_toggle(self) -> None:
        if not self.supports_light_toggle_control:
            raise self._unsupported()
        await self._control(app.LIGHT_COLOR)

    @property
    def _light(self) -> int:
        return carrier.rgb_parameter(*self.local.rgb, self.local.brightness)

    async def _show_light(self, rgb: tuple[int, int, int], level: int) -> None:
        def commit() -> None:
            self.local.rgb, self.local.brightness = rgb, level
            self.local.lit_level = level or self.local.lit_level

        updates = [LIGHT_LEVEL(level)]
        if self._color:
            updates += [UNDER_BED_LIGHTS_RGB(rgb), UNDER_BED_LIGHTS_ON(level > 0)]
        with self._sent(*updates, commit=commit):
            await self._control(app.LIGHT_COLOR, carrier.rgb_parameter(*rgb, level))

    async def lights_on_rgb(
        self, rgb_color: tuple[int, int, int] | None, level: int | None
    ) -> None:
        if not self._color:
            raise self._unsupported()
        rgb = self.local.rgb if rgb_color is None else rgb_color
        level = self.local.brightness or self.local.lit_level if level is None else level
        if len(rgb) != 3 or any(type(v) is not int or not 0 <= v <= 255 for v in (*rgb, level)):
            raise self._unsupported()
        if not any(rgb):
            await self.lights_off()  # Black is not a color to turn on with either.
            return
        red, green, blue = (max(self.profile.app.min_channel, channel) for channel in rgb)
        await self._show_light((red, green, blue), level)

    async def lights_on(self) -> None:
        await self.lights_on_rgb(None, None)

    async def lights_off(self) -> None:
        if not self._color:
            raise self._unsupported()
        with self._sent(UNDER_BED_LIGHTS_ON(False)):
            await self._control(app.LIGHT_OFF, self._light if self.profile.app.off_repeats_color else 0)

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        await self.lights_on_rgb(rgb_color, None)

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        await self.lights_on_rgb(rgb_color, level)

    async def set_light_level(self, level: int) -> None:
        if self._color:
            await self.lights_on_rgb(None, level)
            return
        if not self.profile.light_settings or type(level) is not int or not 0 <= level <= 255:
            raise self._unsupported()
        await self._show_light(_WHITE, level)

    @property
    def _light_times(self) -> tuple[int, int] | None:
        return self.profile.app.light_times if self.profile.light_settings else None

    async def set_light_time(self, value: float) -> None:
        """Keep the time that Save light settings sends."""
        times = self._light_times
        if times is None or not float(value).is_integer() or not times[0] <= value <= times[1]:
            raise self._unsupported()
        self.local.light_time = int(value)
        self.forward_controller_state_updates(LIGHT_TIME(int(value)))

    async def save_light(self) -> None:
        if not self.profile.light_settings:
            raise self._unsupported()
        link = self._live()
        saved = self._light
        await self._command(
            lambda: self.local.counters.setting(app.LIGHT_TIME, self.local.light_time), link=link
        )
        await self._pause(self.profile.app.light_save_delay_ms)
        await self._control(app.LIGHT_SAVE, saved, link=link)

    # Massage and heat

    @property
    def supports_massage_timer(self) -> bool:
        return self.profile.page.timed_massage

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.MASSAGE_MINUTES)

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer or minutes not in (0, *app.MASSAGE_MINUTES):
            raise self._unsupported()
        if not minutes:
            await self.massage_off()
            return
        zone = self.local.zone
        await self._timed_massage(zone, self.local.modes[zone], minutes, self.local.forces[zone])

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self.supports_massage_off_control

    async def massage_off(self) -> None:
        zones = self.profile.page.massage
        code = self.profile.page.massage_off
        if not zones or code is None:
            raise self._unsupported()
        updates = [MASSAGE_MODE[zone]("off") for zone in zones]
        if self.supports_massage_timer:
            updates.append(MASSAGE_TIMER_MINUTES(0))

        def commit() -> None:
            self.local.running = None

        with self._sent(*updates, commit=commit):
            await self._control(code)

    async def massage_mode(self, zone: str, mode: int) -> None:
        codes = self.profile.page.massage.get(zone)
        if codes is None or not 0 <= mode <= len(codes):
            raise self._unsupported()
        if not mode:
            await self.massage_off()
            return
        if self.supports_massage_timer:
            await self._timed_massage(zone, mode, self.local.minutes[zone], self.local.forces[zone])
            return
        with self._sent(MASSAGE_MODE[zone](f"mode_{mode}")):
            await self._control(codes[mode - 1])

    async def massage_force(self, zone: str, level: int) -> None:
        """Choose a zone's strength; a running zone restarts with it, as in the app."""
        if (
            not self.supports_massage_timer
            or zone not in self.profile.page.massage
            or not 1 <= level <= len(self.profile.page.forces[zone])
        ):
            raise self._unsupported()
        running = self.local.running
        if running is None or running[0] != zone or asyncio.get_running_loop().time() >= running[1]:
            self.local.forces[zone] = level
            self.forward_controller_state_updates(MASSAGE_FORCE[zone](level))
            return
        await self._timed_massage(zone, self.local.modes[zone], self.local.minutes[zone], level)

    async def _timed_massage(self, zone: str, mode: int, minutes: int, force: int) -> None:
        link = self._live()
        zones = self.profile.page.massage

        def commit() -> None:
            self.local.zone = zone
            self.local.running = zone, asyncio.get_running_loop().time() + minutes * 60
            self.local.modes[zone], self.local.minutes[zone] = mode, minutes

        def commit_force() -> None:
            self.local.forces[zone] = force

        # Starting one zone deselects the others in the app.
        with self._sent(
            *(MASSAGE_MODE[key](f"mode_{mode}" if key == zone else "off") for key in zones),
            MASSAGE_TIMER_MINUTES(minutes),
            commit=commit,
        ):
            await self._control(zones[zone][mode - 1], minutes * 60, link=link)
        await self._pause(self.profile.app.force_delay_ms[zone])
        with self._sent(MASSAGE_FORCE[zone](force), commit=commit_force):
            await self._control(*self.profile.page.forces[zone][force - 1], link=link)

    async def set_heat(self, level: int, zone: str = "all") -> None:
        codes = self.profile.page.heat.get(zone, ())
        if not 0 <= level < len(codes):
            raise self._unsupported()
        with self._sent(HEAT[zone](_heat_option(level))):
            await self._control(codes[level])

    async def _read_heat(self) -> None:
        """Ask for the level of each heated side, as the app does when its page opens."""
        link, counters = self._live(), self.local.counters
        assert isinstance(counters, easyctrl.Counters)
        for zone, delay in zip(self.profile.page.heat, app.HEAT_QUERY_DELAYS_MS, strict=True):
            await self._pause(delay)
            await self._command(
                lambda code=app.HEAT_STATUS[zone]: counters.read(code), link=link
            )

    # Clocks

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.profile.clocks:
            return None
        return AlarmCapability(
            weekdays=True, slots=self.profile.app.clocks, wake_actions=("none", "backrest"), massage=True
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        super().validate_alarm(alarm)
        if not alarm.enabled:
            return
        if not alarm.weekdays:
            raise invalid("relax_remote_clock_repeat")
        if alarm.slot == 2 and (alarm.wake_action != "none" or alarm.massage):
            raise invalid("relax_remote_sleep_clock")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link = self._live()
        countdown, function, delete = app.CLOCKS[alarm.slot - 1]
        if not alarm.enabled:
            await self._control(delete, link=link)
            return
        days = 0

        def time_left() -> bytes:
            # Connecting or a queued command can delay this frame, so count from now.
            nonlocal days
            seconds, days = easyctrl.alarm_values(
                alarm.hour, alarm.minute, alarm.weekdays, dt_util.now()
            )
            return self.local.counters.control(countdown, seconds)

        chosen = (
            app.SLEEP_CLOCK_FUNCTION
            if alarm.slot == 2
            else _FUNCTION[alarm.wake_action == "backrest", alarm.massage]
        )
        await self._send(time_left, link)
        await self._pause(app.CLOCK_DELAY_MS)
        await self._control(function, chosen | days << 8, link=link)

    # Sleep countdown

    @property
    def _sleep_timer(self) -> bool:
        return self.profile.app.sleep_timer and self.profile.clocks

    async def set_sleep_minutes(self, value: float) -> None:
        """Keep the minutes that turning on the sleep countdown sends."""
        low, high = app.SLEEP_MINUTES
        if not self._sleep_timer or not float(value).is_integer() or not low <= value <= high:
            raise self._unsupported()
        self.local.sleep_minutes = int(value)
        self.forward_controller_state_updates(SLEEP_MINUTES(int(value)))

    async def set_sleep_timer(self, enabled: bool) -> None:
        if not self._sleep_timer:
            raise self._unsupported()
        link = self._live()
        countdown, function, delete = app.SLEEP_TIMER
        with self._sent(SLEEP_TIMER(enabled)):
            if not enabled:
                await self._control(delete, link=link)
                return
            try:
                await self._control(countdown, self.local.sleep_minutes * 60, link=link)
                await self._pause(app.CLOCK_DELAY_MS)
            except asyncio.CancelledError:
                note_frame_skipped()
                raise
            await self._control(function, app.SLEEP_CLOCK_FUNCTION, link=link)

    # Storage bed password

    async def send_password(self, password: str, *, change: bool) -> None:
        """Enter or change the storage bed's password and check the bed's answer."""
        counters = self.local.counters
        if not self.profile.password or not isinstance(counters, codec.Counters):
            raise self._unsupported()
        try:
            value = codec.password_value(password)
        except ValueError:
            raise invalid("relax_remote_password_format") from None
        self._live()
        if not self._subscribed:
            raise BedNotConnectedError("relax_remote_gatt")
        code = codec.PASSWORD_CHANGE if change else codec.PASSWORD_ENTER
        self._password_replies.clear()
        await self._command(lambda: counters.password(code, value))
        if not await self.await_report(lambda: bool(self._password_replies)):
            if self._coordinator.cancel_command.is_set():
                raise asyncio.CancelledError
            raise invalid("relax_remote_password_no_answer")
        if not self._password_replies[-1]:
            raise invalid(
                "relax_remote_password_timeout" if change else "relax_remote_password_refused"
            )

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if codec.is_password(command):
            return {"redacted": True, "length": len(command), "action": "Storage bed password"}
        return super()._format_command_trace_payload(command)

    # Entities

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            spec
            for name, label in _PRESET_BUTTONS.items()
            if name in self.profile.page.presets
            and (
                spec := catalog_button(
                    f"relax_remote_{name}",
                    label,
                    lambda ctrl, name=name: require_controller(ctrl, RelaxRemoteController).preset(
                        name
                    ),
                    kind=Kind.PRESET,
                    # A side's preset moves one half of this bed.
                    combine_sides=name not in ("lull_left", "lull_right"),
                )
            )
        ]
        buttons += [
            save_button(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                partial(_save_memory, slot),
                enforce_confirmation=True,
            )
            for slot in range(1, self.memory_slot_count + 1)
        ]
        if self.profile.light_settings:
            buttons.append(
                ControllerButtonSpec(
                    "relax_remote_save_light",
                    "Save light settings",
                    lambda ctrl: require_controller(ctrl, RelaxRemoteController).save_light(),
                    translation_key="easyctrl_save_light",
                    requires_confirmation=True,
                    card=CARD_LIGHTING,
                )
            )
        return tuple(buttons)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = [
            ControllerSelectSpec(
                f"relax_remote_{zone}_massage",
                _MODE_NAMES[zone],
                MASSAGE_MODE[zone],
                (
                    *(("off",) if self.supports_massage_off_control else ()),
                    *(f"mode_{mode}" for mode in range(1, len(codes) + 1)),
                ),
                lambda ctrl, value, zone=zone: require_controller(
                    ctrl, RelaxRemoteController
                ).massage_mode(zone, 0 if value == "off" else int(value[-1])),
                card=CARD_MASSAGE,
            )
            for zone, codes in self.profile.page.massage.items()
        ]
        specs += [
            ControllerSelectSpec(
                str(HEAT[zone]),
                str(HEAT[zone]),
                HEAT[zone],
                tuple(_heat_option(level) for level in range(len(codes))),
                lambda ctrl, value, zone=zone: require_controller(
                    ctrl, RelaxRemoteController
                ).set_heat(0 if value == "off" else int(value[-1]), zone),
                card=CARD_CLIMATE,
            )
            for zone, codes in self.profile.page.heat.items()
        ]
        return tuple(specs)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs = [
            ControllerNumberSpec(
                f"relax_remote_{zone}_force",
                _FORCE_NAMES[zone],
                MASSAGE_FORCE[zone],
                1,
                len(self.profile.page.forces[zone]),
                1,
                lambda ctrl, value, zone=zone: require_controller(
                    ctrl, RelaxRemoteController
                ).massage_force(zone, int(value)),
                assumed_state=True,
                card=CARD_MASSAGE,
            )
            for zone in (self.profile.page.massage if self.supports_massage_timer else ())
        ]
        if self._light_times:
            low, high = self._light_times
            specs.append(
                ControllerNumberSpec(
                    "relax_remote_light_time",
                    "relax_remote_light_time",
                    LIGHT_TIME,
                    low,
                    high,
                    1,
                    lambda ctrl, value: require_controller(
                        ctrl, RelaxRemoteController
                    ).set_light_time(value),
                    assumed_state=True,
                    card=CARD_LIGHTING,
                )
            )
        if self._sleep_timer:
            low, high = app.SLEEP_MINUTES
            specs.append(
                ControllerNumberSpec(
                    "relax_remote_sleep_minutes",
                    "easyctrl_sleep_minutes",
                    SLEEP_MINUTES,
                    low,
                    high,
                    1,
                    lambda ctrl, value: require_controller(
                        ctrl, RelaxRemoteController
                    ).set_sleep_minutes(value),
                    native_unit_of_measurement="min",
                    assumed_state=True,
                )
            )
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._sleep_timer:
            return ()
        return (
            ControllerSwitchSpec(
                "relax_remote_sleep_timer",
                "easyctrl_sleep",
                lambda ctrl, enabled: require_controller(
                    ctrl, RelaxRemoteController
                ).set_sleep_timer(enabled),
                SLEEP_TIMER,
                assumed_state=True,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = [
            sleep_rate_sensor_spec(rate, str(RATES[side, rate]), RATES[side, rate], side)
            for side in (_SIDES if self.profile.sleep_rates else ())
            for rate in _RATES
        ]
        if self.profile.page.climate:
            specs += [
                ControllerStateSensorSpec(
                    str(key),
                    str(key),
                    key,
                    icon,
                    native_unit_of_measurement=unit,
                    entity_registry_enabled_default=True,
                    card=CARD_CLIMATE,
                    state_class=SensorStateClass.MEASUREMENT,
                    entity_category=None,
                    device_class=device_class,
                )
                for key, icon, unit, device_class in (
                    (
                        TEMPERATURE,
                        "mdi:thermometer",
                        UnitOfTemperature.CELSIUS,
                        SensorDeviceClass.TEMPERATURE,
                    ),
                    (HUMIDITY, "mdi:water-percent", PERCENTAGE, SensorDeviceClass.HUMIDITY),
                )
            ]
        return tuple(specs)

    # Session

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        await self.start_notify()
        if app.HEAT_STATUS.keys() <= self.profile.page.heat.keys():
            await self._read_heat()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link:
            return
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError("relax_remote_gatt")
        link = select_link(client, self.profile.app)
        self.write_response = "write-without-response" not in link.write.properties
        self._link = link
        if not self.profile.app.subscribes or not {"notify", "indicate"}.intersection(
            link.notify.properties
        ):
            return
        try:
            await client.start_notify(link.notify, lambda _, data: self._receive(link, data))
            self._live(link)
        except BaseException:
            self.on_disconnect()
            raise
        self._subscribed = True

    def _receive(self, link: Link, data: bytearray) -> None:
        if not self._current(link):
            return
        packet = bytes(data)
        self.forward_raw_notification(carrier.NOTIFY, packet)
        if (accepted := codec.password_reply(packet)) is not None:
            self._password_replies.append(accepted)
        if self.profile.page.climate and (climate := codec.climate(packet)):
            temperature, humidity = climate
            self.forward_controller_state_updates(TEMPERATURE(temperature), HUMIDITY(humidity))
        if self.profile.sleep_rates and (rates := codec.sleep_rates(packet)):
            side, heart, breathing = rates
            # An empty side has no rate.
            self.forward_controller_state_updates(
                RATES[side, "heart_rate"](heart or None),
                RATES[side, "breathing_rate"](breathing or None),
            )
        if (status := easyctrl.parse(packet)) is not None:
            zone, level = _HEAT_REPORTS.get(status[0]), status[1]
            if zone and isinstance(level, int) and level < len(self.profile.page.heat.get(zone, ())):
                self.forward_controller_state_updates(HEAT[zone](_heat_option(level)))

    def on_disconnect(self) -> None:
        self._link = None
        self._subscribed = False
        # The app counts its STOP even when the link is gone, so the same key held after
        # a reconnect is a new press there.
        self.local.counters.forget_held()
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None),
            UNDER_BED_LIGHTS_RGB(None),
            LIGHT_LEVEL(None),
            *(key(None) for key in HEAT.values()),
            MASSAGE_TIMER_MINUTES(None),
            SLEEP_TIMER(None),
            TEMPERATURE(None),
            HUMIDITY(None),
            *(key(None) for key in (*MASSAGE_MODE.values(), *MASSAGE_FORCE.values())),
            *(key(None) for key in RATES.values()),
        )

    async def stop_notify(self) -> None:
        link, subscribed = self._link, self._subscribed
        self.on_disconnect()
        if link and subscribed and self.client is link.client and link.client.is_connected:
            await link.client.stop_notify(link.notify)


async def build_controller(ctx: BuildContext) -> RelaxRemoteController:
    model = app.model(ctx.bed_type, ctx.variant)
    if model is None:
        raise invalid("relax_remote_model")
    return RelaxRemoteController(ctx.coordinator, model)
