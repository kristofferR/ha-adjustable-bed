"""Purple Powerbase app: one app over Reverie's Protocol 108 and Protocol 110 modules.

The app picks the protocol from the connected service, and the advertised name sets
the massage step and marks the older 108 module.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from abc import abstractmethod
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, ClassVar, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import memory_card
from ...codec import reverie as codec
from ...command_scheduler import Delivery, delivered
from ...const import (
    REVERIE_NIGHTSTAND_FOOT_POSITION_UUID,
    REVERIE_NIGHTSTAND_FOOT_WAVE_UUID,
    REVERIE_NIGHTSTAND_HEAD_POSITION_UUID,
    REVERIE_NIGHTSTAND_HEAD_WAVE_UUID,
    REVERIE_NIGHTSTAND_LED_UUID,
    REVERIE_NIGHTSTAND_LINEAR_FOOT_UUID,
    REVERIE_NIGHTSTAND_LINEAR_HEAD_UUID,
    REVERIE_NIGHTSTAND_LINEAR_LUMBAR_UUID,
    REVERIE_NIGHTSTAND_LUMBAR_UUID,
    REVERIE_NIGHTSTAND_PRESETS_UUID,
    REVERIE_NIGHTSTAND_SERVICE_UUID,
    REVERIE_SERVICE_UUID,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import ExecutionCapabilities
from ...profiles import purple_powerbase as app
from ...state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import massage_button
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from ..lifecycle import CapabilitySnapshotPolicy, ControllerSession
from .comfort import ReverieComfortActions, ReverieComfortRequest, RoutineSteps
from .controller import (
    FOOT_POSITION,
    HEAD_POSITION,
    MASSAGE_FOOT_INTENSITY,
    MASSAGE_HEAD_INTENSITY,
    ReverieCommands,
    ReverieController,
)
from .nightstand import (
    NotifyHandler,
    ReverieNightstandCommands,
    ReverieNightstandController,
)
from .profiles import REVERIE_MODEL_PROFILES, ReverieModelProfile
from .wave import WAVE_PATTERN

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

POWER_UUID: Final = "db8010b0-f324-29c3-38d1-85c0c2e86885"
ALARM_UUID: Final = "db8010c0-f324-29c3-38d1-85c0c2e86885"
FIRMWARE_UUID: Final = "00001534-1212-efde-1523-785feabcd123"

MAINS_POWER: Final = StateKey[bool | None]("purple_powerbase_mains_power")

type Step = Callable[[], Awaitable[None]]


def base_model(name: str | None, *, third_motor: bool = True) -> ReverieModelProfile:
    """Return the controls the app shows for a base picked in its profile."""
    name = name if name in app.BASES else app.DEFAULT_BASE
    base = app.BASES[name]
    motor = base.third_motor if third_motor else None
    return replace(
        REVERIE_MODEL_PROFILES[name],
        presets=base.comfort,
        memory_positions=base.comfort,
        positions=base.comfort,
        comfort_settings=base.comfort,
        routines=base.comfort,
        alarms=base.comfort,
        massage=base.massage,
        lumbar=motor == "lumbar",
        pillow=motor == "pillow",
        body_tilt=motor == "tilt",
    )


class TimedSteps:
    """The rest of a comfort setting the phone times itself, one bed command per step."""

    def __init__(self, controller: BedController) -> None:
        self._controller = controller
        self._coordinator = controller._coordinator
        self._timers: list[asyncio.TimerHandle] = []
        self._generation = 0
        self._left = 0
        self._release: Callable[[], None] | None = None

    def start(self, steps: Sequence[tuple[float, Step]]) -> None:
        """Run each step this many seconds from now, holding the connection until the last."""
        self.cancel()
        if not steps:
            return
        hold = self._coordinator.hold_command_connection()
        hold.__enter__()

        def release() -> None:
            hold.__exit__(None, None, None)

        self._release = release
        loop = asyncio.get_running_loop()
        self._left = len(steps)
        self._timers = [
            loop.call_later(at, self._fire, self._generation, step) for at, step in steps
        ]

    def cancel(self) -> None:
        self._generation += 1
        for timer in self._timers:
            timer.cancel()
        self._timers = []
        release, self._release = self._release, None
        if release is not None:
            release()

    def _fire(self, generation: int, step: Step) -> None:
        sent = False

        def note(delivery: Delivery) -> None:
            nonlocal sent
            sent = delivery is not Delivery.NONE

        async def execute(controller: BedController) -> None:
            if controller is self._controller and generation == self._generation:
                with delivered(note):
                    await step()

        async def run() -> None:
            try:
                # A command that replaces this one while it waits ends it without an
                # error, so queue the part again until it went out or was called off.
                while generation == self._generation and not sent:
                    await self._coordinator.async_execute_controller_command(
                        execute,
                        cancel_running=False,
                        resource="reverie:comfort",
                        read_positions_after_operation=False,
                    )
            except Exception:
                _LOGGER.exception("The rest of the comfort setting was not sent")
                if generation == self._generation:
                    self.cancel()
                return
            if generation == self._generation:
                self._left -= 1
                if not self._left:
                    self.cancel()

        self._coordinator.hass.async_create_task(
            run(), "adjustable_bed.reverie_comfort_step"
        )


class PurplePowerbaseControls(BedController, ReverieComfortActions):
    """The app's own behavior on either module; the module's controller sends it."""

    module: ClassVar[app.Module]
    model_id: str
    model: ReverieModelProfile
    # A Tilt base goes to positions for its presets, whether or not the module moves the tilt.
    tilt_base: bool
    receiver: app.Receiver
    receiver_name: str | None
    _timed: TimedSteps

    def _set_app(self, base: str | None, receiver_name: str | None, *, third_motor: bool) -> None:
        self.model_id = base if base in app.BASES else app.DEFAULT_BASE
        self.model = base_model(base, third_motor=third_motor)
        self.tilt_base = app.BASES[self.model_id].third_motor == "tilt"
        self.receiver_name = receiver_name
        named = app.RECEIVERS.get(receiver_name or "")
        self.receiver = (
            named if named is not None and named.module == self.module
            else app.DEFAULT_RECEIVERS[self.module]
        )
        self._timed = TimedSteps(self)

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, Any] | None:
        return {
            "module": self.module,
            "name": self.receiver_name,
            "third_motor": self.model.third_motor is not None,
        }

    # Presets, memories and positions
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def preset_flat(self) -> None:
        await self._preset(app.TILT_FLAT, super().preset_flat)

    async def preset_zero_g(self) -> None:
        await self._preset(app.TILT_ZERO_G, super().preset_zero_g)

    async def preset_anti_snore(self) -> None:
        await self._preset(app.TILT_ANTI_SNORE, super().preset_anti_snore)

    async def _preset(self, tilt: app.Setting, command: Step) -> None:
        if self.tilt_base:
            await self._go_to(tilt)
        else:
            self._timed.cancel()
            await command()

    async def preset_memory(self, memory_num: int) -> None:
        self._timed.cancel()
        await super().preset_memory(memory_num)

    async def set_motor_position(self, motor: str, position: int) -> None:
        self._timed.cancel()
        low = -100 if motor == "lumbar" and self.model.body_tilt else 0
        await super().set_motor_position(motor, max(low, min(100, position)))

    # Comfort settings and routines
    @property
    def _third_range(self) -> tuple[int, int] | None:
        """The third motor's range as shown: a Tilt base counts from level."""
        if self.model.third_motor is None:
            return None
        return (-100, 100) if self.model.body_tilt else (0, 100)

    def _third_to_wire(self, position: int | None) -> int:
        """Return the module's own third position; left out, the motor is level or down."""
        if not self.tilt_base:
            return position or 0
        return ReverieNightstandController._body_tilt_to_wire(position or 0)

    @property
    @abstractmethod
    def _phone_timed(self) -> bool:
        """Whether a comfort setting goes out in parts over time, not in one write."""

    def _require_lasting_link(self) -> None:
        """Refuse a setting whose later parts a one-side-at-a-time pair would cut off."""
        if self._phone_timed:
            self._coordinator.require_persistent_command_connection("long_action_needs_connection")

    def validate_comfort_request(self, request: ReverieComfortRequest) -> None:
        self._validate_composer_values(request)
        self._require_lasting_link()

    def validate_routine(self, steps: RoutineSteps) -> None:
        self._require_comfort()
        super().validate_routine(steps)

    def _require_comfort(self) -> None:
        if not self.model.comfort_settings:
            raise invalid("purple_powerbase_comfort_none", device_name=self._coordinator.name)

    def _validate_composer_values(self, request: ReverieComfortRequest) -> None:
        self._require_comfort()
        device_name = self._coordinator.name
        ranges = {"head_position": (0, 100), "foot_position": (0, 100)}
        if self._third_range is not None:
            ranges["lumbar_position"] = self._third_range
        if self.model.massage:
            ranges |= {"head_massage": (0, 10), "foot_massage": (0, 10)}
        for name in ("lumbar_position", "head_massage", "foot_massage", "timer_byte", "mode"):
            if name not in ranges and getattr(request, name) is not None:
                raise invalid(
                    "purple_powerbase_comfort_option", device_name=device_name, option=name
                )
        for name, (low, high) in ranges.items():
            value = getattr(request, name)
            if value is None:
                raise invalid(
                    "purple_powerbase_comfort_incomplete",
                    device_name=device_name, options=", ".join(ranges),
                )
            if not low <= value <= high:
                raise invalid(
                    "alarm_value_out_of_range",
                    device_name=device_name, option=name, min=str(low), max=str(high),
                )

    async def _go_to(self, setting: app.Setting) -> None:
        self._require_lasting_link()
        self._timed.cancel()
        await self._apply_setting(setting)

    async def _apply_composer_values(self, request: ReverieComfortRequest) -> None:
        await self._go_to(app.Setting(
            request.head_position or 0,
            request.foot_position or 0,
            self._third_to_wire(request.lumbar_position),
            request.head_massage if self.model.massage else None,
            request.foot_massage if self.model.massage else None,
        ))

    @abstractmethod
    async def _apply_setting(self, setting: app.Setting) -> None:
        """Move to a comfort setting now."""

    # Alarms the bed stores
    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.model.alarms or self.receiver.old:
            return None
        limits = [("head_position", 0, 100), ("foot_position", 0, 100)]
        if (third := self._third_range) is not None:
            limits.append(("lumbar_position", *third))
        return AlarmCapability(
            slots=app.ALARM_SLOTS if self.module == "110" else 1,
            massage_levels=10 if self.model.massage else 0,
            position_limits=tuple(limits),
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled:
            if alarm.head_position is None or alarm.foot_position is None:
                raise invalid("purple_powerbase_alarm_positions")
        elif self.module == "108":
            raise invalid("purple_powerbase_alarm_no_off")
        elif alarm.slot_provided:
            raise invalid("purple_powerbase_alarm_clears_all")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        await self._store_alarm(
            alarm.seconds_until(dt_util.now()) if alarm.enabled else None,
            alarm.slot,
            app.Setting(
                alarm.head_position or 0,
                alarm.foot_position or 0,
                self._third_to_wire(alarm.lumbar_position),
                alarm.head_massage_level,
                alarm.foot_massage_level,
            ),
        )

    @abstractmethod
    async def _store_alarm(self, seconds: int | None, slot: int, setting: app.Setting) -> None:
        """Store the alarm due in ``seconds``, or clear the stored alarms."""

    # Buttons
    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda ctrl: ctrl.program_memory(slot),
                translation_key=f"program_memory_{slot}",
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
                requires_confirmation=True,
                enforce_confirmation=True,
                icon="mdi:content-save",
                card=memory_card(slot, save=True),
            )

        buttons = [save(slot) for slot in sorted(self.memory_slots_programmed_by_presets)]
        if self.model.massage:
            buttons.append(massage_button(
                "purple_powerbase_full_body",
                "Full body massage",
                lambda ctrl: require_controller(ctrl, PurplePowerbaseControls)._full_body(),
            ))
        buttons.append(ControllerButtonSpec(
            "purple_powerbase_identify",
            "Identify bed",
            lambda ctrl: require_controller(ctrl, PurplePowerbaseControls)._identify(),
            "mdi:bed-outline",
            "purple_powerbase_identify",
            diagnostic=True,
        ))
        return tuple(buttons)

    @abstractmethod
    async def _full_body(self) -> None:
        """Start both massage motors at the app's middle level."""

    @abstractmethod
    async def _identify(self) -> None:
        """Vibrate the bed and switch its light for two seconds, to tell two beds apart."""

    identify_seconds = app.TEST_S

    async def _identify_pause(self) -> None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(self._coordinator.cancel_command.wait(), self.identify_seconds)


