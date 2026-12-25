"""Beyond Sleep base and Vibra Sonic accessory sessions."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ..codec import okin_5a, vibra_sonic
from ..command_scheduler import (
    CommandOutcome,
    command_frames_counted,
    current_command_context,
    note_frame_skipped,
)
from ..const import (
    BED_TYPE_BEYOND_SLEEP,
    DEVICE_INFO_CHARS,
    DEVICE_INFO_READ_TIMEOUT,
    DEVICE_INFO_SERVICE_UUID,
)
from ..errors import BedNotConnectedError
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import beyond_sleep as app
from .base import BedController, require_controller
from .catalog_buttons import Kind, catalog_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)
from .okin_uart import Link, OkinUartController, _wait
from .starcode.dialect import manufacturer_dialect

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService, BleakGATTServiceCollection

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession


@dataclass(frozen=True, slots=True)
class _Receiver(Link):
    revision: BleakGATTCharacteristic | None = None
    manufacturer: BleakGATTCharacteristic | None = None


def _service(table: BleakGATTServiceCollection, uuid: str) -> BleakGATTService:
    services = [service for service in table if service.uuid.lower() == uuid]
    if len(services) != 1:
        raise BedNotConnectedError("beyond_sleep_gatt")
    return services[0]


def _characteristic(
    table: BleakGATTServiceCollection,
    service: BleakGATTService,
    uuid: str,
    *properties: str,
    optional: bool = False,
) -> BleakGATTCharacteristic | None:
    chars = [char for char in service.characteristics if char.uuid.lower() == uuid]
    if not chars and optional:
        return None
    if (
        len(chars) != 1
        or table.get_characteristic(chars[0].handle) is not chars[0]
        or not set(properties).intersection(chars[0].properties)
    ):
        raise BedNotConnectedError("beyond_sleep_gatt")
    return chars[0]


def select_receiver(
    client: BleakClient,
    address: str,
    data: Mapping[str, object],
    *,
    base: bool,
) -> _Receiver:
    """Validate the chosen peer and exact GATT roles without writing."""
    if not app.receiver_confirmed(data, address) or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("beyond_sleep_receiver")
    if not client.is_connected:
        raise BedNotConnectedError()
    table = client.services
    transport = app.BASE_TRANSPORT if base else app.ACCESSORY_TRANSPORT
    service = _service(table, transport.service_uuid)
    tx = _characteristic(table, service, transport.write_uuid, "write-without-response")
    rx = _characteristic(table, service, transport.notify_uuid, "notify", "indicate")
    assert tx is not None and rx is not None
    if not base:
        return _Receiver(client, tx, rx)
    info = _service(table, DEVICE_INFO_SERVICE_UUID)
    revision = _characteristic(table, info, DEVICE_INFO_CHARS["software_revision"], "read")
    manufacturer = _characteristic(
        table, info, DEVICE_INFO_CHARS["manufacturer_name"], "read", optional=True,
    )
    return _Receiver(client, tx, rx, revision, manufacturer)


class _BeyondSleepLink(OkinUartController):
    """Use the shared exact-handle writer and notification lifecycle."""

    settle_writes = require_subscription_for_writes = True
    write_timeout = 1.0
    is_base = False
    transport = app.ACCESSORY_TRANSPORT

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._session: ControllerSession | None = None
        self._ready = False

    @property
    def control_characteristic_uuid(self) -> str:
        return self.transport.write_uuid

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        self._link = select_receiver(
            client, self._coordinator.address, self._coordinator.entry.data, base=self.is_base,
        )

    def _is_current(self, link: Link) -> bool:
        return (
            super()._is_current(link)
            and self._session is not None
            and self._session.is_current()
        )

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        # The stock base callback is inert. The accessory consumes only OTA traffic.
        return lambda _data: None

    def on_disconnect(self) -> None:
        self._ready = False
        self._session = None
        super().on_disconnect()

    def _ready_link(self) -> Link:
        if not self._ready:
            note_frame_skipped()
            raise BedNotConnectedError()
        return self._live()

    async def async_validate_linked_readiness(self) -> None:
        self._ready_link()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 0 < duration_ms <= HOLD_CEILING_MS:
            raise self.not_supported("this hold duration")

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        self._ready_link()
        await super().write_command(command, repeat_count, repeat_delay_ms, cancel_event)


_STANDARD_BASE_HOLDS = {
    "preset_flat": "flat",
    "preset_zero_g": "zero_g",
    "preset_anti_snore": "anti_snore",
    "preset_memory_1": "memory_1",
    "preset_memory_2": "memory_2",
    "toggle_light": "light",
}


class BeyondSleepBaseController(_BeyondSleepLink):
    """One selected adjustable base, with a fresh dialect on every connection."""

    is_base = True
    transport = app.BASE_TRANSPORT
    refresh_ms = app.BASE_REFRESH_MS
    release_ms = 0
    require_movement_write = respect_lease_deadline = pace_from_submission = True

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._dialect: app.BaseDialect | None = None
        self._revision: str | None = None

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    @property
    def paired_abort_requires_registered_stop(self) -> bool:
        return True

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        link = self._live()
        assert isinstance(link, _Receiver) and link.revision is not None
        try:
            async with asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                revision = await link.client.read_gatt_char(link.revision)
        except (BleakError, TimeoutError):
            # The app uses this read for version metadata, outside the format predicate.
            self._revision = None
        else:
            self._revision = bytes(revision).decode("latin-1")
        self._live(link)
        await session.async_start_notify()
        if not await self._write(link, okin_5a.WAKE, asyncio.Event(), track=False):
            raise BedNotConnectedError()

        dialect = app.BaseDialect.MASK
        if link.manufacturer is not None:
            self._live(link)
            try:
                async with asyncio.timeout(app.MANUFACTURER_TIMEOUT_S):
                    reply = await link.client.read_gatt_char(link.manufacturer)
            except (BleakError, TimeoutError) as err:
                raise BedNotConnectedError("beyond_sleep_manufacturer") from err
            if manufacturer_dialect(bytes(reply)) == "star":
                dialect = app.BaseDialect.OPCODE
        self._live(link)
        self._dialect = dialect
        self.stop_frame = app.BASE_KEYS["stop"].frame(dialect)
        self.tap_frame = app.BASE_KEYS["head_up"].frame(dialect)
        self.position_frames = frozenset(app.BASE_KEYS[key].frame(dialect) for key in app.POSITIONS)
        self.motor_frames = frozenset(app.BASE_KEYS[key].frame(dialect) for key in app.MOTORS)
        self._ready = True

    def on_disconnect(self) -> None:
        self._dialect = None
        self._revision = None
        super().on_disconnect()

    @property
    def protocol_diagnostics(self) -> dict[str, str | None]:
        return {"software_revision": self._revision, "dialect": self._dialect}

    def _frame(self, action: str) -> bytes:
        if self._dialect is None:
            note_frame_skipped()
            raise BedNotConnectedError()
        return app.BASE_KEYS[action].frame(self._dialect)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return app.BASE_HOLDS

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._held(self._frame(control), duration_ms)

    async def _tap(self, control: str) -> None:
        count, _ = self.motor_pulse_settings()
        await self.hold_control(control, min(count * self.refresh_ms, HOLD_CEILING_MS))

    async def move_head_up(self) -> None:
        await self._tap("head_up")

    async def move_head_down(self) -> None:
        await self._tap("head_down")

    async def move_feet_up(self) -> None:
        await self._tap("foot_up")

    async def move_feet_down(self) -> None:
        await self._tap("foot_down")

    async def stop_all(self) -> None:
        self._ready_link()
        await super().stop_all()

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down
    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                "head", "head", lambda c: c.move_head_up(), lambda c: c.move_head_down(),
                lambda c: c.move_head_stop(),
                hold=ControllerMotorHoldSpec("head_up", "head_down", stop_scope="side", press_hold_ms=None),
                timed_move_fn=lambda c, up, ms: c.hold_control("head_up" if up else "head_down", ms),
            ),
            MotorControlSpec(
                "feet", "feet", lambda c: c.move_feet_up(), lambda c: c.move_feet_down(),
                lambda c: c.move_feet_stop(),
                hold=ControllerMotorHoldSpec("foot_up", "foot_down", stop_scope="side", press_hold_ms=None),
                timed_move_fn=lambda c, up, ms: c.hold_control("foot_up" if up else "foot_down", ms),
            ),
        )

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return ControllerHoldSpec(control) if (control := _STANDARD_BASE_HOLDS.get(key)) else None

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        await self.hold_control("flat", self.refresh_ms)

    async def preset_zero_g(self) -> None:
        await self.hold_control("zero_g", self.refresh_ms)

    async def preset_anti_snore(self) -> None:
        await self.hold_control("anti_snore", self.refresh_ms)

    async def preset_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_recallable(memory_num):
            raise self.not_supported("this memory position")
        await self.hold_control(f"memory_{memory_num}", self.refresh_ms)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        if not self.is_memory_slot_recallable(slot):
            raise self.not_supported("this memory position")
        await self.hold_control(f"memory_{slot}", hold_ms)

    async def lights_toggle(self) -> None:
        await self.hold_control("light", self.refresh_ms)

    async def memory_chord(self, action: str) -> None:
        # End the simulated gesture at six seconds. The app's UI event is
        # separate from its release frame and does not acknowledge a save.
        await self._held(self._frame(action), app.MEMORY_CHORD_MS)

    async def program_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise self.not_supported("this memory position")
        await self.memory_chord(f"save_memory_{memory_num}")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def both_up(controller: BedController) -> None:
            await require_controller(controller, BeyondSleepBaseController)._tap("both_up")

        async def both_down(controller: BedController) -> None:
            await require_controller(controller, BeyondSleepBaseController)._tap("both_down")

        async def save_zero_g(controller: BedController) -> None:
            await require_controller(controller, BeyondSleepBaseController).memory_chord("save_zero_g")

        async def reset_memory(controller: BedController) -> None:
            await require_controller(controller, BeyondSleepBaseController).memory_chord("reset_memory")

        return tuple(spec for spec in (
            catalog_button(
                "beyond_sleep_both_up", "Head and feet up", both_up, kind=Kind.MOTOR,
                hold=ControllerHoldSpec("both_up"), invalidates_position=True,
            ),
            catalog_button(
                "beyond_sleep_both_down", "Head and feet down", both_down, kind=Kind.MOTOR,
                hold=ControllerHoldSpec("both_down"), invalidates_position=True,
            ),
            save_button("beyond_sleep_save_zero_g", "Save zero gravity", save_zero_g),
            catalog_button(
                "beyond_sleep_reset_memory", "Reset memory positions", reset_memory, kind=Kind.EXTRA,
                requires_confirmation=True, enforce_confirmation=True,
            ),
        ) if spec is not None)


_ACCESSORY_HELD = ("vibration_up", "vibration_down", "mode")
_ACCESSORY_STEPS = {"massage_all_up": "vibration_up", "massage_all_down": "vibration_down"}


class _GestureEnded(Exception):
    """The accessory gesture expired while waiting for GATT."""


class VibraSonicController(_BeyondSleepLink):
    """Vibration controls on the separate AB00 accessory."""

    @property
    def execution(self) -> ExecutionCapabilities:
        return _ACCESSORY_EXECUTION

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        link = self._live()
        await session.async_start_notify()
        self._live(link)
        self._ready = True

    async def stop_all(self) -> None:
        """The accessory ends a held action by ceasing its writes."""

    async def _unavailable(self, memory_num: int = 0) -> None:
        raise self.not_supported("base movement or memory")

    move_back_up = move_back_down = move_back_stop = _unavailable
    move_legs_up = move_legs_down = move_legs_stop = _unavailable
    move_head_up = move_head_down = move_head_stop = _unavailable
    move_feet_up = move_feet_down = move_feet_stop = _unavailable
    preset_flat = preset_memory = program_memory = _unavailable

    async def _action(self, action: str) -> None:
        await self.write_command(vibra_sonic.command(app.ACCESSORY_KEYS[action]))

    async def massage_toggle(self) -> None:
        await self._action("vibration_toggle")

    async def massage_intensity_up(self) -> None:
        await self._action("vibration_up")

    async def massage_intensity_down(self) -> None:
        await self._action("vibration_down")

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return ControllerHoldSpec(control) if (control := _ACCESSORY_STEPS.get(key)) else None

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return _ACCESSORY_HELD

    def on_gesture_release(self) -> bool:
        return True

    on_gesture_cancel = on_gesture_release

    @property
    def releases_hold_after_prepare(self) -> bool:
        return True

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._gesture(control, duration_ms)

    async def _gesture(self, control: str, duration_ms: int) -> None:
        link = self._ready_link()
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        started = loop.time()
        if context is not None and context.hold_preparation_started_at is not None:
            started = context.hold_preparation_started_at
        end = started + duration_ms / 1000
        long_press = started + app.ACCESSORY_LONG_MS / 1000
        if await _wait(cancel, min(end, long_press) - loop.time()):
            if (
                control != "power"
                and context is not None
                and context.cancel_reason is CommandOutcome.RELEASED
                and context.cancellation_started_at is not None
                and context.cancellation_started_at < long_press
            ):
                with command_frames_counted():
                    await self._write(
                        link, vibra_sonic.command(app.ACCESSORY_KEYS[control]),
                        context.cancel_event_after(context.cancel_generation),
                    )
            else:
                note_frame_skipped()
            return
        action = "mode_long" if control == "mode" and end >= long_press else control
        frame = vibra_sonic.command(app.ACCESSORY_KEYS[action])
        repeat = control in _ACCESSORY_STEPS.values() and end >= long_press
        submitted_at: float | None = None

        def admit() -> None:
            now = loop.time()
            if (
                context is not None
                and context.hold_deadline is not None
                and now >= context.hold_deadline
            ) or (submitted_at is not None and now >= end):
                raise _GestureEnded

        def submitted() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()

        try:
            await self._write(link, frame, cancel, before_send=admit, on_submit=submitted)
            while repeat and submitted_at is not None:
                tick = submitted_at + app.ACCESSORY_TICK_MS / 1000
                if tick >= end:
                    break
                if await _wait(cancel, tick - loop.time()):
                    note_frame_skipped()
                    break
                await self._write(link, frame, cancel, before_send=admit, on_submit=submitted)
                if cancel.is_set():
                    break
        except _GestureEnded:
            note_frame_skipped()

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        async def power(controller: BedController) -> None:
            await require_controller(controller, VibraSonicController)._gesture("power", app.ACCESSORY_LONG_MS)

        async def mode(controller: BedController) -> None:
            await require_controller(controller, VibraSonicController)._action("mode")

        return tuple(spec for spec in (
            catalog_button("vibra_sonic_power", "Mattress power", power, kind=Kind.MASSAGE),
            catalog_button(
                "vibra_sonic_mode", "Vibration mode", mode, kind=Kind.MASSAGE,
                hold=ControllerHoldSpec("mode"),
            ),
        ) if spec is not None)


_ACCESSORY_EXECUTION = ExecutionCapabilities(hold="stream", hold_controls=frozenset(_ACCESSORY_HELD))


async def build_controller(ctx: BuildContext) -> _BeyondSleepLink:
    """Build only an explicitly confirmed base or accessory entry."""
    if not app.receiver_confirmed(ctx.data, ctx.coordinator.address):
        raise BedNotConnectedError("beyond_sleep_receiver")
    if ctx.bed_type == BED_TYPE_BEYOND_SLEEP:
        return BeyondSleepBaseController(ctx.coordinator)
    return VibraSonicController(ctx.coordinator)
