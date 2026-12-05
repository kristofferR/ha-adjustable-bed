"""Luna's Meimeng mattress with its encrypted, side-specific controls."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Final

from ...alarm import AlarmRequest
from ...codec import stareep_mi as codec
from ...controller_state import StateKey
from ...profiles import luna as app
from ..base import require_controller
from ..entity_specs import ControllerButtonSpec, ControllerNumberSpec
from .mattress import (
    BREATH_RATE,
    FIRMNESS,
    HEART_RATE,
    MODE,
    OCCUPIED,
    SIDES,
    SNORE,
    LunaMattressController,
    Side,
)
from .transport import Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_ZONE_SLOTS: Final = (0, 1, 3, 4, 5, 2)
_ADAPTIVE: Final = {side: StateKey[int | None](f"luna_{side}_adaptive") for side in SIDES}
_ALL_FIRMNESS: Final = {side: StateKey[int | None](f"luna_{side}_all_firmness") for side in SIDES}
_MODE_KEYS: Final = {"manual": 0, "smart": 1, "sleep_aid": 1, "float": 2, "traction": 9, "off": 0}


class LunaMeimengController(LunaMattressController):
    modes = _MODE_KEYS
    alarm_slots = 3

    def __init__(self, coordinator: AdjustableBedCoordinator, route: app.Route) -> None:
        super().__init__(coordinator, route)
        self._parser = codec.Notifications(mattress=True)
        self._alarm_banks = {side: bytes(12) for side in SIDES}

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._parser = codec.Notifications(mattress=True)

    async def _startup(self, link: Link) -> None:
        cancel = asyncio.Event()
        await self._send(link, self._heartbeat_frame(), cancel, track=False)
        await self._send(link, self._clock_frame(), cancel, track=False)

    def _heartbeat_frame(self) -> bytes:
        return codec.mattress_frame(bytes((52, 0)))

    @staticmethod
    def _clock_frame() -> bytes:
        epoch = int(datetime.now(UTC).timestamp()).to_bytes(4, "big")
        return codec.mattress_frame(bytes((18,)) + epoch)

    async def sync_clock(self) -> None:
        await self.write_command(self._clock_frame())

    async def _set_firmness(self, side: Side, zone: int, value: float) -> None:
        level = min(100, max(10, round(value)))
        values = bytearray(24)
        slot = (_ZONE_SLOTS[zone] + 6 * SIDES.index(side)) * 2
        values[slot:slot + 2] = level.to_bytes(2, "big")
        with self.sent_state(FIRMNESS[side, zone](level)):
            await self.write_command(codec.mattress_frame(bytes((98,)) + values))

    async def _set_mode(self, side: Side, mode: str) -> None:
        value = self.modes[mode]
        if mode in ("manual", "smart"):
            frame = codec.mattress_frame(bytes((54, SIDES.index(side), value)))
        else:
            frame = codec.mattress_frame(bytes((104 + SIDES.index(side), 255, value, 255)))
        with self.sent_state(MODE[side](mode)):
            await self.write_command(frame)

    async def _set_snore(self, side: Side, enabled: bool) -> None:
        with self.sent_state(SNORE[side](enabled)):
            await self.write_command(codec.mattress_frame(bytes((104 + SIDES.index(side), 255, 255, int(enabled)))))

    async def _set_adaptive(self, side: Side, value: float) -> None:
        strength = min(2, max(0, round(value)))
        levels = bytearray(b"\xff\xff")
        levels[SIDES.index(side)] = strength
        with self.sent_state(_ADAPTIVE[side](strength)):
            await self.write_command(codec.mattress_frame(bytes((117,)) + levels))

    async def _set_all_firmness(self, side: Side, value: float) -> None:
        level = min(100, max(10, round(value)))
        levels = bytearray(24)
        start = 12 * SIDES.index(side)
        levels[start:start + 12] = level.to_bytes(2, "big") * 6
        with self.sent_state(_ALL_FIRMNESS[side](level), *(FIRMNESS[side, zone](level) for zone in range(6))):
            await self.write_command(codec.mattress_frame(bytes((98,)) + levels))

    async def _strong_adaptive_both(self) -> None:
        with self.sent_state(*(_ADAPTIVE[side](2) for side in SIDES)):
            await self.write_command(codec.mattress_frame(bytes((117, 2, 2))))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (ControllerButtonSpec(
            "luna_strong_adaptive_both", "Strong adaptive firmness on both sides",
            lambda ctrl: require_controller(ctrl, LunaMeimengController)._strong_adaptive_both(),
            entity_registry_enabled_default=False,
        ),)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (*super().controller_number_specs, *(
            ControllerNumberSpec(
                str(key), str(key), key, 0, 2, 1,
                lambda ctrl, value, side=side: require_controller(ctrl, LunaMeimengController)._set_adaptive(side, value),
                assumed_state=True,
            )
            for side, key in _ADAPTIVE.items()
        ), *(
            ControllerNumberSpec(
                str(key), str(key), key, 10, 100, 1,
                lambda ctrl, value, side=side: require_controller(ctrl, LunaMeimengController)._set_all_firmness(side, value),
                assumed_state=True,
            )
            for side, key in _ALL_FIRMNESS.items()
        ))

    @property
    def persisted_app_state(self) -> Mapping[str, str]:
        return {side: bank.hex() for side, bank in self._alarm_banks.items()}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        for side in SIDES:
            value = state.get(side)
            if isinstance(value, str) and len(value) == 24:
                try:
                    self._alarm_banks[side] = bytes.fromhex(value)
                except ValueError:
                    continue

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        side: Side = "right" if alarm.mattress_side == "right" else "left"
        bank = bytearray(self._alarm_banks[side])
        offset = (alarm.slot - 1) * 4
        record = bytes(4)
        if alarm.enabled:
            days = alarm.weekdays or (alarm.occurrence().weekday(),)
            record = bytes((1, alarm.hour, alarm.minute, sum(1 << day for day in days)))
        bank[offset:offset + 4] = record
        active = alarm.slot if alarm.enabled else next((i + 1 for i in range(3) if bank[i * 4]), 0)
        await self.write_command(codec.mattress_frame(bytes((106 + SIDES.index(side),)) + bank + bytes((active,))))
        if not self._coordinator.cancel_command.is_set():
            self._alarm_banks[side] = bytes(bank)
            self._coordinator.save_app_state(self)

    def _rates(self, side: Side, heart: int, breath: int) -> None:
        self.forward_controller_state_updates(HEART_RATE[side](heart or None), BREATH_RATE[side](breath or None))

    def _receive(self, link: Link, payload: bytes) -> None:
        for record in self._parser.feed(payload):
            for kind, data in record:
                self._record(kind, data)

    def _record(self, kind: int, data: bytes) -> None:
        match kind:
            case 2 | 20 | 21:
                key = {2: "receiver_name", 20: "firmware", 21: "bluetooth_version"}[kind]
                self._details[key] = "".join(chr(byte) for byte in data if 32 <= byte < 127)
            case 3:
                self._details["identity_received"] = len(data) >= 6
            case 55 if len(data) >= 2 and all(value in (0, 1) for value in data[:2]):
                self.forward_controller_state_updates(*(OCCUPIED[side](bool(value)) for side, value in zip(SIDES, data[:2], strict=True)))
            case 115 if len(data) >= 9:
                self._rates("left", data[1], data[2])
                self._rates("right", data[7], data[8])
            case 98 | 99 | 140 if len(data) >= 24:
                values = tuple(int.from_bytes(data[offset:offset + 2], "big") for offset in range(0, 24, 2))
                self.forward_controller_state_updates(*(
                    FIRMNESS[side, zone](values[slot + 6 * index])
                    for index, side in enumerate(SIDES) for zone, slot in enumerate(_ZONE_SLOTS)
                ))
            case 65 if len(data) >= 2:
                self.forward_controller_state_updates(*(
                    MODE[side]("smart" if value else "manual") for side, value in zip(SIDES, data[:2], strict=True)
                ))
            case 54 if len(data) >= 2 and data[0] in (0, 1) and data[1] in (0, 1):
                self.forward_controller_state_updates(MODE[SIDES[data[0]]]("smart" if data[1] else "manual"))
            case 104 | 105 if len(data) >= 3:
                side = SIDES[kind - 104]
                if data[1] in (0, 1, 2):
                    self.forward_controller_state_updates(MODE[side]({0: "off", 1: "sleep_aid", 2: "float"}[data[1]]))
                elif data[0] in (0, 1):
                    self.forward_controller_state_updates(MODE[side]("smart" if data[0] else "manual"))
                if data[2] in (0, 1):
                    self.forward_controller_state_updates(SNORE[side](bool(data[2])))
            case 137 if len(data) >= 2:
                self.forward_controller_state_updates(*(
                    SNORE[side](value == 1) for side, value in zip(SIDES, data[:2], strict=True)
                ))
            case 13 if len(data) >= 2:
                self._details["temperature"] = int.from_bytes(data[:2], "big") / 10
            case 14 if data:
                self._details["battery_percent"] = data[0] & 127
                self._details["charging"] = bool(data[0] & 128)
