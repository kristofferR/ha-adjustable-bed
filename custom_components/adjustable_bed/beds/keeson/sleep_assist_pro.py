"""The Sleep Assist Pro remote over a single Home Assistant BLE session."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextvars import Context
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import (
    CARD_HIDDEN,
    CARD_LIGHT_TOGGLE,
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_MASSAGE_TIMER,
    CARD_PRESETS,
)
from ...codec import keeson, sleep_assistant
from ...codec import sleep_assist_pro as codec
from ...command_scheduler import (
    CommandKind,
    CommandOutcome,
    capture_caller_cancellation,
    current_command_context,
    note_frame_skipped,
    note_write_not_counted,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import sleep_assist_pro as app
from ...state_keys import (
    LIGHT_LEVEL,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..base import BedController, ProfileExecution, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..builder import BuildContext
from ..cancellation import attempt_all, cancellable, settled
from ..catalog_buttons import MASSAGE_KEY, PRESET_KEY
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..running_position import RunningPosition
from .clock_reply import queue_clock_reply
from .sleep_assist_pro_realtime import Realtime

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


COUNTDOWN: Final = StateKey[int | None]("sleep_assist_pro_massage_countdown")
RGB_LEVEL: Final = StateKey[str | None]("sleep_assist_pro_rgb_intensity")
SLEEP_ROUTINE: Final = StateKey[bool | None]("sleep_assist_pro_sleep_routine")
ANTI_SNORE: Final = StateKey[str | None]("sleep_assist_pro_anti_snore_sensitivity")
EXTENDED_PRESET_LAYOUT: Final = StateKey[bool]("sleep_assist_pro_extended_preset_layout")
RECORDING_ENABLED: Final = StateKey[bool | None]("sleep_assist_pro_recording")
RECORDING_MODE: Final = StateKey[str | None]("recording_mode")
_LOGGER = logging.getLogger(__name__)
_RGB_LEVELS: Final = {"20": 0.2, "60": 0.6, "100": 1.0}
_ALARM_REPORT_COUNT: Final = 6
_SLEEP_CONFIGURATION_WAIT_SECONDS: Final = 2
_ALARM_POSITIONS: Final = {"zero_g": "0", "flat": "2", "massage": "5"}
_EXTENDED_ALARM_POSITIONS: Final = {"zero_g": 0x10, "flat": 0x80, "massage": 0x03, "backrest": 0x90}
_MASSAGE_ZONE_LABELS: Final = {"massage_head_up": "Head massage", "massage_feet_up": "Foot massage"}


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    receive: BleakGATTCharacteristic
    response: bool
    indicate: bool

    def setting_fits(self, size: int) -> bool:
        bluez = native_bluez_backend(self.client)
        if bluez is not None and bluez._mtu_size is None:
            # BlueZ reports the negotiated payload on the characteristic even
            # for an acknowledged writer. The client otherwise falls back to MTU 23.
            limit = self.write.max_write_without_response_size
        else:
            limit = self.client.mtu_size - 3
        if not self.response:
            limit = min(limit, self.write.max_write_without_response_size)
        return size <= limit


@dataclass(slots=True)
class _AlarmRead:
    records: list[codec.AlarmRecord] = field(default_factory=list)
    complete: asyncio.Event = field(default_factory=asyncio.Event)


def _action(name: str) -> MotorCommandCallable:
    async def run(controller: BedController) -> None:
        await require_controller(controller, SleepAssistProController).run_action(name)

    return run


class SleepAssistProController(ProfileExecution[app.Profile], RunningPosition):
    """Use one discovered GATT tuple without inheriting other Keeson app state."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._realtime = (
            Realtime(
                split=profile.sleep_layout == "split", publish=self.forward_controller_state_updates,
            )
            if profile.sleep_layout != "off"
            else None
        )
        self._link: _Link | None = None
        self._subscription: object | None = None
        self._subscribed = False
        self._clock_reply: asyncio.Task[None] | None = None
        self._recording_query: asyncio.Task[None] | None = None
        self._recording_followup: asyncio.Task[None] | None = None
        self._initial_recording_query = False
        self._sleep_configuration: codec.SleepConfiguration | None = None
        self._sleep_configuration_ready = asyncio.Event()
        self._lamp: bool | None = None
        self._lamp_reported = asyncio.Event()
        self._hardware_218 = False
        self._extended_preset_layout = False
        self._extended_alarm_clear = False
        self._anti_snore: codec.AntiSnoreSettings | None = None
        self._versions: dict[str, str | None] = {}
        self._mcu_capacity_marker: int | None = None
        self._pending_alarms: _AlarmRead | None = None
        self._alarm_read_requires_reconnect = False
        self._alarm_records: tuple[codec.AlarmRecord, ...] | None = None
        self._rgb_color: tuple[int, int, int] | None = None
        self._rgb_level = "100"

    @property
    def control_characteristic_uuid(self) -> str:
        if self._link is not None:
            return self._link.write.uuid
        return app.TRANSPORTS[self.profile.route][0].write_uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def auto_stops_on_idle(self) -> bool:
        return self.profile.route == "p2" or self.profile.route == "p5" and self.profile.legacy

    def _live(self, expected: _Link | None = None) -> _Link:
        link = self._link
        if (
            link is None
            or (expected is not None and link is not expected)
            or link.client is not self.client
            or not link.client.is_connected
        ):
            raise BedNotConnectedError
        return link

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        route = self.profile.route
        candidates = {item.service_uuid: item for item in app.TRANSPORTS[route]}
        for service in client.services:
            transport = candidates.get(service.uuid)
            if transport is None:
                if route in ("p1", "p2") and service.uuid.startswith("6e4000"):
                    break
                continue
            write = service.get_characteristic(transport.write_uuid)
            receive = service.get_characteristic(transport.notify_uuid)
            if write is None or receive is None or not {"write", "write-without-response"}.intersection(
                write.properties
            ):
                break
            indicate = self.profile.indication or (route == "p5" and "notify" not in receive.properties)
            if ("indicate" if indicate else "notify") not in receive.properties:
                break
            self._link = _Link(client, write, receive, "write" in write.properties, indicate)
            return
        raise BleakError("Sleep Assist Pro GATT roles are missing for the selected device ID")

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if self._subscription is not None:
            return
        token = self._subscription = object()

        def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._subscription is not token
                or self._link is not link
                or self.client is not link.client
            ):
                return
            if link.client.is_connected:
                frame = bytes(data)
                # FF02 can also carry sleep and network traffic.
                if self.profile.route != "p5":
                    self.forward_raw_notification(
                        link.receive.uuid, frame,
                        log_payload=self.profile.route != "p3"
                        or not sleep_assistant.private_notification(frame),
                    )
                self._receive(frame)
                if (
                    self.profile.route == "p3"
                    and len(frame) == 22 and frame[0] == 0x8D
                    and self._subscribed
                ):
                    self._query_on_first_configuration(link, token)
                if (
                    self.profile.route == "p3"
                    and len(frame) == 11 and frame[0] == 0x88
                    and (self._clock_reply is None or self._clock_reply.done())
                ):
                    def current() -> bool:
                        return self._subscription is token and self._link is link

                    async def reply(controller: BedController) -> None:
                        if controller is self and current():
                            await self._send(
                                link, sleep_assistant.local_clock(dt_util.now()),
                                self._coordinator.cancel_command, track=False,
                            )

                    self._clock_reply = queue_clock_reply(self._coordinator, current, reply)

        try:
            if link.indicate:
                await link.client.start_notify(link.receive, receive, force_indicate=True)
            else:
                await link.client.start_notify(link.receive, receive)
            self._live(link)
            if self._subscription is token:
                self._subscribed = True
                if self._sleep_configuration is not None:
                    self._query_on_first_configuration(link, token)
        except BaseException:
            if self._subscription is token:
                self._subscription = None
                self._subscribed = False
                self._set_extended_preset_layout(False)
                self._clear_sleep_configuration()
                if self._realtime is not None:
                    self._realtime.disconnect()
            raise

    async def stop_notify(self) -> None:
        link = self._link
        subscribed = self._subscription is not None
        self._subscription = None
        self._subscribed = False
        self._set_extended_preset_layout(False)
        self._clock_reply = None
        self._clear_sleep_configuration()
        if self._realtime is not None:
            self._realtime.disconnect()
        self._close_alarm_read()
        if (
            subscribed
            and link is not None
            and link.client is self.client
            and link.client.is_connected
        ):
            await link.client.stop_notify(link.receive)

    def on_disconnect(self) -> None:
        self._link = None
        self._subscription = None
        self._subscribed = False
        self._set_extended_preset_layout(False)
        self._clock_reply = None
        self._clear_sleep_configuration()
        if self._realtime is not None:
            self._realtime.disconnect()
        self._lamp = None
        self._lamp_reported.clear()
        self._hardware_218 = False
        self._extended_alarm_clear = False
        self._anti_snore = None
        self._versions.clear()
        self._mcu_capacity_marker = None
        self._close_alarm_read()
        self._alarm_read_requires_reconnect = False
        self._alarm_records = None
        self._rgb_color = None
        self._rgb_level = "100"
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None),
            UNDER_BED_LIGHTS_RGB(None),
            LIGHT_LEVEL(None),
            MASSAGE_TIMER_MINUTES(None),
            RGB_LEVEL(None),
            COUNTDOWN(None),
            SLEEP_ROUTINE(None),
            ANTI_SNORE(None),
        )

    def _set_extended_preset_layout(self, enabled: bool) -> None:
        if self.profile.firmware_gated and self._extended_preset_layout != enabled:
            self._extended_preset_layout = enabled
            self.forward_controller_state_updates(EXTENDED_PRESET_LAYOUT(enabled))

    def _clear_sleep_configuration(self) -> None:
        for query in (self._recording_query, self._recording_followup):
            if query is not None:
                query.cancel()
        self._recording_query = None
        self._recording_followup = None
        self._initial_recording_query = False
        self._sleep_configuration = None
        # Wake the previous subscription's waiter before allocating its replacement.
        self._sleep_configuration_ready.set()
        self._sleep_configuration_ready = asyncio.Event()
        if self.profile.route == "p3":
            self.forward_controller_state_updates(RECORDING_ENABLED(None), RECORDING_MODE(None))

    async def async_resume_session(self) -> None:
        await self.start_notify()

    async def async_after_connect(self, session: ControllerSession) -> None:
        # A STOP that rebuilds the link only needs the notification subscription.
        context = current_command_context()
        if context is not None and context.kind is CommandKind.STOP:
            return
        if not session.is_current():
            return
        if self.profile.route == "p5" and not self.profile.legacy:
            await self._query_status(self._live(), delay_ms=500, optional=True)
            if not session.is_current():
                raise BedNotConnectedError
        elif self.supports_light_state_feedback or self.supports_massage:
            await self.async_refresh_diagnostics()

    async def refresh_bed_information(self) -> None:
        """Read optional P3 diagnostics on the button's command admission."""
        subscription = self._subscription
        if self.profile.route != "p3" or subscription is None:
            raise BedNotConnectedError
        if self._alarm_read_requires_reconnect:
            raise invalid("sleep_assist_pro_alarm_reconnect")
        link = self._live()
        cancel = self._coordinator.cancel_command
        queries: list[tuple[float, bytes]] = []
        if self.supports_light_level_control:
            brightness = sleep_assistant.light()
            queries.extend(((0.0, brightness), (0.8, brightness)))
        if self.profile.ergosportive:
            # The app's Home probes wait another 100 ms after notify succeeds.
            queries.extend(((0.7, codec.MCU_CAPACITY_QUERY), (1.3, codec.MCU_CAPACITY_QUERY)))

        loop = asyncio.get_running_loop()
        start = loop.time()
        for offset, frame in sorted(queries):
            if (wait := start + offset - loop.time()) > 0:
                await cancellable(asyncio.sleep(wait), cancel)
            if self._subscription is not subscription:
                raise BedNotConnectedError
            if not await self._send(link, frame, cancel):
                return
        await self._read_legacy_alarms(link, subscription, cancel)

    async def _read_legacy_alarms(
        self, link: _Link, subscription: object, cancel: asyncio.Event
    ) -> None:
        read = _AlarmRead()
        self._alarm_records = None

        def arm() -> None:
            if self._subscription is not subscription:
                raise BedNotConnectedError
            read.records.clear()
            read.complete.clear()
            # Legacy records carry no request ID. An unfinished submitted read
            # can leave replies in flight for the rest of this physical connection.
            self._alarm_read_requires_reconnect = True
            self._pending_alarms = read

        try:
            if not await self._send(link, sleep_assistant.ALARM_QUERY, cancel, on_start=arm):
                return
            # Use HA's operation budget for the response, independent of receiver timing.
            async with asyncio.timeout(app.GATT_OPERATION_TIMEOUT_SECONDS):
                await cancellable(read.complete.wait(), cancel)
            if self._pending_alarms is not read:
                raise BedNotConnectedError
            self._alarm_records = tuple(read.records)
            self._alarm_read_requires_reconnect = False
        finally:
            if self._pending_alarms is read:
                self._close_alarm_read()

    def _close_alarm_read(self) -> None:
        if (read := self._pending_alarms) is not None:
            self._pending_alarms = None
            read.complete.set()

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        diagnostics: dict[str, object] = {}
        if self._versions:
            diagnostics["versions"] = dict(self._versions)
        if self._mcu_capacity_marker is not None:
            diagnostics["mcu_capacity_marker"] = self._mcu_capacity_marker
        if (records := self._alarm_records) is not None:
            diagnostics["legacy_alarm_records"] = [
                asdict(record) if record.action_code else None for record in records
            ]
        if self._anti_snore is not None:
            diagnostics["anti_snore_trigger"] = self._anti_snore.trigger
        return diagnostics

    def _receive(self, data: bytes) -> None:
        route = self.profile.route
        if route in ("p1", "p2"):
            if (feedback := codec.base_feedback(data)) is not None:
                self._publish_feedback(feedback)
        elif route == "p3":
            if (mode := codec.recording_report(data)) is not None:
                enabled = mode.enabled_for(self.profile.recording_side)
                self.forward_controller_state_updates(
                    RECORDING_MODE(mode.name.lower()),
                    *((RECORDING_ENABLED(enabled),) if enabled is not None else ()),
                )
                return
            if (configuration := codec.sleep_configuration(data)) is not None:
                self._sleep_configuration = configuration
                self._sleep_configuration_ready.set()
                return
            for frame in sleep_assistant.split_notifications(data):
                if 11 <= len(frame) < 25 and frame[0] == 0x8B:
                    frame_hex = frame.hex()
                    bt = sleep_assistant.version_fields(frame_hex, 1)
                    mcu = sleep_assistant.version_fields(frame_hex, 2)
                    self._versions = {
                        "bt": bt, "mcu": mcu, "dsp": sleep_assistant.version_fields(frame_hex, 3)
                    }
                    self._hardware_218 = (
                        bt is not None
                        and mcu is not None
                        and float(bt) >= 2.18
                        and float(mcu) >= 2.05
                    )
                    self._extended_alarm_clear = (
                        bt is not None and mcu is not None and float(bt) >= 2.17 and float(mcu) > 2
                    )
                    self._set_extended_preset_layout(self._hardware_218)
                if (settings := codec.anti_snore_settings(frame)) is not None:
                    self._anti_snore = settings
                    self.forward_controller_state_updates(ANTI_SNORE(settings.sensitivity))
                if self.profile.ergosportive and (marker := codec.mcu_capacity_marker(frame)) is not None:
                    self._mcu_capacity_marker = marker
                if (
                    (read := self._pending_alarms) is not None
                    and not read.complete.is_set()
                    and (record := codec.alarm_record(frame)) is not None
                ):
                    read.records.append(record)
                    if len(read.records) == _ALARM_REPORT_COUNT:
                        read.complete.set()
                self._publish_feedback(codec.smart_feedback(frame, hardware_218=self._hardware_218))
                if (
                    self.supports_massage
                    and (
                        seconds := codec.smart_massage_timer(frame, hardware_218=self._hardware_218)
                    )
                    is not None
                ):
                    self.forward_controller_state_updates(COUNTDOWN(seconds))
            active, timer = codec.composite_feedback(data)
            if active is not None:
                self.forward_controller_state_updates(SLEEP_ROUTINE(active))
            if timer is not None and self.supports_massage:
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(timer))
        elif route == "p5" and not self.profile.legacy:
            if (feedback := codec.json_binary_feedback(data)) is not None:
                self._publish_feedback(feedback)
            elif self._realtime is not None:
                self._realtime.receive(data)

    def _publish_feedback(self, feedback: codec.Feedback) -> None:
        if feedback.lamp is not None and self.profile.light:
            self._lamp = feedback.lamp
            self._lamp_reported.set()
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(feedback.lamp))
        if feedback.timer_minutes is not None and self.supports_massage:
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(feedback.timer_minutes))
        if feedback.brightness is not None and self.supports_light_level_control:
            self.forward_controller_state_updates(LIGHT_LEVEL(feedback.brightness))

    def _format_command_trace_payload(self, command: bytes) -> dict[str, object] | None:
        if self.profile.route in ("p4", "p5") or (
            self.profile.route == "p3" and command.startswith((b"7504", b"7413"))
        ):
            # JSON can contain a device ID. Gain and bed-leave writes carry calibration.
            return {"hex": "**REDACTED**", "length": len(command)}
        return super()._format_command_trace_payload(command)

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        track: bool = True,
        on_start: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        write_operation: Callable[[bytes], Awaitable[None]] | None = None,
    ) -> bool:
        async def chunks() -> bool:
            # Bound the original packet, including its continuation chunks, inside
            # the shield so a backend retry cannot hold the command lane forever.
            async with asyncio.timeout(app.GATT_OPERATION_TIMEOUT_SECONDS):
                # Once dispatch starts, finish this buffer before a cancellation can
                # hand the command lane to the next write (including release).
                continuation = asyncio.Event()
                for offset in range(0, len(frame), codec.WRITE_CHUNK_SIZE):
                    written = False

                    def acknowledge() -> None:
                        nonlocal written
                        written = True

                    def admit(offset: int = offset) -> None:
                        self._live(link)
                        if offset == 0 and on_start is not None:
                            on_start()

                    await self._write_gatt_with_retry(
                        link.write.uuid,
                        frame[offset : offset + codec.WRITE_CHUNK_SIZE],
                        cancel_event=cancel if offset == 0 else continuation,
                        characteristic=link.write,
                        expected_client=link.client,
                        response=link.response,
                        before_write=admit,
                        track_command_write=track,
                        on_write=acknowledge,
                        on_submit=on_submit if offset == 0 else None,
                        write_operation=write_operation,
                    )
                    if not written:
                        return False
                return True

        return await settled(chunks())

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._live()
        event = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        for index in range(repeat_count):
            if event.is_set():
                return
            await self._send(link, command, event)
            if index + 1 < repeat_count:
                await cancellable(asyncio.sleep(repeat_delay_ms / 1000), event)

    async def async_refresh_diagnostics(self) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        route = self.profile.route
        if route == "p5":
            if not self.profile.legacy:
                await self._query_status(link, delay_ms=1300)
        elif route != "p4":
            self._require_subscription(link)
            await self._send(link, codec.release(route), cancel, track=False)
        if self.supports_light_level_control:
            await self._send(link, sleep_assistant.light(), cancel, track=False)

    def _require_subscription(self, link: _Link) -> None:
        self._live(link)
        if not self._subscribed:
            raise BedNotConnectedError

    async def refresh_bed_status(self) -> None:
        await self._query_status(self._live(), delay_ms=1300, track=True)

    def _p3_subscription(self) -> tuple[_Link, object]:
        if self.profile.route != "p3":
            raise invalid("sleep_assist_pro_control_unavailable")
        link = self._live()
        self._require_subscription(link)
        if (subscription := self._subscription) is None:
            raise BedNotConnectedError
        return link, subscription

    def _check_subscription(self, link: _Link, token: object) -> None:
        self._require_subscription(link)
        if self._subscription is not token:
            raise BedNotConnectedError

    @staticmethod
    async def _sleep_setting_delay(seconds: float, cancel: asyncio.Event) -> None:
        try:
            await cancellable(asyncio.sleep(seconds), cancel)
        except asyncio.CancelledError:
            note_frame_skipped()
            raise

    def _query_on_first_configuration(self, link: _Link, token: object) -> None:
        # Some receivers send configuration again around a query.
        if not self._initial_recording_query:
            self._initial_recording_query = True
            self._recording_query = self._queue_recording_query(link, token, delay=0)

    def _queue_recording_query(
        self, link: _Link, token: object, *, delay: float,
    ) -> asyncio.Task[None]:
        scheduler = self._coordinator.command_scheduler

        def current() -> bool:
            return (
                self._subscription is token and self._subscribed and self._link is link
                and self.client is link.client and link.client.is_connected
            )

        async def run() -> None:
            stop_epoch = scheduler.stop_epoch
            submitted = False

            def ready() -> bool:
                return current() and self._stop_allows_write(stop_epoch)

            def mark_submitted() -> None:
                nonlocal submitted
                submitted = True

            async def query(controller: BedController) -> None:
                if controller is self and ready():
                    await self._send_subscription_frame(
                        link, token, sleep_assistant.storage_query(), self._coordinator.cancel_command,
                        track=False, on_submit=mark_submitted,
                    )

            try:
                await asyncio.sleep(delay)
                while current():
                    await scheduler.async_wait_for_stop_settlement()
                    if not current():
                        return
                    stop_epoch = scheduler.stop_epoch
                    try:
                        await self._coordinator.async_execute_controller_query(
                            query, run_if=ready, skip_disconnect=True, preserve_idle_deadline=True,
                        )
                    except asyncio.CancelledError:
                        task = asyncio.current_task()
                        if (
                            submitted or not current() or self._stop_allows_write(stop_epoch)
                            or (task is not None and task.cancelling())
                        ):
                            raise
                    if submitted or self._stop_allows_write(stop_epoch):
                        return
            except (BleakError, OSError):
                _LOGGER.debug("Sleep Assist Pro recording status query did not complete", exc_info=True)
            finally:
                if self._recording_query is asyncio.current_task():
                    self._recording_query = None
                if self._recording_followup is asyncio.current_task():
                    self._recording_followup = None

        return Context().run(
            self._coordinator.hass.async_create_background_task,
            run(), "Sleep Assist Pro recording status query",
        )

    def _stop_allows_write(self, stop_epoch: int) -> bool:
        scheduler = self._coordinator.command_scheduler
        return (
            scheduler.stop_epoch == stop_epoch
            and not scheduler.has_pending_stop and not scheduler.has_admitted_stops
        )

    async def refresh_sleep_recording(self) -> None:
        link, token = self._p3_subscription()
        cancel = self._coordinator.cancel_command
        await self._sleep_setting_delay(2, cancel)
        await self._send_subscription_frame(link, token, sleep_assistant.storage_query(), cancel, track=True)

    async def set_sleep_recording(self, enabled: bool, *, confirmed: bool = False) -> None:
        if not enabled and not confirmed:
            raise invalid("confirmation_required", action="turn off sleep recording")
        link, token = self._p3_subscription()
        cancel = self._coordinator.cancel_command
        await self._sleep_setting_delay(0.3, cancel)
        sent = await self._send_subscription_frame(
            link, token, sleep_assistant.storage(int(enabled)), cancel, track=True,
        )
        if sent and not enabled:
            self._check_subscription(link, token)
            if self._recording_followup is not None:
                self._recording_followup.cancel()
            self._recording_followup = self._queue_recording_query(link, token, delay=10.1)

    @property
    def supports_motion_setup(self) -> bool:
        return self.profile.route in ("p1", "p2", "p3")

    @property
    def command_capability_session(self) -> object | None:
        return self._subscription if self._subscribed else None

    def validate_motion_setup(self) -> None:
        link = self._live()
        if not self.supports_motion_setup or (
            link.write.uuid, link.receive.uuid
        ) != (app.NORDIC_0001.write_uuid, app.NORDIC_0001.notify_uuid):
            raise invalid("sleep_assist_pro_control_unavailable")
        self._require_subscription(link)

    async def apply_motion_setup(
        self, settings: tuple[int, int, int, int] | None, *, enable_recording: bool = False,
    ) -> None:
        self.validate_motion_setup()
        link = self._live()
        if settings is None:
            picker = self.profile.picker
            if picker is None or picker.motion is None:
                raise invalid("sleep_assist_pro_control_unavailable")
            settings = picker.motion
        token = self._subscription
        cancel = self._coordinator.cancel_command
        if token is None:
            raise BedNotConnectedError
        frame = sleep_assistant.bed_calibration(*settings)
        if await self._send_subscription_frame(link, token, frame, cancel, track=True) and enable_recording:
            await self._sleep_setting_delay(0.9, cancel)
            await self._send_subscription_frame(link, token, sleep_assistant.storage(1), cancel, track=True)

    async def _send_subscription_frame(
        self, link: _Link, token: object, frame: bytes, cancel: asyncio.Event, *, track: bool,
        validate: Callable[[], None] | None = None,
        on_submit: Callable[[], None] | None = None,
        on_rejected: Callable[[], None] | None = None,
    ) -> bool:
        stop_epoch = self._coordinator.command_scheduler.stop_epoch
        caller_cancelled = capture_caller_cancellation()
        context = current_command_context()
        command_cancelled = context.caller_is_cancelling if context is not None else None
        backend = native_bluez_backend(link.client)

        def admit() -> None:
            if (
                cancel.is_set() or caller_cancelled()
                or (command_cancelled is not None and command_cancelled())
                or not self._stop_allows_write(stop_epoch)
            ):
                if track:
                    note_frame_skipped()
                raise asyncio.CancelledError
            if validate is not None:
                validate()
            try:
                self._check_subscription(link, token)
            except BedNotConnectedError:
                if track:
                    note_frame_skipped()
                raise

        async def write_bluez(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.write, outbound, response=link.response,
                admit=admit, on_submit=on_submit, on_rejected=on_rejected, track_command_write=track,
            )

        return await self._send(
            link, frame, cancel, track=track, on_start=admit,
            on_submit=on_submit if backend is None else None,
            write_operation=write_bluez if backend is not None else None,
        )

    async def _query_status(
        self, link: _Link, *, delay_ms: int, track: bool = False, subscribed: bool = True,
        cancel: asyncio.Event | None = None, optional: bool = False,
    ) -> None:
        """Allow optional probes to fail while their original link stays healthy."""
        if cancel is None:
            cancel = self._coordinator.cancel_command
        subscription = self._subscription

        def check_subscription() -> None:
            self._require_subscription(link)
            if self._subscription is not subscription:
                raise BedNotConnectedError

        if delay_ms:
            await cancellable(asyncio.sleep(delay_ms / 1000), cancel)
        route = self.profile.route
        frame = (
            codec.release(route)
            if route in ("p2", "p3")
            else codec.status_query(self.profile.device_id, epoch_seconds=int(time.time()))
        )
        try:
            await self._send(
                link, frame, cancel, track=track, on_start=check_subscription if subscribed else None,
            )
        except (BleakError, TimeoutError):
            # The chunk writer can report a backend error while task cancellation settles.
            task = asyncio.current_task()
            if cancel.is_set() or (task is not None and task.cancelling()):
                raise asyncio.CancelledError from None
            if not optional:
                raise
        if cancel.is_set():
            raise asyncio.CancelledError
        if subscribed:
            check_subscription()

    async def _release(
        self, link: _Link, delay_ms: int, *, subscribed: bool = False,
        motor: bool = False, track: bool = False,
    ) -> None:
        async def cleanup() -> None:
            if delay_ms:
                await asyncio.sleep(delay_ms / 1000)
            if self._link is not link or link.client is not self.client or not link.client.is_connected:
                return
            if subscribed:
                self._require_subscription(link)
            frame = codec.release(
                self.profile.route, self.profile.device_id, epoch_seconds=int(time.time())
            )
            sent = await self._send(link, frame, asyncio.Event(), track=track)
            context = current_command_context()
            if sent and motor and context is not None and self.profile.route != "p2":
                context.cleanup_stop_sent = True

        await settled(cleanup())

    @property
    def _axes(self) -> tuple[tuple[str, str, str], ...]:
        controls = self.profile.controls
        axes = (
            ("head", "back", "back"),
            ("feet", "legs", "legs"),
            ("tilt", "head", "head"),
            ("side_b", "head", "sleep_assist_pro_side_b"),
            ("lumbar", "lumbar", "lumbar"),
        )
        return tuple((axis, key, label) for axis, key, label in axes if axis in controls)

    @property
    def supports_motor_control(self) -> bool:
        return bool(self._axes)

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self.profile.controls

    @property
    def supports_preset_flat(self) -> bool:
        return "flat" in self.profile.controls

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.profile.controls

    @property
    def supports_massage(self) -> bool:
        return not app.PICKER_MASSAGE.keys().isdisjoint(self.profile.controls)

    @property
    def supports_lights(self) -> bool:
        return self.profile.light

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.light

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        # Preserve the existing P5 toggle when adding its feedback-backed light.
        return self.profile.route == "p5" and not self.profile.legacy

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.profile.light and not self.profile.indication

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return self.supports_light_state_feedback

    @property
    def supports_light_color_control(self) -> bool:
        return "rgb" in self.profile.controls

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.supports_light_color_control else None

    @property
    def publishes_rgb_light_state(self) -> bool:
        return self.supports_light_color_control

    @property
    def supports_light_level_control(self) -> bool:
        return "dimmer" in self.profile.controls

    @property
    def light_level_min(self) -> int:
        return 13

    @property
    def light_level_max(self) -> int:
        return 255

    @property
    def _allowed(self) -> frozenset[str]:
        allowed = set(self.profile.controls.intersection(app.WORDS))
        allowed.update(self.held_control_options)
        if self.profile.light:
            allowed.add("light_toggle")
        if "dawnhouse" in self.profile.controls:
            allowed.update(("bed_in", "bed_out"))
        return frozenset(allowed)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        motors = tuple(
            f"{'tilt' if axis == 'side_b' else axis}_{direction}"
            for axis, _, _ in self._axes
            for direction in ("up", "down")
        )
        dawn = (
            ("bed_up", "bed_down")
            if self.profile.route == "p4" and "dawnhouse" in self.profile.controls
            else ()
        )
        return (
            *motors,
            *dawn,
            *(action for action in app.PRESETS if action in self.profile.controls),
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            self._motor_spec("tilt" if axis == "side_b" else axis, key, label)
            for axis, key, label in self._axes
        )

    def controller_button_available(self, key: str) -> bool:
        action = key.removeprefix("sleep_assist_pro_")
        return self._extended_preset_layout or action not in self.profile.firmware_gated

    @staticmethod
    def _motor_spec(axis: str, key: str, label: str) -> MotorControlSpec:
        up, down = f"{axis}_up", f"{axis}_down"
        return MotorControlSpec(
            key,
            label,
            _action(up),
            _action(down),
            lambda ctrl: ctrl.stop_all(),
            scheduler_resource="motor:*",
            hold=ControllerMotorHoldSpec(up, down, press_hold_ms=None, stop_scope="side"),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = []
        if self.profile.route == "p3":
            specs.append(ControllerButtonSpec(
                "sleep_assist_pro_refresh_recording",
                "Refresh sleep recording",
                lambda ctrl: require_controller(ctrl, SleepAssistProController).refresh_sleep_recording(),
                translation_key="sleep_assist_pro_refresh_recording",
                cancel_movement=False,
                inspection=True,
                diagnostic=True,
                card=CARD_HIDDEN,
            ))
            specs.append(
                ControllerButtonSpec(
                    "sleep_assist_pro_refresh_info",
                    "Refresh bed information",
                    lambda ctrl: require_controller(ctrl, SleepAssistProController).refresh_bed_information(),
                    translation_key="sleep_assist_pro_refresh_info",
                    cancel_movement=False,
                    inspection=True,
                    diagnostic=True,
                    card=CARD_HIDDEN,
                )
            )
            specs.append(ControllerButtonSpec(
                "sleep_assist_pro_refresh_anti_snore",
                "Refresh anti-snore sensitivity",
                lambda ctrl: require_controller(ctrl, SleepAssistProController).write_bed_setting(
                    sleep_assistant.ANTI_SNORE_QUERY
                ),
                translation_key="ergoguest_anti_snore_query",
                cancel_movement=False,
                inspection=True,
                diagnostic=True,
            ))
        if self.profile.route == "p5" and not self.profile.legacy:
            specs.append(ControllerButtonSpec(
                "sleep_assist_pro_refresh_status",
                "Refresh bed status",
                lambda ctrl: require_controller(ctrl, SleepAssistProController).refresh_bed_status(),
                translation_key="sleep_assist_pro_refresh_status",
                cancel_movement=False,
                inspection=True,
                diagnostic=True,
            ))
        if self.supports_light_state_feedback and self.profile.route != "p5":
            specs.append(
                ControllerButtonSpec(
                    "sleep_assist_pro_light_toggle",
                    "Toggle under-bed light",
                    _action("light_toggle"),
                    translation_key="sleep_assist_pro_light_toggle",
                    card=CARD_LIGHT_TOGGLE,
                    cancel_movement=False,
                )
            )
        for action, label in app.PICKER_MASSAGE.items():
            if action in self.profile.controls:
                if self.profile.model is not None:
                    label = _MASSAGE_ZONE_LABELS.get(action, label)
                specs.append(
                    ControllerButtonSpec(
                        f"sleep_assist_pro_{action}",
                        label,
                        _action(action),
                        translation_key=(
                            "sleep_assist_pro_massage_timer"
                            if action == "massage_timer"
                            else MASSAGE_KEY
                        ),
                        translation_placeholders=None
                        if action == "massage_timer"
                        else {"action": label},
                        card=CARD_MASSAGE_TIMER if action == "massage_timer" else CARD_MASSAGE,
                        cancel_movement=False,
                    )
                )
        presets = {
            **app.PRESETS,
            "demonstration": "Demonstration",
            "sleep_routine": "Sleep routine",
            "bed_in": "Bed in",
            "bed_out": "Bed out",
            "bed_up": "Bed up",
            "bed_down": "Bed down",
        }
        for action, label in presets.items():
            if action in self._allowed:
                hold = ControllerHoldSpec(action) if action in self.held_control_options else None
                specs.append(
                    ControllerButtonSpec(
                        f"sleep_assist_pro_{action}",
                        label,
                        _action(action),
                        translation_key=PRESET_KEY,
                        translation_placeholders={"action": label},
                        card=CARD_PRESETS,
                        hold=hold,
                        invalidates_position=True,
                        scheduler_resource="motor:*",
                    )
                )
        return tuple(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        settings = self._realtime.sensor_specs if self._realtime is not None else ()
        if self.profile.route == "p3":
            settings = (
                ControllerStateSensorSpec(
                    ANTI_SNORE, "ergoguest_anti_snore_sensitivity", ANTI_SNORE, "mdi:sleep",
                ),
            )
        if not self.supports_massage or self.profile.indication:
            return settings
        timer = massage_timer_sensor_spec(
            "sleep_assist_pro_massage_timer",
            "sleep_assist_pro_massage_timer",
            MASSAGE_TIMER_MINUTES,
            card=CARD_MASSAGE_TIMER,
        )
        if self.profile.route != "p3":
            return (timer, *settings)
        return (
            timer,
            *settings,
            ControllerStateSensorSpec(
                "sleep_assist_pro_massage_countdown",
                "sleep_assist_pro_massage_countdown",
                COUNTDOWN,
                "mdi:timer-sand",
                native_unit_of_measurement="s",
                device_class=SensorDeviceClass.DURATION,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if self.profile.route != "p3":
            return ()
        return (
            ControllerStateBinarySensorSpec(SLEEP_ROUTINE, SLEEP_ROUTINE, SLEEP_ROUTINE, "mdi:sleep"),
            ControllerStateBinarySensorSpec(
                RECORDING_ENABLED, RECORDING_ENABLED, RECORDING_ENABLED,
                "mdi:sleep", attribute_keys=(RECORDING_MODE,),
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.supports_light_color_control:
            return ()
        return (
            ControllerSelectSpec(
                "sleep_assist_pro_rgb_intensity",
                "sleep_assist_pro_rgb_intensity",
                RGB_LEVEL,
                tuple(_RGB_LEVELS),
                lambda ctrl, value: require_controller(
                    ctrl, SleepAssistProController
                ).set_rgb_intensity(value),
                card=CARD_LIGHTING,
            ),
        )

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.route == "p3"

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise invalid("sleep_assist_pro_control_unavailable")
        await self._send(
            self._live(),
            sleep_assistant.local_clock(dt_util.now()),
            self._coordinator.cancel_command,
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self.profile.route != "p3":
            return None
        actions = _EXTENDED_ALARM_POSITIONS if self.profile.ergosportive else _ALARM_POSITIONS
        return AlarmCapability(wake_actions=tuple(actions), weekdays=True, slots=5, requires_slot=True)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None or not 1 <= alarm.slot <= 5:
            raise invalid("sleep_assist_pro_control_unavailable")
        slot = alarm.slot
        if alarm.enabled:
            week = sum(1 << ((day + 1) % 7) for day in set(alarm.weekdays))
            action = "zero_g" if alarm.wake_action == "none" else alarm.wake_action
            frame = (
                codec.extended_alarm(slot, alarm.hour, alarm.minute, _EXTENDED_ALARM_POSITIONS[action], week)
                if self.profile.ergosportive
                else sleep_assistant.alarm(slot, alarm.hour, alarm.minute, _ALARM_POSITIONS[action], week, True)
            )
        elif self.profile.ergosportive or self._extended_alarm_clear:
            frame = codec.clear_extended_alarm(slot)
        else:
            frame = sleep_assistant.clear_alarm(slot)
        await self._write_alarm_setting(frame)

    async def set_timed_flat(self, minutes: int) -> None:
        when = dt_util.now() + timedelta(minutes=minutes)
        frame = (
            sleep_assistant.alarm(6, when.hour, when.minute, "2", 0, True)
            if minutes else sleep_assistant.clear_alarm(6)
        )
        await self._write_alarm_setting(frame)

    async def _write_alarm_setting(self, frame: bytes) -> None:
        def started() -> None:
            self._alarm_records = None

        await self.write_bed_setting(frame, on_start=started)

    async def write_bed_setting(
        self, frame: bytes, *, on_start: Callable[[], None] | None = None
    ) -> None:
        if self.profile.route != "p3" or self._subscription is None:
            raise invalid("sleep_assist_pro_control_unavailable")
        await self._send(self._live(), frame, self._coordinator.cancel_command, on_start=on_start)

    async def _read_sleep_configuration(self, link: _Link, token: object) -> codec.SleepConfiguration:
        if self._sleep_configuration is None:
            try:
                async with asyncio.timeout(_SLEEP_CONFIGURATION_WAIT_SECONDS):
                    await cancellable(
                        self._sleep_configuration_ready.wait(), self._coordinator.cancel_command,
                    )
            except TimeoutError as err:
                note_frame_skipped()
                raise invalid("sleep_assist_pro_sleep_configuration_unavailable") from err
            except asyncio.CancelledError:
                note_frame_skipped()
                raise
        self._check_subscription(link, token)
        if (configuration := self._sleep_configuration) is None:
            raise invalid("sleep_assist_pro_sleep_configuration_unavailable")
        return configuration

    async def apply_sleep_gain(self, gain: str, *, confirmed: bool = False) -> None:
        if not confirmed:
            raise invalid("confirmation_required", action="apply the bed's sleep sensing gain")
        link, token = self._p3_subscription()
        configuration = await self._read_sleep_configuration(link, token)
        if (current := configuration.selected_gain) is None:
            raise invalid("sleep_assist_pro_sleep_configuration_unavailable")
        frame = codec.sleep_gain(gain)
        if current != gain.lower():
            # Profile waits 100 ms after notification setup before it sends.
            cancel = self._coordinator.cancel_command
            await self._sleep_setting_delay(0.1, cancel)
            await self._write_sleep_configuration(link, token, configuration, frame)

    async def apply_bed_leave(self, queen: str, king: str, *, confirmed: bool = False) -> None:
        if not confirmed:
            raise invalid("confirmation_required", action="apply the bed's bed-exit settings")
        link, token = self._p3_subscription()
        frame = codec.bed_leave(queen, king)
        wanted = (queen.lower(), king.lower())
        if "0" * 16 in wanted:
            raise invalid("sleep_assist_pro_bed_exit_settings_empty")
        configuration = await self._read_sleep_configuration(link, token)
        current = (configuration.queen_leave, configuration.king_leave)
        if "0" * 16 in current:
            raise invalid("sleep_assist_pro_sleep_configuration_unavailable")
        if wanted != current:
            await self._write_sleep_configuration(link, token, configuration, frame)

    async def _write_sleep_configuration(
        self, link: _Link, token: object, configuration: codec.SleepConfiguration, frame: bytes
    ) -> None:
        def admit() -> None:
            self._check_subscription(link, token)
            if self._sleep_configuration != configuration:
                note_frame_skipped()
                raise invalid("sleep_assist_pro_sleep_configuration_unavailable")
            if not link.setting_fits(len(frame)):
                note_frame_skipped()
                raise invalid("sleep_assist_pro_setting_write_capacity", length=len(frame))

        def discard_report() -> None:
            self._sleep_configuration = None
            self._sleep_configuration_ready.clear()

        async def write(outbound: bytes) -> None:
            submitted = False

            def on_submit() -> None:
                nonlocal submitted
                discard_report()
                submitted = True

            try:
                if (backend := native_bluez_backend(link.client)) is not None:
                    # Bleak's BlueZ WriteValue loop normally retries InProgress.
                    await write_bluez_with_admission(
                        link.client, backend, link.write, outbound, response=link.response,
                        admit=lambda: self._check_subscription(link, token),
                        on_submit=on_submit, retry_in_progress=False, track_command_write=False,
                    )
                else:
                    on_submit()
                    await link.client.write_gatt_char(link.write, outbound, response=link.response)
                    note_write_not_counted()  # The enclosing writer records delivery.
            except BaseException:
                # A report delivered while this submission was pending may be stale.
                if (
                    submitted and self._link is link and self._subscription is token
                    and self.client is link.client
                ):
                    discard_report()
                raise

        async def send() -> None:
            # The complete setting is one characteristic write.
            async with asyncio.timeout(app.GATT_OPERATION_TIMEOUT_SECONDS):
                await self._write_gatt_with_retry(
                    link.write.uuid, frame, cancel_event=self._coordinator.cancel_command,
                    characteristic=link.write, expected_client=link.client, response=link.response,
                    before_write=admit, write_operation=write,
                )

        await settled(send())

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("sleep_assist_pro_control_unavailable")
        await self.run_action(control, duration_ms=duration_ms)

    def on_gesture_release(self) -> bool | None:
        if self.profile.route == "p5":
            return True
        return None

    async def run_action(self, action: str, *, duration_ms: int | None = None) -> None:
        if action not in self._allowed or not self.controller_button_available(f"sleep_assist_pro_{action}"):
            raise invalid("sleep_assist_pro_control_unavailable")
        link = self._live()
        firmware_subscription = self._p3_subscription()[1] if action in self.profile.firmware_gated else None
        event = self._coordinator.cancel_command
        route = self.profile.route
        legacy = self.profile.legacy
        named_preset = action in app.PRESETS
        position = named_preset or action in (
            "flat", "zero_g", "demonstration", "sleep_routine", "bed_in", "bed_out",
        )
        motion = action in self.held_control_options and not named_preset
        held = motion or (duration_ms is not None and duration_ms > app.PRESET_INTERVAL_MS)
        one_shot = action == "flat" or (named_preset and not held)
        start_delay = 0 if motion or action == "flat" else app.PRESET_INTERVAL_MS if named_preset else 400
        loop = asyncio.get_running_loop()
        pressed_at = loop.time()
        if start_delay:
            await cancellable(asyncio.sleep(start_delay / 1000), event)
        if legacy and route in ("p4", "p5") and not motion:
            self._require_subscription(link)

        attempted = previous_attempt = is_position_frame = False

        def check_firmware() -> None:
            if not self._extended_preset_layout or self._subscription is not firmware_subscription:
                note_frame_skipped()
                raise invalid("sleep_assist_pro_control_unavailable")

        def submitted() -> None:
            nonlocal attempted
            attempted = True

        def rejected() -> None:
            nonlocal attempted
            attempted = previous_attempt

        def started() -> None:
            submitted()
            if not held and is_position_frame:
                self._position_started()
            if action == "light_toggle":
                self._lamp = None
                self._lamp_reported.clear()
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(None))

        interval = self.profile.motion_interval_ms if motion else app.PRESET_INTERVAL_MS
        count = 1
        if held:
            count = self.leased_hold_refreshes(interval) or (
                (duration_ms - start_delay + interval - 1) // interval
                if duration_ms is not None
                else self._coordinator.motor_pulse_count
            )
        dispatched_at = loop.time()
        hold_until = pressed_at + duration_ms / 1000 if duration_ms is not None and held else None
        try:
            for index in range(count):
                tick = loop.time()
                if event.is_set() or (index and hold_until is not None and tick >= hold_until):
                    break
                epoch = int(time.time())
                frame = codec.key(route, app.WORDS[action], self.profile.device_id, epoch_seconds=epoch)
                neutral = codec.key(route, 0, self.profile.device_id, epoch_seconds=epoch)
                is_position_frame = position and frame != neutral
                if firmware_subscription is None:
                    written = await self._send(link, frame, event, on_start=started)
                else:
                    previous_attempt = attempted
                    written = await self._send_subscription_frame(
                        link, firmware_subscription, frame, event, track=True,
                        validate=check_firmware, on_submit=submitted, on_rejected=rejected,
                    )
                if written and motion:
                    self._position_ended()
                if held:
                    deadline = tick + interval / 1000
                    end = min(deadline, hold_until) if hold_until is not None else deadline
                    await cancellable(asyncio.sleep(max(0, end - loop.time())), event)
        except asyncio.CancelledError:
            context = current_command_context()
            task = asyncio.current_task()
            if (
                attempted and held and named_preset and route == "p5" and not legacy
                and context is not None
                and context.cancel_reason in (CommandOutcome.RELEASED, CommandOutcome.EXPIRED)
                and (task is None or not task.cancelling())
            ):
                # Up/expiry ends refresh. A later STOP can still cancel its status inquiry.
                await self._query_status(
                    link, delay_ms=800, cancel=self._hold_interrupted(), optional=True,
                )
            raise
        finally:
            if attempted and motion and not (legacy and route == "p5"):
                await self._release(link, 800, subscribed=route != "p4", motor=True)
            elif attempted and held and route in ("p1", "p2", "p3"):
                released_at = loop.time()
                await settled(attempt_all((
                    lambda: self._release(link, 800),
                    lambda: self._release(link, self._remaining_delay(released_at, 1300)),
                )))
            elif attempted and not held:
                if firmware_subscription is not None and is_position_frame:
                    self._position_started()
                if one_shot and (route == "p3" or route == "p1" and not legacy):
                    await self._release(
                        link, self._remaining_delay(dispatched_at, 800), subscribed=route == "p3",
                    )
                elif not one_shot and route in ("p1", "p3", "p4"):
                    await self._release(link, self._remaining_delay(pressed_at, 1300), subscribed=True)

        if not attempted or motion:
            return
        if held:
            if route == "p5" and not legacy:
                await self._query_status(link, delay_ms=800, optional=True)
            return
        if one_shot:
            if route == "p2" and not legacy:
                await self._query_status(
                    link, delay_ms=self._remaining_delay(dispatched_at, 800), subscribed=False,
                )
            elif route == "p5" and not legacy:
                await self._query_status(
                    link, delay_ms=self._remaining_delay(dispatched_at, 1200), optional=True,
                )
        else:
            if route == "p2" or route == "p5" and not legacy:
                await self._query_status(
                    link, delay_ms=self._remaining_delay(pressed_at, 1300), optional=route == "p5",
                )
            if route == "p3" or route in ("p4", "p5") and not legacy:
                await self._query_status(
                    link, delay_ms=self._remaining_delay(pressed_at, 1500 if legacy else 2500),
                    optional=route == "p5",
                )

    @staticmethod
    def _remaining_delay(since: float, delay_ms: int) -> int:
        return max(0, delay_ms - round((asyncio.get_running_loop().time() - since) * 1000))

    async def stop_all(self) -> None:
        if not self._position_may_run and (context := current_command_context()) is not None:
            for preempted in context.preempted_contexts:
                if preempted.cleanup_stop_sent:
                    preempted.cleanup_stop_sent = False
                    return
        link = self._live()
        route = self.profile.route
        if route == "p5":
            if self.profile.legacy:
                return
            self._require_subscription(link)
            stop = codec.release(route, self.profile.device_id, epoch_seconds=int(time.time()))
            await self._send(link, stop, asyncio.Event())
            return

        async def tap() -> None:
            frame = codec.key(
                route, app.WORDS["head_up"], self.profile.device_id, epoch_seconds=int(time.time()),
            )
            await self._send(link, frame, asyncio.Event())

        await self._press_then_stop(
            tap,
            lambda: self._release(link, 0, subscribed=route != "p4", track=True),
            repeat=True,
            interval_s=app.PRESET_INTERVAL_MS / 1000,
        )

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all
    move_tilt_stop = move_lumbar_stop = stop_all

    async def move_head_up(self) -> None:
        await self.run_action("head_up")

    async def move_head_down(self) -> None:
        await self.run_action("head_down")

    move_back_up = move_head_up
    move_back_down = move_head_down

    async def move_feet_up(self) -> None:
        await self.run_action("feet_up")

    async def move_feet_down(self) -> None:
        await self.run_action("feet_down")

    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    async def move_tilt_up(self) -> None:
        await self.run_action("tilt_up")

    async def move_tilt_down(self) -> None:
        await self.run_action("tilt_down")

    async def move_lumbar_up(self) -> None:
        await self.run_action("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self.run_action("lumbar_down")

    async def preset_flat(self) -> None:
        await self.run_action("flat")

    async def preset_zero_g(self) -> None:
        await self.run_action("zero_g")

    async def preset_memory(self, memory_num: int) -> None:
        raise invalid("sleep_assist_pro_control_unavailable")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("sleep_assist_pro_control_unavailable")

    async def lights_toggle(self) -> None:
        await self.run_action("light_toggle")

    async def _reported_lamp(self, link: _Link) -> bool:
        if self._lamp is None:
            await self.async_refresh_diagnostics()
            try:
                async with asyncio.timeout(2):
                    await cancellable(self._lamp_reported.wait(), self._coordinator.cancel_command)
            except TimeoutError as err:
                raise invalid("light_state_unknown") from err
            self._live(link)
        if self._lamp is None:
            raise invalid("light_state_unknown")
        return self._lamp

    async def _toggle_light_to(self, on: bool) -> None:
        if not self.supports_light_state_feedback:
            raise invalid("sleep_assist_pro_control_unavailable")
        link = self._live()
        if await self._reported_lamp(link) is not on:
            await self.lights_toggle()

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if not self.supports_light_color_control or any(
            not 0 <= channel <= 255 for channel in rgb_color
        ):
            raise invalid("sleep_assist_pro_control_unavailable")
        await self._send_rgb(rgb_color, self._rgb_level)

    async def set_rgb_intensity(self, value: str) -> None:
        if not self.supports_light_color_control or value not in _RGB_LEVELS:
            raise invalid("sleep_assist_pro_control_unavailable")
        if self._rgb_color is None:
            raise invalid("sleep_assist_pro_color_unknown")
        await self._send_rgb(self._rgb_color, value)

    async def _send_rgb(self, color: tuple[int, int, int], level: str) -> None:
        link = self._live()
        if not await self._reported_lamp(link):
            raise invalid("sleep_assist_pro_light_off")
        frame = (
            sleep_assistant.rgb_channels(*color, _RGB_LEVELS[level])
            if self.profile.route == "p3"
            else keeson.rgb(sleep_assistant.scaled_rgb(color, _RGB_LEVELS[level]))
        )
        with self.sent_state(UNDER_BED_LIGHTS_RGB(color), RGB_LEVEL(level)):
            if await self._send(link, frame, self._coordinator.cancel_command):
                self._live(link)
                self._rgb_color = color
                self._rgb_level = level

    def _validate_light_level(self, level: int) -> None:
        if (
            not self.supports_light_level_control
            or not self.light_level_min <= level <= self.light_level_max
        ):
            raise invalid("sleep_assist_pro_control_unavailable")

    async def set_light_color_with_level(self, rgb_color: tuple[int, int, int], level: int) -> None:
        self._validate_light_level(level)
        await super().set_light_color_with_level(rgb_color, level)

    async def set_light_level(self, level: int) -> None:
        self._validate_light_level(level)
        link = self._live()
        if not await self._reported_lamp(link):
            raise invalid("sleep_assist_pro_light_off")
        with self.sent_state(LIGHT_LEVEL(level)):
            sent = await self._send(
                link, sleep_assistant.light(level, query=False), self._coordinator.cancel_command
            )
        if sent:
            await self._release(link, 200, subscribed=True)


async def build_controller(ctx: BuildContext) -> SleepAssistProController:
    return SleepAssistProController(ctx.coordinator, app.selected(ctx.data))
