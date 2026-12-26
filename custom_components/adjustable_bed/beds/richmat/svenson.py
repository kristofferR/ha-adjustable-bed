"""SVEN & SON 2.0.1 controls on a qualified classic Richmat connection."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_MASSAGE, CARD_PRESETS, CardRole, memory_card, motor_card
from ...codec import richmat as codec
from ...command_scheduler import Delivery, current_command_context, delivered, note_frame_skipped
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import svenson as p
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import MASSAGE_TIMER_MINUTES, SYNCHRO_MODE
from ..base import BedController, require_controller
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..richmat_classic import protocol as settings
from ..richmat_classic.receive import MalformedFrame, ReceiveState
from ..richmat_classic.requests import BEFORE_SETTINGS_WRITE, Request
from ..richmat_classic.resource_protocol import alarm_action
from ..richmat_classic.transport import ROUTES
from .fixed import FixedRichmatAppController, _Link
from .key_names import KeyNames, key_names

if TYPE_CHECKING:
    from collections.abc import Mapping

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


_MASSAGE_ON = StateKey[bool | None]("svenson_massage_on")
_REMOTE_MODE = StateKey[str | None]("svenson_mode")
_NORDIC_ROUTE = StateKey[bool]("svenson_nordic_route")
_PRESET_GESTURE = StateKey[str | None]("svenson_preset_gesture")
_GESTURE_COMMANDS = {"release": 0x21, "hold": 0x22}
_COMBINED_RAISE = "svenson_combined_raise"
# Extras get command keys above the one-byte operands, so the shared held-move
# path can encode each on its own wire.
_EXTRA_BASE = 0x100
_ACCESSORY_QUERIES = {
    "alarm": settings.ALARM_QUERY,
    "light": settings.LAMP_QUERY,
    "aroma": settings.AROMA_QUERY,
}
_SETTINGS_ACCESSORY = {"rgb": "light", "lamp_timeout": "light", "aroma": "aroma"}


def select_link(client: BleakClient, address: str) -> _Link:
    """Use the APK's fixed priority and bind both roles to one service instance."""
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("svenson_receiver")
    for service_uuid, tx_uuid, rx_uuid, wire in ROUTES:
        services = [service for service in client.services if service.uuid.lower() == service_uuid]
        if not services:
            continue
        if len(services) != 1:
            break
        tx = [char for char in services[0].characteristics if char.uuid.lower() == tx_uuid]
        rx = [char for char in services[0].characteristics if char.uuid.lower() == rx_uuid]
        if (
            len(tx) == len(rx) == 1
            and set(tx[0].properties) & {"write", "write-without-response"}
            and set(rx[0].properties) & {"notify", "indicate"}
        ):
            return _Link(client, tx[0], rx[0], wire == "RAW")
        break
    raise BedNotConnectedError("svenson_gatt")


