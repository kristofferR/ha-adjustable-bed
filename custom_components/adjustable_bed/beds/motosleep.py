"""MotoSleep, Power Bob, and MOTO adjustable-bed controller."""

from __future__ import annotations

import asyncio
import logging
from math import floor
from typing import TYPE_CHECKING, Final, cast

from ..card import CARD_LIGHTING
from ..codec.motomotion import TIMER_PREFIX, ascii_command, binary_command, letter_command
from ..const import MOTOSLEEP_CHAR_UUID
from ..controller_state import StateKey, StateUpdate
from ..errors import invalid
from ..profiles.motosleep import (
    MOTION_TIMER_DELAY_MS,
    MOTION_TIMER_MAX_SECONDS,
    MOTION_TIMER_REGISTER,
    RGB_REGISTERS,
    RGB_STEP_MS,
    Command,
    MotoSleepProfile,
    MotoSleepTransport,
    resolve_motosleep_profile,
)
from ..state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from .base import BedController, require_controller
from .builder import BuildContext
from .entity_specs import ControllerNumberSpec, MotorCommandCallable, MotorControlSpec

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

MOTION_TIMER: Final = StateKey[int | None]("power_bob_motion_sensor_timer")
_FFE1 = "0000ffe1-0000-1000-8000-00805f9b34fb"
_FFF1 = "0000fff1-0000-1000-8000-00805f9b34fb"


