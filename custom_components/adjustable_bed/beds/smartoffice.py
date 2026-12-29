"""Direct SmartOffice motion and exact-target receiver setup."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from ..bluetooth_transport import advertised_local_name
from ..codec import okin_5a, okin_cb37, okin_dotbase, smartoffice_desk, smartoffice_tv
from ..command_scheduler import note_frame_skipped
from ..const import CONF_BLE_DEVICE_NAME
from ..errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ..execution import STREAM_HOLD, ExecutionCapabilities
from ..profiles import smartoffice as app
from ..profiles.smartoffice import SharedSetup
from ..state_keys import DESK_HEIGHT, StateKey
from .base import require_controller
from .cancellation import attempt_all, cancellable
from .catalog_buttons import catalog_button, save_button
from .entity_specs import (
    DESK_HEIGHT_SENSOR,
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from .okin_uart import Link, PeriodicOkinUartController, _wait
from .uart_roles import device_info_characteristic

if TYPE_CHECKING:
    from bleak import BleakClient
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

type Notice = smartoffice_desk.DeskNotice | smartoffice_tv.TvNotice

_LOGGER = logging.getLogger(__name__)
_RECEIVER_ERROR = "smartoffice_receiver"
_DESK_UNIT: Final = StateKey[str | None]("smartoffice_desk_unit")
_DESK_STATUS: Final = StateKey[str | None]("smartoffice_desk_status")
_TV_STATUS: Final = StateKey[str | None]("smartoffice_tv_status")
_TV_MODE: Final = StateKey[str | None]("smartoffice_tv_mode")
_TV_TILT: Final = StateKey[str | None]("smartoffice_tv_tilt")
_TV_ROTATION: Final = StateKey[str | None]("smartoffice_tv_rotation")


def resolve_receiver(
    hass: HomeAssistant, address: str, client: BleakClient, variant: str, target: str
) -> tuple[Link, SharedSetup | None]:
    """Validate a SmartOffice selection without subscribing or writing."""
    if (
        variant not in app.CHOICES
        or not client.is_connected
        or client.address.upper() != address.upper()
    ):
        raise BedNotConnectedError(_RECEIVER_ERROR)
    info = bluetooth.async_last_service_info(hass, address, connectable=True)
    if (
        info is None
        or info.address.upper() != address.upper()
        or info.device.address.upper() != address.upper()
    ):
        raise BedNotConnectedError(_RECEIVER_ERROR)
    local_name = advertised_local_name(info)
    cached_name = getattr(info, "name", None) or getattr(info.device, "name", None)
    shared = None
    if variant == app.SHARED:
        # Use the same identity for exact-target admission and factory selection.
        name = local_name or cached_name or ""
        if target.upper() != address.upper() and target != name:
            raise BedNotConnectedError(_RECEIVER_ERROR)
        shared = app.shared_setup(name, info.manufacturer_data)
        if shared is None:
            raise BedNotConnectedError(_RECEIVER_ERROR)
    else:
        name = app.receiver_name(local_name, cached_name)
        if app.office_model(name) != variant:
            raise BedNotConnectedError(_RECEIVER_ERROR)
    service_id, write_id, notify_id = app.gatt(variant)
    service = client.services.get_service(service_id)
    if service is None:
        raise BedNotConnectedError(_RECEIVER_ERROR)
    write, notify = service.get_characteristic(write_id), service.get_characteristic(notify_id)
    if (
        write is None
        or "write-without-response" not in write.properties
        or notify is None
        or not {"notify", "indicate"}.intersection(notify.properties)
    ):
        raise BedNotConnectedError(_RECEIVER_ERROR)
    return Link(client, write, notify), shared


class SmartOfficeController(PeriodicOkinUartController):
    """Keep timed refreshes, commands and their releases on the selected link."""

    refresh_ms = app.TICK_MS
    write_timeout = 15.0
    require_movement_write = True
    require_release_delivery = True
    require_subscription_for_writes = True
    skip_busy_ticks = True
    release_unwritten_hold = True
    respect_lease_deadline = True

    def __init__(self, coordinator: AdjustableBedCoordinator, variant: str, target: str) -> None:
        super().__init__(coordinator)
        self._variant = variant
        self._target = target
        self._office = app.OFFICE_MODELS.get(variant)
        self._shared = app.shared_setup(target, {}) if variant == app.SHARED else None
        self.stop_frame = app.DESK_STOP if self._office and self._office.desk else app.TV_STOP
        self._send_lock = asyncio.Lock()
        self._sender_started = False
        self._reply: Callable[[Notice], None] | None = None
        self._calibration_exit: str | None = None
        self._calibrating = False
        self._seen_pages: set[int] = set()
        self._query_pages: set[int] = set()
        self._cb37_task: asyncio.Task[None] | None = None
        self._retry_task: asyncio.Task[None] | None = None
        self._startup_done = False

    @property
    def control_characteristic_uuid(self) -> str:
        return app.gatt(self._variant)[1]

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None:
            raise BedNotConnectedError(_RECEIVER_ERROR)
        self._link, self._shared = resolve_receiver(
            self._coordinator.hass,
            self._coordinator.address,
            client,
            self._variant,
            self._target,
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        link = self._live()
        route = self._shared
        if route in (SharedSetup.CB25, SharedSetup.F23, SharedSetup.ELEVATE):
            await self._read_info(link, "software_revision")
        await super().async_on_connect(session)
        startup = asyncio.Event()
        if self._variant == "desk_bt":
            await self._send_frames(link, app.DESK_START, startup, track=False)
        elif route is SharedSetup.CB37:
            await self._send_frames(
                link,
                (okin_cb37.QUERY_CONFIG, app.clock_frame(route, dt_util.now())),
                startup,
                track=False,
            )
            self._retry_task = asyncio.create_task(self._retry_config(link))
            await self._send_frames(link, (okin_cb37.QUERY_SOFTWARE,), startup, track=False)
            self._startup_done = True
            self._schedule_pages(link)
        elif route in (SharedSetup.CB25, SharedSetup.F23):
            manufacturer = await self._read_info(link, "manufacturer_name")
            if manufacturer.lower() == "star":
                await self._send_frames(link, (okin_5a.WAKE,), startup, track=False)
            if route is SharedSetup.F23:
                await self._send_frames(
                    link, (app.clock_frame(route, dt_util.now()),), startup, track=False
                )
        elif route is SharedSetup.ELEVATE:
            await self._send_frames(link, (okin_5a.WAKE,), startup, track=False)
        elif route is SharedSetup.DOTBASE:
            await asyncio.sleep(0.2)
            await self._send_frames(link, (okin_dotbase.QUERY_VERSION,), startup, track=False)

    async def _read_info(self, link: Link, field: str) -> str:
        characteristic = device_info_characteristic(link.client.services, field)
        if characteristic is None:
            return ""
        try:
            async with asyncio.timeout(5), self._ble_lock:
                self._live(link)
                data = await link.client.read_gatt_char(characteristic)
        except BleakError, ConnectionError, TimeoutError:
            return ""
        self._live(link)
        return bytes(data).decode("latin-1")

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        if self._office is None:
            return self._receive_configuration
        loop = asyncio.get_running_loop()
        if self._office.desk:
            desk = smartoffice_desk.DeskParser()
            return lambda data: self._receive_desk(desk.feed(data, loop.time()))
        tv = smartoffice_tv.TvParser()
        return lambda data: self._receive_tv(
            tv.feed(data, loop.time(), accept_repeated_fault=self._calibrating)
        )

    def _receive_desk(self, notice: smartoffice_desk.DeskNotice | None) -> None:
        if notice is None:
            return
        if self._reply is not None:
            self._reply(notice)
        if notice.status is not None:
            self.forward_controller_state_update(_DESK_STATUS, notice.status)
        if notice.height is not None:
            height = round(notice.height * 2.54, 2) if notice.unit == "inch" else notice.height
            self.forward_controller_state_updates(DESK_HEIGHT(height), _DESK_UNIT(notice.unit))

    def _receive_tv(self, notice: smartoffice_tv.TvNotice | None) -> None:
        if notice is None:
            return
        if (
            self._calibrating
            and self._calibration_exit is None
            and (
                notice.status in smartoffice_tv.FAULT_STATUSES
                or notice.status == "normal"
                and self._coordinator.controller_state.get(_TV_STATUS) == "resetting"
            )
        ):
            self._calibration_exit = notice.status
        if self._reply is not None:
            # Mode acknowledgement compares with the last published mode.
            self._reply(notice)
        updates = [_TV_STATUS(notice.status), _TV_TILT(notice.tilt)]
        if self._office is not None and self._office.rotates:
            updates.append(_TV_ROTATION(notice.rotation))
        if notice.mode is not None:
            updates.append(_TV_MODE(notice.mode))
        self.forward_controller_state_updates(*updates)

    def _receive_configuration(self, data: bytes) -> None:
        if (
            self._shared is not SharedSetup.CB37
            or (report := okin_cb37.configuration_notice(data)) is None
        ):
            return
        page, mask = report
        self._seen_pages.add(page)
        self._query_pages.discard(page)
        if page in (0, 1):
            self._query_pages.update(
                bit + 1
                for bit in range(1, 8)
                if mask & (1 << bit) and bit + 1 not in self._seen_pages
            )
        if self._link is not None:
            self._schedule_pages(self._link)

    def _schedule_pages(self, link: Link) -> None:
        if self._startup_done and self._query_pages and self._cb37_task is None:
            self._cb37_task = asyncio.create_task(self._request_pages(link))

    async def _request_pages(self, link: Link) -> None:
        try:
            # Each received primary report can request an unseen page again.
            while self._query_pages and self._is_current(link):
                page = min(self._query_pages)
                self._query_pages.remove(page)
                await self._send_frames(
                    link,
                    (okin_cb37.configuration(page),),
                    asyncio.Event(),
                    track=False,
                    before_send=lambda page=page: page not in self._seen_pages,
                )
        except BedNotConnectedError, BleakError, ConnectionError, TimeoutError:
            _LOGGER.debug("SmartOffice configuration page request failed", exc_info=True)
        finally:
            if self._link is link:
                self._cb37_task = None

    async def _retry_config(self, link: Link) -> None:
        await asyncio.sleep(app.CB37_CONFIG_RETRY_SECONDS)
        if self._is_current(link):
            self._seen_pages.clear()
            self._query_pages.clear()
            try:
                await self._send_frames(
                    link, (okin_cb37.QUERY_CONFIG,), asyncio.Event(), track=False
                )
            except BedNotConnectedError, BleakError, ConnectionError, TimeoutError:
                _LOGGER.debug("SmartOffice configuration retry failed", exc_info=True)

    def on_disconnect(self) -> None:
        for task in (self._cb37_task, self._retry_task):
            if task is not None:
                task.cancel()
        self._cb37_task = self._retry_task = None
        self._seen_pages.clear()
        self._query_pages.clear()
        self._startup_done = False
        self._sender_started = False
        self._reply = None
        self._calibrating = False
        self._calibration_exit = None
        super().on_disconnect()

    def _tick_delay(self, now: float) -> float:
        if not self._sender_started:
            self._phase = now
            self._sender_started = True
        return super()._tick_delay(now)

    async def _send_frames(
        self,
        link: Link,
        frames: tuple[bytes, ...],
        cancel: asyncio.Event,
        *,
        track: bool = True,
        before_send: Callable[[], bool] | None = None,
        on_submit: Callable[[], None] | None = None,
    ) -> bool:
        async with self._send_lock:
            for frame in frames:
                while True:
                    if await _wait(cancel, self._tick_delay(asyncio.get_running_loop().time())) or (
                        before_send is not None and not before_send()
                    ):
                        if track:
                            note_frame_skipped()
                        return False
                    if await self._write(
                        link,
                        frame,
                        cancel,
                        track=track,
                        skip_if_busy=True,
                        on_submit=on_submit,
                    ):
                        break
        return True

    async def _run(self, frames: tuple[bytes, ...]) -> None:
        await self._send_frames(self._live(), frames, self._coordinator.cancel_command)

    async def _run_and_observe(
        self,
        frames: tuple[bytes, ...],
        seconds: float,
        matches: Callable[[Notice], bool] | None = None,
    ) -> None:
        reply = asyncio.Event()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        deadline: float | None = None

        def received(notice: Notice) -> None:
            if (
                deadline is not None
                and loop.time() <= deadline
                and (matches is None or matches(notice))
            ):
                reply.set()

        def submitted() -> None:
            nonlocal deadline
            if deadline is None:
                deadline = loop.time() + seconds
                self._reply = received

        try:
            if not await self._send_frames(self._live(), frames, cancel, on_submit=submitted):
                return
            if not reply.is_set():
                async with asyncio.timeout_at(deadline):
                    await cancellable(reply.wait(), cancel)
        except TimeoutError as err:
            raise BedCommandTimedOutError() from err
        finally:
            if self._reply is received:
                self._reply = None

    @property
    def supports_clock_sync(self) -> bool:
        return self._shared in (SharedSetup.CB37, SharedSetup.F23)

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync or self._shared is None:
            raise self.not_supported("sync_clock")
        await self._run((app.clock_frame(self._shared, dt_util.now()),))

    @property
    def supports_motor_control(self) -> bool:
        return self._office is not None

    @property
    def supports_stop_all(self) -> bool:
        return self._office is not None

    @property
    def supports_preset_flat(self) -> bool:
        # Home on the TV app is a confirmed reset, not a regular flat preset.
        return False

    @property
    def supports_memory_presets(self) -> bool:
        return self._office is not None

    @property
    def supports_memory_programming(self) -> bool:
        return self._office is not None

    @property
    def memory_slot_count(self) -> int:
        return 0 if self._office is None else (3 if self._office.desk else 1)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return self._office is not None and not self._office.desk

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return (
            frozenset(app.TV_SAVE) if self.memory_programming_requires_confirmation else frozenset()
        )

    async def preset_memory(self, memory_num: int) -> None:
        if not self.is_memory_slot_recallable(memory_num):
            raise self.not_supported(f"memory {memory_num}")
        if self._office and self._office.desk:
            await self._run(app.DESK_RECALL[memory_num])
            return

        link, cancel = self._live(), self._coordinator.cancel_command
        if self._pending_stop is link and not cancel.is_set():
            await self._stop_link(link, track=False)

        started = False

        def submitted() -> None:
            nonlocal started
            started = True
            self._pending_stop = link
            # An explicit ordinary STOP here selects the preset's two-frame release.
            self._pending_stop_frame = app.TV_STOP
            self._cleanup_stop = None

        async def release() -> None:
            if started:
                await self._release(link)

        async with self.releasing(release):
            await self._send_frames(link, app.TV_RECALL[memory_num], cancel, on_submit=submitted)

    async def program_memory(self, memory_num: int) -> None:
        if self.memory_programming_requires_confirmation:
            raise invalid("button_confirmation_required")
        await self.program_memory_confirmed(memory_num)

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.is_memory_slot_recallable(memory_num):
            raise self.not_supported(f"memory {memory_num}")
        if self._office and self._office.desk:
            await self._run_and_observe(app.DESK_SAVE[memory_num], 1.5)
        else:
            await self._run(app.TV_SAVE[memory_num])

    async def _set_unit(self, unit: str) -> None:
        await self._run_and_observe(
            app.DESK_UNITS[unit],
            6,
            lambda notice: isinstance(notice, smartoffice_desk.DeskNotice) and notice.unit == unit,
        )

    async def _toggle_mode(self) -> None:
        await self._run_and_observe(
            app.TV_MODE,
            6,
            lambda notice: (
                isinstance(notice, smartoffice_tv.TvNotice)
                and notice.mode is not None
                and notice.mode != self._coordinator.controller_state.get(_TV_MODE)
            ),
        )

    async def _stop_link(
        self,
        link: Link,
        *,
        track: bool,
        on_submit: Callable[[], None] | None = None,
        stop_at: float | None = None,
    ) -> None:
        if self._office is None:
            return
        stop_frame = self._pending_stop_frame if self._pending_stop is link else None
        frame = stop_frame or self.stop_frame
        count = (
            app.TV_RECALL_RELEASES
            if stop_frame == app.TV_STOP
            else 3
            if frame == app.TV_STOP
            else 1
        )

        async def stop() -> None:
            await self._send_frames(link, (frame,), asyncio.Event(), track=track)
            if on_submit is not None:
                on_submit()

        await attempt_all(stop for _ in range(count))
        if self._pending_stop is link:
            self._pending_stop = self._pending_stop_frame = None

    async def _calibrate(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        if self._pending_stop is link and not cancel.is_set():
            await self._stop_link(link, track=False)

        loop = asyncio.get_running_loop()
        deadline = loop.time() + 60
        self._calibration_exit = None
        started = False

        def active() -> bool:
            return self._calibration_exit is None and loop.time() < deadline

        def submitted() -> None:
            nonlocal started
            started = self._calibrating = True
            self._pending_stop, self._pending_stop_frame = link, app.TV_END_CALIBRATION
            self._cleanup_stop = None

        async def release() -> None:
            if not started:
                return
            if self._calibration_exit in (None, "normal"):
                await self._release(link)
            elif self._pending_stop is link:
                # A reported fault or the app's timeout ends the repeat.
                self._pending_stop = self._pending_stop_frame = None

        try:
            async with self.releasing(release):
                while active() and not cancel.is_set():
                    await self._send_frames(
                        link,
                        (app.TV_CALIBRATE,),
                        cancel,
                        before_send=active,
                        on_submit=submitted,
                    )
                if self._calibration_exit in smartoffice_tv.FAULT_STATUSES:
                    raise invalid("smartoffice_calibration_failed")
                if self._calibration_exit is None and not cancel.is_set():
                    self._calibration_exit = "timeout"
                    raise BedCommandTimedOutError()
        finally:
            self._calibrating = False

    @property
    def execution(self) -> ExecutionCapabilities:
        return STREAM_HOLD if self._office is not None else super().execution

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if self._office is None:
            return ()
        axes = (
            ("height",)
            if self._office.desk
            else (("tilt", "rotation") if self._office.rotates else ("tilt",))
        )
        return tuple(
            MotorControlSpec(
                axis,
                f"smartoffice_{axis}",
                lambda ctrl, name=axis: ctrl.hold_control(f"{name}_up", app.TAP_MS),
                lambda ctrl, name=axis: ctrl.hold_control(f"{name}_down", app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(
                    f"{axis}_up",
                    f"{axis}_down",
                    app.TICK_MS,
                    app.TICK_MS,
                    stop_scope="side",
                    press_hold_ms=app.TAP_MS,
                    press_is_native=True,
                ),
                motion_state={"tilt": _TV_TILT, "rotation": _TV_ROTATION}.get(axis),
                icon={
                    "height": "mdi:desk",
                    "tilt": "mdi:television",
                    "rotation": "mdi:axis-z-rotate-clockwise",
                }[axis],
            )
            for axis in axes
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            control
            for spec in self.motor_control_specs
            if spec.hold is not None
            for control in (spec.hold.up_control, spec.hold.down_control)
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options or not 0 <= duration_ms <= 60000:
            raise self.not_supported(control)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        axis, direction = control.rsplit("_", 1)
        table = app.DESK_MOVE if self._office and self._office.desk else app.TV_MOVE
        await self._held(table[axis][direction == "down"], duration_ms)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        if self._office is None:
            return ()
        if self._office.desk:
            reset = catalog_button(
                "smartoffice_desk_reset",
                "Reset desk",
                lambda ctrl: require_controller(ctrl, SmartOfficeController)._run(app.DESK_RESET),
                requires_confirmation=True,
                enforce_confirmation=True,
                combine_sides=False,
            )
            assert reset is not None
            return (reset,)
        home = catalog_button(
            "smartoffice_home",
            "Reset mount position",
            lambda ctrl: require_controller(ctrl, SmartOfficeController)._run(app.TV_HOME),
            requires_confirmation=True,
            enforce_confirmation=True,
            combine_sides=False,
        )
        calibrate = catalog_button(
            "smartoffice_calibrate",
            "Calibrate mount position",
            lambda ctrl: require_controller(ctrl, SmartOfficeController)._calibrate(),
            requires_confirmation=True,
            enforce_confirmation=True,
            combine_sides=False,
        )
        toggle = catalog_button(
            "smartoffice_toggle_mode",
            "Toggle movement mode",
            lambda ctrl: require_controller(ctrl, SmartOfficeController)._toggle_mode(),
            config=True,
            combine_sides=False,
        )
        assert home is not None and calibrate is not None and toggle is not None
        return (
            home,
            calibrate,
            toggle,
            save_button(
                "program_memory_1",
                "Save to memory 1",
                lambda ctrl: ctrl.program_memory(1),
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(1),
                enforce_confirmation=True,
                combine_sides=False,
                icon="mdi:content-save",
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self._office is None or not self._office.desk:
            return ()
        return (
            ControllerSelectSpec(
                _DESK_UNIT,
                _DESK_UNIT,
                _DESK_UNIT,
                tuple(app.DESK_UNITS),
                lambda ctrl, unit: require_controller(ctrl, SmartOfficeController)._set_unit(unit),
                entity_category=EntityCategory.CONFIG,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if self._office is None:
            return ()
        if self._office.desk:
            return (
                DESK_HEIGHT_SENSOR,
                ControllerStateSensorSpec(
                    _DESK_STATUS,
                    _DESK_STATUS,
                    _DESK_STATUS,
                    "mdi:information",
                ),
            )
        return (
            ControllerStateSensorSpec(_TV_STATUS, _TV_STATUS, _TV_STATUS, "mdi:information"),
            ControllerStateSensorSpec(_TV_MODE, _TV_MODE, _TV_MODE, "mdi:swap-horizontal"),
        )

    async def _unsupported_motion(self) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_head_stop = _unsupported_motion
    move_back_up = move_back_down = move_back_stop = _unsupported_motion
    move_legs_up = move_legs_down = move_legs_stop = _unsupported_motion
    move_feet_up = move_feet_down = move_feet_stop = _unsupported_motion
    preset_flat = _unsupported_motion


async def build_controller(ctx: BuildContext) -> SmartOfficeController:
    """Build exactly the setup route saved in the entry."""
    return SmartOfficeController(
        ctx.coordinator,
        ctx.variant or "",
        ctx.data.get(CONF_BLE_DEVICE_NAME, ""),
    )
