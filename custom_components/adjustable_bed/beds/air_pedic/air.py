"""Air-Pedic mattress sessions, with one pressure transaction per pump."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, ClassVar, Final

from ...app_session import app_session
from ...card import CardPlacement, CardSection
from ...codec import air_pedic as wire
from ...codec.myisense import PUMP_SERVICE, WRITE
from ...codec.personal_comfort import Side, ra_status
from ...controller_state import StateKey
from ...errors import failed, invalid
from ...profiles.air_pedic import Profile
from ..base import BedController, require_controller
from ..cancellation import cancellable, settled
from ..entity_specs import ControllerButtonSpec, ControllerNumberSpec, ControllerStateSensorSpec
from ..personal_comfort.air import ADJUSTMENT, RA_STATUS
from ..personal_comfort.session import Owner
from .session import Session

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_CARD = CardPlacement(CardSection.FIRMNESS)
# The app shows the opposite side when viewed from the foot of the bed.
_DISPLAY: Final[dict[Side, Side]] = {"left": "right", "right": "left"}
_KEYS: Final = {
    (display, zone): StateKey[int | None](f"air_pedic_{display}_{zone}")
    for display in _DISPLAY.values()
    for zone in ("middle", "ends")
}


@dataclass(slots=True)
class _Layout:
    ports: int = 0
    selected: Side = "left"


async def _set(ctrl: BedController, value: float, *, side: Side, zone: str) -> None:
    await require_controller(ctrl, Mattress).set_pressures(
        side, value if zone == "middle" else None, value if zone == "ends" else None
    )


class Mattress(Session):
    # The side the app shows for each receiver side.
    display: ClassVar[dict[Side, Side]] = _DISPLAY
    encode = staticmethod(wire.anm)
    encode_target = staticmethod(wire.anm_target)

    def __init__(self, coordinator: AdjustableBedCoordinator, profile: Profile) -> None:
        super().__init__(coordinator, profile)
        self.layout = app_session(
            coordinator.hass, coordinator.address, ("air_pedic", profile.key), _Layout
        )
        self.ras = profile.service == PUMP_SERVICE
        self.maximum = 99 if self.ras else 50
        self.values: dict[Side, wire.Pressure] = {}
        self._buffer = bytearray()
        self._request: int | None = None
        self._ready = asyncio.Event()
        self._complete = asyncio.Event()
        self._watchdog: float | None = None
        self._running = False
        self._status: str | None = None
        self._verified = False
        self._reset = False
        self._stop_epoch: int | None = None

    @property
    def requires_connection_reset(self) -> bool:
        return self._reset

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[()]:
        return ()

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return not self.ras

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return not self.ras

    @property
    def controller_entity_discovery_complete(self) -> bool:
        return self.ras or self._verified or self.layout.ports != 0

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key,
                key,
                key,
                10,
                self.maximum,
                1,
                partial(_set, side=self.display[shown], zone=zone),
                card=_CARD,
            )
            for (shown, zone), key in _KEYS.items()
            if zone == "middle"
            or self.ras
            or (self.controller_entity_discovery_complete and self.layout.ports != 2)
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "air_pedic_adjustment",
                "personal_comfort_adjustment",
                ADJUSTMENT,
                "mdi:air-filter",
                entity_registry_enabled_default=True,
                card=_CARD,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "air_pedic_refresh",
                "Refresh firmness",
                lambda c: require_controller(c, Mattress).refresh(),
                diagnostic=True,
                inspection=True,
                translation_key="air_pedic_refresh",
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "route": self.profile.key,
            "ports": self.layout.ports if not self.ras else None,
            "verified": self._verified,
        }

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._verified = False
        self.values.clear()
        self._buffer.clear()
        self._ready.set()
        self._complete.set()
        self.forward_controller_state_updates(ADJUSTMENT(None), *(k(None) for k in _KEYS.values()))

    def _state(self, state: str) -> None:
        self._status = state
        self.forward_controller_state_updates(ADJUSTMENT(state))

    def _publish(self, side: Side, value: wire.Pressure) -> None:
        self.values[side] = value
        self.forward_controller_state_updates(
            *(
                _KEYS[self.display[side], zone](min(self.maximum, max(10, raw)))
                for zone, raw in (("middle", value.middle), ("ends", value.ends))
                if raw is not None
            )
        )

    def port_count(self, frame: bytes) -> int:
        return frame[1]

    def kept(self, current: wire.Pressure) -> wire.Pressure:
        """The levels sent for a zone the caller leaves as it is."""
        return current

    def receive(self, uuid: str, packet: bytes) -> None:
        if self.ras:
            if uuid == wire.ras_read(None):
                if len(packet) != 2 or (status := ra_status(packet)) is None:
                    return
                state = RA_STATUS.get(status, "unknown")
                busy = state not in ("idle", "error", "unknown")
                if self._running and not busy:
                    self._complete.set()
                self._running = busy
                for side, display in self.display.items():
                    if state.startswith(side):
                        state = state.replace(side, display, 1)
                        break
                self._state(state)
            elif (value := wire.ras_pressure(packet)) is not None:
                for side in wire.SIDES:
                    if uuid == wire.ras_read(side):
                        self._publish(side, value)
                        break
            return
        for frame in wire.packets(self._buffer, packet):
            op = frame[2]
            if self._request == wire.PORTS:
                if self._ready.is_set():
                    continue
                self.layout.ports = self.port_count(frame)
                self._verified = True
                self._ready.set()
                continue
            if (self.port_count(frame) == 2) != (self.layout.ports == 2):
                continue
            if frame[7] in (2, 3) and frame[7] != wire.SIDES[self.layout.selected]:
                continue
            if op == wire.PRESSURE:
                for side in wire.SIDES:
                    self._publish(side, wire.pressure(frame, side, self.layout.ports))
                if self._request == wire.PRESSURE:
                    self._ready.set()
            elif self._request == wire.RESERVE and op == wire.RESERVE:
                self._ready.set()
            elif self._request == wire.STOP and op in (wire.STOP, wire.BUSY):
                self._state("idle")
            elif self._running:
                if op == wire.COMPLETE:
                    self._complete.set()
                    self._state("idle")
                elif op == wire.RUNNING and self._watchdog is None:
                    self._watchdog = asyncio.get_running_loop().time() + 90

    async def _read(self, owner: Owner, side: Side | None, *, cleanup: bool = False) -> None:
        uuid = wire.ras_read(side)
        async with self._ble_lock:
            self.check_owner(owner, cleanup=cleanup)
            async with asyncio.timeout(5):
                data = await owner.client.read_gatt_char(self.role(owner, uuid, read=True))
            self.check_owner(owner, cleanup=cleanup)
            if len(data) != (2 if side is None else 3):
                raise failed("air_pedic_reply")
            self.receive(uuid, bytes(data))

    async def _request_anm(self, owner: Owner, op: int, *, cleanup: bool = False) -> None:
        def arm() -> None:
            self._request = op
            self._ready.clear()

        try:
            async with asyncio.timeout(15):
                await self.transmit(
                    owner,
                    wire.ANM_WRITE,
                    self.encode(self.layout.ports, op, self.layout.selected),
                    command=False,
                    cleanup=cleanup,
                    on_submit=arm,
                )
                if not self._ready.is_set():
                    await cancellable(self._ready.wait(), None if cleanup else owner.cancel)
                self.check_owner(owner, cleanup=cleanup)
        finally:
            if self._request == op and not self._ready.is_set():
                # The next operation cannot identify a late, unnumbered reply.
                self._reset = True
            self._request = None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        owner = self.capture()
        self.role(owner, self.profile.write)
        if self.ras:
            for side in wire.SIDES:
                self.role(owner, WRITE[side])
            for _, uuid in self.profile.notifications:
                self.role(owner, uuid, read=True)
        await self.subscribe(owner)
        if not self.ras and not self._subscriptions:
            raise invalid(
                "action_rejected", reason="The ANM pressure notification channel is missing"
            )
        await self.refresh()

    async def refresh(self) -> None:
        owner = self.capture()
        if self.ras:
            await self._read(owner, None)
            if not self._running:
                for side in wire.SIDES:
                    await self._read(owner, side)
            self._verified = True
        else:
            if self.layout.ports:
                await self._request_anm(owner, wire.PRESSURE)
            await self._request_anm(owner, wire.PORTS)
            await self._request_anm(owner, wire.PRESSURE)
            self._state("idle")

    @property
    def diagnostic_poll_interval(self) -> float:
        return 0.5

    async def async_refresh_diagnostics(self) -> None:
        owner = self.capture()
        if self.ras:
            await self._read(owner, None)
            if not self._running:
                await self._read(owner, self.layout.selected)
        else:
            await self._request_anm(owner, wire.PRESSURE)

    def validate_targets(self, middle: float | None, ends: float | None) -> None:
        if middle is None and ends is None:
            raise invalid("action_rejected", reason="Choose a firmness target")
        if ends is not None and not self.ras and self.layout.ports == 2:
            raise invalid("not_supported_by_bed", feature="head and foot firmness")
        for value in (middle, ends):
            if value is not None and (
                not float(value).is_integer() or not 10 <= value <= self.maximum
            ):
                raise invalid(
                    "action_rejected",
                    reason=f"Choose whole firmness levels from 10 to {self.maximum}",
                )

    async def set_display_pressures(
        self, sleeper: Side, middle: float | None, ends: float | None
    ) -> None:
        await self.set_pressures(self.display[sleeper], middle, ends)

    async def set_pressures(self, side: Side, middle: float | None, ends: float | None) -> None:
        owner = self.capture()
        self.validate_targets(middle, ends)
        if not self._verified or self._reset:
            raise failed("air_pedic_reply")
        self._stop_epoch = None
        self.layout.selected = side
        if self.ras:
            await self._read(owner, None)
            if self._status != "idle":
                raise invalid(
                    "action_rejected",
                    reason="Wait for the pump to be idle before changing firmness",
                )
            await self._read(owner, side)
        else:
            await self._request_anm(owner, wire.PRESSURE)
        current = self.values[side]
        kept = self.kept(current)
        target = wire.Pressure(
            kept.middle if middle is None else int(middle),
            kept.ends if ends is None else int(ends),
        )
        self.validate_targets(target.middle, target.ends)
        if target == current and (self.ras or self.layout.ports != 2):
            return
        self._complete.clear()
        self._watchdog = None
        self._submitted = False
        try:
            async with asyncio.timeout(120):
                if self.ras:
                    await self._adjust_ras(owner, side, target)
                else:
                    await self._adjust_anm(owner, side, target, current)
        except BaseException:
            if self._submitted:
                await settled(
                    self._stop(
                        owner,
                        side,
                        watchdog=(
                            self._watchdog is not None
                            and asyncio.get_running_loop().time() >= self._watchdog
                        ),
                    )
                )
            raise
        finally:
            self._running = False
        if self.ras:
            await self._read(owner, side)
        else:
            await self._request_anm(owner, wire.PRESSURE)
            await self._request_anm(owner, wire.PRESSURE)

    async def _adjust_ras(self, owner: Owner, side: Side, target: wire.Pressure) -> None:
        current = self.values[side]

        def arm() -> None:
            if self._status != "idle" or self.values[side] != current:
                raise failed("air_pedic_reply")
            self._submitted = True

        await self.transmit(owner, *wire.ras_target(side, target), on_submit=arm)
        await self.pause(owner, 0.1)
        while True:
            await self._read(owner, None)
            if self._status in ("error", "unknown"):
                raise failed("air_pedic_reply")
            if self._complete.is_set():
                return
            if not self._running:
                await self._read(owner, side)
                if self.values[side] == target:
                    return
            await self.pause(owner, 0.5)

    async def _adjust_anm(
        self, owner: Owner, side: Side, target: wire.Pressure, current: wire.Pressure
    ) -> None:
        await self._request_anm(owner, wire.RESERVE)

        def dispatch() -> bytes:
            # Two-port direction uses live pressure. Never overwrite a changed
            # companion zone with an obsolete value from the preflight read.
            live = self.values[side]
            if self.layout.ports != 2 and live != current:
                raise failed("air_pedic_reply")
            self._submitted = True
            self._running = True
            self._state("adjusting")
            return self.encode_target(self.layout.ports, side, target, live)

        await self.transmit(owner, wire.ANM_WRITE, b"", command_factory=dispatch)
        loop = asyncio.get_running_loop()
        while not self._complete.is_set():
            remaining = self._watchdog - loop.time() if self._watchdog is not None else 5
            if remaining <= 0:
                raise TimeoutError
            try:
                async with asyncio.timeout(min(5, remaining)):
                    await cancellable(self._complete.wait(), owner.cancel)
            except TimeoutError:
                if self._watchdog is not None and loop.time() >= self._watchdog:
                    raise
                async with asyncio.timeout_at(self._watchdog):
                    await self._request_anm(owner, wire.PRESSURE)
        self.check_owner(owner)

    async def _stop(self, owner: Owner, side: Side, *, watchdog: bool = False) -> None:
        start = asyncio.get_running_loop().time()
        self._request = wire.STOP
        try:
            uuid, data = (
                wire.ras_stop()
                if self.ras
                else (wire.ANM_WRITE, self.encode(self.layout.ports, wire.STOP, side))
            )
            await self.transmit(
                owner, uuid, data, cleanup=True, count=1 if watchdog else 4, interval=300
            )
            if owner.cancel.is_set() or self._coordinator.stop_epoch != owner.stop_epoch:
                self._stop_epoch = self._coordinator.stop_epoch
            if not self.ras and self._status == "adjusting":
                self._state("unknown")
            if not watchdog:
                await asyncio.sleep(max(0, start + 1 - asyncio.get_running_loop().time()))
            if self.ras:
                await self._read(owner, side, cleanup=True)
            else:
                await self._request_anm(owner, wire.PRESSURE, cleanup=True)
        finally:
            self._request = None

    async def stop_all(self) -> None:
        if self._stop_epoch is not None and self._stop_epoch == self._coordinator.stop_epoch:
            self._stop_epoch = None
            return
        await settled(self._stop(self.capture(), self.layout.selected))

    async def _unsupported(self) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = _unsupported

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    program_memory = preset_memory
