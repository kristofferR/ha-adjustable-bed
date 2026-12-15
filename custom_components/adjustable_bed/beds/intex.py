"""INTEX Air Mattress Remote pressure controls and link-scoped callbacks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.const import PERCENTAGE
from homeassistant.util import dt as dt_util

from ..card import CARD_FIRMNESS
from ..codec import intex as codec
from ..codec.intex import Screen, Side
from ..command_scheduler import note_frame_skipped
from ..const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ..controller_state import StateKey
from ..errors import BedNotConnectedError
from ..execution import HOLD_CEILING_MS
from ..profiles import intex as app
from .base import BedController, ProfileExecution, require_controller
from .cancellation import settled
from .catalog_buttons import Kind, catalog_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerStateSensorSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
ACTIVITY: Final = StateKey[str]("intex_activity")
MODE: Final = StateKey[str]("intex_pressure_side")
INDICATED: Final = StateKey[str]("intex_indicated_side")
PRESSURE: Final = StateKey[int]("intex_pressure")
BAND: Final = StateKey[str]("intex_pressure_band")
TARGET: Final = StateKey[int | None]("intex_target_pressure")
ACTUALS: Final = {s: StateKey[int](f"intex_{s.name.lower()}_pressure") for s in Side}
TARGETS: Final = {s: StateKey[int](f"intex_{s.name.lower()}_target") for s in Side}
HIGHLIGHTS: Final = {s: StateKey[bool](f"{s.name.lower()}_active") for s in Side}


class _ExpiredPress(Exception):
    """The press expired or received its heartbeat while waiting for the BLE lane."""


@dataclass(slots=True)
class _Press:
    frame: bytes
    mask: int
    cancel: asyncio.Event
    end: float | None
    acknowledged: bool = False
    replayed: bool = False


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    stream: codec.Stream = field(default_factory=codec.Stream)
    press: _Press | None = None
    empty_replay_available: bool = True
    side: Side | None = None
    actual: dict[Side, int] = field(default_factory=dict)
    targets: dict[Side, int] = field(default_factory=lambda: dict.fromkeys(Side, 10))
    pending: asyncio.TimerHandle | None = None

    def cancel_timer(self) -> None:
        if self.pending is not None:
            self.pending.cancel()
            self.pending = None


async def _tap(control: str, controller: BedController) -> None:
    await require_controller(controller, IntexController).tap(control)


async def _side(side: Side, step: int, controller: BedController) -> None:
    await require_controller(controller, IntexController).adjust_side(side, step)


async def _set_pressure(controller: BedController, value: float) -> None:
    await require_controller(controller, IntexController).set_pressure(value)


class IntexController(ProfileExecution[app.Profile], BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.Profile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._link: _Link | None = None
        self._slider = 0

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return 0

    @property
    def supports_clock_sync(self) -> bool:
        return self.profile.screen == Screen.MEDIUM

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.profile.keys)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        return (
            ControllerHoldSpec("stop", app.HOLD_MS, tap_before_hold=True) if key == "stop" else None
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = []
        for control in self.profile.keys:
            if control == "stop":
                continue  # Shared Stop owns immediate scheduler cancellation.
            spec = catalog_button(
                f"intex_{control}",
                control.capitalize(),
                partial(_tap, control),
                kind=Kind.EXTRA,
                hold=ControllerHoldSpec(control, app.HOLD_MS, tap_before_hold=True),
            )
            assert spec is not None
            buttons.append(spec)
        if self.profile.screen == Screen.BED:
            for side in Side:
                name = side.name.lower()
                for action, label, step in (
                    ("select", f"Select {name} side", 0),
                    ("increase", f"Increase {name} pressure", 10),
                    ("decrease", f"Decrease {name} pressure", -10),
                ):
                    spec = catalog_button(
                        f"intex_{action}_{name}",
                        label,
                        partial(_side, side, step),
                        kind=Kind.EXTRA,
                    )
                    assert spec is not None
                    buttons.append(spec)
        return tuple(replace(b, entity_registry_enabled_default=True) for b in buttons)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self.profile.screen != Screen.MEDIUM:
            return ()
        return (
            ControllerNumberSpec(
                TARGET,
                TARGET,
                TARGET,
                0,
                100,
                10,
                _set_pressure,
                PERCENTAGE,
                assumed_state=True,
                card=CARD_FIRMNESS,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = [
            ControllerStateSensorSpec(
                ACTIVITY,
                ACTIVITY,
                ACTIVITY,
                "mdi:pump",
                entity_category=None,
                entity_registry_enabled_default=True,
                attribute_keys=(*HIGHLIGHTS.values(), INDICATED)
                if self.profile.screen == Screen.BED
                else (),
            )
        ]
        if self.profile.screen == Screen.BED:
            specs.extend(
                ControllerStateSensorSpec(
                    key,
                    key,
                    key,
                    "mdi:gauge",
                    entity_category=None,
                    card=CARD_FIRMNESS,
                    entity_registry_enabled_default=True,
                )
                for key in (*ACTUALS.values(), *TARGETS.values(), MODE)
            )
        if self.profile.screen == Screen.MEDIUM:
            specs.append(
                ControllerStateSensorSpec(
                    PRESSURE,
                    PRESSURE,
                    PRESSURE,
                    "mdi:gauge",
                    PERCENTAGE,
                    attribute_keys=(BAND,),
                    entity_category=None,
                    entity_registry_enabled_default=True,
                    card=CARD_FIRMNESS,
                )
            )
        return tuple(specs)

    @property
    def persisted_app_state(self) -> Mapping[str, int] | None:
        return {"slider": self._slider} if self.profile.screen == Screen.MEDIUM else None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        value = state.get("slider")
        if type(value) is int and value in range(0, 101, 10):
            self._slider = value

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _ready(self) -> _Link:
        link = self._link
        if link is None or not self._current(link):
            note_frame_skipped()
            raise BedNotConnectedError()
        return link

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None or client.address.casefold() != self._coordinator.address.casefold():
                raise BedNotConnectedError()
            services = [service for service in client.services if service.uuid == codec.SERVICE]
            if len(services) != 1:
                raise BedNotConnectedError("intex_gatt")
            roles = [
                char
                for char in services[0].characteristics
                if char.uuid in (codec.WRITE, codec.NOTIFY)
            ]
            by_uuid = {char.uuid: char for char in roles}
            if (
                len(roles) != 2
                or len(by_uuid) != 2
                or not {"write", "write-without-response"}.intersection(
                    by_uuid[codec.WRITE].properties
                )
                or "notify" not in by_uuid[codec.NOTIFY].properties
            ):
                raise BedNotConnectedError("intex_gatt")
            link = _Link(
                client,
                self._coordinator.connection_generation,
                by_uuid[codec.WRITE],
                by_uuid[codec.NOTIFY],
            )
            self._link = link
            try:
                await asyncio.sleep(app.SUBSCRIBE_DELAY)
                if not self._current(link):
                    raise BedNotConnectedError()
                await client.start_notify(link.notifier, partial(self._receive, link))
                if not self._current(link):
                    raise BedNotConnectedError()
            except BaseException:
                if self._link is link:
                    self.on_disconnect()
                raise
            if self.profile.screen == Screen.MEDIUM:
                self.forward_controller_state_updates(TARGET(self._slider))
            if self.profile.screen == Screen.BED:
                self._show_targets(link)

    def on_disconnect(self) -> None:
        if self._link is not None:
            self._link.cancel_timer()
            self._link = None

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            if link is not None and self._current(link):
                self.on_disconnect()
                await link.client.stop_notify(link.notifier)
            else:
                self.on_disconnect()

    def _receive(self, link: _Link, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._current(link) or sender.handle != link.notifier.handle:
            return
        self.forward_raw_notification(codec.NOTIFY, bytes(data))
        screen = self.profile.screen
        for payload in link.stream.feed(bytes(data)):
            if (state := codec.status(screen, payload)) is not None:
                self._heartbeat(link, state)
            elif screen == Screen.MEDIUM and payload[0] == 0x88:
                self._reply(link, codec.clock(dt_util.now()))
            elif screen != Screen.BED and payload[0] == 0xEE and payload[2:3] == b"\x01":
                # Only a live invocation may be echoed. Never restart a released hold.
                if (press := link.press) is not None and not press.replayed:
                    press.replayed = True
                    self._reply(link, press.frame, press)
                elif link.empty_replay_available:
                    link.empty_replay_available = False
                    self._reply(link, codec.checked(b""))

    def _reply(self, link: _Link, frame: bytes, press: _Press | None = None) -> None:
        async def reply() -> None:
            try:
                await self._send(
                    link,
                    frame,
                    press.cancel if press else asyncio.Event(),
                    automatic=True,
                    press=press,
                )
            except BleakError, ConnectionError, TimeoutError:
                _LOGGER.debug("INTEX reply dropped", exc_info=True)

        self._coordinator.hass.async_create_task(reply())

    def _heartbeat(self, link: _Link, state: codec.Status) -> None:
        if link.press is not None and state.active & link.press.mask:
            link.press.acknowledged = True
        keys = self.profile.keys
        updates = []
        if self.profile.screen == Screen.BED:
            first = not link.actual
            link.actual = dict(zip(Side, state.pressures, strict=True))
            if first:
                link.targets.update(link.actual)
                self._show_targets(link)
            updates.extend(ACTUALS[s]((value + 5) // 10) for s, value in link.actual.items())
            updates.extend(
                (
                    HIGHLIGHTS[Side.LEFT](bool(state.active & 2)),
                    HIGHLIGHTS[Side.RIGHT](bool(state.active & 4)),
                    INDICATED(state.indicated_side),
                )
            )
        elif self.profile.screen == Screen.MEDIUM:
            keys = {**keys, "adjust": 2}
            updates.extend((PRESSURE(state.pressures[0]), BAND(state.band)))
        activity = [
            name + (" (held)" if state.held & mask else "")
            for name, mask in keys.items()
            if state.active & mask
        ]
        self.forward_controller_state_updates(ACTIVITY(", ".join(activity) or "idle"), *updates)

    def _show_targets(self, link: _Link) -> None:
        self.forward_controller_state_updates(
            MODE(link.side.name.lower() if link.side else "normal"),
            *(TARGETS[s]((value + 5) // 10) for s, value in link.targets.items()),
        )

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        automatic: bool = False,
        press: _Press | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        def check() -> None:
            if not self._current(link):
                note_frame_skipped()
                raise BedNotConnectedError()
            if press is not None and (
                (press.end is not None and asyncio.get_running_loop().time() >= press.end)
                or (on_submit is None and link.press is not press)
                or (not automatic and press.acknowledged)
            ):
                raise _ExpiredPress

        await asyncio.sleep(app.WRITE_DELAY)
        try:
            await self._write_gatt_with_retry(
                codec.WRITE,
                frame,
                characteristic=link.writer,
                expected_client=link.client,
                response="write-without-response" not in link.writer.properties,
                before_write=check,
                on_submit=on_submit,
                on_write=on_write,
                cancel_event=cancel,
                track_command_write=not automatic,
                settle_write=True,
                write_timeout=app.WRITE_TIMEOUT,
            )
        except _ExpiredPress:
            note_frame_skipped()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    async def _unsupported(self, memory_num: int = 0) -> None:
        note_frame_skipped()
        raise self.not_supported("adjustable base motors or position presets")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise self.not_supported("clock synchronization")
        await self._send(
            self._ready(), codec.clock(dt_util.now()), self._coordinator.cancel_command
        )

    async def set_pressure(self, value: float) -> None:
        if self.profile.screen != Screen.MEDIUM or value not in range(0, 101, 10):
            raise self.not_supported("this pressure setting")
        link = self._ready()
        frame = codec.pressure(Screen.MEDIUM, Side.LEFT, int(value))

        def remember() -> None:
            if self._current(link):
                self._slider = int(value)
                self._coordinator.save_app_state(self)

        with self.sent_state(TARGET(int(value)), is_current=lambda: self._current(link)):
            await self._send(link, frame, self._coordinator.cancel_command, on_write=remember)

    async def tap(self, control: str) -> None:
        await self._press(self._ready(), control, self._coordinator.cancel_command)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.profile.keys or not 1 <= duration_ms <= HOLD_CEILING_MS:
            raise self.not_supported("this held control")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._ready()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        end = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        # The card has waited for the long-press threshold. The service starts
        # at the first long callback. Ending this loop is the entire release.
        while not cancel.is_set() and loop.time() < end:
            tick = loop.time()
            await self._press(link, control, cancel, end=end)
            await _wait(cancel, min(end, tick + app.HOLD_MS / 1000))

    async def _press(
        self,
        link: _Link,
        control: str,
        cancel: asyncio.Event,
        *,
        end: float | None = None,
    ) -> None:
        held = end is not None
        mask = self.profile.keys[control]
        if self.profile.screen == Screen.MEDIUM and control == "stop" and held:
            mask = self.profile.keys["inflate"]  # This callback watches the inflate widget.
        link.cancel_timer()
        press = _Press(self.profile.frame(control, held=held), mask, cancel, end)
        retry_at = asyncio.get_running_loop().time() + app.RETRY

        def submitted() -> None:
            link.press = press
            link.empty_replay_available = False
            if self.profile.screen == Screen.BED and control == "inflate" and not held:
                link.targets = dict.fromkeys(Side, 100)
                self._show_targets(link)

        try:
            await self._send(link, press.frame, cancel, press=press, on_submit=submitted)
            await _wait(cancel, retry_at if end is None else min(end, retry_at))
            if (
                not cancel.is_set()
                and not press.acknowledged
                and (end is None or asyncio.get_running_loop().time() < end)
            ):
                await self._send(link, press.frame, cancel, press=press)
        finally:
            if link.press is press:
                link.press = None

    async def stop_all(self) -> None:
        link = self._ready()
        if self.profile.screen != Screen.BED:
            await self._press(link, "stop", asyncio.Event())
            return
        link.cancel_timer()
        side = link.side
        actual = {s: link.actual.get(s, 0) for s in Side}
        link.targets.update({side: actual[side]} if side else actual)
        link.side = None
        self._show_targets(link)
        stop = self.profile.frame("stop")
        frames = (
            (codec.pressure(Screen.BED, side, actual[side]), stop)
            if side
            else (stop, *(codec.pressure(Screen.BED, s, actual[s]) for s in Side), stop)
        )
        await settled(self._sequence(link, frames, asyncio.Event()))

    async def _sequence(
        self, link: _Link, frames: tuple[bytes, ...], cancel: asyncio.Event
    ) -> None:
        """Only the final STOP is unconditional during a side switch."""
        start = asyncio.get_running_loop().time()

        async def finish() -> None:
            cleanup = asyncio.Event()
            await _wait(cleanup, start + (len(frames) - 1) * app.STOP_GAP)
            await self._send(link, frames[-1], cleanup)

        try:
            for index, frame in enumerate(frames[:-1]):
                await _wait(cancel, start + index * app.STOP_GAP)
                await self._send(link, frame, cancel)
        finally:
            await settled(finish())

    async def adjust_side(self, side: Side, step: int) -> None:
        link = self._ready()
        if self.profile.screen != Screen.BED or step not in (-10, 0, 10):
            raise self.not_supported("side pressure")
        previous = link.side
        if previous == side and not step:
            return
        link.cancel_timer()
        link.side = side
        self._show_targets(link)
        switched = previous is not None and previous != side
        loop = asyncio.get_running_loop()
        deadline = loop.time() + app.DEBOUNCE
        cancel = self._coordinator.cancel_command
        if previous is not None and switched:
            await self._sequence(
                link,
                (
                    codec.pressure(Screen.BED, previous, link.targets[previous]),
                    self.profile.frame("stop"),
                ),
                cancel,
            )
        if step:
            await asyncio.sleep(app.STEP_DELAY)
        if not self._current(link) or cancel.is_set():
            return
        if step:
            value = link.targets[side] + step
            link.targets[side] = min(100, value) if step > 0 else max(10, value)
            self._show_targets(link)
            deadline = loop.time() + app.DEBOUNCE
        if step or switched:
            self._schedule_target(link, side, deadline)

    def _schedule_target(self, link: _Link, side: Side, deadline: float) -> None:
        def current() -> bool:
            return self._current(link) and link.pending is timer and link.side == side

        async def send(controller: BedController) -> None:
            if controller is self and current():
                link.pending = None
                await self._send(
                    link,
                    codec.pressure(Screen.BED, side, link.targets[side]),
                    self._coordinator.cancel_command,
                )

        def due() -> None:
            if current():
                self._coordinator.hass.async_create_task(
                    self._coordinator.async_execute_controller_command(
                        send,
                        cancel_running=False,
                        admit_if=current,
                        read_positions_after_operation=False,
                    )
                )

        timer = link.pending = asyncio.get_running_loop().call_at(deadline, due)


async def _wait(cancel: asyncio.Event, deadline: float) -> None:
    if deadline > asyncio.get_running_loop().time():
        try:
            async with asyncio.timeout_at(deadline):
                await cancel.wait()
        except TimeoutError:
            pass


async def build_controller(ctx: BuildContext) -> IntexController:
    token = ctx.data.get(CONF_PRODUCT_TYPE)
    profile = app.PROFILES.get(token) if isinstance(token, str) else None
    if profile is None or token != ctx.data.get(CONF_BLE_DEVICE_NAME):
        raise BedNotConnectedError("intex_gatt")
    return IntexController(ctx.coordinator, profile)
