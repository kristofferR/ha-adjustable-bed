"""Malouf bed controller implementations.

Reverse-engineered from Malouf Base app v2.4.3; verified against a fresh
decompile of Lucid Base v1.3.3 (com.lucid.bedbase, shared
com.malouf.adjustablebasebluetooth library) on 2026-07-10.

Malouf beds use two distinct protocols:
- NEW_OKIN: 8-byte ``05 02`` frames via Nordic UART, advertises unique service UUID.
  It is the ``NEW_OKIN`` profile over the Malouf codec (``codec/malouf.py``).
- LEGACY_OKIN: 9-byte commands with checksum via FFE5 service

Both protocols share the same command values but differ in encoding.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, ClassVar

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from ...codec import malouf as malouf_codec
from ...command_scheduler import Delivery, delivered
from ...const import (
    BED_TYPE_MALOUF_LEGACY_OKIN,
    BED_TYPE_MALOUF_NEW_OKIN,
    CONF_MALOUF_LAYOUT,
    CONF_MALOUF_MEMORY_SLOTS,
    MALOUF_LAYOUT_AUTO,
    MALOUF_LAYOUT_FOUR_MOTOR,
    MALOUF_LAYOUT_HEAD_TILT,
    MALOUF_LAYOUT_HILO,
    MALOUF_LAYOUT_LUMBAR,
    MALOUF_LAYOUT_TWO_MOTOR,
    MALOUF_LEGACY_OKIN_WRITE_CHAR_UUID,
    MALOUF_MEMORY_SLOTS_AUTO,
)
from ...controller_state import StateUpdate
from ...errors import invalid
from ...profiles import keeson as keeson_profiles
from ...profiles.malouf import NEW_OKIN, MaloufRouteProfile
from ...state_keys import UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_TOGGLED
from ..base import BedController, ProfileExecution
from ..entity_specs import (
    ControllerStateSensorSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from ..lifecycle import CapabilitySnapshotPolicy
from . import state as malouf_state
from .first_report import FirstReport
from .state import MASSAGE_REMAINING_MINUTES

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)


class MaloufCommands:
    """Malouf command constants (32-bit values).

    These values are shared by both NEW_OKIN and LEGACY_OKIN protocols.
    The encoding differs but the command semantics are identical.
    """

    # Motors
    HEAD_UP = 0x1
    HEAD_DOWN = 0x2
    FOOT_UP = 0x4
    FOOT_DOWN = 0x8
    HEAD_TILT_UP = 0x10
    HEAD_TILT_DOWN = 0x20
    LUMBAR_UP = 0x40
    LUMBAR_DOWN = 0x80
    DUAL_UP = 0x5  # HEAD_UP | FOOT_UP
    DUAL_DOWN = 0xA  # HEAD_DOWN | FOOT_DOWN
    STOP = 0x0

    # Presets
    ALL_FLAT = 0x8000000
    ZERO_G = 0x1000
    LOUNGE = 0x2000
    ANTI_SNORE = 0x8000
    TV_READ = 0x4000
    MEMORY_1 = 0x10000
    MEMORY_2 = 0x40000

    # Memory programming (hold-to-save). The app emulates holding the
    # remote's memory button: it streams the save command at the protocol's
    # repeat interval for the full repeat window. Slot 1 reuses the recall
    # value (the sustained stream is what signals "save"); beds named
    # "Smartbed238" use a dedicated value with the save bit set.
    SAVE_MEMORY_1 = 0x10000
    SAVE_MEMORY_1_SMARTBED238 = 0x80010000
    SAVE_MEMORY_2 = 0x80040000

    # Lights & Massage
    LIGHT_SWITCH = 0x20000
    MASSAGE_HEAD = 0x800
    MASSAGE_FOOT = 0x400
    MASSAGE_HEAD_MINUS = 0x800000
    MASSAGE_FOOT_MINUS = 0x1000000
    MASSAGE_TIMER = 0x200
    MASSAGE_OFF = 0x2000000

    # Hi-Lo beds with two independent lift columns expose column motors as
    # "tilt" (head end) and "lumbar" (foot end). Raise/lower whole-bed
    # movement is both columns moving together.
    BED_HEIGHT_UP = HEAD_TILT_UP | LUMBAR_UP
    BED_HEIGHT_DOWN = HEAD_TILT_DOWN | LUMBAR_DOWN


def _malouf_motor_control_specs(layout: str) -> tuple[MotorControlSpec, ...]:
    """Return entities for the configured physical actuator layout."""
    specs = [
        MotorControlSpec(
            key="back",
            translation_key="back",
            open_fn=lambda ctrl: ctrl.move_back_up(),
            close_fn=lambda ctrl: ctrl.move_back_down(),
            stop_fn=lambda ctrl: ctrl.move_back_stop(),
        ),
        MotorControlSpec(
            key="legs",
            translation_key="legs",
            open_fn=lambda ctrl: ctrl.move_legs_up(),
            close_fn=lambda ctrl: ctrl.move_legs_down(),
            stop_fn=lambda ctrl: ctrl.move_legs_stop(),
            max_angle=45,
        ),
    ]
    if layout in {MALOUF_LAYOUT_HEAD_TILT, MALOUF_LAYOUT_FOUR_MOTOR}:
        specs.append(
            MotorControlSpec(
                key="tilt",
                translation_key="tilt",
                open_fn=lambda ctrl: ctrl.move_tilt_up(),
                close_fn=lambda ctrl: ctrl.move_tilt_down(),
                stop_fn=lambda ctrl: ctrl.move_tilt_stop(),
                max_angle=45,
            )
        )
    if layout in {MALOUF_LAYOUT_LUMBAR, MALOUF_LAYOUT_FOUR_MOTOR}:
        specs.append(
            MotorControlSpec(
                key="lumbar",
                translation_key="lumbar",
                open_fn=lambda ctrl: ctrl.move_lumbar_up(),
                close_fn=lambda ctrl: ctrl.move_lumbar_down(),
                stop_fn=lambda ctrl: ctrl.move_lumbar_stop(),
                max_angle=30,
            )
        )
    if layout == MALOUF_LAYOUT_HILO:
        specs.extend(
            (
                MotorControlSpec(
                    key="tilt",
                    translation_key="head_end_tilt",
                    open_fn=lambda ctrl: ctrl.move_tilt_up(),
                    close_fn=lambda ctrl: ctrl.move_tilt_down(),
                    stop_fn=lambda ctrl: ctrl.move_tilt_stop(),
                    max_angle=45,
                ),
                MotorControlSpec(
                    key="lumbar",
                    translation_key="foot_end_tilt",
                    open_fn=lambda ctrl: ctrl.move_lumbar_up(),
                    close_fn=lambda ctrl: ctrl.move_lumbar_down(),
                    stop_fn=lambda ctrl: ctrl.move_lumbar_stop(),
                    max_angle=30,
                ),
                MotorControlSpec(
                    key="bed_height",
                    translation_key="bed_height",
                    open_fn=lambda ctrl: ctrl.move_bed_height_up(),
                    close_fn=lambda ctrl: ctrl.move_bed_height_down(),
                    stop_fn=lambda ctrl: ctrl.move_bed_height_stop(),
                ),
            )
        )
    return tuple(specs)


def _resolve_malouf_layout(coordinator: AdjustableBedCoordinator) -> str:
    """Resolve an actuator layout without using a retail model as a protocol."""
    configured: str = coordinator.entry.data.get(CONF_MALOUF_LAYOUT, MALOUF_LAYOUT_AUTO)
    if configured != MALOUF_LAYOUT_AUTO:
        return configured
    if coordinator.motor_count <= 2:
        return MALOUF_LAYOUT_TWO_MOTOR
    if coordinator.motor_count == 3:
        return MALOUF_LAYOUT_HEAD_TILT
    return MALOUF_LAYOUT_FOUR_MOTOR


def _resolve_malouf_memory_slots(coordinator: AdjustableBedCoordinator, layout: str) -> int:
    """Resolve memory capacity independently from command protocol."""
    configured = int(coordinator.entry.data.get(CONF_MALOUF_MEMORY_SLOTS, MALOUF_MEMORY_SLOTS_AUTO))
    if configured != MALOUF_MEMORY_SLOTS_AUTO:
        return configured
    return 1 if layout == MALOUF_LAYOUT_TWO_MOTOR else 2


def _save_memory_command(memory_num: int, device_name: str | None) -> int | None:
    """Return the hold-to-save command value for a memory slot.

    Matches the app's setMemory1/setMemory2 handling: slot 1 uses the recall
    value (or the save-bit variant on beds named "Smartbed238"), slot 2 always
    carries the save bit.
    """
    smartbed238 = bool(device_name) and "smartbed238" in device_name.lower()
    if memory_num == 1:
        return (
            MaloufCommands.SAVE_MEMORY_1_SMARTBED238
            if smartbed238
            else MaloufCommands.SAVE_MEMORY_1
        )
    if memory_num == 2:
        return MaloufCommands.SAVE_MEMORY_2
    return None


def _has_notify_characteristic(client: BleakClient, char_uuid: str) -> bool | None:
    """Return whether ``client.services`` exposes ``char_uuid`` for notify, or None if unknown."""
    services = getattr(client, "services", None)
    if not services:
        return None
    target = char_uuid.lower()
    saw_inspectable = False
    for service in services:
        getter = getattr(service, "get_characteristic", None)
        if callable(getter):
            saw_inspectable = True
            char = getter(target)
        elif (chars := getattr(service, "characteristics", None)) is not None:
            saw_inspectable = True
            char = next(
                (c for c in chars if str(getattr(c, "uuid", "")).lower() == target),
                None,
            )
        else:
            continue
        if char is not None:
            props = getattr(char, "properties", None)
            return not props or "notify" in props or "indicate" in props
    return False if saw_inspectable else None


class _MaloufOkinFeedbackController(BedController):
    """Shared OKIN notification subscription and light/massage state feedback."""

    _transport_key: ClassVar[malouf_codec.TransportKey]
    _default_light_state_feedback: ClassVar[bool]

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        capability_snapshot: Mapping[str, object] | None = None,
        feedback_channel_available: bool | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._notify_uuid: str | None = None
        self._massage_remaining: int | None = None
        self._massage_off_settle_until = 0.0
        self._light_status: int | None = None
        self._light_state_generation = 0
        self._light_toggle_settle_until = 0.0
        self._light_toggled_to: bool | None = None
        self._light_disputed = False
        self._light_reported_at: float | None = None
        self._legacy_assembler = malouf_codec.LegacyOkinNotificationAssembler()
        self._first_report = FirstReport(coordinator)
        stored = capability_snapshot.get("feedback_channel") if capability_snapshot else None
        self._stored_feedback_channel: bool | None = stored if isinstance(stored, bool) else None
        if feedback_channel_available is not None:
            self._feedback_channel_available: bool | None = feedback_channel_available
        else:
            self._feedback_channel_available = self._stored_feedback_channel

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "massage_remaining_minutes": self._massage_remaining,
            "underbed_light_status": self._light_status,
        }

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return CapabilitySnapshotPolicy(deferred_reload=True)

    def capability_snapshot(self) -> dict[str, bool] | None:
        if self._feedback_channel_available is None:
            return None
        if (
            self._feedback_channel_available == self._default_light_state_feedback
            and self._stored_feedback_channel is None
        ):
            return None
        return {"feedback_channel": self._feedback_channel_available}

    @property
    def supports_lights(self) -> bool:
        """Return True - these beds support lighting."""
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        """Return False - only toggle control available."""
        return False

    @property
    def supports_light_state_feedback(self) -> bool:
        """Return True only when the OKIN feedback channel is available."""
        if self._feedback_channel_available is not None:
            return self._feedback_channel_available
        return self._default_light_state_feedback

    @property
    def exposes_light_toggle_with_feedback(self) -> bool:
        """Keep the native toggle button alongside the feedback light entity."""
        return True

    @property
    def light_state_retention_seconds(self) -> float | None:
        """Keep the last reported light state for a while after the link closes."""
        if self.supports_light_state_feedback:
            return malouf_state.LIGHT_STATE_RETENTION_SECONDS
        return None

    @property
    def light_state_reported_at(self) -> float | None:
        return self._light_reported_at

    @property
    def light_state_uses_retained_fast_toggle(self) -> bool:
        """Toggle immediately from retained state on passive links without status query."""
        return self.supports_light_state_feedback and self._light_status_query() is None

    @property
    def newly_enabled_entities(self) -> frozenset[tuple[str, str]]:
        if self.supports_light_state_feedback:
            return frozenset({("light", "under_bed_lights")})
        return frozenset()

    @property
    def requires_notification_channel(self) -> bool:
        """Keep light and massage telemetry active with angle sensing disabled."""
        return True

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if self._coordinator.has_massage and self.supports_light_state_feedback:
            retention = self.light_state_retention_seconds
            return (
                massage_timer_sensor_spec(
                    "malouf_massage_remaining",
                    "malouf_massage_remaining",
                    MASSAGE_REMAINING_MINUTES,
                    retention_seconds=retention,
                    countdown_bucket_minutes=(
                        malouf_state.MASSAGE_COUNTDOWN_BUCKET_MINUTES
                        if retention is not None
                        else None
                    ),
                ),
            )
        return ()

    def _light_status_query(self) -> Callable[[], Awaitable[object]] | None:
        """Return the status query action when this route can ask the bed."""
        return None

    @staticmethod
    def _loop_time() -> float:
        try:
            return asyncio.get_running_loop().time()
        except RuntimeError:
            return 0.0

    async def _write_massage_action(
        self, write_action: Callable[[], Awaitable[None]], *, turns_off: bool = False
    ) -> None:
        """Deliver one massage command and learn the timer it leaves running."""
        client = self.client
        conn_generation = getattr(self._coordinator, "connection_generation", None)

        def is_current() -> bool:
            return (
                self.client is client
                and (client is None or client.is_connected)
                and getattr(self._coordinator, "connection_generation", None) == conn_generation
            )

        updates: tuple[StateUpdate, ...] = ()
        if turns_off and self.supports_light_state_feedback:
            updates = (MASSAGE_REMAINING_MINUTES(0),)

        def remember(delivery: Delivery) -> None:
            if not self.supports_light_state_feedback or not is_current():
                return
            self._hold_link_for_report(delivery)
            if not turns_off:
                return
            if delivery is Delivery.SENT:
                self._massage_remaining = 0
                if self._transport_key == "okin_legacy":
                    self._massage_off_settle_until = (
                        self._loop_time() + malouf_state.LIGHT_TOGGLE_SETTLE_SECONDS
                    )
            elif delivery is Delivery.PARTIAL:
                self._massage_remaining = None
                self._massage_off_settle_until = 0.0

        with self.sent_state(*updates, is_current=is_current), delivered(remember):
            await write_action()

    def _hold_link_for_report(self, delivery: Delivery) -> None:
        """Keep a passive link until the bed reports what the action changed."""
        if delivery is not Delivery.NONE and self.light_state_uses_retained_fast_toggle:
            self._first_report.hold_link()

    async def _light_known(self) -> bool:
        """Wait briefly for light state (asking when supported); False on STOP."""
        query = self._light_status_query()
        timeout = None if query is not None else malouf_state.LEGACY_LIGHT_REPORT_WAIT_SECONDS
        if self._light_disputed:
            # What the bed reports from here on cannot predate the toggle.
            await asyncio.sleep(max(0.0, self._light_toggle_settle_until - self._loop_time()))
            if query is None:
                # Its last report stands: it cannot be asked for another.
                self._light_disputed = False
        if (
            not await self.await_report(
                lambda: self._light_status is not None and not self._light_disputed,
                query,
                timeout=timeout,
            )
            and self._coordinator.cancel_command.is_set()
        ):
            return False
        if self._light_status is None or self._light_disputed:
            raise invalid("light_state_unknown")
        return True

    async def _write_light_toggle_with_state(
        self,
        write_toggle: Callable[[], Awaitable[None]],
        *,
        expected_target: bool | None = None,
    ) -> None:
        """Deliver one light toggle and synchronize cached state on delivery."""
        previous = None if self._light_disputed else self._light_status
        target = (not previous) if previous is not None else expected_target
        generation = self._light_state_generation
        client = self.client
        conn_generation = getattr(self._coordinator, "connection_generation", None)

        def same_link() -> bool:
            return (
                self.client is client
                and (client is None or client.is_connected)
                and getattr(self._coordinator, "connection_generation", None) == conn_generation
            )

        def is_current() -> bool:
            return self._light_state_generation == generation and same_link()

        def settle(result: bool | None) -> None:
            """Expect reports from before the toggle; None if they cannot be told apart."""
            self._light_toggled_to = result
            self._light_toggle_settle_until = (
                self._loop_time() + malouf_state.LIGHT_TOGGLE_SETTLE_SECONDS
            )

        updates: tuple[StateUpdate, ...]
        if target is not None:
            updates = (UNDER_BED_LIGHTS_ON(target),)
        elif self.light_state_retention_seconds is not None:
            prev_seq = self._coordinator.controller_state.get(UNDER_BED_LIGHTS_TOGGLED)
            next_seq = prev_seq + 1 if type(prev_seq) is int else 1
            updates = (UNDER_BED_LIGHTS_TOGGLED(next_seq),)
        else:
            updates = ()

        def remember(delivery: Delivery) -> None:
            if not same_link():
                return
            if delivery is Delivery.NONE:
                self._light_toggled_to, self._light_toggle_settle_until = before
                return
            self._hold_link_for_report(delivery)
            # A report against the target during the write leaves the result open.
            current = is_current()
            agreed = current or bool(self._light_status) is target
            result = target if agreed and delivery is Delivery.SENT else None
            settle(result)
            self._light_disputed = result is None
            if current and target is not None:
                # A partly sent toggle publishes the light as unknown.
                self._light_status = None if result is None else int(result)

        before = self._light_toggled_to, self._light_toggle_settle_until
        settle(target)
        with self.sent_state(*updates, is_current=is_current), delivered(remember):
            await write_toggle()

    async def lights_on(self) -> None:
        """Turn on under-bed light using reported bed state when feedback is available."""
        if not self.supports_light_state_feedback:
            await self.lights_toggle()
            return
        if await self._light_known() and not self._light_status:
            await self.lights_toggle()

    async def lights_off(self) -> None:
        """Turn off under-bed light using reported bed state when feedback is available."""
        if not self.supports_light_state_feedback:
            await self.lights_toggle()
            return
        if await self._light_known() and self._light_status:
            await self.lights_toggle()

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Subscribe to notifications and persist discovered feedback capability."""
        await session.async_start_notify()
        session.persist_capability_snapshot()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        uuid = malouf_codec.TRANSPORTS[self._transport_key].notify_characteristic
        if uuid is None:
            return
        client = self.client
        if client is None:
            raise ConnectionError("Not connected to bed")
        present = _has_notify_characteristic(client, uuid)
        if present is False:
            self._feedback_channel_available = False
            _LOGGER.debug(
                "Malouf %s notification characteristic %s not present in GATT services",
                self._transport_key,
                uuid,
            )
            return
        self._legacy_assembler.reset()
        try:
            async with self.ble_lock:
                await client.start_notify(uuid, self._notification_handler)
        except BleakError as err:
            if present is True:
                raise
            self._feedback_channel_available = False
            _LOGGER.debug(
                "Malouf %s notification characteristic %s unavailable: %s",
                self._transport_key,
                uuid,
                err,
            )
            return
        self._notify_uuid = uuid
        self._feedback_channel_available = True

    async def stop_notify(self) -> None:
        uuid, self._notify_uuid = self._notify_uuid, None
        client = self.client
        if uuid is not None and client is not None and client.is_connected:
            try:
                async with self.ble_lock:
                    await client.stop_notify(uuid)
            except BleakError as err:
                _LOGGER.debug("Failed stopping notifications on %s: %s", uuid, err)
        self._notify_callback = None

    def _notification_handler(self, sender: BleakGATTCharacteristic, data: bytearray) -> None:
        raw = bytes(data)
        self.forward_raw_notification(sender.uuid, raw)
        payload: bytes | None = raw
        if self._transport_key == "okin_legacy":
            payload = self._legacy_assembler.feed(raw)
            if payload is None:
                return
        state = malouf_codec.parse_notification(self._transport_key, payload)
        if state is None:
            return
        self._first_report.arrived()
        updates: list[StateUpdate] = []
        if (
            state.massage_remaining_minutes > 0
            and self._massage_remaining == 0
            and self._loop_time() < self._massage_off_settle_until
        ):
            pass
        else:
            if state.massage_remaining_minutes == 0:
                self._massage_off_settle_until = 0.0
            if state.massage_remaining_minutes != self._massage_remaining:
                self._massage_remaining = state.massage_remaining_minutes
                updates.append(MASSAGE_REMAINING_MINUTES(self._massage_remaining))
        if state.light_status is not None:
            old_light = self._light_status
            passive = self._light_status_query() is None
            disputed = (
                self._loop_time() < self._light_toggle_settle_until
                and bool(state.light_status) != self._light_toggled_to
            )
            if not (disputed and passive and self._light_toggled_to is not None):
                if passive and not disputed:
                    self._light_toggle_settle_until = 0.0
                self._light_disputed = disputed
                if not disputed:
                    self._light_reported_at = self._loop_time()
                self._light_status = state.light_status
                if old_light is None or bool(self._light_status) != bool(old_light):
                    self._light_state_generation += 1
                    updates.append(UNDER_BED_LIGHTS_ON(bool(self._light_status)))
        if updates:
            self.forward_controller_state_updates(*updates)

    def on_disconnect(self) -> None:
        """Forget light and massage timer reports of the dropped link."""
        self._legacy_assembler.reset()
        self._first_report.link_lost()
        self._light_toggle_settle_until = 0.0
        self._massage_off_settle_until = 0.0
        self._light_state_generation += 1
        updates: list[StateUpdate] = []
        if self._light_status is not None:
            self._light_status = None
            updates.append(UNDER_BED_LIGHTS_ON(None))
        if self._massage_remaining is not None:
            self._massage_remaining = None
            updates.append(MASSAGE_REMAINING_MINUTES(None))
        if updates:
            self.forward_controller_state_updates(*updates)
        self._light_reported_at = None  # The light reads it in the update above.


