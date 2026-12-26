"""The shared FFF6 runtime for Softide's EE BB remotes."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field, replace
from math import ceil
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ..codec import softide_eebb as codec
from ..command_scheduler import note_frame_skipped
from ..errors import BedNotConnectedError, invalid
from ..profiles import softide_eebb as app
from ..state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, massage_intensity
from .entity_specs import ControllerMotorHoldSpec, MotorControlSpec
from .running_position import RunningPosition

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..controller_state import StateUpdate
    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities
    from .builder import BuildContext
    from .lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)


@dataclass(slots=True)
class _Link:
    session: ControllerSession
    client: BleakClient
    writer: BleakGATTCharacteristic
    notifiers: tuple[BleakGATTCharacteristic, ...]
    response: bool
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)


class _HoldEnded(Exception):
    """The hold expired before this refresh acquired the GATT lane."""


class SoftideEeBbController(RunningPosition):
    """Send timestamped controls and decode timer status on one receiver."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.Profile, side: int
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._side = side
        self._link: _Link | None = None

    @property
    def execution(self) -> ExecutionCapabilities:
        return app.EXECUTION

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        # The setup selector owns the byte on this single connection.
        return False

    def _is_current(self, link: _Link) -> bool:
        return self._link is link and link.session.is_current() and link.client.is_connected

    def _live(self) -> _Link:
        if (link := self._link) is None or not self._is_current(link):
            raise BedNotConnectedError
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        roles: dict[str, BleakGATTCharacteristic] = {}
        notifiers: list[BleakGATTCharacteristic] = []
        for service in client.services:
            for char in service.characteristics:
                if char.uuid in codec.CHARACTERISTICS:
                    roles[char.uuid] = char
                if char.uuid == codec.NOTIFY:
                    notifiers.append(char)
        if not codec.CHARACTERISTICS.issubset(roles):
            raise BedNotConnectedError("bed_missing_service")
        writer = roles[codec.WRITE]
        # The apps retain the characteristic's Android default write type.
        response = "write-without-response" not in writer.properties
        if response and "write" not in writer.properties:
            raise BedNotConnectedError("bed_missing_service")
        self._link = _Link(session, client, writer, tuple(notifiers), response)
        await super().async_on_connect(session)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        """FFF1 is a presence marker with no read."""
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._is_current(link) and sender.uuid == codec.NOTIFY:
                payload = bytes(data)
                self.forward_raw_notification(codec.NOTIFY, payload)
                if (minutes := codec.timer_minutes(payload)) is not None:
                    self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(minutes))

        for char in link.notifiers:
            if char in link.subscribed:
                continue
            try:
                await link.client.start_notify(char, receive)
            except BleakError:
                # Timer notifications are optional for command admission.
                _LOGGER.debug("Softide timer subscription unavailable", exc_info=True)
            else:
                link.subscribed.append(char)
            if not self._is_current(link):
                raise BedNotConnectedError

    async def stop_notify(self) -> None:
        if (link := self._link) is not None:
            subscribed, link.subscribed = link.subscribed, []
            for char in subscribed:
                if not self._is_current(link):
                    break
                with suppress(BleakError):
                    await link.client.stop_notify(char)

    def on_disconnect(self) -> None:
        self._link = None

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        if command.startswith(codec.NAME_PREFIX):
            return {"redacted": True, "length": len(command), "action": "Bluetooth name"}
        return super()._format_command_trace_payload(command)

    async def _write(
        self,
        link: _Link,
        payload: bytes = b"",
        *,
        build: Callable[[], bytes] | None = None,
        count: int = 1,
        deadline: float | None = None,
        cancel: asyncio.Event | None = None,
        delay_ms: int | None = None,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        def check() -> None:
            if not self._is_current(link):
                raise BedNotConnectedError
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                raise _HoldEnded

        await self._write_gatt_with_retry(
            codec.WRITE,
            payload,
            characteristic=link.writer,
            expected_client=link.client,
            response=link.response,
            command_factory=build,
            before_write=check,
            repeat_count=count,
            repeat_delay_ms=self.profile.refresh_ms if delay_ms is None else delay_ms,
            wall_clock_pacing=True,
            cancel_event=cancel,
            track_command_write=True,
            settle_write=True,
            write_timeout=10,
            on_submit=on_submit,
            on_write=on_write,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 190,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._write(
            self._live(), command, count=repeat_count, delay_ms=repeat_delay_ms, cancel=cancel_event
        )

    def _frame(self, key: int) -> bytes:
        return codec.control(self._side, key, dt_util.now())

    async def _key(self, key: int, *updates: StateUpdate) -> None:
        link = self._live()
        on_submit = (
            (lambda: self._position_started(self._side - 1)) if key in app.PRESETS.values() else None
        )
        with self.sent_state(*updates, is_current=lambda: self._is_current(link)):
            await self._write(link, build=lambda: self._frame(key), on_submit=on_submit)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self.profile.movement)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.profile.movement:
            raise invalid(
                "held_control_not_supported",
                device_name=self._coordinator.name,
                control=control,
                valid_controls=", ".join(self.profile.movement),
            )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        key = self.profile.movement[control]
        link = self._live()
        duration = self.leased_hold_ms(duration_ms)
        deadline = asyncio.get_running_loop().time() + duration / 1000
        try:
            await self._write(
                link,
                build=lambda: self._frame(key),
                count=ceil(duration / self.profile.refresh_ms),
                deadline=deadline,
                on_write=lambda: self._position_ended(self._side - 1),
            )
        except _HoldEnded:
            note_frame_skipped()
        # UP and CANCEL only end refresh. There is no release frame.

    async def _tap(self, control: str) -> None:
        if control not in self.profile.movement:
            raise NotImplementedError
        await self.hold_control(
            control, self._coordinator.motor_pulse_count * self.profile.refresh_ms
        )

    @property
    def has_tilt_support(self) -> bool:
        return "tilt_up" in self.profile.movement

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar_up" in self.profile.movement

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(
                spec,
                hold=ControllerMotorHoldSpec(
                    f"{spec.key}_up", f"{spec.key}_down", stop_scope="side", press_hold_ms=None
                ),
            )
            for spec in super().motor_control_specs
            if f"{spec.key}_up" in self.profile.movement
        )

    async def move_back_up(self) -> None:
        await self._tap("back_up")

    async def move_back_down(self) -> None:
        await self._tap("back_down")

    async def move_legs_up(self) -> None:
        await self._tap("legs_up")

    async def move_legs_down(self) -> None:
        await self._tap("legs_down")

    async def move_tilt_up(self) -> None:
        await self._tap("tilt_up")

    async def move_tilt_down(self) -> None:
        await self._tap("tilt_down")

    async def move_lumbar_up(self) -> None:
        await self._tap("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._tap("lumbar_down")

    move_head_up = move_back_up
    move_head_down = move_back_down
    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    async def stop_all(self) -> None:
        if self._position_may_run:
            link = self._live()
            key = self.profile.movement["back_up"]
            await self._press_then_stop(
                lambda: self._write(link, build=lambda: self._frame(key), cancel=asyncio.Event()),
                None,
                repeat=True,
                interval_s=self.profile.refresh_ms / 1000,
            )

    move_back_stop = stop_all
    move_head_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all
    move_tilt_stop = stop_all
    move_lumbar_stop = stop_all

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    async def preset_flat(self) -> None:
        await self._key(app.PRESETS["flat"])

    async def preset_zero_g(self) -> None:
        await self._key(app.PRESETS["zero_g"])

    async def preset_tv(self) -> None:
        await self._key(app.PRESETS["tv"])

    async def preset_lounge(self) -> None:
        await self._key(app.PRESETS["lounge"])

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    @property
    def supports_lights(self) -> bool:
        return True

    async def lights_on(self) -> None:
        await self._key(app.LIGHT[True], UNDER_BED_LIGHTS_ON(True))

    async def lights_off(self) -> None:
        await self._key(app.LIGHT[False], UNDER_BED_LIGHTS_ON(False))

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_intensity_control(self) -> bool:
        return True

    @property
    def massage_intensity_zones(self) -> list[str]:
        return list(app.MASSAGE)

    @property
    def massage_intensity_max(self) -> int:
        return len(app.MASSAGE["head"]) - 1

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone not in ("head", "foot") or not 0 <= level <= self.massage_intensity_max:
            raise invalid("option_unavailable")
        await self._key(app.MASSAGE[zone][level], massage_intensity(zone)(level))

    async def _step(self, zone: app.Zone, delta: int) -> None:
        level = self._coordinator.controller_state.get(massage_intensity(zone)) or 0
        target = level + delta
        if 0 <= target <= self.massage_intensity_max:
            await self.set_massage_intensity(zone, target)
        else:
            # The app submits key zero only at the massage range boundaries.
            await self._key(0)

    async def massage_head_up(self) -> None:
        await self._step("head", 1)

    async def massage_head_down(self) -> None:
        await self._step("head", -1)

    async def massage_foot_up(self) -> None:
        await self._step("foot", 1)

    async def massage_foot_down(self) -> None:
        await self._step("foot", -1)

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return [minutes for minutes in app.TIMER if minutes]

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in app.TIMER:
            raise invalid("option_unavailable")
        if minutes == 0:
            await self._key(
                app.TIMER[0], massage_intensity("head")(0), massage_intensity("foot")(0)
            )
        else:
            await self._key(app.TIMER[minutes])

    async def massage_off(self) -> None:
        await self.set_massage_timer(0)

    @property
    def supports_device_rename(self) -> bool:
        return self.profile.rename

    def validate_device_rename(self, name: str) -> None:
        trimmed = name.strip(codec.NAME_TRIM)
        if not (1 <= len(trimmed) <= codec.MAX_NAME_LENGTH) or not (
            trimmed.isascii() and trimmed.isprintable()
        ):
            raise invalid("softide_eebb_rename")

    async def rename_device(self, name: str) -> None:
        if not self.supports_device_rename:
            raise NotImplementedError
        self.validate_device_rename(name)
        await self.write_command(codec.rename(name))


async def build_controller(ctx: BuildContext) -> SoftideEeBbController:
    profile = app.PROFILES[ctx.bed_type]
    return SoftideEeBbController(ctx.coordinator, profile, profile.side(ctx.data))
