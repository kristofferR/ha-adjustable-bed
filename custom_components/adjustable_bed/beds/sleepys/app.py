"""Explicit Sleepy's Elite app profile backed by the accepted route table.

This profile is selected by the user. NUS, a characteristic UUID, or a device
name never selects it implicitly.
"""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Awaitable, Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import replace
from typing import TYPE_CHECKING, Final, cast

from bleak.exc import BleakError
from homeassistant.const import EntityCategory

from ...card import (
    CARD_LIGHT_LEVEL,
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_PRESET_SAVE,
    CARD_PRESETS,
    CARD_UTILITY,
    CardPlacement,
    memory_card,
)
from ...codec import okin_5a, okin_nframe
from ...command_scheduler import (
    CommandContext,
    Delivery,
    current_command_context,
    delivered,
    note_frame_skipped,
    note_release_failed,
)
from ...const import (
    CONF_SLEEPYS_ELITE_SELECTOR,
    DEVICE_INFO_CHARS,
    DEVICE_INFO_READ_TIMEOUT,
    DEVICE_INFO_SERVICE_UUID,
    SLEEPYS_ELITE_NATIVE_ACTION_MS,
    SLEEPYS_ELITE_SELECTORS,
)
from ...controller_state import StateKey, StateUpdate
from ...execution import ExecutionCapabilities
from ...state_keys import (
    LIGHT_LEVEL,
    MASSAGE_ACTIVE,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from ..builder import BuildContext
from ..catalog_buttons import as_save, on_off_switch
from ..entity_specs import (
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerMotorHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
    build_position_number_spec,
)
from ..running_position import RunningPosition
from .app_routes import CANONICAL_ROUTE_SHA256, ROUTES, SleepysAppRoute

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTService

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
_AppFieldValue = int | bool | float
_ParsedValue = _AppFieldValue | dict[str, float]
_BOX25_SELECTORS = frozenset({"BOX25", "BOX25_STAR"})
_STAR_CODE_SELECTOR = "BOX25_STAR"
_POSITION_SLIDER_SELECTORS = frozenset(
    {"none", "BOX15", "BOX24", "BOX1220", "BOX1221", "BOX2422", "BOX2442"}
)
_POSITION_UI_SELECTORS = _POSITION_SLIDER_SELECTORS | _BOX25_SELECTORS
# Boxes whose STOP is a command of its own. On the others STOP only lets a key go.
_DISTINCT_STOP_SELECTOR = "BOX1220"
_POSITION_BUILDERS = frozenset(
    {"flatPosition", "anti", "zeroGravity", "lounge", "tv", "m1", "m2", "changePosition"}
)
# HomeController shows the save message after three seconds of repeating the key.
_SHARED_SAVE_MS = 3000
# Where a save sends its recall's own key: both names of it on that box.
_SHARED_SAVE_KEYS = frozenset(
    (name, selector)
    for save, recall in (("saveZeroGravity", "zeroGravity"), ("saveLounge", "lounge"), ("saveTv", "tv"))
    for selector in SLEEPYS_ELITE_SELECTORS
    if (route := ROUTES.get((save, selector))) is not None
    and (position := ROUTES.get((recall, selector))) is not None
    and route.payload and route.payload == position.payload
    for name in (save, recall)
)
_MOTOR_BUILDERS = frozenset(
    f"{part}{direction}"
    for part in ("head", "foot", "lumbar", "neckTilt")
    for direction in ("Up", "Down")
)
# The app's position axes 0, 1 and 2 belong to its head, foot and lumbar controllers.
_POSITION_AXES: Final = ("head", "feet", "lumbar")
_APP_REFRESH_MS = 100
_APP_HOLD_MIN_MS = 100
_APP_HOLD_MAX_MS = 60_000
_MOTION_SENSOR_REFRESH_MS = 5_000
_MASSAGE_STARTS: Final = frozenset(
    {"massageOn", "massageMode", "massageMode1", "massageMode2", "massageMode3"}
)
_MASSAGE_QUERY_S: Final = 0.3
_DEADLINE_EPSILON_SECONDS = 1e-9

# Control boxes whose massage and light controls follow the app's MassageView36
# and LightView36 screens (HomeController in com.okin.bedding.sleepy 1.1.5). The
# home view shows those screens for every box but the two BOX25 ones, and its
# 36 handlers never check the box. The box reports neither, so the app keeps
# both itself and writes each of the selected box's own routes once, with fixed
# pauses between frames.
_VIEW36_SELECTORS: Final = frozenset(SLEEPYS_ELITE_SELECTORS) - _BOX25_SELECTORS
# massageMode1, massageMode2 and massageMode3, labelled Steady, Pulse and Wave.
_MASSAGE36_MODES: Final = ("steady", "pulse", "wave")
_MASSAGE36_MAX = 7
# A mode starts at level 3; the app counts its level steps from there.
_MASSAGE36_START_LEVEL = 3
# After massageOff the mode follows at 300 ms and the level steps at 600 ms.
_MASSAGE36_PAUSE_MS = 300
_LIGHT36_MAX = 5
# Five lightReduce steps take any brightness to the lowest before lightAdd counts up.
_LIGHT36_FLOOR_STEPS = 5
# Each massage or brightness step and its STOP are 200 ms apart, as is the light
# button and its STOP.
_STEP36_MS = 200
# Light off holds the light button for the 3 seconds the app asks for.
_LIGHT36_OFF_HOLD_MS = 3_000


_SAVE_BUTTONS: Final = frozenset(
    {
        "sleepys_app_program",
        "sleepys_app_reset_memory",
        "sleepys_app_save_zero_gravity",
        "sleepys_app_save_lounge",
        "sleepys_app_save_tv",
    }
)


def _button_card(key: str) -> CardPlacement:
    """Place an app button in the card by its key."""
    name = key.removeprefix("sleepys_app_")
    if name.startswith("save_"):
        return CARD_PRESET_SAVE
    if name.startswith("preset_"):
        return CARD_PRESETS
    if name.startswith("memory_"):
        return memory_card(int(name.removeprefix("memory_")))
    if name.startswith(("light_", "voice_brightness_")) or name == "rgb_action":
        return CARD_LIGHTING
    if name.startswith("massage_"):
        return CARD_MASSAGE
    return CARD_UTILITY

_REPEATABLE_BUTTONS = {
    "sleepys_app_program": "program",
    "sleepys_app_reset_memory": "resetMemory",
    "sleepys_app_memory_1": "m1",
    "sleepys_app_memory_2": "m2",
    "sleepys_app_light_on": "turnonUnderbedLighting",
    "sleepys_app_light_off": "turnoffUnderbedLighting",
    "sleepys_app_light_mode": "underbedLighting",
    "sleepys_app_light_brightness_down": "lightReduce",
    "sleepys_app_light_brightness_up": "lightAdd",
    "sleepys_app_rgb_action": "change2RGB",
    "sleepys_app_massage_mode_1": "massageMode1",
    "sleepys_app_massage_mode_2": "massageMode2",
    "sleepys_app_massage_mode_3": "massageMode3",
    "sleepys_app_massage_timer": "massageTimer",
    "sleepys_app_massage_wave_down": "waveReduce",
    "sleepys_app_massage_wave_up": "waveAdd",
    "sleepys_app_massage_foot_down": "footStrengthReduce",
    "sleepys_app_massage_foot_up": "footStrengthAdd",
    "sleepys_app_massage_head_down": "headStrengthReduce",
    "sleepys_app_massage_head_up": "headStrengthAdd",
    "sleepys_app_massage_lumbar_down": "meanwhileStrengthReduce",
    "sleepys_app_massage_lumbar_up": "meanwhileStrengthAdd",
    "sleepys_app_massage_toggle": "massageMode",
    "sleepys_app_massage_off": "massageOff",
    "sleepys_app_massage_on": "massageOn",
    "sleepys_app_save_zero_gravity": "saveZeroGravity",
    "sleepys_app_save_lounge": "saveLounge",
    "sleepys_app_save_tv": "saveTv",
    "sleepys_app_preset_flat": "flatPosition",
    "sleepys_app_preset_snore": "anti",
    "sleepys_app_preset_zero_g": "zeroGravity",
    "sleepys_app_preset_lounge": "lounge",
    "sleepys_app_preset_tv": "tv",
}


def suggested_selector(name: str) -> str:
    """The control box the app picks from a Bluetooth name. It never shows its choice.

    The app starts a "Star" name on BOX25 and moves it to BOX25_STAR once the bed names
    its maker; the beds seen so far are all BOX25_STAR.
    """
    if name.startswith("Star"):
        return _STAR_CODE_SELECTOR
    return "BOX1220" if name.startswith("BLE") else "BOX3633"


def _normalize_uuid(value: str) -> str:
    """Normalize full and short GATT UUID spellings for service lookup."""
    normalized = value.strip().lower()
    if len(normalized) == 4:
        return f"0000{normalized}-0000-1000-8000-00805f9b34fb"
    if len(normalized) == 8:
        return f"{normalized}-0000-1000-8000-00805f9b34fb"
    return normalized


def _same_uuid(left: str, right: str) -> bool:
    return _normalize_uuid(left) == _normalize_uuid(right)


# The app's seven swatches, in the order of their codes 1 to 7.
LIGHT_COLORS: Final = ("white", "red", "orange", "yellow", "green", "blue", "purple")
LIGHT_COLOR: Final = StateKey[str | None]("sleepys_app_light_color")
MASSAGE_INTENSITY: Final = massage_intensity("all")
MASSAGE_MODE: Final = StateKey[str | None]("sleepys_app_massage_mode")


def _field_key(field: str) -> StateKey[int | float]:
    """A parsed app field; flags publish as 0 or 1."""
    return StateKey[int | float](f"sleepys_app_{field}")


def _target_key(axis: int) -> StateKey[int | None]:
    return StateKey[int | None](f"sleepys_app_target_axis_{axis}")


class SleepysEliteAppController(RunningPosition):
    """Controller for one explicitly selected Sleepy's Elite app selector."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        selector: str,
    ) -> None:
        super().__init__(coordinator)
        if selector not in SLEEPYS_ELITE_SELECTORS:
            raise ValueError(f"Unsupported Sleepy's Elite selector: {selector!r}")
        self.selector = selector
        self._notify_characteristic: BleakGATTCharacteristic | None = None
        self._write_characteristic: BleakGATTCharacteristic | None = None
        self._initialized = False
        self._position_data: dict[str, float] = {}
        self._app_fields: dict[str, _AppFieldValue] = {}
        if selector not in _VIEW36_SELECTORS:
            self.forward_controller_state_updates(MASSAGE_INTENSITY(0))
        self._light_level = 0
        self._light_level_known = False
        self._light_color_code = 1
        self._targets: dict[int, int] = {}
        self._last_notify_error: str | None = None

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        """Read the app's exact optional Device Information fields after notify setup."""
        client = session.client
        if client is None or not session.is_current():
            return True
        if not any(
            service.uuid.lower() == DEVICE_INFO_SERVICE_UUID for service in (client.services or ())
        ):
            _LOGGER.debug("Sleepy's Device Information service is absent on %s", session.address)
            return True

        values: dict[str, str | None] = {
            "manufacturer_name": None,
            "software_revision": None,
        }
        for field in ("manufacturer_name", "software_revision"):
            if not session.is_current():
                return True
            try:
                raw_value = await asyncio.wait_for(
                    client.read_gatt_char(DEVICE_INFO_CHARS[field]),
                    DEVICE_INFO_READ_TIMEOUT,
                )
            except Exception as err:
                _LOGGER.debug(
                    "Could not read Sleepy's Device Information %s from %s: %s",
                    field,
                    session.address,
                    err,
                )
                continue

            if not session.is_current():
                return True
            try:
                values[field] = raw_value.decode("utf-8").rstrip("\x00")
            except UnicodeDecodeError as err:
                _LOGGER.debug(
                    "Could not decode Sleepy's Device Information %s from %s: %s",
                    field,
                    session.address,
                    err,
                )

        if session.is_current():
            session.store_device_info(values["manufacturer_name"], values["software_revision"])
        return True

    @property
    def execution(self) -> ExecutionCapabilities:
        """The app refreshes held motion every 100 ms, then sends its selector STOP (#483)."""
        return ExecutionCapabilities(hold="stream")

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the selected route's write characteristic."""
        return self._route("keepConnect").write_characteristic

    @property
    def requires_notification_channel(self) -> bool:
        """Always subscribe because the app's response parsers use notifications."""
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app_profile": "sleepys_elite_app",
            "selector": self.selector,
            "canonical_route_sha256": CANONICAL_ROUTE_SHA256,
            # Parsed app state fields; only positions and the timer are entities.
            "app_fields": dict(self._app_fields),
        }

    def _route(self, builder: str) -> SleepysAppRoute:
        try:
            return ROUTES[(builder, self.selector)]
        except KeyError as err:
            raise ValueError(
                f"No accepted Sleepy's route for {builder!r}/{self.selector!r}"
            ) from err

    @staticmethod
    def _characteristic(
        client: object,
        service_uuid: str,
        characteristic_uuid: str,
    ) -> BleakGATTCharacteristic:
        """Resolve a characteristic only within its accepted service route."""
        services = getattr(client, "services", None)
        if services is None:
            raise ConnectionError("BLE services are unavailable")

        service = None
        get_service = getattr(services, "get_service", None)
        if callable(get_service):
            service = get_service(service_uuid)
        if service is None:
            for candidate in services:
                if _same_uuid(candidate.uuid, service_uuid):
                    service = candidate
                    break
        if service is None:
            raise ConnectionError(f"Sleepy's service {service_uuid} is unavailable")

        get_characteristic = getattr(service, "get_characteristic", None)
        characteristic = (
            get_characteristic(characteristic_uuid) if callable(get_characteristic) else None
        )
        if characteristic is None:
            characteristic = next(
                (
                    candidate
                    for candidate in cast("BleakGATTService", service).characteristics
                    if _same_uuid(candidate.uuid, characteristic_uuid)
                ),
                None,
            )
        if characteristic is None:
            raise ConnectionError(f"Sleepy's characteristic {characteristic_uuid} is unavailable")
        return cast("BleakGATTCharacteristic", characteristic)

    async def _ensure_initialized(self) -> None:
        """Send the selector's app setup frame and one same-frame error fallback."""
        if self._initialized:
            return
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to bed")

        setup = self._route("keepConnect")
        characteristic = self._characteristic(
            client, setup.write_service, setup.write_characteristic
        )
        self._write_characteristic = characteristic
        try:
            await self._write_gatt_with_retry(
                setup.write_characteristic,
                setup.payload,
                response=setup.write_with_response,
                characteristic=characteristic,
                cancel_event=asyncio.Event(),
                log_errors=False,
            )
        except BleakError, OSError, TimeoutError:
            # The app's initial write error callback builds and sends the same
            # setup list once. Keep this separate from ordinary command retries.
            await self._write_gatt_with_retry(
                setup.write_characteristic,
                setup.payload,
                response=setup.write_with_response,
                characteristic=characteristic,
                cancel_event=asyncio.Event(),
            )
        self._initialized = True

    async def _write_route(
        self,
        route: SleepysAppRoute,
        *,
        repeat_count: int = 1,
        repeat_delay_ms: int = _APP_REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
        wall_clock_pacing: bool = False,
        own_question: bool = False,
    ) -> None:
        """Write one route. ``own_question`` reads state after a command and is no part of it."""
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to bed")
        await self._ensure_initialized()
        characteristic = self._characteristic(
            client, route.write_service, route.write_characteristic
        )
        if route.builder != "stop" and not own_question:
            context = current_command_context()
            if context is not None:
                # A later value frame means an earlier STOP no longer releases
                # this operation's most recent movement attempt.
                context.cleanup_stop_sent = False
        await self._write_gatt_with_retry(
            route.write_characteristic,
            route.payload,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=route.write_with_response,
            characteristic=characteristic,
            wall_clock_pacing=wall_clock_pacing,
            track_command_write=not own_question,
            on_submit=self._position_started if (
                route.builder in _POSITION_BUILDERS
                or (route.builder, route.selector) in _SHARED_SAVE_KEYS
            ) else None,
            on_write=self._position_ended if route.builder in _MOTOR_BUILDERS else None,
        )

    async def send(self, builder: str) -> None:
        """Send one accepted static route for this selector."""
        await self._write_route(self._route(builder))

    async def _send_dynamic(self, builder: str, values: tuple[int, ...]) -> None:
        """Serialize an accepted logical formula using the selector route's ABI."""
        route = self._route(builder)
        if any(not 0 <= value <= 0xFF for value in values):
            raise ValueError("Sleepy's logical command values must be bytes")
        payload = bytes(values)
        await self._write_route(
            SleepysAppRoute(
                builder=route.builder,
                selector=route.selector,
                logical_values=values,
                payload=payload,
                write_service=route.write_service,
                write_characteristic=route.write_characteristic,
                notify_target=route.notify_target,
                write_with_response=route.write_with_response,
                response_parser=route.response_parser,
            )
        )

    async def _send_with_cleanup(
        self,
        builder: str,
        *,
        acknowledge_context: CommandContext | None = None,
    ) -> bool:
        """Send and settle a release with a fresh event, even after cancellation."""
        if builder == "stop" and self._interrupted:
            return True
        client = self.client
        if client is None or not client.is_connected:
            return False

        release = asyncio.create_task(
            self._write_route(self._route(builder), cancel_event=asyncio.Event())
        )
        caller_cancelled = False
        while not release.done():
            try:
                await asyncio.shield(release)
            except asyncio.CancelledError:
                if release.cancelled():
                    break
                caller_cancelled = True
            except Exception:
                break

        # Surface a failed write before acknowledging it or propagating a
        # cancellation received while the write was being drained.
        release.result()
        if acknowledge_context is not None:
            acknowledge_context.cleanup_stop_sent = True
        if caller_cancelled:
            raise asyncio.CancelledError
        return True

    async def _wait_until_or_cancel(
        self,
        when: float,
        deadline: float,
        cancel_event: asyncio.Event,
    ) -> bool:
        """Wait for a refresh slot without sleeping past cancellation or deadline."""
        now = self._monotonic()
        if cancel_event.is_set() or now >= deadline - _DEADLINE_EPSILON_SECONDS:
            return False
        remaining = min(when, deadline) - now
        if remaining <= 0:
            return True

        timer = asyncio.create_task(self._sleep(remaining))
        cancelled = asyncio.create_task(cancel_event.wait())
        try:
            done, _ = await asyncio.wait((timer, cancelled), return_when=asyncio.FIRST_COMPLETED)
            return (
                timer in done
                and not cancel_event.is_set()
                and self._monotonic() < deadline - _DEADLINE_EPSILON_SECONDS
            )
        finally:
            for task in (timer, cancelled):
                if not task.done():
                    task.cancel()
            await asyncio.gather(timer, cancelled, return_exceptions=True)

    def _monotonic(self) -> float:
        return asyncio.get_running_loop().time()

    async def _sleep(self, seconds: float) -> None:
        await asyncio.sleep(seconds)

    async def _write_route_before_deadline(
        self,
        route: SleepysAppRoute,
        deadline: float,
        cancel_event: asyncio.Event,
    ) -> bool:
        """Bound one pending acknowledged write and cancel it at the active deadline."""
        remaining = deadline - self._monotonic()
        if remaining <= _DEADLINE_EPSILON_SECONDS or cancel_event.is_set():
            return False

        async def write() -> None:
            await self._write_route(route, cancel_event=cancel_event)

        write_task = asyncio.create_task(write())
        deadline_task = asyncio.create_task(self._sleep(remaining))
        cancelled = asyncio.create_task(cancel_event.wait())
        try:
            done, _ = await asyncio.wait(
                (write_task, deadline_task, cancelled),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if write_task in done:
                await write_task
                return not cancel_event.is_set()
            return False
        finally:
            for task in (write_task, deadline_task, cancelled):
                if not task.done():
                    task.cancel()
            await asyncio.gather(write_task, deadline_task, cancelled, return_exceptions=True)

    async def _run_refresh_window(
        self,
        route: SleepysAppRoute,
        duration_ms: int,
        *,
        release: bool,
        from_first_key: bool = False,
    ) -> bool:
        """Refresh at the accepted cadence for an elapsed window, then release once.

        A save's window runs ``from_first_key``: the box counts only the keys it gets.
        Return whether any refresh frame was written.
        """
        now = self._monotonic()
        cancel_event = self._coordinator.cancel_command
        deadline = now + duration_ms / 1000
        next_refresh = now
        context = current_command_context()
        failed = False
        written = False
        try:
            shared = (route.builder, route.selector) in _SHARED_SAVE_KEYS
            with self._save_hold(_SHARED_SAVE_MS if shared else None):
                while await self._wait_until_or_cancel(next_refresh, deadline, cancel_event):
                    started = self._monotonic()
                    if started >= deadline - _DEADLINE_EPSILON_SECONDS:
                        break
                    if not await self._write_route_before_deadline(route, deadline, cancel_event):
                        break
                    now = self._monotonic()
                    if from_first_key and not written:
                        deadline = now + duration_ms / 1000
                    written = True
                    if cancel_event.is_set() or now >= deadline - _DEADLINE_EPSILON_SECONDS:
                        break
                    next_refresh = now + _APP_REFRESH_MS / 1000
        except BaseException:
            failed = True
            raise
        finally:
            if release:
                try:
                    await self._send_with_cleanup("stop", acknowledge_context=context)
                except Exception as err:
                    if not failed:
                        raise
                    note_release_failed(err)
                    _LOGGER.debug("Sleepy's STOP cleanup failed", exc_info=True)
        return written

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Refresh one held app action until its elapsed deadline, then send STOP."""
        self.validate_hold_control(control, duration_ms)
        if await self._run_refresh_window(self._route(control), duration_ms, release=True):
            await self._ask_for_massage(control)

    async def set_motion_sensor(self, *, enabled: bool) -> None:
        """Run the app's cancellable five-second sensor refresh without STOP."""
        builder = "motionSensorOn" if enabled else "motionSensorOff"
        if not await self._run_refresh_window(
            self._route(builder), _MOTION_SENSOR_REFRESH_MS, release=False
        ):
            # The switch must not show a setting the bed never received.
            raise ConnectionError("Sleepy's motion sensor setting was not sent")

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Set up the chosen route, then subscribe to its response characteristic."""
        self._notify_callback = callback
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to bed")
        await self._ensure_initialized()

        route = self._route("keepConnect")
        service_uuid, characteristic_uuid = route.notify_target.split("/", 1)
        self._notify_characteristic = self._characteristic(
            client, service_uuid, characteristic_uuid
        )
        await client.start_notify(self._notify_characteristic, self._handle_notification)

    async def stop_notify(self) -> None:
        """Remove the selected response subscription on the current connection."""
        client = self.client
        if client is not None and client.is_connected and self._notify_characteristic is not None:
            try:
                await client.stop_notify(self._notify_characteristic)
            except BleakError:
                _LOGGER.debug("Could not stop Sleepy's notification subscription", exc_info=True)
        self._notify_characteristic = None

    def on_disconnect(self) -> None:
        """Invalidate callbacks and connection-local initialization immediately."""
        self._notify_characteristic = None
        self._write_characteristic = None
        self._initialized = False

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Write a single route frame with its accepted selector mode."""
        route = self._route("keepConnect")
        await self._write_gatt_with_retry(
            route.write_characteristic,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=route.write_with_response,
            characteristic=self._write_characteristic,
        )

    def _handle_notification(
        self,
        characteristic: BleakGATTCharacteristic,
        data: bytearray,
    ) -> None:
        """Parse only fully validated frames and apply updates atomically."""
        client = self.client
        if (
            client is None
            or not client.is_connected
            or self._notify_characteristic is not characteristic
        ):
            return
        raw = bytes(data)
        self.forward_raw_notification(characteristic.uuid, raw)
        updates = self._parse_notification(raw)
        if updates is None:
            return

        positions = cast(dict[str, float] | None, updates.pop("_positions", None))
        if positions is not None:
            self._position_data.update(positions)
            for index, axis in enumerate(_POSITION_AXES):
                # The sensors existing entries already have keep their values.
                updates[f"position_axis_{index}"] = positions[axis]
                if self._notify_callback is not None:
                    self._notify_callback(axis, positions[axis])
        if updates:
            state_updates: list[StateUpdate] = []
            for key, value in updates.items():
                if not isinstance(value, (int, bool, float)):
                    continue
                timer_code = value if type(value) is int else None
                self._app_fields[key] = value
                if key == "field_0x47":
                    # The app's light flag. Kept by the coordinator, so it
                    # outlives this controller, which each connection replaces.
                    state_updates.append(UNDER_BED_LIGHTS_ON(value is True))
                if isinstance(value, bool):
                    value = int(value)
                state_updates.append(_field_key(key)(value))
                if (
                    key == "field_0x0b"
                    and self.supports_massage_timer
                    and timer_code is not None
                    and 1 <= timer_code <= 3
                ):
                    state_updates.append(MASSAGE_TIMER_MINUTES(timer_code * 10))
            self.forward_controller_state_updates(*state_updates)

    def _parse_notification(self, raw: bytes) -> dict[str, _ParsedValue] | None:
        """Decode a complete accepted parser branch without partial state writes."""
        if self.selector == "BOX15":
            if len(raw) > 3 and raw[:2] == b"\xed\x80":
                if len(raw) < 7:
                    return None
                return {
                    "field_0x6b": raw[3],
                    "field_0x83": raw[5],
                    "field_0x73": raw[4],
                    "field_0x7b": raw[6],
                    "field_0x67": any((raw[3], raw[5], raw[4], raw[6])),
                }
            if len(raw) == 23:
                return {
                    "field_0x0b": raw[19] & 0x0F,
                    "field_0x13": _box15_norm(raw[11] & 0x07),
                    "field_0x1b": _box15_norm(raw[12]),
                    "field_0x23": raw[21],
                }
            if len(raw) == 16:
                return {
                    "field_0x0b": raw[14] & 0x0F,
                    "field_0x23": raw[14] >> 4,
                    "field_0x13": _box15_norm(raw[7]),
                    "field_0x1b": _box15_norm(raw[8]),
                }
            if len(raw) == 10:
                return {
                    "field_0x0b": raw[8] & 0x0F,
                    "field_0x23": 1,
                    "field_0x13": 0,
                    "field_0x1b": 0,
                }
            return None

        if self.selector in _BOX25_SELECTORS:
            if raw[:2] == b"\xa5\x0c":
                if len(raw) < 8:
                    return None
                values: dict[str, int | bool | float | dict[str, float]] = _status_fields(raw)
                return values
            if raw[:2] == b"\xa5\x0b":
                if len(raw) < 16:
                    return None
                seconds = (raw[4] << 8) | raw[5]
                code = 0 if seconds <= 0 or seconds > 1800 else min(3, (seconds + 599) // 600)
                return {
                    "field_0x0b": code,
                    "field_0x23": raw[6] & 0x0F,
                    "field_0x13": raw[7] & 0x0F,
                    "field_0x1b": raw[7] & 0x0F,
                    "field_0x53": raw[14] >> 4,
                    "field_0x4b": raw[14] & 0x0F,
                    "field_0x47": (raw[14] & 0x0F) > 0,
                    "field_0x43": (raw[15] >> 4) == 1,
                }
            if raw[:2] == b"\xa5\x0d":
                if len(raw) < 19:
                    return None
                return {
                    "_positions": {
                        axis: float(min(100, raw[offset]))
                        for axis, offset in zip(_POSITION_AXES, (4, 6, 8), strict=True)
                    },
                    "field_0x5f": raw[17] == 0,
                }
            return None

        if raw[:2] == b"\xa5\x0c":
            if len(raw) < 8:
                return None
            return _status_fields(raw)
        if raw[:3] == b"\xa5\x0b\x0e":
            if len(raw) < 9:
                return None
            seconds = (raw[4] << 8) | raw[5]
            code = 0 if seconds <= 0 or seconds > 1800 else min(3, (seconds + 599) // 600)
            return {
                "field_0x0b": code * 10,
                "field_0x23": raw[6] - 1,
                "field_0x13": _conv3(raw[7] & 0x0F),
                "field_0x1b": _conv3(raw[8]),
            }
        return None

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return False

    @property
    def supports_preset_anti_snore(self) -> bool:
        return False

    @property
    def supports_preset_tv(self) -> bool:
        return False

    @property
    def supports_preset_lounge(self) -> bool:
        return False

    @property
    def supports_lights(self) -> bool:
        return self.selector in _BOX25_SELECTORS or self.selector in _VIEW36_SELECTORS

    @property
    def supports_under_bed_lights(self) -> bool:
        return self.supports_lights

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def light_state_is_assumed(self) -> bool:
        return self.supports_lights

    @property
    def supports_massage(self) -> bool:
        return self.selector in _BOX25_SELECTORS or self.selector in _VIEW36_SELECTORS

    @property
    def supports_massage_toggle_control(self) -> bool:
        # The 36 massage screen starts massage with a mode, never with this toggle.
        return self.selector not in _VIEW36_SELECTORS and super().supports_massage_toggle_control

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self.supports_massage

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["all"] if self.supports_massage else []

    @property
    def massage_intensity_max(self) -> int:
        return 7

    @property
    def supports_massage_timer(self) -> bool:
        return self.selector in _BOX25_SELECTORS

    @property
    def massage_timer_options(self) -> list[int]:
        # Timer codes 1/2/3 are the 10/20/30 minute choices.
        return [10, 20, 30] if self.supports_massage_timer else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False  # The app's timer codes are durations only.

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in (10, 20, 30):
            raise ValueError("Sleepy's massage timer is 10, 20 or 30 minutes")
        await self.set_massage_timer_code(minutes // 10)

    @property
    def supports_light_level_control(self) -> bool:
        return self.supports_lights

    @property
    def light_level_max(self) -> int:
        return _LIGHT36_MAX if self.selector in _VIEW36_SELECTORS else 6

    @property
    def held_control_options(self) -> tuple[str, ...]:
        controls = [
            control
            for spec in self.motor_control_specs
            if spec.hold is not None
            for control in (spec.hold.up_control, spec.hold.down_control)
        ]
        controls.extend(
            spec.hold.control for spec in self.controller_button_specs if spec.hold is not None
        )
        return tuple(dict.fromkeys(controls))

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise ValueError(f"Unsupported Sleepy's held control: {control!r}")
        if not _APP_HOLD_MIN_MS <= duration_ms <= _APP_HOLD_MAX_MS:
            raise ValueError("Choose a duration from 0.1 to 60 seconds")

    def _value_route(self, control: str, value: float) -> SleepysAppRoute:
        if not math.isfinite(value) or not value.is_integer():
            raise ValueError("Sleepy's value controls accept whole numbers only")
        code = int(value)
        codec = okin_5a if self.selector == _STAR_CODE_SELECTOR else okin_nframe
        if control.startswith("position_axis_"):
            axis_text = control.removeprefix("position_axis_")
            if (
                axis_text not in {"0", "1", "2"}
                or self.selector not in _POSITION_UI_SELECTORS
                or not 0 <= code <= 200
            ):
                raise ValueError(f"Unsupported Sleepy's value control: {control!r}")
            payload = codec.position_target(int(axis_text), code)
            builder = "changePosition"
        elif control == "light_level":
            if self.selector not in _BOX25_SELECTORS or not 0 <= code <= 6:
                raise ValueError("Sleepy's light level must be between 0 and 6")
            payload = codec.extended(0x00, code)
            builder = "changeLightBrightness"
        elif control == "light_color_code":
            if self.selector not in _BOX25_SELECTORS or not 1 <= code <= 7:
                raise ValueError("Sleepy's current color control accepts codes 1 to 7")
            payload = codec.extended(0x01, code)
            builder = "changeLightColorLevel"
        elif control == "massage_timer_code":
            if self.selector not in _BOX25_SELECTORS or code not in (1, 2, 3):
                raise ValueError("Sleepy's massage timer code must be 1, 2, or 3")
            payload = codec.extended(0x07, code)
            builder = "changeMassageTime"
        elif control == "massage_intensity_all":
            if self.selector not in _BOX25_SELECTORS or not 0 <= code <= 7:
                raise ValueError("Sleepy's combined massage intensity must be 0 to 7")
            intensity = 0 if code == 0 else code + 1
            payload = codec.extended(0x06, intensity, intensity)
            builder = "changeMassageIntensity"
        else:
            raise ValueError(f"Unsupported Sleepy's value control: {control!r}")

        return replace(self._route(builder), logical_values=tuple(payload), payload=payload)

    @property
    def has_lumbar_support(self) -> bool:
        return True

    @property
    def supports_position_feedback(self) -> bool:
        """Only the BOX25 control boxes report head, foot and lumbar positions."""
        return self.selector in _BOX25_SELECTORS

    @property
    def supports_direct_position_control(self) -> bool:
        """The BOX25 target is one frame the bed carries out and reports on."""
        return self.selector in _BOX25_SELECTORS

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """Head, foot and lumbar sliders that show the position the bed reports.

        Each keeps the unique ID of the target number it replaces, so the user's
        entity carries over. The other control boxes report no position and keep
        their target numbers.
        """
        if self.selector not in _BOX25_SELECTORS:
            return ()
        return tuple(
            replace(
                build_position_number_spec(axis, max_value=100.0, unit=POSITION_UNIT_PERCENT),
                key=f"controller_number_sleepys_app_target_axis_{index}",
            )
            for index, axis in enumerate(_POSITION_AXES)
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key=axis,
                translation_key=axis,
                open_fn=lambda ctrl, builder=up: cast(SleepysEliteAppController, ctrl).send(
                    builder
                ),
                close_fn=lambda ctrl, builder=down: cast(SleepysEliteAppController, ctrl).send(
                    builder
                ),
                stop_fn=lambda ctrl: cast(SleepysEliteAppController, ctrl).stop_all(),
                max_angle=100,
                hold=ControllerMotorHoldSpec(
                    up_control=up,
                    down_control=down,
                    start_delay_ms=_APP_HOLD_MIN_MS,
                    release_delay_ms=_APP_REFRESH_MS,
                    stop_scope="side",
                    press_hold_ms=SLEEPYS_ELITE_NATIVE_ACTION_MS,
                    press_is_native=True,
                ),
            )
            for axis, up, down in (
                ("head", "headUp", "headDown"),
                ("feet", "footUp", "footDown"),
                ("lumbar", "lumbarUp", "lumbarDown"),
                ("neck", "neckTiltUp", "neckTiltDown"),
            )
            if (up, self.selector) in ROUTES and (down, self.selector) in ROUTES
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs: list[ControllerNumberSpec] = []
        # A control box that reports no position shows the last target it was sent.
        if self.selector in _POSITION_SLIDER_SELECTORS:
            for axis in range(3):
                key = f"sleepys_app_target_axis_{axis}"
                specs.append(
                    ControllerNumberSpec(
                        key=key,
                        translation_key=key,
                        state_key=_target_key(axis),
                        native_min_value=0,
                        native_max_value=100,
                        native_step=1,
                        set_fn=lambda ctrl, value, axis=axis: cast(
                            SleepysEliteAppController, ctrl
                        ).set_position_target(axis, int(value)),
                    )
                )
        if self.selector in _BOX25_SELECTORS:
            specs.append(
                ControllerNumberSpec(
                    key="light_level",
                    translation_key="light_level",
                    state_key=LIGHT_LEVEL,
                    native_min_value=0,
                    native_max_value=6,
                    native_step=1,
                    set_fn=lambda ctrl, value: cast(
                        SleepysEliteAppController, ctrl
                    ).set_light_slider_value(int(value)),
                    card=CARD_LIGHT_LEVEL,
                )
            )
        return tuple(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self.selector in _VIEW36_SELECTORS:
            return (
                ControllerSelectSpec(
                    key="sleepys_app_massage_mode",
                    translation_key="sleepys_app_massage_mode",
                    state_key=MASSAGE_MODE,
                    options=_MASSAGE36_MODES,
                    select_fn=lambda ctrl, mode: cast(
                        SleepysEliteAppController, ctrl
                    ).set_massage_mode(mode),
                    card=CARD_MASSAGE,
                ),
            )
        if self.selector not in _BOX25_SELECTORS:
            return ()
        return (
            ControllerSelectSpec(
                key="sleepys_app_light_color",
                translation_key="sleepys_app_light_color",
                state_key=LIGHT_COLOR,
                options=LIGHT_COLORS,
                select_fn=lambda ctrl, color: cast(
                    SleepysEliteAppController, ctrl
                ).set_light_color_code(LIGHT_COLORS.index(color) + 1),
                card=CARD_LIGHTING,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec] = []
        app_actions = {
            "sleepys_app_program": ("program", "Program", "mdi:content-save-outline"),
            "sleepys_app_reset_memory": ("resetMemory", "Reset memory", "mdi:backup-restore"),
            "sleepys_app_query_position": (
                "queryPosition",
                "Refresh position state",
                "mdi:refresh",
            ),
            "sleepys_app_memory_1": ("m1", "Memory 1", "mdi:numeric-1-box"),
            "sleepys_app_memory_2": ("m2", "Memory 2", "mdi:numeric-2-box"),
            "sleepys_app_save_zero_gravity": (
                "saveZeroGravity",
                "Save zero gravity",
                "mdi:content-save",
            ),
            "sleepys_app_save_lounge": ("saveLounge", "Save lounge", "mdi:content-save"),
            "sleepys_app_save_tv": ("saveTv", "Save TV", "mdi:content-save"),
            "sleepys_app_preset_flat": ("flatPosition", "Flat", "mdi:bed"),
            "sleepys_app_preset_snore": ("anti", "Anti-snore", "mdi:sleep-off"),
            "sleepys_app_preset_zero_g": ("zeroGravity", "Zero gravity", "mdi:rocket-launch"),
            "sleepys_app_preset_lounge": ("lounge", "Lounge", "mdi:seat-recline-normal"),
            "sleepys_app_preset_tv": ("tv", "TV", "mdi:television"),
        }
        if self.selector in _BOX25_SELECTORS:
            app_actions.update(
                {
                    "sleepys_app_light_mode": (
                        "underbedLighting",
                        "Light mode",
                        "mdi:lightbulb-multiple",
                    ),
                    "sleepys_app_light_brightness_down": (
                        "lightReduce",
                        "Reduce light",
                        "mdi:brightness-5",
                    ),
                    "sleepys_app_light_brightness_up": (
                        "lightAdd",
                        "Increase light",
                        "mdi:brightness-7",
                    ),
                    "sleepys_app_rgb_action": ("change2RGB", "RGB action", "mdi:palette"),
                    "sleepys_app_massage_mode_1": ("massageMode1", "Massage mode 1", "mdi:vibrate"),
                    "sleepys_app_massage_mode_2": ("massageMode2", "Massage mode 2", "mdi:vibrate"),
                    "sleepys_app_massage_mode_3": ("massageMode3", "Massage mode 3", "mdi:vibrate"),
                    "sleepys_app_massage_query": (
                        "queryMassage",
                        "Refresh massage state",
                        "mdi:refresh",
                    ),
                    "sleepys_app_massage_wave_down": (
                        "waveReduce",
                        "Previous massage wave",
                        "mdi:chevron-left",
                    ),
                    "sleepys_app_massage_wave_up": (
                        "waveAdd",
                        "Next massage wave",
                        "mdi:chevron-right",
                    ),
                    "sleepys_app_massage_foot_down": (
                        "footStrengthReduce",
                        "Reduce foot massage",
                        "mdi:chevron-down",
                    ),
                    "sleepys_app_massage_foot_up": (
                        "footStrengthAdd",
                        "Increase foot massage",
                        "mdi:chevron-up",
                    ),
                    "sleepys_app_massage_head_down": (
                        "headStrengthReduce",
                        "Reduce head massage",
                        "mdi:chevron-down",
                    ),
                    "sleepys_app_massage_head_up": (
                        "headStrengthAdd",
                        "Increase head massage",
                        "mdi:chevron-up",
                    ),
                    "sleepys_app_massage_lumbar_down": (
                        "meanwhileStrengthReduce",
                        "Reduce lumbar massage",
                        "mdi:chevron-down",
                    ),
                    "sleepys_app_massage_lumbar_up": (
                        "meanwhileStrengthAdd",
                        "Increase lumbar massage",
                        "mdi:chevron-up",
                    ),
                    "sleepys_app_massage_toggle": ("massageMode", "Massage mode", "mdi:vibrate"),
                }
            )

        for key, (builder, name, icon) in app_actions.items():
            if (builder, self.selector) not in ROUTES:
                continue
            add = as_save if key.startswith("sleepys_app_save_") else (lambda spec: spec)
            specs.append(
                add(ControllerButtonSpec(
                    key=key,
                    name=name,
                    translation_key=key,
                    icon=icon,
                    press_fn=lambda ctrl, key=key, builder=builder: cast(
                        SleepysEliteAppController, ctrl
                    )._press_app_action(key, builder),
                    card=_button_card(key),
                    # Saving, programming or resetting overwrites stored
                    # positions, so the card asks first.
                    requires_confirmation=key in _SAVE_BUTTONS,
                    # The bed reports both itself; the queries are fallbacks.
                    diagnostic=key
                    in ("sleepys_app_query_position", "sleepys_app_massage_query"),
                    # Clearing the saved memory is maintenance: there to enable.
                    entity_registry_enabled_default=key != "sleepys_app_reset_memory",
                    hold=(
                        ControllerHoldSpec(
                            control=builder,
                            start_delay_ms=_APP_HOLD_MIN_MS,
                            release_delay_ms=_APP_REFRESH_MS,
                        )
                        if key in _REPEATABLE_BUTTONS and key not in _SAVE_BUTTONS
                        else None
                    ),
                ))
            )

        # The app's voice shortcuts (STOP, one-step brightness, position
        # targets 0 and 100) repeat the light, brightness buttons and position
        # sliders, so they stay available through those entities only.
        return tuple(specs)

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs: list[ControllerSwitchSpec] = []
        if self.selector in _VIEW36_SELECTORS:
            # The massage screen's on/off button. The box reports nothing, so the
            # switch shows what was last sent, as level and mode changes do.
            specs.append(
                on_off_switch(
                    "sleepys_app_massage",
                    "massage",
                    lambda ctrl: cast(SleepysEliteAppController, ctrl).massage_on(),
                    lambda ctrl: cast(SleepysEliteAppController, ctrl).massage_off(),
                    state_key=MASSAGE_ACTIVE,
                    assumed_state=True,
                    icon="mdi:vibrate",
                    card=CARD_MASSAGE,
                )
            )
        if self.selector in _BOX25_SELECTORS and all(
            (builder, self.selector) in ROUTES for builder in ("massageOn", "massageOff")
        ):
            # The app's Massage on and Massage off buttons; the bed reports neither.
            specs.append(
                on_off_switch(
                    "sleepys_app_massage",
                    "massage",
                    lambda ctrl: cast(SleepysEliteAppController, ctrl)._press_app_action(
                        "sleepys_app_massage_on", "massageOn"
                    ),
                    lambda ctrl: cast(SleepysEliteAppController, ctrl)._press_app_action(
                        "sleepys_app_massage_off", "massageOff"
                    ),
                    icon="mdi:vibrate",
                    card=CARD_MASSAGE,
                )
            )
        if ("motionSensorOn", self.selector) not in ROUTES:
            return tuple(specs)
        return (
            *specs,
            ControllerSwitchSpec(
                key="sleepys_app_motion_sensor",
                translation_key="sleepys_app_motion_sensor",
                set_fn=lambda ctrl, enabled: cast(
                    SleepysEliteAppController, ctrl
                ).set_motion_sensor(enabled=enabled),
                icon="mdi:motion-sensor",
                assumed_state=True,
                # A setting, not a dashboard control: there to enable.
                entity_category=EntityCategory.CONFIG,
                entity_registry_enabled_default=False,
            ),
        )

    async def _press_app_action(self, key: str, builder: str) -> None:
        # A BOX25 bed carries out a recall after its release frame.
        recall = self.selector in _BOX25_SELECTORS and key.startswith(
            ("sleepys_app_preset_", "sleepys_app_memory_")
        )
        context = current_command_context()
        sent = True
        try:
            if key in _REPEATABLE_BUTTONS:
                saving = key in _SAVE_BUTTONS and (builder, self.selector) in _SHARED_SAVE_KEYS
                sent = await self._run_refresh_window(
                    self._route(builder),
                    _SHARED_SAVE_MS if saving else SLEEPYS_ELITE_NATIVE_ACTION_MS,
                    release=True,
                    from_first_key=saving,
                )
            else:
                await self.send(builder)
        finally:
            if recall and context is not None:
                # That release frame starts the move, so a Stop still has to stop it.
                context.cleanup_stop_sent = False
        if recall:
            await self.follow_autonomous_move()
        if sent:
            await self._ask_for_massage(builder)

    async def _ask_for_massage(self, builder: str) -> None:
        """Ask the bed for its massage state, as the app does after choosing a mode.

        Strength and timer wait for a report that massage runs.
        """
        if self.selector not in _BOX25_SELECTORS or builder not in _MASSAGE_STARTS:
            return
        due = self._monotonic() + _MASSAGE_QUERY_S
        if not await self._wait_until_or_cancel(due, math.inf, self._coordinator.cancel_command):
            return
        try:
            await self._write_route(self._route("queryMassage"), own_question=True)
        except (BleakError, ConnectionError, TimeoutError):
            _LOGGER.debug("Sleepy's massage state was not refreshed", exc_info=True)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        # The app's state fields carry no proven meaning beyond the timer and
        # light level the select and number show; they stay in diagnostics.
        # The position sensors predate the sliders and stay for existing setups.
        if self.selector not in _BOX25_SELECTORS:
            return ()
        return tuple(
            ControllerStateSensorSpec(
                key=f"sleepys_app_position_axis_{axis}",
                translation_key=f"sleepys_app_position_axis_{axis}",
                state_key=_field_key(f"position_axis_{axis}"),
                icon="mdi:bed-outline",
                native_unit_of_measurement="%",
                entity_registry_enabled_default=True,
                suggested_display_precision=0,
                card=CARD_UTILITY,
            )
            for axis in range(3)
        )

    async def set_position_target(self, axis: int, target: int) -> None:
        if self.selector not in _POSITION_UI_SELECTORS:
            raise ValueError("This bed model cannot move to a set position")
        if axis not in range(3):
            raise ValueError("Unsupported Sleepy's position target")
        if not 0 <= target <= 100:
            raise ValueError("Sleepy's position target must be between 0 and 100")

        if self.selector not in _POSITION_SLIDER_SELECTORS:
            # BOX25 voice and UI value calls are one-shot; the app then only listens.
            await self._send_position_value(axis, target)
            await self.follow_autonomous_move()
            return

        # The app's drag-end callback sends STOP and then recentres its slider at
        # 50 through this same handler, which drops a change within 500 ms of
        # the last one it accepted. A single commit therefore ends at STOP.
        context = current_command_context()
        failed = False
        try:
            await self._send_position_value(axis, target)
        except BaseException:
            failed = True
            raise
        finally:
            try:
                await self._send_with_cleanup("stop", acknowledge_context=context)
            except Exception as err:
                if not failed:
                    raise
                note_release_failed(err)
                _LOGGER.debug("Sleepy's position STOP cleanup failed", exc_info=True)

    async def _send_position_value(self, axis: int, target: int) -> None:
        route = self._value_route(f"position_axis_{axis}", float(target))
        await self._send_dynamic(route.builder, route.logical_values)
        self._targets[axis] = target
        self.forward_controller_state_updates(_target_key(axis)(target))

    async def set_light_level(self, level: int) -> None:
        """Send the controller-level brightness value, including voice value zero."""
        if self.selector in _VIEW36_SELECTORS:
            if not 0 <= level <= _LIGHT36_MAX:
                raise ValueError("Sleepy's light level must be between 0 and 5")
            # adjust36LightBrightness: down to the lowest brightness, then up to the level.
            steps = (
                *(("lightReduce", _STEP36_MS), ("stop", _STEP36_MS)) * _LIGHT36_FLOOR_STEPS,
                *(("lightAdd", _STEP36_MS), ("stop", _STEP36_MS)) * level,
            )
            with self.sent_state(LIGHT_LEVEL(level)):
                await self._send36(steps)
            return
        route = self._value_route("light_level", float(level))
        await self._send_dynamic(route.builder, route.logical_values)
        self._light_level = level
        self._light_level_known = True
        self.forward_controller_state_updates(LIGHT_LEVEL(level))

    async def set_light_slider_value(self, level: int) -> None:
        """Adapt the HA slider's zero endpoint to the separate light-off route."""
        if not 0 <= level <= self.light_level_max:
            raise ValueError("Sleepy's light level must be between 0 and 6")
        if not self._light_ui_enabled():
            raise ValueError("Sleepy's light slider requires enabled under-bed lighting")
        if level == 0:
            await self.lights_off()
            return
        await self.set_light_level(level)

    async def set_light_color_code(self, code: int) -> None:
        route = self._value_route("light_color_code", float(code))
        if not self._light_ui_enabled():
            raise ValueError("Sleepy's light palette requires enabled under-bed lighting")
        await self._send_dynamic(route.builder, route.logical_values)
        self._light_color_code = code
        self.forward_controller_state_updates(LIGHT_COLOR(LIGHT_COLORS[code - 1]))

    async def set_massage_timer_code(self, code: int) -> None:
        route = self._value_route("massage_timer_code", float(code))
        if not self._massage_is_active():
            raise ValueError("Sleepy's massage timer requires active massage")
        if self._app_fields.get("field_0x0b") == code:
            return
        # The app's interruptByOther event clears pending position events only.
        # HA value commits have no app gesture queue to retain or replay.
        def show(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                self._app_fields["field_0x0b"] = code
            elif delivery is Delivery.PARTIAL:
                self._app_fields.pop("field_0x0b", None)  # The bed may hold either timer.

        # The cache settles before the timer is published.
        with self.sent_state(MASSAGE_TIMER_MINUTES(code * 10)), delivered(show):
            await self._send_dynamic(route.builder, route.logical_values)

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone != "all":
            raise ValueError("Sleepy's exposes one all-zone massage intensity")
        if self.selector in _VIEW36_SELECTORS:
            if not 0 <= level <= _MASSAGE36_MAX:
                raise ValueError("Sleepy's combined massage intensity must be 0 to 7")
            mode, _ = self._massage36()
            if not mode and level == 0:
                await self.massage_off()
                return
            # From off, a level starts the first mode, as turning massage on does.
            await self._set_massage36(mode or 1, level)
            return
        route = self._value_route("massage_intensity_all", float(level))
        if not self._massage_is_active():
            raise ValueError("Sleepy's massage intensity requires active massage")
        # Event4 clears queued position events. It does not reset a running
        # axis, transition state, or send a STOP frame.
        await self._send_dynamic(route.builder, route.logical_values)
        self.forward_controller_state_updates(MASSAGE_INTENSITY(level))

    async def set_massage_mode(self, mode: str) -> None:
        """A 36-screen mode button, which starts the mode at level 3 from off."""
        if self.selector not in _VIEW36_SELECTORS or mode not in _MASSAGE36_MODES:
            raise ValueError("Sleepy's massage mode is steady, pulse or wave")
        number = _MASSAGE36_MODES.index(mode) + 1
        running, level = self._massage36()
        if number == running:
            return  # The app ignores the running mode's button.
        await self._set_massage36(number, level if running else _MASSAGE36_START_LEVEL)

    def _massage36(self) -> tuple[int, int]:
        """The running mode (1 to 3, or 0 when off or unknown) and level, as last sent.

        The box reports neither, and the coordinator keeps them across the
        controller it builds for each connection.
        """
        state = self._coordinator.controller_state
        mode, level = state.get(MASSAGE_MODE), state.get(MASSAGE_INTENSITY)
        if mode not in _MASSAGE36_MODES or type(level) is not int or level < 1:
            return 0, 0
        return _MASSAGE36_MODES.index(mode) + 1, level

    async def _set_massage36(self, mode: int, level: int) -> None:
        """adjust36Massage: massageOff, the mode at 300 ms, then the level from 3 at 600 ms."""
        steps: tuple[tuple[str, int], ...] = (
            ("massageOff", _MASSAGE36_PAUSE_MS),
            (f"massageMode{mode}", _MASSAGE36_PAUSE_MS),
        )
        if level == 0:
            steps = (*steps, ("massageOff", 0))
        else:
            step = (
                "meanwhileStrengthAdd"
                if level >= _MASSAGE36_START_LEVEL
                else "meanwhileStrengthReduce"
            )
            count = abs(level - _MASSAGE36_START_LEVEL)
            steps = (*steps, *((step, _STEP36_MS), ("stop", _STEP36_MS)) * count)
        with self._sent_massage36(mode if level else 0, level):
            await self._send36(steps)

    def _sent_massage36(self, mode: int, level: int) -> AbstractContextManager[None]:
        """Publish the massage a 36-screen change leaves running, as far as it was sent."""
        return self.sent_state(
            MASSAGE_ACTIVE(level > 0),
            MASSAGE_MODE(_MASSAGE36_MODES[mode - 1] if mode else None),
            MASSAGE_INTENSITY(level),
        )

    async def _send36(self, steps: Sequence[tuple[str, int]]) -> None:
        """Write each route once, then pause, as the 36 massage and light screens do.

        Stop ends the sequence. A press it cuts off before its STOP, a step or a
        held button's refresh, still gets one, sent with a fresh event.
        """
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        unreleased = failed = finished = False
        try:
            for index, (builder, pause_ms) in enumerate(steps):
                started = self._monotonic()
                if cancel.is_set():
                    return
                following = steps[index + 1][0] if index + 1 < len(steps) else None
                if builder != "stop":
                    # A press is released by its STOP, or a held one when its
                    # refresh ends. Armed first: a failed write may still have gone out.
                    unreleased = following in ("stop", builder)
                await self._write_route(self._route(builder), cancel_event=cancel)
                if builder == "stop":
                    # A STOP the writer held back for Stop still needs the fresh one.
                    unreleased = cancel.is_set()
                if following is None:
                    finished = True
                    return
                # Pauses run from each write's start, like the app's timers.
                if not await self._wait_until_or_cancel(
                    started + pause_ms / 1000, started + pause_ms / 1000 + 1, cancel
                ):
                    return
        except BaseException:
            failed = True
            raise
        finally:
            if not finished:
                # Stop, a replacing command or a failure held back the rest.
                note_frame_skipped()
            if unreleased:
                try:
                    await self._send_with_cleanup("stop", acknowledge_context=context)
                except Exception as err:
                    if not failed:
                        raise
                    note_release_failed(err)
                    _LOGGER.debug("Sleepy's STOP cleanup failed", exc_info=True)

    def _massage_is_active(self) -> bool:
        # HomeState's active flag comes from either reported strength. The
        # same field offset on the device holds the light palette instead.
        return any(self._app_fields.get(key, 0) > 0 for key in ("field_0x13", "field_0x1b"))

    def _light_ui_enabled(self) -> bool:
        # The reported palette nibble, which controls power independently of
        # brightness, or a later On or Off sent from Home Assistant.
        return self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True

    async def lights_on(self) -> None:
        if self.selector in _VIEW36_SELECTORS:
            # toggle36Light, which the app's "light on" voice command also runs:
            # the light button once, STOP 200 ms later. The button toggles, so a
            # light already sent on gets no second press.
            if self._coordinator.controller_state.get(UNDER_BED_LIGHTS_ON) is True:
                return
            with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
                await self._send36((("underbedLighting", _STEP36_MS), ("stop", 0)))
            return
        # Counts until the bed's next report, since Home Assistant does not
        # always receive one after its own command (#1808).
        with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
            await self.send("turnonUnderbedLighting")

    async def lights_off(self) -> None:
        if self.selector in _VIEW36_SELECTORS:
            # turnOff36LightWithVoice: the light button held for 3 seconds, its
            # 100 ms refresh timed from the first press, then STOP.
            presses = _LIGHT36_OFF_HOLD_MS // _APP_REFRESH_MS
            with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
                await self._send36(
                    (*(("underbedLighting", _APP_REFRESH_MS),) * presses, ("stop", 0))
                )
            return
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self.send("turnoffUnderbedLighting")
        self._light_level = 0
        self._light_level_known = True
        self.forward_controller_state_updates(LIGHT_LEVEL(0))

    async def massage_on(self) -> None:
        if self.selector in _VIEW36_SELECTORS:
            # turnOn36Massage: the first mode alone starts massage, at level 3.
            with self._sent_massage36(1, _MASSAGE36_START_LEVEL):
                await self.send("massageMode1")
            return
        if not self.supports_massage:
            await super().massage_toggle()
        await self.send("massageOn")
        await self._ask_for_massage("massageOn")

    async def massage_off(self) -> None:
        if self.selector in _VIEW36_SELECTORS:
            with self._sent_massage36(0, 0):
                await self.send("massageOff")
            return
        if not self.supports_massage:
            await super().massage_off()
        await self.send("massageOff")

    async def massage_toggle(self) -> None:
        if not self.supports_massage:
            await super().massage_toggle()
        await self.send("massageMode")
        await self._ask_for_massage("massageMode")

    async def move_head_up(self) -> None:
        await self.send("headUp")

    async def move_head_down(self) -> None:
        await self.send("headDown")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self.move_head_up()

    async def move_back_down(self) -> None:
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self.send("footUp")

    async def move_legs_down(self) -> None:
        await self.send("footDown")

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    async def move_lumbar_up(self) -> None:
        await self.send("lumbarUp")

    async def move_lumbar_down(self) -> None:
        await self.send("lumbarDown")

    async def move_lumbar_stop(self) -> None:
        await self.stop_all()

    async def stop_all(self) -> None:
        """Stop, and end a position the box runs by itself.

        The app sends voiceStop to a star box and a BOX25 one only. On the star box it
        moves nothing, so it goes out at any time; on BOX25 it is a position frame, so
        only while a position may run. The app ends a section on its way to a number with
        that position frame on both boxes, so the star box gets it too while one may run.
        The other boxes get the app's ordinary STOP, which only lets a key go: a motor key
        ends the position there, as on their sibling apps.
        """

        def send(builder: str) -> Callable[[], Awaitable[object]]:
            return lambda: self._send_with_cleanup(builder)

        if self.selector == _STAR_CODE_SELECTOR:
            reset = self._position_may_run

            async def interrupt() -> None:
                try:
                    await self._send_with_cleanup("voiceStop")
                finally:
                    if reset:
                        await self._write_route(
                            replace(
                                self._route("voiceStop"),
                                payload=okin_5a.position_target(0x07, 0x00),
                            ),
                            cancel_event=asyncio.Event(),
                        )

            await self._stop_then_interrupt(send("stop"), interrupt)
            return
        if self.selector in _BOX25_SELECTORS and self._position_may_run:
            await self._stop_then_interrupt(send("stop"), send("voiceStop"))
            return
        if self.selector != _DISTINCT_STOP_SELECTOR and self._position_may_run:
            # BOX15 answers no write, so its key goes out twice.
            keeson = self.selector == "BOX15"
            await self._press_then_stop(
                send("headUp"),
                send("stop"),
                repeat=keeson,
                interval_s=_APP_REFRESH_MS / 1000 if keeson else None,
            )
            return
        context = current_command_context()
        if context is not None:
            for preempted in context.preempted_contexts:
                if preempted.cleanup_stop_sent:
                    preempted.cleanup_stop_sent = False
                    return
        await self._stop_then_interrupt(send("stop"), None)

    async def preset_flat(self) -> None:
        await self.send("flatPosition")

    async def preset_memory(self, memory_num: int) -> None:
        builder = {1: "m1", 2: "m2"}.get(memory_num)
        if builder is None:
            raise ValueError("Sleepy's Elite has two app memory slots")
        await self.send(builder)

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError("Sleepy's Elite app routes do not save memory slots")

    async def set_motor_position(self, motor: str, position: int) -> None:
        """Send a head, foot or lumbar target as the app's position slider does."""
        if motor not in _POSITION_AXES:
            raise ValueError(f"Unknown motor: {motor}")
        await self.set_position_target(_POSITION_AXES.index(motor), position)

    async def read_positions(self, motor_count: int = 2) -> None:
        """Ask as the app does; only the BOX25 control boxes answer with positions."""
        if self.selector in _BOX25_SELECTORS:
            await self.send("queryPosition")


def _box15_norm(value: int) -> int:
    if value == 3:
        return 2
    if value == 6:
        return 3
    return value


def _conv3(value: int) -> int:
    return value % 3 + value // 3 + (1 if value > 1 else 0)


def _status_fields(raw: bytes) -> dict[str, _ParsedValue]:
    field_7b = {5: 17, 6: 19}.get(raw[5], 9)
    field_83 = raw[4]
    return {
        "field_0x6b": raw[6],
        "field_0x83": field_83,
        "field_0x73": raw[7],
        "field_0x7b": field_7b,
        "field_0x67": field_83 != 0,
    }


def require_selector_route(client: object, selector: str) -> None:
    """Raise ConnectionError unless the link has the selector's setup and response targets.

    Every connection resolves both before the app's first command, so a guided
    change checks exactly what the runtime will require.
    """
    route = ROUTES[("keepConnect", selector)]
    SleepysEliteAppController._characteristic(
        client, route.write_service, route.write_characteristic
    )
    service_uuid, characteristic_uuid = route.notify_target.split("/", 1)
    SleepysEliteAppController._characteristic(
        client, service_uuid, characteristic_uuid
    )


async def build_controller(ctx: BuildContext) -> SleepysEliteAppController:
    """Build the controller for the selected control box, options taking precedence."""
    selector = ctx.coordinator.entry.options.get(
        CONF_SLEEPYS_ELITE_SELECTOR, ctx.data.get(CONF_SLEEPYS_ELITE_SELECTOR)
    )
    if selector is None:
        raise ValueError("Sleepy's Elite app profile requires an explicit selector")
    return SleepysEliteAppController(ctx.coordinator, selector)
