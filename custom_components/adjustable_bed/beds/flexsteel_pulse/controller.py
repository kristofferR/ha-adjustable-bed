"""Flexsteel Pulse connection lifecycle and motion controls."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...card import CARD_PRESETS
from ...codec import okin_5a, okin_cb37, okin_flexsteel_feedback, smartoffice_desk
from ...codec import okin_seating as codec
from ...codec.okin_seating import Group
from ...command_scheduler import (
    copy_context_without_command,
    current_command_context,
    note_frame_skipped,
)
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE, CONF_PROTOCOL_VARIANT
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, failed, invalid
from ...execution import NO_EXECUTION_CAPABILITIES, STREAM_HOLD, ExecutionCapabilities
from ...profiles import flexsteel_pulse as app
from ..base import CONTROLLER_GESTURE_RELEASE, BedController, require_controller
from ..cancellation import attempt_all, cancellable, settled
from ..catalog_buttons import save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from ..gatt_write import GattWriteDeadlineExpired, gatt_write_deadline
from ..lifecycle import CapabilitySnapshotPolicy
from ..uart_roles import device_info_characteristic
from .accessories import SIDE, Accessories
from .feedback import ReceiverFeedback

if TYPE_CHECKING:
    from collections.abc import Callable, Coroutine, Mapping
    from typing import Any

    from bleak import BleakClient, BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
HARDWARE: Final = StateKey[str | None]("flexsteel_hardware")
SOFTWARE: Final = StateKey[str | None]("flexsteel_software")
CONFIG_LOADED: Final = StateKey[bool | None]("flexsteel_config_loaded")
_STARTUP_CONFIG_SECONDS = 12
_FLEX_BROADCAST_MODELS = frozenset(("audio", "rush", "sofa_okin", "kuka", "dot_air"))


class _VersionAfterStop(Exception):
    """STOP was admitted before the background version request reached the wire."""


@dataclass(slots=True)
class Link:
    client: BleakClient
    writer: BleakGATTCharacteristic | None
    notifier: BleakGATTCharacteristic | None
    next_sender_tick: float = 0.0
    # A held command's release belongs to the same live connection as its writes.
    unreleased_seats: set[int] = field(default_factory=set)


def _find_link(client: BleakClient, model: app.Model) -> Link:
    service_uuid, writer_uuid, notifier_uuid = model.gatt
    service = client.services.get_service(service_uuid)
    writer = service.get_characteristic(writer_uuid) if service else None
    notifier = service.get_characteristic(notifier_uuid) if service else None
    if writer is not None and "write-without-response" not in writer.properties:
        writer = None
    if notifier is not None and not {"notify", "indicate"}.intersection(notifier.properties):
        notifier = None
    if model.wire != app.Wire.CB37 and (writer is None or notifier is None):
        raise BedNotConnectedError("bed_missing_service")
    return Link(client, writer, notifier)


async def _move(control: str, controller: BedController) -> None:
    await require_controller(controller, FlexsteelController).hold_control(control, 1000)


async def _save(slot: int, controller: BedController) -> None:
    await controller.program_memory_confirmed(slot)


class FlexsteelController(Accessories):
    """Operate only the motion and accessories carried by the selected receiver."""

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return (
            self.model.wire == app.Wire.SEATING
            and bool(self._coordinator.position_sides)
            and not CONTROLLER_GESTURE_RELEASE.get()
        )

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD if self.supports_motor_control else NO_EXECUTION_CAPABILITIES

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        model: app.Model,
        name: str,
        layout: str,
        motors: int | None,
        sonic_count: int,
    ) -> None:
        super().__init__(coordinator)
        self.model = model
        self.layout = layout
        self.address_byte = 1
        self._programming_unresolved = False
        self._sonic_count = sonic_count
        self._motor_count = model.motors
        if model.key in app.ASHLEY_MOTOR_PREFIXES:
            self._motor_count = motors or app.ashley_motors(model.key, name) or model.motors
        elif count := app.yoga_motors(model.key, name):
            self._motor_count = min(count, len(app.AXES))
        self._link: Link | None = None
        self._session: ControllerSession | None = None
        self._jobs: set[asyncio.Task[None]] = set()
        self._pages: dict[int, okin_flexsteel_feedback.Fields] = {}
        self._requested_pages: set[int] = set()
        self._page_mask: int | None = None
        self._send_config_pages = False
        self._feedback = ReceiverFeedback(model, self.forward_controller_state_updates)
        self._startup_accessories()

    @property
    def explicit_app_state_writes(self) -> bool:
        return self.model.key == "palliser"

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        if self.model.key == "palliser":
            return {"programming_unresolved": self._programming_unresolved}
        if self.model.sided:
            return {"seat": self.address_byte}
        return None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if self.model.key == "palliser":
            self._programming_unresolved = state.get("programming_unresolved") is True
        elif self.model.sided:
            self.address_byte = 2 if self.layout != "single" and state.get("seat") == 2 else 1

    async def _record_programming(self, *, unresolved: bool) -> None:
        if unresolved:
            self._programming_unresolved = True
        try:
            await self._coordinator.async_write_app_state(
                self, {"programming_unresolved": unresolved}
            )
        except OSError as error:
            raise failed("flexsteel_program_state_storage") from error
        self._programming_unresolved = unresolved

    @property
    def control_characteristic_uuid(self) -> str:
        return self.model.gatt[1]

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True, reconcile_on_persistent_link=True)

    def capability_snapshot(self) -> dict[str, object] | None:
        if self.model.key in app.ASHLEY_MOTOR_PREFIXES:
            return {"motors": self._motor_count}
        if Group.SONIC in self.model.accessories and self._sonic_count:
            return {"sonic_count": self._sonic_count}
        return None

    def _channels_changed(self, count: int) -> None:
        if count > self._sonic_count:
            self._sonic_count = count
            if self._session is not None:
                self._session.persist_capability_snapshot(reconcile=True)

    @property
    def supports_clock_sync(self) -> bool:
        return self.model.wire in (app.Wire.CB37, app.Wire.F23) and (
            self._link is None or self._link.writer is not None
        )

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None:
            raise BedNotConnectedError
        link = _find_link(client, self.model)
        revision = device_info_characteristic(client.services, "software_revision")
        if self.model.device_info and (revision is None or "read" not in revision.properties):
            raise BedNotConnectedError("bed_missing_service")
        self._link = link
        self._session = session
        if self.model.wire == app.Wire.CB37:
            self._reset_pages()
            self._send_config_pages = False
        self._feedback.connected()
        if self.model.device_info and revision is not None:
            self._background(self._read_revision(link, revision))
            # Start the revision read without waiting for its response.
            await asyncio.sleep(0)
        self.forward_controller_state_updates(SIDE("left" if self.address_byte == 1 else "right"))
        if link.notifier is not None:
            async with self._ble_lock:
                await client.start_notify(link.notifier, partial(self._receive, link))
        if link.writer is None:
            return
        if self.model.wire == app.Wire.CB37:
            self._background(self._retry_config(link))
            await self._startup(link, okin_cb37.QUERY_CONFIG)
            await self._startup(link, self._clock_frame())
            await self._startup(link, okin_cb37.QUERY_SOFTWARE)
            self._send_config_pages = True
            self._request_missing_pages(link)
        elif self.model.device_info:
            if self.model.wire == app.Wire.ELEVATE:
                await self._start_frames(link, (okin_5a.WAKE,))
            else:
                manufacturer = device_info_characteristic(client.services, "manufacturer_name")
                if manufacturer is not None and "read" in manufacturer.properties:
                    name = await self._read_info(link, manufacturer, timeout=1)
                    if self._link is not link:
                        return
                    self._feedback.star_code = name is not None and name.lower() == "star"
                frames = (okin_5a.WAKE,) if self._feedback.star_code else ()
                if self.model.wire == app.Wire.F23:
                    frames = (*frames, self._clock_frame())
                await self._start_frames(link, frames)
        elif self.model.wire == app.Wire.DESK:
            await self._start_frames(link, (smartoffice_desk.frame(0x1000),) * 2)
        elif self.model.wire == app.Wire.SEATING:
            self._background(self._query_version(link))
        await self._refresh_accessories(link, startup=True)

    async def _read_info(
        self, link: Link, characteristic: BleakGATTCharacteristic, *, timeout: float
    ) -> str | None:
        try:
            async with asyncio.timeout(timeout):
                value = await link.client.read_gatt_char(characteristic)
        except (BleakError, OSError, TimeoutError):
            return None
        return bytes(value).decode("latin-1") if self._link is link else None

    async def _read_revision(self, link: Link, revision: BleakGATTCharacteristic) -> None:
        if (version := await self._read_info(link, revision, timeout=5)) is not None:
            try:
                self._feedback.version = int(version)
            except ValueError:
                self._feedback.version = 0
            self.forward_controller_state_updates(SOFTWARE(version))

    def _background(self, job: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(job, context=copy_context_without_command())
        self._jobs.add(task)
        task.add_done_callback(self._job_done)

    def _job_done(self, task: asyncio.Task[None]) -> None:
        self._jobs.discard(task)
        if not task.cancelled() and (error := task.exception()) is not None:
            _LOGGER.debug("Flexsteel receiver follow-up failed", exc_info=error)

    def on_disconnect(self) -> None:
        had_link = self._link is not None
        self._link = None
        self._session = None
        for task in self._jobs:
            task.cancel()
        self._feedback.reset()
        self._startup_accessories()
        self._pages.clear()
        self._requested_pages.clear()
        self._page_mask = None
        self._send_config_pages = False
        if had_link:
            self._clear_link_state()

    def _clear_link_state(self) -> None:
        state = self._coordinator.controller_state
        unknown = {update.key: update for update in self._unknown_accessories()}
        for spec in (*self.controller_state_sensor_specs, *self.controller_state_binary_sensor_specs):
            for key in (spec.state_key, *spec.attribute_keys):
                unknown[key] = StateUpdate(key, None)
        unknown[CONFIG_LOADED] = CONFIG_LOADED(None)
        self.forward_controller_state_updates(
            *(update for key, update in unknown.items() if state.get(key) is not None)
        )

    async def stop_notify(self) -> None:
        if (
            (link := self._link) is not None
            and link.notifier is not None
            and link.client.is_connected
        ):
            async with self._ble_lock:
                await link.client.stop_notify(link.notifier)

    def _live(self) -> Link:
        link = self._link
        if link is None or self.client is not link.client or not link.client.is_connected:
            raise BedNotConnectedError
        return link

    async def _send(
        self,
        link: Link,
        data: bytes,
        *,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
        lane_reserved: bool = False,
    ) -> None:
        writer = link.writer
        if writer is None:
            raise BedNotConnectedError("bed_missing_service")
        await self._write_gatt_with_retry(
            writer.uuid,
            data,
            cancel_event=cancel,
            response=False,
            characteristic=writer,
            expected_client=link.client,
            track_command_write=track,
            settle_write=True,
            on_submit=on_submit,
            on_write=on_write,
            lane_reserved=lane_reserved,
        )

    async def _startup(self, link: Link, data: bytes) -> None:
        if self._link is link:
            await self._send(link, data, cancel=asyncio.Event(), track=False)
            await asyncio.sleep(app.TICK_MS / 1000)

    async def _start_frames(self, link: Link, frames: tuple[bytes, ...]) -> None:
        for frame in frames:
            await self._send_on_tick(link, frame, track=False)

    async def _send_on_tick(self, link: Link, frame: bytes, *, track: bool) -> None:
        """Share the initializer's sender interval with explicit clock writes."""
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command if track else asyncio.Event()
        if (delay := link.next_sender_tick - loop.time()) > 0:
            await cancellable(asyncio.sleep(delay), cancel)
        if self._link is not link:
            if track:
                raise BedNotConnectedError
            return

        def submitted() -> None:
            link.next_sender_tick = loop.time() + app.TICK_MS / 1000

        await self._send(link, frame, cancel=cancel, track=track, on_submit=submitted)

    async def _query_version(self, link: Link) -> None:
        await asyncio.sleep(0.2)
        coordinator = self._coordinator
        scheduler = coordinator.command_scheduler
        stop_epoch = scheduler.stop_epoch
        submitted = False

        def current() -> bool:
            return (
                self._link is link
                and coordinator.controller is self
                and self.client is link.client
                and link.client.is_connected
            )

        def mark_submitted() -> None:
            nonlocal submitted
            if not current():
                raise BedNotConnectedError
            if scheduler.has_pending_stop or scheduler.stop_epoch != stop_epoch:
                raise _VersionAfterStop
            submitted = True

        async def query(controller: BedController) -> None:
            if controller is self and current():
                await self._send(
                    link, self._frame(Group.INFO, 0x16), track=False, on_submit=mark_submitted
                )

        while current():
            await scheduler.async_wait_for_stop_settlement()
            if not current():
                return
            cancel_counter, stop_epoch = coordinator.cancel_counter, scheduler.stop_epoch
            try:
                await coordinator.async_execute_controller_query(
                    query, run_if=current, skip_disconnect=True, preserve_idle_deadline=True
                )
            except _VersionAfterStop:
                continue
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if (
                    submitted
                    or not current()
                    or (task is not None and task.cancelling())
                    or (coordinator.cancel_counter, scheduler.stop_epoch) == (cancel_counter, stop_epoch)
                ):
                    raise
            if submitted or (coordinator.cancel_counter, scheduler.stop_epoch) == (
                cancel_counter, stop_epoch
            ):
                return
            # A STOP or a replacing motion preempted the query before submission.
            # Re-enter the query lane without starting or cancelling either command.

    def _reset_pages(self) -> None:
        self._pages.clear()
        self._requested_pages.clear()
        self._page_mask = None
        self.forward_controller_state_updates(CONFIG_LOADED(False))

    async def _retry_config(self, link: Link) -> None:
        await asyncio.sleep(_STARTUP_CONFIG_SECONDS)
        if self._link is link:
            self._reset_pages()
            await self._startup(link, okin_cb37.QUERY_CONFIG)

    def _clock_frame(self) -> bytes:
        now = dt_util.now()
        if self.model.wire == app.Wire.F23:
            return okin_5a.clock((
                (now.year - 4000) & 0xFF, now.month, now.day, now.isoweekday(),
                now.hour, now.minute, now.second,
            ))
        offset = now.utcoffset()
        return okin_cb37.clock(
            (
                (now.year - 2000) & 0xFF,
                now.month,
                now.day,
                now.isoweekday(),
                now.hour,
                now.minute,
                now.second,
            ),
            int(offset.total_seconds() / 3600) if offset is not None else 0,
        )

    async def sync_clock(self) -> None:
        if self.model.wire not in (app.Wire.CB37, app.Wire.F23):
            raise self.not_supported("clock synchronization")
        link, frame = self._live(), self._clock_frame()
        if self.model.wire == app.Wire.F23:
            await self._send_on_tick(link, frame, track=True)
        else:
            await self._send(link, frame)

    def _receive(self, link: Link, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if link is not self._link or link.notifier is None:
            return
        raw = bytes(data)
        self.forward_raw_notification(link.notifier.uuid, raw)
        match self.model.wire:
            case app.Wire.CB37:
                self._cb37_report(link, raw)
            case app.Wire.LEGACY:
                self._legacy_report(raw)
                if self.model.key == "palliser":
                    self._feedback.palliser(raw)
            case app.Wire.SEATING | app.Wire.SONIC:
                self._seating_report(raw)
            case app.Wire.CB24 | app.Wire.CB25 | app.Wire.F23:
                self._feedback.bedding(raw, asyncio.get_running_loop().time())
            case app.Wire.DESK | app.Wire.TV:
                self._feedback.office(raw, asyncio.get_running_loop().time())

    def _cb37_report(self, link: Link, raw: bytes) -> None:
        if (version := okin_cb37.software_version(raw)) is not None:
            self.forward_controller_state_updates(SOFTWARE(version))
        if (notice := okin_flexsteel_feedback.cb37_page(raw)) is None:
            self._feedback.cb37(raw, self._pages.get(1, self._pages.get(0, {})))
            return
        page, mask, fields = notice
        self._pages[page] = fields
        if page in (0, 1):
            self._page_mask = mask
        self._request_missing_pages(link)

    def _request_missing_pages(self, link: Link) -> None:
        if not self._send_config_pages or self._page_mask is None:
            return
        wanted = {i + 1 for i in range(1, 8) if self._page_mask & (1 << i)}
        missing = wanted - self._pages.keys()
        if not missing:
            self.forward_controller_state_updates(CONFIG_LOADED(True))
        if link.writer is not None:
            pages = sorted(missing - self._requested_pages)
            self._requested_pages.update(pages)
            if pages:
                self._background(self._query_pages(link, pages))

    async def _query_pages(self, link: Link, pages: list[int]) -> None:
        for page in pages:
            await self._startup(link, okin_cb37.configuration(page))

    def _seating_report(self, raw: bytes) -> None:
        broadcast = None
        if (
            self.model.key in _FLEX_BROADCAST_MODELS
            and len(raw) >= 10
            and raw[:2] == b"\xa5\x5a"
            and raw[5:7] == b"\x01\xf0"
        ):
            broadcast = codec.parse_broadcast(raw)
        rows = broadcast.records if broadcast is not None else tuple(codec.reports(raw))
        for row in rows:
            if row.address not in (1, 2, 0xFF):
                continue
            for version in codec.versions(row):
                self._version(version)
            if row.group == Group.SONIC:
                self._sonic_report(row)
            elif row.opcode == 1:
                self._accessory_report(row.address, row.group, row.payload)

        secondary_reported: set[str] = set()
        if self.model.key == "dot_air":
            secondary_rows = rows if broadcast is not None else okin_flexsteel_feedback.dot_air_reports(raw)
            for row in secondary_rows:
                if (secondary := okin_flexsteel_feedback.dot_air(row)) is not None:
                    self._feedback.seating(row.address, self.address_byte, *secondary)
                    secondary_reported.add(secondary[0])

        if broadcast is not None and broadcast.complete:
            self._finish_broadcast(raw[3], rows, secondary_reported)

    def _finish_broadcast(
        self, address: int, rows: tuple[codec.Report, ...], secondary_reported: set[str]
    ) -> None:
        if address not in (1, 2, 0xFF):
            return
        present = {
            row.group
            for row in rows
            if row.opcode == 1
            and len(row.payload) >= {Group.SONIC: 17, Group.COOL: 4}.get(row.group, 0)
        }
        for group, online in self._reported_online.get(address, {}).items():
            if online and group not in present:
                self._set_reported_online(address, group, False)
        if self.model.key == "dot_air":
            self._feedback.finish_seating_broadcast(address, self.address_byte, secondary_reported)

    def _seat_feedback_updates(self, address: int) -> tuple[StateUpdate, ...]:
        return self._feedback.for_seat(address)

    def _version(self, version: codec.Version) -> None:
        if version.address != self.address_byte:
            return
        if version.hardware is not None:
            self.forward_controller_state_updates(HARDWARE(version.hardware))
            if self.model.key in app.ASHLEY_MOTOR_PREFIXES:
                motors = app.ashley_hardware_motors(version.hardware)
                if motors is not None and motors != self._motor_count:
                    self._motor_count = motors
                    if self._session is not None:
                        self._session.persist_capability_snapshot(reconcile=True)
        if version.software is not None:
            self.forward_controller_state_updates(SOFTWARE(version.software))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "model": self.model.key,
            "config_pages": sorted(self._pages),
            "configuration": self._pages,
            "receiver_state": self._feedback.details,
            "seating_state": self._feedback.by_seat,
            "accessory_online": {
                seat: {group.name.lower(): online for group, online in states.items()}
                for seat, states in self._reported_online.items()
            },
            "sonic": self._sonic_diagnostics,
        }

    @property
    def supports_motor_control(self) -> bool:
        return self._motor_count > 0

    @property
    def supports_stop_all(self) -> bool:
        return self.supports_motor_control

    @property
    def supports_preset_flat(self) -> bool:
        return False  # The receiver exposes Home, with no evidence that it means flat.

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = list(super().controller_button_specs)
        if self.model.home:
            specs.append(
                ControllerButtonSpec(
                    "flexsteel_home",
                    "Home position",
                    lambda bed: bed.preset_flat(),
                    translation_key="flexsteel_home",
                    icon="mdi:home",
                    card=CARD_PRESETS,
                    hold=ControllerHoldSpec("home"),
                    invalidates_position=True,
                )
            )
        labels = ("Memory 1", "Memory 2", "Zero gravity", "TV position")
        for slot in sorted(self.memory_slots_programmed_by_presets):
            label = labels[slot - 1]
            specs.append(
                save_button(
                    f"flexsteel_save_{slot}",
                    f"Save {label}",
                    partial(_save, slot),
                    enforce_confirmation=True,
                    confirmed_press_fn=partial(_save, slot),
                )
            )
        return tuple(specs)

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(
            slot
            for slot in range(1, self.model.slots + 1)
            if self.is_memory_slot_programmable(slot)
        )

    @property
    def supports_memory_presets(self) -> bool:
        return self.model.slots > 0

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        if self.model.key == "palliser":
            return memory_num in (2, 3)
        return super().is_memory_slot_recallable(memory_num)

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        if self.model.key == "palliser":
            return memory_num in (2, 3)
        return 1 <= memory_num <= self.model.slots

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        if self._programming_unresolved:
            raise invalid("flexsteel_programming_unresolved")

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = (*super().controller_state_sensor_specs, *self._feedback.sensors)
        if self.model.wire == app.Wire.SEATING:
            specs = (
                *specs,
                ControllerStateSensorSpec(
                    "flexsteel_hardware", "flexsteel_hardware", HARDWARE, "mdi:chip"
                ),
            )
        if self.model.wire in (app.Wire.SEATING, app.Wire.CB37) or self.model.device_info:
            specs = (
                *specs,
                ControllerStateSensorSpec(
                    "flexsteel_software", "flexsteel_software", SOFTWARE, "mdi:chip"
                ),
            )
        return specs

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (*super().controller_state_binary_sensor_specs, *self._feedback.binary_sensors)

    @property
    def supports_preset_zero_g(self) -> bool:
        return self.model.slots == 4

    @property
    def supports_preset_tv(self) -> bool:
        return self.model.slots == 4 and self.model.key != "palliser"

    @property
    def memory_slot_count(self) -> int:
        return self.model.slots

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return self.model.slots > 0

    @property
    def memory_slots_recalled_by_presets(self) -> frozenset[int]:
        if self.model.key == "palliser":
            return frozenset((3,))
        return frozenset((3, 4)) if self.model.slots == 4 else frozenset()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        axes = tuple(
            f"{axis}_{direction}"
            for axis in app.AXES[: self._motor_count]
            for direction in ("out", "in")
        )
        return (*axes, "home") if self.model.home else axes

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                axis,
                partial(_move, f"{axis}_out"),
                partial(_move, f"{axis}_in"),
                lambda controller: controller.stop_all(),
                stop_scope="side",
                hold=ControllerMotorHoldSpec(f"{axis}_out", f"{axis}_in", stop_scope="side"),
            )
            for axis in app.AXES[: self._motor_count]
        )

    def _frame(
        self, group: Group, opcode: int, payload: bytes = b"", *, address: int | None = None
    ) -> bytes:
        return codec.frame(
            address or self.address_byte, group, opcode, 2 if group == Group.MOTION else 3, payload
        )

    def _movement(self, opcode: int, address: int) -> bytes:
        if self.model.wire != app.Wire.LEGACY:
            return self._frame(Group.MOTION, opcode, address=address)
        keys = app.PALLISER_KEYS if self.model.key == "palliser" else app.DOT_KEYS
        if opcode == 9:
            return codec.legacy(0x08000000)
        if opcode == 0xF0:
            return codec.legacy(0)
        return codec.legacy(keys[opcode - 1])

    async def _release(
        self, link: Link, address: int, *, track: bool, lane_reserved: bool = False
    ) -> None:
        if self._link is not link or not link.client.is_connected:
            raise BedNotConnectedError("bed_stop_unconfirmed")
        await self._send(
            link,
            self._movement(0xF0, address),
            cancel=asyncio.Event(),
            track=track,
            lane_reserved=lane_reserved,
        )
        link.unreleased_seats.discard(address)
        if self.model.wire == app.Wire.SEATING:
            positions = self._coordinator.position_sides
            positions.pop(address - 1, None)
            self._coordinator.position_started_at = max(positions.values(), default=None)
        if (context := current_command_context()) is not None:
            context.cleanup_stop_sent = True

    async def _held(self, frame: bytes, duration_ms: int, *, home: bool = False) -> None:
        link, address = self._live(), self.address_byte
        if home:
            try:
                await cancellable(self._home_accessories(), self._coordinator.cancel_command)
            except BaseException:
                await settled(self._release(link, address, track=False))
                raise

        # Retain the physical lane until the hold's original-link STOP settles.
        async with self._ble_lock:
            try:
                await self._stream_hold(link, address, frame, duration_ms)
            finally:
                await settled(self._release(link, address, track=False, lane_reserved=True))

    async def _stream_hold(self, link: Link, address: int, frame: bytes, duration_ms: int) -> None:
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        writer = link.writer
        assert writer is not None
        hold_ms = self.leased_hold_ms(duration_ms)
        end = loop.time() + hold_ms / 1000
        started = False
        window = asyncio.timeout(None)
        write = partial(link.client.write_gatt_char, writer, response=False)

        def check_repeat() -> None:
            if started and loop.time() >= end:
                raise GattWriteDeadlineExpired

        def begin() -> None:
            nonlocal end, started
            if not started:
                started = True
                end = loop.time() + hold_ms / 1000
                window.reschedule(end)
                if self.model.wire == app.Wire.SEATING:
                    link.unreleased_seats.add(address)

        async def write_in_window(data: bytes) -> None:
            # Bound the backend write itself while the writer settles it before STOP.
            async with gatt_write_deadline(end):
                await write(data)

        try:
            async with window:
                await self._write_gatt_with_retry(
                    writer.uuid,
                    frame,
                    repeat_count=max(1, (hold_ms + app.TICK_MS - 1) // app.TICK_MS),
                    repeat_delay_ms=app.TICK_MS,
                    response=False,
                    characteristic=writer,
                    expected_client=link.client,
                    wall_clock_pacing=True,
                    settle_write=True,
                    before_write=check_repeat,
                    on_submit=begin,
                    write_operation=write_in_window,
                    lane_reserved=True,
                )
        except GattWriteDeadlineExpired:
            note_frame_skipped()
        except TimeoutError as error:
            if not window.expired() or not isinstance(error.__cause__, asyncio.CancelledError):
                raise
            note_frame_skipped()
        if (remaining := end - loop.time()) > 0:
            await cancellable(asyncio.sleep(remaining), cancel)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        home = control == "home"
        if home:
            opcode = 9
        else:
            axis, direction = control.rsplit("_", 1)
            opcode = app.AXES.index(axis) * 2 + (1 if direction == "out" else 2)
        await self._held(self._movement(opcode, self.address_byte), duration_ms, home=home)

    async def preset_flat(self) -> None:
        await self.hold_control("home", 1000)

    async def stop_all(self) -> None:
        if not self.supports_motor_control:
            return
        outstanding: dict[int, None] = {}
        if self.model.wire == app.Wire.SEATING and (link := self._link) is not None:
            outstanding = dict.fromkeys(side + 1 for side in self._coordinator.position_sides)
            outstanding.update(dict.fromkeys(sorted(link.unreleased_seats)))
        context = current_command_context()
        if (
            not outstanding
            and context is not None
            and any(owner.cleanup_stop_sent for owner in context.preempted_contexts)
        ):
            return
        link = self._live()
        await attempt_all(
            partial(self._release, link, address, track=True)
            for address in outstanding or (self.address_byte,)
        )

    async def move_head_up(self) -> None:
        await self.hold_control("headrest_out", 1000)

    async def move_head_down(self) -> None:
        await self.hold_control("headrest_in", 1000)

    async def move_back_up(self) -> None:
        await self.hold_control("recline_out", 1000)

    async def move_back_down(self) -> None:
        await self.hold_control("recline_in", 1000)

    async def move_legs_up(self) -> None:
        raise self.not_supported("leg movement")

    async def move_legs_down(self) -> None:
        raise self.not_supported("leg movement")

    async def move_feet_up(self) -> None:
        raise self.not_supported("foot movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("foot movement")

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all

    async def preset_zero_g(self) -> None:
        await self.preset_memory(3)

    async def preset_tv(self) -> None:
        await self.preset_memory(4)

    async def preset_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_recallable(memory_num):
            raise self.not_supported("memory position")
        self.validate_memory_recall(memory_num)
        if self.model.wire == app.Wire.LEGACY:
            if self.model.key == "palliser":
                memory_num -= 1
            await self._held(codec.legacy(app.LEGACY_MEMORY[memory_num - 1]), 1000)
        else:
            address = self.address_byte

            def remember_recall() -> None:
                # A transport error after submission does not prove the seat stayed still.
                now = asyncio.get_running_loop().time()
                self._coordinator.position_sides[address - 1] = now
                self._coordinator.position_started_at = now

            await self._send(
                self._live(),
                self._frame(Group.MOTION, 0x11, bytes((memory_num - 1,))),
                on_submit=remember_recall,
            )

    async def program_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise self.not_supported("saving this memory position")
        raise failed("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.is_memory_slot_programmable(memory_num):
            raise self.not_supported("saving this memory position")
        link = self._live()
        if self.model.key == "palliser":
            await self._save_palliser(link, memory_num)
        elif self.model.wire == app.Wire.LEGACY:
            await self._send(link, codec.legacy(app.LEGACY_MEMORY[memory_num - 1], 1))
        else:
            await self._send(link, self._frame(Group.MOTION, 0x12, bytes((memory_num - 1,))))

    async def _save_palliser(self, link: Link, slot: int) -> None:
        # A disconnect cannot prove the programming key was cleared. Store the
        # guard before it can go out and retain it until both writes succeed.
        await self._record_programming(unresolved=True)
        sent = 0

        def written() -> None:
            nonlocal sent
            sent += 1

        await self._send(link, codec.legacy(app.PALLISER_SAVE), on_write=written)
        if not sent:
            return
        await asyncio.sleep(app.TICK_MS / 1000)
        await self._send(link, codec.legacy(app.LEGACY_MEMORY[slot - 2]), on_write=written)
        if sent == 2:
            await self._record_programming(unresolved=False)


async def build_controller(ctx: BuildContext) -> BedController:
    key = ctx.variant or str(ctx.data.get(CONF_PROTOCOL_VARIANT))
    if (model := app.MODELS.get(key)) is None:
        raise ValueError("Select a Flexsteel Pulse receiver model")
    snapshot = ctx.stored_capabilities(ctx.bed_type) or {}
    motors = snapshot.get("motors")
    sonic_count = snapshot.get("sonic_count")
    return FlexsteelController(
        ctx.coordinator,
        model,
        ctx.live_device_name or str(ctx.data.get(CONF_BLE_DEVICE_NAME, "")),
        str(ctx.data.get(CONF_PRODUCT_TYPE, "single")),
        motors if type(motors) is int and 1 <= motors <= 3 else None,
        sonic_count if type(sonic_count) is int and 0 <= sonic_count <= 238 else 0,
    )