class MotoSleepController(BedController):
    """Profile-driven controller matching both shipped HHC applications."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, device_name: str | None = None
    ) -> None:
        super().__init__(coordinator)
        self._device_name = device_name or coordinator.ble_device_name
        self.profile: MotoSleepProfile = resolve_motosleep_profile(self._device_name)
        self._write_with_response = self.profile.write_with_response
        _LOGGER.info(
            "MotoSleep local name %r resolved to profile %s",
            self._device_name,
            self.profile.profile_id,
        )

    @property
    def control_characteristic_uuid(self) -> str:
        """Prefer the app's FFE1 role, with its FFF1 fallback."""
        client = self.client
        if client is not None and client.services:
            for candidate in (_FFE1, _FFF1):
                for service in client.services:
                    for characteristic in service.characteristics:
                        if str(characteristic.uuid).lower() == candidate:
                            return str(characteristic.uuid)
        return MOTOSLEEP_CHAR_UUID

    @property
    def auto_stops_on_idle(self) -> bool:
        return self.profile.stop is None

    @property
    def supports_stop_all(self) -> bool:
        return self.profile.stop is not None

    @property
    def supports_preset_flat(self) -> bool:
        return "flat" in self.profile.presets

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.profile.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.profile.presets

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.profile.presets

    @property
    def supports_preset_swing(self) -> bool:
        return self.profile.swing is not None

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.profile.memory_recall)

    @property
    def memory_slot_count(self) -> int:
        return len(self.profile.memory_recall)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self.profile.memory_save)

    @property
    def supports_lights(self) -> bool:
        return self.profile.light_toggle is not None or self.profile.rgb_light

    @property
    def supports_light_color_control(self) -> bool:
        return self.profile.rgb_light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.light_toggle is not None

    @property
    def supports_light_level_control(self) -> bool:
        # Power Bob's brightness is the colour's HSV value: it scales the channels.
        return self.profile.rgb_light and self.profile.transport is MotoSleepTransport.POWER_BOB_ASCII

    @property
    def light_level_max(self) -> int:
        return 255

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        # Power Bob shows its remote light button beside the Settings RGB page.
        return self.profile.transport is MotoSleepTransport.POWER_BOB_ASCII

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.profile.rgb_light else None

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return (255, 255, 255) if self.profile.rgb_light else None

    @property
    def supports_discrete_light_control(self) -> bool:
        # RGB channels are absolute: a non-zero colour turns the LEDs on and
        # three zero channels turn them off.  Treat that as discrete power so
        # Home Assistant does not try the unrelated $A toggle on RGB profiles.
        return self.profile.rgb_light

    @property
    def supports_explicit_light_on_control(self) -> bool:
        # set_light_color() itself is the idempotent on operation.  Returning
        # False avoids sending the three RGB channels twice on turn-on.
        return False

    @property
    def supports_massage(self) -> bool:
        return bool(self.profile.massage)

    @property
    def supports_synchro(self) -> bool:
        return self.profile.synchro is not None

    @property
    def supports_auxiliary_action(self) -> bool:
        return self.profile.auxiliary_action is not None

    @property
    def auto_enable_massage(self) -> bool:
        """Expose app-proven massage controls without a legacy manual toggle."""
        return bool(self.profile.massage)

    @property
    def supports_massage_off_control(self) -> bool:
        return "off" in self.profile.massage

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return "head_toggle" in self.profile.massage

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return {"head_up", "head_down"} <= self.profile.massage.keys()

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return "foot_toggle" in self.profile.massage

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return {"foot_up", "foot_down"} <= self.profile.massage.keys()

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self.profile.motors

    @property
    def has_neck_support(self) -> bool:
        return "neck" in self.profile.motors

    @property
    def has_tilt_support(self) -> bool:
        return "tilt" in self.profile.motors

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Expose exactly the actuators rendered by the resolved app page."""

        def _open(key: str) -> MotorCommandCallable:
            async def command(controller: BedController) -> None:
                await cast(MotoSleepController, controller)._move_motor(key, True)

            return command

        def _close(key: str) -> MotorCommandCallable:
            async def command(controller: BedController) -> None:
                await cast(MotoSleepController, controller)._move_motor(key, False)

            return command

        async def _stop(controller: BedController) -> None:
            await cast(MotoSleepController, controller)._send_stop()

        return tuple(
            MotorControlSpec(
                key=key,
                translation_key=key,
                open_fn=_open(key),
                close_fn=_close(key),
                stop_fn=_stop,
                max_angle=45 if key in {"legs", "feet", "tilt"} else 68,
            )
            for key in self.profile.motors
        )

    def _encode_action(self, action: Command, data: int = 0) -> bytes:
        if self.profile.transport is MotoSleepTransport.MOTO_BINARY:
            if not isinstance(action, int):
                raise TypeError("MOTO binary actions must be integers")
            return binary_command(action, data)

        if not isinstance(action, str):
            raise TypeError("HHC actions must be one ASCII character")
        # The APK's wrapped path also drops the special $z query.  The
        # integration does not send that initialization-only action.
        wrapped = (
            self.profile.transport is MotoSleepTransport.HHC_ASCII and not self.profile.raw_hhc
        )
        return letter_command(action, wrapped=wrapped)

    async def _send_action(
        self,
        action: Command,
        *,
        data: int = 0,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self.write_command(
            self._encode_action(action, data),
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
        )

    async def _send_stop(self) -> None:
        stop = self.profile.stop
        if stop is None:
            return
        action, repeat_count, repeat_delay_ms = stop
        data = 0
        if isinstance(action, tuple):
            action, data = action
        await self._send_action(
            action,
            data=data,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=asyncio.Event(),
        )

    async def _move_motor(self, key: str, upward: bool) -> None:
        pair = self.profile.motors.get(key)
        if pair is None:
            raise NotImplementedError(f"{key} motor is not present on {self.profile.profile_id}")
        try:
            if self.profile.transport is MotoSleepTransport.POWER_BOB_ASCII:
                # Power Bob's repeating ImageButton has no immediate write;
                # its first movement pulse fires after one 100 ms interval.
                await asyncio.sleep(0.1)
            await self._send_action(
                pair[0 if upward else 1],
                repeat_count=self._coordinator.motor_pulse_count,
                repeat_delay_ms=100,
            )
        finally:
            await self._send_stop()

    async def move_head_up(self) -> None:
        await self._move_motor("head" if "head" in self.profile.motors else "back", True)

    async def move_head_down(self) -> None:
        await self._move_motor("head" if "head" in self.profile.motors else "back", False)

    async def move_head_stop(self) -> None:
        await self._send_stop()

    async def move_back_up(self) -> None:
        await self._move_motor("back", True)

    async def move_back_down(self) -> None:
        await self._move_motor("back", False)

    async def move_back_stop(self) -> None:
        await self._send_stop()

    async def move_legs_up(self) -> None:
        await self._move_motor("legs", True)

    async def move_legs_down(self) -> None:
        await self._move_motor("legs", False)

    async def move_legs_stop(self) -> None:
        await self._send_stop()

    async def move_feet_up(self) -> None:
        await self._move_motor("feet" if "feet" in self.profile.motors else "legs", True)

    async def move_feet_down(self) -> None:
        await self._move_motor("feet" if "feet" in self.profile.motors else "legs", False)

    async def move_feet_stop(self) -> None:
        await self._send_stop()

    async def move_neck_up(self) -> None:
        await self._move_motor("neck", True)

    async def move_neck_down(self) -> None:
        await self._move_motor("neck", False)

    async def move_neck_stop(self) -> None:
        await self._send_stop()

    async def move_lumbar_up(self) -> None:
        await self._move_motor("lumbar", True)

    async def move_lumbar_down(self) -> None:
        await self._move_motor("lumbar", False)

    async def move_lumbar_stop(self) -> None:
        await self._send_stop()

    async def move_tilt_up(self) -> None:
        await self._move_motor("tilt", True)

    async def move_tilt_down(self) -> None:
        await self._move_motor("tilt", False)

    async def move_tilt_stop(self) -> None:
        await self._send_stop()

    async def stop_all(self) -> None:
        await self._send_stop()

    async def _preset(self, key: str) -> None:
        action = self.profile.presets.get(key)
        if action is None:
            raise NotImplementedError(f"{key} preset is not present on {self.profile.profile_id}")
        await self._send_action(action)

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_swing(self) -> None:
        if self.profile.swing is None:
            raise NotImplementedError("Swing is not present on this model")
        await self._send_action(self.profile.swing)

    async def set_synchro(self, enabled: bool) -> None:
        if self.profile.synchro is None:
            raise NotImplementedError("Synchronization is not present on this model")
        await self.write_command(ascii_command(self.profile.synchro[0 if enabled else 1]))

    async def auxiliary_action(self) -> None:
        """Send a profile-specific action whose physical label is not proven."""
        if self.profile.auxiliary_action is None:
            raise NotImplementedError("Auxiliary action is not present on this model")
        await self._send_action(self.profile.auxiliary_action)

    async def preset_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= len(self.profile.memory_recall):
            raise ValueError(f"Unsupported memory slot: {memory_num}")
        await self._send_action(self.profile.memory_recall[memory_num - 1])

    async def program_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= len(self.profile.memory_save):
            raise ValueError(f"Unsupported memory slot: {memory_num}")
        await self._send_action(self.profile.memory_save[memory_num - 1])

    async def lights_on(self) -> None:
        if self.profile.rgb_light:
            await self.set_light_color(self._last_light()[0])
            return
        await self.lights_toggle()

    async def lights_off(self) -> None:
        if self.profile.rgb_light:
            await self._write_rgb((0, 0, 0))
            return
        await self.lights_toggle()

    async def lights_toggle(self) -> None:
        if self.profile.light_toggle is None:
            raise NotImplementedError("Light toggle is not present on this model")
        await self._send_action(self.profile.light_toggle)

    def _last_light(self) -> tuple[tuple[int, int, int], int]:
        """The last colour and level sent, kept in published state across reconnects."""
        state = self._coordinator.controller_state
        rgb, level = state.get(UNDER_BED_LIGHTS_RGB), state.get(LIGHT_LEVEL)
        if not (
            isinstance(rgb, tuple) and len(rgb) == 3 and all(type(c) is int for c in rgb)
        ):
            rgb = (255, 255, 255)
        return rgb, level if type(level) is int and 0 < level <= 255 else 255

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if self.supports_light_level_control:
            await self.set_light_color_with_level(rgb_color, self._last_light()[1])
            return
        await self._write_rgb(rgb_color, rgb_color)

    async def set_light_level(self, level: int) -> None:
        await self.set_light_color_with_level(self._last_light()[0], level)

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        if not self.supports_light_level_control:
            raise NotImplementedError("Light brightness is not present on this model")
        red, green, blue = (round(c * level / 255) for c in rgb_color)
        await self._write_rgb((red, green, blue), rgb_color if level else None, LIGHT_LEVEL(level))

    async def _write_rgb(
        self,
        rgb_color: tuple[int, int, int],
        shown: tuple[int, int, int] | None = None,
        *updates: StateUpdate,
    ) -> None:
        """Write the three channels and publish the light as sent: on with ``shown``
        when a channel is lit, otherwise off with the last colour kept.

        The light entity also settles its own commands, so a cut-off write it
        sent shows unknown; this state covers the Light level number.
        """
        if not self.profile.rgb_light:
            raise NotImplementedError("RGB light is not present on this model")
        levels = [int(c / 255 * 120) for c in rgb_color]
        if shown is not None and any(shown) and not any(levels):
            # A lit request below the first step keeps its brightest channels on.
            levels = [1 if c == max(shown) else 0 for c in shown]
        on = any(levels)
        if on and shown is not None:
            updates = (UNDER_BED_LIGHTS_RGB(shown), *updates)
        # Power Bob sends the channel selector before its level; MotoSleep after.
        power_bob = self.profile.transport is MotoSleepTransport.POWER_BOB_ASCII
        frames = [
            ascii_command(selector, level) if power_bob else ascii_command(level, selector)
            for selector, level in zip(RGB_REGISTERS, levels, strict=True)
        ]
        if power_bob:
            # A single colour change in the app writes $z before each channel.
            frames = [frame for channel in frames for frame in (TIMER_PREFIX, channel)]
        with self.sent_state(UNDER_BED_LIGHTS_ON(on), *updates):
            for index, frame in enumerate(frames):
                if index:
                    await asyncio.sleep(RGB_STEP_MS / 1000)
                await self.write_command(frame)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if not self.profile.motion_timer:
            return ()
        return (
            ControllerNumberSpec(
                "power_bob_motion_sensor_timer",
                "power_bob_motion_sensor_timer",
                MOTION_TIMER,
                0,
                MOTION_TIMER_MAX_SECONDS,
                1,
                lambda ctrl, value: require_controller(ctrl, MotoSleepController).set_motion_timer(
                    value
                ),
                "s",
                assumed_state=True,
                card=CARD_LIGHTING,
            ),
        )

    async def set_motion_timer(self, seconds: float) -> None:
        """Set how long the motion-sensor light stays on; 0 turns it off."""
        if not self.profile.motion_timer:
            raise NotImplementedError("Motion sensor timer is not present on this model")
        if not 0 <= seconds <= MOTION_TIMER_MAX_SECONDS:
            raise invalid("value_out_of_range", min=0, max=MOTION_TIMER_MAX_SECONDS, step=1)
        value = floor(seconds + 0.5)
        await self.write_command(TIMER_PREFIX)
        await asyncio.sleep(MOTION_TIMER_DELAY_MS / 1000)
        with self.sent_state(MOTION_TIMER(value)):
            await self.write_command(ascii_command(MOTION_TIMER_REGISTER, value))

    async def _massage(self, key: str) -> None:
        action = self.profile.massage.get(key)
        if action is None:
            raise NotImplementedError(f"{key} massage control is not present")
        await self._send_action(action)

    async def massage_off(self) -> None:
        await self._massage("off")

    async def massage_head_toggle(self) -> None:
        await self._massage("head_toggle")

    async def massage_foot_toggle(self) -> None:
        await self._massage("foot_toggle")

    async def massage_head_up(self) -> None:
        await self._massage("head_up")

    async def massage_head_down(self) -> None:
        await self._massage("head_down")

    async def massage_foot_up(self) -> None:
        await self._massage("foot_up")

    async def massage_foot_down(self) -> None:
        await self._massage("foot_down")


async def build_controller(ctx: BuildContext) -> MotoSleepController:
    """Build the controller with the BLE name."""
    return MotoSleepController(ctx.coordinator, device_name=ctx.device_name)
