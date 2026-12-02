"""Bounded movement for the two Hästens remote layouts."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.backends.service import BleakGATTService
from bleak.exc import BleakError

from ..codec import okin_nframe as codec
from ..command_scheduler import current_command_context, note_frame_skipped
from ..const import CONF_HASTENS_RECEIVER_ADDRESS, DEVICE_INFO_READ_TIMEOUT
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS
from ..profiles.okin_nframe import HASTENS, HASTENS_LAYOUTS, HASTENS_REFRESH_MS, OkinNFrameProfile
from .base import BedController, ProfileExecution, require_controller
from .builder import BuildContext
from .entity_specs import ControllerMotorHoldSpec, MotorControlSpec

if TYPE_CHECKING:
    from ..command_scheduler import StreamMember
    from ..coordinator import AdjustableBedCoordinator
    from .lifecycle import ControllerSession

INFO_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
MODEL_UUID: Final = "00002a24-0000-1000-8000-00805f9b34fb"
_TAP_MS: Final = 1000
_WRITE_TIMEOUT_S: Final = 1.0


class _ExpiredStreamTick(Exception):
    """A motor hold ended while a refresh waited for the writer."""


class _NoLiveStreamMembers(Exception):
    """The remaining motor holds ended while a release waited for the writer."""


@dataclass(slots=True, eq=False)
class _Link:
    client: BleakClient
    tx: BleakGATTCharacteristic
    response: bool
    encode: Callable[[int], bytes]
    is_current: Callable[[], bool]
    pending_release: bool = False


async def qualify_receiver(
    client: BleakClient,
    address: str,
    model: str | None,
    *,
    is_current: Callable[[], bool],
) -> _Link:
    """Resolve the ordinary roles and check the exact model without writing."""
    if model is None or model not in HASTENS_LAYOUTS or client.address.upper() != address.upper():
        raise BedNotConnectedError("hastens_receiver_mismatch")
    if not client.is_connected or not is_current():
        raise BedNotConnectedError()

    def role(service: BleakGATTService | None, uuid: str) -> BleakGATTCharacteristic:
        matches = [char for char in service.characteristics if char.uuid == uuid] if service else []
        if len(matches) != 1:
            raise BedNotConnectedError("hastens_receiver_mismatch")
        return matches[0]

    try:
        control = client.services.get_service(codec.SERVICE_UUID)
        if control is None:
            raise BedNotConnectedError("hastens_receiver_mismatch")
        tx = role(control, codec.WRITE_UUID)
        rx = role(control, codec.STATUS_UUID)
        model_char = role(client.services.get_service(INFO_SERVICE), MODEL_UUID)
        if (
            not {"write", "write-without-response"}.intersection(tx.properties)
            or "notify" not in rx.properties
            or "read" not in model_char.properties
        ):
            raise BedNotConnectedError("hastens_receiver_mismatch")
        encode = (
            codec.frame if control.get_characteristic(codec.REVISION_SELECTOR_UUID)
            else codec.gateway_frame
        )
        async with asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
            live_model = bytes(await client.read_gatt_char(model_char))
    except (BleakError, TimeoutError) as exc:
        raise BedNotConnectedError("hastens_receiver_mismatch") from exc
    if not client.is_connected or not is_current():
        raise BedNotConnectedError()
    if live_model != model.encode("ascii"):
        raise BedNotConnectedError("hastens_receiver_mismatch")
    return _Link(client, tx, "write" in tx.properties, encode, is_current)


class HastensController(ProfileExecution[OkinNFrameProfile], BedController):
    """Send only ordinary motor masks on the qualified connection."""

    profile = HASTENS

    def __init__(self, coordinator: AdjustableBedCoordinator, address: str, model: str) -> None:
        super().__init__(coordinator)
        self._address = address
        self._model = model
        self._link: _Link | None = None
        self._stream_link: _Link | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        if session.client is None or session.address.upper() != self._address:
            raise BedNotConnectedError("hastens_receiver_mismatch")
        async with self._ble_lock:
            self._link = await qualify_receiver(
                session.client, self._address, self._model, is_current=session.is_current,
            )
        session.store_device_info(None, self._model)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def on_disconnect(self) -> None:
        self._link = None

    def _live(self, link: _Link | None = None) -> _Link:
        current = self._link
        if (
            current is None
            or (link is not None and current is not link)
            or self.client is not current.client
            or not current.client.is_connected
            or not current.is_current()
        ):
            raise BedNotConnectedError()
        return current

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.profile.keys)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.profile.keys:
            raise invalid("hastens_motor_only")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("hastens_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        await self._hold(control, duration_ms)

    async def _hold(
        self, control: str, duration_ms: int, cancel_event: asyncio.Event | None = None,
    ) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._live()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        limit = self.leased_hold_ms(duration_ms) / 1000
        async with self.releasing(lambda: self._release(link)):
            timer = asyncio.timeout(limit)
            try:
                async with timer:
                    while not cancel.is_set():
                        await self._write_mask(link, self.profile.keys[control], cancel)
                        await asyncio.sleep(self.stream_tick_s)
            except TimeoutError:
                if not timer.expired():
                    raise

    async def _write_mask(
        self,
        link: _Link,
        mask: int,
        cancel: asyncio.Event,
        *,
        repeats: int = 1,
        delay_ms: int = HASTENS_REFRESH_MS,
        mask_at_dispatch: Callable[[], int] | None = None,
    ) -> None:
        def encode_at_dispatch() -> bytes:
            nonlocal mask
            assert mask_at_dispatch is not None
            mask = mask_at_dispatch()
            return link.encode(mask)

        def submitted() -> None:
            self._live(link)
            if mask:
                link.pending_release = True

        await self._write_gatt_with_retry(
            codec.WRITE_UUID, link.encode(mask), repeats, delay_ms, cancel,
            response=link.response, characteristic=link.tx, expected_client=link.client,
            command_factory=encode_at_dispatch if mask_at_dispatch is not None else None,
            on_submit=submitted, settle_write=True,
            write_timeout=_WRITE_TIMEOUT_S, track_command_write=True,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = HASTENS_REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Route known frame words through the same bounded hold or release."""
        link = self._live()
        if command == link.encode(0):
            await self.stop_all()
            return
        control = next((key for key, mask in self.profile.keys.items() if command == link.encode(mask)), None)
        if control is None:
            raise invalid("hastens_motor_only")
        await self._hold(control, repeat_count * HASTENS_REFRESH_MS, cancel_event)

    async def _release(self, link: _Link) -> None:
        if not link.pending_release:
            return
        # Keep the immediate neutral and the nominal idle tail in this wire lane.
        await self._write_mask(
            link, 0, asyncio.Event(), repeats=self.profile.hold.releases,
            delay_ms=self.profile.hold.release_ms,
        )
        link.pending_release = False
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    @property
    def stream_tick_s(self) -> float:
        return HASTENS_REFRESH_MS / 1000

    def _stream_mask(self, members: tuple[StreamMember, ...]) -> int:
        mask = 0
        for member in members:
            mask |= self.profile.keys[f"{member.motor}_{member.action}"]
        if mask not in self.profile.keys.values():
            raise invalid("hastens_mixed_direction")
        return mask

    async def write_stream_tick(self, members: tuple[StreamMember, ...]) -> None:
        if self._stream_link is None:
            self._stream_link = self._live()
        def live_mask() -> int:
            now = asyncio.get_running_loop().time()
            if any(member.outcome is not None or member.deadline <= now for member in members):
                raise _ExpiredStreamTick
            return self._stream_mask(members)

        try:
            await self._write_mask(
                self._stream_link, 0, self._coordinator.cancel_command, mask_at_dispatch=live_mask,
            )
        except _ExpiredStreamTick:
            # The scheduler retires these members and sends the reduced or neutral mask.
            note_frame_skipped()

    async def end_stream_member(
        self, member: StreamMember, remaining: tuple[StreamMember, ...]
    ) -> None:
        started = tuple(item for item in remaining if item.wire_started is not None)
        link = self._stream_link
        if link is None or not started:
            return

        def live_mask() -> int:
            now = asyncio.get_running_loop().time()
            live = tuple(
                item for item in started if item.outcome is None and now < item.deadline
            )
            if not live:
                raise _NoLiveStreamMembers
            return self._stream_mask(live)

        try:
            await self._write_mask(
                link, 0, self._coordinator.cancel_command, mask_at_dispatch=live_mask,
            )
        except _NoLiveStreamMembers:
            note_frame_skipped()
            await self._release(link)

    async def release_stream(self) -> None:
        link, self._stream_link = self._stream_link, None
        if link is not None:
            await self._release(link)

    async def stop_all(self) -> None:
        link = self._live()
        if link.pending_release:
            await self._release(link)
            return
        context = current_command_context()
        if context is None or not any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            await self._write_mask(link, 0, asyncio.Event())

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", _TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", _TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", _TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", _TAP_MS)

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                "back", "back", lambda ctrl: ctrl.move_back_up(), lambda ctrl: ctrl.move_back_down(),
                lambda ctrl: ctrl.move_back_stop(), hold=ControllerMotorHoldSpec("back_up", "back_down"),
            ),
            MotorControlSpec(
                "legs", "legs", lambda ctrl: ctrl.move_legs_up(), lambda ctrl: ctrl.move_legs_down(),
                lambda ctrl: ctrl.move_legs_stop(), hold=ControllerMotorHoldSpec("legs_up", "legs_down"),
            ),
            MotorControlSpec(
                "combined", "head_feet",
                lambda ctrl: require_controller(ctrl, HastensController).hold_control("combined_up", _TAP_MS),
                lambda ctrl: require_controller(ctrl, HastensController).hold_control("combined_down", _TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*", hold=ControllerMotorHoldSpec("combined_up", "combined_down", stop_scope="side"),
            ),
        )

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("Memory")


async def build_controller(ctx: BuildContext) -> HastensController:
    """Require the owner-confirmed address and exact saved app layout."""
    address = ctx.coordinator.address.upper()
    if (
        ctx.variant is None or ctx.variant not in HASTENS_LAYOUTS
        or ctx.data.get(CONF_HASTENS_RECEIVER_ADDRESS) != address
    ):
        raise BedNotConnectedError("hastens_receiver_mismatch")
    return HastensController(ctx.coordinator, address, ctx.variant)
