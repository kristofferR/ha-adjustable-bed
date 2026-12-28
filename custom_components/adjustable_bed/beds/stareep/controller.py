"""Direct BLE controls for one explicitly selected Stareep receiver."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import AsyncGenerator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import partial
from random import choice
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_CLIMATE, CARD_MASSAGE
from ...codec import stareep_mi as codec
from ...command_scheduler import (
    CommandOutcome,
    Delivery,
    capture_caller_cancellation,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_write_not_counted,
)
from ...const import (
    BED_TYPE_STAREEP,
    CONF_STAREEP_APP_PROFILE,
    CONF_STAREEP_RECEIVER,
    NORDIC_DFU_SERVICE_UUID,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, bluetooth_errors_translated, invalid
from ...execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import stareep as app
from ...profiles import stareep_106 as app106
from ...profiles import stareep_s3 as s3
from ...state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    MASSAGE_ACTIVE,
    UNDER_BED_LIGHTS_ON,
    massage_active,
    massage_intensity,
)
from ..base import BedController, require_controller
from ..bluez_write import native_bluez_backend, write_bluez_with_admission
from ..catalog_buttons import Kind, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    ControllerTemperatureSpec,
    MotorCommandCallable,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

_CCCD: Final = "00002902-0000-1000-8000-00805f9b34fb"
_FI_WIFI_SERVICE: Final = "00000001-0000-1000-8000-00805f9b34fb"
_DFU_WRITERS: Final = (
    "00001531-1212-efde-1523-785feabcd123",  # Legacy DFU control point
    "00001532-1212-efde-1523-785feabcd123",  # Legacy DFU packet
)
_WRITE_TIMEOUT: Final = 1.0
_BASE_TIMEOUT: Final = 3.0
_MOTORS: Final = ("back", "legs")
# STOP frames per address that no link has taken yet. A new link sends them first.
_OWED_STOPS: Final[dict[str, set[bytes]]] = {}
_MI_PRESETS: Final = frozenset(
    codec.recall(preset) for preset in (codec.Preset.FLAT, codec.Preset.ZERO_G, codec.Preset.CRADLE_SLEEP)
)
_FI_PRESETS: Final = frozenset({app.FI_FLAT, app.FI_ZERO_G})
_CHILD_LOCK: Final = StateKey[bool | None]("stareep_child_lock")
_SNORE_MODE: Final = StateKey[str | None]("stareep_snore_mode")
_SNORE_SENSITIVITY: Final = StateKey[str | None]("stareep_snore_sensitivity")
_SLEEP_MASSAGE: Final = StateKey[bool | None]("stareep_sleep_massage")
_FI_RATE: Final = StateKey[str | None]("stareep_sleep_aid_rate")
_ALARM_ENABLED: Final = StateKey[bool | None]("stareep_alarm_enabled")
_ALARM_BUZZER: Final = StateKey[bool | None]("stareep_alarm_buzzer")
_FI_ALARM: Final = AlarmCapability(
    wake_actions=tuple(app.FI_ALARM_MODES), weekdays=True, massage=True, sounds=("none", "alarm"),
)
_LULLABY_SYNC: Final = StateKey[bool | None]("stareep_lullaby_sync")
_LULLABY_NUMBERS: Final = {
    field: StateKey[int | None](f"stareep_lullaby_{field.name.lower()}")
    for field in codec.LullabyField if field is not codec.LullabyField.SYNC
}
_LULLABY_NUMBER_RANGES: Final = {
    field: (6, 18) if field in (codec.LullabyField.START_FREQUENCY, codec.LullabyField.END_FREQUENCY)
    else (0, 100)
    for field in _LULLABY_NUMBERS
}
_LULLABY_REPORT_GUARD_SECONDS: Final = 5
_MASSAGE_ZONES: Final = {"head": "back", "foot": "leg"}
_MASSAGE_FREQUENCY: Final = {
    zone: StateKey[int | None](f"stareep_{name}_massage_frequency")
    for zone, name in _MASSAGE_ZONES.items()
}
_MASSAGE_TIMER: Final = {
    zone: StateKey[str | None](f"stareep_{name}_massage_timer")
    for zone, name in _MASSAGE_ZONES.items()
}
_NIGHT_REMAINING: Final = StateKey[int | None]("stareep_night_light_remaining")
_THERMAL_POWER: Final = tuple(
    StateKey[bool | None](f"stareep_{side}_temperature_power") for side in ("left", "right")
)
_THERMAL_TARGET: Final = tuple(
    StateKey[float | None](f"stareep_{side}_target_temperature") for side in ("left", "right")
)
_THERMAL_ACTUAL: Final = tuple(
    StateKey[float | None](f"stareep_{side}_temperature") for side in ("left", "right")
)
_THERMAL_ADJUSTMENT: Final = tuple(
    StateKey[str | None](f"stareep_{side}_temperature_adjustment") for side in ("left", "right")
)


class _MovementEnded(Exception):
    """The move expired before its start frame could be submitted."""


@dataclass(slots=True)
class _Link:
    client: BleakClient
    address: str
    writer: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic
    backend: object
    generation: int = 0
    ready: bool = False
    base_present: bool = False
    massage_revision: int = 0
    snore: tuple[str, str | None] | None = None
    snore_received: asyncio.Event = field(default_factory=asyncio.Event)
    firmware_received: asyncio.Event = field(default_factory=asyncio.Event)
    fi_rate_read_until: float = 0
    lullaby_report_after: float = 0
    night_on: bool | None = None
    night_revision: int = 0
    acquired_write_capacity: int = 0
    watchdog: asyncio.TimerHandle | None = None

    def cancel_watchdog(self) -> None:
        if self.watchdog is not None:
            self.watchdog.cancel()
            self.watchdog = None

    def is_current(self) -> bool:
        return (
            self.client.is_connected
            and self.client.address.casefold() == self.address.casefold()
            and getattr(self.client, "_backend", None) is self.backend
            and self.client.services.get_characteristic(self.writer.handle) is self.writer
            and self.client.services.get_characteristic(self.notify.handle) is self.notify
        )

    def require_capacity(self, frame: bytes) -> None:
        capacity = self.writer.max_write_without_response_size
        if capacity == 20 and self.acquired_write_capacity:
            capacity = self.acquired_write_capacity
        if type(capacity) is not int or capacity < len(frame):
            raise BedNotConnectedError("stareep_write_capacity")


def _bind(client: BleakClient, address: str) -> _Link:
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("stareep_gatt")
    backend = getattr(client, "_backend", None)
    management = getattr(sys.modules.get("habluetooth.client_mgmt"), "HaMgmtClient", None)
    if management is not None and isinstance(backend, management):
        # Queued ATT commands can be retried by this backend after escalation.
        raise BedNotConnectedError("stareep_write_capacity")

    table = client.services
    pair: tuple[BleakGATTCharacteristic, BleakGATTCharacteristic] | None = None
    first_writer = first_notify = None
    for service in table:
        if service.uuid == _FI_WIFI_SERVICE:
            continue
        writer = next(
            (char for char in service.characteristics
             if "write" in char.properties or "write-without-response" in char.properties),
            None,
        )
        notify = next((char for char in service.characteristics if "notify" in char.properties), None)
        if writer is not None and notify is not None:
            pair = writer, notify
        if first_writer is None:
            first_writer = writer
        if first_notify is None:
            first_notify = notify
    # The app lets each complete service replace the previous match. Separate
    # roles are its fallback when no service offers both.
    writer, notify = pair if pair is not None else (first_writer, first_notify)
    if writer is None or notify is None:
        raise BedNotConnectedError("stareep_gatt")
    # Reject a selected updater port before subscribing. Do not try another writer.
    if writer.service_uuid.lower() == NORDIC_DFU_SERVICE_UUID and writer.uuid.lower() in _DFU_WRITERS:
        raise BedNotConnectedError("stareep_gatt")
    link = _Link(client, address, writer, notify, backend)
    if (
        "write-without-response" not in writer.properties
        or not link.is_current()
        or _FI_WIFI_SERVICE in (writer.service_uuid, notify.service_uuid)
    ):
        raise BedNotConnectedError("stareep_gatt")
    if any(char.descriptors for char in table.characteristics.values()):
        descriptors = [desc for desc in notify.descriptors if desc.uuid == _CCCD]
        if len(descriptors) != 1 or descriptors[0].characteristic_handle != notify.handle:
            raise BedNotConnectedError("stareep_gatt")
    return link


async def _qualify(
    link: _Link,
    is_current: Callable[[], bool],
    poll: Callable[[Callable[[], None]], Awaitable[None]],
    *,
    variant: str,
    raw_notify: Callable[[str, bytes], None] | None = None,
    mi_notify: Callable[[codec.Elements], None] | None = None,
    stop_first: Callable[[], Awaitable[None]] | None = None,
    query_delay_ms: int = 0,
) -> None:
    """Subscribe to the selected link and check the selected MI role.

    An S3 mattress also works on a frame without motors, which then says so or
    only reports the mattress.
    """
    mi = variant.startswith("mi")
    thermal = variant == app.THERMAL_MODEL
    query = codec.THERMAL_QUERY if thermal else codec.BASE_QUERY
    role_error = "stareep_thermal_status" if thermal else "stareep_motor_base"
    if mi and link.writer.max_write_without_response_size == 20:
        if (backend := native_bluez_backend(link.client)) is not None:
            try:
                async with asyncio.timeout(_BASE_TIMEOUT):
                    await backend._acquire_mtu()
            except (BleakError, OSError, TimeoutError) as err:
                raise BedNotConnectedError("stareep_write_capacity") from err
            if not is_current():
                raise BedNotConnectedError("stareep_gatt")
            link.acquired_write_capacity = backend.mtu_size - 3
    if mi:
        link.require_capacity(query)
    mattress = variant in s3.MODELS
    mattress_reported = False
    received = asyncio.Event()
    notifications: codec.Notifications | None = None

    def open_reply_window() -> None:
        nonlocal notifications
        notifications = codec.Notifications()

    def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
        nonlocal mattress_reported
        if sender is not link.notify or not is_current():
            return
        raw = bytes(data)
        if raw_notify is not None:
            raw_notify(sender.uuid, raw)
        if notifications is not None:
            for elements in notifications.feed(raw):
                if thermal:
                    if any(
                        op == 0xE7 and codec.thermal_state(payload) is not None
                        for op, payload in elements
                    ):
                        link.base_present = True
                        received.set()
                elif (present := codec.base_state(elements)) is not None:
                    link.base_present = present
                    received.set()
                elif any(op in s3.MATTRESS_REPORTS for op, _ in elements):
                    mattress_reported = True
                if mi_notify is not None:
                    mi_notify(elements)

    try:
        async with asyncio.timeout(_BASE_TIMEOUT):
            await link.client.start_notify(link.notify, receive)
    except TimeoutError as err:
        raise BedNotConnectedError("stareep_gatt") from err
    await asyncio.sleep(app.NOTIFY_SETTLE_MS / 1000)
    if not is_current():
        raise BedNotConnectedError("stareep_gatt")
    if stop_first is not None:
        await stop_first()
    if not mi:
        # The stretch frames and massage query share the longest FI width.
        link.require_capacity(app.FI_MASSAGE_QUERY)
        link.base_present = link.ready = True
        return
    if query_delay_ms:
        await asyncio.sleep(query_delay_ms / 1000)
    try:
        async with asyncio.timeout(_BASE_TIMEOUT):
            await poll(open_reply_window)
            await received.wait()
    except TimeoutError as err:
        if not (mattress and mattress_reported):
            raise BedNotConnectedError(role_error) from err
    if not is_current() or not (link.base_present or mattress):
        raise BedNotConnectedError(role_error)
    link.ready = True


async def probe_receiver(
    client: BleakClient,
    address: str,
    variant: str | None,
    *,
    version_106: bool = False,
) -> bool:
    """Check the live GATT roles and send the selected MI read-only poll.

    Returns whether the bed has motors.
    """
    if variant is None or variant not in app.CHOICES:
        raise BedNotConnectedError("stareep_model")
    link = _bind(client, address)
    query = codec.THERMAL_QUERY if variant == app.THERMAL_MODEL else codec.BASE_QUERY

    async def poll(submit: Callable[[], None]) -> None:
        if not link.is_current():
            raise BedNotConnectedError("stareep_gatt")
        link.require_capacity(query)
        submit()
        note_write_not_counted()
        await client.write_gatt_char(link.writer, query, response=False)

    # The setup probe owns the connection and disconnects it before returning.
    await _qualify(
        link, link.is_current, poll, variant=variant,
        query_delay_ms=app106.MI_QUERY_DELAY_MS if version_106 and variant != app.THERMAL_MODEL else 0,
    )
    return link.base_present


class StareepController(BedController):
    """One press and its matching release on a current, selected link."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, variant: str, *, version_106: bool = False
    ) -> None:
        super().__init__(coordinator)
        self._variant = variant
        self._thermal = variant == app.THERMAL_MODEL
        # Whether this bed has motors at all.
        self._moves = not self._thermal
        self._version_106 = version_106 and not self._thermal
        self._mi = variant.startswith("mi")
        self._motors = (*_MOTORS, "head", "waist") if variant in app.FI_EXTRA_MOTORS else _MOTORS
        self._link: _Link | None = None
        self._light_timer = "15 min" if variant == app.MI_NIGHT_MODEL else "10 min"
        self._mi_night_level = 0
        self._massage_programs = dict.fromkeys(_MASSAGE_ZONES, (1, 10))
        self._massage_levels = dict.fromkeys(_MASSAGE_ZONES, 2)
        self._lullaby_values: dict[codec.LullabyField, int] = {}
        self._fi_firmware: tuple[int, int, int] | None = None
        self._last_blind_box: tuple[int, int] | None = None

    @property
    def _fi(self) -> bool:
        # 1.0.6 and 1.1.0 ship the same FI module, so both app choices drive FI alike.
        return not self._mi

    @property
    def _reports_sleep(self) -> bool:
        """Whether notifications can hold a sleeper's rates, which are never logged."""
        return False

    @property
    def _mi30_lullaby(self) -> bool:
        return self._variant == app.MI_NIGHT_MODEL

    @property
    def _fi_rate_supported(self) -> bool:
        return (
            self._fi and self._fi_firmware is not None
            and self._fi_firmware >= app.FI_RATE_MINIMUM_VERSION[self._variant]
        )

    @property
    def persisted_app_state_key(self) -> str | None:
        return f"{self._variant}@{app106.VERSION_106}" if self._version_106 else None

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        if not self.supports_lights:
            return None
        state: dict[str, object] = {"light_timer": self._light_timer}
        if self._mi:
            state["night_level"] = self._mi_night_level
        if self._mi30_lullaby:
            state.update((str(_LULLABY_NUMBERS[key]), value) for key, value in self._lullaby_values.items())
        if self.supports_massage:
            for zone, (frequency, minutes) in self._massage_programs.items():
                state[f"{zone}_massage_frequency"] = frequency
                state[f"{zone}_massage_timer"] = minutes
                state[f"{zone}_massage_level"] = self._massage_levels[zone]
        return state

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if isinstance(timer := state.get("light_timer"), str) and timer in self.light_timer_options:
            self._light_timer = timer
        if type(level := state.get("night_level")) is int and 1 <= level <= 100:
            self._mi_night_level = level
        if self._mi30_lullaby:
            for field, (low, high) in _LULLABY_NUMBER_RANGES.items():
                value = state.get(str(_LULLABY_NUMBERS[field]))
                if type(value) is int and low <= value <= high:
                    self._lullaby_values[field] = value
        if self.supports_massage:
            for zone in _MASSAGE_ZONES:
                frequency = state.get(f"{zone}_massage_frequency")
                minutes = state.get(f"{zone}_massage_timer")
                level = state.get(f"{zone}_massage_level")
                if (
                    type(frequency) is int
                    and 1 <= frequency <= 4
                    and type(minutes) is int
                    and minutes in app.FI_MASSAGE_TIMERS
                ):
                    self._massage_programs[zone] = (frequency, minutes)
                if type(level) is int and 1 <= level <= 3:
                    self._massage_levels[zone] = level

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.writer.uuid if self._link is not None else ""

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return self._moves

    @property
    def supports_preset_flat(self) -> bool:
        return self._moves

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._moves

    @property
    def supports_preset_tv(self) -> bool:
        return self._moves

    @property
    def supports_preset_anti_snore(self) -> bool:
        return not self._mi

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(hold="latched") if self._moves else ExecutionCapabilities()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if not self._moves:
            return ()
        return tuple(
            f"{motor}_{direction}" for motor in self._motors for direction in ("up", "down")
        )

    def _is_current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and self._coordinator.connection_generation == link.generation
            and self._coordinator.address.casefold() == link.address.casefold()
            and link.is_current()
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link is not None and self._link.ready and self._is_current(self._link):
            return
        client = self.client
        if client is None:
            raise BedNotConnectedError()
        address = self._coordinator.address
        link = _bind(client, address)
        link.generation = self._coordinator.connection_generation
        if self._link is not None:
            self._link.cancel_watchdog()
        self._link = link

        async def poll(submit: Callable[[], None]) -> None:
            await self._write(
                link,
                codec.THERMAL_QUERY if self._thermal else codec.BASE_QUERY,
                asyncio.Event(),
                on_submit=submit,
                probe=True,
            )

        def receive(uuid: str, data: bytes) -> None:
            self.forward_raw_notification(uuid, data, log_payload=not self._reports_sleep)
            if not self._mi and link.ready:
                self._receive_fi(link, data)

        try:
            await _qualify(
                link,
                lambda: self._is_current(link),
                poll,
                variant=self._variant,
                raw_notify=receive,
                mi_notify=lambda elements: self._receive_mi(link, elements),
                stop_first=lambda: self._send_owed_stops(link),
                query_delay_ms=app106.MI_QUERY_DELAY_MS if self._version_106 else 0,
            )
            self._arm_mi_watchdog(link)
            if self.supports_light_timer:
                self.forward_controller_state_updates(LIGHT_TIMER_OPTION(self._light_timer))
            if self._mi30_lullaby and self._lullaby_values:
                self.forward_controller_state_updates(*(
                    _LULLABY_NUMBERS[key](value) for key, value in self._lullaby_values.items()
                ))
            if self.supports_massage:
                self._publish_massage_programs()
            if not self._mi:
                queries = [app.FI_LIGHT_QUERY, app.FI_CHILD_LOCK_QUERY]
                if self._variant in app.FI_SNORE_MODELS:
                    queries.append(app.FI_SNORE_QUERY)
                if self._variant in app.FI_SENSOR_MASSAGE_MODELS:
                    queries.extend((app.FI_SENSOR_LIGHT_QUERY, app.FI_MASSAGE_QUERY, app.FI_SLEEP_MASSAGE_QUERY))
                for frame in queries:
                    await self._write(link, frame, asyncio.Event(), probe=True)
                    await asyncio.sleep(0.02)
                await self._read_fi_rate(link)
        except BaseException:
            link.cancel_watchdog()
            if self._link is link:
                self._link = None
            raise

    async def stop_notify(self) -> None:
        link = self._link
        if link is not None:
            link.cancel_watchdog()
        if link is not None and self._is_current(link):
            self._link = None
            await link.client.stop_notify(link.notify)

    def on_disconnect(self) -> None:
        if self._link is not None:
            self._link.cancel_watchdog()
        self._link = None
        super().on_disconnect()

    def _live(self) -> _Link:
        link = self._link
        if link is None or not link.ready or not self._is_current(link):
            note_frame_skipped()
            raise BedNotConnectedError("stareep_gatt")
        return link

    def _receive_fi(self, link: _Link, data: bytes) -> None:
        if self._fi:
            if (firmware := app.fi_firmware_version(data)) is not None:
                self._fi_firmware = firmware
                link.firmware_received.set()
                if not self._fi_rate_supported:
                    self.forward_controller_state_updates(_FI_RATE(None))
            if (
                self._fi_rate_supported
                and (rate := app.fi_rate_state(data)) is not None
                and (not rate[1] or asyncio.get_running_loop().time() < link.fi_rate_read_until)
            ):
                self.forward_controller_state_updates(_FI_RATE(rate[0]))
            if (alarm := app.fi_alarm_state(data)) is not None:
                self.forward_controller_state_updates(_ALARM_ENABLED(alarm[0]), _ALARM_BUZZER(alarm[1]))
        if (level := app.fi_light_level(data)) is not None:
            link.night_on = level > 0
            link.night_revision += 1
            self.forward_controller_state_updates(
                LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(level > 0)
            )
        if (timer := app.fi_light_timer(data)) is not None and timer in self.light_timer_options:
            self._light_timer = timer
            self.forward_controller_state_updates(LIGHT_TIMER_OPTION(timer))
        if (locked := app.fi_child_lock(data)) is not None:
            self.forward_controller_state_updates(_CHILD_LOCK(locked))
        if (
            self._variant in app.FI_SNORE_MODELS
            and (snore := app.fi_snore_state(data)) is not None
        ):
            mode, sensitivity = snore
            link.snore = snore
            link.snore_received.set()
            self.forward_controller_state_updates(
                _SNORE_MODE(mode), _SNORE_SENSITIVITY(sensitivity)
            )
        if self._variant in app.FI_SENSOR_MASSAGE_MODELS:
            if (sensor := app.fi_sensor_light(data)) is not None:
                self.forward_controller_state_updates(AUTOMATIC_LIGHT(sensor))
            if (sleep_massage := app.FI_SLEEP_MASSAGE_REPORTS.get(data)) is not None:
                self.forward_controller_state_updates(_SLEEP_MASSAGE(sleep_massage))
            if (massage := app.fi_massage_state(data)) is not None:
                back, legs, frequency, timer = massage
                link.massage_revision += 1
                for zone, level in (("head", back), ("foot", legs)):
                    if level:
                        self._massage_levels[zone] = level
                if bool(back) != bool(legs):
                    self._massage_programs["head" if back else "foot"] = (frequency, timer)
                self.forward_controller_state_updates(
                    massage_intensity("head")(back),
                    massage_intensity("foot")(legs),
                    massage_active("head")(back > 0),
                    massage_active("foot")(legs > 0),
                    MASSAGE_ACTIVE(back > 0 or legs > 0),
                )
                self._publish_massage_programs()

    def _receive_mi(self, link: _Link, elements: codec.Elements) -> None:
        self._arm_mi_watchdog(link)
        if self._thermal:
            for opcode, payload in elements:
                if opcode == 0xE7 and (states := codec.thermal_state(payload)) is not None:
                    for index, state in enumerate(states):
                        self.forward_controller_state_updates(
                            _THERMAL_POWER[index](state.powered),
                            _THERMAL_TARGET[index](state.target),
                            _THERMAL_ACTUAL[index](state.actual),
                        )
                if opcode == 0xF0:
                    self.forward_controller_state_updates(*(
                        _THERMAL_ADJUSTMENT[side](mode.name.lower())
                        for side, mode in codec.thermal_adjustment_state(payload)
                    ))
        elif self.supports_lights:
            for opcode, payload in elements:
                if opcode == codec.LULLABY_OPCODE and self._mi30_lullaby:
                    self._receive_lullaby(link, payload)
                if opcode == 0xAC and (state := codec.night_state(payload)) is not None:
                    on, level, minutes = state
                    link.night_on = on
                    link.night_revision += 1
                    if level is None:
                        level = self._mi_night_level
                    if on and level > 0:
                        self._mi_night_level = level
                    self.forward_controller_state_updates(
                        UNDER_BED_LIGHTS_ON(on),
                        LIGHT_LEVEL(level if on else 0),
                        _NIGHT_REMAINING(minutes),
                    )

    def _receive_lullaby(self, link: _Link, payload: bytes) -> None:
        if len(payload) < 8 or asyncio.get_running_loop().time() < link.lullaby_report_after:
            return
        values = {
            field: payload[field]
            for field, (low, high) in _LULLABY_NUMBER_RANGES.items()
            if low <= payload[field] <= high
        }
        self._lullaby_values.update(values)
        updates = [_LULLABY_NUMBERS[field](value) for field, value in values.items()]
        status = payload[codec.LullabyField.SYNC]
        if status in (0, 1):
            updates.append(_LULLABY_SYNC(bool(status)))
        if updates:
            self.forward_controller_state_updates(*updates)

    async def _read_fi_rate(self, link: _Link) -> None:
        cancel = asyncio.Event()
        await self._write(link, app.FI_VERSION_QUERY, cancel, probe=True)
        if self._fi_firmware is None:
            try:
                async with asyncio.timeout(_BASE_TIMEOUT):
                    await link.firmware_received.wait()
            except TimeoutError:
                return
        if self._fi_rate_supported:
            def open_rate_window() -> None:
                link.fi_rate_read_until = asyncio.get_running_loop().time() + app.FI_RATE_READ_SECONDS

            await self._write(link, app.FI_RATE_QUERY, cancel, probe=True, on_submit=open_rate_window)

    def _arm_mi_watchdog(self, link: _Link) -> None:
        if not self._mi or not link.ready:
            return
        link.cancel_watchdog()

        def expired() -> None:
            def still_silent() -> bool:
                return link.watchdog is timer and self._is_current(link)

            if still_silent():
                self._coordinator.entry.async_create_background_task(
                    self._coordinator.hass,
                    self._coordinator.async_recover_unresponsive_session(still_silent),
                    name="stareep_mi_watchdog",
                )

        timer = asyncio.get_running_loop().call_later(app.MI_VALID_REPORT_TIMEOUT, expired)
        link.watchdog = timer

    async def _write(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        validate: Callable[[], None] | None = None,
        release: bool = False,
        probe: bool = False,
        moves: bool = True,
    ) -> None:
        """Write one frame on this link. ``moves`` is False for one that needs no motors."""
        context = current_command_context() if not release and not probe else None
        caller_cancelling = capture_caller_cancellation()

        def admit() -> None:
            if not self._is_current(link):
                note_frame_skipped()
                raise BedNotConnectedError("stareep_gatt")
            if moves and not probe and not release and not link.base_present:
                note_frame_skipped()
                raise BedNotConnectedError("stareep_motor_base")
            try:
                link.require_capacity(frame)
            except BedNotConnectedError:
                note_frame_skipped()
                raise
            now = asyncio.get_running_loop().time()
            if (
                not release
                and not probe
                and (
                    caller_cancelling()
                    or cancel.is_set()
                    or (deadline is not None and now >= deadline)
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
                )
            ):
                note_frame_skipped()
                raise _MovementEnded
            if validate is not None:
                validate()

        backend = native_bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client,
                backend,
                link.writer,
                outbound,
                response=False,
                admit=admit,
                on_submit=on_submit,
                retry_in_progress=False,
                track_command_write=not (release or probe),
            )

        try:
            await self._write_gatt_with_retry(
                link.writer.uuid,
                frame,
                cancel_event=cancel,
                response=False,
                characteristic=link.writer,
                expected_client=link.client,
                before_write=admit,
                on_submit=on_submit if backend is None else None,
                write_operation=bluez_write if backend is not None else None,
                settle_write=True,
                write_timeout=_WRITE_TIMEOUT,
                track_command_write=not (release or probe),
            )
        except _MovementEnded:
            return
        except ConnectionError as err:
            if not self._is_current(link):
                note_frame_skipped()
                raise BedNotConnectedError("stareep_gatt") from err
            raise

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in self.held_control_options
            or type(duration_ms) is not int
            or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS
        ):
            raise self.not_supported("this movement or hold duration")

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        motor, direction = control.split("_")
        motion = codec.Motion.RAISE if direction == "up" else codec.Motion.LOWER
        start = codec.motor(_MOTORS.index(motor), motion) if self._mi else app.FI_MOVEMENT[control]
        stop = self._stop_frame(motor)
        link = self._live()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.leased_hold_ms(duration_ms) / 1000
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if context is not None:
                context.hold_owns_release = True

        async def release() -> None:
            if not submitted:
                return
            try:
                if not self._mi:
                    await asyncio.sleep(app.FI_RELEASE_MS / 1000)
                stopped = await self._release(link, stop)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True
                context.cleanup_covers_motor = lambda resource: (
                    stopped() and (not self._mi or resource == f"motor:{motor}")
                )

        async with self.releasing(release):
            await self._write(link, start, cancel, deadline=deadline, on_submit=mark_submitted)
            if not submitted:
                return
            try:
                async with asyncio.timeout_at(deadline):
                    await cancel.wait()
            except TimeoutError:
                pass

    async def _release(self, link: _Link, frame: bytes) -> Callable[[], bool]:
        """Send the STOP of a movement, on a new link if its own takes no writes.

        One start frame moves the bed until STOP, and nothing shows that a lost
        link ends it. Returns whether the link that took the STOP is still in use.
        """
        try:
            await self._write(link, frame, asyncio.Event(), release=True)
            return lambda: self._is_current(link)
        except (BleakError, OSError) as err:
            _LOGGER.debug("Could not stop on the original link, reconnecting", exc_info=True)
            failure = err
        _OWED_STOPS.setdefault(self._coordinator.address, set()).add(frame)
        try:
            controller = require_controller(
                await self.reconnect_to_stop(link.client), StareepController
            )
            stopped_on = controller._live()
            # A new link already sent it while connecting.
            await controller._send_owed_stops(stopped_on)
        except (BleakError, OSError):
            raise BedNotConnectedError("bed_stop_unconfirmed") from failure
        if (context := current_command_context()) is not None:
            context.cleanup_stop_relinked = True
        return lambda: controller._is_current(stopped_on)

    async def _send_owed_stops(self, link: _Link) -> None:
        """Stop what an earlier link left moving, before anything else is sent."""
        owed = _OWED_STOPS.get(self._coordinator.address, set())
        for frame in tuple(owed):
            await self._write(link, frame, asyncio.Event(), release=True)
            owed.discard(frame)

    def _stop_frame(self, motor: str) -> bytes:
        return codec.motor(_MOTORS.index(motor), codec.Motion.STOP) if self._mi else app.FI_STOP

    async def _stop_motor(self, motor: str) -> None:
        if not self._moves or motor not in self._motors:
            raise self.not_supported("this motor")
        await self._write(self._live(), self._stop_frame(motor), asyncio.Event(), release=True)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if not self._moves:
            return ()

        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                motor,
                motor,
                lambda ctrl: ctrl.hold_control(up, app.TAP_MS),
                lambda ctrl: ctrl.hold_control(down, app.TAP_MS),
                _STOP_MOTOR[motor] if self._mi else lambda ctrl: ctrl.stop_all(),
                hold=ControllerMotorHoldSpec(
                    up, down, press_hold_ms=None, stop_scope="motor" if self._mi else "side"
                ),
                timed_move_fn=lambda ctrl, raise_motor, ms: ctrl.hold_control(
                    up if raise_motor else down, ms
                ),
            )

        return tuple(spec(motor) for motor in self._motors)

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.TAP_MS)

    async def move_back_stop(self) -> None:
        await self._stop_motor("back")

    async def move_legs_stop(self) -> None:
        await self._stop_motor("legs")

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_head_stop(self) -> None:
        await self._stop_motor("head")

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down
    move_feet_stop = move_legs_stop

    async def stop_all(self) -> None:
        """Stop the supported motor slots on the current link."""
        if not self._moves:
            return
        context = current_command_context()
        preempted = context.preempted_contexts if context is not None else ()
        if not self._mi:
            if not any(
                owner.cleanup_stop_sent
                and (owner.cleanup_covers_motor is None or owner.cleanup_covers_motor("motor:back"))
                for owner in preempted
            ):
                await self._stop_motor("back")
            return

        link = self._live()
        first_error: Exception | None = None
        with bluetooth_errors_translated():
            for motor in _MOTORS:
                if any(
                    owner.cleanup_stop_sent
                    and owner.cleanup_covers_motor is not None
                    and owner.cleanup_covers_motor(f"motor:{motor}")
                    for owner in preempted
                ):
                    continue
                try:
                    await self._write(link, self._stop_frame(motor), asyncio.Event(), release=True)
                except (BleakError, ConnectionError, TimeoutError) as err:
                    if not self._is_current(link):
                        raise
                    first_error = first_error or err
            if first_error is not None:
                raise first_error

    async def start_stretch(self) -> None:
        """Run the app's finite stretch program in the normal command lane."""
        if not self._moves:
            raise self.not_supported("stretch")
        if self._fi:
            await self._run_fi_scene(app.fi_stretch_scene(self._variant))
            return
        groups = ((codec.STRETCH_RAISE,), (codec.STRETCH_FLAT,)) * app.STRETCH_CYCLES
        await self._run_motion_program(groups, app.MI_STRETCH_INTERVAL_MS, app.STRETCH_SETTLE_MS)

    async def _run_fi_scene(self, steps: app.FISceneSteps) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        async with self._program_release(
            link, cancel, app.FI_STOP, allow_replacement=True,
        ) as mark_submitted:
            for index, (frame, delay) in enumerate(steps):
                await self._write(link, frame, cancel, on_submit=mark_submitted)
                if await _cancelled_after(cancel, delay):
                    if index + 1 < len(steps):
                        note_frame_skipped()
                    return

    async def _run_motion_program(
        self, groups: tuple[tuple[bytes, ...], ...], interval_ms: int, settle_ms: int = 0
    ) -> None:
        link = self._live()
        cancel = self._coordinator.cancel_command
        stop_frame = codec.STRETCH_STOP if self._mi else app.FI_STOP
        async with self._program_release(link, cancel, stop_frame) as mark_submitted:
            for index, group in enumerate(groups):
                for part, frame in enumerate(group):
                    if cancel.is_set() or (
                        part and await _cancelled_after(cancel, app.FI_STRETCH_PART_MS)
                    ):
                        note_frame_skipped()
                        return
                    await self._write(link, frame, cancel, on_submit=mark_submitted)
                delay = interval_ms if index + 1 < len(groups) else settle_ms
                if await _cancelled_after(cancel, delay):
                    if index + 1 < len(groups):
                        note_frame_skipped()
                    return

    @asynccontextmanager
    async def _program_release(
        self, link: _Link, cancel: asyncio.Event, stop_frame: bytes, *, allow_replacement: bool = False,
    ) -> AsyncGenerator[Callable[[], None]]:
        """Finish an interrupted program's STOP on the link that started it."""
        context = current_command_context()
        submitted = completed = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True
            if context is not None:
                context.hold_owns_release = True

        async def stop() -> None:
            if not submitted or completed:
                return
            try:
                stopped = await self._release(link, stop_frame)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True
                context.cleanup_covers_motor = lambda _resource: stopped()

        def replaced() -> bool:
            return (
                allow_replacement and context is not None
                and context.cancel_reason is CommandOutcome.REPLACED
            )

        async with self.releasing(stop):
            try:
                yield mark_submitted
            except asyncio.CancelledError:
                # Preemption can also cancel the task waiting for the current write.
                completed = replaced()
                raise
            else:
                completed = not cancel.is_set() or replaced()
            finally:
                if completed and context is not None:
                    context.hold_owns_release = False

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if (
            not self._moves
            or repeat_count != 1
            or command not in (_MI_PRESETS if self._mi else _FI_PRESETS)
        ):
            note_frame_skipped()
            raise self.not_supported("raw or repeated commands")
        await self._write(self._live(), command, cancel_event or self._coordinator.cancel_command)

    async def preset_flat(self) -> None:
        await self.write_command(codec.recall(codec.Preset.FLAT) if self._mi else app.FI_FLAT)

    async def preset_zero_g(self) -> None:
        await self.write_command(codec.recall(codec.Preset.ZERO_G) if self._mi else app.FI_ZERO_G)

    async def preset_tv(self) -> None:
        if not self.supports_preset_tv:
            await super().preset_tv()
            return
        frame = app.MI_TV if self._mi else app.FI_TV
        await self._write(self._live(), frame, self._coordinator.cancel_command)

    async def preset_anti_snore(self) -> None:
        if not self.supports_preset_anti_snore:
            await super().preset_anti_snore()
            return
        await self._write(self._live(), app.FI_ANTI_SNORE, self._coordinator.cancel_command)

    async def _mi_scene(self, name: str) -> None:
        if not self._mi or not self._moves:
            raise self.not_supported("this preset")
        await self._write(self._live(), app.MI_SCENES[name][1], self._coordinator.cancel_command)

    @property
    def supports_lights(self) -> bool:
        return not self._mi or self._variant == app.MI_NIGHT_MODEL

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_level_control(self) -> bool:
        return self.supports_lights

    @property
    def light_level_max(self) -> int:
        return 100 if self._mi else 10

    @property
    def supports_light_timer(self) -> bool:
        return self.supports_lights

    @property
    def light_timer_options(self) -> list[str]:
        if not self.supports_light_timer:
            return []
        return list(app.MI_LIGHT_TIMERS if self._mi else app.FI_LIGHT_TIMERS)

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise self.not_supported("this light duration")
        link = self._live()
        self._light_timer = timer_option
        if link.night_on:
            if self._mi:
                level = self._coordinator.controller_state.get(LIGHT_LEVEL)
                await self._set_mi_light(
                    link, True, self._mi_night_level if level is None else level
                )
            else:
                with self.sent_state(
                    LIGHT_TIMER_OPTION(timer_option), is_current=lambda: self._is_current(link)
                ):
                    await self._write(
                        link, app.FI_LIGHT_TIMERS[timer_option], self._coordinator.cancel_command
                    )
        else:
            self.forward_controller_state_updates(LIGHT_TIMER_OPTION(timer_option))

    async def _set_light_level(self, link: _Link, level: int, cancel: asyncio.Event) -> None:
        revision = link.night_revision
        with self.sent_state(
            LIGHT_LEVEL(level),
            UNDER_BED_LIGHTS_ON(level > 0),
            is_current=lambda: self._is_current(link) and link.night_revision == revision,
        ):
            await self._write(link, app.FI_LIGHT_LEVELS[level], cancel)
        if not cancel.is_set() and self._is_current(link) and link.night_revision == revision:
            link.night_on = level > 0

    async def _set_mi_light(self, link: _Link, on: bool, level: int) -> None:
        timer = self._light_timer
        revision = link.night_revision

        def unchanged() -> bool:
            return self._is_current(link) and link.night_revision == revision

        def record(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and unchanged():
                link.night_on = on
                if on and level > 0:
                    self._mi_night_level = level

        with (
            self.sent_state(
                UNDER_BED_LIGHTS_ON(on),
                LIGHT_LEVEL(level if on else 0),
                LIGHT_TIMER_OPTION(timer),
                is_current=unchanged,
            ),
            delivered(record),
        ):
            await self._write(
                link,
                codec.night_light(on, level, app.MI_LIGHT_TIMERS[timer]),
                self._coordinator.cancel_command,
                moves=False,
            )

    async def set_light_level(self, level: int) -> None:
        if (
            not self.supports_lights
            or type(level) is not int
            or not 0 <= level <= self.light_level_max
        ):
            raise self.not_supported("this light level")
        link = self._live()
        if self._mi:
            await self._set_mi_light(link, level > 0, level)
        else:
            await self._set_light_level(link, level, self._coordinator.cancel_command)

    async def _set_light_power(self, on: bool) -> None:
        if not self.supports_lights:
            raise self.not_supported("night light")
        link = self._live()
        if self._mi:
            level = self._mi_night_level or app.MI_NIGHT_MIN_ON_LEVEL
            await self._set_mi_light(link, on, level)
            return
        cancel = self._coordinator.cancel_command
        await self._write(
            link, app.FI_LIGHT_TIMERS[self._light_timer] if on else app.FI_LIGHT_OFF, cancel
        )
        await asyncio.sleep(app.FI_LIGHT_INTERVAL_MS / 1000)
        if not on or link.night_on is not True:
            await self._set_light_level(link, 5 if on else 0, cancel)
        await asyncio.sleep(app.FI_LIGHT_INTERVAL_MS / 1000)
        await self._write(link, app.FI_LIGHT_QUERY, cancel, probe=True)

    async def lights_on(self) -> None:
        await self._set_light_power(True)

    async def lights_off(self) -> None:
        await self._set_light_power(False)

    @property
    def supports_massage(self) -> bool:
        return self._variant in app.FI_SENSOR_MASSAGE_MODELS

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def diagnostic_poll_interval(self) -> float | None:
        if self._mi:
            return app.MI_THERMAL_POLL_SECONDS if self._thermal else app.MI_BASE_POLL_SECONDS
        return app.FI_MASSAGE_POLL_SECONDS if self.supports_massage else None

    async def async_refresh_diagnostics(self) -> None:
        if self._mi:
            frame = codec.THERMAL_QUERY if self._thermal else codec.BASE_QUERY
        elif self.supports_massage:
            frame = app.FI_MASSAGE_QUERY
        else:
            return
        await self._write(self._live(), frame, self._coordinator.cancel_command, probe=True)

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    def _publish_massage_programs(self) -> None:
        for zone, (frequency, minutes) in self._massage_programs.items():
            self.forward_controller_state_updates(
                _MASSAGE_FREQUENCY[zone](frequency),
                _MASSAGE_TIMER[zone](str(minutes)),
            )

    def _massage_start_frames(self, zone: str, level: int) -> tuple[bytes, ...]:
        frequency, minutes = self._massage_programs[zone]
        return (
            app.FI_MASSAGE_FORCE[zone][level],
            app.FI_MASSAGE_FREQUENCY[frequency - 1],
            app.FI_MASSAGE_TIMERS[minutes],
        )

    async def _massage_write(self, link: _Link, frames: tuple[bytes, ...]) -> None:
        cancel = self._coordinator.cancel_command
        for index, frame in enumerate(frames):
            if index and await _cancelled_after(cancel, app.FI_MASSAGE_INTERVAL_MS):
                note_frame_skipped()
                return
            await self._write(link, frame, cancel)

    async def _refresh_massage(self, link: _Link) -> None:
        cancel = self._coordinator.cancel_command
        if not await _cancelled_after(cancel, app.FI_MASSAGE_REFRESH_MS):
            await self._write(link, app.FI_MASSAGE_QUERY, cancel, probe=True)

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if not self.supports_massage or zone not in app.FI_MASSAGE_FORCE or not 0 <= level <= 3:
            raise self.not_supported("this massage intensity")
        link = self._live()
        frames = (app.FI_MASSAGE_FORCE[zone][level],)
        active = self._coordinator.controller_state.get(massage_active(zone)) is True
        if level and not active:
            frames = self._massage_start_frames(zone, level)
        if level:
            self._massage_levels[zone] = level
        revision = link.massage_revision
        with self.sent_state(
            massage_intensity(zone)(level),
            massage_active(zone)(level > 0),
            is_current=lambda: self._is_current(link) and link.massage_revision == revision,
        ):
            await self._massage_write(link, frames)
        await self._refresh_massage(link)

    async def set_massage_power(self, zone: str, on: bool) -> None:
        await self.set_massage_intensity(zone, self._massage_levels[zone] if on else 0)

    async def massage_off(self) -> None:
        if not self.supports_massage_off_control:
            raise self.not_supported("massage")
        link = self._live()
        with self.sent_state(
            massage_intensity("head")(0),
            massage_intensity("foot")(0),
            massage_active("head")(False),
            massage_active("foot")(False),
            MASSAGE_ACTIVE(False),
            is_current=lambda: self._is_current(link),
        ):
            await self._massage_write(
                link, tuple(force[0] for force in app.FI_MASSAGE_FORCE.values())
            )
        await self._refresh_massage(link)

    async def _set_massage_program(
        self, zone: str, *, frequency: int | None = None, minutes: int | None = None
    ) -> None:
        link = self._live()
        current_frequency, current_minutes = self._massage_programs[zone]
        frequency, minutes = frequency or current_frequency, minutes or current_minutes
        self._massage_programs[zone] = (frequency, minutes)
        updates = (_MASSAGE_FREQUENCY[zone](frequency), _MASSAGE_TIMER[zone](str(minutes)))
        if self._coordinator.controller_state.get(massage_active(zone)) is True:
            with self.sent_state(*updates, is_current=lambda: self._is_current(link)):
                await self._massage_write(
                    link, self._massage_start_frames(zone, self._massage_levels[zone])
                )
            await self._refresh_massage(link)
        else:
            self.forward_controller_state_updates(*updates)

    async def set_zone_massage_timer(self, zone: str, minutes: int) -> None:
        if not self.supports_massage or minutes not in app.FI_MASSAGE_TIMERS:
            raise self.not_supported("this massage duration")
        await self._set_massage_program(zone, minutes=minutes)

    async def set_zone_massage_frequency(self, zone: str, frequency: int) -> None:
        if not self.supports_massage or not 1 <= frequency <= 4:
            raise self.not_supported("this massage frequency")
        await self._set_massage_program(zone, frequency=frequency)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if self._mi30_lullaby:
            return (ControllerSwitchSpec(
                str(_LULLABY_SYNC), str(_LULLABY_SYNC), self._set_lullaby_sync, _LULLABY_SYNC,
            ),)
        if self._mi:
            return ()
        child_lock = (
            ControllerSwitchSpec(
                "stareep_child_lock", "stareep_child_lock", _set_child_lock, _CHILD_LOCK
            ),
        )
        if self._variant not in app.FI_SENSOR_MASSAGE_MODELS:
            return child_lock
        return (
            *child_lock,
            ControllerSwitchSpec(
                "stareep_sensor_light", "stareep_sensor_light", _set_sensor_light, AUTOMATIC_LIGHT
            ),
            ControllerSwitchSpec(
                str(_SLEEP_MASSAGE), str(_SLEEP_MASSAGE), self._set_sleep_massage,
                _SLEEP_MASSAGE, card=CARD_MASSAGE,
            ),
            _massage_power_spec("head", "stareep_back_massage"),
            _massage_power_spec("foot", "stareep_leg_massage"),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self._thermal:
            return tuple(
                ControllerSelectSpec(
                    str(key), str(key), key,
                    tuple(mode.name.lower() for mode in codec.ThermalAdjustment),
                    partial(self._set_thermal_adjustment, side=side),
                    card=CARD_CLIMATE,
                )
                for side, key in zip(codec.ThermalSide, _THERMAL_ADJUSTMENT, strict=True)
            )
        if not self._fi:
            return ()
        rate = ControllerSelectSpec(
            str(_FI_RATE), str(_FI_RATE), _FI_RATE, tuple(app.FI_RATE_WRITES), self._set_fi_rate,
            available_fn=lambda ctrl: require_controller(ctrl, StareepController)._fi_rate_supported,
        )
        if self._variant not in app.FI_SNORE_MODELS:
            return (rate,)
        mode = ControllerSelectSpec(
            "stareep_snore_mode",
            "stareep_snore_mode",
            _SNORE_MODE,
            tuple(app.SNORE_MODES),
            _set_snore_mode,
        )

        timers = tuple(_massage_timer_spec(zone) for zone in _MASSAGE_ZONES)
        if self._variant not in app.FI_SNORE_SENSITIVITY_MODELS:
            return (rate, mode, *timers)
        return (
            rate,
            mode,
            *timers,
            ControllerSelectSpec(
                "stareep_snore_sensitivity",
                "stareep_snore_sensitivity",
                _SNORE_SENSITIVITY,
                tuple(app.SNORE_SENSITIVITY),
                _set_snore_sensitivity,
                available_fn=_snore_sensitivity_available,
            ),
        )

    @staticmethod
    async def _set_fi_rate(controller: BedController, option: str) -> None:
        target = require_controller(controller, StareepController)
        if not target._fi_rate_supported or option not in app.FI_RATE_WRITES:
            raise invalid("option_unavailable")
        link = target._live()
        # A pending query predates the edit and must not overwrite it.
        link.fi_rate_read_until = 0
        with target.sent_state(_FI_RATE(option), is_current=lambda: target._is_current(link)):
            await target._write(link, app.FI_RATE_WRITES[option], target._coordinator.cancel_command)

    async def _write_lullaby(
        self, frame: bytes, *updates: StateUpdate, settings: dict[codec.LullabyField, int] | None = None,
    ) -> None:
        if not self._mi30_lullaby:
            raise self.not_supported("lullaby sync")
        link = self._live()

        def suppress_echo() -> None:
            link.lullaby_report_after = asyncio.get_running_loop().time() + _LULLABY_REPORT_GUARD_SECONDS

        def record(delivery: Delivery) -> None:
            if settings is not None and delivery is Delivery.SENT and self._is_current(link):
                self._lullaby_values.update(settings)

        values = tuple(_LULLABY_NUMBERS[key](value) for key, value in (settings or {}).items())
        with self.sent_state(*updates, *values, is_current=lambda: self._is_current(link)), delivered(record):
            await self._write(
                link, frame, self._coordinator.cancel_command, on_submit=suppress_echo, moves=False
            )

    @staticmethod
    async def _set_lullaby_sync(controller: BedController, on: bool) -> None:
        target = require_controller(controller, StareepController)
        await target._write_lullaby(
            codec.lullaby_settings({codec.LullabyField.SYNC: int(on)}), _LULLABY_SYNC(on),
        )

    @staticmethod
    async def _set_lullaby_standard(controller: BedController) -> None:
        target = require_controller(controller, StareepController)
        await target._write_lullaby(codec.LULLABY_STANDARD, settings=codec.LULLABY_STANDARD_SETTINGS)

    @staticmethod
    async def _set_lullaby_number(
        controller: BedController, value: float, *, field: codec.LullabyField,
    ) -> None:
        target = require_controller(controller, StareepController)
        low, high = _LULLABY_NUMBER_RANGES[field]
        if not low <= value <= high:
            raise invalid("option_unavailable")
        values = {field: int(value)}
        maximum = codec.LullabyField.MAXIMUM_BRIGHTNESS
        minimum = codec.LullabyField.MINIMUM_BRIGHTNESS
        if field is maximum:
            previous_minimum = target._lullaby_values.get(minimum, codec.LULLABY_STANDARD_SETTINGS[minimum])
            values[minimum] = min(previous_minimum, values[maximum])
        elif field is minimum:
            current_maximum = target._lullaby_values.get(maximum, codec.LULLABY_STANDARD_SETTINGS[maximum])
            if value > current_maximum:
                raise invalid("stareep_lullaby_minimum_above_maximum", maximum=current_maximum)
        await target._write_lullaby(codec.lullaby_settings(values), settings=values)

    @staticmethod
    async def _set_thermal_adjustment(
        controller: BedController, option: str, *, side: codec.ThermalSide,
    ) -> None:
        target = require_controller(controller, StareepController)
        if not target._thermal or option.upper() not in codec.ThermalAdjustment.__members__:
            raise target.not_supported("temperature adjustment")
        mode = codec.ThermalAdjustment[option.upper()]
        link = target._live()
        with target.sent_state(_THERMAL_ADJUSTMENT[side](option), is_current=lambda: target._is_current(link)):
            await target._write(link, codec.thermal_adjustment(side, mode), target._coordinator.cancel_command)

    async def set_sensor_light(self, on: bool) -> None:
        if self._variant not in app.FI_SENSOR_MASSAGE_MODELS:
            raise self.not_supported("motion-activated light")
        link = self._live()
        cancel = self._coordinator.cancel_command
        with self.sent_state(AUTOMATIC_LIGHT(on), is_current=lambda: self._is_current(link)):
            await self._write(link, app.FI_SENSOR_LIGHT[on], cancel)
            if not on:
                if await _cancelled_after(cancel, app.FI_SENSOR_DIM_MS):
                    note_frame_skipped()
                    return
                await self._set_light_level(link, 0, cancel)
                if await _cancelled_after(cancel, app.FI_SENSOR_OFF_MS):
                    note_frame_skipped()
                    return
                await self._write(link, app.FI_LIGHT_OFF, cancel)
        if not await _cancelled_after(cancel, app.FI_SENSOR_REFRESH_MS):
            await self._write(link, app.FI_SENSOR_LIGHT_QUERY, cancel, probe=True)

    async def set_child_lock(self, on: bool) -> None:
        if self._mi:
            raise self.not_supported("child lock")
        link = self._live()
        cancel = self._coordinator.cancel_command
        with self.sent_state(_CHILD_LOCK(on), is_current=lambda: self._is_current(link)):
            await self._write(link, app.FI_CHILD_LOCK[on], cancel)
        await asyncio.sleep(app.FI_SETTING_REFRESH_MS / 1000)
        await self._write(link, app.FI_CHILD_LOCK_QUERY, cancel, probe=True)

    @staticmethod
    async def _set_sleep_massage(controller: BedController, on: bool) -> None:
        target = require_controller(controller, StareepController)
        if target._variant not in app.FI_SENSOR_MASSAGE_MODELS:
            raise target.not_supported("sleep massage")
        link = target._live()
        cancel = target._coordinator.cancel_command
        with target.sent_state(_SLEEP_MASSAGE(on), is_current=lambda: target._is_current(link)):
            await target._write(link, app.FI_SLEEP_MASSAGE_WRITES[on], cancel)
        if not await _cancelled_after(cancel, app.FI_SLEEP_MASSAGE_REFRESH_MS):
            await target._write(link, app.FI_SLEEP_MASSAGE_QUERY, cancel, probe=True)

    async def set_snore(self, *, mode: str | None = None, sensitivity: str | None = None) -> None:
        link = self._live()
        if self._variant not in app.FI_SNORE_MODELS or (
            sensitivity is not None and self._variant not in app.FI_SNORE_SENSITIVITY_MODELS
        ):
            note_frame_skipped()
            raise invalid("stareep_snore_unavailable")
        cancel = self._coordinator.cancel_command

        def open_reply_window() -> None:
            link.snore = None
            link.snore_received.clear()

        open_reply_window()
        await self._write(link, app.FI_SNORE_QUERY, cancel, probe=True, on_submit=open_reply_window)
        try:
            if not cancel.is_set():
                async with asyncio.timeout(_BASE_TIMEOUT):
                    await link.snore_received.wait()
        except TimeoutError:
            self.forward_controller_state_updates(_SNORE_SENSITIVITY(None))
        if cancel.is_set():
            note_frame_skipped()
            return
        report = link.snore
        if report is None or (
            sensitivity is not None and self._variant != "fi12" and report[1] is None
        ):
            note_frame_skipped()
            raise invalid("stareep_snore_unavailable")
        mode = mode or report[0]
        sensitivity = sensitivity or report[1]

        def await_readback() -> None:
            link.snore = None

        with self.sent_state(
            _SNORE_MODE(mode),
            _SNORE_SENSITIVITY(sensitivity),
            is_current=lambda: self._is_current(link),
        ):
            await self._write(
                link, app.fi_snore_settings(mode, sensitivity), cancel, on_submit=await_readback
            )
        # Preserve the other setting only from the bed's live report.
        await asyncio.sleep(app.FI_SETTING_REFRESH_MS / 1000)
        await self._write(link, app.FI_SNORE_QUERY, cancel, probe=True)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = self._position_buttons() if self._moves else ()
        if not self._mi30_lullaby:
            return buttons
        return (*buttons, ControllerButtonSpec(
            "stareep_lullaby_standard", "Use standard lullaby settings", self._set_lullaby_standard,
            translation_key="stareep_lullaby_standard", cancel_movement=False,
        ))

    def _position_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        extras = self._mi_scene_buttons() if self._mi else self._fi_quick_buttons()
        presets: tuple[ControllerButtonSpec, ...] = ()
        if self._mi:
            cradle = catalog_button(
                "stareep_cradle_sleep",
                "Cradle sleep",
                _recall_cradle_sleep,
                kind=Kind.PRESET,
                invalidates_position=True,
            )
            assert cradle is not None
            presets = (cradle,)
        stretch = catalog_button(
            "stareep_stretch",
            "Stretch",
            _start_stretch,
            kind=Kind.PRESET,
            invalidates_position=True,
        )
        assert stretch is not None
        return (*presets, stretch, *extras)

    def _fi_quick_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        if self._mi:
            return ()
        buttons = []
        for name, (label, frame) in app.FI_QUICK_SCENES.items():
            if name == "waist_care" and self._variant not in app.FI_EXTRA_MOTORS:
                continue
            button = catalog_button(
                f"stareep_fi_{name}", label, partial(self._recall_fi_scene, frame=frame),
                kind=Kind.PRESET, invalidates_position=True,
            )
            if button is not None:
                buttons.append(button)
        scene_labels = {key: scene.label for key, scene in app.FI_SCENES.items()}
        scene_labels["blind_box"] = "Random position"
        for name, label in scene_labels.items():
            button = catalog_button(
                f"stareep_fi_{name}", label, partial(self._select_fi_scene, name=name),
                kind=Kind.PRESET, invalidates_position=True,
            )
            assert button is not None
            buttons.append(button)
        return tuple(buttons)

    @staticmethod
    async def _select_fi_scene(controller: BedController, *, name: str) -> None:
        target = require_controller(controller, StareepController)
        if name != "blind_box":
            await target._run_fi_scene(app.FI_SCENES[name].steps(target._variant))
            return
        back, legs = target._last_blind_box = choice(tuple(
            pair for pair in app.FI_BLIND_BOX_ANGLES if pair != target._last_blind_box
        ))
        await target._run_fi_scene((
            (app.fi_angle(2, back), app.FI_BLIND_BOX_STEP_MS),
            (app.fi_angle(3, legs), app.FI_BLIND_BOX_STEP_MS),
        ))

    @staticmethod
    async def _recall_fi_scene(controller: BedController, *, frame: bytes) -> None:
        target = require_controller(controller, StareepController)
        await target._write(target._live(), frame, target._coordinator.cancel_command)

    def _mi_scene_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec] = []
        for name, (label, _) in app.MI_SCENES.items():
            button = catalog_button(
                # Keys from the 1.0.6 choice, kept now that both versions share them.
                f"stareep_106_mi_{name}",
                label,
                lambda ctrl, name=name: require_controller(ctrl, StareepController)._mi_scene(name),
                kind=Kind.PRESET,
                invalidates_position=True,
            )
            if button is not None:
                buttons.append(button)
        return tuple(buttons)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self._mi30_lullaby:
            return tuple(
                ControllerNumberSpec(
                    str(key), str(key), key, minimum, maximum, 1,
                    partial(self._set_lullaby_number, field=field),
                    PERCENTAGE if maximum == 100 else None,
                    cancel_running=False,
                )
                for field, key in _LULLABY_NUMBERS.items()
                for minimum, maximum in (_LULLABY_NUMBER_RANGES[field],)
            )
        if self.supports_massage:
            return (
                _massage_force_spec("head", "stareep_back_massage_intensity"),
                _massage_force_spec("foot", "stareep_leg_massage_intensity"),
                *(_massage_frequency_spec(zone) for zone in _MASSAGE_ZONES),
            )
        return ()

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        return _FI_ALARM if self._fi else None

    @property
    def supports_clock_sync(self) -> bool:
        return self._fi

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            await super().sync_clock()
            return
        await self._write(self._live(), app.fi_clock(dt_util.now()), self._coordinator.cancel_command)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if self.alarm_capability is None:
            await super().configure_alarm(alarm)
            return
        buzzer = alarm.sound == "alarm"
        frame = app.fi_alarm(
            enabled=alarm.enabled, hour=alarm.hour, minute=alarm.minute, weekdays=alarm.weekdays,
            wake_action=alarm.wake_action, massage=alarm.massage, buzzer=buzzer,
        )
        link, cancel = self._live(), self._coordinator.cancel_command
        with self.sent_state(
            _ALARM_ENABLED(alarm.enabled), _ALARM_BUZZER(buzzer), is_current=lambda: self._is_current(link),
        ):
            await self._write(link, frame, cancel)
        if alarm.enabled:
            await _cancelled_after(cancel, app.FI_ALARM_SAVE_MS)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        if not self._fi:
            return ()
        return (ControllerStateBinarySensorSpec(
            str(_ALARM_ENABLED), str(_ALARM_ENABLED), _ALARM_ENABLED, "mdi:alarm",
            attribute_keys=(_ALARM_BUZZER,), entity_registry_enabled_default=True, entity_category=None,
        ),)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if self._variant == app.MI_NIGHT_MODEL:
            return (
                ControllerStateSensorSpec(
                    str(_NIGHT_REMAINING),
                    str(_NIGHT_REMAINING),
                    _NIGHT_REMAINING,
                    "mdi:timer-outline",
                    native_unit_of_measurement=UnitOfTime.MINUTES,
                    entity_registry_enabled_default=True,
                    entity_category=None,
                ),
            )
        return ()

    @property
    def controller_temperature_specs(self) -> tuple[ControllerTemperatureSpec, ...]:
        if not self._thermal:
            return ()
        return tuple(_temperature_spec(side) for side in codec.ThermalSide)

    async def set_temperature(
        self, side: codec.ThermalSide, power: bool | None, target: float | None
    ) -> None:
        if not self._thermal:
            raise self.not_supported("temperature control")
        link = self._live()
        cancel = self._coordinator.cancel_command
        target_frame = codec.thermal_target(side, target) if target is not None else None
        # Set the requested target before turning on, or turn off before a change.
        if power is False:
            await self._write(link, codec.thermal_power(side, False), cancel)
        if target_frame is not None:
            await self._write(link, target_frame, cancel)
        if power is True:
            await self._write(link, codec.thermal_power(side, True), cancel)
        if not cancel.is_set():
            await self._write(link, codec.THERMAL_QUERY, cancel, probe=True)

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory positions")

    async def program_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory programming")


async def _recall_cradle_sleep(controller: BedController) -> None:
    await controller.write_command(codec.recall(codec.Preset.CRADLE_SLEEP))


def _temperature_spec(side: codec.ThermalSide) -> ControllerTemperatureSpec:
    async def set_temperature(
        controller: BedController, power: bool | None, target: float | None
    ) -> None:
        await require_controller(controller, StareepController).set_temperature(side, power, target)

    return ControllerTemperatureSpec(
        key=f"stareep_{side.name.lower()}_temperature",
        power_key=_THERMAL_POWER[side],
        current_temperature_key=_THERMAL_ACTUAL[side],
        target_temperature_key=_THERMAL_TARGET[side],
        min_temperature=16,
        max_temperature=40,
        step=0.1,
        set_fn=set_temperature,
    )


async def _cancelled_after(cancel: asyncio.Event, milliseconds: int) -> bool:
    try:
        async with asyncio.timeout(milliseconds / 1000):
            await cancel.wait()
    except TimeoutError:
        pass
    return cancel.is_set()


async def _start_stretch(controller: BedController) -> None:
    await require_controller(controller, StareepController).start_stretch()


async def _set_child_lock(controller: BedController, on: bool) -> None:
    await require_controller(controller, StareepController).set_child_lock(on)


async def _set_sensor_light(controller: BedController, on: bool) -> None:
    await require_controller(controller, StareepController).set_sensor_light(on)


def _massage_power_spec(zone: str, key: str) -> ControllerSwitchSpec:
    async def set_power(controller: BedController, on: bool) -> None:
        await require_controller(controller, StareepController).set_massage_power(zone, on)

    return ControllerSwitchSpec(key, key, set_power, massage_active(zone), card=CARD_MASSAGE)


def _massage_force_spec(zone: str, key: str) -> ControllerNumberSpec:
    async def set_force(controller: BedController, value: float) -> None:
        await controller.set_massage_intensity(zone, int(value))

    return ControllerNumberSpec(key, key, massage_intensity(zone), 0, 3, 1, set_force, card=CARD_MASSAGE)


def _massage_frequency_spec(zone: str) -> ControllerNumberSpec:
    async def set_frequency(controller: BedController, value: float) -> None:
        await require_controller(controller, StareepController).set_zone_massage_frequency(
            zone, int(value)
        )

    key = _MASSAGE_FREQUENCY[zone]
    return ControllerNumberSpec(str(key), str(key), key, 1, 4, 1, set_frequency, card=CARD_MASSAGE)


def _massage_timer_spec(zone: str) -> ControllerSelectSpec:
    async def select_timer(controller: BedController, option: str) -> None:
        await require_controller(controller, StareepController).set_zone_massage_timer(
            zone, int(option)
        )

    key = _MASSAGE_TIMER[zone]
    return ControllerSelectSpec(
        str(key),
        str(key),
        key,
        tuple(map(str, app.FI_MASSAGE_TIMERS)),
        select_timer,
        card=CARD_MASSAGE,
    )


def _snore_sensitivity_available(controller: BedController) -> bool:
    ctrl = require_controller(controller, StareepController)
    link = ctrl._link
    return ctrl._variant == "fi12" or link is None or link.snore is None or link.snore[1] is not None


async def _set_snore_mode(controller: BedController, mode: str) -> None:
    await require_controller(controller, StareepController).set_snore(mode=mode)


async def _set_snore_sensitivity(controller: BedController, sensitivity: str) -> None:
    await require_controller(controller, StareepController).set_snore(sensitivity=sensitivity)


async def build_controller(ctx: BuildContext) -> StareepController:
    variant = ctx.variant
    if (
        variant is None
        or variant not in app.CHOICES
        or not app.receiver_confirmed(
            ctx.coordinator.address,
            ctx.data.get(CONF_STAREEP_RECEIVER),
        )
    ):
        raise BedNotConnectedError("stareep_model")
    version_106 = ctx.data.get(CONF_STAREEP_APP_PROFILE) == app106.VERSION_106
    if variant in s3.MODELS:
        await ctx.preload("stareep.mattress")
        from .mattress import MattressController

        # Setup stores this only for a mattress on a frame without motors.
        stored = ctx.stored_capabilities(BED_TYPE_STAREEP) or {}
        return MattressController(
            ctx.coordinator, variant, version_106=version_106, base=stored.get("base") is not False
        )
    return StareepController(ctx.coordinator, variant, version_106=version_106)


_STOP_MOTOR: Final[dict[str, MotorCommandCallable]] = {
    "back": lambda ctrl: ctrl.move_back_stop(),
    "legs": lambda ctrl: ctrl.move_legs_stop(),
}
