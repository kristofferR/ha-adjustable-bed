"""Intellibed movement, presets, massage and lighting."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextvars import Context
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak import BleakClient
from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.exceptions import HomeAssistantError

from ...card import CARD_LIGHTING, CARD_MASSAGE
from ...command_scheduler import CommandKind, note_frame_skipped
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...profiles.intellibed import (
    COLOR_OFFSETS_MS,
    HHC_TIMER_FINISH_MS,
    HHC_TIMER_INCREMENT,
    MOVE_INTERVAL_MS,
    PROFILES,
    Profile,
)
from ...state_keys import MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_ON, massage_intensity
from ..base import BedController, ProfileExecution, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from ..running_position import RunningPosition

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

_LEVEL_ACTIONS: Final = {
    "head": ("head_off", "head_low", "head_medium", "head_high"),
    "foot": ("feet_off", "feet_low", "feet_medium", "feet_high"),
}
_RELATIVE_ACTIONS: Final = {
    "head": ("head_up", "head_down"),
    "foot": ("feet_up", "feet_down"),
}
LIGHT_COLOR: Final = StateKey[str | None]("intellibed_light_color")


@dataclass(frozen=True, slots=True)
class Link:
    client: BleakClient
    write: BleakGATTCharacteristic
    notify: BleakGATTCharacteristic


async def press(controller: BedController, variant: str, action: str) -> None:
    # A stale entity's callable must never operate a replacement profile.
    if not isinstance(controller, IntellibedController) or controller.profile.key != variant:
        raise invalid("option_unavailable")
    await controller.press(action)


async def set_level(controller: BedController, value: float, *, zone: str) -> None:
    if (
        not isinstance(controller, IntellibedController)
        or controller.profile.key != "hhc"
        or zone not in _LEVEL_ACTIONS
        or isinstance(value, bool)
        or value not in range(4)
    ):
        raise invalid("option_unavailable")
    await controller.press(_LEVEL_ACTIONS[zone][int(value)])


async def select_color(controller: BedController, option: str) -> None:
    if not isinstance(controller, IntellibedController):
        raise invalid("option_unavailable")
    await controller.set_color(option)


class IntellibedController(ProfileExecution[Profile], RunningPosition):
    """One explicitly selected receiver and its subscribed link."""

    def __init__(self, coordinator: AdjustableBedCoordinator, variant: str) -> None:
        super().__init__(coordinator)
        if variant not in PROFILES:
            raise ValueError("Choose the Intellibed OLD or HHC remote explicitly")
        self.profile = PROFILES[variant]
        self.position_frames = frozenset(
            self.profile.encode(preset) for preset in self.profile.presets.values()
        )
        self.motor_frames = frozenset(
            self.profile.encode(move) for move in self.profile.movements.values()
        )
        self._link: Link | None = None
        self._subscription: object | None = None
        self._report: bytes | None = None
        self._report_revision = 0
        self._timer: asyncio.Task[None] | None = None

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_lights(self) -> bool:
        return self.profile.key == "hhc"

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    async def lights_on(self) -> None:
        await self.press("light_on")

    async def lights_off(self) -> None:
        await self.press("light_off")

    @property
    def supports_motor_control(self) -> bool:
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return True

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 0

    async def preset_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def timed(axis: str, controller: BedController, up: bool, duration_ms: int):
            action = f"{axis}_{'up' if up else 'down'}"
            return require_controller(controller, IntellibedController)._move(action, duration_ms)

        return tuple(
            replace(spec, timed_move_fn=partial(timed, spec.key))
            for spec in super().motor_control_specs
            if spec.key in ("back", "legs")
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def control_characteristic_uuid(self) -> str:
        return self.profile.write_uuid

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def requires_persistent_connection(self) -> bool:
        return self._timer is not None or super().requires_persistent_connection

    def _role(self, client: BleakClient, service: str, uuid: str) -> BleakGATTCharacteristic:
        matches = [
            c
            for s in client.services
            if s.uuid.lower() == service
            for c in s.characteristics
            if c.uuid.lower() == uuid
        ]
        if len(matches) != 1:
            raise ValueError(f"Intellibed requires one {uuid} under {service}")
        return matches[0]

    def _live(self, expected: Link | None = None) -> Link:
        link = self._link
        if (
            link is None
            or expected is not None
            and link is not expected
            or self.client is not link.client
            or not link.client.is_connected
            or self._coordinator.controller is not self
        ):
            raise BedNotConnectedError
        p = self.profile
        if (
            self._role(link.client, p.write_service, p.write_uuid) is not link.write
            or self._role(link.client, p.notify_service, p.notify_uuid) is not link.notify
        ):
            raise BedNotConnectedError
        if "write" not in link.write.properties or "notify" not in link.notify.properties:
            raise BedNotConnectedError
        return link

    async def async_discover_capabilities(self) -> None:
        self.on_disconnect()
        client = self.client
        if client is None or not client.is_connected:
            raise BedNotConnectedError
        p = self.profile
        write = self._role(client, p.write_service, p.write_uuid)
        notify = self._role(client, p.notify_service, p.notify_uuid)
        if "write" not in write.properties or "notify" not in notify.properties:
            raise ValueError("Intellibed requires write-with-response and notify properties")
        self._link = Link(client, write, notify)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._live()
        token = object()
        self._subscription = token
        self._report = None
        self._clear_assumed_state()

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if self._subscription is not token or sender is not link.notify:
                return
            try:
                self._live(link)
            except BedNotConnectedError, ValueError:
                return
            raw = bytes(data)
            self.forward_raw_notification(sender.uuid, raw)
            # No header/checksum or position unit is established. Keep the raw
            # fields diagnostic, including HHC's notification/UI UUID mismatch.
            self._report = raw
            self._report_revision += 1

        try:
            await link.client.start_notify(link.notify, receive)
            self._live(link)
            if self._subscription is not token:
                raise BedNotConnectedError
        except BaseException:
            if self._subscription is token:
                self.on_disconnect()
            raise

    async def stop_notify(self) -> None:
        link, self._subscription = self._link, None
        self._report = None
        self._clear_assumed_state()
        if (
            link is not None
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.controller is self
        ):
            await link.client.stop_notify(link.notify)

    def on_disconnect(self) -> None:
        self._link = None
        self._subscription = None
        self._report = None
        self._report_revision = 0
        self._clear_assumed_state()

    def _clear_assumed_state(self) -> None:
        updates = [UNDER_BED_LIGHTS_ON(None)]
        if self.profile.key == "hhc":
            self._cancel_timer()
            updates.append(MASSAGE_TIMER_MINUTES(None))
            updates.extend(massage_intensity(zone)(None) for zone in _LEVEL_ACTIONS)
            updates.append(LIGHT_COLOR(None))
        self.forward_controller_state_updates(*updates)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        raw = self._report if self._subscription is not None else None
        try:
            self._live()
        except BedNotConnectedError, ValueError:
            raw = None
        return {
            "variant": self.profile.key,
            "notify_uuid": self.profile.notify_uuid,
            "ui_notify_uuid": self.profile.ui_notify_uuid,
            "report_revision": self._report_revision,
            "raw_status": raw.hex() if raw is not None else None,
            "raw_fields": (
                {"head": raw[7], "feet": raw[8], "light": raw[13], "timer": raw[14]}
                if raw is not None and len(raw) >= 15
                else None
            ),
        }

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        if self.profile.key != "hhc":
            return ()
        return tuple(
            ControllerNumberSpec(
                f"intellibed_hhc_massage_{zone}_intensity",
                f"massage_{zone}_intensity",
                massage_intensity(zone),
                0,
                3,
                1,
                partial(set_level, zone=zone),
                assumed_state=True,
                card=CARD_MASSAGE,
            )
            for zone in _LEVEL_ACTIONS
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = unique_buttons(
            catalog_button(
                f"intellibed_{self.profile.key}_{key}",
                action.label,
                partial(press, variant=self.profile.key, action=key),
                kind=Kind.LIGHT if action.light else Kind.MASSAGE,
                combine_sides=False,
            )
            for key, action in self.profile.actions.items()
            if not (
                self.profile.key == "hhc"
                and (key in ("light_on", "light_off")
                     or any(key in actions for actions in _LEVEL_ACTIONS.values()))
            )
        )
        if self.profile.timers:
            async def increase(controller: BedController) -> None:
                await require_controller(controller, IntellibedController).increase_massage_timer()

            buttons = unique_buttons((*buttons, catalog_button(
                "intellibed_hhc_timer_cycle", "Increase massage timer", increase,
                kind=Kind.MASSAGE, combine_sides=False,
            )))
        return buttons

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self.profile.colors:
            return ()
        return (
            ControllerSelectSpec(
                "intellibed_hhc_light_color",
                "intellibed_hhc_light_color",
                LIGHT_COLOR,
                tuple(self.profile.colors),
                select_color,
                card=CARD_LIGHTING,
            ),
        )

    def _subscribed_link(self) -> tuple[Link, object]:
        link = self._live()
        token = self._subscription
        if token is None:
            raise BedNotConnectedError
        return link, token

    def _validate_subscription(self, link: Link, token: object) -> None:
        self._live(link)
        if self._subscription is not token:
            raise BedNotConnectedError

    def _subscription_is_current(self, link: Link, token: object) -> bool:
        try:
            self._validate_subscription(link, token)
        except (BedNotConnectedError, ValueError):
            return False
        return True

    def motor_pulse_settings(self) -> tuple[int, int]:
        repeats, _ = super().motor_pulse_settings()
        return repeats, MOVE_INTERVAL_MS

    async def _move(self, action: str, duration_ms: int | None = None) -> None:
        link, token = self._subscribed_link()
        cancel = self._coordinator.cancel_command
        repeats, interval_ms = self.motor_pulse_settings()
        if (count := self.leased_hold_refreshes(interval_ms)) is not None:
            repeats = count
        elif duration_ms is not None:
            repeats = self.timed_move_repeat_count(duration_ms, interval_ms)
        frame = self.profile.encode(self.profile.movements[action])
        loop = asyncio.get_running_loop()
        for index in range(repeats):
            if cancel.is_set():
                break
            next_tick = loop.time() + interval_ms / 1000
            await self._write_on_link(frame, cancel, link, token)
            if index + 1 < repeats:
                await cancellable(asyncio.sleep(max(0.0, next_tick - loop.time())), cancel)
        # The app releases by ending its refresh loop.

    async def move_head_up(self) -> None:
        await self._move("back_up")

    async def move_head_down(self) -> None:
        await self._move("back_down")

    async def move_feet_up(self) -> None:
        await self._move("legs_up")

    async def move_feet_down(self) -> None:
        await self._move("legs_down")

    move_back_up = move_head_up
    move_back_down = move_head_down
    move_legs_up = move_feet_up
    move_legs_down = move_feet_down

    async def _preset(self, key: str) -> None:
        link, token = self._subscribed_link()
        await self._write_on_link(
            self.profile.encode(self.profile.presets[key]), self._coordinator.cancel_command,
            link, token,
        )

    async def preset_flat(self) -> None:
        await self._preset("flat")

    async def preset_tv(self) -> None:
        await self._preset("tv")

    async def preset_zero_g(self) -> None:
        await self._preset("zero_g")

    async def preset_lounge(self) -> None:
        await self._preset("lounge")

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage_timer

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.profile.timers)

    @property
    def massage_timer_is_assumed(self) -> bool:
        return self.supports_massage_timer

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def massage_timer_options(self) -> list[int]:
        return list(self.profile.timers)

    def _cancel_timer(self) -> None:
        task, self._timer = self._timer, None
        if task is not None:
            task.cancel()

    async def increase_massage_timer(self) -> None:
        if not self.profile.timers:
            raise invalid("option_unavailable")
        link, token = self._subscribed_link()
        await self._write_on_link(HHC_TIMER_INCREMENT, self._coordinator.cancel_command, link, token)

    async def set_massage_timer(self, minutes: int) -> None:
        setting = self.profile.timers.get(minutes)
        if setting is None:
            raise invalid("option_unavailable")
        self._coordinator.require_persistent_command_connection("intellibed_timer_concurrent")
        link, token = self._subscribed_link()
        cancel = self._coordinator.cancel_command
        current = partial(self._subscription_is_current, link, token)
        await cancellable(asyncio.sleep(setting.delay_ms / 1000), cancel)

        def launch() -> asyncio.Task[None]:
            return self._coordinator.entry.async_create_background_task(
                self._coordinator.hass, self._expire_timer(link, token, minutes),
                name="Intellibed massage timer",
            )

        def delivered() -> None:
            if current():
                self._cancel_timer()
                self._timer = Context().run(launch)

        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=current):
            await self._write_on_link(
                self.profile.encode(setting), cancel, link, token, on_write=delivered,
            )

    async def _expire_timer(self, link: Link, token: object, minutes: int) -> None:
        task = asyncio.current_task()
        current = partial(self._subscription_is_current, link, token)

        def admitted() -> bool:
            return self._timer is task and current()

        off = False

        async def turn_off(controller: BedController) -> None:
            nonlocal off
            if controller is not self or not admitted():
                return
            cancel = self._coordinator.cancel_command
            for zone in _LEVEL_ACTIONS:
                action = self.profile.actions[_LEVEL_ACTIONS[zone][0]]
                with self.sent_state(massage_intensity(zone)(0), is_current=current):
                    await self._write_on_link(self.profile.encode(action), cancel, link, token)
            off = not cancel.is_set()

        try:
            await asyncio.sleep(minutes * 60 + HHC_TIMER_FINISH_MS / 1000)
            # The bed has no timer of its own. A motor's Stop drops whatever is
            # queued behind the movement, this too, so ask until it went out.
            while admitted() and not off:
                await self._coordinator.async_execute_controller_command(
                    turn_off, cancel_running=False, kind=CommandKind.SAFETY, admit_if=admitted,
                )
                if not off:
                    await asyncio.sleep(1)
        except (HomeAssistantError, TimeoutError) as error:
            _LOGGER.debug("Intellibed timer expiry did not finish: %s", error)
        finally:
            if self._timer is task:
                self._timer = None
                if current():
                    self.forward_controller_state_update(MASSAGE_TIMER_MINUTES, None)
                    self._coordinator.resume_disconnect_timer()

    async def set_color(self, option: str) -> None:
        color = self.profile.colors.get(option)
        if color is None:
            raise invalid("option_unavailable")
        link, token = self._subscribed_link()
        current = partial(self._subscription_is_current, link, token)
        event = self._coordinator.cancel_command
        # Use the explicit power-on branch, independent of the app's local toggle.
        frames = (self.profile.encode(self.profile.actions["light_on"]), *color.frames())
        loop = asyncio.get_running_loop()
        started = loop.time()
        for index, (offset, frame) in enumerate(zip(COLOR_OFFSETS_MS, frames, strict=True)):
            submitted = False

            def submitted_frame() -> None:
                nonlocal submitted
                submitted = True

            updates = ()
            if index == 0:
                updates = (UNDER_BED_LIGHTS_ON(True), LIGHT_COLOR(None))
            elif index == len(frames) - 1:
                updates = (LIGHT_COLOR(option),)

            try:
                with self.sent_state(*updates, is_current=current):
                    delay = started + offset / 1000 - loop.time()
                    if delay > 0:
                        await cancellable(asyncio.sleep(delay), event)
                    await self._write_on_link(frame, event, link, token, on_submit=submitted_frame)
            except asyncio.CancelledError:
                if not submitted or index < len(frames) - 1:
                    note_frame_skipped()
                raise

    async def press(self, action: str) -> None:
        if action not in self.profile.actions:
            raise invalid("option_unavailable")
        link, token = self._subscribed_link()
        value = self.profile.actions[action]
        event = self._coordinator.cancel_command
        if value.delay_ms:
            await cancellable(asyncio.sleep(value.delay_ms / 1000), event)
        self._validate_subscription(link, token)

        updates = []
        if self.profile.key == "hhc":
            if action in ("light_on", "light_off"):
                updates.extend((UNDER_BED_LIGHTS_ON(action == "light_on"), LIGHT_COLOR(None)))
            for zone, actions in _LEVEL_ACTIONS.items():
                if action in actions:
                    updates.append(massage_intensity(zone)(actions.index(action)))
                elif action in _RELATIVE_ACTIONS[zone]:
                    updates.append(massage_intensity(zone)(None))
                elif action == "massage_off":
                    updates.append(massage_intensity(zone)(0))
            if action == "massage_off":
                updates.append(MASSAGE_TIMER_MINUTES(None))
        with self.sent_state(*updates, is_current=partial(self._subscription_is_current, link, token)):
            await self.write_command(self.profile.encode(value), cancel_event=event)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if repeat_count != 1 or command not in {
            self.profile.encode(action) for action in self.profile.actions.values()
        }:
            raise invalid("option_unavailable")
        link, token = self._subscribed_link()
        off = self._timer is not None and command == self.profile.encode(self.profile.actions["massage_off"])
        await self._write_on_link(command, cancel_event, link, token, on_write=self._cancel_timer if off else None)

    async def _write_on_link(
        self,
        command: bytes,
        cancel_event: asyncio.Event | None,
        link: Link,
        token: object,
        *,
        on_submit: Callable[[], None] | None = None,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        # PROPERTY_WRITE is required by the app. HA uses the acknowledged path;
        # the app's retained Android write type is not hardware-verified.
        await self._write_gatt_with_retry(
            link.write.uuid,
            command,
            cancel_event=cancel_event,
            response=True,
            characteristic=link.write,
            expected_client=link.client,
            before_write=partial(self._validate_subscription, link, token),
            settle_write=True,
            on_submit=on_submit,
            on_write=on_write,
        )

    async def stop_all(self) -> None:
        if not self._position_may_run:
            return
        link, token = self._subscribed_link()
        frame = self.profile.encode(self.profile.movements["back_up"])
        await self._press_then_stop(
            partial(self._write_on_link, frame, asyncio.Event(), link, token),
            None,
            repeat=True,
            interval_s=MOVE_INTERVAL_MS / 1000,
        )

    async def _end_hold(self) -> None:
        """The coordinator cancels held refresh without a wire STOP."""

    move_head_stop = move_back_stop = move_feet_stop = move_legs_stop = _end_hold


async def build_controller(ctx: BuildContext) -> BedController:
    return IntellibedController(ctx.coordinator, ctx.variant or "")
