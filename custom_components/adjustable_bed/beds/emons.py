"""Address-bound Emons motion and presets over one verified BLE writer."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from bleak.exc import BleakError
from bluetooth_data_tools import parse_advertisement_data
from homeassistant.components import bluetooth

from ..bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    RSSI_INVALIDATED,
    advertisement_time_marker,
)
from ..card import CARD_UTILITY
from ..codec import emons as codec
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..errors import BedNotConnectedError, EmonsManagementBackendError, invalid
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import emons as app
from .base import BedController
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .catalog_buttons import save_button
from .entity_specs import ControllerButtonSpec, ControllerMotorHoldSpec, MotorControlSpec

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession


class _CommandEnded(Exception):
    """A cancellation or deadline overtook the next GATT attempt."""


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    backend: object
    writer: BleakGATTCharacteristic
    generation: int


def require_advertisement(hass: HomeAssistant, address: str) -> None:
    """Require a fresh packet for this receiver that carries the service."""
    now = advertisement_time_marker()
    address = address.upper()
    for connectable in (True, False):
        info = bluetooth.async_last_service_info(hass, address, connectable=connectable)
        if (
            info is not None
            and info.address.upper() == info.device.address.upper() == address
            and 0 <= now - info.time <= MAX_ADVERTISEMENT_AGE_SECONDS
            and info.rssi > RSSI_INVALIDATED
            and isinstance((raw := getattr(info, "raw", None)), bytes)
            and codec.SERVICE_UUID in parse_advertisement_data((raw,)).service_uuids
        ):
            return
    # HA's merged service list can carry old UUIDs into a fresh name-only record.
    raise BedNotConnectedError("emons_advertisement")


def resolve_writer(client: BleakClient, address: str) -> BleakGATTCharacteristic:
    """Resolve the sole writer on the exact live service, without GATT I/O."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError("emons_receiver")
    # The management backend can await its ATT queue before a write is sent.
    # The scheduler cannot revoke its admission at that boundary.
    management = getattr(sys.modules.get("habluetooth.client_mgmt"), "HaMgmtClient", None)
    if management is not None and isinstance(getattr(client, "_backend", None), management):
        raise EmonsManagementBackendError()
    try:
        services = [service for service in client.services if service.uuid == codec.SERVICE_UUID]
        if len(services) == 1:
            matches = [char for char in services[0].characteristics if char.uuid == codec.WRITE_UUID]
            if len(matches) == 1 and "write-without-response" in matches[0].properties:
                return matches[0]
    except BleakError as err:
        raise BedNotConnectedError("emons_receiver") from err
    raise BedNotConnectedError("emons_receiver")


def require_selection(data: Mapping[str, object], address: str, model: str | None) -> None:
    """Fail closed on an unconfirmed address or model."""
    if model is None or model not in app.MODELS or not app.confirms_address(data, address):
        raise BedNotConnectedError("emons_receiver")