class PurplePowerbase108Controller(PurplePowerbaseControls, ReverieController):
    """The app on a 108 module: one characteristic, checksummed frames."""

    module = "108"
    travel = app.TRAVEL_108
    light_toggle = [0x5B]
    # The app shows the module's own 0-100.
    head_scale = 1.0
    foot_scale = 1.0
    _phone_timed = True

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, base: str | None, receiver_name: str | None
    ) -> None:
        super().__init__(coordinator, model=base)
        # This module has no third motor, whatever the base.
        self._set_app(base, receiver_name, third_motor=False)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        session.persist_capability_snapshot()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(replace(spec, max_angle=100) for spec in super().motor_control_specs)

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        if not self.model.positions:
            return ()
        return tuple(
            build_position_number_spec(axis, max_value=100, unit=POSITION_UNIT_PERCENT)
            for axis in ("back", "legs")
        )

    @property
    def supports_massage_mode_step_control(self) -> bool:
        # The wave select has the app's four buttons.
        return False

    def _parse_position_data(self, data: bytearray) -> None:
        if len(data) == 8 and self.receiver.old:
            data = bytearray((codec.PREFIX, *data))
        if data[:1] == bytes((codec.PREFIX,)):
            super()._parse_position_data(data)

    def _cancel_comfort_progression(self) -> None:
        super()._cancel_comfort_progression()
        self._timed.cancel()

    async def _move_linear(self, command_bytes: list[int]) -> None:
        self._timed.cancel()
        await super()._move_linear(command_bytes)

    def _position(self) -> tuple[int | None, int | None]:
        state = self._coordinator.controller_state
        return state.get(HEAD_POSITION), state.get(FOOT_POSITION)

    async def _send(
        self, command: list[int], *, cancel_event: asyncio.Event | None = None
    ) -> None:
        await self.write_command(codec.frame(command), cancel_event=cancel_event)

    def _staged_steps(self, setting: app.Setting) -> tuple[list[tuple[float, Step]], float]:
        """Return the setters and the time the phone allows for the whole setting."""
        current = self._position()
        head_s, foot_s = self.travel.seconds(current, (setting.head, setting.foot))
        massage_at = head_s + foot_s + 1.5 if head_s or foot_s else 0.0
        steps: list[tuple[float, Step]] = []
        if current[0] != setting.head:
            steps.append((0.0, partial(self._send, ReverieCommands.motor_head(setting.head))))
        if current[1] != setting.foot:
            steps.append(
                (head_s + 1.0, partial(self._send, ReverieCommands.motor_feet(setting.foot)))
            )
        for zone, level, at in (
            ("head", setting.head_massage, massage_at),
            ("foot", setting.foot_massage, massage_at + 0.5),
        ):
            if level is not None and self.model.massage:
                steps.append((at, partial(self.set_massage_intensity, zone, level)))
        return steps, head_s + foot_s + 2

    async def _apply_setting(self, setting: app.Setting) -> None:
        """Send the head now and time the rest, leaving out an axis already there."""
        steps, _ = self._staged_steps(setting)
        await self._start_steps(steps)

    async def _start_steps(self, steps: list[tuple[float, Step]]) -> None:
        self._cancel_comfort_progression()
        now = [step for at, step in steps if at == 0.0]
        self._timed.start([(at, step) for at, step in steps if at > 0.0])
        try:
            for step in now:
                await step()
        except BaseException:
            self._timed.cancel()
            raise

    async def _store_alarm(self, seconds: int | None, slot: int, setting: app.Setting) -> None:
        if seconds is None:
            raise invalid("purple_powerbase_alarm_no_off")
        head_s, foot_s = self.travel.seconds(self._position(), (setting.head, setting.foot))
        massage_at = head_s + foot_s + 1.5 if head_s or foot_s else 0.0
        for frame in codec.stored_alarm(
            seconds,
            (setting.head, setting.foot),
            (setting.head_massage or 0, setting.foot_massage or 0),
            (int(head_s) + 1, int(massage_at), int(massage_at + 0.5)),
        ):
            await self.write_command(frame)

    async def _full_body(self) -> None:
        level = app.FULL_BODY_LEVEL
        await self.set_massage_intensity("head", level)
        await self.set_massage_intensity("foot", level)

    async def _identify(self) -> None:
        lit = False

        async def restore() -> None:
            await self._send(ReverieCommands.STOP_MASSAGE, cancel_event=asyncio.Event())
            self._massage_head_level = self._massage_foot_level = self._massage_wave_level = 0
            self.forward_controller_state_updates(
                MASSAGE_HEAD_INTENSITY(0), MASSAGE_FOOT_INTENSITY(0), WAVE_PATTERN("off")
            )
            if lit:
                await self._send(self.light_toggle, cancel_event=asyncio.Event())

        async with self.releasing(restore):
            await self._send(ReverieCommands.massage_foot(min(10, self._massage_foot_level + 1)))
            lit = True
            await self._send(self.light_toggle)
            await self._identify_pause()