class SvenSonController(FixedRichmatAppController):
    """Use the selected handset's controls with the connected receiver's wire format."""

    tap_repeat_s = 0.15

    def __init__(self, coordinator: AdjustableBedCoordinator, *, device_name: str | None) -> None:
        layout = coordinator.entry.data.get(CONF_PRODUCT_TYPE)
        if not isinstance(layout, str) or layout not in p.LAYOUTS:
            raise invalid("richmat_classic_layout")
        self.layout: str = layout
        self.panel = p.LAYOUTS[layout]
        super().__init__(
            coordinator, self.panel.profile(), (), gatt_error_key="svenson_gatt",
            immediate_timed_pulse=self.layout != "GVRM",
        )
        self._device_name = device_name
        self._raw_overrides = dict(self.panel.raw_overrides)
        self._extras = {_EXTRA_BASE + index: extra for index, extra in enumerate(self.panel.extras)}
        self._extra_codes = {extra.key: code for code, extra in self._extras.items()}
        # In the app's Press and hold mode, separate keys save these presets on a tap.
        self._hold_mode_saves = frozenset(
            pair[1]
            for pair in (self.panel.zero_g, self.panel.anti_snore, self.panel.tv, self.panel.lounge, *self.panel.memory)
            if pair is not None and pair[1] is not None and pair[0] in self.panel.hold_mode_recalls
        )
        self._mode = 0
        self._preset_gesture = "release"
        self._receive = ReceiveState()
        self._accessories = {name: asyncio.Event() for name in _ACCESSORY_QUERIES}
        self._lamp_on: bool | None = None

    @property
    def key_names(self) -> KeyNames | None:
        panel = self.panel
        presets: dict[str, int | None] = {"preset_flat": panel.flat}
        for key, pair in (
            ("zero_g", panel.zero_g), ("anti_snore", panel.anti_snore), ("tv", panel.tv),
            ("lounge", panel.lounge),
            *((f"memory_{slot}", pair) for slot, pair in enumerate(panel.memory, 1)),
        ):
            presets[f"preset_{key}"] = pair[0] if pair is not None else None
        return key_names(self.layout, drawn=True, presets=tuple(presets.items()))

    @property
    def persisted_app_state_key(self) -> str:
        return f"{p.APP}:{self.layout}"

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        state: dict[str, object] = {}
        if self.panel.modes > 1:
            state["mode"] = self._mode
        if self.panel.hold_mode_recalls:
            state["gesture"] = self._preset_gesture
        return state or None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        mode = state.get("mode", 0)
        if type(mode) is not int or not 0 <= mode < self.panel.modes:
            raise ValueError("Invalid saved remote mode")
        gesture = state.get("gesture", "release")
        if gesture not in _GESTURE_COMMANDS:
            raise ValueError("Invalid saved preset gesture")
        self._mode = mode
        self._preset_gesture = str(gesture)
        if self.panel.hold_mode_recalls:
            # The app-local choice governs recalls before and between connections.
            self.forward_controller_state_updates(_PRESET_GESTURE(self._preset_gesture))

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if (
            client is None
            or not session.is_current()
            or self.layout not in p.layouts_for_name(self._device_name)
        ):
            raise BedNotConnectedError("svenson_receiver")
        link = select_link(client, session.address)
        self._link = link
        try:
            await settled(session.async_start_notify())
            if not self._notifying or not session.is_current():
                raise BedNotConnectedError("svenson_gatt")
            if not link.single:
                await asyncio.sleep(p.STARTUP_MS / 1000)
                if not session.is_current():
                    raise BedNotConnectedError
                await self._write_on(link, p.INITIALIZE, asyncio.Event(), track_command_write=False)
                if self.panel.modes > 1:
                    self.forward_controller_state_update(_REMOTE_MODE, str(self._mode))
            if self.panel.hold_mode_recalls:
                self.forward_controller_state_updates(_PRESET_GESTURE(self._preset_gesture))
            if any(extra.framed is None or extra.raw is None for extra in self.panel.extras):
                # Keep the last successful route through idle disconnects and controller replacement.
                self.forward_controller_state_updates(_NORDIC_ROUTE(link.single))
        except BaseException:
            if self._link is link:
                try:
                    await settled(self.stop_notify())
                finally:
                    self.on_disconnect()
            raise

    def _encode(self, link: _Link, command_byte: int) -> bytes:
        if (extra := self._extras.get(command_byte)) is not None:
            operand = extra.raw if link.single else extra.framed
            if operand is None:
                raise self._off_route(extra)
            return codec.encode("nordic", operand) if link.single else codec.command(operand, self._mode)
        if link.single:
            return codec.encode("nordic", self._raw_overrides.get(command_byte, command_byte))
        return codec.command(command_byte, self._mode)

    @property
    def stop_keys(self) -> StopKeys | None:
        panel, single = self.panel, self._link is not None and self._link.single
        presets = (panel.zero_g, panel.anti_snore, panel.tv, panel.lounge, *panel.memory)
        codes = {
            *(code for _axis, *pair in panel.motors for code in pair),
            *(preset[0] for preset in presets if preset is not None),
            *(() if panel.flat is None else (panel.flat,)),
        }
        return stop_keys(
            {code: self._raw_overrides.get(code, code) for code in codes} if single else codes,
            sends_all_off=True, remote=self.layout, one_byte=single,
        )

    def _key_frame(self, link: _Link, code: int) -> bytes:
        return codec.encode("nordic", code) if link.single else codec.command(code, self._mode)

    def _off_route(self, extra: p.Extra) -> Exception:
        if extra.framed is None:
            return self.not_supported(f"{extra.label} on WI_LINKE (requires Nordic)")
        return self.not_supported(f"{extra.label} on Nordic (requires WI_LINKE)")

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._receive = ReceiveState()
        for event in self._accessories.values():
            event.clear()
        self._lamp_on = None
        if self.panel.modes > 1:
            self.forward_controller_state_update(_REMOTE_MODE, None)
        if self.supports_synchro:
            self.forward_controller_state_update(SYNCHRO_MODE, None)

    def _receive_notification(self, sender: str, data: bytes) -> None:
        super()._receive_notification(sender, data)
        receiver = self._receive
        try:
            receiver.feed(data, app=p.APP, layout=self.layout, desk_bound=False, table_controls_bound=False)
        except MalformedFrame:
            receiver.buffer = "6e" if data.endswith(b"\x6e") else ""
            return
        if receiver.alarm_capable:
            self._accessories["alarm"].set()
        if receiver.light_capable:
            self._accessories["light"].set()
        if receiver.aroma_capable:
            self._accessories["aroma"].set()
        if receiver.value_event in ("6e0e00017d", "6e0e00037f"):
            self._lamp_on = receiver.value_event == "6e0e00037f"

    async def _require_accessory(self, link: _Link, name: str) -> None:
        ready = self._accessories[name]
        if not ready.is_set():
            cancel = self._coordinator.cancel_command
            await self._write_on(link, _ACCESSORY_QUERIES[name], cancel, track_command_write=False)
            try:
                async with asyncio.timeout(settings.QUERY_SPACING_MS / 1000):
                    await cancellable(ready.wait(), cancel)
            except TimeoutError as err:
                raise invalid("svenson_accessory") from err
        self._current_link(link)

    async def _write_settings(
        self, link: _Link, frames: tuple[bytes, ...], spacing_ms: int
    ) -> None:
        cancel = self._coordinator.cancel_command
        before = BEFORE_SETTINGS_WRITE.get()

        def admit() -> None:
            if before is not None:
                before()


        for index, frame in enumerate(frames):
            if index:
                try:
                    await cancellable(asyncio.sleep(spacing_ms / 1000), cancel)
                except asyncio.CancelledError:
                    note_frame_skipped()
                    raise
            await self._write_on(link, frame, cancel, before_write=admit)

    @property
    def settings_transport(self) -> _Link | None:
        try:
            return self._current_link()
        except BedNotConnectedError:
            return None

    def settings_session(self, request: Request) -> _Link:
        link = self._current_link()
        name = _SETTINGS_ACCESSORY.get(request.operation)
        if name is not None and not self._accessories[name].is_set():
            raise invalid("svenson_accessory")
        return link

    def _accessory_frames(self, request: Request) -> tuple[bytes, ...]:
        if request.operation == "query":
            queries = (settings.ALARM_QUERY,) if self.layout in p.ALARM_LAYOUTS else ()
            return (*queries, settings.LAMP_QUERY, settings.AROMA_QUERY)
        if request.operation == "rgb" and request.color is not None:
            return (codec.rgb(*request.color),)
        if request.operation == "lamp_timeout" and request.seconds is not None and 0 <= request.seconds <= 300:
            return (codec.light_timer(request.seconds >> 8, request.seconds & 0xFF),)
        if request.operation == "aroma":
            return tuple(settings.aroma_settings(request.aroma_values))
        raise invalid("svenson_settings")

    def validate_richmat_classic_request(self, request: Request) -> None:
        try:
            self._accessory_frames(request)
        except ValueError as err:
            raise invalid("svenson_settings") from err

    async def async_prepare_settings(self, request: Request) -> _Link:
        link = self._current_link()
        if (name := _SETTINGS_ACCESSORY.get(request.operation)) is not None:
            await self._require_accessory(link, name)
        return self.settings_session(request)

    async def async_execute_richmat_classic_request(self, request: Request) -> None:
        self.validate_richmat_classic_request(request)
        link = await self.async_prepare_settings(request)
        spacing = settings.QUERY_SPACING_MS if request.operation == "query" else settings.SETTINGS_SPACING_MS
        await self._write_settings(link, self._accessory_frames(request), spacing)

    def _alarm_actions(self) -> dict[str, int]:
        return {f"{code:02x}": code for code in p.ALARM_OPERANDS.get(self.layout, ())}

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = settings.alarm_capability(self._alarm_actions())
        if capability is not None and self.layout not in p.DIRECT_ALARM_LAYOUTS:
            return replace(capability, live_check=True)
        return capability

    def _alarm_operand(self, request: AlarmRequest) -> int:
        if not request.enabled:
            return 0
        available = self._alarm_actions()
        try:
            choices = settings.alarm_choices(available, request)
            return alarm_action(available, choices, combinations=p.ALARM_COMBINATIONS)
        except (KeyError, ValueError) as err:
            raise invalid("svenson_alarm") from err

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._alarm_operand(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if self.layout not in p.DIRECT_ALARM_LAYOUTS:
            await self._require_accessory(self._current_link(), "alarm")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._current_link()
        operand = self._alarm_operand(alarm)
        await self.check_alarm(alarm)
        minutes = 0
        if alarm.enabled:
            minutes = min(1440, alarm.minutes_until(dt_util.now())) if alarm.time_provided else 1440
        await self._write_settings(link, settings.alarm(minutes, operand), settings.ALARM_SPACING_MS)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs: list[ControllerSelectSpec] = []
        if self.panel.modes > 1:
            specs.append(ControllerSelectSpec(
                "svenson_mode", "richmat_classic_mode", _REMOTE_MODE,
                tuple(str(mode) for mode in range(self.panel.modes)), self._select_mode,
                available_fn=lambda c: require_controller(c, SvenSonController)._framed_mode_available,
            ))
        if self.panel.hold_mode_recalls:
            # The same Press and release / Press and hold choice as the MLILY app's handsets.
            specs.append(ControllerSelectSpec(
                "svenson_preset_gesture", "mlily_classic_preset_gesture", _PRESET_GESTURE,
                tuple(_GESTURE_COMMANDS), self._select_gesture,
            ))
        return tuple(specs)

    @staticmethod
    async def _select_gesture(controller: BedController, option: str) -> None:
        target = require_controller(controller, SvenSonController)
        if not target.panel.hold_mode_recalls or option not in _GESTURE_COMMANDS:
            raise invalid("option_unavailable")
        link = target._current_link()

        def apply(delivery: Delivery) -> None:
            # Recalls follow the key the bed received; publishing saves the choice.
            if delivery is Delivery.SENT:
                target._preset_gesture = option
                if target._link is link:
                    target.forward_controller_state_updates(_PRESET_GESTURE(option))

        with delivered(apply):
            await target._tap(_GESTURE_COMMANDS[option])

    @property
    def _framed_mode_available(self) -> bool:
        link = self._link
        return link is not None and self.client is link.client and link.client.is_connected and not link.single

    @staticmethod
    async def _select_mode(controller: BedController, mode: str) -> None:
        target = require_controller(controller, SvenSonController)
        if not target._framed_mode_available:
            raise invalid("option_unavailable")
        target._mode = int(mode)
        target.forward_controller_state_update(_REMOTE_MODE, mode)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        link = self._link
        return {
            "layout": self.layout,
            "transport": ("raw" if link.single else "framed") if link else None,
            "alarm_capable": self._receive.alarm_capable,
            "alarm_acknowledged": self._receive.alarm_enabled,
            "lamp_on": self._lamp_on,
            "aroma_capable": self._receive.aroma_capable,
        }

    @property
    def stop_on_active_sequential_link(self) -> bool:
        return True

    def motor_pulse_settings(self) -> tuple[int, int]:
        link = self._link
        return self._coordinator.motor_pulse_count, p.interval_ms(
            self._device_name,
            raw=link is not None and link.single,
        )

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.panel.motors)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                key,
                key,
                partial(self._move_axis, code=up),
                partial(self._move_axis, code=down),
                lambda controller: controller.stop_all(),
                timed_move_fn=partial(self._move_axis_timed, up_code=up, down_code=down),
                stop_scope="side",
                key_codes=(up, down),
            )
            for key, up, down in self.panel.motors
        )

    @staticmethod
    async def _move_axis(controller: BedController, *, code: int) -> None:
        await require_controller(controller, SvenSonController)._move_with_stop(code)

    @staticmethod
    async def _move_axis_timed(
        controller: BedController,
        up: bool,
        duration_ms: int,
        *,
        up_code: int,
        down_code: int,
    ) -> None:
        await require_controller(controller, SvenSonController)._move_with_stop(
            up_code if up else down_code,
            duration_ms=duration_ms,
        )

    async def _release_on(self, link: _Link) -> None:
        await asyncio.sleep(p.HELD_RELEASE_MS / 1000)
        await super()._release_on(link)

    async def _tap(
        self,
        code: int,
        *,
        save: bool = False,
        long_press: bool = False,
        press_ms: int = p.SAVE_MS,
        long_only: bool = False,
    ) -> None:
        """Send one press; ``long_only`` is a long press of a key with no tap action."""
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        long_press = long_press or long_only
        immediate = code in self.panel.immediate_saves or (
            self._preset_gesture == "hold" and code in self._hold_mode_saves
        )
        if long_press or (save and not self.panel.separate_save and not immediate):
            tick = self.motor_pulse_settings()[1]
            if save and code in self.panel.slow_saves:
                press_ms = p.SLOW_SAVE_MS
            threshold = tick if self.panel.armed_save else press_ms // tick * tick
            await cancellable(asyncio.sleep(threshold / 1000), cancel)
        loop = asyncio.get_running_loop()
        release_delay = (
            p.HELD_RELEASE_MS if save and self.panel.armed_save or long_only else p.TAP_RELEASE_MS
        )
        release_at: float | None = None
        send_end = super()._release_on

        def mark_attempt() -> None:
            nonlocal release_at
            release_at = loop.time() + release_delay / 1000

        async def release() -> None:
            # Nordic sends no END after a key that has no tap action.
            if release_at is None or long_only and link.single:
                return
            await asyncio.sleep(max(0, release_at - loop.time()))
            self._current_link(link)
            await send_end(link)
            if context is not None:
                context.cleanup_stop_sent = True
                self._cleanup_context = context

        async with self.releasing(release):
            await self._write_on(link, self._encode(link, code), cancel, before_write=mark_attempt)

    def _held_recall(self, code: int) -> bool:
        return code in self.panel.held_recall or (
            self._preset_gesture == "hold" and code in self.panel.hold_mode_recalls
        )

    @property
    def _held_presets(self) -> dict[str, int]:
        """Recalls a hold can run, by hold control, named like the standard preset buttons.

        A Press and hold recall stays listed in Press and release mode, where holding it
        sends the app's tap, so the options never change with the choice.
        """
        presets = {
            "flat": (self.panel.flat, None),
            "zero_g": self.panel.zero_g,
            "anti_snore": self.panel.anti_snore,
            "tv": self.panel.tv,
            "lounge": self.panel.lounge,
            **{f"memory_{slot}": pair for slot, pair in enumerate(self.panel.memory, 1)},
        }
        return {
            control: pair[0]
            for control, pair in presets.items()
            if pair is not None
            and pair[0] is not None
            and (pair[0] in self.panel.held_recall or pair[0] in self.panel.hold_mode_recalls)
        }

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        # Only always-held recalls: a button's hold metadata cannot follow the gesture
        # choice, and a Press and release recall must stay a plain dashboard tap.
        control = key.removeprefix("preset_")
        code = self._held_presets.get(control)
        return ControllerHoldSpec(control) if code in self.panel.held_recall else None

    async def _recall(self, code: int) -> None:
        if self._held_recall(code):
            await self._move_with_stop(code)
        else:
            await self._tap(code)

    @property
    def supports_preset_flat(self) -> bool:
        return self.panel.flat is not None

    @property
    def memory_slot_count(self) -> int:
        return len(self.panel.memory)

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self.panel.memory)

    @property
    def supports_memory_programming(self) -> bool:
        return any(pair is not None and pair[1] is not None for pair in self.panel.memory)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    def _memory_pair(self, slot: int) -> p.Preset | None:
        if 1 <= slot <= self.memory_slot_count:
            return self.panel.memory[slot - 1]
        return None

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return self._memory_pair(memory_num) is not None

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return (pair := self._memory_pair(memory_num)) is not None and pair[1] is not None

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(
            slot for slot, pair in enumerate(self.panel.memory, 1) if pair is not None and pair[1] is not None
        )

    async def preset_memory(self, memory_num: int) -> None:
        if (pair := self._memory_pair(memory_num)) is None:
            raise self.not_supported(f"Memory {memory_num}")
        await self._recall(pair[0])

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if (pair := self._memory_pair(memory_num)) is None or pair[1] is None:
            raise self.not_supported(f"Memory {memory_num}")
        await self._tap(pair[1], save=True)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        combined = (_COMBINED_RAISE,) if self.panel.combined_raise is not None else ()
        return (*combined, *self._held_presets, *(
            extra.key for extra in self.panel.extras if extra.gesture == "hold" and self._on_route(extra)
        ))

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control == _COMBINED_RAISE:
            code = self.panel.combined_raise
        elif control in self._held_presets:
            if not self._held_recall(code := self._held_presets[control]):
                await self._tap(code)
                return
        else:
            code = self._extra_codes.get(control)
            if code is not None and self._extras[code].gesture != "hold":
                code = None
        if code is None:
            raise self.not_supported(control)
        await self._move_with_stop(code, duration_ms=duration_ms)

    def _on_route(self, extra: p.Extra) -> bool:
        """Whether the last connected wire carries the extra (unknown before a connection)."""
        nordic = self._coordinator.controller_state.get(_NORDIC_ROUTE)
        if extra.framed is None:
            return nordic is True
        return extra.raw is not None or nordic is not True

    def validate_button_press(self, key: str) -> None:
        # Reject a known route mismatch before a paired press can start either side.
        code = self._extra_codes.get(key)
        if (
            code is not None
            and self._coordinator.controller_state.get(_NORDIC_ROUTE) is not None
            and not self._on_route(extra := self._extras[code])
        ):
            raise self._off_route(extra)

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.panel.light

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    async def lights_toggle(self) -> None:
        await self._tap(self._code("light_toggle"))

    @property
    def supports_massage(self) -> bool:
        return bool(
            self.panel.massage
            or self.panel.massage_power
            or self.layout == "GVRM"
            or any(extra.kind is Kind.MASSAGE for extra in self.panel.extras)
        )

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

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
    def supports_massage_mode_step_control(self) -> bool:
        return False

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self._massage_timers)

    @property
    def _massage_timers(self) -> dict[int, int]:
        if self.layout == "APRM":
            return p.APRM_MASSAGE_TIMERS
        return p.MASSAGE_TIMERS if self.panel.timers else dict(self.panel.timer_codes)

    @property
    def massage_timer_options(self) -> list[int]:
        return list(self._massage_timers)

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self._massage_timers:
            raise self.not_supported("massage timer")
        link = self._current_link()
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._link is link):
            await self._tap(self._massage_timers[minutes])

    @property
    def supports_synchro(self) -> bool:
        return self.panel.sync is not None

    async def set_synchro(self, enabled: bool) -> None:
        if not self.supports_synchro:
            await super().set_synchro(enabled)
            return
        link = self._current_link()
        with self.sent_state(SYNCHRO_MODE(enabled), is_current=lambda: self._link is link):
            await self._tap(0xBC if enabled else 0xBD, long_only=self.panel.sync == "long_only")

    @staticmethod
    async def _button(
        controller: BedController,
        *,
        code: int,
        save: bool = False,
        long_press: bool = False,
    ) -> None:
        await require_controller(controller, SvenSonController)._tap(
            code, save=save, long_press=long_press
        )

    @staticmethod
    async def _press_extra(controller: BedController, *, key: str) -> None:
        target = require_controller(controller, SvenSonController)
        code = target._extra_codes[key]
        extra = target._extras[code]
        if extra.gesture == "hold":
            await target._move_with_stop(code)
        else:
            await target._tap(
                code,
                long_press=extra.gesture == "long",
                long_only=extra.gesture == "long_only",
                press_ms=extra.press_ms,
            )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if self.panel.massage_power is None:
            return ()
        return (
            ControllerSwitchSpec(
                "svenson_massage",
                "massage",
                self._massage_power,
                state_key=_MASSAGE_ON,
                assumed_state=True,
                card=CARD_MASSAGE,
            ),
        )

    @staticmethod
    async def _massage_power(controller: BedController, enabled: bool) -> None:
        target = require_controller(controller, SvenSonController)
        pair = target.panel.massage_power
        if pair is None:
            raise target.not_supported("massage power")
        link = target._current_link()
        code = pair[0] if enabled else pair[1]
        with target.sent_state(_MASSAGE_ON(enabled), is_current=lambda: target._link is link):
            await target._tap(code, long_press=not enabled and code == 0x47)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            save_button(
                f"svenson_save_{key}",
                f"Save {label}",
                partial(self._button, code=preset[1], save=True),
                enforce_confirmation=True,
                key_code=preset[1],
            )
            for key, label, preset in (
                ("zero_g", "zero gravity", self.panel.zero_g),
                ("anti_snore", "anti-snore", self.panel.anti_snore),
                ("tv", "TV", self.panel.tv),
                ("lounge", "lounge", self.panel.lounge),
            )
            if preset is not None and preset[1] is not None
        ]
        if p.supports_reset(self.layout):
            reset = catalog_button(
                "svenson_reset", "Reset bed settings", partial(self._button, code=0x62),
                requires_confirmation=True, enforce_confirmation=True,
            )
            assert reset is not None
            buttons.append(reset)
        if self.layout in ("APRM", "AQRM"):
            for key, label, code in (
                ("release", "Select release mode", 0x21),
                ("hold", "Select hold mode", 0x22),
                ("sync", "Synchronize bed movement", 0x23),
            ):
                spec = catalog_button(f"svenson_{key}", label, partial(self._button, code=code))
                assert spec is not None
                buttons.append(spec)
        if self.layout in ("BLRM", "DQRM"):
            label = "Alternate flat position" if self.layout == "BLRM" else "Yoga"
            recall = catalog_button(
                "svenson_alternate_preset", label, partial(self._button, code=0x2F), kind=Kind.PRESET,
                key_code=0x2F,
            )
            assert recall is not None
            buttons.extend((recall, save_button(
                "svenson_save_alternate_preset", f"Save {label.lower()}",
                partial(self._button, code=0x2C, save=True), enforce_confirmation=True,
                key_code=0x2C,
            )))
        buttons.extend(
            ControllerButtonSpec(
                f"program_memory_{slot}",
                f"Save memory {slot}",
                lambda controller, slot=slot: controller.program_memory_confirmed(slot),
                translation_key=f"program_memory_{slot}",
                requires_confirmation=True,
                enforce_confirmation=True,
                icon="mdi:content-save",
                card=memory_card(slot, save=True),
                key_code=pair[1],
            )
            for slot, pair in enumerate(self.panel.memory, 1)
            if pair is not None and pair[1] is not None
        )
        if (code := self.panel.combined_raise) is not None:
            buttons.append(
                ControllerButtonSpec(
                    _COMBINED_RAISE,
                    "Raise head and foot",
                    partial(self._move_axis, code=code),
                    translation_key="head_feet_up",
                    hold=ControllerHoldSpec(_COMBINED_RAISE),
                    invalidates_position=True,
                    card=motor_card("head_feet", CardRole.UP),
                )
            )
        for key, label, code in self.panel.massage:
            if spec := catalog_button(
                f"svenson_{key}",
                label,
                partial(self._button, code=code, long_press=code == 0x47),
                kind=Kind.MASSAGE,
                key_code=code,
            ):
                buttons.append(spec)
        for extra in self.panel.extras:
            press = partial(self._press_extra, key=extra.key)
            if extra.kind is Kind.SAVE:
                buttons.append(save_button(
                    extra.key, extra.label, press, enforce_confirmation=True, key_code=extra.framed,
                ))
                continue
            spec = catalog_button(
                extra.key, extra.label, press, kind=extra.kind, key_code=extra.framed,
                hold=ControllerHoldSpec(extra.key) if extra.gesture == "hold" else None,
                locks=extra.key == "svenson_control_lock",
            )
            if spec is not None:
                moves = spec.card == CARD_PRESETS or extra.kind is Kind.MOTOR
                buttons.append(replace(spec, invalidates_position=moves))
        if self.layout in ("DYRM", "OURM"):
            for key, label, code in (
                ("opposed_raise_head", "Raise head and lower legs", 0x21),
                ("opposed_raise_legs", "Raise legs and lower head", 0x22),
            ):
                spec = catalog_button(
                    f"svenson_{key}", label, partial(self._button, code=code),
                    kind=Kind.EXTRA, key_code=code,
                )
                assert spec is not None
                buttons.append(replace(spec, invalidates_position=True))
        return tuple(buttons)
