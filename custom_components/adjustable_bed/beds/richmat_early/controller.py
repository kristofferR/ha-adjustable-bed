"""The five early Richmat remote apps: one remote layout over one key table."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import replace
from functools import cached_property, partial
from typing import TYPE_CHECKING, Any, Final

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import memory_card
from ...codec import richmat as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import BED_TYPE_RICHMAT_CLASSIC_APPS, CONF_PRODUCT_TYPE
from ...errors import BedNotConnectedError, invalid
from ...profiles import richmat_early as p
from ...profiles.richmat_stop import StopKeys
from ...state_keys import MASSAGE_TIMER_MINUTES
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, save_button
from ..entity_specs import ControllerButtonSpec, ControllerHoldSpec, MotorControlSpec
from ..lifecycle import CapabilitySnapshotPolicy
from ..richmat.fixed import FixedRichmatAppController, _Link
from ..richmat_classic import protocol as settings
from ..richmat_classic.resource_protocol import alarm_action

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ...profiles.richmat import Button
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_PREFIX: Final = "richmat_early_"
_SNAPSHOT: Final = "nordic"
# The generic access and attribute services come first in the app's service list.
_GENERIC_SERVICES: Final = (
    "00001800-0000-1000-8000-00805f9b34fb",
    "00001801-0000-1000-8000-00805f9b34fb",
)
_ALARM_SET: Final = codec.frame(codec.BED, 0x07, 0x01, 0x01)
_ALARM_CLEARED: Final = codec.frame(codec.BED, 0x07, 0x01, 0x02)
# The base class's own movement methods follow the remote's main motor pairs.
_BASE_BUTTONS: Final[tuple[tuple[tuple[str, ...], Button, Button], ...]] = (
    (("head_back", "back", "head"), "head_up", "head_down"),
    (("legs",), "feet_up", "feet_down"),
    (("back_legs",), "head_feet_up", "head_feet_down"),
    (("pillow",), "pillow_up", "pillow_down"),
    (("lumbar",), "lumbar_up", "lumbar_down"),
)


def select_link(client: BleakClient, app: p.EarlyApp) -> _Link:
    """Take the app's service and characteristics, which it finds by position.

    The app reads the third service. A host adapter may leave out the generic
    services, so its list is counted without the ones it does not show.
    """
    services = sorted(client.services, key=lambda service: service.handle)
    listed = {service.uuid.lower() for service in services}
    position = 2 - sum(uuid not in listed for uuid in _GENERIC_SERVICES)
    if position >= len(services) or services[position].uuid.lower() in _GENERIC_SERVICES:
        raise BedNotConnectedError("richmat_early_gatt")
    chars = sorted(services[position].characteristics, key=lambda char: char.handle)
    if len(chars) < 2:
        raise BedNotConnectedError("richmat_early_gatt")
    first, second = chars[:2]
    # A writable second characteristic takes bare characters; otherwise the
    # first one takes frames. The first two apps know only bare characters.
    nordic = not app.framed or "write" in second.properties
    tx, rx = (second, first) if nordic else (first, second)
    if not {"write", "write-without-response"} & set(tx.properties):
        raise BedNotConnectedError("richmat_early_gatt")
    notify: BleakGATTCharacteristic | None = (
        rx if app.framed and "notify" in rx.properties else None
    )
    return _Link(client, tx, notify, nordic)


class EarlyRemoteController(FixedRichmatAppController):
    """One layout's keys, as the bed's connection carries them."""

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, app: str, layout: str, nordic: bool
    ) -> None:
        self.app = p.APPS[app]
        self.layout = layout
        self.remote = p.remote(app, layout, nordic=nordic)
        self._nordic = nordic
        self._app_key = app
        self._alarm_actions = p.alarm_actions(app, layout)
        self._alarm_ready = asyncio.Event()
        self._alarm_stored: bool | None = None
        self._prefix_due = False
        codes: dict[Button, int] = {}
        for axes, up, down in _BASE_BUTTONS:
            pair = next((self.remote.axes[axis] for axis in axes if axis in self.remote.axes), None)
            if pair is not None and pair[1] is not None:
                codes[up], codes[down] = pair[0], pair[1]
        super().__init__(
            coordinator, replace(p.PROFILE, codes=codes), (), gatt_error_key="richmat_early_gatt"
        )

    # The connection

    async def async_on_connect(self, session: ControllerSession) -> None:
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        link = select_link(client, self.app)
        if link.single is not self._nordic or not self.remote:
            raise BedNotConnectedError("richmat_early_wire")
        self._link = link
        if link.notify is None:
            return
        await session.async_start_notify()
        if not link.single:
            await self._write_on(link, p.HELLO, asyncio.Event(), track_command_write=False)
            await asyncio.sleep(p.HELLO_SETTLE_MS / 1000)

    async def async_after_connect(self, session: ControllerSession) -> None:
        if session.is_current():
            session.persist_capability_snapshot()

    def _reset_notification_state(self) -> None:
        self._alarm_ready.clear()
        self._alarm_stored = None

    def on_disconnect(self) -> None:
        super().on_disconnect()
        if self.remote.timers:
            self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, None)

    def _receive_notification(self, sender: str, data: bytes) -> None:
        super()._receive_notification(sender, data)
        if data == p.ALARM_REPLY:
            self._alarm_ready.set()
        elif data in (_ALARM_SET, _ALARM_CLEARED):
            self._alarm_stored = data == _ALARM_SET

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        # The connection decides which keys exist, so remember it for a bed that is away.
        return CapabilitySnapshotPolicy(deferred_reload=True) if self.app.framed else None

    def capability_snapshot(self) -> dict[str, object] | None:
        return {_SNAPSHOT: self._nordic} if self.app.framed and self._link is not None else None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app": self._app_key,
            "layout": self.layout,
            "commands": "bare" if self._nordic else "framed",
            "alarm_capable": self._alarm_ready.is_set(),
            "alarm_stored": self._alarm_stored,
        }

    # Presses

    @cached_property
    def stop_keys(self) -> StopKeys:
        # These apps only name 47 "massage off", and none of them stops the bed with it.
        axes, presets = self.remote.axes, self.remote.presets.values()
        ups = [axes[axis][0] for axis in p.AXES if axis in axes]
        return StopKeys(
            all_off=False,
            tap=ups[0] if ups else None,
            motors=frozenset(code for pair in axes.values() for code in pair if code is not None),
            positions=frozenset(preset.recall.code for preset in presets),
        )

    async def _write_on(
        self,
        link: _Link,
        command: bytes,
        cancel: asyncio.Event,
        *,
        before_write: Callable[[], None] | None = None,
        track_command_write: bool = True,
    ) -> None:
        write = partial(
            super()._write_on,
            link,
            cancel=cancel,
            before_write=before_write,
            track_command_write=track_command_write,
        )
        if self._prefix_due:
            self._prefix_due = False
            await write(p.PREFIX)
        await write(command)

    async def _press(self, press: Coroutine[Any, Any, None]) -> None:
        """Run one press, which BERM and THRM announce with a single ``m``."""
        self._prefix_due = self.remote.prefixed
        try:
            await press
        finally:
            self._prefix_due = False

    async def _move_with_stop(self, command_byte: int, *, duration_ms: int | None = None) -> None:
        await self._press(super()._move_with_stop(command_byte, duration_ms=duration_ms))

    async def _tap(self, code: int, *, writes: int = 1, release: bool = True) -> None:
        """Write a key once, or as often as the app does, then release it one pass later."""
        link = self._current_link()
        context = current_command_context()
        cancel = self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        release_at: float | None = None

        def mark_attempt() -> None:
            nonlocal release_at
            release_at = loop.time() + p.TICK_MS / 1000

        async def end() -> None:
            if release and release_at is not None:
                await asyncio.sleep(max(0, release_at - loop.time()))
                await self._release_hold(link, context)

        async def press() -> None:
            for _ in range(writes):
                await self._write_on(
                    link, self._encode(link, code), cancel, before_write=mark_attempt
                )

        async with self.releasing(end):
            await self._press(press())

    @staticmethod
    async def _press_key(controller: BedController, *, key: str, writes: int | None = None) -> None:
        target = require_controller(controller, EarlyRemoteController)
        if (command := target.remote.buttons.get(key)) is None:
            raise target.not_supported(key)
        await target._tap(command.code, writes=writes or command.writes)

    # Motors

    @property
    def supports_motor_control(self) -> bool:
        return bool(self.motor_control_specs)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                p.AXES[axis],
                partial(self._move_axis, axis=axis, up=True),
                partial(self._move_axis, axis=axis, up=False),
                lambda controller: controller.stop_all(),
                timed_move_fn=partial(self._move_axis_timed, axis=axis),
                stop_scope="side",
            )
            for axis, (_up, down) in self.remote.axes.items()
            if down is not None
        )

    @staticmethod
    async def _move_axis(
        controller: BedController, *, axis: str, up: bool, duration_ms: int | None = None
    ) -> None:
        # An entity outlives the connection it was made on, and a key's code can
        # differ on the next one, so the live remote's own code is sent.
        target = require_controller(controller, EarlyRemoteController)
        code = target.remote.axes.get(axis, (None, None))[0 if up else 1]
        if code is None:
            raise target.not_supported(axis)
        await target._move_with_stop(code, duration_ms=duration_ms)

    @staticmethod
    async def _move_axis_timed(
        controller: BedController, up: bool, duration_ms: int, *, axis: str
    ) -> None:
        await EarlyRemoteController._move_axis(
            controller, axis=axis, up=up, duration_ms=duration_ms
        )

    # Presets and memories

    def _preset(self, name: str) -> p.Preset:
        if (preset := self.remote.presets.get(name)) is None:
            raise self.not_supported(name)
        return preset

    async def _recall_preset(self, name: str) -> None:
        preset = self._preset(name)
        recall = preset.recall
        if recall.held:
            await self._move_with_stop(recall.code)
        elif not preset.long_press:
            await self._tap(recall.code, writes=recall.writes)
        elif self._nordic:
            await self._tap(recall.code, writes=self.app.burst)
        else:
            await self._tap(recall.code, writes=self.app.framed_recalls, release=False)

    async def _save_preset(self, name: str) -> None:
        save = self._preset(name).save
        if save is None:
            raise self.not_supported(name)
        # AppRMControl also recalls the preset after a framed save. That is left
        # out, so that a save never starts a movement.
        await self._tap(
            save.code, writes=self.app.burst if self._nordic else 1, release=self._nordic
        )

    @property
    def supports_preset_flat(self) -> bool:
        return "flat" in self.remote.presets

    @property
    def supports_preset_zero_g(self) -> bool:
        return "zero_g" in self.remote.presets

    @property
    def supports_preset_anti_snore(self) -> bool:
        return "anti_snore" in self.remote.presets

    @property
    def supports_preset_tv(self) -> bool:
        return "tv" in self.remote.presets

    @property
    def supports_preset_lounge(self) -> bool:
        return "lounge" in self.remote.presets

    async def preset_flat(self) -> None:
        await self._recall_preset("flat")

    async def preset_zero_g(self) -> None:
        await self._recall_preset("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._recall_preset("anti_snore")

    async def preset_tv(self) -> None:
        await self._recall_preset("tv")

    async def preset_lounge(self) -> None:
        await self._recall_preset("lounge")

    @property
    def memory_slot_count(self) -> int:
        return sum(name in self.remote.presets for name in p.MEMORIES)

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self.memory_slots_programmed_by_presets)

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return memory_num in self.memory_slots_programmed_by_presets

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(
            slot
            for slot, name in enumerate(p.MEMORIES, 1)
            if (preset := self.remote.presets.get(name)) is not None and preset.save is not None
        )

    async def preset_memory(self, memory_num: int) -> None:
        await self._recall_preset(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self._save_preset(f"memory_{memory_num}")

    @property
    def _held_controls(self) -> dict[str, int]:
        """The keys the app repeats while held that are not half of a motor pair."""
        return {
            **{name: preset.recall.code for name, preset in self.remote.presets.items() if preset.recall.held},
            **{f"{axis}_up": up for axis, (up, down) in self.remote.axes.items() if down is None},
        }

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(self._held_controls)

    def standard_button_hold_spec(self, key: str) -> ControllerHoldSpec | None:
        control = key.removeprefix("preset_")
        return ControllerHoldSpec(control) if control in self._held_controls else None

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if (code := self._held_controls.get(control)) is None:
            raise self.not_supported(control)
        await self._move_with_stop(code, duration_ms=duration_ms)

    # Light

    @property
    def supports_lights(self) -> bool:
        return "light" in self.remote.buttons

    @property
    def supports_discrete_light_control(self) -> bool:
        """Two remotes switch between an on and an off key, and ZRA0 prints them."""
        return {"light", "light_off"} <= self.remote.buttons.keys()

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.supports_lights and not self.supports_discrete_light_control

    async def lights_toggle(self) -> None:
        await self._press_key(self, key="light")

    async def lights_on(self) -> None:
        await self._press_key(self, key="light")

    async def lights_off(self) -> None:
        await self._press_key(
            self, key="light_off" if self.supports_discrete_light_control else "light"
        )

    # Massage: every key the remote prints is its own button.

    @property
    def supports_massage(self) -> bool:
        return bool(self.remote.timers) or any(
            shape[1] is Kind.MASSAGE and key in self.remote.buttons
            for key, shape in p.BUTTONS.items()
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
        return bool(self.remote.timers)

    @property
    def massage_timer_options(self) -> list[int]:
        return sorted(self.remote.timers)

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        if minutes not in self.remote.timers:
            raise self.not_supported("massage timer")
        link = self._current_link()
        with self.sent_state(
            MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._link is link
        ):
            await self._tap(self.remote.timers[minutes])

    # Buttons

    @staticmethod
    async def _recall_named(controller: BedController, *, name: str) -> None:
        await require_controller(controller, EarlyRemoteController)._recall_preset(name)

    @staticmethod
    async def _save_named(controller: BedController, *, name: str) -> None:
        await require_controller(controller, EarlyRemoteController)._save_preset(name)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        presets, keys = self.remote.presets, self.remote.buttons
        specs: list[ControllerButtonSpec | None] = [
            catalog_button(
                f"{_PREFIX}{axis}_up",
                "Back and legs up",
                partial(self._move_axis, axis=axis, up=True),
                kind=Kind.MOTOR,
                invalidates_position=True,
                hold=ControllerHoldSpec(f"{axis}_up"),
            )
            for axis, (_up, down) in self.remote.axes.items()
            if down is None
        ]
        for name, label in p.NAMED_PRESETS.items():
            if name in presets:
                specs.append(
                    catalog_button(
                        f"{_PREFIX}{name}",
                        label,
                        partial(self._recall_named, name=name),
                        kind=Kind.PRESET,
                        invalidates_position=True,
                        hold=ControllerHoldSpec(name) if presets[name].recall.held else None,
                    )
                )
        for name, label in {**p.STANDARD_PRESETS, **p.NAMED_PRESETS}.items():
            if name in presets and presets[name].save is not None:
                title = label if name in p.STANDARD_PRESETS else label[0].lower() + label[1:]
                specs.append(
                    save_button(
                        f"{_PREFIX}save_{name}",
                        f"Save {title}",
                        partial(self._save_named, name=name),
                        enforce_confirmation=True,
                    )
                )
        for slot in sorted(self.memory_slots_programmed_by_presets):
            specs.append(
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
            )
        for key, (label, kind) in p.BUTTONS.items():
            if key in keys:
                specs.append(
                    catalog_button(
                        f"{_PREFIX}{key}", label, partial(self._press_key, key=key), kind=kind
                    )
                )
        if "light_off" in keys and not self.supports_discrete_light_control:
            specs.append(
                catalog_button(
                    f"{_PREFIX}light_off",
                    "Turn under-bed light off",
                    partial(self._press_key, key="light_off"),
                    kind=Kind.LIGHT,
                )
            )
        for key, label, writes in (
            # The next position key overwrites that position.
            ("set", "Program a position", None),
            ("reset", "Reset bed settings", self.app.burst),
        ):
            if key in keys:
                specs.append(
                    catalog_button(
                        f"{_PREFIX}{key}",
                        label,
                        partial(self._press_key, key=key, writes=writes),
                        kind=Kind.EXTRA,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                    )
                )
        if "p_key" in keys:
            # ONRM prints only a P on it. The vendor's later apps show massage off in
            # its place and name its code "massage off (old)".
            specs.append(
                catalog_button(
                    f"{_PREFIX}p_key",
                    "Massage off",
                    partial(self._press_key, key="p_key"),
                    kind=Kind.MASSAGE,
                )
            )
        return tuple(spec for spec in specs if spec is not None)

    # The bed's own alarm

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        capability = settings.alarm_capability(self._alarm_actions)
        return replace(capability, live_check=True) if capability is not None else None

    def _alarm_code(self, alarm: AlarmRequest) -> int:
        if not alarm.enabled:
            return 0
        try:
            return alarm_action(
                self._alarm_actions, settings.alarm_choices(self._alarm_actions, alarm)
            )
        except (KeyError, ValueError) as err:
            raise invalid("richmat_early_alarm") from err

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        self._alarm_code(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        """Ask the bed for its alarm, as the app does before it shows one."""
        link = self._current_link()
        if link.notify is None:
            raise invalid("richmat_early_no_alarm")
        if not self._alarm_ready.is_set():
            cancel = self._coordinator.cancel_command
            await self._write_on(link, p.ALARM_QUERY, cancel, track_command_write=False)
            try:
                async with asyncio.timeout(p.ALARM_REPLY_TIMEOUT_MS / 1000):
                    await cancellable(self._alarm_ready.wait(), cancel)
            except TimeoutError as err:
                raise invalid("richmat_early_no_alarm") from err
        self._current_link(link)

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._current_link()
        code = self._alarm_code(alarm)
        await self.check_alarm(alarm)
        # The app counts to the time of day and never sends a full day.
        minutes = (
            min(p.ALARM_MAX_MINUTES, alarm.minutes_until(dt_util.now())) if alarm.enabled else 0
        )
        cancel = self._coordinator.cancel_command
        for index, frame in enumerate(codec.countdown(minutes, code)):
            if index:
                try:
                    await cancellable(asyncio.sleep(p.ALARM_SPACING_MS / 1000), cancel)
                except asyncio.CancelledError:
                    note_frame_skipped()
                    raise
            await self._write_on(link, frame, cancel)


def _stored_nordic(stored: Mapping[str, Any] | None) -> bool:
    """The connection the bed last had. Before the first one, only the keys every bed takes."""
    return stored is not None and stored.get(_SNAPSHOT) is True


async def build_controller(ctx: BuildContext) -> EarlyRemoteController:
    """Build the layout's remote for the connected bed, or for the one it last was."""
    assert ctx.variant is not None
    app = p.APPS[ctx.variant]
    layout = ctx.data.get(CONF_PRODUCT_TYPE)
    if not isinstance(layout, str) or layout not in p.layouts(ctx.variant):
        raise invalid("richmat_classic_layout")
    if not app.framed:
        nordic = True
    elif ctx.client is not None and ctx.client.is_connected:
        nordic = select_link(ctx.client, app).single
    else:
        nordic = _stored_nordic(ctx.stored_capabilities(BED_TYPE_RICHMAT_CLASSIC_APPS))
    return EarlyRemoteController(ctx.coordinator, app=ctx.variant, layout=layout, nordic=nordic)
