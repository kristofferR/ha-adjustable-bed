"""The owner-selected HILDING ANDERS direct Bluetooth route."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..bluetooth_transport import client_uses_esphome_proxy, client_uses_hci_management
from ..codec.okin_nframe import gateway_frame
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..errors import BedNotConnectedError, HildingAndersResponseBackendError, invalid
from ..execution import HOLD_CEILING_MS
from ..profiles.okin_nframe import (
    HILDING_ANDERS,
    HILDING_ANDERS_NAME_LIMIT,
    HILDING_ANDERS_NAME_UUID,
    HILDING_ANDERS_REFRESH_MS,
    HILDING_ANDERS_WRITE_UUID,
    OkinNFrameProfile,
    hilding_anders_confirms_address,
)
from .base import BedController, ProfileExecution
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .entity_specs import ControllerButtonSpec, ControllerHoldSpec, ControllerMotorHoldSpec
from .gatt_write import GattWriteDeadlineExpired, gatt_write_deadline

if TYPE_CHECKING:
    from collections.abc import Callable

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .entity_specs import MotorControlSpec
    from .lifecycle import ControllerSession

TAP_MS: Final = 1000
_WRITE_TIMEOUT: Final = 1.0
_WRITE_MODES: Final = frozenset({"write", "write-without-response"})


class _HoldEnded(Exception):
    """A queued refresh lost admission."""


def resolve_writer(client: BleakClient, address: str) -> tuple[BleakGATTCharacteristic, bool]:
    """Identify one exact writer and one advertised ATT mode without GATT I/O."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError("hilding_anders_receiver")
    try:
        matches = [
            char
            for service in client.services
            for char in service.characteristics
            if char.uuid.lower() == HILDING_ANDERS_WRITE_UUID
        ]
    except BleakError as err:
        raise BedNotConnectedError("hilding_anders_receiver") from err
    if len(matches) == 1 and len(modes := _WRITE_MODES.intersection(matches[0].properties)) == 1:
        response = "write" in modes
        # Both clients can drop a cancelled reply waiter while its ATT response
        # is still in flight. A new release waiter could consume that reply.
        if response and (client_uses_esphome_proxy(client) or client_uses_hci_management(client)):
            raise HildingAndersResponseBackendError
        return matches[0], response
    raise BedNotConnectedError("hilding_anders_receiver")


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    backend: object
    writer: BleakGATTCharacteristic
    response: bool
    is_current: Callable[[], bool]


