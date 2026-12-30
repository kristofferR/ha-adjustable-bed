"""Ordinary KomfyD controls for one configured seating receiver."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Final, NamedTuple, cast

from homeassistant.components import bluetooth

from ...card import CARD_PRESETS
from ...codec import kaidi as codec
from ...command_scheduler import current_command_context
from ...command_target import admitted_command_target
from ...controller_state import StateKey
from ...errors import BedModelMismatchError, BedNotConnectedError, invalid
from ...profiles.komfyd_seating import (
    KomfyDSeatingProfile,
    seating_profile,
    seating_record_conflicts,
)
from ..base import RELEASE_ANSWER_SECONDS
from ..catalog_buttons import confirmed_memory_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from .comfy import LOCK_OWNER, LOCK_STATUS, LOCKED, ComfyController

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...command_scheduler import CommandContext
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

ACTIVE_SEAT: Final = StateKey[str | None]("komfyd_active_seat")
_PRESETS: Final = ("upright", "reclined")
# Allow a roster reply within the release cleanup budget.
_RELEASE_ROSTER_WAIT_S: Final = 0.25
_MOTION_ROWS: Final = {
    "headrest": "head",
    "recline": "legs",
    "footrest": "legs",
    "lumbar": "lumbar",
}


class SeatRoute(NamedTuple):
    client: BleakClient
    generation: int
    source: int
    target: int
    revision: int
    release_revision: int

    @property
    def mesh(self) -> tuple[int, int, int]:
        return self.generation, self.source, self.target


class _SeatFeedback(NamedTuple):
    route: SeatRoute
    opcode: int
    cancel: asyncio.Event
    deadline: float | None
    waiter_cancel: asyncio.Event | None = None

    def applies_to(self, route: SeatRoute | None) -> bool:
        return (
            self.route == route
            and not self.cancel.is_set()
            and (self.waiter_cancel is None or not self.waiter_cancel.is_set())
            and (self.deadline is None or asyncio.get_running_loop().time() < self.deadline)
        )


def _motor_stop_state(key: str) -> StateKey[bool | None]:
    return StateKey[bool | None](f"komfyd_{key}_stop")


class _SeatRosterPending(Exception):
    """The original link can still report its destination before a release."""


class KomfyDSeatingController(ComfyController):
    """Use the existing Kaidi application writer on a matched seating route."""

    profile: KomfyDSeatingProfile

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        self._bank = 1
        self._selection_revision = 0
        self._roster_revision = 0
        self._release_revision = 0
        self._confirmed_destination: int | None = None
        self._other_destinations: set[int] = set()
        self._reported_destination: int | None = None
        self._feedback: _SeatFeedback | None = None
        self._failed_release: tuple[SeatRoute, Callable[[], Awaitable[None]]] | None = None
        # Reply 46 carries no request ID. Keep its outstanding slot even when
        # the active operation or roster no longer permits applying the reply.
        self._lock_query: _SeatFeedback | None = None
        self._lock_updated = asyncio.Event()
        super().__init__(coordinator, seating_profile(coordinator.entry.data))
        self._reset_feedback()
        self.forward_controller_state_updates(ACTIVE_SEAT("1"))

    def _publish(self) -> None:
        self.forward_controller_state_updates(
            LOCK_STATUS(self._lock_status if self._lock_status != "unknown" else None),
            LOCKED(None if self._lock_status == "unknown" else self._lock_status != "unlocked"),
            LOCK_OWNER(self._lock_owner),
        )

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            "profile": self.profile.key,
            "room": self.profile.room,
            "raw_type": self.profile.raw_type,
            "acu": self.profile.actuators,
            "owner": self._lock_owner,
            "bank": self._bank,
            "selection_revision": self._selection_revision,
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        expected = self.persisted_app_state
        if all(state.get(key) == expected[key] for key in ("profile", "room", "raw_type", "acu")):
            owner = state.get("owner")
            if type(owner) is int and 0 <= owner <= 255:
                self._lock_owner = owner
                self._publish()
            bank = state.get("bank")
            revision = state.get("selection_revision")
            if (
                type(bank) is int
                and bank in self.profile.banks
                and type(revision) is int
                and revision >= 0
            ):
                self._bank = bank
                self._selection_revision = revision
                self.forward_controller_state_updates(ACTIVE_SEAT(str(bank)))

    def _reset_feedback(self) -> None:
        self._roster_revision += 1
        self._feedback = None
        self._memory_ack.set()
        self._lock_updated.set()
        self._lock_status = "unknown"
        self._publish()

    def _new_roster(self) -> None:
        self._other_destinations.clear()
        self._reported_destination = None
        self._reset_feedback()

    def _set_confirmed_destination(self, destination: int | None) -> None:
        # Keep this across roster refreshes so a change cannot revive an earlier release.
        if self._confirmed_destination is not None and destination != self._confirmed_destination:
            self._release_revision += 1
            self._discard_failed_release()
        self._confirmed_destination = destination

    def on_disconnect(self) -> None:
        self._discard_failed_release()
        self._confirmed_destination = None
        self._lock_query = None
        super().on_disconnect()
        self._new_roster()

    def _check_receiver(self) -> None:
        address = self._coordinator.address
        info = bluetooth.async_last_service_info(self._coordinator.hass, address, connectable=False)
        if info is not None and seating_record_conflicts(
            address, info.address, info.manufacturer_data, self.profile
        ):
            self._discard_failed_release()
            raise BedModelMismatchError("komfyd_seating_receiver")

    def _current_route(self) -> SeatRoute | None:
        generation, source, target = self._mesh_route
        client = self.client
        if (
            not source
            or source == codec.BROADCAST
            or not target
            or not 0 < target < 2**31
            or target in self._other_destinations
            or client is None
            or not client.is_connected
        ):
            return None
        return SeatRoute(client, generation, source, target, self._roster_revision, self._release_revision)

    def _check_seat_route(self, route: SeatRoute) -> None:
        if self._current_route() != route:
            raise BedNotConnectedError("komfyd_seating_receiver")

    def _check_release_route(self, route: SeatRoute) -> None:
        self._check_receiver()
        if route.release_revision != self._release_revision:
            raise BedNotConnectedError("bed_lost_during_movement")
        if (
            self.client is route.client
            and route.client.is_connected
            and self._mesh_route == (route.generation, route.source, None)
            and route.target not in self._other_destinations
            and self._reported_destination in (None, route.target)
            and not self._roster.is_set()
        ):
            raise _SeatRosterPending
        # A refreshed roster may re-confirm the original receiver on this link.
        current = self._current_route()
        if current is None or current.client is not route.client or current.mesh != route.mesh:
            raise BedNotConnectedError("bed_lost_during_movement")

    async def _release_pressed(
        self,
        route: SeatRoute,
        opcode: int,
        context: CommandContext | None,
        *,
        check_retry: Callable[[], None] | None = None,
    ) -> None:
        def check() -> None:
            if check_retry is not None:
                check_retry()
            self._check_release_route(route)

        deadline = asyncio.get_running_loop().time() + _RELEASE_ROSTER_WAIT_S
        while True:
            try:
                check()
                await self._send_release(
                    route.target,
                    route.source,
                    opcode,
                    context,
                    before_write=check,
                )
                return
            except _SeatRosterPending:
                # Admission can also meet a refresh during write pacing. No release
                # frame has been submitted, so wait outside the writer for the reply.
                try:
                    async with asyncio.timeout_at(deadline):
                        await self._roster.wait()
                except TimeoutError as err:
                    raise BedNotConnectedError("bed_lost_during_movement") from err

    def _discard_failed_release(self) -> None:
        if self._failed_release is not None:
            _, retry = self._failed_release
            self._failed_release = None
            self._coordinator.discard_failed_hold_release(retry)

    def _can_retry_release(self, route: SeatRoute) -> bool:
        if self._coordinator.controller is not self:
            return False
        try:
            self._check_release_route(route)
        except _SeatRosterPending:
            return True
        except BedNotConnectedError:
            return False
        return True

    def _discard_stale_release(self) -> None:
        if self._failed_release is not None and not self._can_retry_release(self._failed_release[0]):
            self._discard_failed_release()

    def _retain_failed_release(self, route: SeatRoute, opcode: int) -> None:
        if self._failed_release is not None or not self._can_retry_release(route):
            return

        def check_retry() -> None:
            if self._failed_release != (route, retry) or self._coordinator.controller is not self:
                raise BedNotConnectedError("bed_stop_unconfirmed")

        async def resend() -> None:
            # STOP itself is shielded. Bound the retry even if no caller can cancel it.
            async with asyncio.timeout(RELEASE_ANSWER_SECONDS):
                await self._release_pressed(route, opcode, None, check_retry=check_retry)
            self._discard_failed_release()

        async def retry() -> None:
            try:
                await self._settle_release(resend())
            except Exception as err:  # noqa: BLE001 - report an unconfirmed stop
                self._discard_stale_release()
                raise BedNotConnectedError("bed_stop_unconfirmed") from err

        self._failed_release = (route, retry)
        self._coordinator.retain_failed_hold_release(retry)

    async def _finish_press(
        self, route: SeatRoute, opcode: int, context: CommandContext | None
    ) -> None:
        released = False

        async def release() -> None:
            nonlocal released
            await self._release_pressed(route, opcode, context)
            released = True

        try:
            await self._settle_release(release())
        except (Exception, asyncio.CancelledError) as err:
            # Cancellation can propagate after the shielded release has succeeded.
            if not released:
                self._retain_failed_release(route, opcode)
                if context is not None:
                    context.hold_cleanup_error = (
                        err if isinstance(err, Exception) else BedNotConnectedError("bed_stop_unconfirmed")
                    )
            raise

    async def _destination(self) -> SeatRoute:
        self._check_receiver()
        try:
            await self._ensure_session()
        except (ConnectionError, TimeoutError) as err:
            raise BedNotConnectedError("komfyd_seating_receiver") from err
        self._check_receiver()
        if (route := self._current_route()) is None:
            raise BedNotConnectedError("komfyd_seating_receiver")
        return route

    async def async_after_connect(self, session: ControllerSession) -> None:
        await self._write_control(await self._destination(), "query", self._bank)

    async def async_validate_linked_readiness(self) -> None:
        await self._destination()

    def _notification(self, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        frame = bytes(data)
        reply = codec.parse_notification(frame)
        if isinstance(reply, codec.ControlReply):
            self.forward_raw_notification(codec.NOTIFY_CHAR_UUID, frame)
            self._control_reply(frame, reply)
            return
        if (
            isinstance(reply, codec.OwnAddress)
            and self._own is not None
            and (reply.vaddr or codec.BROADCAST) != self._own
        ):
            self._set_confirmed_destination(None)
            self._target = None
            self._roster.clear()
            self._new_roster()
        elif isinstance(reply, codec.RosterChange):
            self._new_roster()
        elif isinstance(reply, codec.PingReply):
            target = reply.signed_vaddr
            if reply.node == self._coordinator.address.upper():
                if self._target != target:
                    self._reset_feedback()
                if self._reported_destination is not None and target != self._reported_destination:
                    self._other_destinations.update((self._reported_destination, target))
                self._reported_destination = target
                if target <= 0 or target in self._other_destinations:
                    self._set_confirmed_destination(None)
                    self._target = None
                    self._roster.set()
                    self._discard_stale_release()
                    return
                self._set_confirmed_destination(target)
            else:
                self._other_destinations.add(target)
                if self._confirmed_destination == target:
                    self._set_confirmed_destination(None)
                if self._target == target:
                    self._target = None
                    self._reset_feedback()
        super()._notification(_sender, data)
        if isinstance(reply, (codec.RosterChange, codec.PingReply)):
            self._discard_stale_release()

    def _control_reply(self, frame: bytes, reply: codec.ControlReply) -> None:
        lock_reply = reply.command == 0x46
        pending = self._lock_query if lock_reply else self._feedback
        if pending is None or len(frame) != 14 or frame[10] != 1:
            return
        route, opcode = pending.route, pending.opcode
        if (
            reply.command != opcode
            or int.from_bytes(frame[1:5], "little") != route.source
            or int.from_bytes(frame[6:10], "little") != route.target
            or self.client is not route.client
            or self._generation != route.generation
        ):
            return
        if lock_reply:
            # A reply to an abandoned query drains it without updating lock state.
            self._lock_query = None
            if self._feedback is not pending:
                return
        self._feedback = None
        if not pending.applies_to(self._current_route()):
            return
        if 0x29 <= opcode <= 0x3C:
            self._memory_ack.set()
            return
        if opcode == 0x46:
            if reply.value == 0:
                self._lock_owner = 0
        elif reply.value:
            self._lock_owner = reply.value
        else:
            # Only the query establishes that an owner of zero means unlocked.
            return
        self._lock_status = (
            "unlocked"
            if not reply.value
            else "local"
            if reply.value == self._lock_owner
            else "other"
        )
        self._publish()
        self._lock_updated.set()
        self._coordinator.save_app_state(self)

    async def _write_control(
        self,
        route: SeatRoute,
        action: str,
        bank: int,
        *,
        before_write: Callable[[], None] | None = None,
    ) -> _SeatFeedback | None:
        opcode = self.profile.opcode(action, bank)

        armed: _SeatFeedback | None = None

        def admit() -> None:
            nonlocal armed
            self._check_seat_route(route)
            self._check_receiver()
            if before_write is not None:
                before_write()
            if action == "query":
                self._require_lock_query_resolved()
            if action in ("query", "lock") or action.startswith("memory_"):
                deadline = (
                    asyncio.get_running_loop().time() + self.profile.lock_query_timeout_s
                    if action == "query"
                    else None
                )
                armed = _SeatFeedback(route, opcode, self._coordinator.cancel_command, deadline)
                self._feedback = armed
                if action == "query":
                    self._lock_query = armed
                    self._lock_updated.clear()
                    if self._lock_status != "unknown":
                        self._lock_status = "unknown"
                        self._publish()

        delivered = False
        try:
            if not await self._write_frame(
                codec.control(route.target, route.source, opcode),
                None,
                route.mesh,
                before_write=admit,
            ):
                raise BedNotConnectedError
            self._check_seat_route(route)
            delivered = True
            return armed
        finally:
            if not delivered and self._feedback is armed:
                self._feedback = None

    def _require_lock_query_resolved(self) -> None:
        if self._lock_query is not None:
            raise invalid("komfyd_seating_lock_reply_pending")

    def _require_unlocked(self) -> None:
        self._require_lock_query_resolved()
        if self._lock_status != "unlocked":
            raise invalid("komfyd_seating_locked")

    async def _motion_route(self) -> SeatRoute:
        route = await self._destination()
        self._discard_stale_release()
        if self._failed_release is not None:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        if self._lock_status == "unknown":
            pending = self._lock_query
            if pending is None:
                pending = await self._write_control(route, "query", self._bank)
            elif pending is self._feedback and pending.applies_to(route):
                # A fresh link queries on startup. This motion can use that same
                # reply, but STOP must still cancel the motion's wait for it.
                pending = pending._replace(waiter_cancel=self._coordinator.cancel_command)
                self._feedback = self._lock_query = pending
            else:
                raise invalid("komfyd_seating_lock_reply_pending")
            assert pending is not None and pending.deadline is not None
            try:
                async with asyncio.timeout_at(pending.deadline):
                    await self._lock_updated.wait()
            except TimeoutError:
                pass
            finally:
                if self._feedback is pending:
                    self._feedback = None
            self._check_seat_route(route)
        self._require_unlocked()
        return route

    async def _press(
        self,
        bank: int,
        action: str,
        release: str,
        duration_ms: int | None = None,
        *,
        stop_state: StateKey[bool | None] | None = None,
    ) -> None:
        self._require_active_bank(bank)
        route = await self._motion_route()
        attempted = False
        context = current_command_context()

        def start() -> None:
            nonlocal attempted
            self._require_unlocked()
            self._require_active_bank(bank)
            attempted = True
            if stop_state is not None:
                self.forward_controller_state_updates(stop_state(True))

        try:
            await self._write_control(route, action, bank, before_write=start)
            duration = (
                duration_ms
                if duration_ms is not None
                else (self._coordinator.motor_pulse_count * self._coordinator.motor_pulse_delay_ms)
            )
            try:
                await asyncio.wait_for(
                    self._coordinator.cancel_command.wait(), self.leased_hold_ms(duration) / 1000
                )
            except TimeoutError:
                pass
        finally:
            if attempted:
                try:
                    await self._finish_press(route, self.profile.opcode(release, bank), context)
                finally:
                    if stop_state is not None:
                        self.forward_controller_state_updates(stop_state(None))

    @property
    def selected_command_target(self) -> str:
        profile = self.profile
        return f"{profile.room}:{profile.raw_type}:{profile.actuators}:{self._bank}:{self._selection_revision}"

    def _require_active_bank(self, bank: int) -> None:
        admitted = admitted_command_target(self._coordinator)
        if bank != self._bank or (
            admitted is not None and admitted != self.selected_command_target
        ):
            raise invalid("komfyd_seating_control")

    def _command_bank(self) -> int:
        self._require_active_bank(self._bank)
        return self._bank

    async def move_seat(
        self,
        bank: int,
        motor: str,
        up: bool,
        duration_ms: int | None = None,
    ) -> None:
        self._require_active_bank(bank)
        if motor not in self.profile.motors(bank):
            raise invalid("komfyd_seating_control")
        row = _MOTION_ROWS[motor]
        # On the combined back/foot layout the lower arrow opens the seat.
        direction = "up" if up != (motor == "recline") else "down"
        await self._press(
            bank,
            f"{row}_{direction}",
            f"{row}_stop",
            duration_ms,
            stop_state=_motor_stop_state(f"seat_{bank}_{motor}"),
        )

    async def _move(self, axis: str, up: bool) -> None:
        motor = {
            "back": "headrest",
            "head": "headrest",
            "legs": "footrest",
            "lumbar": "lumbar",
        }.get(axis)
        if motor is None:
            raise NotImplementedError("No seating motor for this control")
        if motor not in self.profile.motors(self._bank):
            raise NotImplementedError("No seating motor for this control")
        await self.move_seat(self._bank, motor, up)

    async def _stop(self, axis: str) -> None:
        # STOP cancels the operation. Only that operation owns its release.
        return None

    async def stop_all(self) -> None:
        return None

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.profile.axes)

    @property
    def supports_preset_flat(self) -> bool:
        return False

    async def preset_flat(self) -> None:
        raise NotImplementedError("Use the seating posture controls")

    @property
    def supports_lights(self) -> bool:
        return False

    async def _light(self, enabled: bool) -> None:
        raise NotImplementedError("KomfyD seating has no lighting control")

    @property
    def supports_discrete_light_control(self) -> bool:
        return False

    def _select_bank(self, value: str) -> None:
        bank = int(value)
        if bank not in self.profile.seat_buttons and bank != self._bank:
            raise invalid("option_unavailable")
        if self._current_route() is None:
            raise BedNotConnectedError("komfyd_seating_receiver")
        self._check_receiver()
        if bank != self._bank:
            self._bank = bank
            self._selection_revision += 1
            self.forward_controller_state_updates(ACTIVE_SEAT(value))
            self._coordinator.save_app_state(self)

    async def select_bank(self, value: str) -> None:
        self._select_bank(value)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if len(self.profile.banks) == 1:
            return ()
        return (
            ControllerSelectSpec(
                "komfyd_active_seat",
                "komfyd_active_seat",
                ACTIVE_SEAT,
                tuple(
                    str(bank)
                    for bank in self.profile.banks
                    if bank == self._bank or bank in self.profile.seat_buttons
                ),
                lambda ctrl, value: cast(KomfyDSeatingController, ctrl).select_bank(value),
                local_select_fn=self._select_bank,
                available_fn=lambda ctrl: (
                    cast(KomfyDSeatingController, ctrl)._current_route() is not None
                ),
            ),
        )

    def _motor_spec(self, bank: int, motor: str) -> MotorControlSpec:
        key = f"seat_{bank}_{motor}"
        return MotorControlSpec(
            key,
            f"komfyd_seating_{motor}",
            lambda ctrl: cast(KomfyDSeatingController, ctrl).move_seat(bank, motor, True),
            lambda ctrl: cast(KomfyDSeatingController, ctrl).move_seat(bank, motor, False),
            lambda ctrl: cast(KomfyDSeatingController, ctrl)._stop(motor),
            timed_move_fn=lambda ctrl, up, ms: cast(KomfyDSeatingController, ctrl).move_seat(
                bank, motor, up, ms
            ),
            available_fn=lambda ctrl: (
                isinstance(ctrl, KomfyDSeatingController) and ctrl._bank == bank
            ),
            scheduler_resource=key,
            stop_only_state=_motor_stop_state(key),
            translation_placeholders={"seat": str(bank)},
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            self._motor_spec(self._bank, motor) for motor in self.profile.motors(self._bank)
        )

    @property
    def shown_motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            self._motor_spec(bank, motor)
            for bank in self.profile.banks
            for motor in self.profile.motors(bank)
        )

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        if motor not in {f"seat_{self._bank}_{axis}" for axis in self.profile.motors(self._bank)}:
            raise invalid("komfyd_seating_control")

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return _PRESETS

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in _PRESETS:
            raise invalid("komfyd_seating_control")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self._press(self._command_bank(), control, "preset_stop", duration_ms)

    async def _preset(self, action: str) -> None:
        await self._press(self._command_bank(), action, "preset_stop")

    def validate_control(self, action: str) -> None:
        # The released bed action cannot authorize the seating receiver's controls.
        raise invalid("komfyd_seating_control")

    async def enroll_room(self) -> None:
        raise invalid("komfyd_seating_receiver")

    async def seat_lock(self, action: str) -> None:
        if action not in ("lock", "unlock", "query"):
            raise invalid("komfyd_seating_control")
        bank = self._bank if action == "query" else self._command_bank()
        route = await self._destination()
        if action == "query":
            await self._write_control(route, action, bank)
            return

        def admit() -> None:
            self._require_active_bank(bank)
            if action == "unlock":
                self._require_lock_query_resolved()
            self._lock_status = "unknown"
            self._feedback = None
            self._publish()

        await self._write_control(route, action, bank, before_write=admit)
        if action == "unlock":
            await self._write_control(route, "query", bank)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            *(
                ControllerButtonSpec(
                    f"komfyd_seating_{action}",
                    action,
                    lambda ctrl, action=action: cast(KomfyDSeatingController, ctrl)._preset(action),
                    translation_key=f"komfyd_seating_{action}",
                    card=CARD_PRESETS,
                    hold=ControllerHoldSpec(action),
                )
                for action in _PRESETS
            ),
            *(
                ControllerButtonSpec(
                    f"komfyd_seating_{action}",
                    action,
                    lambda ctrl, action=action: cast(KomfyDSeatingController, ctrl).seat_lock(
                        action
                    ),
                    translation_key=f"komfyd_seating_{action}",
                    diagnostic=action == "query",
                    requires_confirmation=action == "unlock",
                    enforce_confirmation=action == "unlock",
                )
                for action in ("lock", "unlock", "query")
            ),
            *(
                confirmed_memory_button(slot)
                for slot in sorted(self.memory_slots_programmed_by_presets)
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return ()

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "komfyd_seating_lock_status",
                "komfyd_seating_lock_status",
                LOCK_STATUS,
                "mdi:lock",
            ),
        )

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return (
            frozenset(range(1, self.memory_slot_count + 1))
            if self.profile.can_store
            else frozenset()
        )

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    def validate_memory_recall(self, memory_num: int) -> None:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise invalid("komfyd_seating_control")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        bank = self._command_bank()
        route = await self._motion_route()
        self._require_active_bank(bank)
        self._memory_ack.clear()
        cancel = self._coordinator.cancel_command
        acknowledged = asyncio.create_task(self._memory_ack.wait())
        cancelled = asyncio.create_task(cancel.wait())
        started = False
        pending: _SeatFeedback | None = None

        def admit_recall() -> None:
            self._require_unlocked()
            if not started:
                self._require_active_bank(bank)

        try:
            while not self._memory_ack.is_set() and not cancel.is_set():
                pending = await self._write_control(
                    route,
                    f"memory_{memory_num}",
                    bank,
                    before_write=admit_recall,
                )
                started = True
                await asyncio.wait(
                    (acknowledged, cancelled),
                    timeout=self.profile.memory_repeat_s,
                    return_when=asyncio.FIRST_COMPLETED,
                )
            if not cancel.is_set():
                self._check_seat_route(route)
        finally:
            if self._feedback is pending:
                self._feedback = None
            acknowledged.cancel()
            cancelled.cancel()
            await asyncio.gather(acknowledged, cancelled, return_exceptions=True)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        if not self.profile.can_store:
            raise NotImplementedError("This seating receiver cannot save memory")
        bank = self._command_bank()
        route = await self._motion_route()

        def admit() -> None:
            self._require_active_bank(bank)
            self._require_unlocked()

        await self._write_control(route, f"save_{memory_num}", bank, before_write=admit)
