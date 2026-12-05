"""ErgoSportive's explicitly selected direct BLE subset over the AA codec."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.components.sensor import SensorStateClass
from homeassistant.util import dt as dt_util

from ...card import CARD_LIGHTING, CARD_MASSAGE_TIMER
from ...codec import sleep_assistant as codec
from ...codec.sleep_assist_pro import MCU_CAPACITY_QUERY, alarm_record, mcu_capacity_marker
from ...command_scheduler import current_command_context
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
from .clock_reply import queue_clock_reply

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

HEART: Final = StateKey[int | None]("ergosportive_heart_rate")
BREATHING: Final = StateKey[int | None]("ergosportive_breathing_rate")
PRESENCE: Final = StateKey[bool | None]("ergosportive_presence")
TWITCH: Final = StateKey[int | None]("ergosportive_twitch")
BRIGHTNESS: Final = StateKey[int | None]("ergosportive_brightness")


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


class ErgoSportiveController(ProfileExecution[app.Profile], BedController):
    """No companion-app session, implicit model selection or cross-app gates."""

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._address = coordinator.address.upper()
        self._link: Link | None = None
        self._subscription: object | None = None
        self._clock_reply: asyncio.Task[None] | None = None
        self._sensors = {
            side: codec.ErgoSportiveSensor() for side, _ in profile.sensor_layout.channels
        }
        self._versions: dict[str, str | None] = {}
        self._control_box: tuple[str, int] | None = None
        self._remote_status: dict[str, object] = {}
        self._alarm_reports = 0
        self._brightness_pending = False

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
        return token is not None and self._subscription is token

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
            self.forward_raw_notification(link.notify.uuid, packet)
            for frame in codec.split_notifications(packet):
                self._receive_sleep_sample(frame)
                self._receive_remote(frame)
                if len(frame) == 11 and frame[0] == 0x88 and (
                    self._clock_reply is None or self._clock_reply.done()
                ):
                    def current() -> bool:
                        return self._owns_link(link, token)

                    async def reply(controller: BedController) -> None:
                        if controller is self and current():
                            await self._send_clock(link, token, track=False)

                    self._clock_reply = queue_clock_reply(self._coordinator, current, reply)

        try:
            await link.client.start_notify(link.notify, receive)
            self._live(link)
        except BaseException:
            if self._subscription is token:
                self._subscription = None
            raise

    async def stop_notify(self) -> None:
        link, subscribed = self._link, self._subscription is not None
        self._subscription = None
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
        self._clock_reply = None
        self._control_box = None
        self._remote_status.clear()
        self._alarm_reports = 0
        self._brightness_pending = False
        self.forward_controller_state_updates(
            BRIGHTNESS(None), UNDER_BED_LIGHTS_ON(None), MASSAGE_TIMER_MINUTES(None),
            *(key(None) for side in self._sensors for key in (
                SENSOR_KEYS[side].heart, SENSOR_KEYS[side].breathing,
                SENSOR_KEYS[side].presence, SENSOR_KEYS[side].movement,
            )),
        )

    @property
    def _hardware_218(self) -> bool:
        bt, mcu = self._versions.get("bt"), self._versions.get("mcu")
        return bt is not None and mcu is not None and float(bt) >= 2.18 and float(mcu) >= 2.05

    def _receive_remote(self, frame: bytes) -> None:
        if 11 <= len(frame) < 25 and frame[0] == 0x8B:
            raw = frame.hex()
            self._versions = {
                name: codec.version_fields(raw, kind)
                for name, kind in (("bt", 1), ("mcu", 2), ("dsp", 3))
            }
        if (current := codec.ergosportive_control_box(frame)) is not None:
            previous = self._control_box
            # The app stores the latest name and the lowest nonzero version.
            if previous is not None and previous[1] and (not current[1] or current[1] > previous[1]):
                current = (current[0], previous[1])
            self._control_box = current
        if (capacity := mcu_capacity_marker(frame)) is not None:
            self._remote_status["capacity_marker"] = capacity
        if len(frame) == 11 and frame[0] == 0x88:
            self._remote_status["clock_requested"] = True
        if len(frame) == 23 and frame[2:4] == b"\x10\x9c":
            self._remote_status["one_key_reply"] = (frame[17] >> 4, frame[17] & 15)
        if len(frame) == 10 and frame[0] == 0x83:
            self._alarm_reports = (self._alarm_reports + 1) % 6
            if not self._alarm_reports:
                record = alarm_record(frame)
                self._remote_status["flat_alarm"] = (
                    asdict(record) if record is not None and record.action_code else None
                )
        box, version = self._control_box or ("", 0)
        newer_box = (box.lower().startswith("smart_") and version >= 113) or (
            box.lower().startswith("gm_dfu") and version >= 130
        )
        hardware_218 = self._hardware_218
        if len(frame) == 22 and frame[:2] == b"\xdd\xee" and frame[3] == 1 and hardware_218 and newer_box:
            ticks = int.from_bytes(frame[11:15], "little")
            self._remote_status["massage"] = {
                "head_level": frame[8], "foot_level": frame[9],
                "reported_minutes": (ticks if ticks <= 0x7FFFFFFF else 0) // 6000,
            }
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

        def admit() -> None:
            self._live(link, cleanup=cleanup)
            if token is None or self._subscription is not token:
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
            if on_start is not None:
                on_start()

        async def send() -> None:
            await self._write_gatt_with_retry(
                link.write.uuid,
                frame,
                cancel_event=cancel,
                characteristic=link.write,
                expected_client=link.client,
                response=link.response,
                before_write=admit,
                on_write=delivered,
                track_command_write=track and not cleanup,
            )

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
                    and self.profile.secondary_release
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

    async def stop_all(self) -> None:
        if (context := current_command_context()) is not None:
            for previous in context.preempted_contexts:
                if previous.cleanup_stop_sent:
                    previous.cleanup_stop_sent = False
                    return
        await self._release(self._live(), self._subscription)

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

    async def _send_clock(self, link: Link, token: object | None, *, track: bool) -> None:
        attempted = False
        release = not self._hardware_218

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
        self._alarm_reports = 0
        for offset, frame in (
            (0.6, MCU_CAPACITY_QUERY), (1.0, MCU_CAPACITY_QUERY), (1.6, codec.ALARM_QUERY),
        ):
            await cancellable(asyncio.sleep(max(0, start + offset - loop.time())), cancel)
            await self._send(link, frame, cancel, subscription=token)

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
                    if self.profile.secondary_release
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
        buttons.append(ControllerButtonSpec(
            "ergosportive_refresh_report", "Refresh bed report",
            lambda c: require_controller(c, ErgoSportiveController).refresh_report(),
            "mdi:refresh", diagnostic=True, inspection=True,
            translation_key="ergosportive_refresh_report",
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
        sleep_sensors = tuple(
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
        )
        if "massage_timer" not in self.profile.controls:
            return sleep_sensors
        return (*sleep_sensors, massage_timer_sensor_spec(
            "ergosportive_massage_timer", "massage_timer", MASSAGE_TIMER_MINUTES,
            card=CARD_MASSAGE_TIMER,
        ))

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        sleep_sensors = tuple(
            sleep_flag_binary_sensor_spec("bed_presence", key, key, side)
            for side in self._sensors
            for key in (SENSOR_KEYS[side].presence,)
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
            "control_box_version": self._control_box[1] if self._control_box is not None else None,
            "remote_report": dict(self._remote_status),
            "automatic_firmware_model_selection": False,
        }


async def build_controller(ctx: BuildContext) -> ErgoSportiveController:
    return ErgoSportiveController(
        ctx.coordinator, app.selected({**ctx.data, "protocol_variant": ctx.variant})
    )