class PurplePowerbase110Controller(PurplePowerbaseControls, ReverieNightstandController):
    """The app on a 110 module: one characteristic per function."""

    module = "110"
    travel = app.TRAVEL_110

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        base: str | None,
        receiver_name: str | None,
        third_motor: bool = True,
    ) -> None:
        super().__init__(coordinator, model=base)
        self._set_app(base, receiver_name, third_motor=third_motor)
        self.massage_step = self.receiver.massage_step
        # The app switches the light on and off only.
        self._rgb_light = False
        self._timed_comfort = False

    async def async_discover_capabilities(self) -> None:
        """Nothing here depends on the RGB characteristic."""

    def _has(self, char_uuid: str) -> bool:
        services = self.client.services if self.client is not None else None
        return services is not None and services.get_characteristic(char_uuid) is not None

    async def async_on_connect(self, session: ControllerSession) -> None:
        firmware = await self._read(FIRMWARE_UUID)
        # The version is stored minor first.
        self._timed_comfort = (*reversed(firmware[:2]),) == app.TIMED_FIRMWARE
        self._handle_power(None, bytearray(await self._read(POWER_UUID)))
        await super().async_on_connect(session)

    async def _read(self, char_uuid: str) -> bytes:
        if self.client is None or not self._has(char_uuid):
            return b""
        try:
            async with self._ble_lock:
                return bytes(await self.client.read_gatt_char(char_uuid))
        except BleakError as err:
            _LOGGER.debug("Could not read %s: %s", char_uuid, err)
            return b""

    def extra_notifications(self) -> tuple[tuple[str, NotifyHandler], ...]:
        return tuple(
            (uuid, handler)
            for uuid, handler in (
                (REVERIE_NIGHTSTAND_LED_UUID, self._handle_light),
                (POWER_UUID, self._handle_power),
            )
            if self._has(uuid)
        )

    def _handle_light(self, _sender: Any, data: bytearray) -> None:
        if data:
            self._light_brightness = min(data[0], 100)
            self.forward_controller_state_updates(
                LIGHT_LEVEL(self._light_brightness), UNDER_BED_LIGHTS_ON(data[0] != 0)
            )

    def _handle_power(self, _sender: Any, data: bytearray) -> None:
        if data:
            self.forward_controller_state_update(MAINS_POWER, data[0] == 1)

    @property
    def controller_state_binary_sensor_specs(
        self,
    ) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                key="purple_powerbase_mains_power",
                translation_key="purple_powerbase_mains_power",
                state_key=MAINS_POWER,
                icon=None,
                device_class=BinarySensorDeviceClass.PLUG,
            ),
        )

    @property
    def execution(self) -> ExecutionCapabilities:
        """One write per press, then a release that reaches every motor."""
        return ExecutionCapabilities(hold="latched")

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, hold=replace(spec.hold, stop_scope="side")) if spec.hold else spec
            for spec in super().motor_control_specs
        )

    # Movement: the app releases every motor characteristic at once.
    async def _move_linear(self, char_uuid: str, direction: int) -> None:
        self._timed.cancel()
        await super()._move_linear(char_uuid, direction)

    async def _stop_motors(self, first: str = REVERIE_NIGHTSTAND_LINEAR_HEAD_UUID) -> None:
        """Release all three motors, the one that moved first."""
        self._timed.cancel()
        motors = [
            uuid
            for uuid in (
                REVERIE_NIGHTSTAND_LINEAR_HEAD_UUID,
                REVERIE_NIGHTSTAND_LINEAR_FOOT_UUID,
                REVERIE_NIGHTSTAND_LINEAR_LUMBAR_UUID,
            )
            if uuid != REVERIE_NIGHTSTAND_LINEAR_LUMBAR_UUID or self._has(uuid)
        ]
        failures: list[Exception] = []
        for uuid in sorted(motors, key=lambda uuid: uuid != first):
            try:
                await self._write_to_char(
                    uuid, ReverieNightstandCommands.MOTOR_STOP, cancel_event=asyncio.Event()
                )
            except Exception as err:  # noqa: BLE001 - every motor gets its release
                failures.append(err)
        if failures:
            raise failures[0]

    async def _release_head(self, side: int) -> None:
        await self._stop_motors()

    async def move_legs_stop(self) -> None:
        await self._stop_motors(REVERIE_NIGHTSTAND_LINEAR_FOOT_UUID)

    async def _stop_third_motor(self, motor: str) -> None:
        self._require_third_motor(motor)
        await self._stop_motors(REVERIE_NIGHTSTAND_LINEAR_LUMBAR_UUID)

    async def stop_all(self) -> None:
        self._cancel_routine()
        await self._stop_motors()

    def _cancel_routine(self) -> None:
        super()._cancel_routine()
        self._timed.cancel()

    # Comfort settings
    @property
    def _phone_timed(self) -> bool:
        return self._timed_comfort

    async def _apply_setting(self, setting: app.Setting) -> None:
        if self._timed_comfort:
            await self._apply_timed(setting)
            return
        await self._write_bytes_to_char(
            REVERIE_NIGHTSTAND_PRESETS_UUID, self._setting_frame(setting)
        )

    def _setting_frame(
        self, setting: app.Setting, *, slot: int | None = None, seconds: int = 0
    ) -> bytes:
        return codec.setting(
            setting.head,
            setting.foot,
            setting.third,
            (setting.head_massage or 0) * self.massage_step,
            (setting.foot_massage or 0) * self.massage_step,
            slot=slot,
            seconds=seconds,
        )

    async def _timed_massage(self, zone: str, level: int) -> None:
        await self.set_massage_intensity(zone, level)

    def _travel_origin(self) -> tuple[int | None, int | None]:
        state = self._coordinator.position_data
        current = tuple(
            None if (value := state.get(axis)) is None else round(value)
            for axis in ("back", "legs")
        )
        return current[0], current[1]

    async def _apply_timed(self, setting: app.Setting) -> None:
        """Firmware 1.0: each part is its own write, spaced by the app's travel times."""
        head_s, foot_s = self.travel.seconds(self._travel_origin(), (setting.head, setting.foot))

        def position(char_uuid: str, value: int) -> Step:
            return partial(self._write_to_char, char_uuid, value)

        steps: list[tuple[float, Step]] = [
            (head_s + 1, position(REVERIE_NIGHTSTAND_FOOT_POSITION_UUID, setting.foot))
        ]
        if self.model.third_motor is not None:
            steps.append((
                head_s + foot_s + 1, position(REVERIE_NIGHTSTAND_LUMBAR_UUID, setting.third)
            ))
        if self.model.massage:
            steps += [
                (head_s + foot_s, partial(
                    self._timed_massage, "head", setting.head_massage or 0)),
                (head_s + foot_s + 0.2, partial(
                    self._timed_massage, "foot", setting.foot_massage or 0)),
            ]
        self._timed.start(steps)
        try:
            await self._write_to_char(REVERIE_NIGHTSTAND_HEAD_POSITION_UUID, setting.head)
        except BaseException:
            self._timed.cancel()
            raise

    async def _store_alarm(self, seconds: int | None, slot: int, setting: app.Setting) -> None:
        if seconds is None:
            await self._write_bytes_to_char(ALARM_UUID, codec.CLEAR_ALARMS)
            return
        slot += app.ALARM_FIRST_SLOT - 1
        await self._write_bytes_to_char(
            REVERIE_NIGHTSTAND_PRESETS_UUID,
            self._setting_frame(setting, slot=slot, seconds=seconds),
        )
        await self._write_bytes_to_char(ALARM_UUID, codec.arm_alarm(slot, seconds))

    # Light and massage
    def _light_on_level(self) -> int:
        return ReverieNightstandCommands.LED_ON

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone == "wave" and level == 0:
            # The app ends a wave with Stop massage.
            await self.massage_off()
            return
        await super().set_massage_intensity(zone, level)

    async def massage_off(self) -> None:
        if not self.model.massage:
            raise ValueError(f"Model {self.model_id} does not support massage")
        await settled(self._stop_massage(
            REVERIE_NIGHTSTAND_HEAD_WAVE_UUID, REVERIE_NIGHTSTAND_FOOT_WAVE_UUID,
            pause=app.MASSAGE_GAP_S,
        ))

    async def _stop_massage(self, *zones: str, pause: float = 0.0) -> None:
        """Stop both motors, also when Stop or a new command ends the caller."""
        for index, zone in enumerate(zones):
            if index and pause:
                await asyncio.sleep(pause)
            await self._write_to_char(zone, 0, cancel_event=asyncio.Event())
        self._massage_head_level = self._massage_foot_level = self._massage_wave_level = 0
        self.forward_controller_state_updates(
            MASSAGE_HEAD_INTENSITY(0), MASSAGE_FOOT_INTENSITY(0), WAVE_PATTERN("off")
        )

    async def _full_body(self) -> None:
        await self.set_massage_intensity("head", app.FULL_BODY_LEVEL)
        await asyncio.sleep(app.MASSAGE_GAP_S)
        await self.set_massage_intensity("foot", app.FULL_BODY_LEVEL)

    async def _identify(self) -> None:
        foot = REVERIE_NIGHTSTAND_FOOT_WAVE_UUID
        vibrates = self._has(foot)
        light = await self._read(REVERIE_NIGHTSTAND_LED_UUID)
        was_on = bool(light and light[0])
        levels = (ReverieNightstandCommands.LED_OFF, ReverieNightstandCommands.LED_ON)

        async def restore() -> None:
            if vibrates:
                await self._stop_massage(foot, REVERIE_NIGHTSTAND_HEAD_WAVE_UUID)
            await self._write_to_char(
                REVERIE_NIGHTSTAND_LED_UUID, levels[was_on], cancel_event=asyncio.Event()
            )

        async with self.releasing(restore):
            if vibrates:
                raw = next(iter(await self._read(foot)), 0)
                top = 10 * self.massage_step
                await self._write_to_char(foot, min(top, raw + self.massage_step))
            await self._write_to_char(REVERIE_NIGHTSTAND_LED_UUID, levels[not was_on])
            await self._identify_pause()


