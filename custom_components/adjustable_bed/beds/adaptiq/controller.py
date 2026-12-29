"""Adaptiq Sleep pneumatic mattress controls on one bonded connection."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import partial
from typing import TYPE_CHECKING, Any

from bleak.exc import BleakError

from ...card import CARD_FIRMNESS, CARD_MASSAGE
from ...codec import adaptiq as wire
from ...command_scheduler import note_frame_skipped
from ...const import ADAPTIQ_VARIANT_V2, VARIANT_AUTO
from ...errors import BedNotConnectedError, invalid
from ...profiles import adaptiq as app
from ..base import BedController, ProfileExecution, require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    massage_timer_sensor_spec,
)
from . import state
from .comfort import Comfort, Plan, plan, sweep

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak.backends.service import BleakGATTServiceCollection

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession


async def build_controller(ctx: BuildContext) -> AdaptiqController:
    profile = app.ADAPTIQ_V2 if ctx.variant == ADAPTIQ_VARIANT_V2 else app.ADAPTIQ
    return AdaptiqController(ctx.coordinator, profile)


@dataclass(slots=True)
class Link:
    client: BleakClient
    generation: int
    services: BleakGATTServiceCollection
    writers: dict[str, BleakGATTCharacteristic] = field(default_factory=dict)
    subscriptions: list[BleakGATTCharacteristic] = field(default_factory=list)
    reports: dict[str, int] = field(default_factory=dict)
    feedback: state.Feedback = field(default_factory=state.Feedback)


class _FlowStarted(Exception):
    """Skip the startup sweep when the bed begins Flow during slot restore."""


class AdaptiqController(ProfileExecution[app.AdaptiqProfile], BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator, profile: app.AdaptiqProfile) -> None:
        super().__init__(coordinator)
        self.profile = profile
        self._link: Link | None = None
        self._comfort: Comfort | None = None

    @property
    def control_characteristic_uuid(self) -> str:
        return wire.TARGET[0]

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_stop_all(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return ()

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.DURATIONS)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def retain_live_controller_offline(self) -> bool:
        return True

    @property
    def persisted_app_state(self) -> dict[str, object]:
        return self._comfort.stored() if self._comfort else {}

    @property
    def persisted_app_state_key(self) -> str:
        # Both models keep the same five-cell profile per mattress.
        return VARIANT_AUTO

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        self._comfort = Comfort.restore(dict(state)) if state else None

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        if self._link is None:
            return {}
        feedback = self._link.feedback
        return {
            "serial_received": bool(feedback.serial),
            "sleep_status": feedback.result,
            "error_flags": feedback.flags.get(wire.ERRORS),
            "warning_flags": feedback.flags.get(wire.WARNINGS),
        }

    def _format_command_trace_payload(self, command: bytes) -> None:
        # Even without a comfort code, a complete sweep reveals its zone values.
        return None

    def _current(self, link: Link) -> bool:
        try:
            return self._link is link and (
                self.client is link.client
                and link.client.is_connected
                and self._coordinator.connection_generation == link.generation
                and link.client.address.upper() == self._coordinator.address.upper()
                and link.client.services is link.services
            )
        except BleakError:
            return False

    def _live(self) -> Link:
        if self._link is None or not self._current(self._link):
            raise BedNotConnectedError
        return self._link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._link = None
        client = self.client
        if (
            client is None
            or not client.is_connected
            or client.address.upper() != self._coordinator.address.upper()
        ):
            raise BedNotConnectedError
        link = Link(client, self._coordinator.connection_generation, client.services)
        for service in link.services:
            for char in service.characteristics:
                if char.uuid in wire.WRITERS:
                    link.writers[char.uuid] = char
        if not any("write" in char.properties for char in link.writers.values()):
            raise BedNotConnectedError("adaptiq_no_writer")
        await session.async_require_native_bond()
        self._link = link
        await session.async_start_notify()

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        if link.subscriptions:
            return

        def notify(char: BleakGATTCharacteristic, data: bytearray) -> None:
            if not self._current(link) or char not in link.subscriptions:
                return
            if char.uuid not in wire.PRIVATE:
                self.forward_raw_notification(char.uuid, bytes(data))
            updates = link.feedback.decode(char.uuid, bytes(data))
            if updates:
                link.reports[char.uuid] = link.reports.get(char.uuid, 0) + 1
                self.forward_controller_state_updates(*updates)

        async with self._ble_lock:
            for service in link.services:
                for char in service.characteristics:
                    if not self._current(link):
                        raise BedNotConnectedError
                    if "notify" in char.properties:
                        link.subscriptions.append(char)
                        try:
                            await link.client.start_notify(char, notify)
                        except BleakError:
                            link.subscriptions.remove(char)
                            if char.uuid in wire.FEEDBACK:
                                raise
                    if "read" in char.properties:
                        version = link.reports.get(char.uuid, 0)
                        try:
                            data = await link.client.read_gatt_char(char)
                        except BleakError:
                            continue
                        if not self._current(link):
                            raise BedNotConnectedError
                        # A notification can replace the value while the read is pending.
                        if link.reports.get(char.uuid, 0) == version:
                            self.forward_controller_state_updates(
                                *link.feedback.decode(char.uuid, bytes(data))
                            )

    async def async_after_connect(self, session: ControllerSession) -> None:
        # Only a confirmed selection enables automatic writes. Never hydrate
        # app assignments from zero-filled or unassigned mattress readbacks.
        if self._comfort and self._comfort.reapply:
            # Every nonzero signed mode suppresses pressure changes, even a mode
            # that has no label. Missing feedback has the app's default of zero.
            flow = self._live().feedback.mode
            targets = sweep(self._comfort.selected.levels) if flow in (None, 0) else []
            request = self._comfort.slot_plan(targets)
            with suppress(_FlowStarted):
                await self._send(request.writes, startup=True)

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    async def stop_notify(self) -> None:
        link = self._link
        if link is None:
            return
        async with self._ble_lock:
            while link.subscriptions and self._current(link):
                with suppress(BleakError):
                    await link.client.stop_notify(link.subscriptions.pop())

    def on_disconnect(self) -> None:
        self._link = None

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        # A byte string alone cannot select the destination on this protocol.
        raise NotImplementedError

    def _before_clear(self, key: str) -> None:
        current = self._comfort
        if current is None or key not in current.assigned:
            return
        # A clear can reach the mattress even if its acknowledgement is lost.
        # Keep the saved posture, but require a new assignment before detection
        # or automatic replay can use it again.
        self._comfort = replace(
            current,
            assigned=tuple(k for k in current.assigned if k != key),
            enabled=False,
            reapply=False,
        )
        self._coordinator.save_app_state(self)

    async def _send(
        self,
        writes: list[wire.Write],
        *,
        startup: bool = False,
        clears: dict[str, str] | None = None,
    ) -> None:
        link = self._live()
        cancel = asyncio.Event() if startup else self._coordinator.cancel_command
        available: list[tuple[wire.Write, BleakGATTCharacteristic]] = []
        for write in writes:
            char = link.writers.get(write.uuid)
            if char is None or "write" not in char.properties:
                # V2 hides zone five, but its shared sweep still writes it
                # whenever the link has a with-response destination.
                if self.profile.visible_zones == 4 and write.uuid == wire.TARGET[-1]:
                    continue
                raise BedNotConnectedError("adaptiq_no_writer")
            available.append((write, char))
        last_target: float | None = None
        loop = asyncio.get_running_loop()
        for write, char in available:
            is_target = write.uuid in wire.TARGET
            check_flow = startup and is_target and last_target is None
            if is_target:
                if last_target is not None:
                    await asyncio.sleep(
                        max(0, last_target + self.profile.interval_ms / 1000 - loop.time())
                    )
                last_target = loop.time()
            if cancel.is_set():
                note_frame_skipped()
                raise asyncio.CancelledError

            def check(char: BleakGATTCharacteristic = char) -> None:
                if (
                    not self._current(link)
                    or link.services.characteristics.get(char.handle) is not char
                ):
                    raise BedNotConnectedError

            def before_write(check_flow: bool = check_flow) -> None:
                check()
                # A notification can arrive during slot writes or while the
                # first pressure frame waits for the GATT write lane.
                if check_flow and link.feedback.mode not in (None, 0):
                    raise _FlowStarted

            # A report that arrives during the write takes priority over the
            # requested value. Only cache a duration once the write succeeds.
            version = link.reports.get(write.uuid, 0)
            commanded = replace(link.feedback)
            updates = commanded.decode(write.uuid, write.data)
            if write.uuid == wire.DURATION:
                # Progress may change during this write. Publish only the timer
                # here and compute remaining time from the latest report below.
                updates = updates[:1]

            def unreported(uuid: str = write.uuid, version: int = version) -> bool:
                return self._current(link) and link.reports.get(uuid, 0) == version

            with self.sent_state(*updates, is_current=unreported):
                await self._write_gatt_with_retry(
                    write.uuid,
                    write.data,
                    response=True,
                    characteristic=char,
                    expected_client=link.client,
                    cancel_event=cancel,
                    before_write=before_write,
                    on_submit=(
                        partial(self._before_clear, clears[write.uuid])
                        if clears and write.uuid in clears
                        else None
                    ),
                    track_command_write=not startup,
                )
            check()
            if cancel.is_set():
                raise asyncio.CancelledError
            if unreported():
                if write.uuid == wire.DURATION:
                    link.feedback.minutes = commanded.minutes
                    self.forward_controller_state_updates(*link.feedback.remaining())
                elif write.uuid == wire.DETECTION:
                    link.feedback.detection = commanded.detection
            elif (
                write.uuid == wire.DETECTION and not commanded.detection and link.feedback.detection
            ):
                # A notification during the off write still reports detection on.
                raise invalid("adaptiq_disable_detection")

    def profile_plan(self, operation: str, **options: Any) -> Plan:
        if (zone := options.get("zone")) is not None and zone > self.profile.visible_zones:
            raise invalid("adaptiq_invalid_profile")
        if (
            options.get("body") is not None
            and operation not in ("preview_code", "select_profile")
            and (
                (self._comfort and self._comfort.enabled)
                or (self._link and self._link.feedback.detection)
            )
        ):
            # Replacing the profile drops its assignments. A target sweep alone
            # cannot disable the old presets on the mattress.
            raise invalid("adaptiq_disable_detection")
        try:
            return plan(self._comfort, operation, **options)
        except ValueError:
            raise invalid("adaptiq_invalid_profile") from None

    async def profile_action(self, operation: str, **options: Any) -> None:
        request = self.profile_plan(operation, **options)
        await self._send(request.writes, clears=request.clears)
        self._comfort = request.state
        self._coordinator.save_app_state(self)

    async def _detection(self, enabled: bool) -> None:
        if enabled and not (self._comfort and self._comfort.complete):
            raise invalid("adaptiq_assign_postures")
        await self._send([wire.detection(enabled)])
        if self._comfort:
            self._comfort = replace(self._comfort, enabled=enabled)
            self._coordinator.save_app_state(self)

    async def _play(self, option: str) -> None:
        await self._send([wire.play(app.MODES.index(option), self._live().feedback.mode)])

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in app.DURATIONS:
            raise invalid("adaptiq_invalid_profile")
        await self._send([wire.duration(minutes)])

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            ControllerButtonSpec(
                f"adaptiq_{key}",
                label,
                lambda ctrl, value=value: require_controller(ctrl, AdaptiqController)._send(
                    sweep((value,) * 5)
                ),
                translation_key=f"adaptiq_{key}",
                card=CARD_FIRMNESS,
                cancel_movement=False,
            )
            for key, label, value in (("soft", "Soft", 0.0), ("firm", "Firm", 1.0))
        )

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return (
            *(
                ControllerNumberSpec(
                    key,
                    key,
                    key,
                    0,
                    1,
                    0.1,
                    lambda ctrl, value, i=i: require_controller(ctrl, AdaptiqController)._send(
                        [wire.target(i, app.snap(value, app.LEVELS))]
                    ),
                    card=CARD_FIRMNESS,
                    cancel_running=False,
                )
                for i, key in enumerate(
                    tuple(state.TARGET.values())[: self.profile.visible_zones], 1
                )
            ),
            ControllerNumberSpec(
                state.INTENSITY,
                state.INTENSITY,
                state.INTENSITY,
                0,
                1,
                0.5,
                lambda ctrl, value: require_controller(ctrl, AdaptiqController)._send(
                    [wire.intensity(app.snap(value, app.INTENSITIES))]
                ),
                card=CARD_MASSAGE,
                cancel_running=False,
            ),
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                state.MODE,
                state.MODE,
                state.MODE,
                app.MODES,
                lambda ctrl, value: require_controller(ctrl, AdaptiqController)._play(value),
                card=CARD_MASSAGE,
                cancel_running=False,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                state.DETECTION,
                state.DETECTION,
                lambda ctrl, enabled: require_controller(ctrl, AdaptiqController)._detection(
                    enabled
                ),
                state_key=state.DETECTION,
                icon="mdi:bed",
                card=CARD_FIRMNESS,
                cancel_running=False,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            *(
                ControllerStateSensorSpec(
                    key,
                    key,
                    key,
                    "mdi:gauge",
                    entity_registry_enabled_default=True,
                    card=CARD_FIRMNESS,
                    entity_category=None,
                )
                for key in tuple(state.CURRENT.values())[: self.profile.visible_zones]
            ),
            *(ControllerStateSensorSpec(key, key, key, "mdi:bed") for key in state.SLOTS.values()),
            ControllerStateSensorSpec(state.FIRMWARE, state.FIRMWARE, state.FIRMWARE, "mdi:chip"),
            ControllerStateSensorSpec(
                state.PROGRESS, state.PROGRESS, state.PROGRESS, "mdi:progress-clock"
            ),
            massage_timer_sensor_spec(
                state.REMAINING, state.REMAINING, state.REMAINING, card=CARD_MASSAGE
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                state.ACTIVE,
                state.ACTIVE,
                state.ACTIVE,
                "mdi:pump",
                entity_registry_enabled_default=True,
                card=CARD_FIRMNESS,
                entity_category=None,
            ),
            *(
                ControllerStateBinarySensorSpec(key, key, key, "mdi:alert-circle-outline")
                for keys in state.FLAGS.values()
                for key in keys
            ),
        )

    async def _no_motion(self) -> None:
        raise NotImplementedError

    move_head_up = move_head_down = move_head_stop = _no_motion
    move_back_up = move_back_down = move_back_stop = _no_motion
    move_legs_up = move_legs_down = move_legs_stop = _no_motion
    move_feet_up = move_feet_down = move_feet_stop = _no_motion
    stop_all = preset_flat = _no_motion

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    program_memory = preset_memory
