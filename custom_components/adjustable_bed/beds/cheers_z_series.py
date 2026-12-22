"""芝华仕智能床Z系: held movement with a release pair, presets, memory, massage and light."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from functools import partial
from math import ceil
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..codec.motomotion import binary_command
from ..command_scheduler import current_command_context
from ..const import CONF_PRODUCT_TYPE
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import cheers_z_series as app
from .base import BedController, require_controller
from .catalog_buttons import massage_button, save_button
from .entity_specs import ControllerButtonSpec, ControllerHoldSpec, MotorControlSpec
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_MAX_ANGLE: Final = {"legs": 45, "feet": 45}


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    writer: BleakGATTCharacteristic


def _writer(client: BleakClient) -> BleakGATTCharacteristic | None:
    service = client.services.get_service(app.SERVICE)
    char = service.get_characteristic(app.WRITE) if service is not None else None
    if char is None or not {"write", "write-without-response"}.intersection(char.properties):
        return None
    return char


async def _axis(axis: str, up: bool, controller: BedController) -> None:
    await require_controller(controller, CheersZSeriesController).move(axis, up)


async def _massage(code: int, controller: BedController) -> None:
    await require_controller(controller, CheersZSeriesController).press(code)


async def _save_memory(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


class CheersZSeriesController(BedController):
    """One write-only link. The bed reports nothing."""

    def __init__(self, coordinator: AdjustableBedCoordinator, remote: app.Remote) -> None:
        super().__init__(coordinator)
        self.remote = remote
        self._link: _Link | None = None

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        return app.WRITE

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        if (writer := _writer(client)) is None:
            raise BedNotConnectedError("bed_missing_service")
        self._link = _Link(client, writer)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True  # The app reads nothing.

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self) -> _Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        repeat_count: int = 1,
        cancel: asyncio.Event | None = None,
        *,
        repeat_delay_ms: int = app.INTERVAL_MS,
        cleanup: bool = False,
        next_frame: Callable[[], bytes] | None = None,
    ) -> None:
        await self._write_gatt_with_retry(
            app.WRITE,
            frame,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel,
            # The app leaves the write type to Android, which prefers no response.
            response="write-without-response" not in link.writer.properties,
            wall_clock_pacing=True,
            characteristic=link.writer,
            expected_client=link.client,
            settle_write=True,
            track_command_write=not cleanup,
            command_factory=next_frame,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = app.INTERVAL_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(
            self._live(), command, repeat_count, cancel_event, repeat_delay_ms=repeat_delay_ms
        )

    async def _release(self, link: _Link) -> None:
        """Send both zero frames. One that fails on a live link does not cost the other."""
        loop = asyncio.get_running_loop()
        errors: list[Exception] = []
        next_send = loop.time()
        for _ in range(app.RELEASE_SENDS):
            await asyncio.sleep(max(0, next_send - loop.time()))
            next_send = loop.time() + app.INTERVAL_MS / 1000
            try:
                # A fresh event, so the STOP that ended the movement cannot hold this back.
                await self._send(
                    link, binary_command(app.STOP), cancel=asyncio.Event(), cleanup=True
                )
            except (BleakError, TimeoutError) as err:
                errors.append(err)
        if len(errors) == app.RELEASE_SENDS:
            raise errors[-1]
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        await self._release(self._live())

    def motor_pulse_settings(self) -> tuple[int, int]:
        return super().motor_pulse_settings()[0], app.INTERVAL_MS

    async def move(self, axis: str, up: bool) -> None:
        if (codes := self.remote.motors.get(axis)) is None:
            raise self.not_supported(f"the {axis} motor")
        link = self._live()
        refreshes = self.leased_hold_refreshes(app.INTERVAL_MS) or self.motor_pulse_settings()[0]
        async with self.releasing(lambda: self._release(link)):
            await self._send(link, binary_command(codes[0 if up else 1]), refreshes)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                partial(_axis, axis, True),
                partial(_axis, axis, False),
                lambda ctrl: ctrl.stop_all(),
                max_angle=_MAX_ANGLE.get(axis, 68),
                # Moves every motor, so any one motor's stop or reversal must end it.
                scheduler_resource="motor:*" if axis == "all_motors" else None,
                stop_scope="side",
            )
            for axis in self.remote.motors
        )

    async def move_head_up(self) -> None:
        await self.move("head", True)

    async def move_head_down(self) -> None:
        await self.move("head", False)

    async def move_back_up(self) -> None:
        await self.move("back", True)

    async def move_back_down(self) -> None:
        await self.move("back", False)

    async def move_legs_up(self) -> None:
        await self.move("legs", True)

    async def move_legs_down(self) -> None:
        await self.move("legs", False)

    async def move_feet_up(self) -> None:
        await self.move("feet", True)

    async def move_feet_down(self) -> None:
        await self.move("feet", False)

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def preset_flat(self) -> None:
        await self.hold_control("flat", HOLD_CEILING_MS)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return ("flat",)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        if key == "preset_flat":
            return ControllerHoldSpec("flat", app.TAP_MS, tap_before_hold=True)
        return None

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Refresh Flat, for 30 seconds at most. Its release sends nothing, unlike a motor's."""
        if control != "flat":
            raise self.not_supported(control)
        hold_ms = min(self.leased_hold_ms(duration_ms), HOLD_CEILING_MS)
        deadline = asyncio.get_running_loop().time() + hold_ms / 1000
        with suppress(GattWriteDeadlineExpired):
            async with gatt_write_deadline(deadline):
                await self.write_command(
                    binary_command(app.FLAT), ceil(hold_ms / app.INTERVAL_MS)
                )

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.remote.presets

    supports_preset_tv = supports_preset_anti_snore = supports_preset_zero_g

    async def _preset(self, code: int) -> None:
        await self.write_command(binary_command(code), app.PRESET_SENDS)

    async def _named_preset(self, name: str) -> None:
        if not self.remote.presets:
            raise self.not_supported("this preset")
        await self._preset(app.PRESETS[name])

    async def preset_zero_g(self) -> None:
        await self._named_preset("zero_g")

    async def preset_tv(self) -> None:
        await self._named_preset("tv")

    async def preset_anti_snore(self) -> None:
        await self._named_preset("anti_snore")

    @property
    def supports_memory_presets(self) -> bool:
        return self.remote.memory

    supports_memory_programming = supports_memory_presets

    @property
    def memory_slot_count(self) -> int:
        return len(app.MEMORY_RECALL) if self.remote.memory else 0

    def _memory_code(self, codes: tuple[int, ...], slot: int) -> int:
        if not self.remote.memory:
            raise self.not_supported("memory presets")
        if not 1 <= slot <= self.memory_slot_count:
            raise invalid(
                "invalid_preset_number",
                device_name=self._coordinator.name,
                max_preset=str(self.memory_slot_count),
                requested_preset=str(slot),
            )
        return codes[slot - 1]

    async def preset_memory(self, memory_num: int) -> None:
        await self._preset(self._memory_code(app.MEMORY_RECALL, memory_num))

    # The app saves only after a five-second press, so a save here asks first.
    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self._preset(self._memory_code(app.MEMORY_SAVE, memory_num))

    async def press(self, code: int) -> None:
        """Send a massage or light key behind the prelude the app puts first."""
        frames = (binary_command(app.PRELUDE), binary_command(code))
        await self._send(
            self._live(), frames[0], len(frames), next_frame=partial(next, iter(frames))
        )

    @property
    def supports_massage(self) -> bool:
        return self.remote.massage

    supports_massage_off_control = supports_massage

    async def massage_off(self) -> None:
        if not self.remote.massage:
            raise self.not_supported("massage")
        await self.press(app.MASSAGE_OFF)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        saves = tuple(
            save_button(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                partial(_save_memory, slot),
                enforce_confirmation=True,
            )
            for slot in range(1, self.memory_slot_count + 1)
        )
        if not self.remote.massage:
            return saves
        # The app never says whether these keys toggle or step a level.
        return (
            *saves,
            massage_button("massage_head", "Head massage", partial(_massage, app.MASSAGE_HEAD)),
            massage_button("massage_foot", "Foot massage", partial(_massage, app.MASSAGE_FOOT)),
        )

    @property
    def supports_lights(self) -> bool:
        return self.remote.light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.remote.light

    async def lights_toggle(self) -> None:
        if not self.remote.light:
            raise self.not_supported("a light")
        await self.press(app.LIGHT)


async def build_controller(ctx: BuildContext) -> CheersZSeriesController:
    remote = app.REMOTES.get(str(ctx.data.get(CONF_PRODUCT_TYPE)))
    if remote is None:
        raise invalid("option_unavailable")
    return CheersZSeriesController(ctx.coordinator, remote)
