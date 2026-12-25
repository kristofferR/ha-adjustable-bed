"""DoctorSleep's single-receiver layouts and reply-gated controls."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import richmat as codec
from ...controller_state import StateKey
from ...errors import failed, invalid
from ...profiles import doctor_sleep as app
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
)
from . import protocol as wire
from .app_controller import LAST_REPLY, RichmatMHAppController
from .controller import (
    _ALARM_POSITIONS,
    ALARM_STATUS_KEY,
    ANGLE_KEYS,
    FACTORY_RESET_CODE,
    INTENSITY_KEYS,
    LEGACY_COMMAND_MODE,
    WAIST_MODE_KEY,
    Control,
    RichmatMhController,
)
from .selected import Classifier, Owner, SelectedSurfaceController

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..entity_specs import ControllerNumberSpec, ControllerStateSensorSpec, MotorCommandCallable

# Source keys name what was requested. Several layouts exchange the transmitted
# pillow and lumbar keys. No phone recognizer or playback is involved.
_SHORTCUTS: Final = {
    0x24: "Back up",
    0x25: "Back down",
    0x26: "Feet up",
    0x27: "Feet down",
    0x29: "Back and feet up",
    0x2A: "Back and feet down",
    0x3F: "Pillow up",
    0x40: "Pillow down",
    0x41: "Lumbar up",
    0x42: "Lumbar down",
    0x71: "Motor 5 up",
    0x72: "Motor 5 down",
    0x31: "Flat",
    0x45: "Zero gravity",
    0x46: "Anti-snore",
    0x58: "TV",
    0x2E: "Memory 1",
    0x2F: "Memory 2",
    0x30: "Memory 3",
    0xB2: "Memory 4",
    0xF4: "Memory 5",
    0x4C: "Increase head massage",
    0x4E: "Increase foot massage",
    0x5E: "Massage off",
}
_ARROWS: Final = frozenset((0x24, 0x25, 0x26, 0x27, 0x29, 0x2A, 0x3F, 0x40, 0x41, 0x42, 0x71, 0x72))


_SLOTS: Final = {slot: StateKey[bool | None](f"doctor_sleep_alarm_{slot}") for slot in range(1, 8)}


async def _toggle(controller: BedController, on: bool, *, slot: int, bed: int | None) -> None:
    ctrl = require_controller(controller, DoctorSleepController)
    if ctrl._calendar_row(slot)["bed"] != bed:
        raise failed("bed_changed")
    await ctrl.toggle_alarm(slot, on)


async def _delete(controller: BedController, *, slot: int, bed: int | None) -> None:
    ctrl = require_controller(controller, DoctorSleepController)
    if ctrl._calendar_row(slot)["bed"] != bed:
        raise failed("bed_changed")
    await ctrl.delete_alarm(slot)


def calendar_clock(now: datetime) -> tuple[bytes, bytes]:
    """The app formats a negative raw zone as eight hex digits, retaining length 0C."""
    offset = now.utcoffset()
    if offset is None:
        raise ValueError("Clock synchronization requires local time with a zone")
    if dst := now.dst():
        offset -= dst
    hours = int(offset.total_seconds() / 3600)
    zone = hours.to_bytes(4, "big", signed=True) if hours < 0 else bytes((hours,))
    return (
        codec.frame(codec.BED, 0x20, 12, 8, 2, 1, *int(now.timestamp()).to_bytes(4, "big"), *zone),
        codec.calendar(now, build=codec.record_20_len),
    )


async def _shortcut(controller: BedController, *, source: int) -> None:
    await require_controller(controller, DoctorSleepController).voice_queue(source)


async def _step(controller: BedController, *, zone: str, delta: int) -> None:
    await require_controller(controller, DoctorSleepController).change_intensity(zone, delta)


async def _confirmed(
    controller: BedController, *, target: tuple[str, str, int], code: int, slot: int | None = None
) -> None:
    ctrl = require_controller(controller, DoctorSleepController)
    if ctrl._confirmation_target != target:
        raise failed("bed_changed")
    if slot is not None:
        pair = ctrl._memory_slots().get(slot)
        if not pair or not pair[1] or pair[1].code != code:
            raise failed("bed_changed")
    await ctrl.confirmed_key(code)


async def _reject(_controller: BedController) -> None:
    raise invalid("button_confirmation_required")


class DoctorSleepController(SelectedSurfaceController):
    """Only the current address, selected layout and live page authorize writes."""

    app_key = app.APP
    button_prefix = app.APP
    waist_mattress = True
    subscribe_all_matches = True
    weekly_models = app.WEEKLY
    _alarm_positions = {
        **_ALARM_POSITIONS,
        "head_up": "head_up",
        "zero_g_2": "zero_g_2",
        "head_massage_down": "head_massage_intensity_down",
    }
    _alarm_options = {**wire.ALARM_OPTIONS, 0x6B: "zero_g_2", 0x3D: "head_up"}
    _alarm_option_codes = {name: code for code, name in _alarm_options.items()}

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, variant: str, name: str | None = None
    ) -> None:
        super().__init__(coordinator, variant=variant, name=name)
        self._classifier = Classifier(accessory=False)
        self._classifier.report_waist_off = True
        self._transmit_mode = 0
        self._reserved: set[int] = set()
        self._ready_generation: int | None = None
        self._clock_pending = False
        self._page_revision = 0
        self._intensity_revision = 0

    def _waist_initial_values(self, frame: str) -> dict[str, object]:
        return wire.parse_waist_init(frame)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        # The app gives ranges and progress values without an independent unit.
        return tuple(
            replace(spec, native_unit_of_measurement=None)
            if spec.key in ANGLE_KEYS.values()
            else spec
            for spec in super().controller_number_specs
        )

    async def _held(self, control: Control, duration_ms: int | None = None) -> None:
        # A tap of the two KEEP flat keys sends once. Only a deliberate long
        # hold crosses the three-second refresh boundary.
        if control.keep_ms == 3000 and duration_ms is None:
            duration_ms = 100
        await super()._held(control, duration_ms)

    def _follows_moves(self) -> bool:
        return False

    def _startup_frames(self, version: str) -> tuple[tuple[bytes, ...], float]:
        return (wire.INIT_VER1, 0.4) if version == "0001" else (wire.INIT_VER0, 0.3)

    def _send_probe(self, frame: bytes) -> bool:
        return True

    def validate_query(self, frame: bytes) -> None:
        frames, _ = self._startup_frames(self._version)
        if frame != wire.TX_VERSION and frame not in frames:
            raise invalid("option_unavailable")

    def _calendar_page(self) -> bool:
        return bool(
            self.model
            and self.route == "L"
            and self.model.model_id.removesuffix("_plain") in self.weekly_models
        )

    def _reset_mode(self) -> None:
        self._transmit_mode = 0
        self._legacy_command_mode = None
        if self._legacy_command_modes:
            self.forward_controller_state_update(
                LEGACY_COMMAND_MODE, next(iter(self._legacy_command_modes))
            )

    def _clear_session(self) -> None:
        self._ready_generation = None
        self._version, self._call_page = "0000", False
        self._reset_mode()
        self._dev = {}
        self._detection = self._waist = self._clock_pending = False
        self._calendar_records.clear()
        self._calendar_alarms.clear()
        self._reserved.clear()
        self._page_revision += 1
        self._classifier.buffer, self._classifier.rx_type = "", "NONE"
        self._intensity = {"head": 0, "foot": 0}
        self._intensity_revision += 1

    async def async_discover_capabilities(self) -> None:
        self._clear_session()
        await super().async_discover_capabilities()
        # The SDK's second subscription pass includes indications on writable
        # characteristics. Bleak owns the descriptors and needs one enable per handle.
        for service in self.client.services if self.client else ():
            if self._write_char in service.characteristics:
                for char in service.characteristics:
                    if {"notify", "indicate"}.intersection(
                        char.properties
                    ) and char not in self._notify_chars:
                        self._notify_chars.append(char)
                break

    async def _run_session_setup(self) -> None:
        self._clear_session()
        generation = self._session_generation
        await super()._run_session_setup()
        self._ready_generation = generation

    def _calendar_clock(self) -> tuple[bytes, bytes]:
        return calendar_clock(dt_util.now())

    async def _finish_setup(self) -> None:
        if self._calendar_page():
            await self._write_query(codec.record_20_len(5, 1, 0, (0,)))
            for frame in self._calendar_clock():
                await asyncio.sleep(0.2)
                await self._write_query(frame)
        elif self._clock_pending and self._alarm_page():
            await self._send_clock()
        self._clock_pending = False

    def on_disconnect(self) -> None:
        super().on_disconnect()
        # The coordinator retains this controller for offline preflight. A new
        # link clears its gates before probing and must earn them again.
        self._reset_mode()

    def _check(self, owner: Owner, *, cleanup: bool = False) -> None:
        super()._check(owner, cleanup=cleanup)
        if not cleanup and (
            owner.entry is not self._notification_entry
            or owner.entry_data != self._notification_data
            or not self._preparing
            and owner.route != self.route
        ):
            raise failed("bed_changed")

    def _validate_submission(self, frame: bytes) -> None:
        if frame[1] in (0x13, 0x14) and self.route == "C" and not self._alarm_page():
            raise failed("bed_changed")
        if self._preparing:
            return
        if frame.startswith(b"\x5e\x03") and not self._waist:
            raise failed("bed_changed")
        if frame[1] in (5, 6) and not self._alarm_page():
            raise failed("bed_changed")
        if frame[1] in (0x0B, 0x0C) and not self._light_page():
            raise failed("bed_changed")
        if frame[1] in wire.AROMA_FUNCTIONS and frame[0] == codec.BED and not self._aroma_page():
            raise failed("bed_changed")
        if frame[1] == 0x88 and frame[2] == 0xC2 and not self._detection_page():
            raise failed("bed_changed")

    @property
    def persisted_app_state_key(self) -> str | None:
        return None

    def _legacy_command_mode_table(self, model_id: str) -> Mapping[str, int]:
        return {
            name.lower(): index for index, name in enumerate(self._mode_groups.get("SINGLE", ()))
        }

    def validate_transmit_mode(self, option: str) -> None:
        self._check(self._owner())
        if (
            self._ready_generation != self._session_generation
            or self.route != "L"
            or option not in {str(mode) for mode in self._legacy_command_modes.values()}
        ):
            raise invalid("option_unavailable")

    def set_transmit_mode(self, option: str) -> None:
        self.validate_transmit_mode(option)
        self._transmit_mode = int(option)
        self._legacy_command_mode = tuple(self._legacy_command_modes)[self._transmit_mode]
        self.forward_controller_state_update(LEGACY_COMMAND_MODE, self._legacy_command_mode)

    def _select_legacy_command_mode(self, option: str) -> None:
        if option not in self._legacy_command_modes:
            raise invalid("option_unavailable")
        self.set_transmit_mode(str(self._legacy_command_modes[option]))

    @property
    def motor_mode_options(self) -> tuple[str, ...]:
        return (
            tuple(mode.lower() for mode in self._features.motor_modes)
            if self.route == "C" and self._features
            else ()
        )

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        slot = self._memory_slots().get(memory_num)
        if not slot or not slot[1]:
            raise invalid("option_unavailable")
        await self.confirmed_key(slot[1].code)

    def validate_control(self, code: int, *, remote_long: bool = False) -> Control:
        control = super().validate_control(code, remote_long=remote_long)
        if control.kind == "save" or code == FACTORY_RESET_CODE:
            raise invalid("button_confirmation_required")
        return control

    async def confirmed_key(self, code: int) -> None:
        control = super().validate_control(code)
        if control.kind != "save" and code != FACTORY_RESET_CODE:
            raise invalid("option_unavailable")
        with self._operation():
            await RichmatMHAppController.tap(self, code)

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return frozenset(f"program_memory_{slot}" for slot in self._memory_slots())

    @property
    def _confirmation_target(self) -> tuple[str, str, int]:
        return self.model.model_id if self.model else "", self.route, self._transmit_mode

    def _delete_action(self, slot: int) -> MotorCommandCallable:
        return partial(_delete, slot=slot, bed=self._calendar_alarms.get(slot, {}).get("bed"))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec | None] = []
        for slot, (_, save) in self._memory_slots().items():
            if save:
                specs.append(
                    save_button(
                        f"program_memory_{slot}",
                        f"Save memory {slot}",
                        _reject,
                        confirmed_press_fn=partial(
                            _confirmed, target=self._confirmation_target, slot=slot, code=save.code
                        ),
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        combine_sides=False,
                        key_code=save.code,
                    )
                )
        guarded = {
            f"richmat_mh_{c.code:02x}": c.code
            for c in self._controls()
            if c.kind == "save" or c.code == FACTORY_RESET_CODE
        }
        for spec in super().controller_button_specs:
            code = guarded.get(spec.key)
            if code is not None or spec.requires_confirmation and not spec.enforce_confirmation:
                spec = replace(
                    spec,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                    press_fn=_reject,
                    confirmed_press_fn=partial(
                        _confirmed, target=self._confirmation_target, code=code
                    )
                    if code is not None
                    else spec.press_fn,
                    hold=None,
                    combine_sides=False,
                )
            specs.append(spec)
        for source in self._speech:
            move = source in _ARROWS
            specs.append(
                catalog_button(
                    f"doctor_sleep_shortcut_{source:02x}",
                    f"{_SHORTCUTS[source]} shortcut",
                    partial(_shortcut, source=source),
                    kind=Kind.MOTOR if move else Kind.EXTRA,
                    enabled=False,
                    invalidates_position=move,
                    hold=ControllerHoldSpec(f"shortcut_{source:02x}") if move else None,
                )
            )
        for zone, _, _, _ in self._intensities():
            for direction, delta in (("Increase", 1), ("Decrease", -1)):
                specs.append(
                    catalog_button(
                        f"doctor_sleep_{zone}_{direction.lower()}",
                        f"{direction} {zone} massage",
                        partial(_step, zone=zone, delta=delta),
                        kind=Kind.MASSAGE,
                    )
                )
        return unique_buttons(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            replace(spec, options=app.WAIST_MODES) if spec.key == WAIST_MODE_KEY else spec
            for spec in super().controller_select_specs
        )

    async def set_waist_mode(self, option: str) -> None:
        if option not in app.WAIST_MODES:
            raise invalid("option_unavailable")
        await super().set_waist_mode(option)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (
            *super().held_control_options,
            *(f"shortcut_{s:02x}" for s in self._speech if s in _ARROWS),
        )

    def validate_voice(self, source: int) -> Control:
        if source not in self._speech:
            raise invalid("option_unavailable")
        return Control(
            "S",
            "press",
            "motor_btn",
            "shortcut",
            _SHORTCUTS[source],
            self._speech[source],
            self.voice_refresh_ms if source in _ARROWS else 0,
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if not control.startswith("shortcut_"):
            return await super().hold_control(control, duration_ms)
        self.validate_hold_control(control, duration_ms)
        await self._held(self.validate_voice(int(control[9:], 16)), duration_ms)

    async def voice_queue(self, source: int) -> None:
        with self._operation():
            await super().voice_queue(source)

    async def change_intensity(self, zone: str, delta: int) -> None:
        await self._intensity_write(zone, None, delta)

    async def write_massage_intensity(self, zone: str, value: int) -> None:
        await self._intensity_write(zone, value, 0)

    def _intensity_frame(self, zone: str, level: int) -> bytes:
        levels = {**self._intensity, zone: level}
        return wire.massage_intensity_frame(levels["head"], levels["foot"])

    async def _intensity_write(self, zone: str, value: int | None, delta: int) -> None:
        if (
            not any(row[0] == zone for row in self._intensities())
            or value is not None
            and not 0 <= value <= 7
        ):
            raise invalid("option_unavailable")
        with self._operation():
            if value is not None:
                await asyncio.sleep(0.1)
            revision = self._intensity_revision
            selected = value if value is not None else min(7, max(0, self._intensity[zone] + delta))

            def packet() -> bytes:
                return self._intensity_frame(zone, selected)

            with self.sent_state(
                INTENSITY_KEYS[zone](selected),
                is_current=lambda: revision == self._intensity_revision,
            ):
                await self._dispatch(packet(), factory=packet)
            if revision == self._intensity_revision:
                self._intensity[zone] = selected

    def _apply(self, event: wire.Event) -> None:
        if event.kind == "version" and self._pending is None:
            self._version = event.data
            return
        if event.kind == "waist_init":
            self._waist = True
        if event.kind == "waist_off":
            if self._pending:
                self._pending.waist = False
            self._waist = False
            self._persist_snapshot()
            return
        if event.kind == "massage":
            self._intensity_revision += 1
        if event.kind == "alarm":
            if not self._alarm_page() or self.route == "L" and self._version == "0001":
                return
            for slot in range(1, 4 if self.route == "C" else 2):
                for action, status in ((1, "set"), (2, "cancelled")):
                    if event.data == codec.frame(codec.BED, 7, slot, action).hex():
                        self.forward_controller_state_update(ALARM_STATUS_KEY, status)
            return
        if event.kind == "calendar":
            if not self._calendar_page() or not 1 <= int(event.data[12:14], 16) <= 7:
                return
            if event.data[6:12] in ("050102", "050103"):
                self._reserved.add(int(event.data[12:14]))
        super()._apply(event)

    def _apply_init(self, rx: str) -> None:
        super()._apply_init(rx)
        if self._pending:
            self._dev = self._pending.dev
        self._page_revision += 1
        self._clock_pending = self.route == "C" and self._alarm_page()
        if self._clock_pending and not self._pending and self._active_notify_chars:
            revision, owner = self._page_revision, self._owner()

            def current() -> bool:
                return (
                    self._page_revision == revision
                    and self._owner_client is owner.client
                    and self.route == "C"
                    and self._alarm_page()
                )

            async def sync(controller: BedController) -> None:
                if controller is self and current():
                    self._check(owner)
                    await self.sync_clock()

            async def hydrate() -> None:
                await asyncio.sleep(0.6)
                if current():
                    await self._coordinator.async_execute_controller_command(
                        sync,
                        cancel_running=False,
                        expected_stop_epoch=owner.stop_epoch,
                        admit_if=current,
                    )

            task = self._coordinator.hass.async_create_task(hydrate())
            self._delayed_consumers.add(task)
            task.add_done_callback(self._delayed_consumers.discard)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            spec for spec in super().controller_state_sensor_specs if spec.key != LAST_REPLY
        )

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = super().alarm_capability
        if capability is None or not self._calendar_page():
            return capability
        single = self._countdown_capability()
        return replace(
            capability,
            slots=7,
            allows_slot_overwrite=True,
            wake_actions=("none", *capability.wake_actions),
            massage=bool(single and single.massage),
            massage_zones=single.massage_zones if single else (),
            requires_wake_action=False,
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = super().controller_switch_specs
        if not self._calendar_page():
            return specs
        return specs + tuple(
            ControllerSwitchSpec(
                key,
                key,
                partial(_toggle, slot=slot, bed=self._calendar_alarms.get(slot, {}).get("bed")),
                key,
                icon="mdi:alarm",
                cancel_running=False,
                capture_set_fn=True,
                available_fn=lambda controller, number=slot: (
                    isinstance(controller, DoctorSleepController)
                    and controller._calendar_page()
                    and number in controller._calendar_alarms
                ),
            )
            for slot, key in _SLOTS.items()
            if slot in self._known_calendar_slots
        )

    def _publish_calendar_alarms(self) -> None:
        super()._publish_calendar_alarms()
        for slot, key in _SLOTS.items():
            if slot in self._known_calendar_slots:
                row = self._calendar_alarms.get(slot)
                self.forward_controller_state_update(key, bool(row["week"] & 1) if row else None)

    def _withdraw_calendar_slot(self, slot: int) -> None:
        self._reserved.discard(slot)
        super()._withdraw_calendar_slot(slot)

    def _clear_records(self) -> None:
        self._calendar_records.clear()
        self._calendar_rows.clear()
        self._calendar_alarms.clear()
        self._publish_calendar_alarms()

    async def refresh_alarms(self) -> None:
        with self._operation():
            if not self._calendar_page():
                raise invalid("option_unavailable")
            self._clear_records()
            await super().refresh_alarms()

    async def _write_query(self, frame: bytes) -> None:
        if frame == codec.record_20_len(5, 1, 0, (0,)):
            self._clear_records()
        await super()._write_query(frame)

    async def toggle_alarm(self, slot: int, on: bool) -> None:
        if not self._calendar_page():
            raise invalid("option_unavailable")
        row = self._calendar_row(slot)
        mask = (row["week"] & 0xFE) | int(on)

        def packet() -> bytes:
            if self._calendar_row(slot) != row:
                raise failed("bed_changed")
            return codec.record_20_len(
                5, 1, 1, (slot, row["bed"], row["hour"], row["minute"], row["mode"], mask)
            )

        with (
            self._operation(),
            self.sent_state(
                _SLOTS[slot](on), is_current=lambda: self._calendar_alarms.get(slot) is row
            ),
        ):
            await self._dispatch(packet(), factory=packet)
            row["week"] = mask

    def _countdown(self, alarm: AlarmRequest) -> bool:
        # The ordinary page is available alongside weekly schedules only on an
        # alarm reply. A slot, weekday or explicit add selects the schedule.
        return self._alarm_page() and not (
            alarm.slot_provided or alarm.weekdays or alarm.confirm_slot_overwrite
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.mattress_side is not None:
            if not self._waist or alarm.slot_provided or alarm.confirm_slot_overwrite:
                raise invalid("option_unavailable")
            return RichmatMhController.validate_alarm(self, alarm)
        if not self._calendar_page() or self._countdown(alarm):
            if alarm.slot_provided and not self._multi_alarm() and alarm.slot != 1:
                raise invalid("option_unavailable")
            if alarm.confirm_slot_overwrite or alarm.record_identity not in (None, (0, 0)):
                raise invalid("option_unavailable")
            return RichmatMhController.validate_alarm(self, alarm)
        if (
            not 1 <= alarm.slot <= 7
            or not alarm.enabled
            and (not alarm.slot_provided or alarm.confirm_slot_overwrite)
        ):
            raise invalid("option_unavailable")
        if alarm.enabled and alarm.wake_action == "none":
            raise invalid("alarm_wake_action_required", device_name=self._coordinator.name)
        super().validate_alarm(alarm)

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if not self._calendar_page() or alarm.mattress_side is not None:
            return None
        if self._countdown(alarm):
            return 0, 0
        taken = self._reserved | {key[0] for key in self._calendar_records}
        slot = (
            alarm.slot
            if alarm.slot_provided
            else next((i for i in range(1, 8) if i not in taken), None)
        )
        if slot is None:
            raise invalid("richmat_repeat_alarm_full")
        if slot in self._calendar_alarms:
            return slot, self._calendar_alarms[slot]["bed"]
        # A list has no terminator. An absent reply alone cannot authorize a
        # write into a possibly occupied slot. Never replace an ambiguous row.
        if (
            slot not in taken
            and len(self._calendar_records) < 7
            and alarm.enabled
            and alarm.confirm_slot_overwrite
        ):
            return slot, -1
        return None

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if not self._calendar_page() or alarm.mattress_side is not None or self._countdown(alarm):
            return
        if self.alarm_record_identity(alarm) is None:
            with self._operation():
                await self._read_calendar_slot(alarm)
        if (
            alarm.record_identity is not None
            and self.alarm_record_identity(alarm) != alarm.record_identity
        ):
            raise failed("bed_changed")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        with self._operation():
            if (
                not self._calendar_page()
                or alarm.mattress_side is not None
                or self._countdown(alarm)
            ):
                return await RichmatMhController.configure_alarm(self, alarm)
            identity = alarm.record_identity or self.alarm_record_identity(alarm)
            if identity is None:
                raise invalid("alarm_refresh_needed")
            slot, bed = identity
            if self.alarm_record_identity(alarm) != identity:
                raise failed("bed_changed")
            if not alarm.enabled:
                await self.toggle_alarm(slot, False)
                return

            def packet() -> bytes:
                if self.alarm_record_identity(alarm) != identity:
                    raise failed("bed_changed")
                action = self._alarm_option_codes[self._alarm_positions[alarm.wake_action]]
                mask = 1 | sum(128 >> day for day in alarm.weekdays)
                return codec.record_20_len(
                    5, 1, 1, (slot, max(0, bed), alarm.hour, alarm.minute, action, mask)
                )

            await self._dispatch(packet(), factory=packet)
            self._reserved.add(slot)
            await asyncio.sleep(0.3)
            await self._write_query(codec.record_20_len(5, 1, 0, (0,)))

    async def sync_clock(self) -> None:
        if not self._calendar_page():
            return await super().sync_clock()
        with self._operation():
            await self._write_sequence(self._calendar_clock(), 0.2)