class EmonsController(BedController):
    """Send a single start and release for each manual movement."""

    def __init__(self, coordinator: AdjustableBedCoordinator, model: str) -> None:
        super().__init__(coordinator)
        self._moves = app.movements(model)
        self._link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({codec.WRITE_UUID})

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        address = self._coordinator.address
        if (
            client is None
            or not session.is_current()
            or session.address.upper() != address.upper()
            or not app.confirms_address(self._coordinator.entry.data, address)
        ):
            raise BedNotConnectedError("emons_receiver")
        writer = resolve_writer(client, address)
        require_advertisement(self._coordinator.hass, address)
        self._link = _Link(
            client, getattr(client, "_backend", None), writer, self._coordinator.connection_generation,
        )

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def on_disconnect(self) -> None:
        self._link = None

    def _require_current(self, link: _Link) -> None:
        if (
            self._link is not link
            or self.client is not link.client
            or getattr(link.client, "_backend", None) is not link.backend
            or not link.client.is_connected
            or self._coordinator.connection_generation != link.generation
        ):
            note_frame_skipped()
            raise BedNotConnectedError()

    def _connection(self) -> _Link:
        link = self._link
        if link is None:
            note_frame_skipped()
            raise BedNotConnectedError()
        self._require_current(link)
        return link

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        on_rejected: Callable[[], None] | None = None,
        cleanup: bool = False,
    ) -> None:
        self._require_current(link)
        context = current_command_context() if not cleanup else None
        caller_cancelling = capture_caller_cancellation()

        def admit() -> None:
            self._require_current(link)
            if cleanup:
                return
            if caller_cancelling():
                note_frame_skipped()
                raise asyncio.CancelledError
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or (deadline is not None and now >= deadline)
                or (context is not None and (
                    (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _CommandEnded

        def dispatch() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = native_bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.writer, outbound, response=False,
                admit=admit, on_submit=on_submit, on_rejected=on_rejected,
            )

        await self._write_gatt_with_retry(
            codec.WRITE_UUID, frame, cancel_event=cancel, response=False,
            characteristic=link.writer, expected_client=link.client, before_write=admit,
            on_submit=dispatch if backend is None else None,
            write_operation=bluez_write if backend is not None else None,
            settle_write=True, write_timeout=1.0, track_command_write=not cleanup,
        )

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(hold="latched")

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._moves)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._moves:
            raise self.not_supported(control)
        if not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("emons_hold_duration", limit=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._connection()
        context = current_command_context()
        if context is not None:
            context.hold_owns_release = True
        cancel = self._coordinator.cancel_command
        deadline = asyncio.get_running_loop().time() + self.leased_hold_ms(duration_ms) / 1000
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        def mark_rejected() -> None:
            nonlocal submitted
            submitted = False

        async def release() -> None:
            if not submitted:
                return
            try:
                await self._send(link, codec.command(codec.RELEASE), asyncio.Event(), cleanup=True)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            timer = asyncio.timeout_at(deadline)
            write_timed_out = False
            try:
                async with timer:
                    try:
                        await self._send(
                            link, codec.command(self._moves[control]), cancel,
                            deadline=deadline, on_submit=mark_submitted, on_rejected=mark_rejected,
                        )
                    except TimeoutError:
                        write_timed_out = True
                        raise
                    await cancel.wait()
            except _CommandEnded:
                return
            except TimeoutError:
                if write_timed_out or not timer.expired():
                    raise
                if not submitted:
                    note_frame_skipped()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Only stand-alone preset frames may use this entry point."""
        if repeat_count != 1 or command not in _PRESET_FRAMES:
            raise self.not_supported("raw or repeated writes")
        try:
            await self._send(
                self._connection(), command, cancel_event or self._coordinator.cancel_command,
            )
        except _CommandEnded:
            return

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                motor, motor,
                lambda ctrl: ctrl.hold_control(up, app.TAP_MS),
                lambda ctrl: ctrl.hold_control(down, app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side"),
                timed_move_fn=lambda ctrl, raise_motor, ms: ctrl.hold_control(
                    up if raise_motor else down, ms,
                ),
            )

        return tuple(spec(control.removesuffix("_up")) for control in self._moves if control.endswith("_up"))

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.TAP_MS)

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        raise self.not_supported("independent foot movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("independent foot movement")

    async def stop_all(self) -> None:
        """Scheduler cancellation lets the running movement release its own link."""

    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1, 2})

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return ("Memory A", "Memory B")

    async def preset_flat(self) -> None:
        await self.write_command(codec.command(codec.RECALL["flat"]))

    async def preset_zero_g(self) -> None:
        await self.write_command(codec.command(codec.RECALL["zero_g"]))

    async def preset_anti_snore(self) -> None:
        await self.write_command(codec.command(codec.RECALL["anti_snore"]))

    async def preset_memory(self, memory_num: int) -> None:
        await self.write_command(codec.command(codec.RECALL[self._memory_key(memory_num)]))

    async def program_memory(self, memory_num: int) -> None:
        await self.write_command(codec.command(codec.SAVE[self._memory_key(memory_num)]))

    def _memory_key(self, memory_num: int) -> str:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported("memory slot")
        return ("a", "b")[memory_num - 1]

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        cancel = ControllerButtonSpec(
            "emons_cancel_preset", "Cancel preset",
            lambda ctrl: ctrl.write_command(codec.command(codec.CANCEL_PRESET)),
            translation_key="emons_cancel_preset", card=CARD_UTILITY, icon="mdi:stop",
        )
        preset_saves = tuple(
            save_button(
                f"emons_save_{key}", f"Save {name}",
                lambda ctrl, key=key: ctrl.write_command(codec.command(codec.SAVE[key])),
                enforce_confirmation=True,
            )
            for key, name in (("zero_g", "Zero gravity"), ("anti_snore", "Anti-snore"))
        )
        memory_saves = tuple(
            save_button(
                f"program_memory_{slot}", f"Save {name}",
                lambda ctrl, slot=slot: ctrl.program_memory(slot),
                meaning=f"Save Memory {slot}", enforce_confirmation=True, requires_confirmation=True,
            )
            for slot, name in enumerate(self.memory_slot_names, 1)
        )
        return (cancel, *preset_saves, *memory_saves)


_PRESET_FRAMES = frozenset(codec.command(code) for code in (
    *codec.RECALL.values(), *codec.SAVE.values(), codec.CANCEL_PRESET,
))


async def build_controller(ctx: BuildContext) -> BedController:
    # A migration preview uses a synthetic address and only lists static controls.
    model = ctx.variant
    if model is None or model not in app.MODELS:
        raise BedNotConnectedError("emons_receiver")
    return EmonsController(ctx.coordinator, model)
