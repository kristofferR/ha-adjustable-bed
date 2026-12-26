"""Beyosa controls on one verified Jiecang F1 link."""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, replace
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import memory_card
from ...codec import jiecang as codec
from ...command_scheduler import (
    Delivery,
    capture_caller_cancellation,
    current_command_context,
    delivered,
    note_frame_skipped,
)
from ...const import (
    CONF_BEYOSA_CONFIRMED_ADDRESS,
    CONF_BEYOSA_RECEIVER,
    CONF_HAS_LIGHT,
    CONF_HAS_MASSAGE,
    CONF_JIECANG_APP_LAYOUT,
)
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles.jiecang import (
    BEYOSA,
    BEYOSA_LIGHT_TIMEOUTS,
    BEYOSA_RELAY_RELEASE_MS,
    BEYOSA_RELAY_TOGGLE,
    BEYOSA_WAKE_CODES,
    BeyosaProfile,
    beyosa_confirmation_matches,
    massage_zones,
)
from ...state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
    massage_intensity,
)
from ..base import BedController, ProfileExecution
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..cancellation import cancellable, settled
from ..entity_specs import ControllerButtonSpec, MotorControlSpec
from ..running_position import RunningPosition
from .qualified import ordered_receivers

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from typing import Literal

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

    from ...coordinator import AdjustableBedCoordinator
    from ...profiles.jiecang import Schedule
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_IO_TIMEOUT = 2.0
_MASSAGE_ZONES: dict[str, codec.MassageZone] = {"head": "back", "foot": "legs", "right": "right"}
_SOFTWARE: Final = StateKey[tuple[int, int, int]]("beyosa_software")
_RGB_ENTITIES: Final = frozenset({
    ("light", "under_bed_lights"), ("number", "light_level"), ("select", "light_timer"),
})


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    services: BleakGATTServiceCollection
    out: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    name: BleakGATTCharacteristic
    response: bool
    earlier_data: tuple[BleakGATTCharacteristic, ...]

    @property
    def data_channels(self) -> tuple[BleakGATTCharacteristic, ...]:
        return (*self.earlier_data, self.notify)


class _MissedRefresh(Exception):
    """The pending direction frame reached its dispatch deadline."""


def select_link(client: BleakClient | None, data: Mapping[str, object]) -> _Link:
    """Require the confirmed address and use the final complete R1/R2 tuple."""
    address = data.get(CONF_ADDRESS)
    choice = data.get(CONF_BEYOSA_RECEIVER)
    route = BEYOSA.receivers.get(choice) if isinstance(choice, str) else None
    if (
        client is None
        or not client.is_connected
        or not beyosa_confirmation_matches(address, data.get(CONF_BEYOSA_CONFIRMED_ADDRESS))
        or not beyosa_confirmation_matches(client.address, address)
        or route is None
    ):
        raise BedNotConnectedError("beyosa_receiver")

    services = client.services
    receivers = ordered_receivers(
        services, ("g1", "g3"), gatt_error="beyosa_receiver",
        notify_only=True, require_name_notify=False,
    )
    if not any(receiver.transport == choice for receiver in receivers):
        raise BedNotConnectedError("beyosa_receiver")
    selected = receivers[-1]
    assert selected.name is not None
    # Use the acknowledged mode when offered. The stock app's effective ATT mode is unknown.
    return _Link(
        client, services, selected.write, selected.data, selected.name, "write" in selected.write.properties,
        tuple(receiver.data for receiver in receivers[:-1]),
    )


