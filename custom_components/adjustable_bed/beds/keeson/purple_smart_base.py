"""The explicit Premium and Premium Plus layouts of Purple Smart Base."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, suppress
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import UnitOfTime

from ...bluetooth_transport import advertised_local_name
from ...card import CARD_MASSAGE
from ...codec import keeson as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import CONF_HAS_MASSAGE, KEESON_VARIANT_PURPLE_PREMIUM_PLUS
from ...controller_state import StateKey, StateUpdate
from ...errors import BedCommandTimedOutError, BedModelMismatchError, BedNotConnectedError, invalid
from ...profiles import keeson as profiles
from ...state_keys import (
    AUTOMATIC_LIGHT,
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from ..base import require_controller
from ..cancellation import settled
from ..catalog_buttons import save_button
from ..entity_specs import ControllerButtonSpec, ControllerSelectSpec, ControllerStateSensorSpec
from .controller import (
    _MOTION_LIGHT_TIMERS,
    _MOTOR_BITS,
    PURPLE_STATUS_REPLY_TIMEOUT_S,
    KeesonController,
)
from .sialiy import writer_response

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


MASSAGE_ZONE: Final = StateKey[str | None]("purple_massage_zone")
MASSAGE_SECONDS: Final = StateKey[int | None]("purple_massage_seconds")
_DURATION_OPTIONS: Final = {"0 s": 0, **_MOTION_LIGHT_TIMERS, "10 min 30 s": 21}
_RELEASE: Final = codec.p2(codec.RELEASE, "p2_padded")
RECEIVER_MISMATCH: Final = "purple_smart_base_receiver_mismatch"


def receiver_roles(
    hass: HomeAssistant,
    client: BleakClient,
    variant: str,
    address: str,
    *names: str | None,
) -> tuple[BleakGATTCharacteristic, bool, BleakGATTCharacteristic | None]:
    """Qualify the selected model during setup and again for every live route."""
    if not client.is_connected or client.address.upper() != address.upper():
        raise BedNotConnectedError
    for connectable in (True, False):
        info = bluetooth.async_last_service_info(hass, address, connectable=connectable)
        if info is not None:
            names += (info.name, advertised_local_name(info))
    opposite_prefix = "base-i5" if variant == KEESON_VARIANT_PURPLE_PREMIUM_PLUS else "KSBT04C"
    if any(name and name.startswith(opposite_prefix) for name in names):
        raise BedModelMismatchError(RECEIVER_MISMATCH)
    transport = codec.TRANSPORTS[profiles.PROFILES[variant].transport]
    service = client.services.get_service(transport.service_uuid)
    if service is None or (writer := service.get_characteristic(transport.write_uuid)) is None:
        raise BedModelMismatchError(RECEIVER_MISMATCH)
    try:
        response = writer_response(writer)
    except BedNotConnectedError as err:
        raise BedModelMismatchError(RECEIVER_MISMATCH) from err
    receiver = service.get_characteristic(transport.notify_uuid)
    return (
        writer,
        response,
        receiver if receiver is not None and "notify" in receiver.properties else None,
    )


class PurpleSmartBaseController(KeesonController):
    """Keep each command and its feedback on the selected receiver session."""

    def __init__(self, ctx: BuildContext, variant: str) -> None:
        """Validate the selected layout against its own live GATT service."""
        super().__init__(ctx.coordinator, variant=variant)
        self._massage_enabled = self.profile.motion_light or bool(ctx.data.get(CONF_HAS_MASSAGE))
        client = ctx.client
        self._link: BleakClient | None = client
        self._writer: BleakGATTCharacteristic | None = None
        self._receiver: BleakGATTCharacteristic | None = None
        self._subscribed = False
        self._firmware_current = False
        self._duration_reported_on = False
        self._comfort: codec.PurpleComfort | None = None
        self._status_requested_at: float | None = None
        self._status_seen_at: float | None = None
        self._light_baseline_requires_reconnect = False
        if client is not None:
            self._writer, self._write_with_response, self._receiver = receiver_roles(
                ctx.coordinator.hass,
                client,
                variant,
                ctx.coordinator.address,
                ctx.live_device_name,
                ctx.advertisement_name,
                ctx.advertisement_local_name,
            )

    def _link_is_current(self) -> bool:
        return self._link is not None and self._link.is_connected and self._link is self.client

    def _require_link(self) -> None:
        if not self._link_is_current():
            note_frame_skipped()
            raise BedNotConnectedError

    def sent_state(
        self,
        *updates: StateUpdate,
        is_current: Callable[[], bool] | None = None,
    ) -> AbstractContextManager[None]:
        def current() -> bool:
            return self._link_is_current() and (is_current is None or is_current())

        return super().sent_state(*updates, is_current=current)

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    async def _write_frame(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        self._require_link()
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            command,
            repeat_count,
            repeat_delay_ms,
            cancel_event=cancel_event,
            response=self._write_with_response,
            characteristic=self._writer,
            expected_client=self._link,
            before_write=self._require_link,
            on_submit=on_submit,
            on_write=on_write,
            settle_write=True,
            wall_clock_pacing=True,
            track_command_write=True,
        )

    @property
    def timed_move_owns_release(self) -> bool:
        return True

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return True

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if direction is None:
            await self.stop_all()
            return
        if (motor == "tilt" and not self.has_tilt_support) or (
            motor == "lumbar" and not self.has_lumbar_support
        ):
            raise self.not_supported(motor)
        self._require_link()
        frame = self._build_command(_MOTOR_BITS[motor][0 if direction else 1])
        count, delay = self._held_cadence()
        async with self.releasing(self._stop_link):
            await self.write_command(frame, repeat_count=count, repeat_delay_ms=delay)

    async def _stop_link(self) -> None:
        context = current_command_context()
        link = self.stop_session_token
        generation = self._coordinator.connection_generation

        def stopped() -> None:
            if context is not None and link is not None:
                context.cleanup_stop_sent = True
                context.cleanup_stop_session = (generation, link)

        await self._write_frame(_RELEASE, cancel_event=asyncio.Event(), on_write=stopped)

    async def stop_all(self) -> None:
        context = current_command_context()
        if context is not None and any(
            owner.cleanup_stop_matches(
                self._coordinator.connection_generation, self.stop_session_token
            )
            for owner in context.preempted_contexts
        ):
            return
        await settled(self._stop_link())

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        save = self.profile.memory_save
        return frozenset(save.words) if save is not None else frozenset()

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        save = self.profile.memory_save
        if save is None or (word := save.words.get(memory_num)) is None:
            raise self.not_supported(f"saving memory preset {memory_num}")
        await asyncio.sleep(save.repeat_ms / 1000)
        await self.write_command(self._build_command(word), save.repeats, save.repeat_ms)

    @property
    def requires_notification_channel(self) -> bool:
        return self._receiver is not None

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._receiver is None or self._link is None or self._subscribed:
            return
        self._require_link()
        try:
            await self._link.start_notify(self._receiver, self._on_notification)
        except BleakError:
            return  # A receiver without status can still accept primary control frames.
        self._subscribed = self._link_is_current()

    async def stop_notify(self) -> None:
        subscribed, self._subscribed = self._subscribed, False
        if (
            self._receiver is not None
            and self._link is not None
            and subscribed
            and self._link_is_current()
        ):
            with suppress(BleakError):
                await self._link.stop_notify(self._receiver)

    async def async_on_connect(self, session: ControllerSession) -> None:
        if self._massage_enabled and MASSAGE_ZONE not in self._coordinator.controller_state:
            self._choose_massage_zone("Both")
        await session.async_start_notify()
        await self.async_refresh_diagnostics()

    @property
    def diagnostic_poll_interval(self) -> float | None:
        return 1.0 if self._subscribed else None

    async def async_refresh_diagnostics(self) -> None:
        if not self._subscribed:
            return
        if not self._firmware_current:
            with suppress(BleakError, TimeoutError):
                await self.write_command(codec.PURPLE_VERSION_QUERY)
        self._expire_status()
        if not self._status_pending:
            with suppress(BleakError, TimeoutError):
                await self._query_status()

    async def _query_status(self, cancel_event: asyncio.Event | None = None) -> None:
        submitted = False

        def track_submission() -> None:
            nonlocal submitted
            submitted = True
            self._status_query_submitted()
            self._status_requested_at = asyncio.get_running_loop().time()

        selected = cancel_event if cancel_event is not None else self._coordinator.cancel_command
        if selected.is_set():
            return
        try:
            await self._write_frame(codec.STATUS_QUERY, cancel_event=selected, on_submit=track_submission)
        except Exception, asyncio.CancelledError:
            if submitted:
                self._abandon_status_query()
            raise

    def _abandon_status_query(self) -> None:
        # Reports have no request ID or proven delivery bound. Polling can
        # recover, but a late reply can still be mistaken for a newer baseline.
        self._light_baseline_requires_reconnect = True
        self._invalidate_status()

    def _expire_status(self, *, expire_feedback: bool = True) -> None:
        now = asyncio.get_running_loop().time()
        outstanding = self._status_requested_at if self._status_pending else None
        if outstanding is not None and now - outstanding >= PURPLE_STATUS_REPLY_TIMEOUT_S:
            self._abandon_status_query()
        elif (
            expire_feedback
            and self._status_seen_at is not None
            and now - self._status_seen_at >= PURPLE_STATUS_REPLY_TIMEOUT_S
        ):
            self._invalidate_status(keep_query=self._status_pending)

    def _on_notification(self, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        if not self._link_is_current():
            return
        frame = bytes(data)
        self.forward_raw_notification(self._notify_char_uuid, frame)
        if codec.parse_purple_version(frame) is not None:
            self._firmware_current = True
        self._expire_status(expire_feedback=False)
        if (duration_reported_on := self._parse_purple_status(frame)) is not None:
            self._duration_reported_on = duration_reported_on
        if (comfort := codec.parse_purple_comfort(frame)) is None:
            return
        self._status_seen_at = asyncio.get_running_loop().time()
        self._comfort = comfort
        if self.supports_lights:
            self.forward_controller_state_updates(UNDER_BED_LIGHTS_ON(comfort.light))
        if self._massage_enabled:
            remaining = comfort.remaining_seconds
            known_duration = self._coordinator.controller_state.get(MASSAGE_TIMER_MINUTES)
            self.forward_controller_state_updates(
                MASSAGE_SECONDS(remaining),
                massage_intensity("head")(comfort.head),
                massage_intensity("foot")(comfort.foot),
                *(
                    (MASSAGE_TIMER_MINUTES(0),)
                    if not remaining
                    else (MASSAGE_TIMER_MINUTES(None),)
                    if known_duration == 0
                    else ()
                ),
            )

    def on_disconnect(self) -> None:
        self._link = None
        self._subscribed = self._firmware_current = False
        self._invalidate_status()

    def _invalidate_status(self, *, keep_query: bool = False) -> None:
        self._status_seen_at = None
        self._duration_reported_on = False
        self._comfort = None
        self._motion_light_state_current = False
        self._motion_light_half_minutes = None
        if not keep_query:
            self._status_requested_at = None
            self._status_pending = False
        self._motion_light_reported.clear()
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None),
            AUTOMATIC_LIGHT(None),
            LIGHT_TIMER_OPTION(None),
            MASSAGE_SECONDS(None),
            MASSAGE_TIMER_MINUTES(None),
            massage_intensity("head")(None),
            massage_intensity("foot")(None),
        )

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_timer(self) -> bool:
        return True

    @property
    def _motion_light_timers(self) -> Mapping[str, int]:
        return _DURATION_OPTIONS

    def _motion_light_timer_offered(self, *, reported_on: bool = False) -> bool:
        return (
            not reported_on or self._duration_reported_on
        ) and super()._motion_light_timer_offered(reported_on=reported_on)

    async def _require_firmware(self) -> None:
        if not self._subscribed or not await self.await_report(
            lambda: self._firmware_current,
            self.async_refresh_diagnostics,
        ):
            raise BedCommandTimedOutError

    async def set_motion_light(self, enabled: bool) -> None:
        if not self.profile.motion_light:
            raise self.not_supported("the motion light")
        await self._require_firmware()
        self._duration_reported_on = False
        self._motion_light_half_minutes = None
        await super().set_motion_light(enabled)

    async def set_light_timer(self, timer_option: str) -> None:
        await self._require_firmware()
        self._require_light_baseline()
        await super().set_light_timer(timer_option)

    def _require_light_baseline(self) -> None:
        self._expire_status()
        if self._light_baseline_requires_reconnect:
            raise invalid("purple_smart_base_light_status_reconnect")

    async def _prepare_motion_light_duration(self) -> None:
        if not self._status_pending:
            await self._query_status()
        received = await self.await_report(lambda: self._motion_light_half_minutes is not None)
        self._require_light_baseline()
        if not received:
            raise BedCommandTimedOutError

    async def _toggle_light_to(self, on: bool) -> None:
        if not self.supports_lights:
            raise self.not_supported("the under-bed light")
        self._require_light_baseline()
        state = self._coordinator.controller_state
        await self.await_report(
            lambda: self._light_baseline_requires_reconnect or state.get(UNDER_BED_LIGHTS_ON) is not None,
            self.async_refresh_diagnostics,
        )
        if self._coordinator.cancel_command.is_set():
            return
        self._require_light_baseline()
        reported = state.get(UNDER_BED_LIGHTS_ON)
        if reported is None:
            raise invalid("light_state_unknown")
        if reported is not on:
            await self._apply_light_toggle(on)

    @property
    def supports_massage(self) -> bool:
        return self._massage_enabled

    @property
    def supports_massage_timer(self) -> bool:
        return self._massage_enabled

    @property
    def massage_timer_distinguishes_unknown(self) -> bool:
        return True

    @property
    def supports_massage_off_control(self) -> bool:
        return self._massage_enabled

    @property
    def massage_timer_options(self) -> list[int]:
        return list(codec.PURPLE_MASSAGE_DURATIONS) if self._massage_enabled else []

    async def _require_massage(self) -> None:
        self._expire_status()
        if not self._massage_enabled:
            raise self.not_supported("massage")
        if not self.profile.motion_light and not await self.await_report(
            lambda: (
                self._comfort is not None
                and self._comfort.head is not None
                and self._comfort.foot is not None
            ),
            self.async_refresh_diagnostics,
        ):
            raise self.not_supported("massage without a receiver status report")

    async def massage_off(self) -> None:
        await self._require_massage()
        with self.sent_state(MASSAGE_TIMER_MINUTES(0)):
            await self.write_command(codec.PURPLE_MASSAGE_STOP)

    async def _step(self, word: int) -> None:
        # Generic Keeson intensity and timer keys are not this app's controls.
        raise self.not_supported("this massage control")

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes == 0:
            await self.massage_off()
            return
        if minutes not in self.massage_timer_options:
            raise self.not_supported("this massage duration")
        await self._require_massage()
        zone = self._coordinator.controller_state.get(MASSAGE_ZONE) or "Both"
        cancel = self._coordinator.cancel_command
        sequence = codec.purple_massage_sequence(zone, minutes)
        loop = asyncio.get_running_loop()
        started = loop.time()
        for index, (wait_ms, frame) in enumerate(sequence):
            if (delay := started + wait_ms / 1000 - loop.time()) > 0:
                await asyncio.sleep(delay)
            if cancel.is_set():
                return
            started = loop.time()
            updates = (MASSAGE_TIMER_MINUTES(minutes),) if index == len(sequence) - 1 else ()
            with self.sent_state(*updates):
                await self.write_command(frame, cancel_event=cancel)

    async def cycle_massage(self, zone: str) -> None:
        await self._require_massage()
        # These keys are on the countdown page. Starting from idle uses the timer.
        if not await self.await_report(
            lambda: self._comfort is not None and self._comfort.remaining_seconds > 0,
            self.async_refresh_diagnostics,
        ):
            raise self.not_supported("changing the intensity while massage is off")
        await self.write_command(codec.p2(codec.PURPLE_MASSAGE_ZONES[zone], "p2_padded"))

    def _choose_massage_zone(self, zone: str) -> None:
        if zone not in codec.PURPLE_MASSAGE_ZONES:
            raise invalid("option_unavailable")
        self.forward_controller_state_updates(MASSAGE_ZONE(zone))

    async def _select_massage_zone(self, zone: str) -> None:
        self._choose_massage_zone(zone)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self._massage_enabled:
            return ()
        return (
            ControllerSelectSpec(
                "purple_massage_zone",
                "purple_massage_zone",
                MASSAGE_ZONE,
                tuple(codec.PURPLE_MASSAGE_ZONES),
                lambda c, zone: require_controller(
                    c, PurpleSmartBaseController
                )._select_massage_zone(zone),
                local_select_fn=self._choose_massage_zone,
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        saves = tuple(
            save_button(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda c, n=slot: c.program_memory_confirmed(n),
                enforce_confirmation=True,
                combine_sides=False,
            )
            for slot in sorted(self.memory_slots_programmed_by_presets)
        )
        if not self._massage_enabled:
            return saves
        return (
            *saves,
            ControllerButtonSpec(
                "purple_cycle_head_massage",
                "Cycle head massage",
                lambda c: require_controller(c, PurpleSmartBaseController).cycle_massage("Head"),
                translation_key="purple_cycle_head_massage",
                card=CARD_MASSAGE,
            ),
            ControllerButtonSpec(
                "purple_cycle_legs_massage",
                "Cycle legs massage",
                lambda c: require_controller(c, PurpleSmartBaseController).cycle_massage("Legs"),
                translation_key="purple_cycle_legs_massage",
                card=CARD_MASSAGE,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._massage_enabled:
            return ()
        return (
            ControllerStateSensorSpec(
                "purple_massage_seconds",
                "purple_massage_seconds",
                MASSAGE_SECONDS,
                "mdi:timer-outline",
                native_unit_of_measurement=UnitOfTime.SECONDS,
                device_class=SensorDeviceClass.DURATION,
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
            ControllerStateSensorSpec(
                "purple_head_massage_strength",
                "purple_head_massage_strength",
                massage_intensity("head"),
                "mdi:vibrate",
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
            ControllerStateSensorSpec(
                "purple_legs_massage_strength",
                "purple_legs_massage_strength",
                massage_intensity("foot"),
                "mdi:vibrate",
                entity_registry_enabled_default=True,
                entity_category=None,
            ),
        )
