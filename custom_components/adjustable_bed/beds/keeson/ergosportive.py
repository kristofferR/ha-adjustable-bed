"""ErgoSportive's explicitly selected direct BLE subset over the AA codec."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorStateClass
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...app_session import app_session
from ...card import CARD_LIGHTING, CARD_MASSAGE_TIMER
from ...codec import ergosportive_settings as settings
from ...codec import sleep_assistant as codec
from ...codec.sleep_assist_pro import (
    MCU_CAPACITY_QUERY,
    AlarmRecord,
    alarm_record,
    anti_snore_settings,
    mcu_capacity_marker,
)
from ...command_scheduler import copy_context_without_command, current_command_context
from ...const import VARIANT_AUTO
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import ergosportive as app
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON
from ..base import BedController, ProfileExecution, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, massage_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    massage_timer_sensor_spec,
    sleep_flag_binary_sensor_spec,
    sleep_rate_sensor_spec,
)
from ..running_position import RunningPosition
from .clock_reply import queue_clock_reply

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

HEART: Final = StateKey[int | None]("ergosportive_heart_rate")
BREATHING: Final = StateKey[int | None]("ergosportive_breathing_rate")
PRESENCE: Final = StateKey[bool | None]("ergosportive_presence")
TWITCH: Final = StateKey[int | None]("ergosportive_twitch")
BRIGHTNESS: Final = StateKey[int | None]("ergosportive_brightness")
SNORE_LEVEL: Final = StateKey[str | None]("ergosportive_anti_snore_level")
SNORE_ANGLE: Final = StateKey[int | None]("ergosportive_anti_snore_angle")
STORAGE: Final = StateKey[bool | None]("ergosportive_storage")
DIAGNOSIS_KEYS: Final = {
    component: StateKey[bool | None](f"ergosportive_{component}_connected")
    for component in ("head_motor", "foot_motor", "head_massage", "foot_massage")
}


@dataclass(frozen=True, slots=True)
class SensorKeys:
    heart: StateKey[int | None]
    breathing: StateKey[int | None]
    presence: StateKey[bool | None]
    movement: StateKey[int | None]


SENSOR_KEYS: Final[dict[app.SensorSide, SensorKeys]] = {
    None: SensorKeys(HEART, BREATHING, PRESENCE, TWITCH),
    **{
        side: SensorKeys(
            StateKey[int | None](f"{HEART}_{side}"),
            StateKey[int | None](f"{BREATHING}_{side}"),
            StateKey[bool | None](f"{PRESENCE}_{side}"),
            StateKey[int | None](f"{TWITCH}_{side}"),
        )
        for side in ("left", "right")
    },
}


@dataclass(slots=True)
class _Stored:
    """What the app keeps in its preferences for the address, across connections."""

    control_box: tuple[str, int] | None = None
    bluetooth: str | None = None
    mcu: str | None = None


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    response: bool


def select_link(client: BleakClient) -> Link:
    """Validate exactly the audited UART tuple in setup and runtime."""
    for service in client.services:
        if service.uuid.lower() != codec.SERVICE:
            continue
        write, notify = (
            service.get_characteristic(codec.WRITE),
            service.get_characteristic(codec.NOTIFY),
        )
        if (
            write is not None
            and notify is not None
            and "notify" in notify.properties
            and {"write", "write-without-response"}.intersection(write.properties)
        ):
            return Link(client, write, notify, "write" in write.properties)
    raise BedNotConnectedError("ergosportive_gatt")


def _action(name: str) -> MotorCommandCallable:
    async def run(controller: BedController) -> None:
        await require_controller(controller, ErgoSportiveController).run_action(name)

    return run


async def _confirm_diagnosis(_controller: BedController) -> None:
    raise invalid("confirmation_required", action="run the bed self-check")


class ErgoSportiveController(ProfileExecution[app.Profile], RunningPosition):
    """No companion-app session, implicit model selection or cross-app gates."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._address = coordinator.address.upper()
        self._link: Link | None = None
        self._subscription: object | None = None
        self._subscription_ready = False
        self._clock_reply: asyncio.Task[None] | None = None
        self._sensors = {
            side: codec.ErgoSportiveSensor() for side, _ in profile.sensor_layout.channels
        }
        self._versions: dict[str, str | None] = {}
        self._firmware: tuple[str, str] | None = None
        # When the last massage report arrived, and the last reported head and foot levels.
        self._massage_report_at: float | None = None
        self._massage_levels = (0, 0)
        self._firmware_received = asyncio.Event()
        self._settings_clock_until = 0.0
        self._clock_on_snore_level = False
        self._angle_received = asyncio.Event()
        self._angle_layout = "single"
        self._storage_type: int | None = None
        self._storage_received = asyncio.Event()
        self._diagnosis: settings.Diagnosis | None = None
        self._control_box: tuple[str, int] | None = None
        self._box_versions = 0
        self._stored = app_session(
            coordinator.hass, coordinator.address, ("ergosportive_preferences",), _Stored
        )
        self._remote_status: dict[str, object] = {}
        self._alarm_reports: list[AlarmRecord | None] = []
        self._brightness_pending = False

    @property
    def requires_persistent_connection(self) -> bool:
        # The app's sleep page holds the link while it shows live readings.
        return super().requires_persistent_connection or bool(self.profile.sensor_layout.channels)

    @property
    def requests_connection_recovery(self) -> bool:
        # Without recovery a dropped link ends the live readings until the next command.
        return bool(self.profile.sensor_layout.channels)

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    def _live(self, expected: Link | None = None, *, cleanup: bool = False) -> Link:
        link = self._link
        if (
            link is None
            or expected is not None
            and link is not expected
            or link.client is not self.client
            or not link.client.is_connected
            or self._coordinator.controller is not self
            or self._coordinator.address.upper() != self._address
        ):
            raise BedNotConnectedError("ergosportive_session")
        if cleanup:
            return link
        try:
            selected = app.selected(self._coordinator.entry.data)
        except ValueError as err:
            raise BedNotConnectedError("ergosportive_session") from err
        if selected != self.profile:
            raise BedNotConnectedError("ergosportive_session")
        return link

    def _owns_link(self, link: Link, token: object | None) -> bool:
        try:
            self._live(link, cleanup=True)
        except ConnectionError:
            return False
        return token is not None and self._subscription is token and self._subscription_ready

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError("ergosportive_session")
        self._link = select_link(client)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if self._subscription is not None:
            return
        token = self._subscription = object()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._subscription is not token or sender.handle != link.notify.handle:
                return
            try:
                self._live(link)
            except ConnectionError:
                return
            packet = bytes(data)
            # Live sleep samples are health data: logs keep only their length.
            self.forward_raw_notification(
                link.notify.uuid, packet, log_payload=not codec.private_notification(packet)
            )
            for frame in codec.split_notifications(packet):
                self._receive_sleep_sample(frame)
                self._receive_remote(frame)
                time_request = bool(frame) and frame[0] == 0x88
                pending = asyncio.get_running_loop().time() < self._settings_clock_until
                remote_clock = len(frame) == 11 and time_request and not pending
                settings_clock = pending and (
                    time_request or self._clock_on_snore_level and anti_snore_settings(frame) is not None
                )
                if settings_clock:
                    self._settings_clock_until = 0.0
                if (remote_clock or settings_clock) and (
                    self._clock_reply is None or self._clock_reply.done()
                ):
                    def current() -> bool:
                        return self._owns_link(link, token)

                    async def reply(controller: BedController, *, release: bool = remote_clock) -> None:
                        if controller is self and current():
                            await self._send_clock(link, token, track=False, remote_release=release)

                    self._clock_reply = queue_clock_reply(self._coordinator, current, reply)

        try:
            await link.client.start_notify(link.notify, receive)
            self._live(link)
            if self._subscription is token:
                self._subscription_ready = True
        except BaseException:
            if self._subscription is token:
                self._subscription = None
            raise

    async def async_after_connect(self, session: ControllerSession) -> None:
        if self.profile.key != VARIANT_AUTO or self._release_firmware_known:
            return
        # My Bed reads the version with this query after connecting. A movement that opened
        # the link waits until the question is out, not for the answer.
        query = asyncio.create_task(
            self._send(
                self._live(), codec.ANTI_SNORE_QUERY, asyncio.Event(),
                subscription=self._subscription, track=False,
            ),
            context=copy_context_without_command(),
        )
        try:
            await query
        except (BleakError, ConnectionError, TimeoutError):
            _LOGGER.debug("Could not ask for the firmware version", exc_info=True)

    @property
    def _release_firmware_known(self) -> bool:
        return self._stored.bluetooth is not None and self._stored.mcu is not None

    async def stop_notify(self) -> None:
        link, subscribed = self._link, self._subscription is not None
        self._subscription = None
        self._subscription_ready = False
        self.invalidate_diagnostics()
        if (
            link is not None
            and subscribed
            and link.client is self.client
            and link.client.is_connected
        ):
            await link.client.stop_notify(link.notify)

    def _receive_sleep_sample(self, frame: bytes) -> None:
        layout = self.profile.sensor_layout
        for side, tag in layout.channels:
            if tag is not None and (len(frame) < 16 or frame[15] != tag):
                continue
            sample = self._sensors[side]
            if sample.feed(frame, new_dsp=layout.new_dsp, single=len(layout.channels) == 1):
                keys = SENSOR_KEYS[side]
                self.forward_controller_state_updates(
                    keys.heart(sample.heart),
                    keys.breathing(sample.respiration),
                    keys.presence(sample.presence),
                    keys.movement(sample.twitch),
                )

    def invalidate_diagnostics(self) -> None:
        self._sensors = {side: codec.ErgoSportiveSensor() for side in self._sensors}
        self._versions.clear()
        self._firmware_received.set()
        self._angle_received.set()
        self._storage_received.set()
        self._storage_type = None
        self._settings_clock_until = 0.0
        self._clock_on_snore_level = False
        self._clock_reply = None
        self._control_box = None
        self._box_versions = 0
        self._remote_status.clear()
        self._alarm_reports.clear()
        self._massage_report_at = None
        self._massage_levels = (0, 0)
        self._brightness_pending = False
        self._diagnosis = None
        self.forward_controller_state_updates(
            BRIGHTNESS(None), UNDER_BED_LIGHTS_ON(None), MASSAGE_TIMER_MINUTES(None),
            SNORE_LEVEL(None), SNORE_ANGLE(None), STORAGE(None),
            *(key(None) for key in DIAGNOSIS_KEYS.values()),
            *(key(None) for side in self._sensors for key in (
                SENSOR_KEYS[side].heart, SENSOR_KEYS[side].breathing,
                SENSOR_KEYS[side].presence, SENSOR_KEYS[side].movement,
            )),
        )

    @property
    def _secondary_release(self) -> bool:
        if self.profile.key != VARIANT_AUTO:
            return self.profile.secondary_release
        bt, mcu = self._stored.bluetooth, self._stored.mcu
        return bt is not None and mcu is not None and float(bt) >= 2.21 and float(mcu) >= 2.09

    @property
    def _hardware_218(self) -> bool:
        return self._alarm_edition is app.AlarmEdition.FADE

    @property
    def _kept_hardware_218(self) -> bool:
        """The app's Hardware218 check, from the firmware versions it keeps."""
        bluetooth, mcu = self._stored.bluetooth, self._stored.mcu
        if bluetooth is None and mcu is None:
            return self.profile.secondary_release
        default = app.KEPT_VERSION_DEFAULT
        return app.alarm_edition(bluetooth or default, mcu or default) is app.AlarmEdition.FADE

    @property
    def _newer_control_box(self) -> bool:
        """The app's check of the control box report it keeps."""
        box, version = self._stored.control_box or ("", 0)
        return (box.lower().startswith("smart_") and version >= 113) or (
            box.lower().startswith("gm_dfu") and version >= 130
        )

    def _receive_remote(self, frame: bytes) -> None:
        if 11 <= len(frame) < 25 and frame[0] == 0x8B:
            raw = frame.hex()
            self._versions = {
                name: codec.version_fields(raw, kind)
                for name, kind in (("bt", 1), ("mcu", 2), ("dsp", 3))
            }
            bt, mcu = self._versions["bt"], self._versions["mcu"]
            if bt is not None and mcu is not None:
                self._firmware = (bt, mcu)
                # The app keeps each version whose major byte is set.
                if frame[3]:
                    self._stored.bluetooth = bt
                if frame[9]:
                    self._stored.mcu = mcu
                self._firmware_received.set()
        if (anti_snore := anti_snore_settings(frame)) is not None:
            self._remote_status["anti_snore"] = asdict(anti_snore)
            self.forward_controller_state_updates(SNORE_LEVEL(anti_snore.sensitivity))
        if len(frame) >= 6 and frame[2:4] == b"\x06\x87":
            self._angle_received.set()
            self.forward_controller_state_updates(SNORE_ANGLE(settings.angle(frame, self._angle_layout)))
        if len(frame) == 7 and frame[0] == 0x90 and frame[5] in range(4):
            self._storage_type = frame[5]
            self._storage_received.set()
            self.forward_controller_state_updates(STORAGE(frame[5] != 0))
        if (diagnosis := settings.diagnosis(frame)) is not None:
            self._diagnosis = diagnosis
            self.forward_controller_state_updates(
                *(key(value) for key, value in zip(
                    DIAGNOSIS_KEYS.values(),
                    (diagnosis.head_motor, diagnosis.foot_motor,
                     diagnosis.head_massage, diagnosis.foot_massage),
                    strict=True,
                ))
            )
        if (report := codec.ergosportive_control_box(frame)) is not None:
            name, version = report
            kept_name, kept_version = self._stored.control_box or ("", 0)
            if name is not None:
                kept_name = name
            if version is not None:
                # The link's first version replaces the kept one; later it takes
                # a lower version, or any after a zero.
                self._box_versions += 1
                if self._box_versions == 1 or not kept_version or version < kept_version:
                    kept_version = version
            self._stored.control_box = self._control_box = (kept_name, kept_version)
        if (capacity := mcu_capacity_marker(frame)) is not None:
            self._remote_status["capacity_marker"] = capacity
        if len(frame) == 11 and frame[0] == 0x88:
            self._remote_status["clock_requested"] = True
        if len(frame) == 23 and frame[2:4] == b"\x10\x9c":
            self._remote_status["one_key_reply"] = (frame[17] >> 4, frame[17] & 15)
        if len(frame) == 10 and frame[0] == 0x83:
            record = alarm_record(frame)
            self._alarm_reports.append(record if record is not None and record.action_code else None)
            if len(self._alarm_reports) == 6:
                records = [asdict(alarm) if alarm is not None else None for alarm in self._alarm_reports]
                self._remote_status["alarms"] = records[:5]
                self._remote_status["flat_alarm"] = records[5]
                self._alarm_reports.clear()
        newer_box = self._newer_control_box
        hardware_218 = self._hardware_218
        # The app tracks running massage from the reports it keeps.
        tracked = self._kept_hardware_218 and newer_box
        massage_report = frame[:2] == b"\xdd\xee" and len(frame) > 3 and frame[3] == 1
        if massage_report and tracked:
            # Any such report marks massage as running; only the long one carries levels.
            self._massage_report_at = asyncio.get_running_loop().time()
        if len(frame) == 22 and massage_report and tracked:
            ticks = int.from_bytes(frame[11:15], "little")
            self._remote_status["massage"] = {
                "head_level": frame[8], "foot_level": frame[9],
                "reported_minutes": (ticks if ticks <= 0x7FFFFFFF else 0) // 6000,
            }
            self._massage_levels = (frame[8], frame[9])
        feedback = codec.ergosportive_feedback(frame, hardware_218=hardware_218)
        if feedback.lamp is not None and self.profile.controls & {"lamp", "brightness"}:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(feedback.lamp))
        if feedback.timer_minutes is not None and "massage_timer" in self.profile.controls:
            self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(feedback.timer_minutes))
        if feedback.brightness is not None and self._brightness_pending:
            self._brightness_pending = False
            if 1 <= feedback.brightness <= app.BRIGHTNESS_MAX:
                self.forward_controller_state_updates(BRIGHTNESS(feedback.brightness))

    def on_disconnect(self) -> None:
        self._link, self._subscription = None, None
        self._subscription_ready = False
        self.invalidate_diagnostics()

    async def _send(
        self,
        link: Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        subscription: object | None,
        cleanup: bool = False,
        on_start: Callable[[], None] | None = None,
        deadline: float | None = None,
        track: bool = True,
    ) -> None:
        token = subscription
        context = current_command_context()
        caller = asyncio.current_task()
        written = False

        def delivered() -> None:
            nonlocal written
            written = True

        def admit(first_chunk: bool) -> None:
            self._live(link, cleanup=cleanup)
            if token is None or self._subscription is not token or not self._subscription_ready:
                raise BedNotConnectedError("ergosportive_subscription")
            if not cleanup and (
                cancel.is_set()
                or deadline is not None
                and asyncio.get_running_loop().time() >= deadline
                or caller is not None
                and caller.cancelling()
                or context is not None
                and (
                    not context.active
                    or context.caller_is_cancelling is not None
                    and context.caller_is_cancelling()
                    or context.hold_deadline is not None
                    and asyncio.get_running_loop().time() >= context.hold_deadline
                )
            ):
                raise asyncio.CancelledError
            if first_chunk and on_start is not None:
                on_start()

        async def send() -> None:
            nonlocal written
            limit = link.write.max_write_without_response_size if not link.response else len(frame)
            if not isinstance(limit, int) or limit < 1:
                limit = 20
            for offset in range(0, len(frame), limit):
                written = False
                await self._write_gatt_with_retry(
                    link.write.uuid,
                    frame[offset : offset + limit],
                    cancel_event=cancel,
                    characteristic=link.write,
                    expected_client=link.client,
                    response=link.response,
                    before_write=partial(admit, offset == 0),
                    on_write=delivered,
                    track_command_write=track and not cleanup,
                )
                if not written:
                    return

        await settled(send())
        if not written:
            raise asyncio.CancelledError

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # The caller owns protocol cleanup; arbitrary public raw frames are not exposed.
        link = self._live()
        cancel = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        token = self._subscription
        for index in range(repeat_count):
            await self._send(link, command, cancel, subscription=token)
            if index + 1 < repeat_count:
                await cancellable(asyncio.sleep(repeat_delay_ms / 1000), cancel)

    async def _release(
        self, link: Link, subscription: object | None, *,
        delay_ms: int = app.RELEASE_MS, secondary: bool = True,
    ) -> None:
        token = subscription

        async def cleanup() -> None:
            try:
                self._live(link, cleanup=True)
                if token is None or self._subscription is not token:
                    return
            except ConnectionError:
                return
            origin = asyncio.get_running_loop().time()
            await asyncio.sleep(delay_ms / 1000)
            if self._subscription is not token:
                return
            try:
                await self._send(
                    link, codec.instruction(0), asyncio.Event(), subscription=token, cleanup=True
                )
            finally:
                # The app schedules this independently at 800 ms. A slow/failed
                # neutral write must neither overlap it nor shift its deadline.
                if (
                    secondary
                    and self._secondary_release
                    and self._subscription is token
                ):
                    await asyncio.sleep(
                        max(0, origin + app.SECONDARY_MS / 1000 - asyncio.get_running_loop().time())
                    )
                    if self._subscription is token:
                        await self._send(
                            link,
                            codec.ergosportive_secondary_release(),
                            asyncio.Event(),
                            subscription=token,
                            cleanup=True,
                        )
            if (
                self._subscription is token
                and self._link is link
                and (context := current_command_context()) is not None
            ):
                context.cleanup_stop_sent = True

        await settled(cleanup())

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            f"{axis}_{d}"
            for axis in ("head", "feet", "tilt")
            if axis in self.profile.controls
            for d in ("up", "down")
        ) + tuple(name for name in app.MEMORY_CONTROLS if name in self.profile.controls)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in self.held_control_options
            or type(duration_ms) is not int
            or not 100 <= duration_ms <= 30000
        ):
            raise invalid("ergosportive_control")

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    async def async_validate_linked_readiness(self) -> None:
        self._live()
        if self._subscription is None:
            raise BedNotConnectedError("ergosportive_subscription")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        await self.run_action(control, duration_ms=duration_ms)

    async def run_action(self, action: str, *, duration_ms: int | None = None) -> None:
        memory = action in app.MEMORY_CONTROLS
        declared_hold = action in self.held_control_options
        if action not in app.WORDS or not (declared_hold or action in self.profile.controls):
            raise invalid("ergosportive_control")
        memory_hold = memory and duration_ms is not None and duration_ms > app.MEMORY_DECISION_MS
        held = memory_hold or (declared_hold and not memory)
        refresh_ms = app.MEMORY_REFRESH_MS if memory_hold else app.REFRESH_MS
        link = self._live()
        cancel = self._coordinator.cancel_command
        token = self._subscription
        attempted = False

        def dispatched() -> None:
            nonlocal attempted
            attempted = True
            if not held and (memory or action in ("flat", "zero_g")):
                self._position_started()

        count = 1
        refreshes = self.leased_hold_refreshes(refresh_ms) if held else None
        if held:
            count = refreshes or (
                -(-duration_ms // refresh_ms)
                if duration_ms is not None
                else self._coordinator.motor_pulse_count
            )
        next_tick = asyncio.get_running_loop().time()
        end = (
            next_tick + duration_ms / 1000
            if held and duration_ms is not None and not refreshes
            else None
        )
        try:
            if memory_hold:
                # The card leases after its tap/hold decision. A finite call
                # owns the entire gesture and includes that decision interval.
                delay_ms = app.MEMORY_FIRST_MS - (app.MEMORY_DECISION_MS if refreshes else 0)
                next_tick += delay_ms / 1000
                first_tick = min(next_tick, end) if end is not None else next_tick
                await cancellable(
                    asyncio.sleep(max(0, first_tick - asyncio.get_running_loop().time())),
                    cancel,
                )
            for _ in range(count):
                if end is not None and asyncio.get_running_loop().time() >= end:
                    break
                await self._send(
                    link,
                    codec.instruction(app.WORDS[action]),
                    cancel,
                    subscription=token,
                    on_start=dispatched,
                    deadline=end,
                )
                if held and not memory:
                    self._position_ended()
                if held:
                    next_tick += refresh_ms / 1000
                    await cancellable(
                        asyncio.sleep(
                            max(0, min(next_tick, end) - asyncio.get_running_loop().time())
                            if end is not None
                            else max(0, next_tick - asyncio.get_running_loop().time())
                        ),
                        cancel,
                    )
        finally:
            if attempted:
                await self._release(link, token, secondary=not memory_hold)

    async def _run_steps(
        self, steps: tuple[tuple[int, bytes], ...], *, position_frame: bytes | None = None,
    ) -> None:
        """Send frames at their times after the press, like the app's posted handlers.

        Once a frame that moves or starts something is attempted, an interrupted
        sequence still sends its outstanding release frames on its original link.
        """
        link = self._live()
        cancel = self._coordinator.cancel_command
        token = self._subscription
        releases = (codec.instruction(0), codec.ergosportive_secondary_release())
        start = asyncio.get_running_loop().time()
        owed: list[bytes] = []
        ordered = sorted(steps, key=lambda step: step[0])
        try:
            for index, (at_ms, frame) in enumerate(ordered):
                wait = start + at_ms / 1000 - asyncio.get_running_loop().time()
                if wait > 0:
                    await cancellable(asyncio.sleep(wait), cancel)
                on_start = None
                if frame not in releases:
                    later = [step for _, step in ordered[index + 1:] if step in releases]

                    def admitted(later: list[bytes] = later, sent: bytes = frame) -> None:
                        # Owed only once the activating frame actually goes out.
                        owed.extend(release for release in later if release not in owed)
                        if sent == position_frame:
                            self._position_started()

                    on_start = admitted
                await self._send(link, frame, cancel, subscription=token, on_start=on_start)
                if frame in owed:
                    owed.remove(frame)
        except BaseException:
            if owed:
                await self._settle_releases(link, token, tuple(owed))
            raise

    async def _settle_releases(
        self, link: Link, token: object | None, frames: tuple[bytes, ...]
    ) -> None:
        """Send each owed release on its original link; a STOP is settled only by the full set."""

        async def cleanup() -> None:
            sent: set[bytes] = set()
            failure: BaseException | None = None
            for frame in frames:
                try:
                    self._live(link, cleanup=True)
                except ConnectionError:
                    break
                if token is None or self._subscription is not token:
                    break
                try:
                    await self._send(link, frame, asyncio.Event(), subscription=token, cleanup=True)
                except Exception as err:  # The remaining release still goes out.
                    failure = failure or err
                    continue
                sent.add(frame)
            stop = {codec.instruction(0)} | (
                {codec.ergosportive_secondary_release()} if self._secondary_release else set()
            )
            if (
                stop <= sent
                and self._subscription is token
                and self._link is link
                and (context := current_command_context()) is not None
            ):
                context.cleanup_stop_sent = True
            if failure is not None:
                raise failure

        await settled(cleanup())

    async def run_sequence(self, name: str) -> None:
        if name not in app.SEQUENCES or name not in self.profile.controls:
            raise invalid("ergosportive_control")
        hardware_221 = self._secondary_release
        frames = {"zero": codec.instruction(0)}
        if name == "little_swallow":
            frames["key"] = codec.instruction(app.LITTLE_SWALLOW)
            steps = [(at, frames[frame]) for at, frame in app.LITTLE_SWALLOW_STEPS]
            if hardware_221:
                steps.append((app.YOGA_221_MS, codec.ergosportive_yoga(*app.YOGA_221)))
        elif name in app.SOUNDWAVE_MASSAGES:
            frames["massage"] = codec.ergosportive_soundwave_massage(*app.SOUNDWAVE_MASSAGES[name])
            steps = [(at, frames[frame]) for at, frame in app.SOUNDWAVE_STEPS]
            if hardware_221:
                steps.append((app.SOUNDWAVE_221_MS, codec.ergosportive_secondary_release()))
        else:
            frames["one_key"] = codec.ergosportive_one_key(sleep=name == "one_key_sleep")
            steps = [(at, frames[frame]) for at, frame in app.ONE_KEY_STEPS]
            if hardware_221:
                steps.insert(0, (0, codec.ergosportive_yoga(*app.ONE_KEY_221)))
        await self._run_steps(tuple(steps), position_frame=frames.get("key"))

    def _massaging(self, zone: str) -> bool:
        """Whether the app would only send the timer: a recent report with this zone running."""
        at = self._massage_report_at
        if at is None:
            return False
        newer = float(self._stored.mcu or app.KEPT_VERSION_DEFAULT) > 2.09
        window = app.MASSAGE_REPORT_WINDOW_S[0 if newer else 1]
        if asyncio.get_running_loop().time() - at > window:
            return False
        head, foot = self._massage_levels
        # All zones restart unless both report a level.
        return {"head": head != 0, "feet": foot != 0, "all": head != 0 and foot != 0}[zone]

    def validate_massage_timer(self, zone: str, minutes: int) -> None:
        if (
            zone not in app.MASSAGE_TIMER_ZONES
            or app.MASSAGE_TIMER_ZONES[zone] not in self.profile.controls
            or minutes not in app.MASSAGE_TIMER_MINUTES
            or zone == "all" and not (self._kept_hardware_218 and self._newer_control_box)
        ):
            raise invalid("ergosportive_settings")

    async def set_zone_massage_timer(self, zone: str, minutes: int) -> None:
        """A long press on a massage zone: its 1 to 30 minute timer."""
        self.validate_massage_timer(zone, minutes)
        timer = codec.ergosportive_massage_timer(minutes)
        secondary = codec.ergosportive_secondary_release()
        hardware_221 = self._secondary_release
        if self._massaging(zone):
            steps = [(0, timer)]
            if hardware_221:
                steps.append((app.MASSAGE_TIMER_DIRECT_221_MS, secondary))
        else:
            # The zone's massage key with the app's own release, then the timer,
            # all timed from the press.
            key = codec.instruction(app.WORDS[app.MASSAGE_TIMER_ZONES[zone]])
            steps = [(0, key), (app.RELEASE_MS, codec.instruction(0))]
            steps += [(at, timer) for at in app.MASSAGE_TIMER_RESTART_MS]
            if hardware_221:
                steps += [(app.SECONDARY_MS, secondary), (app.MASSAGE_TIMER_RESTART_221_MS, secondary)]
        await self._run_steps(tuple(steps))

    async def stop_all(self) -> None:
        if not self._position_may_run and (context := current_command_context()) is not None:
            for previous in context.preempted_contexts:
                if previous.cleanup_stop_sent:
                    previous.cleanup_stop_sent = False
                    return
        link, token = self._live(), self._subscription
        frame = codec.instruction(app.WORDS["head_up"])
        await self._press_then_stop(
            lambda: self._send(link, frame, asyncio.Event(), subscription=token),
            lambda: self._release(link, token),
            repeat=True,
            interval_s=app.REFRESH_MS / 1000,
        )

    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = stop_all
    move_tilt_stop = stop_all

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

    async def preset_flat(self) -> None:
        await self.run_action("flat")

    async def preset_zero_g(self) -> None:
        await self.run_action("zero_g")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.run_action(app.MEMORY_CONTROLS[memory_num - 1])

    async def recall_memory(self, slot: int, *, hold_ms: int) -> None:
        self.validate_memory_recall(slot)
        await self.hold_control(app.MEMORY_CONTROLS[slot - 1], hold_ms)

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("ergosportive_memory_gesture_unresolved")

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._send_clock(self._live(), self._subscription, track=True)

    async def _send_clock(
        self, link: Link, token: object | None, *, track: bool, remote_release: bool = True,
    ) -> None:
        attempted = False
        release = remote_release and not self._hardware_218

        def dispatched() -> None:
            nonlocal attempted
            attempted = True

        try:
            await self._send(
                link, codec.local_clock(dt_util.now()), self._coordinator.cancel_command,
                subscription=token, on_start=dispatched, track=track,
            )
        finally:
            if attempted and release:
                await self._release(link, token, delay_ms=app.CLOCK_RELEASE_MS, secondary=False)

    async def refresh_report(self) -> None:
        """Run the app's read-only connection report schedule on demand."""
        link, token = self._live(), self._subscription
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        start = loop.time()
        self._alarm_reports.clear()
        for offset, frame in (
            (0.6, MCU_CAPACITY_QUERY), (1.0, MCU_CAPACITY_QUERY), (1.6, codec.ALARM_QUERY),
            (2.0, codec.storage_query()),
        ):
            await cancellable(asyncio.sleep(max(0, start + offset - loop.time())), cancel)
            await self._send(link, frame, cancel, subscription=token)

    @property
    def _alarm_edition(self) -> app.AlarmEdition | None:
        if self._firmware is not None:
            return app.alarm_edition(*self._firmware)
        if self.profile.secondary_release:
            return app.AlarmEdition.FADE
        return None

    @property
    def alarm_capability_requires_live(self) -> bool:
        return True

    async def _read_firmware(self) -> None:
        if self._firmware is not None or self.profile.secondary_release:
            return
        link, token = self._live(), self._subscription
        cancel = self._coordinator.cancel_command
        self._firmware_received.clear()
        try:
            await self._send(link, codec.ANTI_SNORE_QUERY, cancel, subscription=token, track=False)
            async with asyncio.timeout(1):
                await cancellable(self._firmware_received.wait(), cancel)
        except TimeoutError as err:
            raise invalid("ergosportive_firmware") from err
        self._live(link)
        if self._firmware is None:
            raise invalid("ergosportive_firmware")

    async def async_prepare_alarm_capability(self) -> None:
        await self._read_firmware()

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if (edition := self._alarm_edition) is None:
            return None
        return AlarmCapability(
            wake_actions=app.ALARM_POSITIONS[edition], weekdays=True, slots=5, requires_slot=True,
            light_effects=app.ALARM_LIGHT_EFFECTS[edition],
            light_durations=tuple(range(1, 61)) if edition is app.AlarmEdition.FADE else (),
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        capability = self.alarm_capability
        if capability is None or not 1 <= alarm.slot <= 5:
            raise invalid("ergosportive_alarm")
        if alarm.enabled and (
            alarm.wake_action not in capability.wake_actions
            or alarm.light_effect is not None and alarm.light_effect not in capability.light_effects
            or alarm.wake_action == "none" and alarm.light_effect is None
            or alarm.light_duration is not None
            and (
                alarm.light_effect not in ("fade_on", "fade_off")
                or alarm.light_duration not in capability.light_durations
            )
        ):
            raise invalid("ergosportive_alarm")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link, token = self._live(), self._subscription
        cancel = self._coordinator.cancel_command
        edition = self._alarm_edition
        assert edition is not None
        extended = edition != app.AlarmEdition.LEGACY
        frame = settings.clear_alarm(alarm.slot, extended=extended)
        if alarm.enabled:
            effects = app.ALARM_LIGHT_EFFECTS[edition]
            light = effects.index(alarm.light_effect) + 1 if alarm.light_effect else 0
            duration = (alarm.light_duration or app.ALARM_FADE_DEFAULT) if edition is app.AlarmEdition.FADE else 0
            frame = settings.alarm(
                alarm.slot, alarm.hour, alarm.minute, alarm.wake_action,
                sum(1 << ((day + 1) % 7) for day in alarm.weekdays),
                extended=extended, light=light, duration=duration,
            )

        def admit() -> None:
            if self._alarm_edition is not edition:
                raise invalid("bed_changed")
            self._expect_settings_clock()

        if alarm.enabled:
            await cancellable(asyncio.sleep(0.2), cancel)
        await self._send(link, frame, cancel, subscription=token, on_start=admit)

    async def set_timed_flat(self, minutes: int) -> None:
        await self._read_firmware()
        edition = self._alarm_edition
        extended = edition != app.AlarmEdition.LEGACY
        now = dt_util.now()
        when = datetime.fromtimestamp(now.timestamp() + 60 * minutes, now.tzinfo)
        frame = (
            settings.alarm(6, when.hour, when.minute, "flat", 0, extended=extended)
            if minutes else settings.clear_alarm(6, extended=extended)
        )
        await self.write_bed_settings((frame,))

    async def set_storage(self, enabled: bool, side: str) -> None:
        link, token = self._live(), self._subscription
        cancel = self._coordinator.cancel_command
        if side != "both":
            await self._read_firmware()
            self._live(link)
            if self._firmware is not None:
                bt, mcu = map(float, self._firmware)
                if not (bt >= 2.16 and mcu > 1.16):
                    side = "both"
        if side != "both" and self._storage_type is None:
            self._storage_received.clear()
            await self._send(link, codec.storage_query(), cancel, subscription=token, track=False)
            try:
                async with asyncio.timeout(1):
                    await cancellable(self._storage_received.wait(), cancel)
            except TimeoutError as err:
                raise invalid("ergosportive_storage_setting") from err
            self._live(link)
        storage_type = self._storage_type
        if side != "both" and storage_type is None:
            raise invalid("ergosportive_storage_setting")
        argument = settings.storage_argument(enabled, side, storage_type)
        if argument is None:
            return

        def started() -> None:
            if side != "both" and self._storage_type not in (None, storage_type):
                raise invalid("bed_changed")
            self._storage_type = None
            self.forward_controller_state_updates(STORAGE(None))

        await self._send(link, settings.storage(argument), cancel, subscription=token, on_start=started)

    async def write_bed_settings(
        self, frames: tuple[bytes, ...], *, delay: float = 0,
        angle_layout: str | None = None,
        expects_clock: bool = False,
    ) -> None:
        link, token = self._live(), self._subscription
        cancel = self._coordinator.cancel_command
        if angle_layout is not None:
            self._angle_layout = angle_layout

        for index, frame in enumerate(frames):
            if index and delay:
                await cancellable(asyncio.sleep(delay), cancel)
            await self._send(
                link, frame, cancel, subscription=token,
                on_start=self._expect_settings_clock if expects_clock and not index else None,
            )

    async def refresh_anti_snore(self, layout: str) -> None:
        link, token = self._live(), self._subscription
        cancel = self._coordinator.cancel_command
        self._angle_layout = layout
        self._angle_received.clear()
        await self._send(link, settings.ANTI_SNORE_ANGLE_QUERY, cancel, subscription=token)
        try:
            async with asyncio.timeout(4):
                await cancellable(self._angle_received.wait(), cancel)
        except TimeoutError:
            pass
        await self._send(
            link, codec.ANTI_SNORE_QUERY, cancel, subscription=token,
            on_start=partial(self._expect_settings_clock, on_snore_level=True),
        )

    def _expect_settings_clock(self, *, on_snore_level: bool = False) -> None:
        self._settings_clock_until = asyncio.get_running_loop().time() + 5
        self._clock_on_snore_level = on_snore_level

    async def run_diagnosis(self) -> None:
        self._diagnosis = None
        self.forward_controller_state_updates(*(key(None) for key in DIAGNOSIS_KEYS.values()))
        link, token = self._live(), self._subscription
        cancel = self._coordinator.cancel_command
        await self._send(link, settings.DIAGNOSIS, cancel, subscription=token)
        for interval in (0.3, 0.2, 0.2):
            await cancellable(asyncio.sleep(interval), cancel)
            await self._send(link, codec.instruction(0), cancel, subscription=token)

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.memory_slots_recalled_by_presets)

    @property
    def memory_slot_count(self) -> int:
        return max(self.memory_slots_recalled_by_presets, default=0)

    @property
    def memory_slots_recalled_by_presets(self) -> frozenset[int]:
        return frozenset(
            slot for slot, key in enumerate(app.MEMORY_CONTROLS, 1) if key in self.profile.controls
        )

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return memory_num in self.memory_slots_recalled_by_presets

    def supports_memory_recall_duration(self, slot: int) -> bool:
        return self.is_memory_slot_recallable(slot)

    @property
    def supports_preset_flat(self) -> bool:
        return "flat" in self.profile.controls

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.profile.controls

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.profile.controls & {"head", "feet", "tilt"})

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                label,
                _action(f"{wire}_up"),
                _action(f"{wire}_down"),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(
                    f"{wire}_up",
                    f"{wire}_down",
                    stop_scope="side",
                    press_is_native=True,
                    release_delay_ms=app.SECONDARY_MS
                    if self._secondary_release
                    else app.RELEASE_MS,
                ),
            )
            for axis, wire, label in (
                ("back", "head", "back"),
                ("legs", "feet", "legs"),
                ("tilt", "tilt", "head"),
            )
            if wire in self.profile.controls
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec] = []
        for name, label in app.ACTIONS.items():
            if name not in self.profile.controls:
                continue
            key = f"ergosportive_{name}"
            if name.startswith("massage_"):
                spec = massage_button(key, label, _action(name), scheduler_resource="*")
            else:
                spec = catalog_button(
                    key,
                    label,
                    _action(name),
                    scheduler_resource="*",
                    kind=Kind.LIGHT if name == "lamp" else Kind.PRESET,
                    hold=ControllerHoldSpec(
                        name, start_delay_ms=app.MEMORY_DECISION_MS, tap_before_hold=True,
                    )
                    if name in app.MEMORY_CONTROLS else None,
                )
                assert spec is not None
            buttons.append(spec)
        for name, label in app.SEQUENCES.items():
            if name in self.profile.controls:
                spec = catalog_button(
                    f"ergosportive_{name}", label,
                    lambda c, name=name: require_controller(c, ErgoSportiveController).run_sequence(name),
                    scheduler_resource="*",
                    kind=Kind.MASSAGE
                    if name == "one_key_recovery" or name in app.SOUNDWAVE_MASSAGES
                    else Kind.PRESET,
                )
                assert spec is not None
                buttons.append(spec)
        buttons.append(ControllerButtonSpec(
            "ergosportive_refresh_report", "Refresh bed report",
            lambda c: require_controller(c, ErgoSportiveController).refresh_report(),
            "mdi:refresh", diagnostic=True, inspection=True,
            translation_key="ergosportive_refresh_report",
        ))
        buttons.append(ControllerButtonSpec(
            "ergosportive_diagnosis", "Run bed self-check",
            _confirm_diagnosis,
            "mdi:stethoscope", diagnostic=True, cancel_movement=False,
            requires_confirmation=True, enforce_confirmation=True,
            confirmed_press_fn=lambda c: require_controller(c, ErgoSportiveController).run_diagnosis(),
            translation_key="ergosportive_diagnosis",
        ))
        return tuple(buttons)

    async def set_brightness(self, value: float) -> None:
        if (
            "brightness" not in self.profile.controls
            or not float(value).is_integer()
            or not 1 <= value <= app.BRIGHTNESS_MAX
        ):
            raise invalid("ergosportive_brightness")
        link = self._live()
        token = self._subscription
        attempted = False

        def dispatched() -> None:
            nonlocal attempted
            attempted = True
            self._brightness_pending = True

        try:
            with self.sent_state(
                BRIGHTNESS(int(value)),
                is_current=lambda: self._owns_link(link, token) and self._brightness_pending,
            ):
                await self._send(
                    link,
                    codec.light(int(value), False),
                    self._coordinator.cancel_command,
                    subscription=token,
                    on_start=dispatched,
                )
        finally:
            if attempted:
                await self._release(link, token, delay_ms=app.BRIGHTNESS_RELEASE_MS, secondary=False)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            (
                ControllerNumberSpec(
                    "ergosportive_brightness",
                    "ergosportive_brightness",
                    BRIGHTNESS,
                    1,
                    app.BRIGHTNESS_MAX,
                    1,
                    lambda c, v: require_controller(c, ErgoSportiveController).set_brightness(v),
                    assumed_state=True,
                    card=CARD_LIGHTING,
                ),
            )
            if "brightness" in self.profile.controls
            else ()
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        sleep_sensors = (
            ControllerStateSensorSpec(SNORE_LEVEL, SNORE_LEVEL, SNORE_LEVEL, "mdi:sleep"),
            ControllerStateSensorSpec(SNORE_ANGLE, SNORE_ANGLE, SNORE_ANGLE, "mdi:angle-acute", "°"),
            *(
                spec
                for side in self._sensors
                for keys in (SENSOR_KEYS[side],)
                for spec in (
                    sleep_rate_sensor_spec("heart_rate", keys.heart, keys.heart, side),
                    sleep_rate_sensor_spec("breathing_rate", keys.breathing, keys.breathing, side),
                    ControllerStateSensorSpec(
                        keys.movement,
                        keys.movement,
                        keys.movement,
                        "mdi:motion-sensor",
                        state_class=SensorStateClass.MEASUREMENT,
                        entity_registry_enabled_default=True,
                        entity_category=None,
                    ),
                )
            ),
        )
        if "massage_timer" not in self.profile.controls:
            return sleep_sensors
        return (*sleep_sensors, massage_timer_sensor_spec(
            "ergosportive_massage_timer", "massage_timer", MASSAGE_TIMER_MINUTES,
            card=CARD_MASSAGE_TIMER,
        ))

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        sleep_sensors = (
            ControllerStateBinarySensorSpec(STORAGE, STORAGE, STORAGE, "mdi:database"),
            *(ControllerStateBinarySensorSpec(
                key, key, key, None, device_class=BinarySensorDeviceClass.CONNECTIVITY,
            ) for key in DIAGNOSIS_KEYS.values()),
            *(
                sleep_flag_binary_sensor_spec("bed_presence", key, key, side)
                for side in self._sensors
                for key in (SENSOR_KEYS[side].presence,)
            ),
        )
        if not self.profile.controls & {"lamp", "brightness"}:
            return sleep_sensors
        return (*sleep_sensors, ControllerStateBinarySensorSpec(
            "ergosportive_lamp_state", "ergosportive_lamp", UNDER_BED_LIGHTS_ON,
            "mdi:lightbulb-outline", entity_registry_enabled_default=True, entity_category=None,
        ))

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app": "ErgoSportive 2.5.5",
            "source": "PARTIAL",
            "hardware": "UNVERIFIED",
            "selected_release": self.profile.key,
            "sensor_layout": self.profile.sensor,
            "controls": sorted(self.profile.controls),
            "versions": dict(self._versions),
            "self_diagnosis": asdict(self._diagnosis) if self._diagnosis is not None else None,
            "control_box_version": self._control_box[1] if self._control_box is not None else None,
            "remote_report": dict(self._remote_status),
            "automatic_firmware_model_selection": self.profile.key == VARIANT_AUTO,
        }


async def build_controller(ctx: BuildContext) -> ErgoSportiveController:
    return ErgoSportiveController(
        ctx.coordinator, app.selected({**ctx.data, "protocol_variant": ctx.variant})
    )
