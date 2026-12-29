"""BedTech compatibility route and explicit five-byte app models."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from ...codec import richmat as codec
from ...command_scheduler import note_frame_skipped
from ...const import (
    BEDTECH_WRITE_CHAR_UUID,
    CONF_PROTOCOL_VARIANT,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
)
from ...errors import BedNotConnectedError, invalid
from ...profiles.bedtech import BT9000, REFRESH_MS
from ...profiles.richmat import BEDTECH, BEDTECH_APP_PROFILES, Button
from ...profiles.richmat_stop import StopKeys
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController
from ..builder import BuildContext
from ..entity_specs import ControllerButtonSpec, MotorControlSpec
from ..richmat.controller import RichmatProfileController
from ..running_position import BOTH_SIDES, _send_both
from .routing import APP_ACTIONS, MEMORY_SAVE_KEYS, memory_save_buttons, test_movement

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator


class BedTechController(RichmatProfileController):
    """Retain the hardware-backed legacy route; explicit models use app evidence."""

    def __init__(self, coordinator: AdjustableBedCoordinator, model: str | None = None) -> None:
        self.model = model or str(coordinator.entry.data.get(CONF_PROTOCOL_VARIANT, "auto"))
        if self.model != "auto" and self.model not in BEDTECH_APP_PROFILES:
            raise ValueError(f"Unknown BedTech model: {self.model}")
        super().__init__(
            coordinator,
            BEDTECH_APP_PROFILES.get(self.model, BEDTECH),
            char_uuid=BEDTECH_WRITE_CHAR_UUID,
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        count, delay = super().motor_pulse_settings()
        return count, self.profile.motor_repeat_ms or delay

    @property
    def app_model(self) -> bool:
        return self.model in BEDTECH_APP_PROFILES

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.app_model and self.model.endswith("fh")

    @property
    def commands_share_timer(self) -> bool:
        return self.app_model

    @property
    def auto_stops_on_idle(self) -> bool:
        # The app ends the refresh, with no release frame. Hardware is unverified.
        return self.profile.stop is None

    @property
    def stop_keys(self) -> StopKeys | None:
        keys = super().stop_keys
        if keys is None or not self.app_model:
            return None  # ``5E``, which already ends a position on a real bed (#194).
        if self.model == "bt6500":
            return replace(keys, tap=codec.COMPAT_STOP)
        return replace(keys, motors=keys.motors | {0x29, 0x2A})  # Both heads of a split bed.

    @property
    def _stopped_side(self) -> int | None:
        if self.supports_single_address_pairing and self.command_side in (None, SIDE_BOTH):
            return BOTH_SIDES
        return super()._stopped_side

    async def _write_stop_key(self, code: int) -> None:
        if self._stopped_side == BOTH_SIDES and code in (0x24, 0x25):
            cancel = asyncio.Event()
            await _send_both(
                partial(self.write_command, codec.command(code), cancel_event=cancel),
                partial(self.write_command, codec.command(code, 1), cancel_event=cancel),
            )
            return
        await super()._write_stop_key(code)

    async def _end_position(self, release: Callable[[], Awaitable[object]]) -> None:
        if not self.app_model or not self._position_may_run:
            await super()._end_position(release)
            return
        client = self.client

        async def release_on_origin() -> None:
            if client is None or self.client is not client or not client.is_connected:
                raise BedNotConnectedError
            await release()

        await super()._end_position(release_on_origin)

    def _frame_side(self, frame: bytes) -> int:
        if self.supports_single_address_pairing and len(frame) == 5 and frame[3] in (0x24, 0x25):
            return super()._frame_side(frame)
        return BOTH_SIDES

    def _build_command(self, command_byte: int) -> bytes:
        if (
            self.supports_single_address_pairing
            and self.command_side == SIDE_RIGHT
            and command_byte in (0x24, 0x25, 0x4C, 0x4D)
        ):
            return codec.command(command_byte, 1)
        return super()._build_command(command_byte)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
        *,
        held: bool = False,
        expected_client: BleakClient | None = None,
    ) -> None:
        if not self.app_model:
            await super().write_command(command, repeat_count, repeat_delay_ms, cancel_event)
            return
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid, command, repeat_count, repeat_delay_ms, cancel_event,
            response=not held, wall_clock_pacing=True,
            expected_client=expected_client or self._tap_client or self.client,
        )

    async def _move_with_stop(self, command_byte: int) -> None:
        if not self.app_model:
            await super()._move_with_stop(command_byte)
            return
        count = self.leased_hold_refreshes(REFRESH_MS) or self._coordinator.motor_pulse_count
        if self._both_heads(command_byte) and command_byte in (0x24, 0x25):
            await self._refresh_both_heads(command_byte, count)
        else:
            await self.write_command(
                self._build_command(command_byte), count, REFRESH_MS, held=True,
            )

    def _both_heads(self, code: int) -> bool:
        return (
            self.supports_single_address_pairing
            and self.command_side == SIDE_BOTH
            and code in (0x24, 0x25, 0x4C, 0x4D)
        )

    async def _refresh_both_heads(self, code: int, count: int) -> None:
        clock = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        client = self.client
        for index in range(count):
            start = clock.time()
            for bank in (0, 1):
                if cancel.is_set():
                    note_frame_skipped()
                    return
                await self.write_command(codec.command(code, bank), held=True, expected_client=client)
            if index + 1 < count:
                try:
                    await asyncio.wait_for(cancel.wait(), max(0, start + REFRESH_MS / 1000 - clock.time()))
                except TimeoutError:
                    continue
                return

    async def _send(self, button: Button) -> None:
        code = self._code(button)
        client = self.client
        await self.write_command(self._build_command(code))
        if self._both_heads(code):
            await self.write_command(codec.command(code, 1), expected_client=client)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self.app_model:
            return super().motor_control_specs
        motors = (
            MotorControlSpec(
                "back",
                "back",
                lambda c: c.move_back_up(),
                lambda c: c.move_back_down(),
                lambda c: c.move_back_stop(),
            ),
            MotorControlSpec(
                "legs",
                "legs",
                lambda c: c.move_legs_up(),
                lambda c: c.move_legs_down(),
                lambda c: c.move_legs_stop(),
            ),
        )
        if self.model == "bt6500":
            return (
                *motors,
                MotorControlSpec(
                    "head",
                    "pillow",
                    lambda c: c.move_pillow_up(),
                    lambda c: c.move_pillow_down(),
                    lambda c: c.move_pillow_stop(),
                ),
                MotorControlSpec(
                    "lumbar",
                    "lumbar",
                    lambda c: c.move_lumbar_up(),
                    lambda c: c.move_lumbar_down(),
                    lambda c: c.move_lumbar_stop(),
                ),
            )
        return motors

    def _supports_button(self, name: Button) -> bool:
        return name in (self.profile.codes or {})

    @property
    def supports_preset_flat(self) -> bool:
        return self._supports_button("flat")

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._supports_button("zero_g")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._supports_button("anti_snore")

    @property
    def supports_preset_tv(self) -> bool:
        return self._supports_button("tv")

    @property
    def supports_lights(self) -> bool:
        return self._supports_button("light_toggle")

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._supports_button("light_toggle")

    @property
    def supports_massage(self) -> bool:
        return self.app_model and any(
            key.startswith("massage_") for key in self.profile.codes or {}
        )

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return "massage_off" in (self.profile.codes or {})

    @property
    def supports_massage_toggle_control(self) -> bool:
        return "massage_toggle" in (self.profile.codes or {})

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return "massage_head" in (self.profile.codes or {})

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return "massage_foot" in (self.profile.codes or {})

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self._supports_button("massage_head_down")

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self._supports_button("massage_foot_down")

    async def massage_head_up(self) -> None:
        if self.supports_head_massage_intensity_up_control:
            await self._send("massage_head")
        else:
            await super().massage_head_up()

    async def massage_head_down(self) -> None:
        await self._send("massage_head_down")

    async def massage_foot_up(self) -> None:
        if self.supports_foot_massage_intensity_up_control:
            await self._send("massage_foot")
        else:
            await super().massage_foot_up()

    async def massage_foot_down(self) -> None:
        await self._send("massage_foot_down")

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return "massage_mode" in (self.profile.codes or {})

    @property
    def supports_massage_timer(self) -> bool:
        return self._supports_button("massage_timer_20")

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20] if self.supports_massage_timer else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self.supports_massage_off_control

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes == 0 and self.supports_massage_off_control:
            await self.massage_off()
            return
        if minutes not in self.massage_timer_options:
            raise ValueError("This BedTech model does not offer that massage timer")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self._send("massage_timer_10" if minutes == 10 else "massage_timer_20")

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self.app_model

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return MEMORY_SAVE_KEYS if self.app_model else super().replaced_standard_button_keys

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return memory_save_buttons() if self.app_model else super().controller_button_specs

    async def program_memory(self, memory_num: int) -> None:
        if self.app_model:
            raise invalid("button_confirmation_required")
        await super().program_memory(memory_num)

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await super().program_memory(memory_num)

    async def massage_off(self) -> None:
        with self.sent_state(MASSAGE_TIMER_MINUTES(0)):
            await self._send("massage_off")

    async def lights_on(self) -> None:
        """The OEM app offers a toggle, without a discrete ON."""
        await self.lights_toggle()

    async def lights_off(self) -> None:
        await self._send("light_off")

    def validate_app_action(self, action: str) -> None:
        """Reject missing UI actions and routed model dead ends before any write."""
        if not self.app_model:
            raise ValueError("Choose the bed model in Reconfigure first")
        if action == "connectionTest" and self.supports_single_address_pairing and self.command_side == SIDE_RIGHT:
            raise ValueError("The connection test raises the left head. Target the left side or the whole bed")
        if action in {"stop", "connectionTest", "memory1", "memory1Save", "memory2", "memory2Save"}:
            return
        if action not in APP_ACTIONS:
            raise ValueError(f"Unknown BedTech action: {action}")
        self._build_command(self._code(APP_ACTIONS[action]))

    async def app_action(self, action: str) -> None:
        """One ordinary app action, bounded by HA's normal movement pulse count."""
        self.validate_app_action(action)
        if action == "connectionTest":
            with self.side_scope(SIDE_LEFT):
                await test_movement(self._write_gatt_with_retry(
                    self.control_characteristic_uuid,
                    self._build_command(self._code("head_up")),
                    repeat_count=21,
                    repeat_delay_ms=REFRESH_MS,
                    expected_client=self.client,
                    response=False,
                ))
            return
        if action in ("massageTimer10", "massageTimer20"):
            await self.set_massage_timer(int(action[-2:]))
            return
        if action == "stop":
            await self.stop_all()
            return
        if action.startswith("memory"):
            slot = int(action[6])
            if action.endswith("Save"):
                await self.program_memory_confirmed(slot)
            else:
                await self.preset_memory(slot)
            return
        button = APP_ACTIONS[action]
        code = self._code(button)
        if button.endswith(("_up", "_down")) and not button.startswith("massage_"):
            await self._move_with_stop(code)
        else:
            await self._send(button)


async def build_controller(ctx: BuildContext) -> BedController:
    if ctx.variant == BT9000:
        await ctx.preload("bedtech.bt9000")
        from .bt9000 import BT9000Controller

        return BT9000Controller(ctx.coordinator)
    return BedTechController(ctx.coordinator, ctx.variant or "auto")
