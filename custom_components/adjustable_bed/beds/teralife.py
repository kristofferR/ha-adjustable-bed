"""One Teralife receiver with two massage sides. The mattress has no motors."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfFrequency

from ..card import CARD_MASSAGE
from ..codec import teralife as wire
from ..codec.teralife import SIDES, ZONES, Setting, Side, Target
from ..command_scheduler import note_frame_skipped
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, invalid
from .base import BedController, require_controller
from .cancellation import cancellable
from .entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator

# Host-side bounds, not protocol values: how long a zone change on a fresh link
# waits for the first report, and how long reports made before a zone change
# reached the mattress may still arrive.
_REPORT_WAIT: Final = 2.0
_REPORT_LAG: Final = 1.0

_SETTINGS: Final = {
    Setting.INTENSITY: ("intensity", "mdi:vibrate"),
    Setting.SPEED: ("speed", "mdi:speedometer"),
    Setting.PROGRAM: ("program", "mdi:playlist-play"),
}
LEVEL: Final = {
    (setting, side): StateKey[int | None](f"teralife_{side}_{name}")
    for setting, (name, _icon) in _SETTINGS.items() for side in SIDES
}
POWER: Final[dict[Target, StateKey[bool | None]]] = {
    target: StateKey[bool | None](f"teralife_{target}_power") for target in ("a", "b", "both")
}
ZONE: Final = {
    (side, zone): StateKey[bool | None](f"teralife_{side}_zone_{zone}")
    for side in SIDES for zone in ZONES
}
ACTIVE: Final = {
    (side, zone): StateKey[bool | None](f"teralife_{side}_zone_{zone}_active")
    for side in SIDES for zone in ZONES
}
REMAINING: Final = {side: StateKey[int | None](f"teralife_{side}_remaining") for side in SIDES}
QUANTILIFE: Final = StateKey[bool | None]("teralife_quantilife")
FREQUENCY: Final = StateKey[float | None]("teralife_quantilife_frequency")
_STATE: Final = (
    *LEVEL.values(), *POWER.values(), *ZONE.values(), *ACTIVE.values(), *REMAINING.values(),
    QUANTILIFE, FREQUENCY,
)


def _receiver(client: BleakClient) -> BleakGATTCharacteristic:
    """The one channel for writing and reports.

    Teralife looks for service AE01 and characteristic AE02. Controle Bioquântico
    also takes longer UUIDs that contain those digits, and the first match.
    """
    char = next(
        (
            char for service in client.services if "ae01" in service.uuid.lower()
            for char in service.characteristics if "ae02" in char.uuid.lower()
        ),
        None,
    )
    if (
        char is None
        or "write-without-response" not in char.properties
        or not {"notify", "indicate"}.intersection(char.properties)
    ):
        raise BedNotConnectedError("teralife_receiver")
    return char


def _zone_updates(keys: dict[tuple[Side, int], StateKey[bool | None]], mask: int) -> list[StateUpdate]:
    return [key(bool(mask & wire.zone_bit(*zone))) for zone, key in keys.items()]


def _with_bit(mask: int, bit: int, on: bool) -> int:
    return mask | bit if on else mask & ~bit


async def _set_level(ctrl: BedController, value: float, *, setting: Setting, side: Side) -> None:
    await require_controller(ctrl, TeralifeController).set_level(setting, side, round(value))


async def _set_power(ctrl: BedController, on: bool, *, target: Target) -> None:
    await require_controller(ctrl, TeralifeController).set_power(target, on)


async def _set_zone(ctrl: BedController, on: bool, *, side: Side, zone: int) -> None:
    await require_controller(ctrl, TeralifeController).set_zone(side, zone, on)


async def _set_quantilife(ctrl: BedController, on: bool) -> None:
    await require_controller(ctrl, TeralifeController).set_quantilife(on)


async def _press_timer(ctrl: BedController, *, target: Target) -> None:
    await require_controller(ctrl, TeralifeController).send(wire.timer(target))


class TeralifeController(BedController):
    """Settings latch on the mattress, which reports them all in its status."""

    _client: BleakClient | None = None
    _char: BleakGATTCharacteristic | None = None
    _status: wire.Status | None = None
    _status_raw = _continuation_raw = b""
    _ignored_length: int | None = None
    _timer_a: tuple[int, int] | None = None
    _mask: int | None = None
    _status_count = 0

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator)
        self._reported = asyncio.Event()
        # Zone bits Home Assistant just set, each with its value and expiry.
        self._sent_zones: dict[int, tuple[bool, float]] = {}

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.CHARACTERISTIC if self._char is None else self._char.uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "status": self._status_raw.hex(),
            "continuation": self._continuation_raw.hex(),
            "ignored_report_length": self._ignored_length,
        }

    # --- Link and reports ---

    def _live(self) -> tuple[BleakClient, BleakGATTCharacteristic]:
        client, char = self._client, self._char
        if client is None or char is None or self.client is not client or not client.is_connected:
            note_frame_skipped()
            raise BedNotConnectedError()
        return client, char

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self._ble_lock:
            client = self.client
            if client is None or not client.is_connected:
                raise BedNotConnectedError()
            if client is self._client:
                return
            char = _receiver(client)

            def receive(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if self._client is client and self.client is client:
                    self._handle_report(char.uuid, bytes(data))

            self._client, self._char = client, char
            try:
                await client.start_notify(char, receive)
            except BaseException:
                self._client = self._char = None
                raise

    async def stop_notify(self) -> None:
        async with self._ble_lock:
            client, char = self._client, self._char
            self._client = self._char = None
            if client is not None and char is not None and client.is_connected:
                await client.stop_notify(char)

    def on_disconnect(self) -> None:
        self._client = self._char = self._status = self._timer_a = None
        self._mask = None
        self._sent_zones.clear()
        self._reported.clear()
        self.forward_controller_state_updates(*(StateUpdate(key, None) for key in _STATE))

    def _handle_report(self, uuid: str, data: bytes) -> None:
        self.forward_raw_notification(uuid, data)
        report = wire.parse(data)
        if report is None:
            self._ignored_length = len(data)
            return
        if isinstance(report, wire.Continuation):
            self._continuation_raw = data
            self._timer_a = report.timer_a
            updates: list[StateUpdate] = []
            if (status := self._status) is not None:
                updates = [
                    self._remaining("a", status),
                    self._frequency(status, report.frequency_decimal),
                ]
        else:
            self._status_raw = data
            self._status = report
            self._status_count += 1
            self._mask = report.zones
            self._reported.set()
            updates = [
                *(LEVEL[key](value if value in wire.LEVELS else None) for key, value in report.levels.items()),
                *(POWER[side](on) for side, on in report.on.items()),
                POWER["both"](all(report.on.values())),
                *_zone_updates(ZONE, report.zones),
                # The app lights a zone only when it is both switched on and running.
                *_zone_updates(ACTIVE, report.zones & report.active),
                *(self._remaining(side, report) for side in SIDES),
                QUANTILIFE(report.quantilife),
                self._frequency(report, report.frequency[1]),
            ]
        # The mattress may repeat itself, and every update redraws every entity.
        shown = self._coordinator.controller_state
        self.forward_controller_state_updates(
            *(u for u in updates if u.key not in shown or shown[u.key] != u.value)
        )

    def _remaining(self, side: Side, status: wire.Status) -> StateUpdate:
        """Whole minutes, rounded up. The app hides the timer of a side that is off."""
        timer = status.timer_b if side == "b" else self._timer_a
        if timer is None or not status.on[side]:
            return REMAINING[side](None)
        minutes, seconds = timer
        return REMAINING[side](minutes + (seconds > 0))

    @staticmethod
    def _frequency(status: wire.Status, decimal: int) -> StateUpdate:
        if not status.quantilife:
            return FREQUENCY(None)
        return FREQUENCY(float(f"{status.frequency[0]}.{decimal}"))

    # --- Commands ---

    async def send(
        self, frame: bytes, *updates: StateUpdate, on_write: Callable[[], None] | None = None,
        assume: Callable[[wire.Status], wire.Status] | None = None,
    ) -> None:
        """Send one frame, then show ``updates`` until the next status report.

        A status that arrives during the write wins over what was asked for.
        ``assume`` applies a switch-off to the last status, which the short report
        is read against.
        """
        client, char = self._live()
        count = self._status_count

        def written() -> None:
            if on_write is not None:
                on_write()
            if assume is not None and self._status is not None and self._status_count == count:
                self._status = assume(self._status)

        with self.sent_state(
            *updates, is_current=lambda: self._client is client and self._status_count == count
        ):
            await self._write_gatt_with_retry(
                char.uuid, frame, response=False, characteristic=char,
                expected_client=client, settle_write=True, on_write=written,
            )

    async def write_command(
        self, command: bytes, repeat_count: int = 1, repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self.send(command)

    async def set_level(self, setting: Setting, side: Side, value: int) -> None:
        await self.send(wire.level(setting, side, value), LEVEL[setting, side](value))

    async def set_quantilife(self, on: bool) -> None:
        await self.send(
            wire.quantilife(on), QUANTILIFE(on), *(() if on else (FREQUENCY(None),)),
            assume=None if on else lambda status: replace(status, quantilife=False),
        )

    async def set_power(self, target: Target, on: bool) -> None:
        # Which sides start is the mattress's choice, so its next report corrects this.
        sides = [side for side in SIDES if target in (side, "both")]
        updates = [POWER[side](on) for side in sides]
        if target == "both" or not on:
            updates.append(POWER["both"](on))
        if not on:
            updates += [REMAINING[side](None) for side in sides]

        def switched_off(status: wire.Status) -> wire.Status:
            return replace(status, on={**status.on, **dict.fromkeys(sides, False)})

        await self.send(
            wire.POWER_ON if on else wire.power_off(target), *updates,
            assume=None if on else switched_off,
        )

    async def set_zone(self, side: Side, zone: int, on: bool) -> None:
        """Change one zone in the byte that sets all eight, so the others must be known."""
        bit = wire.zone_bit(side, zone)
        mask = _with_bit(await self._known_zones(), bit, on)
        loop = asyncio.get_running_loop()

        def written() -> None:
            # A report during the write may already show other zones changed.
            if self._mask is not None:
                self._mask = _with_bit(self._mask, bit, on)
            self._sent_zones[bit] = on, loop.time() + _REPORT_LAG

        await self.send(wire.zones(mask), ZONE[side, zone](on), on_write=written)

    async def _known_zones(self) -> int:
        self._live()
        if self._mask is None:
            try:
                async with asyncio.timeout(_REPORT_WAIT):
                    await cancellable(self._reported.wait(), self._coordinator.cancel_command)
            except TimeoutError:
                pass
            self._live()
        mask = self._mask
        if mask is None:
            note_frame_skipped()
            raise invalid("teralife_zones_unknown")
        # A report from just before our own change must not undo it in the next one.
        # Every other zone is as reported.
        now = asyncio.get_running_loop().time()
        for bit, (on, until) in self._sent_zones.items():
            if now < until:
                mask = _with_bit(mask, bit, on)
        return mask

    # --- Entities ---

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key, key, key, wire.LEVELS[0], wire.LEVELS[-1], 1,
                partial(_set_level, setting=setting, side=side),
                cancel_running=False, card=CARD_MASSAGE,
            )
            for (setting, side), key in LEVEL.items()
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            *(
                ControllerSwitchSpec(
                    key, key, partial(_set_power, target=target), key, icon="mdi:power",
                    cancel_running=False, card=CARD_MASSAGE,
                )
                for target, key in POWER.items()
            ),
            *(
                ControllerSwitchSpec(
                    key, key, partial(_set_zone, side=side, zone=zone), key, icon="mdi:vibrate",
                    cancel_running=False, card=CARD_MASSAGE,
                )
                for (side, zone), key in ZONE.items()
            ),
            ControllerSwitchSpec(
                QUANTILIFE, QUANTILIFE, _set_quantilife, QUANTILIFE, icon="mdi:sine-wave",
                cancel_running=False,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        targets: tuple[tuple[Target, str], ...] = (
            ("a", "Side A massage timer"), ("b", "Side B massage timer"),
            ("both", "Both sides massage timer"),
        )
        return tuple(
            ControllerButtonSpec(
                f"teralife_{target}_timer", name, partial(_press_timer, target=target),
                icon="mdi:timer-outline", translation_key=f"teralife_{target}_timer",
                cancel_movement=False, card=CARD_MASSAGE,
            )
            for target, name in targets
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            *(massage_timer_sensor_spec(key, key, key, card=CARD_MASSAGE) for key in REMAINING.values()),
            ControllerStateSensorSpec(
                FREQUENCY, FREQUENCY, FREQUENCY, "mdi:sine-wave",
                native_unit_of_measurement=UnitOfFrequency.HERTZ, suggested_display_precision=1,
                entity_registry_enabled_default=True, entity_category=None,
                device_class=SensorDeviceClass.FREQUENCY,
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            ControllerStateBinarySensorSpec(key, key, key, "mdi:vibrate", entity_category=None)
            for key in ACTIVE.values()
        )

    # --- What this mattress does not have ---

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

    async def stop_all(self) -> None:
        """Nothing moves and nothing repeats, so there is no STOP frame."""

    async def _unsupported(self, memory_num: int = 0) -> None:
        raise self.not_supported("base movement or presets")

    move_head_up = move_head_down = move_back_up = move_back_down = _unsupported
    move_legs_up = move_legs_down = move_feet_up = move_feet_down = _unsupported
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported
