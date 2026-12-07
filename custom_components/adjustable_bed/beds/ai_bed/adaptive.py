"""AI Bed and MPE Smart Bedding adaptive mattress controls on the validated receiver link."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import time
from functools import partial
from time import monotonic
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.const import UnitOfTime

from ...codec import ai_bed_adaptive as codec
from ...command_scheduler import note_frame_skipped
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles.ai_bed import ADAPTIVE_ZONES
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
)
from .controller import Link, MpeV2Controller, pause

if TYPE_CHECKING:
    from ..builder import BuildContext

SIDES: Final = ("left", "right")
MODES: Final[tuple[codec.Mode, ...]] = ("auto", "sleep_aid", "floating")
ADJUSTMENT: Final = ("standard", "light", "experience")
ADJUSTMENT_STATE = StateKey[str | None]("mpe_adjustment_mode")
ZONE_STATES: Final = {
    (side, zone): StateKey[int | None](f"mpe_{name}_{zone}_firmness")
    for side, name in enumerate(SIDES)
    for zone in ADAPTIVE_ZONES
}
MODE_STATES: Final = {
    (side, mode): StateKey[bool | None](f"mpe_{name}_{mode}")
    for side, name in enumerate(SIDES)
    for mode in MODES
}
COUNTDOWN_STATES: Final = tuple(
    StateKey[int | None](f"mpe_{side}_adaptive_countdown") for side in SIDES
)
# After a mode press the apps ignore reported mode states for five seconds.
MODE_LOCK_SECONDS: Final = 5


async def set_zone(controller: BedController, value: float, *, side: int, zone: str) -> None:
    await require_controller(controller, MpeAdaptiveController).set_firmness(side, {zone: value})


async def set_mode(controller: BedController, enabled: bool, *, side: int, mode: codec.Mode) -> None:
    await require_controller(controller, MpeAdaptiveController).set_adaptive_mode(side, mode, enabled)


async def set_adjustment(controller: BedController, option: str) -> None:
    await require_controller(controller, MpeAdaptiveController).set_adjustment(option)


class MpeAdaptiveController(MpeV2Controller):
    def __init__(self, ctx: BuildContext) -> None:
        super().__init__(ctx)
        self._h122 = ctx.variant == "h122"
        # AI Bed shows the right mode controls and countdown only for H122.
        # MPE Smart Bedding entries keep the controls they were released with.
        self._right_modes = self._h122 or self._is_mpe_app
        self._reset_monitor()

    def _reset_monitor(self) -> None:
        self._receiver = codec.Receiver()
        self._modes: list[tuple[int, ...]] = [(), ()]
        self._pending_mode_sides: set[int] = set()
        self._mode_lock_until = float("-inf")
        self._countdowns: tuple[int, ...] = ()
        self._published_countdowns: tuple[int, ...] = ()
        self._hardness: tuple[int, ...] = ()
        self._secondary: tuple[int, ...] = ()
        self._last_hardness = float("-inf")
        self._last_secondary = float("-inf")

    @property
    def supports_stop_all(self) -> bool:
        # Firmness commands submit targets. This route has no motor STOP frame.
        return False

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        # The apps' sliders move freely and round to a step of five on release,
        # so a slider can also show a reported value between those steps.
        return tuple(
            ControllerNumberSpec(
                str(key), str(key), key, 15, 100, 1, partial(set_zone, side=side, zone=zone),
            )
            for (side, zone), key in ZONE_STATES.items()
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return tuple(
            ControllerSwitchSpec(
                str(key), str(key), partial(set_mode, side=side, mode=mode), state_key=key,
            )
            for (side, mode), key in MODE_STATES.items()
            if side == 0 or self._right_modes
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (ControllerSelectSpec(
            str(ADJUSTMENT_STATE), str(ADJUSTMENT_STATE), ADJUSTMENT_STATE, ADJUSTMENT, set_adjustment,
        ),)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                str(key), str(key), key, "mdi:timer-outline", UnitOfTime.SECONDS,
                entity_registry_enabled_default=True, entity_category=None,
            )
            for key in COUNTDOWN_STATES[: 2 if self._right_modes else 1]
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {
            **super().protocol_diagnostics,
            "adaptive_modes": self._modes,
            "adaptive_countdowns": self._countdowns,
            "adaptive_firmness": self._hardness,
            "adaptive_secondary": self._secondary,
        }

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        previous = self._link
        await super().start_notify(callback)
        link = self._live()
        if link is not previous:
            self._spawn(self._adaptive_heartbeat(link))

    async def _adaptive_heartbeat(self, link: Link) -> None:
        packet = codec.heartbeat()
        while not await pause(15, link.dead):
            try:
                if not await self._send(link, packet, heartbeat=True):
                    return
            except (BleakError, TimeoutError):
                return

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._reset_monitor()
        self.forward_controller_state_updates(
            *(key(None) for key in ZONE_STATES.values()),
            *(key(None) for key in MODE_STATES.values()),
            *(key(None) for key in COUNTDOWN_STATES),
            ADJUSTMENT_STATE(None),
        )

    def _publish_pending_modes(self) -> None:
        state = self._coordinator.controller_state
        updates = []
        for side in sorted(self._pending_mode_sides):
            auto, sleep, _ = self._modes[side]
            for mode, enabled in zip(MODES, (auto == 1, sleep == 1, sleep == 2), strict=True):
                key = MODE_STATES[side, mode]
                if state.get(key) is not enabled:
                    updates.append(key(enabled))
        self._pending_mode_sides.clear()
        if updates:
            self.forward_controller_state_updates(*updates)

    def _receive(self, link: Link, data: bytes) -> None:
        super()._receive(link, data)
        plaintext = self._receiver.receive(data)
        if plaintext is None:
            return
        report = codec.parse_monitor(plaintext, h122=self._h122)
        now = monotonic()
        for side, modes in enumerate((report.left_modes, report.right_modes)):
            if modes:
                self._modes[side] = modes
                # A report that arrives during the lock never reaches the switches.
                if now >= self._mode_lock_until:
                    self._pending_mode_sides.add(side)
        if report.countdowns:
            self._countdowns = report.countdowns
        if (
            all(value <= 10 for modes in self._modes for value in modes)
            and all(value <= 900 for value in self._countdowns)
        ):
            if self._countdowns != self._published_countdowns:
                self._published_countdowns = self._countdowns
                self.forward_controller_state_updates(*(
                    key(value) for key, value in zip(COUNTDOWN_STATES, self._countdowns, strict=True)
                ))
            if self._pending_mode_sides:
                self._publish_pending_modes()
        values = report.manual
        if report.hardness and now - self._last_hardness >= 0.2:
            self._last_hardness = now
            values = report.hardness
        if values:
            self._hardness = values
            # Manual adjustment shows each value capped at 100.
            self.forward_controller_state_updates(*(
                key(min(value, 100))
                for (side, zone), key in ZONE_STATES.items()
                for value in (values[6 * side + ADAPTIVE_ZONES[zone]],)
            ))
        if report.secondary and now - self._last_secondary >= 0.2:
            self._last_secondary = now
            self._secondary = report.secondary

    def firmness_command(self, side: int, zones: Mapping[str, float]) -> tuple[bytes, dict[str, int]]:
        if side not in (0, 1) or not zones or zones.keys() - ADAPTIVE_ZONES.keys():
            raise ValueError("Choose at least one firmness zone on one side")
        values = {zone: max(15, min(100, int(value / 5 + 0.5) * 5)) for zone, value in zones.items()}
        slots = [0] * 12
        for zone, value in values.items():
            slots[6 * side + ADAPTIVE_ZONES[zone]] = value
        try:
            return codec.manual(tuple(slots), self._h122), values
        except codec.AdaptiveChecksumError as error:
            raise invalid("mpe_adaptive_checksum") from error

    async def set_firmness(self, side: int, zones: Mapping[str, float]) -> None:
        packet, values = self.firmness_command(side, zones)
        link = self._live()
        with self.sent_state(
            *(ZONE_STATES[side, zone](value) for zone, value in values.items()),
            is_current=lambda: self._current(link),
        ):
            await self._send(link, packet, self._coordinator.cancel_command)

    async def set_adaptive_mode(self, side: int, mode: codec.Mode, enabled: bool) -> None:
        link = self._live()
        self._mode_lock_until = monotonic() + MODE_LOCK_SECONDS
        self._pending_mode_sides.discard(side)
        cancel = self._coordinator.cancel_command
        packet = codec.mode(mode, side, enabled)
        updates = {mode: enabled}
        if mode != "auto":
            updates["floating" if mode == "sleep_aid" else "sleep_aid"] = False
        with self.sent_state(
            *(MODE_STATES[side, name](value) for name, value in updates.items()),
            is_current=lambda: self._current(link),
        ):
            if not await self._send(link, packet, cancel) or await pause(2, link.dead, cancel):
                note_frame_skipped()
                return
            await self._send(link, packet, cancel)

    async def set_adjustment(self, option: str) -> None:
        link = self._live()
        with self.sent_state(ADJUSTMENT_STATE(option), is_current=lambda: self._current(link)):
            await self._send(link, codec.adjustment(ADJUSTMENT.index(option)),
                             self._coordinator.cancel_command)

    async def set_sleep_schedule(self, start: time, end: time) -> None:
        try:
            packet = codec.schedule(start, end)
        except codec.AdaptiveChecksumError as error:
            raise invalid("mpe_adaptive_checksum") from error
        await self._send(self._live(), packet, self._coordinator.cancel_command)
