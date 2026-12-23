"""Calma's CB25, CB37 and ELEVATE receivers from its connection scan."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ..alarm import AlarmCapability, AlarmRequest
from ..codec import okin_5a, okin_cb37, okin_nframe
from ..codec.okin_nframe import CalmaAlarmReport as Report
from ..const import DEVICE_INFO_READ_TIMEOUT
from ..errors import BedNotConnectedError, invalid
from ..execution import ExecutionCapabilities
from ..profiles import calma
from ..profiles.calma import Receiver
from .calma import ALARM_ENABLED, ALARM_TIME, CalmaUartController
from .cancellation import cancellable
from .entity_specs import ControllerStateSensorSpec
from .okin_uart import Link, _wait
from .uart_roles import device_info_characteristic

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .base import BedController
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_WAKE_ACTIONS: Final = {"none": 0, **calma.WAKE_ACTIONS, "lounge": 2, "light": 7, "massage": 8}
_ALARM: Final = AlarmCapability(
    weekdays=True, wake_actions=tuple(_WAKE_ACTIONS),
    confirm_actions=frozenset(_WAKE_ACTIONS) - {"none", "flat", "light", "massage"},
)
_LATCHED: Final = ExecutionCapabilities(hold="latched")
_CB37_RETRY_S: Final = 12.0


class CalmaAlternateController(CalmaUartController):
    """Position arrows for all alternate routes and ordinary alarms on three."""

    require_subscription_for_writes = True
    skip_busy_ticks = True
    respect_lease_deadline = True

    def __init__(self, coordinator: AdjustableBedCoordinator, receiver: Receiver) -> None:
        super().__init__(coordinator)
        self.receiver = receiver
        self.capability_route = receiver.value
        self._star = receiver is Receiver.ELEVATE
        self._revision = ""
        self._reports: dict[str, object] = {}
        self._alarms: dict[int, Report] = {}
        self._alarm_reply: asyncio.Future[Report | None] | None = None
        self._config_mask = 0
        self._config_received: set[int] = set()
        self._config_requested: set[int] = set()
        self._config_pending: set[int] = set()
        self._config_task: asyncio.Task[None] | None = None
        self._config_retry: asyncio.TimerHandle | None = None
        self._use_dialect()

    @property
    def execution(self) -> ExecutionCapabilities:
        return _LATCHED if self.receiver is Receiver.CB37 else calma.EXECUTION

    def _use_dialect(self) -> None:
        self.stop_frame = self._motion("stop")
        self.position_frames = frozenset({self._motion("flat")})
        self.motor_frames = frozenset(self._motion(control) for control in calma.MOVEMENT)
        # The app's library has an interrupt command, but nothing in the app sends it. On
        # CB37 STOP is a command of its own, and a motor key runs on until it arrives.
        if self.receiver not in (Receiver.CB37, Receiver.ELEVATE):
            self.tap_frame = self._motion("motor_1_out")

    def _motion(self, control: str) -> bytes:
        return calma.alternate_motion(self.receiver, control, star=self._star)

    @property
    def _clock_star(self) -> bool:
        if self.receiver is Receiver.CB254202:
            try:
                if 150 <= int(self._revision) <= 199:
                    return True
            except ValueError:
                pass
        return self._star or not self.receiver.alarms

    async def _read_device_info(self, link: Link, char: BleakGATTCharacteristic) -> str:
        if "read" not in char.properties:
            raise BedNotConnectedError(self.gatt_error_key)
        async with asyncio.timeout(DEVICE_INFO_READ_TIMEOUT):
            value = await link.client.read_gatt_char(char)
        self._live(link)
        return bytes(value).decode("latin-1")

    async def async_on_connect(self, session: ControllerSession) -> None:
        link = self._live()
        if self.receiver.needs_revision:
            services = link.client.services
            revision = device_info_characteristic(services, "software_revision")
            if revision is None:
                raise BedNotConnectedError(self.gatt_error_key)
            self._revision = await self._read_device_info(link, revision)
        await session.async_start_notify()
        self._phase = asyncio.get_running_loop().time()
        cancel = asyncio.Event()
        if self.receiver is Receiver.CB37:
            loop = asyncio.get_running_loop()
            await self._send(link, okin_cb37.QUERY_CONFIG, cancel, track=False)
            self._config_retry = loop.call_at(self._phase + _CB37_RETRY_S, self._retry_configuration, link)
            await self._send_clock(link, cancel, track=False)
            await self._send(link, okin_cb37.QUERY_SOFTWARE, cancel, track=False)
        else:
            if self.receiver is not Receiver.ELEVATE:
                manufacturer = device_info_characteristic(link.client.services, "manufacturer_name")
                self._star = (
                    manufacturer is not None
                    and (await self._read_device_info(link, manufacturer)).lower() == "star"
                )
                self._use_dialect()
            if self._star:
                await self._send(link, okin_5a.WAKE, cancel, track=False)
            if self.receiver is not Receiver.ELEVATE and not self.receiver.alarms:
                await self._send_clock(link, cancel, track=False)

        if self.receiver.alarms:
            await self._refresh_alarm(link, cancel, track=False)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in calma.MOVEMENT:
            raise self.not_supported(control)
        await self._held(
            self._motion(control), self.leased_hold_ms(duration_ms),
            latched=self.receiver is Receiver.CB37,
        )

    async def preset_flat(self) -> None:
        if self.receiver in (Receiver.CB37, Receiver.ELEVATE):
            await self._send(self._live(), self._motion("flat"), self._coordinator.cancel_command)
        else:
            await self._held(self._motion("flat"), 5000, max_writes=3)

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("saving memory presets")

    @property
    def supports_clock_sync(self) -> bool:
        return self.receiver is not Receiver.ELEVATE

    async def _send_clock(self, link: Link, cancel: asyncio.Event, *, track: bool) -> None:
        await self._send(
            link, calma.alternate_clock(dt_util.now(), self.receiver, star=self._clock_star),
            cancel, track=track,
        )

    async def sync_clock(self) -> None:
        cancel = self._coordinator.cancel_command
        link = self._live()
        if self.receiver.alarms:
            await self._refresh_alarm(link, cancel, track=True)
        elif self.supports_clock_sync:
            await self._send_clock(link, cancel, track=True)
        else:
            raise self.not_supported("sync clock")

    def _alarm_query_frame(self) -> bytes:
        if self.receiver is Receiver.CB37:
            return okin_cb37.QUERY_ALARM
        return okin_5a.request(0xC0) if self._star else okin_nframe.request(0xC0)

    async def _query_alarm(self, link: Link, cancel: asyncio.Event, queued_at: float) -> bool:
        if await _wait(cancel, queued_at + calma.ALARM_QUERY_DELAY - asyncio.get_running_loop().time()):
            return False
        await self._send(link, self._alarm_query_frame(), cancel, track=False)
        return not cancel.is_set()

    async def _refresh_alarm(self, link: Link, cancel: asyncio.Event, *, track: bool) -> None:
        queued_at = asyncio.get_running_loop().time()
        await self._send_clock(link, cancel, track=track)
        await self._query_alarm(link, cancel, queued_at)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return _ALARM if self.receiver.alarms else None

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.receiver.alarms:
            return ()
        return (ControllerStateSensorSpec(
            "calma_alarm_time", "calma_alarm_time", ALARM_TIME, "mdi:alarm",
            attribute_keys=(ALARM_ENABLED,), entity_registry_enabled_default=True,
            entity_category=None,
        ),)

    def _alarm_frame(self, alarm: AlarmRequest) -> bytes:
        if alarm.enabled:
            repeat = calma.alarm_repeat(alarm.weekdays)
            wake, hour, minute = _WAKE_ACTIONS[alarm.wake_action], alarm.hour, alarm.minute
        elif self.receiver is Receiver.CB37:
            repeat, wake, hour, minute = 0, 9, 0, 0
        elif cached := self._alarms.get(0):
            repeat, wake, hour, minute = cached.repeat, cached.wake, cached.hour, cached.minute
        else:
            repeat = wake = hour = minute = 0
        if self.receiver is Receiver.CB37:
            return okin_cb37.alarm((0, repeat, wake), alarm.enabled, hour, minute)
        return okin_nframe.alarm((repeat, wake, hour, minute, 0, int(alarm.enabled), 0xA5))

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if not self.receiver.alarms:
            raise self.not_supported("alarm")
        loop = asyncio.get_running_loop()
        link, cancel = self._live(), self._coordinator.cancel_command
        reply: asyncio.Future[Report | None] = loop.create_future()
        try:
            queued_at = loop.time()
            await self._send(link, self._alarm_frame(alarm), cancel)
            self._alarm_reply = reply
            if not await self._query_alarm(link, cancel, queued_at):
                return
            report = await cancellable(asyncio.wait_for(reply, calma.ALARM_VERIFY_TIMEOUT), cancel)
            self._live(link)
            if report is None or report.enabled != alarm.enabled or (
                alarm.enabled and (
                    (report.hour, report.minute, report.repeat)
                    != (alarm.hour, alarm.minute, calma.alarm_repeat(alarm.weekdays))
                    or self.receiver is not Receiver.CB37 and report.wake != _WAKE_ACTIONS[alarm.wake_action]
                )
            ):
                raise invalid("calma_alarm_not_confirmed")
        finally:
            if self._alarm_reply is reply:
                self._alarm_reply = None
            if not reply.done():
                reply.cancel()

    def _report_alarm(self, index: int, report: Report) -> None:
        self._alarms[index] = report
        if index != 0:
            return
        if self._alarm_reply is not None and not self._alarm_reply.done():
            self._alarm_reply.set_result(report)
        time = (
            f"{report.hour:02}:{report.minute:02}"
            if report.hour < 24 and report.minute < 60 else None
        )
        self.forward_controller_state_updates(ALARM_TIME(time), ALARM_ENABLED(report.enabled))

    def _new_notification_receiver(self) -> Callable[[bytes], None]:
        loop = asyncio.get_running_loop()
        previous = b""
        seen = 0.0

        def receive(data: bytes) -> None:
            nonlocal previous, seen
            if self.receiver is Receiver.CB37:
                self._receive_cb37(data)
            elif self.receiver is not Receiver.ELEVATE:
                now = loop.time()
                if data == previous and now - seen < calma.NOTIFICATION_DUPLICATE_WINDOW:
                    return
                previous, seen = data, now
                self._receive_cb25(data)

        return receive

    def _receive_cb25(self, data: bytes) -> None:
        prefix = data[:2]
        if prefix == b"\xa5\x0d" and len(data) >= 18:
            self._reports["motor_position_percent"] = [min(100, data[i]) for i in (4, 6, 8, 10, 5, 7)]
            self._reports["motion_stopped"] = data[17] == 0
        elif prefix == b"\xa5\x0c" and self.receiver.alarms and len(data) >= 17:
            for index, start in enumerate((4, 11)):
                self._report_alarm(index, Report(*data[start:start + 4], data[start + 5] > 0))
        elif (
            self.receiver is Receiver.CB254257 and data[:3] == b"\x5a\xbc\x10"
            and len(data) >= 7
        ):
            models = {1: ("USDMQAH", 4), 2: ("XBUQ", 3), 3: ("M26-965A", 3)}
            self._reports["model"], self._reports["motor_count"] = models.get(data[3], ("", 4))
        elif self.receiver is Receiver.CB2554_KNEADING and prefix == b"\xa5\x0f" and len(data) >= 8:
            self._reports["kneading"] = {
                "demo_supported": data[3] == 1, "on": data[4] == 1,
                "mode": min(2, data[5]), "time": int.from_bytes(data[6:8], "big"),
            }

    def _receive_cb37(self, data: bytes) -> None:
        match data[3:5]:
            case b"\x05\x82" if len(data) >= 19:
                self._revision = data[6:19].decode("latin-1").strip()
            case b"\x05\x81" if len(data) >= 20:
                page = data[7]
                if page <= 1:
                    self._config_mask = data[6]
                if page <= 8:
                    self._config_received.add(max(page, 1))
                self._config_pending.update(
                    number for number in range(2, 9)
                    if self._config_mask & (1 << (number - 1))
                    and number not in self._config_received
                    and number not in self._config_requested
                )
                if self._config_pending:
                    self._schedule_configuration(self._live())
            case b"\x03\x81" if len(data) >= 15:
                self._report_alarm(data[6], Report(data[7], 0, data[10], data[11], data[9] == 1))
            case b"\x02\x81" if len(data) >= 7:
                self._reports["massage_running"] = data[6] != 0
            case b"\x04\x81" if len(data) >= 12:
                match data[6]:
                    case 0:
                        self._reports["light"] = {"on": data[7] == 1}
                    case 2:
                        self._reports["light"] = {"on": True, "palette": data[7]}
                    case 3:
                        self._reports["light"] = {"on": True, "rgb": list(data[8:11]), "brightness": data[11]}

    def _retry_configuration(self, link: Link) -> None:
        if not self._is_current(link):
            return
        self._config_received.clear()
        self._config_requested.clear()
        self._config_pending.clear()
        self._config_mask = 0
        self._config_pending.add(1)
        self._schedule_configuration(link)

    def _schedule_configuration(self, link: Link) -> None:
        if self._config_task is None or self._config_task.done():
            self._config_task = self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, self._query_configuration(link), "Calma configuration pages",
                eager_start=False,
            )

    async def _query_configuration(self, link: Link) -> None:
        async def query(_controller: BedController) -> None:
            cancel = self._coordinator.cancel_command
            while self._config_pending and not cancel.is_set():
                page = min(self._config_pending)
                self._config_pending.remove(page)
                await self._send(
                    link, okin_cb37.configuration(page), cancel, track=False,
                    on_submit=lambda page=page: self._config_requested.add(page),
                )

        try:
            await self._coordinator.async_execute_controller_query(
                query, skip_disconnect=True, run_if=lambda: self._is_current(link),
                preserve_idle_deadline=True,
            )
        except (OSError, BleakError, HomeAssistantError) as err:
            _LOGGER.debug("Calma configuration query ended: %s", err)

    def on_disconnect(self) -> None:
        if self._config_retry is not None:
            self._config_retry.cancel()
            self._config_retry = None
        if self._config_task is not None:
            if self._config_task is not asyncio.current_task():
                self._config_task.cancel()
            self._config_task = None
        self._config_pending.clear()
        self._config_received.clear()
        self._config_requested.clear()
        self._config_mask = 0
        self._revision = ""
        self._reports.clear()
        if self._alarm_reply is not None and not self._alarm_reply.done():
            self._alarm_reply.set_result(None)
        self._alarms.clear()
        if self.receiver.alarms:
            self.forward_controller_state_updates(ALARM_TIME(None), ALARM_ENABLED(None))
        super().on_disconnect()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "receiver": self.receiver.value,
            "software_revision": self._revision or None,
            **self._reports,
            "alarm_slots": {index: asdict(report) for index, report in self._alarms.items()},
            **({
                "configuration_pages": sorted(self._config_received),
                "configuration_complete": bool(self._config_received)
                and self._config_mask.bit_count() <= len(self._config_received),
            } if self.receiver is Receiver.CB37 else {}),
        }
