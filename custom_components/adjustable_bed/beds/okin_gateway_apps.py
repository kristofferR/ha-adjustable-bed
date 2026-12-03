"""The swissflex and rummel remote sessions on Okin's E5 gateway carrier."""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from bleak.exc import BleakError

from ..card import memory_card
from ..codec.okin_nframe import gateway_frame
from ..command_scheduler import (
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
)
from ..const import CONF_OKIN_GATEWAY_RECEIVER, DEVICE_INFO_READ_TIMEOUT
from ..errors import BedNotConnectedError, invalid
from ..execution import HOLD_CEILING_MS, STREAM_HOLD, ExecutionCapabilities
from ..profiles import okin_gateway_apps as profile
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

RECEIVER_ERROR = "okin_gateway_receiver"
_INTERVAL = profile.REFRESH_MS / 1000
_WRITE_TIMEOUT = 1.0
_NOTIFY_TIMEOUT = 3.0
_RECALL_MS = 1000


@dataclass(frozen=True, slots=True)
class Roles:
    write: BleakGATTCharacteristic
    feedback: BleakGATTCharacteristic
    response: bool
    information: tuple[BleakGATTCharacteristic, ...]


def select_roles(client: BleakClient, address: str) -> Roles:
    """Find unique exact roles across the peer's discovered services."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError(RECEIVER_ERROR)
    chars = [char for service in client.services for char in service.characteristics]
    tx = [char for char in chars if char.uuid.lower() == profile.WRITE_UUID]
    rx = [char for char in chars if char.uuid.lower() == profile.FEEDBACK_UUID]
    if len(tx) != 1 or len(rx) != 1 or tx[0].handle == rx[0].handle:
        raise BedNotConnectedError(RECEIVER_ERROR)
    modes = {"write", "write-without-response"}.intersection(tx[0].properties)
    if len(modes) != 1 or {"notify", "indicate"}.intersection(rx[0].properties) != {"notify"}:
        raise BedNotConnectedError(RECEIVER_ERROR)
    info = [char for char in chars if char.uuid.lower() in profile.INFO_ROLES]
    counts = Counter(char.uuid.lower() for char in info)
    return Roles(
        tx[0], rx[0], "write" in modes,
        tuple(char for char in info if counts[char.uuid.lower()] == 1 and "read" in char.properties),
    )


@dataclass(slots=True, eq=False)
class _Link:
    client: BleakClient
    roles: Roles
    is_current: Callable[[], bool]
    icons: dict[str, str] = field(default_factory=dict)
    information: dict[str, str] = field(default_factory=dict)
    notification_token: object | None = None
    subscribed: bool = False
    pending_release: bool = False


class _CommandEnded(Exception):
    """A write reached dispatch after its admission ended."""


class OkinGatewayAppController(BedController):
    """Run only the selected layout on the qualified, subscribed link."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, app: profile.GatewayApp,
        layout: profile.Layout, address: str,
    ) -> None:
        super().__init__(coordinator)
        self._app = app
        self._layout = layout
        self._address = address
        self._link: _Link | None = None
        self._controls = {
            f"{motor}_{direction}": mask
            for motor, masks in (
                *((motor, app.motion_keys[motor]) for motor in layout.motors),
                ("combined", layout.combined),
            )
            for direction, mask in zip(("up", "down"), masks, strict=True)
        }
        self._controls.update(
            (f"memory_{slot}", mask)
            for slot, mask in enumerate(app.memory_keys[:layout.slots], 1)
        )

    @property
    def control_characteristic_uuid(self) -> str:
        return profile.WRITE_UUID

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_toggle(self) -> None:
        await self._press_icon(20)

    async def _press_icon(self, key: int) -> None:
        await self._hold(self._app.icon_keys[key], profile.REFRESH_MS, self._coordinator.cancel_command)

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD

    def _check_link(self, link: _Link) -> None:
        if (
            self._link is not link or self.client is not link.client
            or not link.client.is_connected or not link.is_current()
        ):
            raise BedNotConnectedError()

    def _live(self) -> _Link:
        link = self._link
        if link is None or not link.subscribed:
            raise BedNotConnectedError()
        self._check_link(link)
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        if client is None or session.address.upper() != self._address:
            raise BedNotConnectedError(RECEIVER_ERROR)
        link = _Link(client, select_roles(client, self._address), session.is_current)
        self._link = link
        # The signed read queue starts with an initial read of its first item.
        info = link.roles.information
        async with self._ble_lock:
            for char in (*info[:1], *info):
                self._check_link(link)
                try:
                    async with asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
                        payload = await client.read_gatt_char(char)
                except (BleakError, TimeoutError):
                    continue
                self._check_link(link)
                role = profile.INFO_ROLES[char.uuid.lower()]
                link.information[role] = bytes(payload).decode(errors="replace").strip("\x00")
        await self.start_notify()
        session.store_device_info(link.information.get("manufacturer"), link.information.get("model"))

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        if link is None:
            raise BedNotConnectedError()

        token = object()

        def receive(sender: BleakGATTCharacteristic, payload: bytearray) -> None:
            if link.notification_token is not token:
                return
            try:
                self._check_link(link)
            except BedNotConnectedError:
                return
            target = link.roles.feedback
            if sender.handle != target.handle or sender.uuid.lower() != profile.FEEDBACK_UUID:
                return
            self.forward_raw_notification(target.uuid, bytes(payload))
            if state := self._app.feedback.get(bytes(payload[2:7])):
                role, appearance = state
                link.icons[role] = appearance

        async with self._ble_lock:
            self._check_link(link)
            if link.subscribed:
                return
            link.notification_token = token
            try:
                async with asyncio.timeout(_NOTIFY_TIMEOUT):
                    await link.client.start_notify(link.roles.feedback, receive)
                self._check_link(link)
            except BaseException:
                link.notification_token = None
                link.icons.clear()
                raise
            link.subscribed = True

    async def stop_notify(self) -> None:
        link = self._link
        if link is None or not link.subscribed or not link.client.is_connected:
            return
        async with self._ble_lock:
            self._check_link(link)
            if not link.subscribed:
                return
            link.notification_token = None
            link.subscribed = False
            link.icons.clear()
            async with asyncio.timeout(_NOTIFY_TIMEOUT):
                await link.client.stop_notify(link.roles.feedback)

    def on_disconnect(self) -> None:
        self._link = None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        try:
            link = self._live()
        except BedNotConnectedError:
            return {}
        # Serial is read in the app's metadata sequence and omitted from exports.
        return {
            "app_indicators": dict(link.icons),
            "device_information": {key: value for key, value in link.information.items() if key != "serial"},
        }

    async def _write(
        self, link: _Link, mask: int, cancel: asyncio.Event, *,
        deadline: float | None = None, cleanup: bool = False, owns_release: bool = False,
    ) -> float | None:
        self._check_link(link)
        context = current_command_context()
        caller_is_cancelling = capture_caller_cancellation()
        loop = asyncio.get_running_loop()
        submitted_at = None

        def admit() -> None:
            self._check_link(link)
            if cleanup:
                return
            now = loop.time()
            if (
                cancel.is_set() or caller_is_cancelling()
                or (deadline is not None and now >= deadline)
                or (context is not None and (
                    (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _CommandEnded

        def record_submission() -> None:
            nonlocal submitted_at
            submitted_at = loop.time()
            if owns_release:
                link.pending_release = True

        def submit() -> None:
            admit()
            record_submission()

        backend = native_bluez_backend(link.client)

        async def guarded_write(frame: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.roles.write, frame,
                response=link.roles.response, admit=admit, on_submit=record_submission,
                track_command_write=not cleanup,
            )

        await self._write_gatt_with_retry(
            profile.WRITE_UUID, gateway_frame(mask), cancel_event=cancel,
            characteristic=link.roles.write, expected_client=link.client, response=link.roles.response,
            on_submit=submit if backend is None else None,
            write_operation=guarded_write if backend is not None else None,
            settle_write=True, write_timeout=_WRITE_TIMEOUT, track_command_write=not cleanup,
        )
        return submitted_at

    async def _release(self, link: _Link) -> None:
        if not link.pending_release:
            return
        fresh = asyncio.Event()
        loop = asyncio.get_running_loop()
        delivered = False
        failure: BleakError | TimeoutError | None = None
        # Both the synchronous idle and the first timer idle are due at release.
        for tick in range(profile.RELEASE_TICKS + 1):
            started = loop.time()
            try:
                submitted = await self._write(link, 0, fresh, cleanup=True)
            except BleakError as err:
                failure = err
            except TimeoutError as err:
                # BlueZ correlates D-Bus replies to individual calls. Other
                # response writers may match a late reply to the next write.
                if link.roles.response and native_bluez_backend(link.client) is None:
                    raise
                failure = err
            else:
                if submitted is not None:
                    delivered = True
                    started = submitted
            if 0 < tick < profile.RELEASE_TICKS:
                await self._wait(fresh, started + _INTERVAL)
        if not delivered:
            if failure is not None:
                raise failure
            raise BedNotConnectedError()
        link.pending_release = False
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def stop_all(self) -> None:
        link = self._live()
        context = current_command_context()
        if link.pending_release:
            await self._release(link)
        elif context is None or not any(owner.cleanup_stop_sent for owner in context.preempted_contexts):
            await self._write(link, 0, asyncio.Event())

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = stop_all

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._controls)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._controls:
            raise invalid("okin_gateway_hold_control")
        if type(duration_ms) is not int or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise invalid("okin_gateway_hold_duration", limit=HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._hold(self._controls[control], duration_ms, self._coordinator.cancel_command)

    async def _hold(self, mask: int, duration_ms: int, cancel: asyncio.Event) -> None:
        link = self._live()
        if link.pending_release:
            raise invalid("okin_gateway_release_pending")
        loop = asyncio.get_running_loop()
        hold_ms = self.leased_hold_ms(duration_ms)
        end = loop.time() + hold_ms / 1000
        refreshes = (hold_ms + profile.REFRESH_MS - 1) // profile.REFRESH_MS
        async with self.releasing(lambda: self._release(link)):
            limit = asyncio.timeout_at(end)
            try:
                async with limit:
                    for _ in range(refreshes):
                        if cancel.is_set() or loop.time() >= end:
                            break
                        submitted = await self._write(link, mask, cancel, deadline=end, owns_release=True)
                        if submitted is None:
                            return
                        await self._wait(cancel, min(submitted + _INTERVAL, end))
            except _CommandEnded:
                return
            except TimeoutError:
                if not limit.expired():
                    raise

    @staticmethod
    async def _wait(cancel: asyncio.Event, until: float) -> None:
        try:
            async with asyncio.timeout_at(until):
                await cancel.wait()
        except TimeoutError:
            pass

    async def write_command(
        self, command: bytes, repeat_count: int = 1,
        repeat_delay_ms: int = profile.REFRESH_MS, cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Allow only the active layout's movement and recall words."""
        if command == gateway_frame(0):
            await self.stop_all()
            return
        for control, mask in self._controls.items():
            if command == gateway_frame(mask):
                duration_ms = repeat_count * profile.REFRESH_MS
                self.validate_hold_control(control, duration_ms)
                await self._hold(mask, duration_ms, cancel_event or self._coordinator.cancel_command)
                return
        raise invalid("okin_gateway_hold_control")

    async def _tap(self, control: str) -> None:
        duration = min(HOLD_CEILING_MS, self._coordinator.motor_pulse_count * profile.REFRESH_MS)
        await self.hold_control(control, duration)

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    async def move_head_up(self) -> None:
        await self._tap("head_up")

    async def move_head_down(self) -> None:
        await self._tap("head_down")

    async def move_feet_up(self) -> None:
        await self._tap("feet_up")

    async def move_feet_down(self) -> None:
        await self._tap("feet_down")

    async def preset_flat(self) -> None:
        raise self.not_supported("Flat")

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return self._layout.slots

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def preset_memory(self, memory_num: int) -> None:
        await self.recall_memory(memory_num, hold_ms=_RECALL_MS)

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        self._memory_number(slot)
        await self.hold_control(f"memory_{slot}", hold_ms)

    def _memory_number(self, slot: int) -> int:
        if type(slot) is not int or not 1 <= slot <= self.memory_slot_count:
            raise self.not_supported(f"Memory {slot}")
        return self._app.memory_keys[slot - 1]

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        mask = self._memory_number(memory_num)
        link = self._live()
        if link.pending_release:
            raise invalid("okin_gateway_release_pending")
        lock_icon = self._app.save_lock_icon
        if lock_icon is not None and link.icons.get(lock_icon) == "red":
            raise invalid("okin_gateway_save_locked")
        cancel = self._coordinator.cancel_command
        sequence = (profile.ARM_MASK,) * profile.ARM_TICKS + (mask,) * profile.SAVE_TICKS
        async with self.releasing(lambda: self._release(link)):
            try:
                for tick, word in enumerate(sequence):
                    if cancel.is_set():
                        note_frame_skipped()
                        return
                    submitted = await self._write(
                        link, word, cancel, owns_release=tick >= profile.ARM_TICKS,
                    )
                    if submitted is None:
                        return
                    await self._wait(cancel, submitted + _INTERVAL)
            except _CommandEnded:
                return
            link.pending_release = False

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        if key != control and control.startswith("memory_") and control in self._controls:
            return ControllerHoldSpec(control)
        return None

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        memory_saves = tuple(
            ControllerButtonSpec(
                key=f"program_memory_{slot}", name=f"Save memory {slot}",
                press_fn=lambda c, n=slot: c.program_memory_confirmed(n),
                translation_key=f"program_memory_{slot}",
                enforce_confirmation=True, scheduler_resource="configuration", combine_sides=False,
                card=memory_card(slot, save=True),
            )
            for slot in range(1, self.memory_slot_count + 1)
        )
        accessory_presses = tuple(
            ControllerButtonSpec(
                key=key, name=name,
                press_fn=lambda c, icon_id=icon_id: require_controller(c, OkinGatewayAppController)._press_icon(icon_id),
                cancel_movement=False, combine_sides=False, entity_registry_enabled_default=False,
            )
            for key, name, icon_id in (
                ("toggle_sync", "Synchronization", 13),
                ("toggle_outlet", "Outlet", 14),
                ("toggle_child_lock", "Child lock", 25),
            )
        )
        return (*memory_saves, *accessory_presses)

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                key=motor, translation_key="combined_movement" if motor == "combined" else motor,
                open_fn=lambda c: require_controller(c, OkinGatewayAppController)._tap(up),
                close_fn=lambda c: require_controller(c, OkinGatewayAppController)._tap(down),
                stop_fn=lambda c: c.stop_all(),
                timed_move_fn=lambda c, raising, ms: c.hold_control(up if raising else down, ms),
                scheduler_resource="*", hold=ControllerMotorHoldSpec(up, down, stop_scope="side"),
            )
        return tuple(spec(motor) for motor in (*self._layout.motors, "combined"))


async def build_controller(ctx: BuildContext) -> OkinGatewayAppController:
    """Allow only an explicit, matching app, layout and owner-confirmed address."""
    app = profile.PROFILES[ctx.bed_type]
    address = ctx.coordinator.address
    variant = ctx.variant
    if (
        variant is None or variant not in app.layouts
        or ctx.data.get(CONF_OKIN_GATEWAY_RECEIVER)
        != profile.receiver_confirmation(ctx.bed_type, variant, address)
    ):
        raise BedNotConnectedError(RECEIVER_ERROR)
    return OkinGatewayAppController(ctx.coordinator, app, app.layouts[variant], address.upper())
