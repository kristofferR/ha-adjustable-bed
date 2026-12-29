"""Bed Control 6.2 capability discovery and gesture handling."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Callable, Mapping
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from homeassistant.exceptions import ServiceValidationError

from ...alarm import AlarmError, AlarmRequest
from ...card import CARD_HIDDEN
from ...codec.linak import (
    ArtifactParseError,
    BedControlProduct,
    control_frame,
    selected_directions_frame,
)
from ...command_scheduler import (
    PairedFramesEnded,
    current_command_context,
    note_frame_skipped,
    recheck_next_frame,
)
from ...command_target import SupportAdmission, admitted_support
from ...const import (
    CONF_LINAK_LA10,
    LINAK_CONFIG_CHAR_UUID,
    LINAK_DEVICE_NAME_UUID,
    LINAK_ERROR_CHAR_UUID,
    LINAK_POSITION_MASK_UUID,
    LINAK_POSITION_SERVICE_UUID,
    LINAK_TIMER_CHAR_UUID,
    LINAK_TIMER_SERVICE_UUID,
)
from ...errors import BedNotConnectedError, failed, invalid
from ...execution import HOLD_CEILING_MS
from ...profiles.linak import (
    BED_CONTROL_6_2,
    BED_CONTROL_DETECT_MASK_UUID,
    LA10_STAGE_TIMEOUT_S,
    LA10_STAGES_UP,
    TempurRelaxProfile,
    bed_control_product,
)
from ..base import CONTROLLER_GESTURE_RELEASE, BedController
from ..cancellation import settled
from ..entity_specs import ControllerButtonSpec, ControllerHoldSpec
from .controller import LinakCommands
from .protocol import (
    LinakCapabilitySnapshot,
    LinakModelVariant,
    LinakProfile,
    LinakReferenceState,
    build_automatic_drive,
    build_timer_recurrence,
    decode_reference,
    decode_timer,
)
from .support import SupportLane, configured_support
from .tempur_relax import MASSAGE_SELECTION, TempurRelaxController

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..base import ControllerSession
    from ..builder import BuildContext


class HeldStages:
    """An LA10 gesture's initial axes and movement observed in its current stage."""

    def __init__(self, axes: frozenset[str], *, up: bool) -> None:
        self._stages = iter(LA10_STAGES_UP if up else reversed(LA10_STAGES_UP))
        self._axes = axes
        self._pending: frozenset[str] = frozenset()
        self._moved: set[str] = set()
        self._started = 0.0

    def axes_at(self, moving: set[str], now: float) -> frozenset[str]:
        self._moved.update(self._pending & moving)
        self._pending -= self._moved - moving
        if now - self._started >= LA10_STAGE_TIMEOUT_S:
            self._pending &= self._moved
        while not self._pending and (stage := next(self._stages, None)) is not None:
            self._pending = stage & self._axes
            self._moved = moving & self._pending
            self._started = now
        return self._pending


class BedControlDrive:
    """Share the result of each linked refresh between the two bed groups."""

    def __init__(
        self, count: int, *, passive_side: str | None = None, first_address: str | None = None,
    ) -> None:
        self.count = count
        self.passive_side = passive_side
        self.completed: set[str] = set()
        self.attempted = False
        self.ready = asyncio.Event()
        self._arrived = 0
        self._check_members: list[Callable[[], None]] = []
        self.aborted = False
        self.finished = asyncio.Event()
        self.passive_released = asyncio.Event()
        self.release_packet: bytes | None = None
        self.first_address = first_address
        self.first_released = asyncio.Event()

    def member_ready(self, check_main: Callable[[], None], support: SupportLane | None) -> None:
        self._check_members.append(check_main)
        if support is not None:
            self._check_members.append(support.require_active)
        self._arrived += 1
        if self._arrived == self.count + (self.passive_side is not None):
            self.ready.set()

    async def wait_for_members(self, check_main: Callable[[], None], support: SupportLane | None) -> None:
        self.member_ready(check_main, support)
        await self.ready.wait()
        if self.aborted:
            raise BedNotConnectedError

    def require_members_active(self) -> None:
        for check in self._check_members:
            check()

    def abort_before_ready(self) -> None:
        if not self.ready.is_set():
            self.aborted = True
            self.ready.set()

    def complete(self, address: str) -> None:
        self.completed.add(address)

    @property
    def all_complete(self) -> bool:
        return len(self.completed) == self.count