class BeyosaController(ProfileExecution[BeyosaProfile], RunningPosition):
    """Keep all control sequences on their originating subscription."""

    profile = BEYOSA

    def __init__(self, coordinator: AdjustableBedCoordinator, data: Mapping[str, object]) -> None:
        super().__init__(coordinator)
        selected = data.get(CONF_JIECANG_APP_LAYOUT, "standard_2")
        layout = next((key for key in self.profile.layouts if key == selected), None)
        if layout is None:
            raise invalid("beyosa_receiver")
        self._layout = layout
        self._directions = self.profile.directions(layout)
        self.motor_frames = frozenset(self._directions.values())
        self.position_frames = frozenset((
            *(self.profile.preset(key, layout) for key in ("flat", "zero_g", "anti_snore", "tv", "yoga")),
            *(self.profile.memory(slot) for slot in (1, 2, 3)),
        ))
        self._bilateral = layout == "standard_4_bilateral"
        self._split = self._bilateral or layout in {"standard_3_split_upper", "split_series"}
        self._has_massage = data.get(CONF_HAS_MASSAGE) is True
        self._legacy_no_massage = data.get(CONF_HAS_MASSAGE) is False
        self._has_light = data.get(CONF_HAS_LIGHT) is True
        self._software: tuple[int, int, int] | None = None
        self._last_software: tuple[int, int, int] | None = None
        self._rgb: codec.RGBState | None = None
        self._automatic_light: bool | None = None
        self._clock_requested = False
        self._clock_seen = False
        self._alarm_visible = self._alarm_seen = False
        self._alarm_state: dict[str, object] | None = None
        self._hardware: tuple[int, int] | None = None
        self._controller_flags: int | None = None
        self._startup_complete = False
        self._binding = {
            CONF_ADDRESS: coordinator.address,
            CONF_BEYOSA_CONFIRMED_ADDRESS: data.get(CONF_BEYOSA_CONFIRMED_ADDRESS),
            CONF_BEYOSA_RECEIVER: data.get(CONF_BEYOSA_RECEIVER),
        }
        self._link: _Link | None = None
        self._subscription: tuple[_Link, int] | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.out.uuid if self._link is not None else ""

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def commands_share_timer(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self._startup_complete and self._software is not None

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        if not self._rgb_supported:
            return frozenset()
        # The software report qualifies the surface. The RGB and automatic
        # light state replies may still be on their way.
        return _RGB_ENTITIES | (
            {("switch", "automatic_light")} if self._automatic_light_supported else set()
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._directions)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def motor(axis: codec.Axis) -> MotorControlSpec:
            async def timed_move(controller: BedController, up: bool, duration_ms: int) -> None:
                await controller.hold_control(f"{axis}_{'up' if up else 'down'}", duration_ms)

            label = {"both": "back_legs", "head": "neck"}.get(axis, axis)
            if axis == "back" and self._split:
                label = "back_left"
            if axis == "legs" and self._bilateral:
                label = "legs_left"
            return MotorControlSpec(
                key=axis, translation_key=label,
                open_fn=lambda ctrl: timed_move(ctrl, True, 0),
                close_fn=lambda ctrl: timed_move(ctrl, False, 0),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                timed_move_fn=timed_move, stop_scope="side", scheduler_resource="motor:*",
                max_angle=45 if axis in {"legs", "right_legs", "both_legs"} else 68,
            )

        return tuple(motor(axis) for axis in self.profile.layouts[self._layout])

    def _current(self, link: _Link, generation: int) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and link.client.services is link.services
            and self._coordinator.connection_generation == generation
        )

    def _ready(self) -> tuple[_Link, int]:
        if (session := self._subscription) is None:
            note_frame_skipped()
            raise BedNotConnectedError()
        self._require_subscription(session)
        return session

    def _require_subscription(self, session: tuple[_Link, int]) -> None:
        if self._subscription is not session or not self._current(*session):
            note_frame_skipped()
            raise BedNotConnectedError()

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        self._link = select_link(self.client, self._binding)

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self._ready()
        loop = asyncio.get_running_loop()
        started = loop.time()
        for offset, frame in self.profile.bootstrap:
            if (delay := started + offset / 1000 - loop.time()) > 0:
                await asyncio.sleep(delay)
            await self._send(link, frame, asyncio.Event(), cleanup=True)
        if self._clock_requested:
            await self._send(link, codec.clock(dt_util.now()), asyncio.Event(), cleanup=True)
        self._startup_complete = True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._link
        generation = self._coordinator.connection_generation
        async with self._ble_lock:
            if link is None or not self._current(link, generation):
                raise BedNotConnectedError()
            if self._subscription is not None:
                self._ready()
                return
            subscription = (link, generation)
            channels = link.data_channels
            pending: list[tuple[str, bytes]] = []
            subscribing = True

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if not any(sender is channel for channel in channels) or not self._current(*subscription):
                    return
                payload = bytes(data)
                if self._subscription is subscription:
                    self.forward_raw_notification(sender.uuid, payload)
                    self._receive(payload)
                elif subscribing:
                    pending.append((sender.uuid, payload))

            async def subscribe() -> None:
                nonlocal subscribing
                try:
                    for channel in channels:
                        async with asyncio.timeout(_IO_TIMEOUT):
                            await link.client.start_notify(channel, receive)
                        if not self._current(*subscription):
                            raise BedNotConnectedError()
                    self._subscription = subscription
                    for uuid, payload in pending:
                        self.forward_raw_notification(uuid, payload)
                        self._receive(payload)
                finally:
                    subscribing = False
                    pending.clear()

            await settled(subscribe(), eager_start=True)

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            session, self._subscription = self._subscription, None
            if session is not None and self._current(*session):
                link, _ = session
                for channel in link.data_channels:
                    if not self._current(*session):
                        return
                    async with asyncio.timeout(_IO_TIMEOUT):
                        await link.client.stop_notify(channel)

    def on_disconnect(self) -> None:
        self._subscription = self._link = None
        self._software = self._rgb = self._automatic_light = None
        self._clock_requested = False
        self._alarm_visible = False
        self._alarm_state = self._hardware = self._controller_flags = None
        self._startup_complete = False

    def _receive(self, data: bytes) -> None:
        if data[:2] == b"\xf2\xf2" and len(data) >= 7:
            match data[2]:
                case 0x0E:
                    self._software = self._last_software = (data[3], data[4], data[5])
                    self._publish_light_report()
                    self.forward_controller_state_updates(_SOFTWARE(self._software))
                case 0x0F:
                    self._hardware = (data[4], data[5])
                case 0x11:
                    self._controller_flags = data[4]
        update = codec.parse_notification(data, massage_levels=self.profile.massage_levels)
        if update is None:
            return
        if update.alarm_visible:
            self._alarm_visible = self._alarm_seen = True
        if update.clock_requested:
            self._clock_requested = self._clock_seen = True
            if self._startup_complete and (session := self._subscription) is not None:
                self._coordinator.hass.async_create_task(self._answer_clock(session))
        if update.alarm is not None:
            wake = next((key for key, code in BEYOSA_WAKE_CODES.items() if code == data[9]), None)
            self._alarm_state = {**asdict(update.alarm), "wake": wake}
        if update.automatic_light is not None:
            self._automatic_light = update.automatic_light == 0
            self.forward_controller_state_updates(AUTOMATIC_LIGHT(self._automatic_light))
        if update.rgb is not None:
            self._rgb = update.rgb
            self._publish_light_report()
        elif update.legacy_light is not None and self._rgb is not None:
            self._rgb = replace(self._rgb, on=update.legacy_light)
            if self.supports_lights:
                self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(update.legacy_light))
        if self.supports_massage:
            right_or_foot = "right" if self._split else "foot"
            for zone, value in (("head", update.massage_back), (right_or_foot, update.massage_legs)):
                if value is not None:
                    self.forward_controller_state_updates(
                        massage_intensity(zone)(self.profile.massage_levels.index(value))
                    )

    def _publish_light_report(self) -> None:
        if not self.supports_lights or (state := self._rgb) is None:
            return
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(state.on),
            UNDER_BED_LIGHTS_RGB((state.red, state.green, state.blue)),
            LIGHT_LEVEL(state.brightness),
            LIGHT_TIMER_OPTION(str(state.seconds)),
        )

    async def _answer_clock(self, session: tuple[_Link, int]) -> None:
        async def send(controller: BedController) -> None:
            if controller is self and self._subscription is session and self._current(*session):
                await self.sync_clock()

        await self._coordinator.async_execute_controller_command(
            send, cancel_running=False, read_positions_after_operation=False,
            admit_if=lambda: self._subscription is session and self._current(*session),
        )

    async def _send(
        self,
        session: tuple[_Link, int],
        frame: bytes,
        cancel: asyncio.Event,
        *,
        cleanup: bool = False,
        deadline: Callable[[], float | None] | None = None,
        on_submit: Callable[[], None] | None = None,
        name_channel: bool = False,
    ) -> None:
        link, _ = session
        char = link.name if name_channel else link.out
        response = "write" in char.properties if name_channel else link.response
        context = current_command_context() if not cleanup else None
        if context is not None and context.cancel_event is not cancel:
            context = None
        caller_is_cancelling = capture_caller_cancellation()

        def admit() -> None:
            self._require_subscription(session)
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or caller_is_cancelling()
                or (
                    context is not None
                    and (
                        (context.hold_deadline is not None and now >= context.hold_deadline)
                        or (
                            context.caller_is_cancelling is not None
                            and context.caller_is_cancelling()
                        )
                    )
                )
            ):
                note_frame_skipped()
                raise asyncio.CancelledError
            if deadline is not None and (expires := deadline()) is not None and now >= expires:
                note_frame_skipped()
                raise _MissedRefresh

        def dispatch() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        def native_submitted() -> None:
            if on_submit is not None:
                on_submit()
            self._frame_submitted(frame)

        backend = native_bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, char, outbound, response=response,
                admit=admit, on_submit=native_submitted,
            )

        await self._write_gatt_with_retry(
            char.uuid,
            frame,
            cancel_event=cancel,
            response=response,
            characteristic=char,
            command_factory=lambda: frame,
            track_command_write=not cleanup,
            settle_write=True,
            write_timeout=_IO_TIMEOUT,
            on_submit=dispatch if backend is None else None,
            write_operation=bluez_write if backend is not None else None,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1:
            raise self.not_supported("repeated writes")
        await self._send(self._ready(), command, cancel_event or self._coordinator.cancel_command)

    async def _release(
        self,
        session: tuple[_Link, int],
        schedule: Schedule,
        anchor: float,
        *,
        cleanup: bool = True,
    ) -> None:
        loop = asyncio.get_running_loop()
        cancel = asyncio.Event()
        failure: BleakError | TimeoutError | None = None
        for offset, frame in schedule:
            if (delay := anchor + offset / 1000 - loop.time()) > 0:
                await asyncio.sleep(delay)
            try:
                await self._send(session, frame, cancel, cleanup=cleanup)
            except (BleakError, TimeoutError) as err:
                if failure is None:
                    failure = err
            else:
                if cleanup and (context := current_command_context()) is not None:
                    context.cleanup_stop_sent = True
        if failure is not None:
            raise failure

    async def _direction(self, control: str, duration_ms: int) -> None:
        session = self._ready()
        frame = self._directions[control]
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        started: float | None = None
        last_dispatch: float | None = None
        end: float | None = None

        def dispatched() -> None:
            nonlocal started, last_dispatch, end
            last_dispatch = loop.time()
            if started is None:
                started = last_dispatch
                if duration_ms > 0:
                    end = started + duration_ms / 1000

        async def release() -> None:
            if started is not None:
                anchor = min(started + duration_ms / 1000, loop.time())
                if context is not None:
                    for deadline in (context.hold_deadline, context.cancellation_started_at):
                        if deadline is not None:
                            anchor = min(anchor, deadline)
                await self._release(session, self.profile.hold.releases, anchor)

        async with self.releasing(release):
            try:
                await self._send(session, frame, cancel, deadline=lambda: end, on_submit=dispatched)
            except _MissedRefresh:
                return
            if started is None or last_dispatch is None or end is None:
                return

            movement_end = end
            interval = self.profile.hold.repeat_ms
            cadence_shift = last_dispatch - started
            for offset in range(interval, duration_ms, interval):
                due = started + offset / 1000 + cadence_shift
                if due >= movement_end:
                    break
                if (delay := due - loop.time()) > 0:
                    await cancellable(asyncio.sleep(delay), cancel)
                expires = min(movement_end, due + interval / 1000)
                try:
                    await self._send(
                        session,
                        frame,
                        cancel,
                        deadline=lambda expiry=expires: expiry,
                        on_submit=dispatched,
                    )
                except _MissedRefresh:
                    pass
                if cancel.is_set():
                    return
                # A delayed submission starts the next interval. A missed slot
                # with no submission leaves the cadence unchanged.
                cadence_shift += max(0.0, last_dispatch - due)
            if (delay := movement_end - loop.time()) > 0:
                await cancellable(asyncio.sleep(delay), cancel)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._directions:
            raise self.not_supported(control)
        await self._direction(control, self.leased_hold_ms(duration_ms))

    async def stop_all(self) -> None:
        context = current_command_context()
        running_position = self._position_may_run
        if not running_position and context is not None and any(
            owner.cleanup_stop_sent for owner in context.preempted_contexts
        ):
            return
        session = self._ready()

        async def release() -> None:
            await self._release(
                session, self.profile.hold.releases, asyncio.get_running_loop().time(),
                cleanup=False,
            )

        tap = self._directions.get("both_backs_up", self._directions["back_up"])
        await self._press_then_stop(
            lambda: self._send(session, tap, asyncio.Event()),
            release,
            repeat=True,
            interval_s=self.profile.hold.repeat_ms / 1000,
        )

    async def move_back_up(self) -> None:
        await self._direction("back_up", self.leased_hold_ms(0))

    async def move_back_down(self) -> None:
        await self._direction("back_down", self.leased_hold_ms(0))

    async def move_legs_up(self) -> None:
        await self._direction("legs_up", self.leased_hold_ms(0))

    async def move_legs_down(self) -> None:
        await self._direction("legs_down", self.leased_hold_ms(0))

    move_back_stop = move_legs_stop = stop_all

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", 0)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", 0)

    async def move_head_stop(self) -> None:
        if "head_up" not in self._directions:
            raise self.not_supported("neck movement")
        await self.stop_all()

    async def move_feet_up(self) -> None:
        raise self.not_supported("foot movement")

    move_feet_down = move_feet_stop = move_feet_up

    async def _tap_and_release(
        self, command: bytes, release_ms: int, *, movement: bool = True,
        release_frames: tuple[bytes, ...] = (codec.LONG_RELEASE,),
    ) -> None:
        session = self._ready()
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        started: float | None = None

        def dispatched() -> None:
            nonlocal started
            started = loop.time()

        async def release() -> None:
            if started is None:
                return
            if movement and (cancel.is_set() or loop.time() < started + release_ms / 1000):
                cancelled_at = context.cancellation_started_at if context is not None else None
                await self._release(
                    session,
                    self.profile.hold.releases,
                    loop.time() if cancelled_at is None else cancelled_at,
                )
            else:
                await self._release(session, tuple((release_ms, frame) for frame in release_frames), started)

        async with self.releasing(release):
            await self._send(session, command, cancel, on_submit=dispatched)
            if started is not None:
                delay = started + release_ms / 1000 - loop.time()
                if delay > 0:
                    await cancellable(asyncio.sleep(delay), cancel)

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def _preset(self, name: codec.Preset | Literal["tv"]) -> None:
        if name != "flat" and not {
            "zero_g": self.supports_preset_zero_g, "anti_snore": self.supports_preset_anti_snore,
            "tv": self.supports_preset_tv, "yoga": self.supports_preset_yoga,
        }[name]:
            raise self.not_supported(name)
        await self._tap_and_release(self.profile.preset(name, self._layout), self.profile.preset_release_ms)

    def _feature(self, bit: int, *, legacy: bool = False) -> bool:
        software = self._software if self._subscription is not None else self._last_software
        if software is None:
            return False
        version, flags, _ = software
        return (version < 2 and legacy) or bool(flags & (1 << bit))

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._feature(3, legacy=True)

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._feature(4, legacy=True)

    @property
    def supports_preset_tv(self) -> bool:
        return self._feature(5, legacy=True)

    @property
    def supports_preset_yoga(self) -> bool:
        return self._feature(1)

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_yoga(self) -> None:
        await self._preset("yoga")

    @property
    def memory_slot_count(self) -> int:
        software = self._software if self._subscription is not None else self._last_software
        if software is not None and software[0] >= 2 and software[2] & 0x20:
            return 3
        if self._feature(7, legacy=True):
            return 2
        return int(self._feature(6, legacy=True))

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                key=f"program_memory_{slot}", name=f"Save memory {slot}",
                translation_key=f"program_memory_{slot}", icon="mdi:content-save",
                press_fn=lambda ctrl: ctrl.program_memory(slot),
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
                cancel_movement=False, requires_confirmation=True, enforce_confirmation=True,
                card=memory_card(slot, save=True),
            )

        return tuple(save(slot) for slot in sorted(self.memory_slots_programmed_by_presets))

    def _check_slot(self, slot: int) -> None:
        if slot not in self.memory_slots_programmed_by_presets:
            raise self.not_supported("memory slot")

    async def preset_memory(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        await self._tap_and_release(
            self.profile.memory(memory_num), self.profile.preset_release_ms,
        )

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        self._check_slot(memory_num)
        session = self._ready()
        cancel = self._coordinator.cancel_command
        tap = self.profile.memory_save
        started = asyncio.get_running_loop().time()
        for index in range(tap.repeats):
            delay = started + index * tap.repeat_ms / 1000 - asyncio.get_running_loop().time()
            if delay > 0:
                await cancellable(asyncio.sleep(delay), cancel)
            await self._send(session, self.profile.memory(memory_num, save=True), cancel)

    @property
    def supports_massage(self) -> bool:
        return self._has_massage and self._feature(0, legacy=True)

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    supports_massage_off_control = supports_massage_mode_step_control = supports_massage_intensity_control

    @property
    def massage_intensity_max(self) -> int:
        return len(self.profile.massage_levels) - 1

    @property
    def massage_intensity_zones(self) -> list[str]:
        return [name for name, zone in _MASSAGE_ZONES.items() if zone in massage_zones(self._layout)]

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if not self.supports_massage or zone not in self.massage_intensity_zones:
            raise self.not_supported("massage zone")
        if not 0 <= level <= self.massage_intensity_max:
            raise self.not_supported("massage level")
        frame = codec.massage(_MASSAGE_ZONES[zone], self.profile.massage_levels[level], bilateral=self._bilateral)
        with self.sent_state(massage_intensity(zone)(level)):
            if self._bilateral:
                await self._tap_and_release(frame, 800, movement=False)
            else:
                await self.write_command(frame)

    async def massage_mode_step(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        await self._tap_and_release(codec.massage_mode(bilateral=self._bilateral), 1000, movement=False)

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        with self.sent_state(*(massage_intensity(zone)(0) for zone in self.massage_intensity_zones)):
            await self.write_command(codec.massage_stop(bilateral=self._bilateral))

    @property
    def _rgb_supported(self) -> bool:
        return self._has_light and not self._bilateral and self._feature(2)

    @property
    def supports_lights(self) -> bool:
        return self._software is not None and self._rgb is not None and self._rgb_supported

    supports_light_color_control = supports_discrete_light_control = supports_lights
    supports_light_level_control = supports_light_timer = supports_lights

    @property
    def supports_light_toggle_control(self) -> bool:
        software = self._software if self._subscription is not None else self._last_software
        return (
            self._has_light and software is not None and not self._rgb_supported
            and (software[0] >= 2 or not self._legacy_no_massage)
        )

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        if not self.supports_light_toggle_control:
            note_frame_skipped()
            raise self.not_supported("under-bed light toggle")
        await self._tap_and_release(
            BEYOSA_RELAY_TOGGLE, BEYOSA_RELAY_RELEASE_MS, movement=False,
            release_frames=(codec.SHORT_RELEASE, codec.LONG_RELEASE),
        )

    @property
    def supports_rgb_turn_on(self) -> bool:
        return True

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.supports_light_color_control else None

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def light_timer_options(self) -> list[str]:
        return [str(seconds) for seconds in BEYOSA_LIGHT_TIMEOUTS]

    def _light_settings(self) -> codec.RGBState:
        if not self.supports_lights or self._rgb is None:
            raise self.not_supported("light settings")
        return self._rgb

    @staticmethod
    def _rgb_frame(state: codec.RGBState) -> bytes:
        return codec.rgb(state.red, state.green, state.blue, state.brightness, state.seconds, state.on)

    async def _set_rgb(self, state: codec.RGBState) -> None:
        session = self._ready()
        before = self._rgb

        def update(delivery: Delivery) -> None:
            if (
                delivery is Delivery.SENT and self._subscription is session
                and self._current(*session) and self._rgb is before
            ):
                self._rgb = state
                self._publish_light_report()

        with delivered(update):
            await self._send(session, self._rgb_frame(state), self._coordinator.cancel_command)

    async def lights_on(self) -> None:
        await self._set_rgb(replace(self._light_settings(), on=True))

    async def lights_off(self) -> None:
        await self._set_rgb(replace(self._light_settings(), on=False))

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if not self.supports_light_color_control:
            raise self.not_supported("light color")
        await self._set_rgb(replace(self._light_settings(), red=rgb_color[0], green=rgb_color[1], blue=rgb_color[2]))

    async def lights_on_rgb(
        self, rgb_color: tuple[int, int, int] | None, level: int | None,
    ) -> None:
        state = self._light_settings()
        red, green, blue = rgb_color if rgb_color is not None else (state.red, state.green, state.blue)
        await self._set_rgb(replace(
            state, red=red, green=green, blue=blue,
            brightness=state.brightness if level is None else level, on=True,
        ))

    async def set_light_level(self, level: int) -> None:
        if not self.supports_light_level_control:
            raise self.not_supported("light brightness")
        await self._set_rgb(replace(self._light_settings(), brightness=level))

    async def set_light_timer(self, timer_option: str) -> None:
        if not self.supports_light_timer or timer_option not in self.light_timer_options:
            raise self.not_supported("light timer")
        await self._set_rgb(replace(self._light_settings(), seconds=int(timer_option)))

    @property
    def _automatic_light_supported(self) -> bool:
        return (
            self._rgb_supported and self._software is not None
            and (self._software[0] < 2 or bool(self._software[2] & 4))
        )

    @property
    def supports_automatic_light(self) -> bool:
        return self.supports_lights and self._automatic_light_supported and self._automatic_light is not None

    async def set_automatic_light(self, enabled: bool) -> None:
        if not self.supports_automatic_light:
            raise self.not_supported("automatic light")
        if enabled != self._automatic_light:
            session = self._ready()
            before = self._automatic_light

            def update(delivery: Delivery) -> None:
                if delivery is Delivery.SENT and self._current(*session) and self._automatic_light is before:
                    self._automatic_light = enabled
                    self.forward_controller_state_updates(AUTOMATIC_LIGHT(enabled))

            with delivered(update):
                await self.write_command(codec.AUTOMATIC_LIGHT_TOGGLE)

    @property
    def supports_clock_sync(self) -> bool:
        return self._clock_seen

    async def sync_clock(self) -> None:
        if not self._clock_requested:
            raise self.not_supported("clock")
        await self.write_command(codec.clock(dt_util.now()))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._alarm_seen:
            return None
        actions = ["flat"]
        for name, supported in (
            ("zero_g", self.supports_preset_zero_g), ("anti_snore", self.supports_preset_anti_snore),
            ("tv", self.supports_preset_tv), ("yoga", self.supports_preset_yoga),
        ):
            if supported:
                actions.append(name)
        actions.extend(f"memory_{slot}" for slot in sorted(self.memory_slots_programmed_by_presets))
        return AlarmCapability(
            wake_actions=tuple(actions), weekdays=True, massage_levels=3 if self.supports_massage else 0,
        )

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        capability = self.alarm_capability
        if not self._alarm_visible or capability is None or alarm.wake_action not in capability.wake_actions:
            raise self.not_supported("wake alarm")
        await self.write_command(codec.alarm_for_code(
            alarm.enabled, tuple(day in alarm.weekdays for day in range(7)), alarm.hour, alarm.minute,
            BEYOSA_WAKE_CODES[alarm.wake_action], alarm.head_massage_level, alarm.foot_massage_level,
        ))

    @property
    def supports_device_rename(self) -> bool:
        return self._link is not None and bool(
            {"write", "write-without-response"}.intersection(self._link.name.properties)
        )

    @property
    def device_rename_needs_live_validation(self) -> bool:
        return True

    def validate_device_rename(self, name: str) -> None:
        try:
            self.profile.name_rule.encode(name)
        except ValueError as error:
            raise invalid("beyosa_name_invalid") from error

    async def rename_device(self, name: str) -> None:
        self.validate_device_rename(name)
        session = self._ready()
        if not self.supports_device_rename:
            raise self.not_supported("Bluetooth name")
        payload = self.profile.name_rule.encode(name)
        if self._binding[CONF_BEYOSA_RECEIVER] == "g3":
            payload = codec.g3_name(payload)
        cancel = self._coordinator.cancel_command
        await self._send(session, payload, cancel, name_channel=True)
        await cancellable(asyncio.sleep(0.5), cancel)
        await self._send(session, payload, cancel, name_channel=True)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "alarm": self._alarm_state, "hardware_flags": self._hardware,
            "controller_flags": self._controller_flags,
        }


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the explicit profile from the owner-confirmed receiver binding."""
    return BeyosaController(ctx.coordinator, ctx.data)