class MaloufNewOkinController(ProfileExecution[MaloufRouteProfile], _MaloufOkinFeedbackController):
    """Malouf NEW_OKIN route: ``05 02`` key-word frames over Nordic UART.

    The bed advertises service 01000001-0000-1000-8000-00805f9b34fb. Frames come
    from ``codec/malouf.py``; words, recall and save timing from the ``NEW_OKIN``
    profile in ``profiles/malouf.py``. See ``docs/beds/malouf.md``.
    """

    _transport_key = "okin_new"
    _default_light_state_feedback = True

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        capability_snapshot: Mapping[str, object] | None = None,
        feedback_channel_available: bool | None = None,
    ) -> None:
        """Initialize the Malouf NEW_OKIN controller."""
        super().__init__(
            coordinator,
            capability_snapshot=capability_snapshot,
            feedback_channel_available=feedback_channel_available,
        )
        self.profile = NEW_OKIN
        self._connect_query_at = float("-inf")

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return malouf_codec.TRANSPORTS[self.profile.transport].command_characteristic

    def _frame(self, action: str) -> bytes:
        return malouf_codec.command(self.profile.transport, self.profile.words[action])

    # Capability properties
    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def has_lumbar_support(self) -> bool:
        return self._layout in {MALOUF_LAYOUT_LUMBAR, MALOUF_LAYOUT_FOUR_MOTOR, MALOUF_LAYOUT_HILO}

    @property
    def has_tilt_support(self) -> bool:
        return self._layout in {
            MALOUF_LAYOUT_HEAD_TILT,
            MALOUF_LAYOUT_FOUR_MOTOR,
            MALOUF_LAYOUT_HILO,
        }

    @property
    def has_bed_height_support(self) -> bool:
        return self._layout == MALOUF_LAYOUT_HILO

    @property
    def supports_memory_presets(self) -> bool:
        """Return whether at least one memory position is configured."""
        return self.memory_slot_count > 0

    @property
    def memory_slot_count(self) -> int:
        """Return the configured physical remote's memory capacity."""
        return _resolve_malouf_memory_slots(self._coordinator, self._layout)

    @property
    def supports_memory_programming(self) -> bool:
        """Return True; the official app programs memory by a timed long press."""
        return self.memory_slot_count > 0

    @property
    def _layout(self) -> str:
        """Return the resolved physical actuator layout."""
        return _resolve_malouf_layout(self._coordinator)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Return controls for the selected physical actuator layout."""
        return _malouf_motor_control_specs(self._layout)

    async def _send_stop(self) -> None:
        await self.write_command(self._frame("stop"), cancel_event=asyncio.Event())

    async def _move_with_stop(self, command: bytes) -> None:
        """Repeat a movement frame at the pulse settings, then always send STOP."""
        async with self.releasing(lambda: self._send_stop()):
            pulse_count, pulse_delay = self.motor_pulse_settings()
            # A leased hold (#483) refreshes until its lease ends.
            pulse_count = self.leased_hold_refreshes(pulse_delay) or pulse_count
            await self.write_command(command, repeat_count=pulse_count, repeat_delay_ms=pulse_delay)

    async def _move(self, action: str) -> None:
        await self._move_with_stop(self._frame(action))

    # Motor control methods
    async def move_head_up(self) -> None:
        await self._move("head_up")

    async def move_head_down(self) -> None:
        await self._move("head_down")

    async def move_head_stop(self) -> None:
        await self._send_stop()

    async def move_back_up(self) -> None:
        await self.move_head_up()

    async def move_back_down(self) -> None:
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        await self.move_feet_stop()

    async def move_feet_up(self) -> None:
        await self._move("foot_up")

    async def move_feet_down(self) -> None:
        await self._move("foot_down")

    async def move_feet_stop(self) -> None:
        await self._send_stop()

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar_down")

    async def move_lumbar_stop(self) -> None:
        await self._send_stop()

    async def move_tilt_up(self) -> None:
        await self._move("tilt_up")

    async def move_tilt_down(self) -> None:
        await self._move("tilt_down")

    async def move_tilt_stop(self) -> None:
        await self._send_stop()

    async def move_bed_height_up(self) -> None:
        """Raise entire bed by lifting both head and foot columns."""
        await self._move("bed_height_up")

    async def move_bed_height_down(self) -> None:
        """Lower entire bed by dropping both head and foot columns."""
        await self._move("bed_height_down")

    async def move_bed_height_stop(self) -> None:
        await self._send_stop()

    async def stop_all(self) -> None:
        await self._send_stop()

    # Preset methods
    async def _send_preset(self, action: str) -> None:
        """Send a preset frame as the profile's recall, then STOP."""
        recall = self.profile.recall
        async with self.releasing(self._send_stop):
            await self.write_command(self._frame(action), repeat_count=recall.repeats)

    async def preset_flat(self) -> None:
        await self._send_preset("flat")

    async def preset_zero_g(self) -> None:
        await self._send_preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._send_preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._send_preset("tv")

    async def preset_lounge(self) -> None:
        await self._send_preset("lounge")

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset."""
        if memory_num < 1 or memory_num > self.memory_slot_count:
            raise self.not_supported(f"memory preset {memory_num}")
        if (action := f"memory_{memory_num}") not in self.profile.words:
            raise self.not_supported(f"memory preset {memory_num}")
        await self._send_preset(action)

    async def program_memory(self, memory_num: int) -> None:
        """Program memory with the official app's hold-to-save stream."""
        if memory_num < 1 or memory_num > self.memory_slot_count:
            raise self.not_supported(f"saving memory preset {memory_num}")
        if memory_num not in self.profile.save_words.slots:
            raise self.not_supported(f"saving memory preset {memory_num}")
        word = self.profile.save_words.word(memory_num, self._coordinator.ble_device_name)
        save = self.profile.save
        # The APK schedules the first write after one interval. Its final
        # "stopCommand" string is not recognized by the dispatcher, so no STOP
        # packet is actually emitted.
        await asyncio.sleep(save.interval_ms / 1000)
        await self.write_command(
            malouf_codec.command(self.profile.transport, word),
            repeat_count=save.repeats,
            repeat_delay_ms=save.interval_ms,
        )

    def _light_status_query(self) -> Callable[[], Awaitable[object]] | None:
        if not self.profile.status_query:
            return None

        async def ask() -> None:
            await self.write_command(malouf_codec.STATUS_QUERY)

        return ask

    @property
    def diagnostic_poll_interval(self) -> float | None:
        """Follow the remote and the app while a link is already open."""
        if self.profile.status_query and self.supports_light_state_feedback:
            return malouf_state.STATUS_QUERY_INTERVAL_SECONDS
        return None

    async def async_refresh_diagnostics(self) -> None:
        """Interrogate light and massage timer state with ``00 B0``."""
        if self._loop_time() - self._connect_query_at < 1:
            return  # Polling starts right after the connect query.
        if self.profile.status_query and self.supports_light_state_feedback:
            await self.write_command(malouf_codec.STATUS_QUERY, cancel_event=asyncio.Event())

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Subscribe to notifications, persist feedback capability, and query initial state."""
        await super().async_on_connect(session)
        if self._notify_uuid is not None:
            await self.async_refresh_diagnostics()
            self._connect_query_at = self._loop_time()

    async def _write_status_action(self, action: str) -> None:
        await self.write_command(self._frame(action))
        if self.profile.status_query and self.supports_light_state_feedback:
            await self.write_command(malouf_codec.STATUS_QUERY)

    # Light control
    async def lights_toggle(self) -> None:
        await self._write_light_toggle_with_state(lambda: self.write_command(self._frame("light")))
        if self.profile.status_query and self.supports_light_state_feedback:
            await self.write_command(malouf_codec.STATUS_QUERY)

    # Massage control
    async def massage_head_toggle(self) -> None:
        await self._write_status_action("massage_head")

    async def massage_foot_toggle(self) -> None:
        await self._write_status_action("massage_foot")

    async def massage_head_up(self) -> None:
        await self._write_status_action("massage_head")

    async def massage_head_down(self) -> None:
        await self._write_status_action("massage_head_minus")

    async def massage_foot_up(self) -> None:
        await self._write_status_action("massage_foot")

    async def massage_foot_down(self) -> None:
        await self._write_status_action("massage_foot_minus")

    async def massage_off(self) -> None:
        await self._write_massage_action(
            lambda: self.write_command(self._frame("massage_off")), turns_off=True
        )
        if self.profile.status_query and self.supports_light_state_feedback:
            await self.write_command(malouf_codec.STATUS_QUERY)

    async def massage_toggle(self) -> None:
        """Step the massage timer."""
        await self._write_status_action("massage_timer_step")


class MaloufLegacyOkinController(
    ProfileExecution[keeson_profiles.KeesonProfile], _MaloufOkinFeedbackController
):
    """Controller for Malouf beds using LEGACY_OKIN protocol.

    Protocol characteristics:
    - Service: 0000ffe5-0000-1000-8000-00805f9b34fb
    - Write characteristic: 0000ffe9-0000-1000-8000-00805f9b34fb
    - Notify service/characteristic: 0000ffe0 / 0000ffe4
    - Command format: the nine-byte Keeson E6 frame, side byte 0x00
      (``profiles/keeson.py`` MALOUF_LEGACY_OKIN)
    """

    _transport_key = "okin_legacy"
    _default_light_state_feedback = False

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        capability_snapshot: Mapping[str, object] | None = None,
        feedback_channel_available: bool | None = None,
    ) -> None:
        """Initialize the Malouf LEGACY_OKIN controller."""
        super().__init__(
            coordinator,
            capability_snapshot=capability_snapshot,
            feedback_channel_available=feedback_channel_available,
        )
        self.profile = keeson_profiles.MALOUF_LEGACY_OKIN
        _LOGGER.debug("MaloufLegacyOkinController initialized")

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return MALOUF_LEGACY_OKIN_WRITE_CHAR_UUID

    # Capability properties
    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def has_lumbar_support(self) -> bool:
        return self._layout in {MALOUF_LAYOUT_LUMBAR, MALOUF_LAYOUT_FOUR_MOTOR, MALOUF_LAYOUT_HILO}

    @property
    def has_tilt_support(self) -> bool:
        return self._layout in {
            MALOUF_LAYOUT_HEAD_TILT,
            MALOUF_LAYOUT_FOUR_MOTOR,
            MALOUF_LAYOUT_HILO,
        }

    @property
    def has_bed_height_support(self) -> bool:
        return self._layout == MALOUF_LAYOUT_HILO

    @property
    def supports_memory_presets(self) -> bool:
        """Return whether at least one memory position is configured."""
        return self.memory_slot_count > 0

    @property
    def memory_slot_count(self) -> int:
        """Return the configured physical remote's memory capacity."""
        return _resolve_malouf_memory_slots(self._coordinator, self._layout)

    @property
    def supports_memory_programming(self) -> bool:
        """Return True; the official app programs memory by a timed long press."""
        return self.memory_slot_count > 0

    @property
    def _layout(self) -> str:
        """Return the resolved physical actuator layout."""
        return _resolve_malouf_layout(self._coordinator)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        """Return controls for the selected physical actuator layout."""
        return _malouf_motor_control_specs(self._layout)

    def _build_command(self, command_value: int) -> bytes:
        """Build a nine-byte E6 frame through the Keeson codec (side byte ``00``)."""
        return keeson_profiles.encode(self.profile, command_value & 0xFFFFFFFF)

    # BedController never calls this helper; only this family does, with its own command type.
    async def _move_with_stop(self, command_value: int) -> None:  # ty: ignore[incompatible-method-override]
        """Execute a movement command and always send STOP at the end."""
        command = self._build_command(command_value)
        async with self.releasing(
            lambda: self.write_command(
                self._build_command(MaloufCommands.STOP), cancel_event=asyncio.Event()
            )
        ):
            pulse_delay = self._coordinator.motor_pulse_delay_ms
            # A leased hold (#483) refreshes until its lease ends.
            pulse_count = (
                self.leased_hold_refreshes(pulse_delay) or self._coordinator.motor_pulse_count
            )
            await self.write_command(command, repeat_count=pulse_count, repeat_delay_ms=pulse_delay)

    # Motor control methods
    async def move_head_up(self) -> None:
        """Move head up."""
        await self._move_with_stop(MaloufCommands.HEAD_UP)

    async def move_head_down(self) -> None:
        """Move head down."""
        await self._move_with_stop(MaloufCommands.HEAD_DOWN)

    async def move_head_stop(self) -> None:
        """Stop head movement."""
        await self.write_command(
            self._build_command(MaloufCommands.STOP), cancel_event=asyncio.Event()
        )

    async def move_back_up(self) -> None:
        """Move back up (same as head)."""
        await self.move_head_up()

    async def move_back_down(self) -> None:
        """Move back down (same as head)."""
        await self.move_head_down()

    async def move_back_stop(self) -> None:
        """Stop back movement."""
        await self.move_head_stop()

    async def move_legs_up(self) -> None:
        """Move legs up (same as feet)."""
        await self.move_feet_up()

    async def move_legs_down(self) -> None:
        """Move legs down (same as feet)."""
        await self.move_feet_down()

    async def move_legs_stop(self) -> None:
        """Stop legs movement."""
        await self.move_feet_stop()

    async def move_feet_up(self) -> None:
        """Move feet up."""
        await self._move_with_stop(MaloufCommands.FOOT_UP)

    async def move_feet_down(self) -> None:
        """Move feet down."""
        await self._move_with_stop(MaloufCommands.FOOT_DOWN)

    async def move_feet_stop(self) -> None:
        """Stop feet movement."""
        await self.write_command(
            self._build_command(MaloufCommands.STOP), cancel_event=asyncio.Event()
        )

    # Lumbar control
    async def move_lumbar_up(self) -> None:
        """Move lumbar up."""
        await self._move_with_stop(MaloufCommands.LUMBAR_UP)

    async def move_lumbar_down(self) -> None:
        """Move lumbar down."""
        await self._move_with_stop(MaloufCommands.LUMBAR_DOWN)

    async def move_lumbar_stop(self) -> None:
        """Stop lumbar movement."""
        await self.write_command(
            self._build_command(MaloufCommands.STOP), cancel_event=asyncio.Event()
        )

    # Tilt control
    async def move_tilt_up(self) -> None:
        """Move tilt up."""
        await self._move_with_stop(MaloufCommands.HEAD_TILT_UP)

    async def move_tilt_down(self) -> None:
        """Move tilt down."""
        await self._move_with_stop(MaloufCommands.HEAD_TILT_DOWN)

    async def move_tilt_stop(self) -> None:
        """Stop tilt movement."""
        await self.write_command(
            self._build_command(MaloufCommands.STOP), cancel_event=asyncio.Event()
        )

    # Bed height (Hi-Lo) control
    async def move_bed_height_up(self) -> None:
        """Raise entire bed by lifting both head and foot columns."""
        await self._move_with_stop(MaloufCommands.BED_HEIGHT_UP)

    async def move_bed_height_down(self) -> None:
        """Lower entire bed by dropping both head and foot columns."""
        await self._move_with_stop(MaloufCommands.BED_HEIGHT_DOWN)

    async def move_bed_height_stop(self) -> None:
        """Stop Hi-Lo movement."""
        await self.write_command(
            self._build_command(MaloufCommands.STOP), cancel_event=asyncio.Event()
        )

    async def stop_all(self) -> None:
        """Stop all movement."""
        await self.write_command(
            self._build_command(MaloufCommands.STOP), cancel_event=asyncio.Event()
        )

    # Preset methods
    async def _send_preset(self, command_value: int) -> None:
        """Queue the same preset command three times.

        LEGACY_OKIN requires triple-send for reliable preset reception.
        No STOP is sent after presets (APK sets shouldSendStopAfterPreset=false).
        """
        await self.write_command(
            self._build_command(command_value), repeat_count=3, repeat_delay_ms=0
        )

    async def preset_flat(self) -> None:
        """Go to flat position."""
        await self._send_preset(MaloufCommands.ALL_FLAT)

    async def preset_zero_g(self) -> None:
        """Go to zero-G position."""
        await self._send_preset(MaloufCommands.ZERO_G)

    async def preset_anti_snore(self) -> None:
        """Go to anti-snore position."""
        await self._send_preset(MaloufCommands.ANTI_SNORE)

    async def preset_tv(self) -> None:
        """Go to TV/reading position."""
        await self._send_preset(MaloufCommands.TV_READ)

    async def preset_lounge(self) -> None:
        """Go to lounge position."""
        await self._send_preset(MaloufCommands.LOUNGE)

    async def preset_memory(self, memory_num: int) -> None:
        """Go to memory preset."""
        if memory_num < 1 or memory_num > self.memory_slot_count:
            raise self.not_supported(f"memory preset {memory_num}")
        commands = {
            1: MaloufCommands.MEMORY_1,
            2: MaloufCommands.MEMORY_2,
        }
        if command := commands.get(memory_num):
            await self._send_preset(command)
        else:
            raise self.not_supported(f"memory preset {memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        """Program memory using the official app's 85 x 150 ms hold sequence."""
        if memory_num < 1 or memory_num > self.memory_slot_count:
            raise self.not_supported(f"saving memory preset {memory_num}")
        command_value = _save_memory_command(memory_num, self._coordinator.ble_device_name)
        if command_value is None:
            raise self.not_supported(f"saving memory preset {memory_num}")
        # Match the APK's delayed first write and exact repeat count. The APK's
        # trailing "stopCommand" is a dead string, not a STOP transmission.
        await asyncio.sleep(0.15)
        await self.write_command(
            self._build_command(command_value), repeat_count=85, repeat_delay_ms=150
        )

    # Light control
    async def lights_toggle(self) -> None:
        """Toggle lights."""
        await self._write_light_toggle_with_state(
            lambda: self.write_command(self._build_command(MaloufCommands.LIGHT_SWITCH))
        )

    async def lights_set_from_retained(self, target: bool) -> None:
        """Toggle lights immediately toward retained target state."""
        await self._write_light_toggle_with_state(
            lambda: self.write_command(self._build_command(MaloufCommands.LIGHT_SWITCH)),
            expected_target=target,
        )

    # Massage control
    async def massage_head_toggle(self) -> None:
        """Increase head massage intensity."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_HEAD))
        )

    async def massage_foot_toggle(self) -> None:
        """Increase foot massage intensity."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_FOOT))
        )

    async def massage_head_up(self) -> None:
        """Increase head massage intensity."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_HEAD))
        )

    async def massage_head_down(self) -> None:
        """Decrease head massage intensity."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_HEAD_MINUS))
        )

    async def massage_foot_up(self) -> None:
        """Increase foot massage intensity."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_FOOT))
        )

    async def massage_foot_down(self) -> None:
        """Decrease foot massage intensity."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_FOOT_MINUS))
        )

    async def massage_off(self) -> None:
        """Turn off massage."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_OFF)),
            turns_off=True,
        )

    async def massage_toggle(self) -> None:
        """Toggle massage timer."""
        await self._write_massage_action(
            lambda: self.write_command(self._build_command(MaloufCommands.MASSAGE_TIMER))
        )


def _live_feedback_availability(
    ctx: BuildContext, transport_key: malouf_codec.TransportKey
) -> bool | None:
    if ctx.client is None:
        return None
    uuid = malouf_codec.TRANSPORTS[transport_key].notify_characteristic
    if uuid is None:
        return False
    return _has_notify_characteristic(ctx.client, uuid)


async def build_new_okin(ctx: BuildContext) -> MaloufNewOkinController:
    """Build MaloufNewOkinController with stored/live feedback channel capability."""
    return MaloufNewOkinController(
        ctx.coordinator,
        capability_snapshot=ctx.stored_capabilities(BED_TYPE_MALOUF_NEW_OKIN),
        feedback_channel_available=_live_feedback_availability(ctx, "okin_new"),
    )


async def build_legacy_okin(ctx: BuildContext) -> MaloufLegacyOkinController:
    """Build MaloufLegacyOkinController with stored/live feedback channel capability."""
    return MaloufLegacyOkinController(
        ctx.coordinator,
        capability_snapshot=ctx.stored_capabilities(BED_TYPE_MALOUF_LEGACY_OKIN),
        feedback_channel_available=_live_feedback_availability(ctx, "okin_legacy"),
    )
