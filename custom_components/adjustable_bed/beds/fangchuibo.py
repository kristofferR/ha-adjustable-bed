"""纺锤波 (Fangchuibo) mattress: firmness, mode and layout over one link."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from functools import cache
from typing import TYPE_CHECKING, Any, Final, get_args

from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import EntityCategory

from ..card import CARD_FIRMNESS
from ..codec import fangchuibo as wire
from ..command_scheduler import note_frame_skipped
from ..controller_state import StateKey, StateUpdate
from ..errors import BedCommandTimedOutError, BedNotConnectedError, invalid
from ..profiles import fangchuibo as app
from .aireloom_adapt.mattress import MattressController
from .base import BedController, require_controller
from .entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from .lifecycle import ControllerSession

SIDES: Final[tuple[wire.Side, ...]] = get_args(wire.Side.__value__)


def _key(side: wire.Side, what: str) -> str:
    return f"fangchuibo_{what}" if side == "both" else f"fangchuibo_{side}_{what}"


FIRMNESS: Final = {side: StateKey[int | None](_key(side, "firmness")) for side in SIDES}
CURRENT: Final = {side: StateKey[int | None](_key(side, "current_firmness")) for side in SIDES}
MODE: Final = StateKey[str | None]("fangchuibo_mode")
LAYOUT: Final = StateKey[str | None]("fangchuibo_layout")
FIXED: Final = StateKey[bool | None]("fangchuibo_fixed_layout")
HARDWARE: Final = StateKey[int | None]("fangchuibo_hardware_version")
FIRMWARE: Final = StateKey[int | None]("fangchuibo_firmware_version")

MODES: Final = {"sleep": wire.Mode.SLEEP, "wake": wire.Mode.WAKE}
LAYOUTS: Final = {"single": True, "double": False}

type Step = Callable[[int], int]
# Each app button: its set-point, from the one the mattress reports.
_STEPS: Final[dict[str, tuple[str, Step]]] = {
    "softest": ("mdi:feather", lambda _: app.SOFTEST),
    "middle": ("mdi:circle-half-full", lambda _: app.MIDDLE),
    "firmest": ("mdi:wall", lambda _: app.FIRMEST),
    "firmer": ("mdi:plus", app.firmer),
    "softer": ("mdi:minus", app.softer),
}
_BUTTON_SIDES: Final = {_key(side, name): side for side in SIDES for name in _STEPS}


def _updates(state: wire.State) -> list[StateUpdate]:
    """What the mattress reports. The layout decides which firmness values apply."""
    values: dict[wire.Side, tuple[int, int]] = (
        # The app shows the left values for the single layout.
        {"both": (state.left, state.left_current)}
        if state.single
        else {
            "left": (state.left, state.left_current),
            "right": (state.right, state.right_current),
        }
    )
    levels = {side: tuple(map(app.level, pair)) for side, pair in values.items()}
    mode = next((name for name in ("wake", "sleep") if MODES[name] in state.mode), None)
    return [
        *(FIRMNESS[side](levels[side][0] if side in levels else None) for side in SIDES),
        *(CURRENT[side](levels[side][1] if side in levels else None) for side in SIDES),
        MODE(mode),
        LAYOUT("single" if state.single else "double"),
        FIXED(wire.Mode.FIXED_SINGLE in state.mode),
        HARDWARE(state.hardware),
        FIRMWARE(state.firmware),
    ]


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    report: asyncio.Future[wire.State] | None = None
    expected: bytes = b""
    acknowledged: asyncio.Event = field(default_factory=asyncio.Event)
    unanswered: bool = False


def _live(controller: BedController) -> FangchuiboController:
    return require_controller(controller, FangchuiboController)


def _button(side: wire.Side, name: str) -> ControllerButtonSpec:
    icon, step = _STEPS[name]
    key = _key(side, name)

    async def press(controller: BedController) -> None:
        await _live(controller).adjust(side, step, refused_in_wake=name == "softer")

    # Each press is one step from the last report, so presses queue.
    return ControllerButtonSpec(key, key, press, icon, key, cancel_movement=False)


@cache
def _buttons() -> tuple[ControllerButtonSpec, ...]:
    return (
        *(_button(side, name) for side in SIDES for name in _STEPS),
        ControllerButtonSpec(
            "fangchuibo_refresh",
            "fangchuibo_refresh",
            lambda controller: _live(controller).refresh(),
            "mdi:refresh",
            "fangchuibo_refresh",
            inspection=True,
            diagnostic=True,
            entity_registry_enabled_default=False,
        ),
    )


class FangchuiboController(MattressController):
    _link: _Link | None = None

    # --- Session ----------------------------------------------------------

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({wire.NOTIFY})

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        # Other products use this service too. Only a checked state proves the mattress,
        # and every control needs one.
        await self.refresh()

    @property
    def requires_connection_reset(self) -> bool:
        """An answer still on its way must not pass for the next command's report."""
        return self._link is not None and self._link.unanswered

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and link.client is self.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _check(self, link: _Link) -> None:
        if not self._current(link):
            note_frame_skipped()
            raise BedNotConnectedError

    def _ready(self) -> _Link:
        if (link := self._link) is None:
            note_frame_skipped()
            raise BedNotConnectedError
        self._check(link)
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._current(self._link):
                return
            self.on_disconnect()
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError
            found = {
                char.uuid: char
                for service in client.services
                if service.uuid == wire.SERVICE
                for char in service.characteristics
            }
            if not {wire.WRITE, wire.NOTIFY} <= found.keys():
                raise BedNotConnectedError("fangchuibo_receiver")
            link = self._link = _Link(
                client,
                self._coordinator.connection_generation,
                found[wire.WRITE],
                found[wire.NOTIFY],
            )

            def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._current(link):
                    self._receive(link, bytes(data))

            try:
                await client.start_notify(link.notify, receive)
                self._check(link)
            except BaseException:
                self.on_disconnect()
                raise

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            if link.report is not None:
                link.report.cancel()
            link.acknowledged.set()

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            self.on_disconnect()
            if link is not None and link.client.is_connected:
                await link.client.stop_notify(link.notify)

    def _receive(self, link: _Link, data: bytes) -> None:
        self.forward_raw_notification(wire.NOTIFY, wire.without_point_key(data))
        if data == link.expected:
            link.acknowledged.set()
        if (state := wire.parse_state(data)) is None:
            return
        self.forward_controller_state_updates(*_updates(state))
        if link.report is not None and not link.report.done():
            link.report.set_result(state)

    async def _send(self, link: _Link, frame: bytes, *, track: bool = True) -> None:
        self._check(link)
        await self._write_gatt_with_retry(
            wire.WRITE,
            frame,
            response=False,
            characteristic=link.write,
            expected_client=link.client,
            before_write=lambda: self._check(link),
            track_command_write=track,
            settle_write=True,
            write_timeout=app.WRITE_TIMEOUT,
        )
        if self._coordinator.cancel_command.is_set():
            raise asyncio.CancelledError

    async def _read(self, link: _Link) -> wire.State:
        report = link.report = asyncio.get_running_loop().create_future()
        try:
            link.unanswered = True
            await self._send(link, wire.READ_STATE, track=False)
            async with asyncio.timeout(app.REPLY_SECONDS):
                state = await report
            link.unanswered = False
            return state
        except TimeoutError:
            self._check(link)
            raise BedCommandTimedOutError from None
        except asyncio.CancelledError:
            # A dropped link cancels the report, not this task.
            if report.cancelled() and not self._current(link):
                raise BedNotConnectedError from None
            raise
        finally:
            link.report = None

    async def refresh(self) -> None:
        await self._read(self._ready())

    async def _change(self, build: Callable[[wire.State], bytes]) -> None:
        """Write one frame made from a fresh report, then show the report after it."""
        link = self._ready()
        try:
            frame = build(await self._read(link))
        except BaseException:
            note_frame_skipped()
            raise
        link.acknowledged.clear()
        link.expected = wire.acknowledgement(frame)
        await self._send(link, frame)
        with suppress(TimeoutError):
            async with asyncio.timeout(app.ACK_SECONDS):
                await link.acknowledged.wait()
        await asyncio.sleep(app.READ_DELAY)
        await self._read(link)

    # --- Controls ---------------------------------------------------------

    async def adjust(self, side: wire.Side, step: Step, *, refused_in_wake: bool) -> None:
        def build(state: wire.State) -> bytes:
            if state.single != (side == "both"):
                raise invalid("fangchuibo_layout")
            if refused_in_wake and wire.Mode.WAKE in state.mode:
                raise invalid("fangchuibo_wake")
            return wire.set_points(side, step(state.left), step(state.right))

        await self._change(build)

    async def set_level(self, side: wire.Side, level: int) -> None:
        def build(state: wire.State) -> bytes:
            targets = {"left": (state.left,), "right": (state.right,)}.get(
                side, (state.left, state.right)
            )
            if state.single != (side == "both"):
                raise invalid("fangchuibo_layout")
            # The app refuses a softer step in wake mode. A lower level is several.
            if wire.Mode.WAKE in state.mode and any(value < target for target in targets):
                raise invalid("fangchuibo_wake")
            return wire.set_points(side, value, value)

        value = app.set_point(level)
        await self._change(build)

    async def set_mode(self, option: str) -> None:
        await self._change(lambda state: wire.mode(state.mode, MODES[option]))

    async def set_layout(self, option: str) -> None:
        def build(state: wire.State) -> bytes:
            if wire.Mode.FIXED_SINGLE in state.mode:
                raise invalid("fangchuibo_fixed_layout")
            return wire.layout(state.mode, single=LAYOUTS[option])

        await self._change(build)

    # --- Entities ---------------------------------------------------------

    def _available(self, side: wire.Side) -> bool:
        """The layout the mattress reports has either one control set or two."""
        layout = self._coordinator.controller_state.get(LAYOUT)
        return layout is None or (layout == "single") == (side == "both")

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return tuple(
            f"controller_number_{key}" for side, key in FIRMNESS.items() if not self._available(side)
        )

    def controller_button_available(self, key: str) -> bool:
        side = _BUTTON_SIDES.get(key)
        return side is None or self._available(side)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return _buttons()

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        def spec(side: wire.Side) -> ControllerNumberSpec:
            key = FIRMNESS[side]
            return ControllerNumberSpec(
                key,
                key,
                key,
                app.LEVEL_MIN,
                app.LEVEL_MAX,
                1,
                lambda controller, level: _live(controller).set_level(side, int(level)),
                cancel_running=False,
                card=CARD_FIRMNESS,
            )

        return tuple(map(spec, SIDES))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                MODE,
                MODE,
                MODE,
                tuple(MODES),
                lambda controller, option: _live(controller).set_mode(option),
                cancel_running=False,
            ),
            ControllerSelectSpec(
                LAYOUT,
                LAYOUT,
                LAYOUT,
                tuple(LAYOUTS),
                lambda controller, option: _live(controller).set_layout(option),
                available_fn=lambda controller: (
                    not _live(controller)._coordinator.controller_state.get(FIXED)
                ),
                cancel_running=False,
                entity_category=EntityCategory.CONFIG,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            *(
                ControllerStateSensorSpec(
                    key,
                    key,
                    key,
                    "mdi:gauge",
                    entity_registry_enabled_default=True,
                    card=CARD_FIRMNESS,
                    state_class=SensorStateClass.MEASUREMENT,
                    entity_category=None,
                )
                for key in CURRENT.values()
            ),
            ControllerStateSensorSpec(HARDWARE, HARDWARE, HARDWARE, "mdi:chip"),
            ControllerStateSensorSpec(FIRMWARE, FIRMWARE, FIRMWARE, "mdi:chip"),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        state = self._coordinator.controller_state
        return {"layout": state.get(LAYOUT), "fixed_layout": state.get(FIXED)}
