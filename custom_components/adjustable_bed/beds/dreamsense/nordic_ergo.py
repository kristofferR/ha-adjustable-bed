"""Nordic-Ergo controls over the shared Richmat GATT session."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.util import dt as dt_util

from ...alarm import AlarmRequest
from ...codec import richmat as codec
from ...command_scheduler import note_frame_skipped
from ...const import BED_TYPE_NORDIC_ERGO, CONF_BED_TYPE, CONF_PROTOCOL_VARIANT
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import nordic_ergo as profile
from ..base import BedController
from ..builder import BuildContext
from ..cancellation import cancellable
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec
from .controller import DreamSenseController
from .receive import SIGNALS, Receive
from .transport import Session

if TYPE_CHECKING:
    from bleak import BleakClient

ALARM_CONFIRMATION: Final = StateKey[str | None]("nordic_ergo_alarm_confirmation")
ALARM_SETTING: Final = StateKey[dict[str, str] | None]("alarm_setting")
REPLY_TIMEOUT_S: Final = 3


class NordicErgoReceive(Receive):
    """Only exact menu and alarm acknowledgements have meaning here."""

    _strict_batch = False

    def __init__(self) -> None:
        super().__init__()
        self._buffer = codec.NextHeaderBuffer(strict_batch=self._strict_batch)
        self.pending = self._buffer.pending
        self.acknowledgements: set[str] = set()

    def feed(self, data: bytes) -> None:
        self.last_ack = None
        self.acknowledgements.clear()
        for frame in self._buffer.feed(data):
            self._common(frame)

    def _common(self, frame: bytes) -> None:
        if signal := SIGNALS.get(frame):
            if signal in ("clock", "light"):
                self.capabilities.add(signal)
            elif signal in ("alarm_added", "alarm_cancelled"):
                self.last_ack = signal
                self.acknowledgements.add(signal)
            else:
                return
            self.alarm_revision += 1


class SingleAlarmController(DreamSenseController):
    """Richmat products with an optional listener and one acknowledged countdown."""

    _receive_type = NordicErgoReceive
    _requires_notify = False
    _cleanup_after_attempt = True

    # Bare acknowledgements do not carry request IDs. Remember an outstanding
    # write by physical link, including if notifications are restarted on it.
    _unconfirmed: tuple[BleakClient, int] | None = None
    _expected_ack: str | None = None
    _alarm_confirmed = False

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    def _notification(
        self, session: Session, sender: BleakGATTCharacteristic, data: bytearray, /
    ) -> None:
        if self._notify_session is not session or not self._current(session):
            return
        super()._notification(session, sender, data)
        if (
            isinstance(self._receive, NordicErgoReceive)
            and self._expected_ack in self._receive.acknowledgements
        ):
            self._alarm_confirmed = True

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._alarm_changed(None, None)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        session = self._live()
        if self._unconfirmed == (session.client, session.generation):
            raise invalid("nordic_ergo_alarm_unconfirmed")
        await self._wait_for_menu("clock")

    async def _wait_for_menu(self, key: str) -> None:
        session = self._live()
        if session.notify is None or self._notify_session is not session:
            raise invalid("dreamsense_capability")
        try:
            async with asyncio.timeout(REPLY_TIMEOUT_S):
                while not self._gate(key):
                    self._alarm_event.clear()
                    await cancellable(self._alarm_event.wait(), self._coordinator.cancel_command)
                    if self._live() is not session or self._notify_session is not session:
                        raise invalid("dreamsense_session")
        except TimeoutError as err:
            raise invalid("dreamsense_capability") from err

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        await self.check_alarm(alarm)
        cancel = self._coordinator.cancel_command
        with self._transaction() as session:
            action = self._alarm_code(alarm) if alarm.enabled else 0
            high: bytes | None = None

            def first_frame() -> bytes:
                nonlocal high
                minutes = (
                    profile.remaining_alarm_minutes(
                        alarm.reference_time, dt_util.now(), alarm.hour, alarm.minute
                    )
                    if alarm.enabled
                    else 0
                )
                if minutes is None:
                    raise invalid("nordic_ergo_alarm_time")
                low, high = codec.signed_countdown(minutes, action)
                return low

            if not await self._send(first_frame, cancel):
                note_frame_skipped()
                return
            assert high is not None

            def submitted() -> None:
                self._unconfirmed = (session.client, session.generation)
                self._expected_ack = "alarm_added" if alarm.enabled else "alarm_cancelled"
                self._alarm_confirmed = False
                self._alarm_changed(None, None)

            try:
                if not await self._send(high, cancel, on_attempt=submitted):
                    return
                async with asyncio.timeout(REPLY_TIMEOUT_S):
                    while not self._alarm_confirmed:
                        self._alarm_event.clear()
                        await cancellable(self._alarm_event.wait(), cancel)
                        self._live()
                self._live()
                self._unconfirmed = None
                setting = (
                    {
                        "time": f"{alarm.hour:02d}:{alarm.minute:02d}",
                        "wake_action": alarm.wake_action,
                    }
                    if alarm.enabled
                    else None
                )
                self._alarm_changed(alarm, setting)
            except TimeoutError as err:
                raise invalid("nordic_ergo_alarm_unconfirmed") from err
            finally:
                self._expected_ack = None

    def _alarm_changed(self, alarm: AlarmRequest | None, setting: dict[str, str] | None) -> None:
        status = None if alarm is None else "saved" if alarm.enabled else "cancelled"
        self.forward_controller_state_updates(ALARM_CONFIRMATION(status), ALARM_SETTING(setting))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.supports_clock_sync:
            return ()
        return (
            ControllerStateSensorSpec(
                "nordic_ergo_alarm_confirmation",
                "nordic_ergo_alarm_confirmation",
                ALARM_CONFIRMATION,
                "mdi:alarm",
                attribute_keys=(ALARM_SETTING,),
            ),
        )


class NordicErgoController(SingleAlarmController):
    _selection_namespace = "nordic_ergo_selection"
    _routes = profile.ROUTES

    @property
    def _io_timeout_s(self) -> float:
        return 5

    @property
    def _tick_ms(self) -> int:
        return profile.TICK_MS

    @property
    def capability_snapshot_policy(self) -> None:
        # Product selection defines the entities. The clock gate must come
        # from this link's reply, not from a saved capability snapshot.
        return None

    def _matches_product(self, product: str) -> bool:
        data = self._coordinator.entry.data
        return (
            data.get(CONF_BED_TYPE) == BED_TYPE_NORDIC_ERGO
            and data.get(CONF_PROTOCOL_VARIANT) == product
        )

    async def _start_session(self, selected: Session) -> None:
        await self._send(
            self.profile.frame(0, single=selected.single, action="deviceFunctionItemExitLimit"),
            own=False,
        )
        if self.supports_clock_sync:
            await self._clock(own=False)
        for action in profile.PROBES:
            await self._send(
                self.profile.frame(1, single=selected.single, action=action), own=False
            )

    async def _clock(self, *, own: bool = True) -> None:
        cancel = self._coordinator.cancel_command if own else None
        for frame in profile.clock_frames(dt_util.now()):
            await self._send(frame, cancel, own=own)

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.product == profile.AFEG300

    @property
    def supports_lights(self) -> bool:
        return self.supports_light_toggle_control

    async def lights_toggle(self) -> None:
        await self.press("BedLight")

    @property
    def supports_massage(self) -> bool:
        return self.profile.product == profile.AFEG300

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # Use the shared light toggle and memory entities for these controls.
        return tuple(
            spec
            for spec in super().controller_button_specs
            if spec.key not in ("BedLight", "MemoryPosition1", "save_MemoryPosition1")
        )


async def build_controller(ctx: BuildContext) -> BedController:
    product = profile.PROFILES.get(ctx.variant)
    if product is None:
        raise invalid("nordic_ergo_product")
    return NordicErgoController(ctx.coordinator, product=product)
