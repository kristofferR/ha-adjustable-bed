"""One Neuma receiver, two chambers and a shared, untagged read characteristic."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from functools import partial
from time import time
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError

from ..bluetooth_transport import advertised_local_name
from ..card import CARD_FIRMNESS
from ..codec import neuma as wire
from ..codec.neuma import SIDES, Side
from ..command_scheduler import current_command_context
from ..const import CONF_PRODUCT_TYPE
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..profiles.neuma import NEUMA, NeumaProfile
from .base import BedController, ProfileExecution, require_controller
from .cancellation import cancellable
from .entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.components.bluetooth import BluetoothServiceInfoBleak

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession


PRESSURE: Final = {s: StateKey[int | None](f"neuma_{s}_pressure") for s in SIDES}
TARGET: Final = {s: StateKey[int | None](f"neuma_{s}_target") for s in SIDES}
FAVORITE: Final = {s: StateKey[int | None](f"neuma_{s}_favorite") for s in SIDES}
RESULT: Final = {s: StateKey[str | None](f"neuma_{s}_adjustment") for s in SIDES}


def _role(client: BleakClient, service: str, uuid: str, prop: str) -> BleakGATTCharacteristic:
    group = client.services.get_service(service)
    char = group.get_characteristic(uuid) if group else None
    if char is None or prop not in char.properties:
        raise BedNotConnectedError("neuma_receiver")
    return char


def _verify_link(client: BleakClient, address: str) -> None:
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("neuma_receiver")
    _role(client, wire.SERVICE, wire.WRITE, "write")
    _role(client, wire.READ_SERVICE, wire.READ, "read")


def verify_receiver(
    client: BleakClient, address: str, info: BluetoothServiceInfoBleak | None
) -> None:
    """Even manual setup must identify the receiver before allowing any write."""
    if (
        info is None
        or info.address.casefold() != address.casefold()
        or wire.SERVICE not in (uuid.lower() for uuid in info.service_uuids)
        or not NEUMA.matches(info.device.name, advertised_local_name(info))
    ):
        raise BedNotConnectedError("neuma_receiver")
    _verify_link(client, address)


async def _select(ctrl: BedController, value: float, *, side: Side) -> None:
    require_controller(ctrl, NeumaController).select(side, value)


async def _press(ctrl: BedController, *, side: Side, action: str) -> None:
    await require_controller(ctrl, NeumaController).press(side, action)


async def _refresh(ctrl: BedController) -> None:
    await require_controller(ctrl, NeumaController).refresh()


class NeumaController(ProfileExecution[NeumaProfile], BedController):
    profile = NEUMA

    def __init__(self, coordinator: AdjustableBedCoordinator, size: str | None) -> None:
        super().__init__(coordinator)
        self._size = size
        self._session: ControllerSession | None = None
        self._pressure: dict[Side, int | None] = {}
        self._target: dict[Side, int] = {}
        self._favorites: dict[Side, int] = {}
        self._active = False
        self._busy_until = 0.0
        self._reset = False
        self._retired = False
        self._startup_cancel: asyncio.Event | None = None

    @property
    def requires_connection_reset(self) -> bool:
        return self._reset

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.WRITE

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({wire.READ})

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def stop_all(self) -> None:
        """The scheduler cancels polling. This receiver has no stop frame."""

    async def _unsupported(self, memory_num: int = 0) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_back_up = move_back_down = _unsupported
    move_legs_up = move_legs_down = move_feet_up = move_feet_down = _unsupported
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                TARGET[s],
                TARGET[s],
                TARGET[s],
                10,
                100,
                10,
                partial(_select, side=s),
                cancel_running=False,
                card=CARD_FIRMNESS,
            )
            for s in SIDES
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                key,
                key,
                key,
                icon,
                card=CARD_FIRMNESS,
                entity_registry_enabled_default=True,
                entity_category=None,
            )
            for side in SIDES
            for key, icon in (
                (PRESSURE[side], "mdi:gauge"),
                (FAVORITE[side], "mdi:heart-outline"),
                (RESULT[side], "mdi:progress-check"),
            )
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "neuma_refresh",
                "Refresh pressure",
                _refresh,
                translation_key="neuma_refresh",
                diagnostic=True,
                inspection=True,
                cancel_movement=False,
            ),
            *(
                ControllerButtonSpec(
                    key,
                    label,
                    partial(_press, side=side, action=action),
                    translation_key=key,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    cancel_movement=False,
                )
                for side in SIDES
                for action, label in (
                    ("apply", f"Apply {side} firmness"),
                    ("save", f"Save {side} favorite"),
                    ("recall", f"Recall {side} favorite"),
                )
                for key in (f"neuma_{side}_{action}",)
            ),
        )

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        # A selection can outlive the idle disconnect, but never starts a write.
        state: dict[str, object] = dict(self._favorites)
        state.update((TARGET[s], v) for s, v in self._target.items())
        if self._busy_until > time():
            state["busy_until"] = self._busy_until
        return state

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        self._retired = False
        until = state.get("busy_until")
        now = time()
        self._busy_until = (
            until
            if isinstance(until, float) and now < until <= now + NEUMA.duration(10, 100, None)
            else 0.0
        )
        for values, keys in ((self._favorites, SIDES), (self._target, tuple(TARGET.values()))):
            values.clear()
            for side, key in zip(SIDES, keys, strict=True):
                value = state.get(key)
                if type(value) is int and value in wire.LEVELS:
                    values[side] = value

    def on_app_state_replaced(self) -> None:
        self._retired = True

    def _current(self) -> bool:
        return (
            self._session is not None
            and self._session.is_current()
            and self._coordinator.controller is self
        )

    @property
    def _cancel(self) -> asyncio.Event:
        return self._startup_cancel or self._coordinator.cancel_command

    def _live(self) -> BleakClient:
        client = self.client
        if client is None or not self._current():
            raise BedNotConnectedError()
        if self._cancel.is_set():
            raise asyncio.CancelledError
        return client

    async def _pause(self, seconds: float) -> None:
        await cancellable(asyncio.sleep(seconds), self._cancel)
        self._live()

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        # A standalone Connect must not inherit a previous command's STOP.
        if current_command_context() is None:
            self._startup_cancel = asyncio.Event()
        _verify_link(self._live(), session.address)
        await self._pause(NEUMA.connection_wait)
        for side in SIDES:
            self.forward_controller_state_updates(
                TARGET[side](self._target.get(side)),
                FAVORITE[side](self._favorites.get(side)),
                RESULT[side](None),
            )
        await self.refresh()
        await self._pause(NEUMA.ready_wait)
        self._startup_cancel = None

    def on_disconnect(self) -> None:
        self._session = None
        self._pressure.clear()
        self.forward_controller_state_updates(
            *(key(None) for side in SIDES for key in (PRESSURE[side], RESULT[side]))
        )

    async def _write(
        self,
        frame: bytes,
        *,
        command: bool,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        client = self._live()
        if self._reset:
            raise BedNotConnectedError()
        try:
            await self._write_gatt_with_retry(
                wire.WRITE,
                frame,
                response=True,
                track_command_write=command,
                expected_client=client,
                characteristic=_role(client, wire.SERVICE, wire.WRITE, "write"),
                settle_write=True,
                cancel_event=self._cancel,
                on_submit=on_submit,
                on_write=on_write,
                write_timeout=NEUMA.operation_timeout,
            )
        except TimeoutError:
            self._reset = True
            raise
        self._live()

    async def _query(self, frame: bytes, delay: float) -> bytes:
        """A reply belongs only to this successful query and this live connection."""
        try:
            await self._write(frame, command=False)
            await self._pause(delay)
            client = self._live()
            char = _role(client, wire.READ_SERVICE, wire.READ, "read")
            try:
                async with asyncio.timeout(NEUMA.operation_timeout):
                    data = await cancellable(client.read_gatt_char(char), self._cancel)
            except TimeoutError, asyncio.CancelledError:
                # A proxy can deliver a late response to the next read of this handle.
                self._reset = True
                raise
        except BleakError:
            self._live()
            return b""
        self._live()
        return bytes(data)

    async def _measure(self, side: Side) -> int | None:
        self._pressure[side] = None
        self.forward_controller_state_updates(PRESSURE[side](None))
        reply = b""
        for _ in range(NEUMA.pressure_cycles):
            reply = await self._query(wire.PRESSURE[side], NEUMA.pressure_delay)
        value = wire.pressure(reply) if self._busy_until <= time() else None
        self._pressure[side] = value
        self.forward_controller_state_updates(PRESSURE[side](value))
        return value

    async def refresh(self) -> None:
        for side in SIDES:
            await self._measure(side)

    def select(self, side: Side, value: float) -> None:
        self._live()
        if value not in wire.LEVELS:
            raise invalid("value_out_of_range", min=10, max=100, step=10)
        if self._target.get(side) != value:
            self._target[side] = int(value)
            self.forward_controller_state_updates(TARGET[side](int(value)), RESULT[side](None))

    def validate_button_press(self, key: str) -> None:
        if self._active or self._busy_until > time():
            raise invalid("neuma_busy")

    async def press(self, side: Side, action: str) -> None:
        self._live()
        self.validate_button_press(action)
        current = self._pressure.get(side)
        if action == "save":
            if current is None or self._target.get(side, current) != current:
                raise invalid("neuma_save")
            self._favorites[side] = current
            self.forward_controller_state_updates(FAVORITE[side](current))
            return
        target = (self._favorites if action == "recall" else self._target).get(side)
        if target is None:
            raise invalid(
                "neuma_missing_favorite" if action == "recall" else "neuma_missing_target"
            )
        if action == "recall" and self._target.get(side) == target:
            return
        self._active = True
        try:
            if current is None:
                current = await self._measure(side)
            if current is None:
                raise invalid("neuma_pressure")
            if current == target:
                return
            await self._adjust(side, current, target)
        finally:
            self._active = False

    async def _adjust(self, side: Side, current: int, target: int) -> None:
        duration = NEUMA.duration(current, target, self._size)
        deadline = 0.0

        def submitted() -> None:
            nonlocal deadline
            deadline = asyncio.get_running_loop().time() + duration
            # Without STOP the pump can keep running after cancellation or link loss.
            self._busy_until = time() + duration
            self._pressure[side] = None
            self.forward_controller_state_updates(PRESSURE[side](None), RESULT[side](None))

        def accepted() -> None:
            if not self._retired and self._target.get(side) != target:
                # A disconnect can precede the write callback and suppress sent_state.
                self._target[side] = target
                self._coordinator.save_app_state(self)

        result = "interrupted"
        try:
            with self.sent_state(TARGET[side](target), is_current=self._current):
                await self._write(
                    wire.firmness(side, target),
                    command=True,
                    on_submit=submitted,
                    on_write=accepted,
                )
            self.forward_controller_state_updates(RESULT[side]("adjusting"))
            timer = asyncio.timeout_at(deadline)
            try:
                async with timer:
                    for poll in range(1, duration + 3):
                        reply = await self._query(wire.STATUS[side], NEUMA.status_delay)
                        if (
                            poll > NEUMA.ignore_polls
                            and reply
                            and reply[0] == wire.COMPLETE[side]
                            and asyncio.get_running_loop().time() < deadline
                        ):
                            result = "confirmed"
                            return
                        await self._pause(NEUMA.poll_gap)
            except TimeoutError:
                if not timer.expired():
                    raise
            self._live()
            result = "estimated"
        finally:
            if result != "interrupted":
                self._busy_until = 0.0
            if deadline and self._current():
                self.forward_controller_state_updates(RESULT[side](result))


async def build_controller(ctx: BuildContext) -> NeumaController:
    return NeumaController(ctx.coordinator, ctx.data.get(CONF_PRODUCT_TYPE))
