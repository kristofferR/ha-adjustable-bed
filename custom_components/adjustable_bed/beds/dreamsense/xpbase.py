"""+XP BASE controls on the shared Richmat session and countdown transaction."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from time import monotonic
from typing import Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmRequest
from ...codec import richmat as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...command_target import admitted_command_target
from ...const import BED_TYPE_XPBASE, CONF_BED_TYPE, CONF_PROTOCOL_VARIANT, SIDE_RIGHT
from ...controller_state import StateKey
from ...errors import invalid
from ...profiles import xpbase as app
from ...state_keys import LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_RGB
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..catalog_buttons import catalog_button, unique_buttons
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec
from . import protocol
from .nordic_ergo import ALARM_CONFIRMATION, ALARM_SETTING, NordicErgoReceive, SingleAlarmController
from .transport import Session

_WHITE_KEY: Final = "xpbase_white"
STRIP_COLOR: Final = StateKey[str | None]("xpbase_strip_color")


class XPReceive(NordicErgoReceive):
    _strict_batch = True


class XPBaseController(SingleAlarmController):
    _selection_namespace = "xpbase_selection"
    sends_all_off = True
    _routes = app.ROUTES
    _menu_queries = app.PROBES
    _receive_type = XPReceive
    # Idle submissions drain immediately. The movement timer is independent.
    _pace_all_writes = False
    _color_after = 0.0
    _local_color = app.WHITE
    _saved_color = app.WHITE
    _seconds: int | None = None
    _saved_alarm: dict[str, str] | None = None

    @property
    def _io_timeout_s(self) -> float:
        return 15

    @property
    def _tick_ms(self) -> int:
        return app.TICK_MS

    @property
    def _probe_ms(self) -> int:
        return app.PROBE_MS

    @property
    def _expiry_ms(self) -> int:
        return app.EXPIRY_MS

    def _matches_product(self, product: str) -> bool:
        data = self._coordinator.entry.data
        return (
            data.get(CONF_BED_TYPE) == BED_TYPE_XPBASE
            and data.get(CONF_PROTOCOL_VARIANT) == product
        )

    @property
    def retain_live_controller_offline(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        # The app chooses the side of individual keys on one remote.
        return False

    @property
    def selected_command_target(self) -> str:
        return self._selection.side

    def _side(self) -> int:
        if self.command_side is not None:
            return super()._side()
        target = admitted_command_target(self._coordinator) or self.selected_command_target
        if target == SIDE_RIGHT and (not self.profile.side or self._live().single):
            raise invalid("dreamsense_side")
        return int(target == SIDE_RIGHT)

    async def _start_session(self, selected: Session) -> None:
        if selected.single and self.profile.side:
            self.select_side("left")
        await super()._start_session(selected)
        self._publish_alarm()

    def _feed(self, data: bytes) -> None:
        previous = self._gate("light")
        super()._feed(data)
        if not previous and self._gate("light"):
            self._publish_strip()

    async def _clock(self, *, own: bool = True) -> None:
        cancel = self._coordinator.cancel_command if own else None
        for frame in app.clock_frames(dt_util.now()):
            await self._send(frame, cancel, own=own)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset({1})

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def _has_light_close(self) -> bool:
        return False

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons: list[ControllerButtonSpec | None] = []
        for spec in super().controller_button_specs:
            if spec.key == "MemoryPosition1":
                continue  # Shared recall entity.
            if spec.key == "save_ControlBoxLock":
                buttons.append(
                    catalog_button(
                        "xpbase_lock_long",
                        "Bed lock (long press)",
                        spec.press_fn,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                    )
                )
            elif spec.key.startswith("save_") or spec.key == "ControlBoxLock":
                buttons.append(replace(
                    spec, requires_confirmation=True, enforce_confirmation=True, combine_confirmed=False,
                ))
            else:
                buttons.append(spec)
        if self._has_light:
            buttons.append(
                catalog_button(
                    _WHITE_KEY,
                    "Set strip light to white",
                    lambda c: require_controller(c, XPBaseController).light_settings(
                        color=app.WHITE
                    ),
                    cancel_movement=False,
                    scheduler_resource="configuration",
                )
            )
        return unique_buttons(buttons)

    def controller_button_available(self, key: str) -> bool:
        if key == _WHITE_KEY:
            return self._has_light and (self._session is None or self._session.notify is not None)
        return super().controller_button_available(key)

    @property
    def controller_number_specs(self) -> tuple[()]:
        return ()

    @property
    def supports_light_timer(self) -> bool:
        return self._has_light

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.DURATIONS) if self._has_light else []

    def _light_wire(self, seconds: int) -> tuple[int, str]:
        if type(seconds) is int:
            for label, value in app.DURATIONS.items():
                if seconds == value:
                    return seconds, label
        raise invalid("dreamsense_action")

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in app.DURATIONS:
            raise invalid("dreamsense_action")
        await self.light_settings(seconds=app.DURATIONS[timer_option])

    async def light_settings(
        self, *, color: tuple[int, int, int] | None = None, seconds: int | None = None
    ) -> None:
        self.validate_light(color, seconds)
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        requested = context.admitted_monotonic if context else monotonic()
        with self._transaction():
            await self._wait_for_menu("light")
            if color is not None:
                self._local_color = color
                if requested >= self._color_after:
                    self._color_after = requested + app.COLOR_GATE_S
                    with self.sent_state(UNDER_BED_LIGHTS_RGB(color)):
                        if await self._send(codec.rgb(*color), cancel):
                            self._live()
                            self._saved_color = color
                            self._publish_color()
                elif seconds is None:
                    note_frame_skipped()
            if seconds is not None:
                await self._wait(app.DURATION_DELAY_MS, cancel)
                with self.sent_state(LIGHT_TIMER_OPTION(self._light_wire(seconds)[1])):
                    if await self._send(protocol.light_seconds(seconds), cancel):
                        self._live()
                        self._seconds = seconds
                        # A duration save includes even a locally throttled colour.
                        self._saved_color = self._local_color
                        self._publish_color()

    @property
    def _duration(self) -> int:
        return (
            self._seconds
            if self._seconds is not None
            else app.PROFILES[self.profile.product].default_seconds
        )

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {
            "color": list(self._saved_color),
            "seconds": self._duration,
            "alarm": self._saved_alarm,
        }

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        seconds = state.get("seconds")
        self._seconds = (
            seconds if type(seconds) is int and seconds in app.DURATIONS.values() else None
        )
        color = state.get("color")
        self._saved_color = self._local_color = app.WHITE
        if (
            isinstance(color, list)
            and len(color) == 3
            and all(type(c) is int and 0 <= c <= 255 for c in color)
        ):
            self._saved_color = self._local_color = (color[0], color[1], color[2])
        self._saved_alarm = None
        saved = state.get("alarm")
        capability = self.alarm_capability
        if (
            capability
            and isinstance(saved, dict)
            and saved.get("wake_action") in capability.wake_actions
        ):
            stamp = saved.get("selected_at")
            if isinstance(stamp, str) and (date := dt_util.parse_datetime(stamp)) and date.tzinfo:
                self._saved_alarm = {
                    "selected_at": stamp,
                    "time": dt_util.as_local(date).strftime("%H:%M"),
                    "wake_action": saved["wake_action"],
                }
        self._publish_alarm()
        if self._has_light:
            self._publish_strip()

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        specs = tuple(
            replace(spec, translation_key="xpbase_alarm_confirmation")
            for spec in super().controller_state_sensor_specs
        )
        if self._has_light:
            specs += (
                ControllerStateSensorSpec(STRIP_COLOR, STRIP_COLOR, STRIP_COLOR, "mdi:palette"),
            )
        return specs

    def _publish_color(self) -> None:
        self.forward_controller_state_updates(
            STRIP_COLOR("#" + bytes(self._saved_color).hex().upper())
        )

    def _publish_strip(self) -> None:
        self._publish_color()
        self.forward_controller_state_updates(
            LIGHT_TIMER_OPTION(self._light_wire(self._duration)[1])
        )

    def _publish_alarm(self) -> None:
        # A saved selection is never permission to write it back.
        if self._saved_alarm:
            self.forward_controller_state_updates(
                ALARM_CONFIRMATION("saved"), ALARM_SETTING(self._saved_alarm)
            )

    def _alarm_changed(self, alarm: AlarmRequest | None, setting: dict[str, str] | None) -> None:
        # Keep the last acknowledged change during submission and disconnection.
        if alarm is None:
            return
        if setting is not None:
            selected = alarm.reference_time.replace(
                hour=alarm.hour, minute=alarm.minute, second=0, microsecond=0
            )
            setting["selected_at"] = selected.isoformat()
        self._saved_alarm = setting
        super()._alarm_changed(alarm, setting)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._color_after = 0.0
        self._local_color = self._saved_color


async def build_controller(ctx: BuildContext) -> BedController:
    if (product := app.PROFILES.get(ctx.variant)) is None:
        raise invalid("xpbase_product")
    return XPBaseController(
        ctx.coordinator,
        product=product,
        capability_snapshot=ctx.stored_capabilities(BED_TYPE_XPBASE),
    )
