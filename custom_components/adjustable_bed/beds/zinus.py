"""Direct BLE controls from the Zinus智能 M666 and B800 controllers."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from functools import partial
from inspect import isawaitable
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.const import CONF_ADDRESS

from ..app_session import app_session
from ..card import CARD_MASSAGE, memory_card
from ..codec import zinus_p2
from ..command_scheduler import (
    CommandContext,
    CommandOutcome,
    Delivery,
    current_command_context,
    delivered,
    note_frame_skipped,
)
from ..const import CONF_PROTOCOL_VARIANT, CONF_ZINUS_RECEIVER
from ..controller_state import StateKey
from ..errors import BedNotConnectedError, invalid
from ..profiles import zinus as app
from ..state_keys import UNDER_BED_LIGHTS_ON
from .base import BedController, require_controller
from .catalog_buttons import Kind, catalog_button, massage_button, save_button, unique_buttons
from .entity_specs import (
    ControllerButtonSpec,
    ControllerMotorHoldSpec,
    ControllerStateSensorSpec,
    MotorControlSpec,
)
from .running_position import RunningPosition

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator
    from ..execution import ExecutionCapabilities
    from .builder import BuildContext

_TIMER: Final = StateKey[str | None]("zinus_massage_timer")
_MOTOR_LABELS: Final = {
    # The app's fourth motor pushes the lumbar pad out (icon_incline_foot_up1).
    "combined": "combined_movement", "head": "head_tilt", "feet": "lumbar",
}
_WRITE_PROPERTIES: Final = frozenset(("write", "write-without-response"))
_NOTIFY_PROPERTIES: Final = frozenset(("notify", "indicate"))
_TEXT_LIMIT: Final = 4096
_WRITE_TIMEOUT: Final = 5.0


def _profile(address: str, data: Mapping[str, object], variant: object) -> app.Profile:
    if not app.receiver_confirmed(address, data.get(CONF_ZINUS_RECEIVER)):
        raise BedNotConnectedError("zinus_receiver")
    if not isinstance(variant, str) or variant not in app.PROFILES:
        raise BedNotConnectedError("zinus_model")
    return app.PROFILES[variant]


def _roles(
    client: BleakClient, address: str, profile: app.Profile
) -> tuple[BleakGATTCharacteristic, BleakGATTCharacteristic]:
    if not client.is_connected or client.address.casefold() != address.casefold():
        raise BedNotConnectedError("zinus_receiver")
    table = client.services
    services = [service for service in table if service.uuid == profile.service]
    if len(services) != 1:
        raise BedNotConnectedError("zinus_gatt")
    service = services[0]
    chars = service.characteristics
    if (
        len(chars) < 2
        or type(service.handle) is not int
        or not 0 < service.handle < 0xFFFF
        or len({char.uuid for char in chars}) != len(chars)
        or any(
            type(char.handle) is not int
            or not service.handle < char.handle <= 0xFFFF
            or table.get_characteristic(char.handle) is not char
            or char.service_handle != service.handle
            for char in chars
        )
    ):
        raise BedNotConnectedError("zinus_gatt")
    # Android's discovery enumerates characteristic declarations in ATT order.
    # Some clients expose the same table in a different container order.
    first, second, *rest = sorted(chars, key=lambda char: char.handle)
    writer, notifier = (first, second) if profile.response else (second, first)
    write_mode = "write" if profile.response else "write-without-response"
    if (
        write_mode not in writer.properties
        or not _NOTIFY_PROPERTIES.intersection(notifier.properties)
        or _NOTIFY_PROPERTIES.intersection(writer.properties)
        or _WRITE_PROPERTIES.intersection(notifier.properties)
        or any((_NOTIFY_PROPERTIES | _WRITE_PROPERTIES).intersection(char.properties) for char in rest)
    ):
        raise BedNotConnectedError("zinus_gatt")
    return writer, notifier


def verify_receiver(client: BleakClient, data: Mapping[str, object]) -> None:
    address = data.get(CONF_ADDRESS)
    if not isinstance(address, str):
        raise BedNotConnectedError("zinus_receiver")
    _roles(client, address, _profile(address, data, data.get(CONF_PROTOCOL_VARIANT)))


@dataclass(slots=True)
class _M666Cycle:
    timers: dict[str, str | None] = field(default_factory=lambda: {"HEAD": "00", "FOOT": "00"})
    level: str | None = "00"


def _next_code(current: str | None, choices: tuple[str, ...]) -> str:
    # After an uncertain write, re-establish the app's off setting explicitly.
    return choices[0] if current is None else choices[(choices.index(current) + 1) % len(choices)]


@contextmanager
def _cycle_delivery(code: str, update: Callable[[str | None], None]) -> Generator[Callable[[], None]]:
    submitted = False

    def on_submit() -> None:
        nonlocal submitted
        submitted = True

    def settle(delivery: Delivery) -> None:
        if submitted:
            update(code if delivery is Delivery.SENT else None)

    with delivered(settle):
        yield on_submit


@dataclass(slots=True)
class _Link:
    client: BleakClient
    generation: int
    writer: BleakGATTCharacteristic
    notifier: BleakGATTCharacteristic
    ready: bool = False
    text_buffer: str = ""
    text_reply_size: int | None = None
    cleanup_context: CommandContext | None = None


async def _press(controller: BedController, action: str) -> None:
    await require_controller(controller, ZinusController)._press(action)


async def _cycle_timer(controller: BedController, zone: str) -> None:
    await require_controller(controller, ZinusController).cycle_timer(zone)


async def _cycle_levels(controller: BedController) -> None:
    await require_controller(controller, ZinusController).cycle_levels()


class ZinusController(RunningPosition):
    def __init__(
        self, coordinator: AdjustableBedCoordinator, profile: app.Profile, *,
        cycle: _M666Cycle | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.profile = profile
        if profile.response:
            self.position_frames = frozenset(
                profile.commands[key] for key in ("flat", "zero_g", "memory_1", "memory_2")
            )
            self.motor_frames = frozenset(profile.commands[key] for key in self.held_control_options)
        self._address = coordinator.address
        self._link: _Link | None = None
        self._cycle = cycle if cycle is not None else _M666Cycle()

    @property
    def execution(self) -> ExecutionCapabilities:
        return self.profile.execution

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.writer.uuid if self._link is not None else ""

    @property
    def supports_lights(self) -> bool:
        return not self.profile.response

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def supports_light_toggle_control(self) -> bool:
        return self.profile.response

    @property
    def light_state_is_assumed(self) -> bool:
        return self.supports_discrete_light_control

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return not self.profile.response

    @property
    def supports_preset_tv(self) -> bool:
        return not self.profile.response

    @property
    def supports_preset_reading(self) -> bool:
        return not self.profile.response

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return self.profile.memory_slots

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset(range(1, self.memory_slot_count + 1))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def save(slot: int) -> ControllerButtonSpec:
            return ControllerButtonSpec(
                f"program_memory_{slot}", f"Save memory {slot}",
                lambda ctrl: ctrl.program_memory(slot),
                translation_key=f"program_memory_{slot}",
                confirmed_press_fn=lambda ctrl: ctrl.program_memory_confirmed(slot),
                requires_confirmation=True, enforce_confirmation=True, combine_sides=False,
                card=memory_card(slot, save=True),
            )

        memories = tuple(save(slot) for slot in sorted(self.memory_slots_programmed_by_presets))
        if self.profile.response:
            return memories + unique_buttons((
                massage_button("zinus_massage_timer", "Cycle massage timer",
                               partial(_press, action="massage_timer")),
                massage_button("zinus_head_massage", "Cycle head massage",
                               partial(_press, action="head_massage")),
                massage_button("zinus_foot_massage", "Cycle foot massage",
                               partial(_press, action="foot_massage")),
                massage_button("zinus_massage_mode", "Cycle massage mode",
                               partial(_press, action="massage_mode")),
                save_button(
                    "zinus_save_zero_g", "Save zero gravity", partial(_press, action="save_zero_g"),
                    enforce_confirmation=True, combine_sides=False,
                ),
            ))
        return memories + unique_buttons((
            catalog_button(
                "zinus_pilates", "Yoga", partial(_press, action="pilates"),
                kind=Kind.PRESET, invalidates_position=True,
            ),
            catalog_button("zinus_beep", "Enable bed beeps", partial(_press, action="beep")),
            # The app cycles the strength with its head and foot massage buttons
            # (DT) and the pattern with MODE (LV). It has no timer here.
            massage_button("zinus_head_timer", "Cycle head massage intensity",
                           partial(_cycle_timer, zone="HEAD")),
            massage_button("zinus_foot_timer", "Cycle foot massage intensity",
                           partial(_cycle_timer, zone="FOOT")),
            massage_button("zinus_massage_levels", "Cycle massage mode", _cycle_levels),
        ))

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self.profile.response:
            return ()
        return (ControllerStateSensorSpec(
            "zinus_massage_timer", "zinus_massage_timer", _TIMER, "mdi:timer-outline",
            entity_registry_enabled_default=True, entity_category=None, card=CARD_MASSAGE,
        ),)

    @property
    def protocol_diagnostics(self) -> dict[str, int | None]:
        return {"text_reply_length": self._link.text_reply_size if self._link else None}

    def _current(self, link: _Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _live(self, link: _Link | None = None) -> _Link:
        link = self._link if link is None else link
        if link is None or not link.ready or not self._current(link):
            note_frame_skipped()
            raise BedNotConnectedError
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._link.ready and self._current(self._link):
                return
            client = self.client
            if client is None:
                raise BedNotConnectedError
            writer, notifier = _roles(client, self._address, self.profile)
            link = _Link(client, self._coordinator.connection_generation, writer, notifier)
            self._link = link

            def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
                if not self._current(link) or sender is not notifier:
                    return
                payload = bytes(data)
                self.forward_raw_notification(notifier.uuid, payload)
                if self.profile.response:
                    if (timer := zinus_p2.timer_indicator(payload)) is not None:
                        self.forward_controller_state_updates(_TIMER(timer))
                    return
                try:
                    link.text_buffer += payload.decode()
                except UnicodeDecodeError:
                    link.text_buffer = ""
                if link.text_buffer.endswith("\r\n"):
                    link.text_reply_size = len(link.text_buffer)
                    link.text_buffer = ""
                elif len(link.text_buffer) > _TEXT_LIMIT:
                    link.text_buffer = ""

            try:
                # Bleak's BlueZ backend discovers the negotiated MTU on demand.
                # Other transports negotiate directly and expose their write size.
                acquire = getattr(getattr(client, "_backend", None), "_acquire_mtu", None)
                if not self.profile.response and callable(acquire):
                    with suppress(AssertionError, BleakError, OSError, TimeoutError):
                        async with asyncio.timeout(_WRITE_TIMEOUT):
                            result = acquire()
                            if isawaitable(result):
                                await result
                if self.profile.notify_delay:
                    await asyncio.sleep(self.profile.notify_delay)
                if not self._current(link):
                    raise BedNotConnectedError
                await client.start_notify(notifier, receive)
                if not self._current(link):
                    raise BedNotConnectedError
                link.ready = True
            except BaseException:
                if self._link is link:
                    self._link = None
                raise

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            link = self._link
            if link is not None and self._current(link) and link.ready:
                self.on_disconnect()
                await link.client.stop_notify(link.notifier)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None and self.profile.response:
            self.forward_controller_state_updates(_TIMER(None))

    async def _send(
        self,
        link: _Link,
        command: bytes,
        cancel: asyncio.Event,
        *,
        count: int = 1,
        interval: int = 0,
        on_submit: Callable[[], None] | None = None,
        track: bool = True,
    ) -> None:
        def check_link() -> None:
            self._live(link)
            if not self.profile.response and (
                max(len(command), len(self.profile.commands["stop"]))
                > link.writer.max_write_without_response_size
            ):
                note_frame_skipped()
                raise BedNotConnectedError("zinus_write_size")

        check_link()
        await self._write_gatt_with_retry(
            link.writer.uuid, command, repeat_count=count, repeat_delay_ms=interval,
            cancel_event=cancel, response=self.profile.response, characteristic=link.writer,
            expected_client=link.client, before_write=check_link,
            wall_clock_pacing=True, settle_write=True, write_timeout=_WRITE_TIMEOUT,
            on_submit=on_submit, track_command_write=track,
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._send(
            self._live(), command, cancel_event or self._coordinator.cancel_command,
            count=repeat_count, interval=repeat_delay_ms,
        )

    async def _press(self, action: str) -> None:
        if (frame := self.profile.commands.get(action)) is None:
            raise self.not_supported(action)
        await self.write_command(frame)

    async def _burst(
        self, link: _Link, frame: bytes, cancel: asyncio.Event, count: int, *,
        track: bool = True, on_submit: Callable[[], None] | None = None,
    ) -> None:
        # Dart's periodic stream first fires after one interval.
        if await self._wait(cancel, app.BURST_MS):
            note_frame_skipped()
            return
        await self._send(
            link, frame, cancel, count=count, interval=app.BURST_MS, track=track,
            on_submit=on_submit,
        )

    @staticmethod
    async def _wait(cancel: asyncio.Event, ms: float) -> bool:
        try:
            async with asyncio.timeout(ms / 1000):
                await cancel.wait()
        except TimeoutError:
            return False
        return True

    async def _release(self, link: _Link, *, count: int = 1, track: bool = True) -> None:
        cancel = asyncio.Event()
        frame = self.profile.commands["stop"]
        if self.profile.response:
            await self._send(link, frame, cancel, count=count, track=track)
        else:
            await self._burst(link, frame, cancel, app.M666_RELEASE_COUNT, track=track)

    def on_gesture_release(self) -> bool | None:
        # The scheduler gives an accepted release its own outcome.
        return True if self.profile.response else None

    async def _move(self, control: str, duration_ms: int | None = None) -> None:
        frame = self.profile.commands.get(control)
        if frame is None:
            raise self.not_supported(control)
        link = self._live()
        cancel = self._coordinator.cancel_command
        context = current_command_context()
        submitted = False
        accepted = False
        incline = control.startswith(("head_", "feet_"))

        def submitted_frame() -> None:
            nonlocal submitted
            submitted = True

        async def release() -> None:
            if not submitted:
                return
            count = 1
            if incline:
                count = app.B800_INCLINE_RELEASE_COUNT
            elif accepted or (context is not None and context.cancel_reason is CommandOutcome.RELEASED):
                count = app.B800_RELEASE_COUNT
            await self._release(link, count=count, track=False)
            if context is not None:
                context.cleanup_stop_sent = True
                link.cleanup_context = context

        async with self.releasing(release):
            if self.profile.response:
                await self._send(link, frame, cancel, on_submit=submitted_frame)
                if submitted:
                    hold_ms = self.leased_hold_ms(duration_ms or app.REFRESH_MS)
                    expired = not await self._wait(cancel, hold_ms)
                    accepted = expired and (context is None or context.lease is None)
                return
            leased = self.leased_hold_refreshes(app.REFRESH_MS)
            if leased is None and duration_ms is None:
                await self._send(link, frame, cancel, on_submit=submitted_frame)
                return

            loop = asyncio.get_running_loop()
            requested_ms = duration_ms or app.REFRESH_MS
            requested_ms = min(requested_ms, app.MAX_REFRESHES * app.REFRESH_MS)
            end = loop.time() + requested_ms / 1000
            repeats = leased or max(1, requested_ms // app.REFRESH_MS)
            next_tick = loop.time()
            if leased is not None or requested_ms >= app.REFRESH_MS:
                next_tick += app.REFRESH_MS / 1000
            for _ in range(min(repeats, app.MAX_REFRESHES)):
                if await self._wait(cancel, (next_tick - loop.time()) * 1000):
                    note_frame_skipped()
                    return
                next_tick = loop.time() + app.REFRESH_MS / 1000
                await self._send(link, frame, cancel, on_submit=submitted_frame)
            if leased is None and end > loop.time():
                await self._wait(cancel, (end - loop.time()) * 1000)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(f"{motor}_{direction}" for motor in self.profile.motors
                     for direction in ("up", "down"))

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise self.not_supported(control)
        await self._move(control, duration_ms)

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        def spec(axis: str) -> MotorControlSpec:
            up, down = f"{axis}_up", f"{axis}_down"
            return MotorControlSpec(
                axis, _MOTOR_LABELS.get(axis, axis),
                lambda ctrl: require_controller(ctrl, ZinusController)._move(up),
                lambda ctrl: require_controller(ctrl, ZinusController)._move(down),
                (lambda ctrl: ctrl.move_head_stop()) if axis in ("head", "feet")
                else (lambda ctrl: ctrl.stop_all()),
                hold=ControllerMotorHoldSpec(up, down, stop_scope="side", press_hold_ms=None),
                timed_move_fn=lambda ctrl, raising, ms: ctrl.hold_control(up if raising else down, ms),
            )

        return tuple(map(spec, self.profile.motors))

    async def move_back_up(self) -> None:
        await self._move("back_up")

    async def move_back_down(self) -> None:
        await self._move("back_down")

    async def move_legs_up(self) -> None:
        await self._move("legs_up")

    async def move_legs_down(self) -> None:
        await self._move("legs_down")

    async def move_head_up(self) -> None:
        await self._move("head_up")

    async def move_head_down(self) -> None:
        await self._move("head_down")

    async def move_feet_up(self) -> None:
        await self._move("feet_up")

    async def move_feet_down(self) -> None:
        await self._move("feet_down")

    async def _stop(self, count: int) -> None:
        link = self._live()
        if self.profile.response and self._position_may_run:
            direction = self.profile.commands["back_up"]
            await self._press_then_stop(
                lambda: self._send(link, direction, asyncio.Event()),
                lambda: self._release(link, count=count),
                interval_s=0.2,
            )
            return
        context = current_command_context()
        if context and any(
            owner is link.cleanup_context and owner.cleanup_stop_sent
            for owner in context.preempted_contexts
        ):
            return
        await self._release(link, count=count)

    async def stop_all(self) -> None:
        await self._stop(1)

    async def move_head_stop(self) -> None:
        if self.profile.response:
            await self._stop(app.B800_INCLINE_RELEASE_COUNT)
        else:
            raise self.not_supported("head tilt")

    move_back_stop = move_legs_stop = stop_all
    move_feet_stop = move_head_stop

    async def preset_flat(self) -> None:
        await self._press("flat")

    async def preset_zero_g(self) -> None:
        await self._press("zero_g")

    async def preset_anti_snore(self) -> None:
        await self._press("anti_snore")

    async def preset_tv(self) -> None:
        await self._press("tv")

    async def preset_reading(self) -> None:
        await self._press("reading")

    async def preset_memory(self, memory_num: int) -> None:
        await self._press(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        await self._press(f"save_memory_{memory_num}")

    async def _light(self, enabled: bool) -> None:
        if not self.supports_lights:
            raise self.not_supported("light on and off")
        link, cancel = self._live(), self._coordinator.cancel_command
        with self.sent_state(UNDER_BED_LIGHTS_ON(enabled), is_current=lambda: self._current(link)):
            await self._burst(link, self.profile.commands["light_on" if enabled else "light_off"],
                              cancel, app.M666_LIGHT_COUNT)

    async def lights_on(self) -> None:
        await self._light(True)

    async def lights_off(self) -> None:
        await self._light(False)

    async def lights_toggle(self) -> None:
        await self._press("light_toggle")

    async def cycle_timer(self, zone: str) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        timers = self._cycle.timers
        code = _next_code(timers[zone], app.TIMER_CODES)

        def update(value: str | None) -> None:
            timers[zone] = value

        with _cycle_delivery(code, update) as on_submit:
            await self._burst(
                link, app.massage_frame(zone, timer=True, code=code), cancel, app.M666_TIMER_COUNT,
                on_submit=on_submit,
            )

    async def cycle_levels(self) -> None:
        link, cancel = self._live(), self._coordinator.cancel_command
        zones = [zone for zone, timer in self._cycle.timers.items() if timer not in (None, "00")]
        if not zones:
            note_frame_skipped()
            raise invalid("zinus_massage_timer_required")
        code = _next_code(self._cycle.level, app.LEVEL_CODES)

        def update(value: str | None) -> None:
            self._cycle.level = value

        with _cycle_delivery(code, update) as on_submit:
            for zone in zones:
                if zone == "FOOT":
                    try:
                        if await self._wait(cancel, app.REFRESH_MS):
                            note_frame_skipped()
                            return
                    except asyncio.CancelledError:
                        note_frame_skipped()
                        raise
                await self._send(
                    link, app.massage_frame(zone, timer=False, code=code), cancel, on_submit=on_submit,
                )


async def build_controller(ctx: BuildContext) -> ZinusController:
    coordinator = ctx.coordinator
    profile = _profile(coordinator.address, ctx.data, ctx.variant)
    cycle = None if profile.response else app_session(
        coordinator.hass, coordinator.address, ("zinus", app.M666), _M666Cycle, exclusive=False,
    )
    return ZinusController(coordinator, profile, cycle=cycle)
