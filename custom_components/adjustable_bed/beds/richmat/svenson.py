"""SVEN & SON 2.0.1 controls on a qualified classic Richmat connection."""

from __future__ import annotations

import asyncio
from functools import partial
from typing import TYPE_CHECKING

from ...card import CARD_MASSAGE, CardRole, memory_card, motor_card
from ...codec import richmat as codec
from ...command_scheduler import current_command_context
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles import svenson as p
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
from ..richmat_classic.transport import ROUTES
from .fixed import FixedRichmatAppController, _Link

if TYPE_CHECKING:
    from collections.abc import Mapping

    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..lifecycle import ControllerSession


_MASSAGE_ON = StateKey[bool | None]("svenson_massage_on")
_REMOTE_MODE = StateKey[str | None]("svenson_mode")
_COMBINED_RAISE = "svenson_combined_raise"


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

    def __init__(self, coordinator: AdjustableBedCoordinator, *, device_name: str | None) -> None:
        layout = coordinator.entry.data.get(CONF_PRODUCT_TYPE)
        if not isinstance(layout, str) or layout not in p.LAYOUTS:
            raise invalid("richmat_classic_layout")
        self.layout: str = layout
        self.panel = p.LAYOUTS[layout]
        super().__init__(coordinator, self.panel.profile(), (), gatt_error_key="svenson_gatt")
        self._device_name = device_name
        self._raw_overrides = dict(self.panel.raw_overrides)
        self._mode = 0

    @property
    def persisted_app_state_key(self) -> str:
        return f"{p.APP}:{self.layout}"

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        return {"mode": self._mode} if self.panel.modes > 1 else None

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        mode = state.get("mode", 0)
        if type(mode) is not int or not 0 <= mode < self.panel.modes:
            raise ValueError("Invalid saved remote mode")
        self._mode = mode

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
        except BaseException:
            if self._link is link:
                try:
                    await settled(self.stop_notify())
                finally:
                    self.on_disconnect()
            raise

    def _encode(self, link: _Link, command_byte: int) -> bytes:
        if link.single:
            return codec.encode("nordic", self._raw_overrides.get(command_byte, command_byte))
        return codec.command(command_byte, self._mode)

    def on_disconnect(self) -> None:
        super().on_disconnect()
        if self.panel.modes > 1:
            self.forward_controller_state_update(_REMOTE_MODE, None)
        if self.supports_synchro:
            self.forward_controller_state_update(SYNCHRO_MODE, None)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self.panel.modes <= 1:
            return ()
        return (ControllerSelectSpec(
            "svenson_mode", "richmat_classic_mode", _REMOTE_MODE,
            tuple(str(mode) for mode in range(self.panel.modes)), self._select_mode,
            available_fn=lambda c: require_controller(c, SvenSonController)._framed_mode_available,
        ),)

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
        }

    @property
    def reconnect_for_explicit_stop(self) -> bool:
        return False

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

    async def _tap(self, code: int, *, save: bool = False, long_press: bool = False) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        if long_press or (save and not self.panel.separate_save):
            tick = self.motor_pulse_settings()[1]
            threshold = tick if self.panel.armed_save else p.SAVE_MS // tick * tick
            await cancellable(asyncio.sleep(threshold / 1000), cancel)
        loop = asyncio.get_running_loop()
        release_delay = p.HELD_RELEASE_MS if save and self.panel.armed_save else p.TAP_RELEASE_MS
        release_at: float | None = None
        send_end = super()._release_on

        def mark_attempt() -> None:
            nonlocal release_at
            release_at = loop.time() + release_delay / 1000

        async def release() -> None:
            if release_at is None:
                return
            await asyncio.sleep(max(0, release_at - loop.time()))
            self._current_link(link)
            await send_end(link)
            if context is not None:
                context.cleanup_stop_sent = True
                self._cleanup_context = context

        async with self.releasing(release):
            await self._write_on(link, self._encode(link, code), cancel, before_write=mark_attempt)

    async def _recall(self, code: int) -> None:
        if code in self.panel.held_recall:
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
        return self.supports_memory_presets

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
        return self.is_memory_slot_recallable(memory_num)

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(slot for slot, pair in enumerate(self.panel.memory, 1) if pair is not None)

    async def preset_memory(self, memory_num: int) -> None:
        if (pair := self._memory_pair(memory_num)) is None:
            raise self.not_supported(f"Memory {memory_num}")
        await self._recall(pair[0])

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if (pair := self._memory_pair(memory_num)) is None:
            raise self.not_supported(f"Memory {memory_num}")
        await self._tap(pair[1], save=True)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return (_COMBINED_RAISE,) if self.panel.combined_raise is not None else ()

    async def hold_control(self, control: str, duration_ms: int) -> None:
        code = self.panel.combined_raise
        if control != _COMBINED_RAISE or code is None:
            raise self.not_supported("combined raise")
        await self._move_with_stop(code, duration_ms=duration_ms)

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
        return bool(self.panel.massage or self.panel.massage_power)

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
        return p.MASSAGE_TIMERS if self.panel.timers else {}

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
        return self.layout == "E3RM"

    async def set_synchro(self, enabled: bool) -> None:
        if not self.supports_synchro:
            await super().set_synchro(enabled)
            return
        link = self._current_link()
        with self.sent_state(SYNCHRO_MODE(enabled), is_current=lambda: self._link is link):
            await self._tap(0xBC if enabled else 0xBD)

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
        with target.sent_state(_MASSAGE_ON(enabled), is_current=lambda: target._link is link):
            await target._tap(pair[0] if enabled else pair[1], long_press=not enabled)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            save_button(
                f"svenson_save_{key}",
                f"Save {label}",
                partial(self._button, code=preset[1], save=True),
                enforce_confirmation=True,
            )
            for key, label, preset in (
                ("zero_g", "zero gravity", self.panel.zero_g),
                ("anti_snore", "anti-snore", self.panel.anti_snore),
                ("tv", "TV", self.panel.tv),
                ("lounge", "lounge", self.panel.lounge),
            )
            if preset is not None
        ]
        if self.layout in p.RESET_LAYOUTS:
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
            )
            assert recall is not None
            buttons.extend((recall, save_button(
                "svenson_save_alternate_preset", f"Save {label.lower()}",
                partial(self._button, code=0x2C, save=True), enforce_confirmation=True,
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
            )
            for slot, pair in enumerate(self.panel.memory, 1)
            if pair is not None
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
            ):
                buttons.append(spec)
        return tuple(buttons)