async def build_controller(ctx: BuildContext) -> PurplePowerbaseControls:
    """Build the controller for the module the bed has, as the app does after connecting."""
    stored = ctx.stored_capabilities(ctx.bed_type) or {}
    advertised = (ctx.advertisement_local_name, ctx.live_device_name, ctx.advertisement_name)
    name = next((name for name in advertised if name in app.RECEIVERS), stored.get("name"))
    third_motor = stored.get("third_motor") is not False
    if ctx.client is None:
        module = stored.get("module") or getattr(app.RECEIVERS.get(name or ""), "module", None)
    else:
        services = ctx.client.services
        module = None
        if services is not None and services.get_service(REVERIE_SERVICE_UUID) is not None:
            module = "108"
        if services is not None and services.get_service(REVERIE_NIGHTSTAND_SERVICE_UUID) is not None:
            module = "110"
            third_motor = (
                services.get_characteristic(REVERIE_NIGHTSTAND_LINEAR_LUMBAR_UUID) is not None
                and services.get_characteristic(REVERIE_NIGHTSTAND_LUMBAR_UUID) is not None
            )
        if module is None:
            raise BedNotConnectedError("purple_powerbase_receiver")
    if module == "108":
        return PurplePowerbase108Controller(
            ctx.coordinator, base=ctx.variant, receiver_name=name
        )
    return PurplePowerbase110Controller(
        ctx.coordinator, base=ctx.variant, receiver_name=name, third_motor=third_motor
    )
