"""Purely Sleep's selected product on a physical Richmat session."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_CONTROLLED_SIDE
from ...codec import richmat as codec
from ...command_scheduler import (
    admit_frame,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...command_target import admitted_command_target
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import purely_sleep as app
from ...profiles.richmat import Button
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import LIGHT_TIMER_OPTION, MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_RGB
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from .atlas_lift import RichmatSessionController, _Link

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)
VERSION: Final = StateKey[int | None]("purely_sleep_protocol_version")
CLOCK: Final = StateKey[bool | None]("purely_sleep_clock_available")
LIGHT: Final = StateKey[bool | None]("purely_sleep_light_available")
DETECTION: Final = StateKey[bool | None]("purely_sleep_detection_available")
SIDE: Final = StateKey[str | None]("purely_sleep_side")
_CAPABILITY_REPLIES: Final = {
    b"\x6e\x09\x01\x00\x78": CLOCK,
    b"\x6e\x0e\x00\x03\x7f": LIGHT,
    b"\x6e\x90\xc1\x01\xc0": DETECTION,
}
_AXES: Final[tuple[tuple[str, Button, Button], ...]] = (
    ("back", "head_up", "head_down"),
    ("legs", "feet_up", "feet_down"),
    ("lumbar", "lumbar_up", "lumbar_down"),
    ("pillow", "pillow_up", "pillow_down"),
    ("both", "head_feet_up", "head_feet_down"),
)


async def _save(controller: BedController, code: int) -> None:
    selected = require_controller(controller, PurelySleepController)
    await selected.write_command(selected._build_command(code))


async def _move(
    controller: BedController, up: bool, duration_ms: int | None, *, codes: tuple[Button, Button]
) -> None:
    selected = require_controller(controller, PurelySleepController)
    await selected._move_with_stop(selected._code(codes[0 if up else 1]), duration_ms=duration_ms)


def _normal_axes_available(controller: BedController) -> bool:
    return (
        isinstance(controller, PurelySleepController)
        and controller._normal_axes_available
    )


async def _select_side(controller: BedController, side: str) -> None:
    require_controller(controller, PurelySleepController)._select_side(side)


async def _set_detection(controller: BedController, enabled: bool) -> None:
    await require_controller(controller, PurelySleepController)._set_detection(enabled)


class PurelySleepController(RichmatSessionController):
    """Feature gates for the selected product and the current bed reply."""

    def __init__(self, coordinator: AdjustableBedCoordinator, *, product: str) -> None:
        if product not in app.PROFILES:
            raise invalid("purely_sleep_product_required")
        self.product = app.PROFILES[product]
        super().__init__(coordinator, self.product, app.INITIALIZATION, "purely_sleep_gatt")
        self._next_write = 0.0
        self._version = 0
        self._reported_version: int | None = None
        self._normal_motor_menu = False
        self._menu_ready = False
        self._version_queries: asyncio.Task[None] | None = None
        self._receiver = codec.NextHeaderBuffer(resync_short_bed_records=True)
        self._expiry: asyncio.TimerHandle | None = None
        self._side = "left"
        self._framed_side_available = False
        self._released_side: str | None = None
        self._angles: dict[int, int] = {}
        self._reported_capabilities: set[StateKey[bool | None]] = set()

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return "massage_mode" in (self.product.codes or {}) and self._version != 1

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_light_toggle_control(self) -> bool:
        return "light_toggle" in (self.product.codes or {})

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage and "massage_off" in (self.product.codes or {})

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return self.supports_massage

    async def massage_head_up(self) -> None:
        await self._send("massage_head_up")

    async def massage_foot_up(self) -> None:
        await self._send("massage_foot_up")

    async def massage_off(self) -> None:
        await self._send("massage_off")

    @property
    def supports_massage_timer(self) -> bool:
        return self.supports_massage and bool(self.product.massage_minutes)

    @property
    def massage_timer_options(self) -> list[int]:
        return list(self.product.massage_minutes)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        self._require_normal()
        if minutes not in self.product.massage_minutes:
            raise invalid("option_unavailable")
        link = self._current_link()
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._link is link):
            await self.write_command(self._encode(link, app.MASSAGE_TIMERS[minutes]))

    def _require_normal(self) -> None:
        if self._version == 1:
            raise invalid("purely_sleep_version_one")

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        # The existing store scopes this exclusion by physical address and product.
        state: dict[str, object] = {"protocol_version": self._version, "side": self._side}
        if self.product.split:
            state["framed_side_available"] = self._framed_side_available
        return state

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        version = state.get("protocol_version")
        if type(version) is int and 0 <= version <= 255:
            self._version = version
        if self.product.split:
            # Earlier snapshots could store Right only after a framed connection.
            was_right = state.get("side") == "right"
            self._framed_side_available = state.get("framed_side_available", was_right) is True
            self._side = "right" if was_right and self._framed_side_available else "left"
            self.forward_controller_state_update(SIDE, self._side)

    @property
    def retain_live_controller_offline(self) -> bool:
        return True

    def validate_button_press(self, key: str) -> None:
        if key != "preset_flat" and key.startswith(("preset_", "program_memory_", "purely_sleep_save_")):
            self._require_normal()

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        self._require_normal()

    @property
    def _normal_axes_available(self) -> bool:
        return self._normal_motor_menu or (
            self._version != 1
            and (self._link is None or self._menu_ready or self._reported_version is not None)
        )

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        if motor != "back" and not self._normal_axes_available:
            self._require_normal()

    @property
    def supports_memory_programming(self) -> bool:
        return self._version != 1

    @property
    def _side_options(self) -> tuple[str, ...]:
        framed = not self._link.single if self._link is not None else self._framed_side_available
        if self.product.split and framed:
            return ("left", "right")
        return ("left",)

    def _select_side(self, side: str) -> None:
        if side not in self._side_options:
            raise invalid("side_unavailable")
        self._side = side
        self.forward_controller_state_update(SIDE, side)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.product.split:
            return ()
        return (
            ControllerSelectSpec(
                "purely_sleep_side",
                "purely_sleep_side",
                SIDE,
                self._side_options,
                _select_side,
                local_select_fn=self._select_side,
                card=CARD_CONTROLLED_SIDE,
            ),
        )

    @property
    def selected_command_target(self) -> str | None:
        return self._side if self.product.split else None

    def _target_side(self) -> str:
        # A Stop scopes itself to each side that runs.
        return self.command_side or admitted_command_target(self._coordinator) or self._side

    @property
    def _stopped_side(self) -> int | None:
        if self._link is None or self._link.single or not self.product.split:
            return None
        return int(self._target_side() == "right")

    def _encode(self, link: _Link, command_byte: int) -> bytes:
        side = self._target_side()
        if link.single and side == "right":
            raise invalid("side_unavailable")
        return codec.function(command_byte, int(side == "right"), single=link.single)

    @property
    def stop_keys(self) -> StopKeys | None:
        # A version 1 bed takes none of the app's other keys.
        codes = (self.profile.codes or {}).values()
        recalls = (recall for recall, _save in self.profile.memory)
        return stop_keys((*codes, *recalls), sends_all_off=self._version != 1)

    async def _release_on(self, link: _Link) -> None:
        side = self._target_side()
        await super()._release_on(link)
        self._released_side = side

    async def _send_stop(self) -> None:
        if self._released_side != self._target_side():
            self._cleanup_context = None
        await super()._send_stop()

    def _require_frame_available(self, link: _Link, command: bytes) -> None:
        if self._version != 1:
            return
        ordinary: tuple[Button, ...] = ("head_up", "head_down", "flat", "light_toggle")
        if self._normal_motor_menu:
            ordinary += tuple(code for _, up, down in _AXES[1:] for code in (up, down))
        if any(
            command == self._encode(link, code)
            for button in ordinary
            if (code := (self.product.codes or {}).get(button)) is not None
        ):
            return
        note_frame_skipped()
        self._require_normal()

    async def _write_on(
        self,
        link: _Link,
        command: bytes,
        cancel: asyncio.Event,
        *,
        before_write: Callable[[], None] | None = None,
        track_command_write: bool = True,
        version_one_allowed: bool = False,
    ) -> None:
        # The command lock owns the operation, this lock owns FIFO GATT order.
        # A single awaited write has no app retry or acknowledgement claim.
        submitted = False
        try:
            caller = asyncio.current_task()
            async with self.ble_lock:
                await asyncio.sleep(max(0, self._next_write - asyncio.get_running_loop().time()))
                self._current_link(link)
                if cancel.is_set() or caller is not None and caller.cancelling():
                    raise asyncio.CancelledError
                if track_command_write and not version_one_allowed:
                    self._require_frame_available(link, command)
                if track_command_write:
                    admit_frame(cancel)
                if before_write is not None:
                    before_write()
                response = "write-without-response" not in link.tx.properties
                self._record_command_trace(
                    link.tx.uuid, command, characteristic=link.tx, response=response
                )
                self._next_write = asyncio.get_running_loop().time() + 0.1

                async def write() -> None:
                    self._frame_submitted(command)
                    await link.client.write_gatt_char(link.tx, command, response=response)
                    self._frame_written(command)
                    if track_command_write:
                        note_frame_written(cancel)
                    else:
                        note_write_not_counted()

                submitted = True
                await settled(write(), eager_start=True)
        except asyncio.CancelledError:
            if track_command_write and not submitted:
                note_frame_skipped()
            raise

    async def async_on_connect(self, session: ControllerSession) -> None:
        await super().async_on_connect(session)
        if self.product.split:
            self._framed_side_available = not self._current_link().single
            if self._side not in self._side_options:
                self._select_side("left")
            else:
                self.forward_controller_state_update(SIDE, self._side)
        if self.supports_clock_sync:
            await self._sync_clock(self._current_link(), track_command_write=False)
        self._menu_ready = True
        self.forward_controller_state_update(VERSION, self._reported_version)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._current_link().notify is None:
            raise invalid("purely_sleep_gatt")
        await super().start_notify(callback)

    async def stop_notify(self) -> None:
        try:
            await super().stop_notify()
        finally:
            self._clear_receiver()
            self._cancel_version_queries()
            self._reported_version = None

    def _clear_receiver(self) -> None:
        if self._expiry is not None:
            self._expiry.cancel()
            self._expiry = None
        self._receiver.expire()

    def _cancel_version_queries(self) -> None:
        if self._version_queries is not None:
            self._version_queries.cancel()
            self._version_queries = None

    async def _query_version_one(self, link: _Link) -> None:
        cancel = asyncio.Event()
        try:
            await asyncio.sleep(0.05)
            for action, code in app.VERSION_ONE_QUERIES:
                if self._version != 1:
                    return
                await self._write_on(
                    link, codec.function(code, action=action, single=link.single),
                    cancel, track_command_write=False,
                )
        except (BleakError, BedNotConnectedError):
            _LOGGER.debug("Purely Sleep version-one query interrupted", exc_info=True)

    def _receive_notification(self, sender: str, data: bytes) -> None:
        super()._receive_notification(sender, data)
        loop = asyncio.get_running_loop()
        if self._expiry is not None:
            if self._expiry.when() <= loop.time():
                self._receiver.expire()
            self._expiry.cancel()
            self._expiry = None
        for record in self._receiver.feed(data):
            self._receive_record(record)
        if self._receiver.pending:
            self._expiry = loop.call_later(0.5, self._clear_receiver)

    def _receive_record(self, data: bytes) -> None:
        if len(data) == 5 and data[:3] == b"\x6e\x90\x00":
            self._version = data[3]
            if self._version != 1:
                self._cancel_version_queries()
            if self._version == 1 and self._reported_version != 1 and self._link is not None:
                self._version_queries = asyncio.create_task(self._query_version_one(self._link))
            self._reported_version = self._version
            self.forward_controller_state_updates(VERSION(self._version))
        elif (capability := _CAPABILITY_REPLIES.get(data)) is not None:
            self._reported_capabilities.add(capability)
            self.forward_controller_state_update(capability, True)
        elif len(data) >= 10 and data[:2] == b"\x6e\x20" and data[3:5] == b"\x01\x03" and data[5] in (2, 3):
            self._angles[data[6]] = data[8]

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._clear_receiver()
        self._cancel_version_queries()
        self._next_write = 0.0
        self._reported_version = None
        self._normal_motor_menu = False
        self._menu_ready = False
        self._released_side = None
        self._angles.clear()
        self._reported_capabilities.clear()
        self.forward_controller_state_updates(
            VERSION(None), CLOCK(None), LIGHT(None), DETECTION(None),
            MASSAGE_TIMER_MINUTES(None), LIGHT_TIMER_OPTION(None), UNDER_BED_LIGHTS_RGB(None),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        state = self._coordinator.controller_state
        return {
            **super().protocol_diagnostics,
            "protocol_version": state.get(VERSION),
            "clock_reply_seen": state.get(CLOCK),
            "light_reply_seen": state.get(LIGHT),
            "detection_reply_seen": state.get(DETECTION),
            "motor_angles": dict(self._angles),
        }

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        back, legs = super().motor_control_specs
        if self._link is not None and self._normal_axes_available:
            self._normal_motor_menu = True
        if not self._normal_axes_available:
            return (back,)
        specs = [back, replace(legs, available_fn=_normal_axes_available)]
        for key, up, down in _AXES[2:]:
            if up not in (self.product.codes or {}):
                continue
            move = partial(_move, codes=(up, down))
            specs.append(MotorControlSpec(
                key, key, partial(move, up=True, duration_ms=None),
                partial(move, up=False, duration_ms=None), lambda controller: controller.stop_all(),
                scheduler_resource=f"motor:{key}", stop_scope="side", timed_move_fn=move,
                available_fn=_normal_axes_available,
            ))
        return tuple(specs)

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        codes = self.product.codes or {}
        return frozenset(("cover", key) for key, up, _ in _AXES[1:] if up in codes)

    def _capability_seen(self, capability: StateKey[bool | None]) -> bool:
        return capability in self._reported_capabilities

    def _require_strip(self) -> None:
        if not self.product.rgb_strip or not self._capability_seen(LIGHT):
            raise invalid("purely_sleep_strip_unavailable")

    @property
    def supports_light_color_control(self) -> bool:
        return self.product.rgb_strip

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return self.product.rgb_strip

    @property
    def supports_explicit_light_off_control(self) -> bool:
        return self.product.rgb_strip

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.product.rgb_strip else None

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return ("under_bed_lights",) if self.product.rgb_strip and not self._capability_seen(LIGHT) else ()

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        self._require_strip()
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        with self.sent_state(UNDER_BED_LIGHTS_RGB(rgb_color), is_current=lambda: self._link is link):
            for frame in codec.rgb_records(*rgb_color):
                await self._write_on(
                    link, frame, cancel, before_write=self._require_strip, version_one_allowed=True
                )

    async def lights_off(self) -> None:
        self._require_strip()
        link = self._current_link()
        await self._write_on(
            link, self._encode(link, self._code("light_off")), self._coordinator.cancel_command,
            before_write=self._require_strip, version_one_allowed=True,
        )

    @property
    def supports_light_timer(self) -> bool:
        return self.product.rgb_strip

    @property
    def light_timer_available_fn(self) -> Callable[[BedController], bool]:
        return lambda controller: require_controller(controller, PurelySleepController)._capability_seen(LIGHT)

    @property
    def light_timer_options(self) -> list[str]:
        return list(app.LIGHT_TIMERS) if self.product.rgb_strip else []

    async def set_light_timer(self, timer_option: str) -> None:
        self._require_strip()
        encoded = app.LIGHT_TIMERS.get(timer_option)
        if encoded is None:
            raise invalid("option_unavailable")
        link = self._current_link()
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option), is_current=lambda: self._link is link):
            await self._write_on(
                link, codec.light_timer(encoded >> 8, encoded & 0xFF),
                self._coordinator.cancel_command, before_write=self._require_strip, version_one_allowed=True,
            )

    @property
    def supports_clock_sync(self) -> bool:
        return bool(self.product.alarm_actions) and self._version != 1

    async def _sync_clock(self, link: _Link, *, track_command_write: bool) -> None:
        cancel = self._coordinator.cancel_command if track_command_write else asyncio.Event()
        for frame in codec.time_sync(dt_util.now(), build=codec.record_20_len, first_hex=True):
            if self._version == 1 and not track_command_write:
                return
            await self._write_on(
                link, frame, cancel, track_command_write=track_command_write,
                before_write=self._require_normal if track_command_write else None,
            )

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise invalid("clock_sync_not_supported", device_name=self._coordinator.name)
        await self._sync_clock(self._current_link(), track_command_write=True)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        actions = self.product.alarm_actions
        if not self.supports_clock_sync:
            return None
        return AlarmCapability(
            wake_actions=actions,
            confirm_actions=frozenset(action for action in actions if action.startswith("memory_")),
            live_check=True,
        )

    def _require_clock(self) -> None:
        self._require_normal()
        if not self.product.alarm_actions or not self._capability_seen(CLOCK):
            raise invalid("purely_sleep_clock_unavailable")

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        self._require_clock()

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self._require_clock()
        minutes = code = 0
        if alarm.enabled:
            minutes = alarm.minutes_until(dt_util.now())
            action = alarm.wake_action
            if action not in self.product.alarm_actions:
                raise invalid(
                    "alarm_wake_action_not_supported",
                    device_name=self._coordinator.name,
                    wake_action=action,
                    wake_actions=", ".join(self.product.alarm_actions),
                )
            if action == "memory_1":
                code = self.product.memory[0][0]
            elif action == "memory_2":
                code = self.product.memory[1][0]
            elif action in ("zero_g", "anti_snore", "tv"):
                code = self._code(action)
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        for frame in codec.countdown(minutes, code):
            await self._write_on(link, frame, cancel, before_write=self._require_clock)

    def _require_detection(self) -> None:
        if not self._capability_seen(DETECTION):
            raise invalid("purely_sleep_detection_unavailable")

    async def _set_detection(self, enabled: bool) -> None:
        self._require_detection()
        link = self._current_link()
        frame = (
            codec.function(0x10, action="deviceFunctionItemSendStartDetection", single=link.single)
            if enabled else codec.function(0, single=link.single)
        )
        await self._write_on(
            link, frame, self._coordinator.cancel_command,
            before_write=self._require_detection, version_one_allowed=True,
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        return (
            ControllerSwitchSpec(
                "purely_sleep_detection", "purely_sleep_detection", _set_detection,
                icon="mdi:motion-sensor",
                available_fn=lambda controller: require_controller(
                    controller, PurelySleepController
                )._capability_seen(DETECTION),
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            save_button(
                f"purely_sleep_save_{key}",
                f"Save {label}",
                partial(_save, code=code),
            )
            for key, label, code in self.product.saves
        )


async def build_controller(ctx: BuildContext) -> PurelySleepController:
    return PurelySleepController(ctx.coordinator, product=ctx.variant or "")