class HildingAndersController(ProfileExecution[OkinNFrameProfile], BedController):
    """Refresh only the signed movement words on the verified link."""

    profile = HILDING_ANDERS
    _link: _Link | None = None
    # The link whose release never went out.
    _unreleased: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return HILDING_ANDERS_WRITE_UUID

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        address = session.address.upper()
        if (
            client is None
            or not session.is_current()
            or not hilding_anders_confirms_address(self._coordinator.entry.data, address)
        ):
            raise BedNotConnectedError("hilding_anders_receiver")
        writer, response = resolve_writer(client, address)
        self._link = _Link(client, getattr(client, "_backend", None), writer, response, session.is_current)

    def on_disconnect(self) -> None:
        self._link = None

    def _require_current(self, link: _Link) -> None:
        if (
            self._link is not link
            or self.client is not link.client
            or getattr(link.client, "_backend", None) is not link.backend
            or not link.client.is_connected
            or not link.is_current()
        ):
            note_frame_skipped()
            raise BedNotConnectedError()

    async def _write_mask(
        self,
        link: _Link,
        mask: int,
        cancel: asyncio.Event,
        *,
        deadline: float,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        self._require_current(link)
        caller_cancelling = capture_caller_cancellation()
        context = current_command_context()

        def admit() -> None:
            self._require_current(link)
            now = asyncio.get_running_loop().time()
            if not mask:
                if now >= deadline:
                    raise GattWriteDeadlineExpired
                return
            if (
                cancel.is_set()
                or now >= deadline
                or caller_cancelling()
                or (context is not None and (
                    (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _HoldEnded

        def submit() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = native_bluez_backend(link.client)

        async def write_bluez(frame: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.writer, frame, response=link.response,
                admit=admit, on_submit=on_submit, track_command_write=bool(mask),
            )

        await self._write_gatt_with_retry(
            HILDING_ANDERS_WRITE_UUID, gateway_frame(mask), cancel_event=cancel,
            response=link.response, characteristic=link.writer, expected_client=link.client,
            on_submit=submit if backend is None else None,
            write_operation=write_bluez if backend is not None else None,
            settle_write=True, write_timeout=_WRITE_TIMEOUT,
            write_deadline=None if mask else deadline, track_command_write=bool(mask),
        )

    async def _release(self, link: _Link) -> None:
        """Send same-link neutral frames within the signed release window."""
        loop = asyncio.get_running_loop()
        period = self.profile.hold.release_ms / 1000
        cancel = asyncio.Event()
        deadline = loop.time() + self.profile.hold.releases * period
        sent = False
        failure: Exception | None = None

        def mark_dispatch() -> None:
            nonlocal started
            started = loop.time()

        started = loop.time()
        try:
            async with gatt_write_deadline(deadline):
                for tick in range(self.profile.hold.releases):
                    started = loop.time()
                    # A settling write can fail with its own error after the timer fires.
                    if started >= deadline:
                        break
                    try:
                        await self._write_mask(
                            link, 0, cancel, deadline=deadline, on_submit=mark_dispatch,
                        )
                    except (BleakError, TimeoutError) as err:
                        failure = err
                    else:
                        sent = True
                    following_tick = started + period
                    if following_tick >= deadline:
                        break
                    if tick + 1 < self.profile.hold.releases:
                        await asyncio.sleep(max(0, following_tick - loop.time()))
        except GattWriteDeadlineExpired as err:
            failure = failure or err
        self._unreleased = None if sent else link
        if not sent:
            raise failure or BedNotConnectedError()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.profile.keys)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.profile.keys:
            raise self.not_supported(control)
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("hilding_anders_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._link
        if link is None:
            note_frame_skipped()
            raise BedNotConnectedError()

        context = current_command_context()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        period = HILDING_ANDERS_REFRESH_MS / 1000
        submitted = False
        started = loop.time()

        def mark_submitted() -> None:
            nonlocal started, submitted
            started = loop.time()
            submitted = True

        async def release() -> None:
            if not submitted:
                return
            try:
                await self._release(link)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        timer = asyncio.timeout_at(deadline)
        write_timed_out = False
        async with self.releasing(release):
            try:
                async with timer:
                    while not cancel.is_set():
                        started = loop.time()
                        try:
                            await self._write_mask(
                                link, self.profile.keys[control], cancel,
                                deadline=deadline, on_submit=mark_submitted,
                            )
                        except TimeoutError:
                            write_timed_out = True
                            raise
                        try:
                            await asyncio.wait_for(cancel.wait(), max(0, started + period - loop.time()))
                        except TimeoutError:
                            pass
            except _HoldEnded:
                pass
            except TimeoutError:
                if write_timed_out or not timer.expired():
                    raise
            if not submitted:
                note_frame_skipped()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = HILDING_ANDERS_REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec, scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side",
                    press_hold_ms=TAP_MS, press_is_native=True,
                ),
            )
            for spec in super().motor_control_specs
            if spec.key in self.profile.axes
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "hilding_anders_lower_both", "Lower head and foot",
                lambda ctrl: ctrl.hold_control("combined_down", TAP_MS),
                icon="mdi:arrow-down",
                translation_key="hilding_anders_lower_both",
                scheduler_resource="*",
                hold=ControllerHoldSpec("combined_down"),
            ),
        )

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", TAP_MS)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        """The scheduler ends movement and its owning hold releases the link.

        Only a release that never went out is left to send.
        """
        if self._unreleased is not None and self._unreleased is self._link:
            await self._release(self._unreleased)

    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")


async def async_rename_receiver(coordinator: AdjustableBedCoordinator, name: str) -> None:
    """Connect, write the settings page's new Bluetooth name as the app does, and disconnect."""
    if not hilding_anders_confirms_address(coordinator.entry.data, coordinator.address):
        raise BedNotConnectedError("hilding_anders_receiver")
    # Java's trim() drops the control characters and spaces at either end.
    value = name.strip("".join(map(chr, range(0x21))))
    if not 1 <= len(value.encode("utf-16-le")) // 2 <= HILDING_ANDERS_NAME_LIMIT:
        raise invalid("hilding_anders_name", limit=HILDING_ANDERS_NAME_LIMIT)
    from .okin_remote_bts import Writer, async_rename_settings

    def payload(client: BleakClient, _address: str) -> tuple[Writer, bytes] | None:
        chars = [
            char
            for service in client.services
            for char in service.characteristics
            if char.uuid.lower() == HILDING_ANDERS_NAME_UUID
        ]
        if len(chars) != 1:
            return None
        if "write" in chars[0].properties:
            return Writer(chars[0], True), value.encode()
        if "write-without-response" in chars[0].properties:
            return Writer(chars[0], False), value.encode()
        return None

    # The app writes every valid name, even one the receiver already advertises.
    await async_rename_settings(
        coordinator, value, payload, receiver_error="hilding_anders_receiver",
        skip_advertised=False,
    )
