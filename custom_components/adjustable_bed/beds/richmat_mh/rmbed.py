"""RMBed and RMSmart Bed: one numbered layout and the pages its receiver's replies open."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...codec import richmat as codec
from ...errors import invalid
from ...profiles import rmbed
from ..base import BedController, require_controller
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, ControllerNumberSpec, ControllerSelectSpec
from ..ruf_richmat.controller import MUSIC_QUERY, VER2, RufRichmatController
from ..ruf_richmat.protocol import NORMAL_SETTINGS, calendar_clock
from . import protocol as wire
from .app_catalog import details
from .app_controller import RichmatMHAppController
from .controller import (
    ANGLE_KEYS,
    LEGACY_COMMAND_MODE,
    VER0,
    VER1,
    Control,
    Features,
    RichmatMhController,
)
from .doctor_sleep import DoctorSleepController
from .selected import Classifier, Owner

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

# Alarm choices named as these layouts show them: three label the second zero
# gravity key Yoga, one starts its alarm mode with memory 5's save key and one runs
# the joint massage key.
_ALARM_OPTIONS: Final = {
    **wire.ALARM_OPTIONS,
    0x34: "head_foot_massage",
    0x3D: "head_up",
    0x6B: "yoga",
    0xF5: "alarm_mode_1",
}
_MATTRESS_SETTINGS: Final = {
    **NORMAL_SETTINGS,
    "mode": (5, {**NORMAL_SETTINGS["mode"][1], "lumbar": 5}),
}


class RMBedClassifier(Classifier):
    """Cut the version 2 records by their own length; the rest is one notification each."""

    def __init__(self) -> None:
        super().__init__()
        self.extended_versions = True
        self.report_waist_off = True

    def feed(self, data: bytes) -> list[wire.Event]:
        if len(self.buffer) > wire.BUFFER_RESET_LEN and data[:1] in (b"\x6e", b"\x5e"):
            self.buffer = ""
        pending = bytes.fromhex(self.buffer) + data
        if pending[:2] != b"\x6e\x20":
            return super().feed(data)
        events: list[wire.Event] = []
        while pending[:2] == b"\x6e\x20" and len(pending) >= 3:
            size = pending[2]
            if size < 8:
                pending = b""
                break
            if len(pending) < size:
                break
            frame, pending = pending[:size], pending[size:]
            if codec.is_valid(frame):
                kind = "calendar" if frame[3:5] == b"\x05\x01" and size >= 13 else "extended"
                events.append(wire.Event(kind, frame.hex()))
        self.buffer = pending.hex()
        return events


async def _reset_pillow(controller: BedController, *, side: int) -> None:
    await require_controller(controller, RMBedController).reset_mattress_pillow(side)


class RMBedController(DoctorSleepController):
    """A selected layout of either build. The bed's version and replies open its pages."""

    button_prefix = "rmbed"
    weekly_models = rmbed.WEEKLY
    voice_refresh_ms = rmbed.HOLD_REFRESH_MS
    tap_release_s = rmbed.TAP_RELEASE_S
    init_delay_s = rmbed.INIT_DELAY_S
    lists_late_version = True
    normal_requires_legacy_version = True
    _alarm_options = _ALARM_OPTIONS
    _alarm_positions = {
        action: option
        for action, option in DoctorSleepController._alarm_positions.items()
        if option in _ALARM_OPTIONS.values()
    }

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        app: str,
        variant: str,
        name: str | None = None,
    ) -> None:
        self.app_key = app
        super().__init__(coordinator, variant=variant, name=name)
        self._classifier = RMBedClassifier()
        surface = details(app, self.model.model_id) if self.model else None
        self._extended_features = surface.extended if surface else None
        self._extended_speech = dict(surface.extended_speech) if surface else {}
        alarm = self.model.features.alarm if self.model else ()
        # One layout never lists two codes for the same action.
        self._alarm_option_codes = {
            **{option: code for code, option in _ALARM_OPTIONS.items()},
            **{_ALARM_OPTIONS[code]: code for code in alarm},
        }
        self._normal_selected = (
            app == rmbed.RMBED
            and self.model is not None
            and self.model.model_id == rmbed.AIR_MATTRESS
        )
        self._normal_ready = self._normal_selected and bool(
            self._stored_snapshot.get("normal_ready")
        )

    # ------------------------------------------------------------------- pages

    @property
    def route(self) -> str:
        """``C`` once a feature answer has opened the pages of the bed's version.

        Version 1 then drops every page a layout has no feedback form of. On
        version 2 the app only does so when that answer comes late, so a layout
        without a feedback form keeps its keys here.
        """
        session = self._pending
        version = session.version if session else self._version
        if version == VER0 or not (session.call_page if session else self._call_page):
            return "L"
        if version == VER1:
            return "C"
        return "C" if self.model and (self.model.features.call or self._extended_features) else "L"

    @property
    def _extended_page(self) -> bool:
        version = self._pending.version if self._pending else self._version
        return version == VER2 and self.route == "C" and self._extended_features is not None

    @property
    def _features(self) -> Features | None:
        return self._extended_features if self._extended_page else super()._features

    def _controls(self) -> tuple[Control, ...]:
        if not self._extended_page:
            return super()._controls()
        return tuple(c for c in self.model.controls if c.route == "D") if self.model else ()

    @property
    def _speech(self) -> dict[int, int]:
        return self._extended_speech if self._extended_page else self._legacy_speech

    @_speech.setter
    def _speech(self, value: dict[int, int]) -> None:
        self._legacy_speech = value

    def _alarm_page(self) -> bool:
        # The weekly schedule replaces the one-shot alarm.
        return not self._calendar_page() and super()._alarm_page()

    def _startup_frames(self, version: str) -> tuple[tuple[bytes, ...], float]:
        if version == VER2:
            return wire.INIT_VER2, 0.3
        frames, interval = super()._startup_frames(version)
        return (*frames, MUSIC_QUERY), interval

    def _forget_air_mattress(self) -> None:
        self._normal_ready = False
        self._normal_values.clear()

    def _clear_session(self) -> None:
        super()._clear_session()
        self._forget_air_mattress()

    def on_disconnect(self) -> None:
        # Kept for offline checks like the other pages; a new link must earn it again.
        ready = self._normal_ready
        super().on_disconnect()
        self._normal_ready = ready

    async def async_discover_capabilities(self) -> None:
        self._clear_session()
        # Only notifiers that cannot be written are subscribed.
        await RichmatMHAppController.async_discover_capabilities(self)

    @property
    def _write_with_response(self) -> bool:
        # No write type is set, so Android's own default applies.
        return (
            self._write_char is None
            or "write-without-response" not in self._write_char.properties
        )

    # -------------------------------------------------------------------- mode

    def _legacy_command_mode_table(self, model_id: str) -> Mapping[str, int]:
        # BGRN sends its sides the other way around; the app still opens on Left.
        return dict(sorted(super()._legacy_command_mode_table(model_id).items()))

    @property
    def _legacy_mode(self) -> int:
        if self.route != "L" or self.model is None:
            return 0
        modes = self._legacy_command_mode_table(self.model.model_id)
        # A paired side has no picker, so it uses the mode the app opens with.
        option = self._legacy_command_mode if self._legacy_command_modes else None
        return modes.get(option or next(iter(modes), ""), 0)

    def _owner(self) -> Owner:
        return replace(super()._owner(), mode=self._legacy_mode)

    @property
    def _confirmation_target(self) -> tuple[str, str, int]:
        return self.model.model_id if self.model else "", self.route, self._legacy_mode

    # Each frame carries the side or mode, and the bed keeps none. The app goes
    # back to the first one on every connection; Home Assistant releases the link
    # between commands, so the select keeps the choice it shows.
    def _reset_mode(self) -> None:
        """Keep the choice."""

    @property
    def persisted_app_state_key(self) -> str | None:
        return self.model.model_id if self.model and self._legacy_command_modes else None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        super().restore_persisted_app_state(state)
        self.forward_controller_state_update(
            LEGACY_COMMAND_MODE,
            self._legacy_command_mode or next(iter(self._legacy_command_modes), None),
        )

    def _select_legacy_command_mode(self, option: str) -> None:
        RichmatMhController._select_legacy_command_mode(self, option)

    def validate_transmit_mode(self, option: str) -> None:
        if self.route != "L" or option not in map(str, self._legacy_command_modes.values()):
            raise invalid("option_unavailable")

    def set_transmit_mode(self, option: str) -> None:
        self.validate_transmit_mode(option)
        modes = self._legacy_command_modes
        self._select_legacy_command_mode(next(n for n, mode in modes.items() if str(mode) == option))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return tuple(
            replace(spec, translation_key="rmbed_control_mode")
            if spec.key == LEGACY_COMMAND_MODE
            else spec
            for spec in super().controller_select_specs
        )

    # ------------------------------------------------------- degrees and levels

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        # This app's motor frames and replies state degrees.
        return tuple(
            replace(spec, native_unit_of_measurement="°")
            if spec.key in ANGLE_KEYS.values()
            else spec
            for spec in super().controller_number_specs
        )

    def _angles(self) -> tuple[tuple[int, str, int, int, int], ...]:
        angles = super()._angles()
        if not self._extended_page:
            return angles
        # The bed reports its own limits; the saved ones shape the sliders until it does.
        saved = self._stored_snapshot.get("angle_max")
        limits = dict(saved) if isinstance(saved, dict) else {}
        limits |= {str(bits): high for bits, (_, high) in self._ranges.items()}
        return tuple(
            (bits, name, low, limit if type(limit) is int and limit > low else high, offset)
            for bits, name, low, high, offset in angles
            for limit in (limits.get(str(bits)),)
        )

    def capability_snapshot(self) -> dict[str, object] | None:
        snapshot = super().capability_snapshot()
        if snapshot is not None and self._extended_page:
            snapshot["angle_max"] = {str(bits): high for bits, _, _, high, _ in self._angles()}
        return snapshot

    def _follows_moves(self) -> bool:
        return RichmatMhController._follows_moves(self)

    def _angle_queries(self) -> tuple[tuple[bytes, ...], float]:
        if self._extended_page:
            return (wire.EXTENDED_ANGLE_QUERY,), 0.3
        return wire.TX_MOTOR_ANGLES, 0.4

    async def _ask_move_feedback(self) -> None:
        try:
            await RichmatMhController._ask_move_feedback(self)
        except HomeAssistantError as err:
            # The link was replaced after the move went out, which is no failure.
            raise ConnectionError("The bed connection changed") from err

    async def set_angle(self, bits: int, angle: int) -> None:
        spec = next((x for x in self._angles() if x[0] == bits), None)
        if spec is None or not spec[2] <= angle <= spec[3]:
            raise invalid("option_unavailable")
        frame = (
            codec.record_20_len(1, 3, 1, (bits, 0, angle))
            if self._extended_page
            else wire.angle_frame(bits, angle)
        )
        with self._operation():
            await asyncio.sleep(wire.ANGLE_SEND_DELAY_S)
            await self.write_command(frame)
        await self.follow_autonomous_move()

    def _intensity_frame(self, zone: str, level: int) -> bytes:
        if self._extended_page:
            return codec.record_20_len(2, 1, 1, (1 if zone == "head" else 2, level))
        return super()._intensity_frame(zone, level)

    # ----------------------------------------------------------------- replies

    def _apply(self, event: wire.Event) -> None:
        if event.kind == "version":
            # The air mattress page belongs to a bed that answers no version.
            self._forget_air_mattress()
            if self._pending is not None:
                self._pending.version = event.data
            else:
                super()._apply(event)
                self._persist_snapshot()
        elif event.kind == "extended":
            self._extended(bytes.fromhex(event.data))
        elif event.kind != "motor_angle" or not self._extended_page:
            # A short angle report numbers the motors for the version 1 sliders.
            super()._apply(event)

    def _extended(self, frame: bytes) -> None:
        version = self._pending.version if self._pending else self._version
        if frame[3] == 1 and frame[4] in (3, 5):
            # These number the motors for the version 2 sliders only.
            if version != VER2 or self._extended_features is None:
                return
        ranges = dict(self._ranges)
        super()._extended(frame)
        if self._ranges != ranges and self._pending is None:
            self._persist_snapshot()

    # ------------------------------------------------------------------ alarms

    def _calendar_clock(self) -> tuple[bytes, bytes]:
        # A negative zone is one signed byte here.
        return calendar_clock(dt_util.now())

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = super().alarm_capability
        if capability is None or not self._calendar_page():
            return capability
        return replace(
            capability,
            wake_actions=tuple(a for a in capability.wake_actions if a != "none"),
            requires_wake_action=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.mattress_side is None or not self._normal_ready:
            return super().validate_alarm(alarm)
        if alarm.slot_provided or alarm.confirm_slot_overwrite:
            raise invalid("option_unavailable")
        RufRichmatController.validate_alarm(self, alarm)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        if alarm.mattress_side is None or not self._normal_ready:
            return await super().configure_alarm(alarm)
        self.validate_alarm(alarm)
        with self._operation():
            await RufRichmatController.configure_alarm(self, alarm)

    # ------------------------------------------------------------ air mattress

    @property
    def normal_settings(self) -> dict[str, tuple[int, dict[str, int]]]:
        return _MATTRESS_SETTINGS

    async def reset_mattress_pillow(self, side: int) -> None:
        """Lower the leg pillow all the way: the app's Reset sends Down and no stop."""
        if not self._normal_ready:
            raise invalid("option_unavailable")
        await self.write_command(wire.mattress_frame(side, 6, 2))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec | None] = [*super().controller_button_specs]
        if self._normal_ready:
            specs += [
                catalog_button(
                    f"{self.button_prefix}_reset_{name}_pillow",
                    f"Reset {name} mattress pillow",
                    partial(_reset_pillow, side=side),
                    kind=Kind.EXTRA,
                )
                for side, name in ((1, "left"), (2, "right"))
            ]
        return unique_buttons(specs)

    def _validate_submission(self, frame: bytes) -> None:
        super()._validate_submission(frame)
        if not self._preparing and frame[0] == codec.MATTRESS and frame[1] in (1, 2):
            if not self._normal_ready:
                raise invalid("option_unavailable")