LINKED_DRIVE: ContextVar[BedControlDrive | None] = ContextVar("linak_bed_control_drive", default=None)


class BedControlController(TempurRelaxController):
    """Keep Bed Control 6.2 separate from receivers using the older app contract."""

    def __init__(self, coordinator: AdjustableBedCoordinator, *, la10: bool = False) -> None:
        self._la10 = la10
        self._references: dict[str, LinakReferenceState] = {}
        super().__init__(coordinator, profile=LinakProfile.BED_CONTROL_6_2)

    @property
    def _app_timing(self) -> TempurRelaxProfile:
        return BED_CONTROL_6_2

    async def async_discover_capabilities(self) -> None:
        client = self.client
        if client is None or not client.is_connected:
            return
        self._references.clear()
        self._capabilities = LinakCapabilitySnapshot(profile=self._profile)
        await self._async_encrypt_proxy_link()
        model, mask = LinakModelVariant.STANDARD, None
        if self._has_service(LINAK_POSITION_SERVICE_UUID):
            values = []
            for uuid in (LINAK_POSITION_MASK_UUID, BED_CONTROL_DETECT_MASK_UUID):
                value = await self._read_protocol_characteristic(uuid, expected_client=client)
                if not value:
                    raise failed("linak_capability_read_failed")
                values.append(value[0])
            mask = values[0] | values[1]
            model = LinakModelVariant.ADVANCED if mask else LinakModelVariant.TD3
        if self.client is not client:
            raise BedNotConnectedError
        self._capabilities = replace(self._capabilities, model_variant=model, actuator_mask=mask)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        if self._la10 and not self._settings.get("la10"):
            await self._remember(la10=True)
        if self._coordinator.controller is self:
            self._coordinator.cache_capability_controller()

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    async def async_validate_linked_readiness(self) -> None:
        if not self.controller_entity_discovery_complete:
            raise BedNotConnectedError
        await self._await_control_ready(expected_client=self.client)

    @asynccontextmanager
    async def _support_lane(
        self, release: bytes | None = None, *, stopping: bool = False,
    ) -> AsyncGenerator[SupportLane | None]:
        support = configured_support(self._coordinator)
        current = (
            SupportAdmission(support.entry.entry_id, support, support.stop_epoch)
            if support is not None else SupportAdmission(None)
        )
        admission = admitted_support(self._coordinator)
        if not stopping and admission is not None and current != admission:
            raise invalid("bed_changed")
        if support is None:
            yield None
        else:
            assert current.stop_epoch is not None
            async with SupportLane(release).acquire(support, stop_epoch=current.stop_epoch) as lane:
                yield lane

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        super().restore_persisted_app_state(state)
        self._la10 = self._la10 or state.get("la10") is True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError

        async def subscribe(uuid: str, handle: Callable[[bytes], None]) -> bool:
            def receive(_: Any, data: bytearray) -> None:
                if (
                    self.client is client and client.is_connected
                    and self._coordinator.controller is self
                ):
                    self.forward_raw_notification(uuid, bytes(data))
                    self._raw_protocol_data[uuid] = data.hex()
                    handle(bytes(data))

            return await self._subscribe_protocol_characteristic(uuid, receive, expected_client=client)

        if self._capabilities.actuator_mask and self._has_service(LINAK_TIMER_SERVICE_UUID):
            try:
                ready = await subscribe(LINAK_TIMER_CHAR_UUID, self._handle_timer_data)
            except TimeoutError:
                ready = False
            if ready:
                self._capabilities = replace(
                    self._capabilities, model_variant=LinakModelVariant.ADVANCED_WITH_ALARM,
                    timer_supported=True,
                )
        if not await subscribe(LINAK_CONFIG_CHAR_UUID, self._handle_config_data):
            raise failed("linak_capability_read_failed")
        name = await self._read_protocol_characteristic(LINAK_DEVICE_NAME_UUID, expected_client=client)
        if name is None:
            raise failed("linak_capability_read_failed")
        self._raw_protocol_data[LINAK_DEVICE_NAME_UUID] = bytes(name).hex()
        if self._capabilities.actuator_mask:
            for spec in (
                self._back_position_spec(), self._legs_position_spec(), self._head_position_spec(),
                self._feet_position_spec(), self._base_position_spec(),
            ):
                if not await subscribe(
                    spec.uuid, lambda data, axis=spec.source_name: self._receive_reference(axis, data),
                ):
                    raise failed("linak_capability_read_failed")
            if not await subscribe(LINAK_ERROR_CHAR_UUID, self._handle_error_data):
                raise failed("linak_capability_read_failed")
        if self.client is not client or not client.is_connected:
            raise BedNotConnectedError
        for axis in self._capabilities.position_axes:
            self._receive_reference(axis, b"", seed=True)
        self._capabilities = replace(self._capabilities, discovery_complete=True)
        self._publish_capability_state()

    def _receive_reference(self, axis: str, data: bytes, *, seed: bool = False) -> None:
        if axis not in self._capabilities.position_axes or (seed and axis in self._references):
            return
        reference = decode_reference(data, carpe_diem=True)
        self._references[axis] = reference
        self._publish_reference_state(axis, reference)

    @property
    def supports_wake_control(self) -> bool:
        return False

    def _local_axes(self) -> tuple[str, ...]:
        return super().simultaneous_movement_axes

    @property
    def simultaneous_movement_axes(self) -> tuple[str, ...]:
        local = self._local_axes()
        try:
            target = configured_support(self._coordinator)
        except ServiceValidationError:
            return local
        support = target.capability_controller if target is not None else None
        if not isinstance(support, BedControlController):
            return local
        return tuple(dict.fromkeys((*local, *support._local_axes())))

    async def async_read_group_axes(self) -> tuple[str, ...]:
        """Resolve support axes before the service admits a paired movement."""
        async with self._support_lane() as support:
            local = self._local_axes()
            return tuple(dict.fromkeys((*local, *support.controller._local_axes()))) if support else local

    @property
    def supports_automatic_drive(self) -> bool:
        return self.controller_entity_discovery_complete

    def _automatic_drive_frame(self, enabled: bool) -> bytes:
        return build_automatic_drive(enabled)

    def _handle_timer_data(self, data: bytes | bytearray) -> None:
        try:
            timer = decode_timer(data, signed_info=True)
        except ValueError as error:
            self._parsed["timer_error"] = str(error)
            return
        self._publish_timer_state(timer)

    def _movement_session_check(self, client: BleakClient | None) -> Callable[[], None]:
        coordinator = self._coordinator
        generation = coordinator.connection_generation
        stop_epoch = coordinator.stop_epoch
        cancel = coordinator.cancel_command
        operation = asyncio.current_task()

        def check() -> None:
            if (
                client is None or not client.is_connected or self.client is not client
                or coordinator.controller is not self or coordinator.connection_generation != generation
            ):
                raise BedNotConnectedError(receiver_address=coordinator.address)
            if cancel.is_set() or coordinator.stop_epoch != stop_epoch or (operation and operation.cancelling()):
                raise invalid("bed_changed")

        return check

    async def passive_release(self) -> None:
        """Own the unselected group's original links until the admitted gesture ends."""
        drive = LINKED_DRIVE.get()
        assert drive is not None
        client = self.client
        check_main = self._movement_session_check(client)
        try:
            async with self._support_lane() as support:
                async def send_release() -> None:
                    await drive.finished.wait()
                    if (packet := drive.release_packet) is not None:
                        await self._release_members(packet, client, support)

                try:
                    drive.member_ready(check_main, support)
                    await drive.finished.wait()
                finally:
                    if drive.ready.is_set() and not drive.aborted:
                        await settled(send_release())
        finally:
            drive.passive_released.set()

    async def stop_all(self) -> None:
        if CONTROLLER_GESTURE_RELEASE.get():
            return
        release = self._raw_release_command(favorite=False)
        assert release is not None
        client = self.client

        async def release_support() -> None:
            async with self._support_lane(stopping=True) as support:
                if support is not None:
                    await support.send(release, cleanup=True)

        async with self.releasing(release_support):
            await self._release_members(release, client, None)

    @property
    def supports_massage(self) -> bool:
        return self._coordinator.has_massage

    @property
    def supports_reset_defaults(self) -> bool:
        return False

    async def reset_defaults(self) -> None:
        with self.sent_state(MASSAGE_SELECTION(None)):
            await self._write_group_frames((LinakCommands.RESET_DEFAULTS,), self.client)
        await self._remember(memories={}, automatic_drive=False, alarm_enabled=False)

    async def _write_automatic_drive(self, enabled: bool, client: BleakClient | None) -> None:
        await self._write_group_frames(
            (self._automatic_drive_frame(enabled),), client, characteristic=LINAK_CONFIG_CHAR_UUID,
        )

    async def _write_massage_frames(self, frames: tuple[bytes, ...], client: BleakClient | None) -> None:
        await self._write_group_frames(frames, client, gap=self._app_timing.massage_zone_gap_s)

    async def _write_group_frames(
        self, frames: tuple[bytes, ...], client: BleakClient | None, *,
        gap: float = 0, characteristic: str | None = None,
    ) -> None:
        async with self._support_lane() as support:
            context = current_command_context()
            for index, packet in enumerate(frames):
                async def dispatch(packet: bytes = packet) -> None:
                    if support is not None:
                        support.require_active()
                    await self._write_carpe(packet, client, characteristic_uuid=characteristic, ordered=False)
                    if support is not None and not self._coordinator.cancel_command.is_set():
                        await support.send(packet, characteristic=characteristic)

                try:
                    if index and gap:
                        await asyncio.sleep(gap)
                    if characteristic is None and context is not None and context.paired_frame is not None:
                        await context.paired_frame(dispatch)
                    else:
                        await dispatch()
                except BaseException:
                    for _ in frames[index + 1:]:
                        note_frame_skipped()
                    raise

    async def _write_light(self, command: bytes) -> None:
        await self._write_group_frames((command,), self.client)

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if (
            command and (0x80 <= command[0] <= 0x91 or command[0] in {0xA8, 0xA9})
            and repeat_count == 1 and cancel_event is None
        ):
            if not self.supports_massage:
                raise self.not_supported("massage")
            await self._write_massage_frames((command,), self.client)
            return
        await super().write_command(command, repeat_count, repeat_delay_ms, cancel_event)

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and not self._supports_alarm_weekdays(alarm.weekdays):
            raise AlarmError("linak_alarm_recurrence", "Choose a one-time alarm or every day")
        if alarm.enabled and alarm.wake_action == "none" and not alarm.massage:
            raise AlarmError("alarm_needs_effect", "Choose a favorite or massage for the alarm")

    def _supports_alarm_weekdays(self, weekdays: tuple[int, ...]) -> bool:
        return not weekdays or super()._supports_alarm_weekdays(weekdays)

    def _alarm_recurrence(self, alarm: AlarmRequest) -> bytes:
        return super()._alarm_recurrence(alarm) if alarm.weekdays else build_timer_recurrence(0, 0)

    def _alarm_needs_automatic_drive(self, alarm: AlarmRequest) -> bool:
        return not alarm.massage and super()._alarm_needs_automatic_drive(alarm)

    async def _enable_automatic_drive_for_alarm(self) -> None:
        await super()._enable_automatic_drive_for_alarm()
        recheck_next_frame()

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        await self.check_alarm(alarm)
        client = self.client
        if alarm.enabled and self._alarm_needs_automatic_drive(alarm):
            async with self._settings_restored_if_unsent():
                await self._enable_automatic_drive_for_alarm()
        # Snapshot after the configuration step, so only timer delivery decides
        # whether the alarm settings survive an interrupted command.
        async with self._settings_restored_if_unsent():
            if alarm.enabled:
                await self._write_alarm_timer(alarm, client)
            else:
                await self._remember(alarm_enabled=False)
                await self._clear_timer_packet(client)

    def validate_selected_sections(self, sections: frozenset[str]) -> None:
        # The app chooses up to two ordinary sections and treats BASE as exclusive.
        if not sections or len(sections) > 2 or ("base" in sections and len(sections) != 1):
            raise self.not_supported("the selected motor sections")

    async def move_selected_sections(
        self, sections: frozenset[str], up: bool, duration_ms: int | None = None,
    ) -> None:
        self.validate_selected_sections(sections)
        await self._run_held(up=up, axes=sections, duration_ms=duration_ms, validate_axes=True)

    async def move_routed_sections(
        self, sections: frozenset[str], up: bool, duration_ms: int, *,
        expected_axes: frozenset[str] | None = None,
    ) -> None:
        await self._run_held(up=up, axes=sections, duration_ms=duration_ms, expected_axes=expected_axes)

    async def _move_with_stop(self, command: bytes) -> None:
        axis = ("head", "feet", "base", "legs", "back")[command[0] // 2 - 1]
        await self.move_selected_sections(frozenset({axis}), bool(command[0] & 1))

    async def _carpe_move(
        self, command: bytes, *, duration_ms: int | None = None, favorite: bool = False,
    ) -> None:
        primary = self._primary_controller
        automatic = (
            favorite and primary is not None
            and primary._capabilities.model_variant is not LinakModelVariant.TD3
            and self._settings["automatic_drive"]
        )
        context = current_command_context()
        if favorite:
            duration_ms = HOLD_CEILING_MS if automatic or duration_ms is None else duration_ms
        if automatic and context is not None:
            self._automatic_favorite = context
            context.bounded_after_lease = True
        try:
            await self._run_held(up=False, frame=command, duration_ms=duration_ms, favorite=favorite)
        finally:
            if self._automatic_favorite is context:
                self._automatic_favorite = None

    async def program_memory(self, memory_num: int) -> None:
        async with self._support_lane() as support:
            if support is not None:
                support.require_active()
            await super().program_memory(memory_num)
            if support is not None:
                await support.send(control_frame(self._app_timing.save_opcodes[memory_num - 1]))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = super().controller_button_specs
        if not self.controller_entity_discovery_complete:
            return buttons
        buttons = (*buttons, ControllerButtonSpec(
            "linak_reset_defaults", "Reset defaults", _reject_reset,
            translation_key="reset_defaults", confirmed_press_fn=_confirm_reset,
            requires_confirmation=True, enforce_confirmation=True,
            config=True, entity_registry_enabled_default=False, scheduler_resource="configuration",
            combine_sides=False,
        ))
        if not self._owns_primary_features:
            return buttons
        return (*buttons, ControllerButtonSpec(
            "linak_home", "Home", _press_home, translation_key="linak_home",
            hold=ControllerHoldSpec("home", release_button_key="release_held_control"),
            combine_sides=False, card=CARD_HIDDEN,
        ))

    async def home(self) -> None:
        """Home runs whole-bed down on primary, including an LA10 main."""
        if not self._owns_primary_features:
            raise self.not_supported("Home on this bed")
        await self._carpe_move(control_frame(0))

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (*super().held_control_options, "home") if self._owns_primary_features else super().held_control_options

    async def preset_flat(self) -> None:
        await self._hold_high_flat(up=False, duration_ms=HOLD_CEILING_MS)

    async def preset_both_up(self) -> None:
        await self._hold_high_flat(up=True, duration_ms=HOLD_CEILING_MS)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if control in {"flat", "all_up"}:
            await self._hold_high_flat(up=control == "all_up", duration_ms=duration_ms)
        elif control == "home":
            await self._carpe_move(control_frame(0), duration_ms=duration_ms)
        else:
            await super().hold_control(control, duration_ms)

    async def _hold_high_flat(self, *, up: bool, duration_ms: int) -> None:
        primary = self._primary_controller
        if primary is None or not primary.controller_entity_discovery_complete:
            raise BedNotConnectedError
        if primary._capabilities.model_variant is LinakModelVariant.TD3:
            await self.move_routed_sections(frozenset({"back", "legs"}), up, duration_ms)
        elif self._la10:
            await self._run_held(up=up, duration_ms=duration_ms, staged=True)
        else:
            await self._run_held(up=up, frame=control_frame(int(up)), duration_ms=duration_ms)

    async def _run_held(
        self, *, up: bool, duration_ms: int | None, frame: bytes | None = None,
        axes: frozenset[str] = frozenset(), staged: bool = False, favorite: bool = False,
        validate_axes: bool = False, expected_axes: frozenset[str] | None = None,
    ) -> None:
        release = self._raw_release_command(favorite=favorite)
        async with self._support_lane(release) as support:
            await self._drive(
                up=up, duration_ms=duration_ms, frame=frame, axes=axes, staged=staged,
                validate_axes=validate_axes, expected_axes=expected_axes, release_command=release, support=support,
            )

    async def _release_members(
        self, packet: bytes, client: BleakClient | None, support: SupportLane | None,
    ) -> None:
        main_error = None
        if self.client is client and client is not None and client.is_connected:
            try:
                await self._write_carpe(packet, client, cancel_event=asyncio.Event())
            except Exception as error:
                main_error = error
        if support is not None:
            try:
                await support.send(packet, cleanup=True)
            except Exception:
                if main_error is None:
                    raise
        if main_error is not None:
            raise main_error

    async def _drive(
        self, *, up: bool, duration_ms: int | None, frame: bytes | None, axes: frozenset[str],
        staged: bool, validate_axes: bool, expected_axes: frozenset[str] | None,
        release_command: bytes | None, support: SupportLane | None,
    ) -> None:
        client = self.client
        context = current_command_context()
        drive = LINKED_DRIVE.get() or BedControlDrive(1)
        cancel = self._coordinator.cancel_command
        main_axes = frozenset(self._local_axes())
        support_axes = frozenset(support.controller._local_axes()) if support else frozenset()
        if staged:
            # Standard and TD3 have manual controls but no LA10 reference sections.
            main_axes = frozenset(self._capabilities.position_axes)
            support_axes = frozenset(support.controller._capabilities.position_axes) if support else frozenset()
        available = main_axes | support_axes
        if (validate_axes and axes - available) or (expected_axes is not None and expected_axes != available):
            raise self.not_supported("the selected motor sections")
        await drive.wait_for_members(self._movement_session_check(client), support)
        loop = asyncio.get_running_loop()
        pulse_count, gap_ms = self.motor_pulse_settings()
        deadline = loop.time() + duration_ms / 1000 if duration_ms is not None else float("inf")
        plan = None
        attempted = False
        released = False
        pulses = 0

        def before_movement_write() -> None:
            nonlocal attempted
            # Every receiver takes its own GATT lock. Recheck after that wait.
            try:
                drive.require_members_active()
            except (BedNotConnectedError, ServiceValidationError):
                note_frame_skipped()
                raise
            attempted = True
            drive.attempted = True

        async def release(command: bytes | None, *, completed: bool = False) -> None:
            nonlocal released
            if command is None or released or not (drive.attempted or completed):
                return
            released = True

            if drive.passive_side == "left":
                drive.release_packet = command
                drive.finished.set()
                await drive.passive_released.wait()
            if drive.first_address is not None and drive.first_address != self._coordinator.address:
                await drive.first_released.wait()
            try:
                await self._release_members(command, client, support)
            finally:
                if drive.first_address == self._coordinator.address:
                    drive.first_released.set()
                if drive.passive_side == "right":
                    drive.release_packet = command
                    drive.finished.set()

        if context is not None and context.group_id is not None:
            async def paired_stop(_operation: object) -> None:
                await release(release_command)

            context.paired_abort_stop = paired_stop

        async with self.releasing(lambda: release(release_command)):
            try:
                while not cancel.is_set() and loop.time() < deadline and (duration_ms is not None or pulses < pulse_count):
                    if self.client is not client or client is None or not client.is_connected:
                        raise BedNotConnectedError
                    wanted = axes
                    if staged:
                        support_refs = support.controller._references if support else {}
                        references = self._references | support_refs
                        if plan is None and references:
                            plan = HeldStages(frozenset(references), up=up)
                        if plan is not None:
                            wanted = plan.axes_at(
                                {axis for axis, reference in references.items() if reference.speed > 0},
                                loop.time(),
                            )
                            if not wanted:
                                drive.complete(self._coordinator.address)

                    async def dispatch(wanted: frozenset[str] = wanted) -> None:
                        if (packet := frame or _axis_packet(wanted & main_axes, up)) is not None:
                            await self._write_carpe(packet, client, before_write=before_movement_write, ordered=False)
                        if support is not None and (packet := frame or _axis_packet(wanted & support_axes, up)) is not None:
                            await support.send(packet, before_write=before_movement_write)

                    if context is not None and context.paired_frame is not None:
                        await context.paired_frame(dispatch)
                    else:
                        await dispatch()
                    if drive.all_complete:
                        break
                    pulses += 1
                    if duration_ms is not None or pulses < pulse_count:
                        await asyncio.sleep(min(gap_ms / 1000, max(0, deadline - loop.time())))
                if not attempted and cancel.is_set():
                    note_frame_skipped()
            except PairedFramesEnded:
                pass
            finally:
                # A peer can already be waiting in the next round. End that
                # wait before either side takes its turn in ordered release.
                if context is not None and (finish := context.finish_paired_frames) is not None:
                    await settled(finish())
            if drive.all_complete:
                await release(LinakCommands.MOVE_STOP, completed=True)



async def _press_home(controller: BedController) -> None:
    if not isinstance(controller, BedControlController):
        raise BedNotConnectedError
    await controller.home()


async def _reject_reset(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


async def _confirm_reset(controller: BedController) -> None:
    if not isinstance(controller, BedControlController):
        raise BedNotConnectedError
    await controller.reset_defaults()


def _axis_packet(axes: frozenset[str], up: bool) -> bytes | None:
    return selected_directions_frame(dict.fromkeys(axes, up)) if axes else None


def build_bed_control(ctx: BuildContext) -> BedControlController:
    try:
        # An admitted LA10 may advertise outside pairing mode on reconnect.
        product = bed_control_product(ctx.manufacturer_data, allow_unpaired_la10=True)
    except ArtifactParseError:
        product = BedControlProduct.FILTERED
    if product is BedControlProduct.FILTERED:
        raise invalid("feature_not_supported", device_name=ctx.coordinator.name, feature="Bed Control 6.2")
    return BedControlController(
        ctx.coordinator, la10=product is BedControlProduct.LA10 or ctx.data.get(CONF_LINAK_LA10) is True,
    )
