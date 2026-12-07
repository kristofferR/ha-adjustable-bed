"""Address-bound Emons motion and presets over one verified BLE writer."""

from __future__ import annotations

import asyncio
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from bluetooth_data_tools import parse_advertisement_data
from homeassistant.components import bluetooth
from homeassistant.util import dt as dt_util

from ..alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ..app_session import app_session
from ..bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    RSSI_INVALIDATED,
    advertisement_time_marker,
)
from ..card import CARD_MASSAGE, CARD_UTILITY
from ..codec import emons as codec
from ..command_scheduler import (
    Delivery,
    capture_caller_cancellation,
    current_command_context,
    delivered,
    note_frame_skipped,
)
from ..controller_state import StateKey, StateUpdate
from ..errors import BedNotConnectedError, EmonsManagementBackendError, invalid
from ..execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ..profiles import emons as app
from ..state_keys import MASSAGE_ACTIVE, MASSAGE_TIMER_MINUTES, massage_intensity
from .base import BedController, require_controller
from .bluez_write import native_bluez_backend, write_bluez_with_admission
from .catalog_buttons import Kind, catalog_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ..coordinator import AdjustableBedCoordinator
    from .builder import BuildContext
    from .lifecycle import ControllerSession


# The sleep timer's choices in minutes, as the select's options. The app's
# 30 and 35 buttons send each other's duration; these send what they say.
SLEEP_TIMER: Final = StateKey[str | None]("emons_sleep_timer")
SLEEP_TIMER_OPTIONS: Final = ("off", "10", "15", "20", "25", "30", "35")
# Model 0's alarm: vibrate at an intensity, or vibrate and move to memory A or B.
_ALARM_MODES: Final = {"massage": (1, 0), "memory_1": (2, 0), "memory_2": (2, 1)}


@dataclass
class _Vibration:
    """The vibration page's wave and intensity, which later massage frames resend."""

    wave: int = 0
    intensity: int = 0


class _CommandEnded(Exception):
    """A cancellation or deadline overtook the next GATT attempt."""


@dataclass(frozen=True, slots=True)
class _Link:
    client: BleakClient
    backend: object
    writer: BleakGATTCharacteristic
    generation: int


def require_advertisement(hass: HomeAssistant, address: str) -> None:
    """Require a fresh packet for this receiver that carries the service."""
    now = advertisement_time_marker()
    address = address.upper()
    for connectable in (True, False):
        info = bluetooth.async_last_service_info(hass, address, connectable=connectable)
        if (
            info is not None
            and info.address.upper() == info.device.address.upper() == address
            and 0 <= now - info.time <= MAX_ADVERTISEMENT_AGE_SECONDS
            and info.rssi > RSSI_INVALIDATED
            and isinstance((raw := getattr(info, "raw", None)), bytes)
            and codec.SERVICE_UUID in parse_advertisement_data((raw,)).service_uuids
        ):
            return
    # HA's merged service list can carry old UUIDs into a fresh name-only record.
    raise BedNotConnectedError("emons_advertisement")


