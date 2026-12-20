"""Avocado Adjustable Base's Plus screen and repeat alarms."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import copy
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import ALARM_WRITE_ADMISSION, AlarmCapability, AlarmRequest
from ...card import memory_card
from ...codec import richmat as codec
from ...command_scheduler import Delivery, current_command_context, delivered
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed, invalid
from ...profiles import avocado_plus as app
from ...profiles.richmat import Button, RichmatProfile
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from ..richmat_app import protocol
from ..richmat_app.receive import EXACT, common
from .alarms import next_repeat_alarm_slot
from .fixed import FixedRichmatAppController, _Link
from .jerome_alarm import RepeatAlarm
from .transport import select_app_link

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

# HA response budget, independent of the app's fragment expiry timer.
_REPLY_TIMEOUT: Final = 2.0
CLOCK: Final = StateKey[str | None]("avocado_clock")
ALARMS: Final = StateKey[list[dict[str, object]]]("avocado_alarms")
_MOTORS: Final[dict[str, tuple[Button, Button]]] = {
    **app.MOTORS,
    "pillow": ("pillow_up", "pillow_down"),
    "head_feet": ("head_feet_up", "head_feet_down"),
}


def select_link(client: BleakClient, *, avocado_2: bool = False) -> _Link:
    """First writer and notifier, with framing from the last matching service."""
    try:
        link = select_app_link(client, app.PROFILE.transports, first_instance=avocado_2)
    except ValueError as err:
        raise failed("avocado_2_gatt" if avocado_2 else "avocado_gatt") from err
    if not avocado_2 and link.rx is None:
        raise failed("avocado_gatt")
    return _Link(client, link.tx, link.rx, link.query_single)


async def _press(controller: BedController, *, code: int, long: bool = False) -> None:
    await require_controller(controller, AvocadoPlusController).press(code, long=long)


async def _refresh(controller: BedController) -> None:
    # A sequential pair releases this side as soon as the button returns.
    await require_controller(controller, AvocadoPlusController).refresh_alarms(collect=True)


class AvocadoPlusController(FixedRichmatAppController):
    """One physical Plus receiver per link. No side or remote selector."""

    _release_before_first_tick = True
    _write_timeout_s = 15.0

    original_plus = True

    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: RichmatProfile = app.PROFILE
    ) -> None:
        super().__init__(
            coordinator,
            profile,
            app.STARTUP,
            gatt_error_key="avocado_gatt",
            immediate_timed_pulse=False,
        )
        self._motors = {
            axis: pair for axis, pair in _MOTORS.items() if pair[0] in (profile.codes or {})
        }
        self._controls = tuple(key for pair in self._motors.values() for key in pair)
        self._buffer = codec.NextHeaderBuffer(resync_short_bed_records=True)
        self._privacy = codec.PrivateRecordFilter()
        self._privacy_revision = 0
        self._expiry: asyncio.TimerHandle | None = None
        self._subscriptions: dict[str, bool] = {}
        self._records: dict[int, RepeatAlarm] = {}
        self._keep_alarm_snapshot = False
        self._occupied: set[int] = set()
        self._vacant: set[int] = set()
        self._reported = asyncio.Event()
        self._slot_revision = dict.fromkeys(range(1, 8), 0)

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        self._link = link = select_link(client)
        self._keep_alarm_snapshot = False
        await session.async_start_notify()
        cancel = asyncio.Event()
        for index, (action, code) in enumerate(self._initialization):
            if index == 1:
                await asyncio.sleep(app.MENU_DELAY_S)
            if not session.is_current():
                raise BedNotConnectedError
            await self._write_on(
                link,
                codec.function(code, action=action, single=link.single),
                cancel,
                track_command_write=False,
            )
        if not session.is_current():
            raise BedNotConnectedError
        await self._write_on(link, self._calendar(), cancel, track_command_write=False)

    @property
    def supports_clock_sync(self) -> bool:
        return True

    @staticmethod
    def _calendar() -> bytes:
        return codec.calendar(dt_util.now(), build=codec.record_20_len)

    async def sync_clock(self) -> None:
        await self.write_command(self._calendar())

    def _invalidate_selection(self) -> None:
        for slot in self._slot_revision:
            self._slot_revision[slot] += 1

    def _reset_notification_state(self) -> None:
        if self._expiry:
            self._expiry.cancel()
            self._expiry = None
        self._buffer.expire()
        self._privacy_revision += 1
        if self._link is None or self.original_plus:
            self._privacy = codec.PrivateRecordFilter()
        self._subscriptions.clear()
        # An unrelated session (e.g. preset recall) has no alarm data to retire.
        clear_display = bool(self._records) and not self._keep_alarm_snapshot
        self._records.clear()
        self._occupied.clear()
        self._vacant.clear()
        self._reported.set()
        self._invalidate_selection()
        # A sequential list releases its link immediately. Only its display
        # attributes survive. The records and revisions above never do.
        self.forward_controller_state_updates(
            CLOCK(None),
            *((ALARMS([]),) if clear_display else ()),
            MASSAGE_TIMER_MINUTES(None),
        )

    def capture_filter(self) -> tuple[str, codec.PrivateRecordFilter] | None:
        """Seed an independent capture with the current notifier's framing state."""
        if self._link is None or self._link.notify is None:
            return None
        return self._link.notify.uuid.lower(), copy(self._privacy)

    @property
    def privacy_revision(self) -> int:
        """Changes when a private notification or session reset overlaps a read."""
        return self._privacy_revision

    def is_public_w4_reply(
        self, client: BleakClient, data: bytes, *, read_target: BleakGATTCharacteristic | None
    ) -> bool:
        """Recognize complete status replies on the live W4 link shared with ZXA."""
        link = self._link
        w4 = codec.TRANSPORTS["w4"]
        return (
            link is not None
            and link.client is client is self.client
            and client.is_connected
            and self._notifying
            and link.tx.uuid.lower() == w4.write_uuid
            and link.notify is not None
            and link.notify.uuid.lower() == w4.notify_uuid
            and len(data) == 5
            and codec.is_valid(data)
            and (data.hex() in EXACT or bool(common(data)))
            and (
                read_target is None
                or (read_target is link.notify and not copy(self._privacy).feed(data))
            )
        )

    def _receive_notification(self, sender: str, data: bytes) -> None:
        # Keep private continuations private even after the parser's timeout.
        if self._privacy.feed(data):
            self._privacy_revision += 1
        self.forward_raw_notification(sender, data, log_payload=False)
        if self._expiry:
            if self._expiry.when() <= asyncio.get_running_loop().time():
                self._buffer.expire()
            self._expiry.cancel()
            self._expiry = None
        for frame in self._buffer.feed(data):
            self._accept(frame)
        if self._buffer.pending:
            self._expiry = asyncio.get_running_loop().call_later(
                app.RESIDUAL_EXPIRY_S, self._buffer.expire
            )

    def _accept(self, frame: bytes) -> None:
        event = EXACT.get(frame.hex())
        if event in ("clock_available", "light_available", "music_available"):
            self._subscriptions[event] = True
            if event == "clock_available":
                self._reported.set()
                self.forward_controller_state_update(CLOCK, "available")
        elif len(frame) >= 8 and frame[1] == 0x20 and frame[5] in (2, 3):
            match frame[3:5]:
                case b"\x05\x01" if len(frame) >= 13:
                    # Only these six fields go back on the wire, even on a switch.
                    record = RepeatAlarm(*frame[6:12])
                    if 1 <= record.slot <= 7:
                        self._reported.set()
                        self._vacant.discard(record.slot)
                        self._occupied.add(record.slot)
                        if record.hour < 24 and record.minute < 60:
                            self._records[record.slot] = record
                        else:
                            self._records.pop(record.slot, None)
                        # A list is a stream of independent slot reports.
                        self._slot_revision[record.slot] += 1
                        self._publish_records()
                case b"\x06\x01":
                    self._subscriptions["anti_snore"] = frame[7] == 1
                case b"\x06\x03":
                    # The companion name is private and has no control on Plus.
                    self._subscriptions["sleep_name_present"] = len(frame) > 8

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return dict(self._subscriptions)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "avocado_clock", "avocado_clock", CLOCK, "mdi:alarm", attribute_keys=(ALARMS,)
            ),
        )

    def _publish_records(self) -> None:
        records = []
        for slot in sorted(self._records):
            record = self._records[slot]
            attributes = record.attributes()
            del attributes["action_code"]
            if not self.original_plus or record.raw_7 == 0:
                for name, action in app.WAKE_ACTIONS.items():
                    if action == record.action:
                        attributes["wake_action"] = name
                        break
            records.append(attributes)
        self.forward_controller_state_update(ALARMS, records)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = super().motor_control_specs
        if "head_feet" in self._motors:
            specs += (
                MotorControlSpec(
                    key="head_feet",
                    translation_key="head_feet",
                    open_fn=lambda ctrl: require_controller(ctrl, AvocadoPlusController)._move(
                        "head_feet_up"
                    ),
                    close_fn=lambda ctrl: require_controller(ctrl, AvocadoPlusController)._move(
                        "head_feet_down"
                    ),
                    stop_fn=lambda ctrl: ctrl.stop_all(),
                ),
            )
        return tuple(
            replace(
                spec,
                available_fn=spec.available_fn if self.original_plus else lambda ctrl: ctrl.normal_controls_available,
                hold=ControllerMotorHoldSpec(
                    *self._motors[spec.key], stop_scope="side", press_is_native=True
                ),
            )
            for spec in specs
            if spec.key in self._motors
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return self._controls

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in self._controls
            or type(duration_ms) is not int
            or not 1 <= duration_ms <= 60000
        ):
            raise invalid("avocado_control")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        key = next(key for key in self._controls if key == control)
        await self._move_with_stop(self._code(key), duration_ms=duration_ms)

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        return True

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return True

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return True

    async def _zone(self, key: Button) -> None:
        link = self._current_link()
        async with self.releasing(partial(self._release_hold, link, current_command_context())):
            await self._send(key)

    async def massage_head_up(self) -> None:
        await self._zone("massage_head_up")

    async def massage_foot_up(self) -> None:
        await self._zone("massage_foot_up")

    async def massage_off(self) -> None:
        await self._send("massage_off")

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.TIMERS)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in app.TIMERS:
            raise invalid("avocado_control")
        link = self._current_link()
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._link is link):
            await self.press(app.TIMERS[minutes])

    async def press(self, code: int, *, long: bool = False) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        if long:
            await cancellable(asyncio.sleep(app.LONG_PRESS_S), cancel)
        await self._write_on(link, self._encode(link, code), cancel)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def memory(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda ctrl: ctrl.program_memory(slot),
                translation_key=f"program_memory_{slot}",
                requires_confirmation=True,
                enforce_confirmation=True,
                combine_sides=False,
                card=memory_card(slot, save=True),
            )

        buttons: list[ControllerButtonSpec | None] = [memory(i) for i in range(1, self.memory_slot_count + 1)]
        if "sleep_aid" in (self.profile.codes or {}):
            buttons.append(
                catalog_button(
                    "avocado_sleep_aid",
                    "Sleep aid",
                    partial(_press, code=self._code("sleep_aid")),
                    kind=Kind.PRESET,
                )
            )
        buttons.extend(
            save_button(
                f"avocado_save_{key}",
                f"Save {app.LABELS[key]}",
                partial(_press, code=codes[1]),
                enforce_confirmation=True,
                combine_sides=False,
            )
            for key, codes in app.PRESETS.items()
            if key in (self.profile.codes or {})
        )
        if not self.original_plus:
            return unique_buttons(buttons)
        return unique_buttons(
            (
                *buttons,
                *(
                    catalog_button(
                        f"avocado_long_{key}",
                        label,
                        partial(_press, code=app.LONG_CODE, long=True),
                        kind=Kind.MASSAGE if key != "flat" else Kind.PRESET,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        combine_sides=False,
                    )
                    for key, label in app.LONG_KEYS.items()
                ),
                catalog_button(
                    "avocado_refresh_alarms",
                    "Refresh alarms",
                    _refresh,
                    diagnostic=True,
                    kind=Kind.EXTRA,
                ),
            )
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if not self.supports_clock_sync:
            return None
        return AlarmCapability(
            wake_actions=tuple(app.WAKE_ACTIONS),
            weekdays=True,
            slots=7,
            requires_wake_action=True,
            confirm_actions=frozenset(("memory_1", "memory_2")),
            live_check=True,
            live_slots=True,
            allows_slot_overwrite=True,
            requires_slot=not self.original_plus,
            writes_disabled_schedule=not self.original_plus,
        )

    def _require_clock(self) -> None:
        self._current_link()
        if not self._subscriptions.get("clock_available"):
            raise invalid("avocado_clock_missing")

    async def _wait_for_report(self, link: _Link, ready: Callable[[], bool]) -> None:
        generation = self._notification_generation
        try:
            async with asyncio.timeout(_REPLY_TIMEOUT):
                while not ready():
                    self._reported.clear()
                    await cancellable(self._reported.wait(), self._coordinator.cancel_command)
                    self._current_link(link)
                    if generation != self._notification_generation or not self._notifying:
                        raise BedNotConnectedError
        except TimeoutError:
            self._current_link(link)

    async def _clock_link(self) -> _Link:
        link = self._current_link()
        await self._wait_for_report(link, lambda: "clock_available" in self._subscriptions)
        self._require_clock()
        return link

    async def _read_slot(self, link: _Link, slot: int) -> None:
        if slot not in self._records:
            await self._write_on(
                link,
                protocol.QUERY["alarms"],
                self._coordinator.cancel_command,
                track_command_write=False,
            )
            await self._wait_for_report(link, lambda: slot in self._records)

    async def prepare_record(self, slot: int) -> tuple[int, int]:
        link = await self._clock_link()
        await self._read_slot(link, slot)
        return self.record_identity(slot)

    async def refresh_alarms(self, *, collect: bool = False) -> None:
        if not self.original_plus:
            raise invalid("avocado_2_no_list")
        link = await self._clock_link()

        previous = self._records.copy()

        def refreshed(delivery: Delivery) -> None:
            if delivery is not Delivery.SENT or self._link is not link:
                return
            # Keep reports received while the list query was in flight.
            self._invalidate_selection()
            for slot, record in previous.items():
                if self._records.get(slot) is record:
                    del self._records[slot]
            if previous or (collect and not self._records):
                self._publish_records()

        with delivered(refreshed):
            await self._write_on(link, protocol.QUERY["alarms"], self._coordinator.cancel_command)
        if collect:
            await self._collect_alarms(link)

    async def _collect_alarms(self, link: _Link) -> None:
        # No end marker. Wait for every slot or the bounded reply window.
        self._current_link(link)
        await self._wait_for_report(link, lambda: len(self._records) == 7)
        self._keep_alarm_snapshot = True

    def _is_schedule(self, alarm: AlarmRequest) -> bool:
        return alarm.enabled

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.confirm_slot_overwrite and (
            not self._is_schedule(alarm) or not alarm.slot_provided
        ):
            raise invalid("avocado_confirm_slot")
        if not alarm.slot_provided and not self._is_schedule(alarm):
            raise invalid("alarm_slot_required", device_name=self._coordinator.name)
        if not 1 <= alarm.slot <= 7 or (
            self._is_schedule(alarm)
            and (
                alarm.wake_action not in app.WAKE_ACTIONS
                or not 0 <= alarm.hour < 24
                or not 0 <= alarm.minute < 60
                or any(not 0 <= day <= 6 for day in alarm.weekdays)
            )
        ):
            raise invalid("avocado_alarm_record")

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        link = await self._clock_link()
        if alarm.slot_provided and not alarm.confirm_slot_overwrite:
            await self._read_slot(link, alarm.slot)
        if self.alarm_record_identity(alarm) is None:
            if not self._is_schedule(alarm) or not self.original_plus:
                raise invalid("avocado_alarm_record")
            if not alarm.slot_provided and len(self._occupied) == 7:
                raise invalid("richmat_repeat_alarm_full")
            raise invalid("avocado_confirm_slot")

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if alarm.slot_provided:
            if (
                alarm.slot in self._records
                or self._is_schedule(alarm)
                and alarm.confirm_slot_overwrite
            ):
                return alarm.slot, self._slot_revision[alarm.slot]
            return None
        # There is no list terminator. Silence cannot establish vacancy. Only
        # reuse a first free slot this session has explicitly cleared.
        free = next_repeat_alarm_slot(self._occupied)
        return (
            (free, self._slot_revision[free]) if free is not None and free in self._vacant else None
        )

    def record_identity(self, slot: int) -> tuple[int, int]:
        self._require_clock()
        if slot not in self._records:
            raise invalid("avocado_alarm_record")
        return slot, self._slot_revision[slot]

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if alarm.record_identity is None:
            await self.check_alarm(alarm)
        identity = alarm.record_identity or self.alarm_record_identity(alarm)
        if identity is None or self.alarm_record_identity(alarm) != identity:
            raise invalid("avocado_alarm_record")
        if not self._is_schedule(alarm):
            await self.change_alarm("disable", identity)
            return
        record = RepeatAlarm.edited(
            identity[0],
            alarm.hour,
            alarm.minute,
            app.WAKE_ACTIONS[alarm.wake_action],
            alarm.weekdays,
        ).with_enabled(alarm.enabled)
        await self._mutate(identity, record.encode(), refresh=self.original_plus, delete=False)

    async def manage_alarm(self, operation: str, slot: int) -> None:
        """Read and modify a slot without releasing the receiver in between."""
        link = self._current_link()
        await self.change_alarm(operation, await self.prepare_record(slot))
        if operation == "delete_and_refresh" and not self._coordinator.cancel_command.is_set():
            await self._collect_alarms(link)

    async def change_alarm(self, operation: str, identity: tuple[int, int]) -> None:
        slot = identity[0]
        if self.record_identity(slot) != identity:
            raise invalid("avocado_alarm_record")
        if operation in ("enable", "disable"):
            record = self._records[slot].with_enabled(operation == "enable")
            if self.original_plus and record.raw_7 == 1:
                record = replace(record, action=0)
            await self._mutate(identity, record.encode(), refresh=False, delete=False)
        elif operation == "delete" or (self.original_plus and operation == "delete_and_refresh"):
            await self._mutate(
                identity,
                protocol.delete_alarm(slot),
                refresh=operation == "delete_and_refresh",
                delete=True,
            )
        else:
            raise invalid("avocado_alarm_record")

    def _admit_alarm_write(self, slot: int, packet: bytes, *, delete: bool) -> None:
        """Hook for receivers that can report an updated row during the write."""

    async def _mutate(
        self, identity: tuple[int, int], packet: bytes, *, refresh: bool, delete: bool
    ) -> None:
        slot, revision = identity
        link = self._current_link()
        cancel = self._coordinator.cancel_command

        def admit() -> None:
            if (check := ALARM_WRITE_ADMISSION.get()) is not None:
                check()
            self._require_clock()
            if revision != self._slot_revision[slot]:
                raise invalid("avocado_alarm_record")
            self._admit_alarm_write(slot, packet, delete=delete)

        def retire(delivery: Delivery) -> None:
            # A receiver may report the new schedule before Bleak returns.
            if (
                delivery is not Delivery.SENT
                or self._link is not link
                or revision != self._slot_revision[slot]
            ):
                return
            self._slot_revision[slot] += 1
            if delete:
                self._occupied.discard(slot)
                self._vacant.add(slot)
            else:
                self._occupied.add(slot)
                self._vacant.discard(slot)
            self._records.pop(slot, None)
            self._publish_records()

        with delivered(retire):
            await self._write_on(link, packet, cancel, before_write=admit)
        self._current_link(link)
        if cancel.is_set():
            return
        if refresh:
            await cancellable(asyncio.sleep(app.ALARM_REFRESH_S), cancel)
            if delete:
                # An explicit delete-and-refresh starts a new list. The query
                # after editing only confirms the record just written.
                self._current_link(link)
                await self.refresh_alarms()
            else:
                await self._write_on(
                    link, protocol.QUERY["alarms"], cancel, track_command_write=False
                )