def resolve_writer(client: BleakClient, address: str) -> BleakGATTCharacteristic:
    """Resolve the sole writer on the exact live service, without GATT I/O."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError("emons_receiver")
    # The management backend can await its ATT queue before a write is sent.
    # The scheduler cannot revoke its admission at that boundary.
    management = getattr(sys.modules.get("habluetooth.client_mgmt"), "HaMgmtClient", None)
    if management is not None and isinstance(getattr(client, "_backend", None), management):
        raise EmonsManagementBackendError()
    try:
        services = [service for service in client.services if service.uuid == codec.SERVICE_UUID]
        if len(services) == 1:
            matches = [char for char in services[0].characteristics if char.uuid == codec.WRITE_UUID]
            if len(matches) == 1 and "write-without-response" in matches[0].properties:
                return matches[0]
    except BleakError as err:
        raise BedNotConnectedError("emons_receiver") from err
    raise BedNotConnectedError("emons_receiver")


def require_selection(data: Mapping[str, object], address: str, model: str | None) -> None:
    """Fail closed on an unconfirmed address or model."""
    if model is None or model not in app.MODELS or not app.confirms_address(data, address):
        raise BedNotConnectedError("emons_receiver")


class EmonsController(BedController):
    """Send a single start and release for each manual movement."""

    def __init__(self, coordinator: AdjustableBedCoordinator, model: str) -> None:
        super().__init__(coordinator)
        self._model = model
        self._moves = app.movements(model)
        self._link: _Link | None = None
        # The app keeps these while it runs; a reconnect must not reset them.
        self._vibration = app_session(
            coordinator.hass, str(coordinator.address), ("emons", model), _Vibration
        )

    @property
    def control_characteristic_uuid(self) -> str:
        return codec.WRITE_UUID

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        return frozenset({codec.WRITE_UUID})

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = session.client
        address = self._coordinator.address
        if (
            client is None
            or not session.is_current()
            or session.address.upper() != address.upper()
            or not app.confirms_address(self._coordinator.entry.data, address)
        ):
            raise BedNotConnectedError("emons_receiver")
        writer = resolve_writer(client, address)
        require_advertisement(self._coordinator.hass, address)
        self._link = _Link(
            client, getattr(client, "_backend", None), writer, self._coordinator.connection_generation,
        )

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    def on_disconnect(self) -> None:
        self._link = None

    def _require_current(self, link: _Link) -> None:
        if (
            self._link is not link
            or self.client is not link.client
            or getattr(link.client, "_backend", None) is not link.backend
            or not link.client.is_connected
            or self._coordinator.connection_generation != link.generation
        ):
            note_frame_skipped()
            raise BedNotConnectedError()

    def _connection(self) -> _Link:
        link = self._link
        if link is None:
            note_frame_skipped()
            raise BedNotConnectedError()
        self._require_current(link)
        return link

    async def _send(
        self,
        link: _Link,
        frame: bytes,
        cancel: asyncio.Event,
        *,
        deadline: float | None = None,
        on_submit: Callable[[], None] | None = None,
        on_rejected: Callable[[], None] | None = None,
        cleanup: bool = False,
        admission: Callable[[], None] | None = None,
    ) -> None:
        self._require_current(link)
        context = current_command_context() if not cleanup else None
        caller_cancelling = capture_caller_cancellation()

        def admit() -> None:
            self._require_current(link)
            if cleanup:
                return
            if caller_cancelling():
                note_frame_skipped()
                raise asyncio.CancelledError
            if admission is not None:
                try:
                    admission()
                except BaseException:
                    note_frame_skipped()
                    raise
            now = asyncio.get_running_loop().time()
            if (
                cancel.is_set()
                or (deadline is not None and now >= deadline)
                or (context is not None and (
                    (context.hold_deadline is not None and now >= context.hold_deadline)
                    or (context.caller_is_cancelling is not None and context.caller_is_cancelling())
                ))
            ):
                note_frame_skipped()
                raise _CommandEnded

        def dispatch() -> None:
            admit()
            if on_submit is not None:
                on_submit()

        backend = native_bluez_backend(link.client)

        async def bluez_write(outbound: bytes) -> None:
            assert backend is not None
            await write_bluez_with_admission(
                link.client, backend, link.writer, outbound, response=False,
                admit=admit, on_submit=on_submit, on_rejected=on_rejected,
            )

        await self._write_gatt_with_retry(
            codec.WRITE_UUID, frame, cancel_event=cancel, response=False,
            characteristic=link.writer, expected_client=link.client, before_write=admit,
            on_submit=dispatch if backend is None else None,
            write_operation=bluez_write if backend is not None else None,
            settle_write=True, write_timeout=1.0, track_command_write=not cleanup,
        )

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(hold="latched")

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._moves)

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self._moves:
            raise self.not_supported(control)
        if not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS:
            raise invalid("emons_hold_duration", limit=LATCHED_HOLD_CEILING_MS)

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        self.validate_hold_control(f"{motor}_{direction}", duration_ms)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link = self._connection()
        context = current_command_context()
        if context is not None:
            context.hold_owns_release = True
        cancel = self._coordinator.cancel_command
        deadline = asyncio.get_running_loop().time() + self.leased_hold_ms(duration_ms) / 1000
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        def mark_rejected() -> None:
            nonlocal submitted
            submitted = False

        async def release() -> None:
            if not submitted:
                return
            try:
                await self._send(link, codec.command(codec.RELEASE), asyncio.Event(), cleanup=True)
            except Exception as err:
                if context is not None:
                    context.hold_cleanup_error = err
                raise
            if context is not None:
                context.cleanup_stop_sent = True

        async with self.releasing(release):
            timer = asyncio.timeout_at(deadline)
            write_timed_out = False
            try:
                async with timer:
                    try:
                        await self._send(
                            link, codec.command(self._moves[control]), cancel,
                            deadline=deadline, on_submit=mark_submitted, on_rejected=mark_rejected,
                        )
                    except TimeoutError:
                        write_timed_out = True
                        raise
                    await cancel.wait()
            except _CommandEnded:
                return
            except TimeoutError:
                if write_timed_out or not timer.expired():
                    raise
                if not submitted:
                    note_frame_skipped()

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Only stand-alone preset frames may use this entry point."""
        if repeat_count != 1 or command not in _PRESET_FRAMES:
            raise self.not_supported("raw or repeated writes")
        try:
            await self._send(
                self._connection(), command, cancel_event or self._coordinator.cancel_command,
            )
        except _CommandEnded:
            return

    async def _write(
        self, frames: tuple[bytes, ...], *, admit_last: Callable[[], None] | None = None
    ) -> None:
        """Send an app sequence in order, as one command.

        ``admit_last`` also admits the final frame, just before it is written.
        """
        link = self._connection()
        try:
            for index, frame in enumerate(frames):
                last = index == len(frames) - 1
                try:
                    await self._send(
                        link, frame, self._coordinator.cancel_command,
                        admission=admit_last if last else None,
                    )
                except asyncio.CancelledError:
                    if not last:
                        note_frame_skipped()  # The rest of the sequence never goes out.
                    raise
        except _CommandEnded:
            return

    @property
    def _vibrates(self) -> bool:
        """Only model 0 has the vibration page and the alarm page."""
        return self._model == "m0"

    @property
    def supports_massage(self) -> bool:
        return self._vibrates

    @property
    def auto_enable_massage(self) -> bool:
        return self._vibrates

    async def _set_massage(self, enabled: bool) -> None:
        if enabled:
            # The sequence passes the lowest intensity before restoring the current one.
            with self.sent_state(
                MASSAGE_ACTIVE(True), MASSAGE_TIMER_MINUTES(10), self._intensity_shown()
            ):
                await self._write(codec.massage_on(self._vibration.wave, self._vibration.intensity))
        else:
            with self.sent_state(MASSAGE_ACTIVE(False), MASSAGE_TIMER_MINUTES(None)):
                await self._write((codec.command(codec.MASSAGE_OFF),))

    async def _stop_alarm(self) -> None:
        # Its second frame is massage off.
        with self.sent_state(MASSAGE_ACTIVE(False), MASSAGE_TIMER_MINUTES(None)):
            await self._write(codec.stop_alarm())

    async def _set_wave(self, wave: int) -> None:
        def remember(delivery: Delivery) -> None:
            # The wave frame goes out first.
            if delivery is not Delivery.NONE:
                self._vibration.wave = wave

        with delivered(remember), self.sent_state(MASSAGE_ACTIVE(True)):
            await self._write(codec.massage_wave(wave, self._vibration.intensity))

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self._vibrates

    @property
    def massage_intensity_zones(self) -> list[str]:
        return ["all"]

    @property
    def massage_intensity_max(self) -> int:
        return len(codec.MASSAGE_INTENSITY)

    def massage_intensity_min(self, zone: str) -> int:
        del zone
        return 1

    def _intensity_shown(self) -> StateUpdate:
        """The intensity a restarting sequence ends on; unknown if it is cut short."""
        return massage_intensity("all")(self._vibration.intensity + 1)

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        if zone != "all" or not 1 <= level <= self.massage_intensity_max:
            raise self.not_supported("massage intensity")
        def remember(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:
                self._vibration.intensity = level - 1

        with (
            delivered(remember),
            self.sent_state(MASSAGE_ACTIVE(True), massage_intensity("all")(level)),
        ):
            await self._write((codec.command(codec.MASSAGE_INTENSITY[level - 1]),))

    @property
    def supports_massage_timer(self) -> bool:
        return self._vibrates

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(codec.MASSAGE_TIMER)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        # Massage off is the Massage switch.
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in codec.MASSAGE_TIMER:
            raise self.not_supported("massage timer")
        with self.sent_state(
            MASSAGE_ACTIVE(True), MASSAGE_TIMER_MINUTES(minutes), self._intensity_shown()
        ):
            await self._write(codec.massage_timer(minutes, self._vibration.wave, self._vibration.intensity))

    async def _set_sleep_timer(self, option: str) -> None:
        if option not in SLEEP_TIMER_OPTIONS:
            raise self.not_supported("sleep timer")
        minutes = 0 if option == "off" else int(option)
        with self.sent_state(SLEEP_TIMER(option)):
            await self._write((codec.clock_at(dt_util.now()), codec.sleep_timer(minutes)))

    @property
    def supports_clock_sync(self) -> bool:
        return True

    async def sync_clock(self) -> None:
        await self._write((codec.clock_at(dt_util.now()),))

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self._vibrates:
            return None
        return AlarmCapability(
            wake_actions=tuple(_ALARM_MODES),
            weekdays=True,
            massage_intensities=len(codec.MASSAGE_INTENSITY),
            confirm_actions=frozenset({"memory_1", "memory_2"}),
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.enabled and not alarm.weekdays:
            # The app turns an alarm without a weekday off.
            raise invalid("emons_alarm_weekdays")
        if alarm.wake_action != "massage" and alarm.massage_intensity != 1:
            # Moving to a memory vibrates at the bed's own strength.
            raise invalid("emons_alarm_intensity")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        mode, position = _ALARM_MODES[alarm.wake_action]
        # A STOP on another selected bed after the clock still keeps this alarm unset.
        await self._write((
            codec.clock_at(dt_util.now()),
            codec.alarm(
                alarm.enabled,
                [day in alarm.weekdays for day in range(7)],
                mode,
                position,
                alarm.massage_intensity - 1,
                alarm.hour * 3600 + alarm.minute * 60,
            ),
        ), admit_last=ALARM_WRITE_ADMISSION.get())

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._vibrates:
            return ()
        return (ControllerSwitchSpec(
            "emons_massage", "emons_massage",
            lambda ctrl, enabled: require_controller(ctrl, EmonsController)._set_massage(enabled),
            state_key=MASSAGE_ACTIVE, assumed_state=True, card=CARD_MASSAGE,
        ),)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (ControllerSelectSpec(
            "emons_sleep_timer", "emons_sleep_timer", SLEEP_TIMER, SLEEP_TIMER_OPTIONS,
            lambda ctrl, option: require_controller(ctrl, EmonsController)._set_sleep_timer(option),
        ),)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(motor: str) -> MotorControlSpec:
            up, down = f"{motor}_up", f"{motor}_down"
            return MotorControlSpec(
                motor, motor,
                lambda ctrl: ctrl.hold_control(up, app.TAP_MS),
                lambda ctrl: ctrl.hold_control(down, app.TAP_MS),
                lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side"),
                timed_move_fn=lambda ctrl, raise_motor, ms: ctrl.hold_control(
                    up if raise_motor else down, ms,
                ),
            )

        return tuple(spec(control.removesuffix("_up")) for control in self._moves if control.endswith("_up"))

    async def move_back_up(self) -> None:
        await self.hold_control("back_up", app.TAP_MS)

    async def move_back_down(self) -> None:
        await self.hold_control("back_down", app.TAP_MS)

    async def move_legs_up(self) -> None:
        await self.hold_control("legs_up", app.TAP_MS)

    async def move_legs_down(self) -> None:
        await self.hold_control("legs_down", app.TAP_MS)

    async def move_head_up(self) -> None:
        await self.hold_control("head_up", app.TAP_MS)

    async def move_head_down(self) -> None:
        await self.hold_control("head_down", app.TAP_MS)

    async def move_feet_up(self) -> None:
        raise self.not_supported("independent foot movement")

    async def move_feet_down(self) -> None:
        raise self.not_supported("independent foot movement")

    async def stop_all(self) -> None:
        """Scheduler cancellation lets the running movement release its own link."""

    move_back_stop = move_legs_stop = move_head_stop = move_feet_stop = stop_all

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1, 2})

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return ("Memory A", "Memory B")

    async def preset_flat(self) -> None:
        await self.write_command(codec.command(codec.RECALL["flat"]))

    async def preset_zero_g(self) -> None:
        await self.write_command(codec.command(codec.RECALL["zero_g"]))

    async def preset_anti_snore(self) -> None:
        await self.write_command(codec.command(codec.RECALL["anti_snore"]))

    async def preset_memory(self, memory_num: int) -> None:
        await self.write_command(codec.command(codec.RECALL[self._memory_key(memory_num)]))

    async def program_memory(self, memory_num: int) -> None:
        await self.write_command(codec.command(codec.SAVE[self._memory_key(memory_num)]))

    def _memory_key(self, memory_num: int) -> str:
        if not 1 <= memory_num <= self.memory_slot_count:
            raise self.not_supported("memory slot")
        return ("a", "b")[memory_num - 1]

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        cancel = ControllerButtonSpec(
            "emons_cancel_preset", "Cancel preset",
            lambda ctrl: ctrl.write_command(codec.command(codec.CANCEL_PRESET)),
            translation_key="emons_cancel_preset", card=CARD_UTILITY, icon="mdi:stop",
        )
        preset_saves = tuple(
            save_button(
                f"emons_save_{key}", f"Save {name}",
                lambda ctrl, key=key: ctrl.write_command(codec.command(codec.SAVE[key])),
                enforce_confirmation=True,
            )
            for key, name in (("zero_g", "Zero gravity"), ("anti_snore", "Anti-snore"))
        )
        memory_saves = tuple(
            save_button(
                f"program_memory_{slot}", f"Save {name}",
                lambda ctrl, slot=slot: ctrl.program_memory(slot),
                meaning=f"Save Memory {slot}", enforce_confirmation=True, requires_confirmation=True,
            )
            for slot, name in enumerate(self.memory_slot_names, 1)
        )
        if not self._vibrates:
            return (cancel, *preset_saves, *memory_saves)
        waves = tuple(
            catalog_button(
                f"emons_massage_wave_{wave + 1}", f"Massage wave {wave + 1}",
                lambda ctrl, wave=wave: require_controller(ctrl, EmonsController)._set_wave(wave), kind=Kind.MASSAGE,
            )
            for wave in range(len(codec.MASSAGE_WAVE))
        )
        stop_alarm = ControllerButtonSpec(
            "emons_stop_alarm", "Stop alarm",
            lambda ctrl: require_controller(ctrl, EmonsController)._stop_alarm(),
            translation_key="emons_stop_alarm", card=CARD_UTILITY, icon="mdi:alarm-off",
        )
        return (cancel, *preset_saves, *memory_saves, *(w for w in waves if w), stop_alarm)


_PRESET_FRAMES = frozenset(codec.command(code) for code in (
    *codec.RECALL.values(), *codec.SAVE.values(), codec.CANCEL_PRESET,
))


async def build_controller(ctx: BuildContext) -> BedController:
    # A migration preview uses a synthetic address and only lists static controls.
    model = ctx.variant
    if model is None or model not in app.MODELS:
        raise BedNotConnectedError("emons_receiver")
    return EmonsController(ctx.coordinator, model)
