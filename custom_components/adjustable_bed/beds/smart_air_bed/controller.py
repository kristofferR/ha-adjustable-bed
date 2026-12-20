"""One Smart Air Bed pressure pump, including both sides of a dual mattress."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import astuple, replace
from typing import TYPE_CHECKING, Any, Final

from ...card import CARD_FIRMNESS
from ...codec import smart_air_bed as codec
from ...command_scheduler import current_command_context, note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME, CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, invalid
from ...execution import LATCHED_HOLD_CEILING_MS, ExecutionCapabilities
from ...profiles import smart_air_bed as app
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import Kind, catalog_button, save_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
)
from .link import Link, resolve
from .state import Feedback

if TYPE_CHECKING:
    from bleak import BleakClient

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..entity_specs import MotorCommandCallable
    from ..lifecycle import ControllerSession

SIDE: Final = StateKey[str | None]("smart_air_side")
ZONE: Final = StateKey[str | None]("smart_air_zone")
LEVEL: Final = StateKey[int | None]("smart_air_level")
ACTUAL: Final = StateKey[int | None]("smart_air_pressure")
MEMORY: Final = StateKey[int | None]("smart_air_memory")
ACTIVITY: Final = StateKey[str | None]("smart_air_activity")
SIDES: Final = ("left", "right")
ZONES: Final = ("zone_1", "zone_2", "zone_3")
HOLD: Final = ("firm", "deflate")


async def _wait(cancel: asyncio.Event, until: float) -> None:
    if until > asyncio.get_running_loop().time():
        try:
            async with asyncio.timeout_at(until):
                await cancel.wait()
        except TimeoutError:
            pass


def _action(key: str) -> MotorCommandCallable:
    async def press(controller: BedController) -> None:
        await require_controller(controller, SmartAirBedController)._press(key)

    return press


class SmartAirBedController(BedController):
    def __init__(self, coordinator: AdjustableBedCoordinator, prefix: str, name: str) -> None:
        super().__init__(coordinator)
        self.prefix = prefix
        self.layout = app.MODELS[prefix]
        self.feedback = Feedback(self.layout)
        self._fallback = app.fallback(name)
        self._scale: codec.Scale | None = None
        self._slow_fill = False
        self._link: Link | None = None
        self._memory_busy = False

    @property
    def scale(self) -> codec.Scale:
        return self._scale.effective(self._fallback) if self._scale else self._fallback

    @property
    def persisted_app_state_key(self) -> str:
        return self.prefix

    @property
    def persisted_app_state(self) -> Mapping[str, Any]:
        return {
            "side": self.feedback.side,
            "zone": self.feedback.zone,
            "scale": list(astuple(self._scale)) if self._scale else None,
            "slow_fill": self._slow_fill,
        }

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        side, zone = state.get("side"), state.get("zone")
        self.feedback.side = (
            side if type(side) is int and 0 <= side < len(self.layout.channels) else 0
        )
        self.feedback.zone = min(max(zone, 0), self.layout.zones - 1) if type(zone) is int else 0
        self._slow_fill = state.get("slow_fill") is True
        saved = state.get("scale")
        if (
            isinstance(saved, list)
            and len(saved) == 5
            and all(type(v) is int and -15 <= v <= 255 for v in saved)
            and saved[0] > saved[1]
            and saved[2] >= saved[3]
            and saved[4] in (1, 5, 10)
        ):
            self._scale = codec.Scale(*saved)

    @property
    def control_characteristic_uuid(self) -> str:
        return self._link.writer.uuid if self._link else ""

    @property
    def requires_notification_channel(self) -> bool:
        return True

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        return True

    @property
    def startup_verifies_control_access(self) -> bool:
        return False

    @property
    def supports_motor_control(self) -> bool:
        return False

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def execution(self) -> ExecutionCapabilities:
        return ExecutionCapabilities(
            hold="latched",
            hold_controls=frozenset(HOLD),
            max_hold_ms=LATCHED_HOLD_CEILING_MS,
        )

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return HOLD

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in HOLD
            or type(duration_ms) is not int
            or not 1 <= duration_ms <= LATCHED_HOLD_CEILING_MS
        ):
            raise self.not_supported("this pressure adjustment")

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = []
        for key, label in (
            ("firm", "Increase pressure"),
            ("deflate", "Decrease pressure"),
            ("auto", "Auto-fill"),
            ("recall", "Recall pressure memory"),
        ):
            button = catalog_button(
                f"smart_air_{key}",
                label,
                _action(key),
                combine_sides=False,
                kind=Kind.EXTRA if key in HOLD else Kind.PRESET,
                hold=ControllerHoldSpec(key, int(app.RECOGNITION * 1000), press_latches=True)
                if key in HOLD
                else None,
            )
            if button is not None:
                buttons.append(replace(button, entity_registry_enabled_default=True))
        save = _action("save")
        return unique_buttons(
            (
                *buttons,
                save_button(
                    "smart_air_save",
                    "Save pressure memory",
                    save,
                    enforce_confirmation=True,
                    confirmed_press_fn=save,
                    combine_sides=False,
                ),
            )
        )

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        async def side(controller: BedController, value: str) -> None:
            await require_controller(controller, SmartAirBedController)._select(SIDE, value)

        async def zone(controller: BedController, value: str) -> None:
            await require_controller(controller, SmartAirBedController)._select(ZONE, value)

        specs = []
        if self.layout.dual:
            specs.append(ControllerSelectSpec(SIDE, SIDE, SIDE, SIDES, side))
        if self.layout.zones > 1:
            specs.append(ControllerSelectSpec(ZONE, ZONE, ZONE, ZONES[: self.layout.zones], zone))
        return tuple(specs)

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        async def set_pressure(controller: BedController, value: float) -> None:
            await require_controller(controller, SmartAirBedController)._set_pressure(value)

        scale = self.scale
        return (
            ControllerNumberSpec(
                LEVEL,
                LEVEL,
                LEVEL,
                scale.low,
                scale.high,
                scale.increment,
                set_pressure,
                card=CARD_FIRMNESS,
                target_identity=(self.feedback.channel, scale),
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                key,
                key,
                key,
                icon,
                entity_category=None,
                entity_registry_enabled_default=True,
                card=CARD_FIRMNESS,
            )
            for key, icon in (
                (ACTUAL, "mdi:gauge"),
                (MEMORY, "mdi:bookmark"),
                (ACTIVITY, "mdi:pump"),
            )
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        state = self.feedback
        return {
            "model": self.prefix,
            "pressures": state.pressures,
            "memory": state.memory,
            "working": state.working,
            "scale": astuple(self.scale),
            "slow_fill": self._slow_fill,
        }

    def _publish(self) -> None:
        state, scale = self.feedback, self.scale
        actual = scale.display(state.actual) if state.actual is not None else None
        memory = scale.display(state.memory[state.channel]) if state.actual is not None else None
        self.forward_controller_state_updates(
            SIDE(SIDES[state.side]),
            ZONE(ZONES[state.zone]),
            ACTIVITY(state.activity),
            ACTUAL(actual),
            MEMORY(memory),
            LEVEL(actual if state.target is None else scale.display(state.target)),
        )

    @property
    def stop_session_token(self) -> object | None:
        return self._link

    def _current(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
        )

    def _ready(self) -> Link:
        link = self._link
        if link is None or not link.subscribed or not self._current(link):
            note_frame_skipped()
            raise BedNotConnectedError("smart_air_bed_gatt")
        return link

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        async with self.ble_lock:
            if self._link is not None and self._current(self._link) and self._link.subscribed:
                return
            if (client := self.client) is None:
                raise BedNotConnectedError
            link = resolve(
                client, self._coordinator.address, self._coordinator.connection_generation
            )

            def receive(sender, data: bytearray) -> None:
                if (
                    self._current(link)
                    and link.subscribed
                    and sender.handle == link.reader.handle
                    and sender.uuid == link.reader.uuid
                    and data
                ):
                    self.forward_raw_notification(sender.uuid, bytes(data), log_payload=False)
                    link.last_input = asyncio.get_running_loop().time()
                    for reply in link.stream.feed(bytes(data)):
                        self._receive(link, reply)

            await client.start_notify(link.reader, receive)
            self._link = link
            if not self._current(link):
                raise BedNotConnectedError("smart_air_bed_receiver")
            link.subscribed = True
            link.last_input = asyncio.get_running_loop().time()
            link.watchdog_at = link.last_input + app.WATCHDOG
            self._publish()

    def _receive(self, link: Link, reply: codec.Reply) -> None:
        if isinstance(reply, codec.Status):
            self.feedback.merge(reply)
        elif reply == "error":
            if not link.fast_pending or self._slow_fill:
                return
            link.fast_pending = False
            self._slow_fill = True
            self._queue_fallback(link)
        else:
            link.scale_received = True
            self._scale = reply if isinstance(reply, codec.Scale) else None
        self._publish()

    def _queue_fallback(self, link: Link) -> None:
        # Only the last submitted fast-fill can own an ERROR. A later write,
        # selection, STOP or new link invalidates the pending automatic write.
        sequence, channel = link.sequence, self.feedback.channel
        epoch = self._coordinator.stop_epoch

        def pending() -> bool:
            return (
                self._current(link)
                and link.subscribed
                and link.sequence == sequence
                and self.feedback.channel == channel
                and self._coordinator.stop_epoch == epoch
            )

        async def fallback(controller: BedController) -> None:
            if controller is self and pending():
                await self._send(link, codec.pump(channel), valid=pending)

        self._coordinator.hass.async_create_task(
            self._coordinator.async_execute_controller_command(
                fallback,
                cancel_running=False,
                expected_stop_epoch=epoch,
                admit_if=pending,
            )
        )

    async def async_on_connect(self, session: ControllerSession) -> None:
        await session.async_start_notify()
        link = self._ready()
        cancel = asyncio.Event()
        started = asyncio.get_running_loop().time()
        await self._send(link, codec.SCALE_QUERY, cancel=cancel, track=False)
        await self._send(link, codec.STATUS_QUERY, cancel=cancel, track=False)
        if not link.scale_received:
            await _wait(cancel, started + app.RETRY)
            if not link.scale_received:
                await self._send(
                    link,
                    codec.SCALE_QUERY,
                    cancel=cancel,
                    track=False,
                    valid=lambda: not link.scale_received,
                )

    @property
    def diagnostic_poll_interval(self) -> float:
        return app.POLL

    async def async_refresh_diagnostics(self) -> None:
        link = self._ready()
        now = asyncio.get_running_loop().time()
        if now >= link.watchdog_at:
            link.watchdog_at = now + app.WATCHDOG
            if now - link.last_input > app.SILENCE:
                self._coordinator.hass.async_create_task(
                    self._coordinator.async_recover_unresponsive_session(
                        lambda: (
                            self._current(link)
                            and asyncio.get_running_loop().time() - link.last_input > app.SILENCE
                        )
                    )
                )
                return
        if link.last_status_query is not None and now - link.last_status_query < app.POLL - 0.001:
            return
        await self._send(link, codec.STATUS_QUERY, track=False)

    def on_disconnect(self) -> None:
        self._link = None
        self.feedback = Feedback(self.layout, self.feedback.side, self.feedback.zone)
        self._publish()

    async def stop_notify(self) -> None:
        async with self.ble_lock:
            if (link := self._link) is not None and self._current(link) and link.subscribed:
                link.subscribed = link.fast_pending = False
                await link.client.stop_notify(link.reader)

    async def async_prepare_disconnect(self, client: BleakClient) -> None:
        if (link := self._link) is not None and link.client is client and self._current(link):
            await self._send(link, codec.STOP, cancel=asyncio.Event(), urgent=True, track=False)
            await asyncio.sleep(app.EXIT_DELAY)

    async def _send(
        self,
        link: Link,
        frame: bytes,
        *,
        cancel: asyncio.Event | None = None,
        track: bool = True,
        urgent: bool = False,
        fast: bool = False,
        valid: Callable[[], bool] | None = None,
        submitted: Callable[[], None] | None = None,
    ) -> None:
        cancel = cancel or self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        if not urgent:
            await _wait(cancel, link.next_write)

        def check() -> None:
            if not self._current(link) or not (link.subscribed or urgent):
                note_frame_skipped()
                raise BedNotConnectedError("smart_air_bed_gatt")
            if valid is not None and not valid():
                note_frame_skipped()
                raise _Superseded

        def submit() -> None:
            link.sequence += 1
            link.fast_pending = fast
            if frame == codec.STATUS_QUERY:
                link.last_status_query = loop.time()
            if submitted is not None:
                submitted()

        try:
            await self._write_gatt_with_retry(
                link.writer.uuid,
                frame,
                response=False,
                characteristic=link.writer,
                expected_client=link.client,
                before_write=check,
                on_submit=submit,
                cancel_event=cancel,
                track_command_write=track,
                settle_write=track or urgent,
                write_timeout=app.WRITE_TIMEOUT,
            )
        except _Superseded:
            return
        except BaseException:
            link.sequence += 1
            link.fast_pending = False
            raise
        link.next_write = loop.time() + app.SPACING

    def _admit(self, link: Link, key: str) -> bool:
        now = asyncio.get_running_loop().time()
        if now - link.throttles.get(key, -1) < app.SPACING - 1e-9:
            note_frame_skipped()
            return False
        link.throttles[key] = now
        return True

    async def _guard(self, link: Link, *, detail: bool) -> bool:
        if not self.feedback.active:
            return True
        if detail and self.feedback.side not in self.feedback.working_sides:
            note_frame_skipped()
        else:
            await self._stop(link, urgent=False)
        return False

    async def _select(self, key: str, value: str) -> None:
        options = SIDES[: len(self.layout.channels)] if key == SIDE else ZONES[: self.layout.zones]
        if value not in options:
            raise invalid("option_unavailable")
        link = self._ready()
        if not await self._guard(link, detail=key == ZONE):
            return
        link.sequence += 1
        link.fast_pending = False
        self.feedback.target = None
        if key == SIDE:
            self.feedback.side = options.index(value)
        else:
            self.feedback.zone = options.index(value)
        self._publish()

    def validate_button_press(self, key: str) -> None:
        if (
            self._memory_busy
            and key in ("smart_air_save", "smart_air_recall")
            and not self.feedback.active
        ):
            raise invalid("option_unavailable")

    async def _press(self, key: str, submitted: Callable[[], None] | None = None) -> None:
        if key not in (*HOLD, "auto", "save", "recall"):
            raise invalid("option_unavailable")
        link = self._ready()
        if not await self._guard(link, detail=not self.layout.dual) or not self._admit(link, key):
            return
        state = self.feedback
        side, channel = state.side, state.channel
        if key in ("save", "recall"):
            self._memory_busy = True
            try:
                if key == "recall":
                    await self._send(link, codec.recall(side, whole=self.layout.zones > 1))
                else:
                    await self._save(link, side)
            finally:
                self._memory_busy = False
            return
        state.target = None
        self._publish()
        fast = key == "auto" and not self._slow_fill
        await self._send(
            link,
            codec.pump(channel, fast=fast, deflate=key == "deflate"),
            fast=fast,
            submitted=submitted,
            valid=lambda: state.channel == channel and not state.active,
        )

    async def _save(self, link: Link, side: int) -> None:
        cancel = self._coordinator.cancel_command
        for index, ch in enumerate(sorted(set(self.layout.channels[side]))):
            if index:
                await _wait(cancel, asyncio.get_running_loop().time() + app.SAVE_INTERVAL)
            if cancel.is_set():
                note_frame_skipped()
                return
            await self._send(link, codec.save(ch), cancel=cancel)

    async def _set_pressure(self, value: float) -> None:
        scale, state = self.scale, self.feedback
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not scale.low <= value <= scale.high
            or int(value) != value
            or (value - scale.low) % scale.increment
            or scale.high <= scale.low
        ):
            raise invalid("option_unavailable")
        link = self._ready()
        if not await self._guard(link, detail=True):
            return
        raw = scale.target(int(value))
        if raw == state.actual:
            note_frame_skipped()
            return
        channel = state.channel
        state.adjusting = True

        def submit() -> None:
            state.target, state.start = raw, state.actual or 0
            state.adjusting = False

        try:
            with self.sent_state(
                LEVEL(scale.display(raw)),
                is_current=lambda: (
                    self._current(link) and self.scale == scale and state.target == raw
                ),
            ):
                await self._send(
                    link,
                    codec.pressure(channel, raw),
                    submitted=submit,
                    valid=lambda: (
                        self.scale == scale and state.channel == channel and not state.active
                    ),
                )
        except BaseException:
            if self._current(link):
                state.target = None
                self._publish()
            raise
        finally:
            state.adjusting = False

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        link, cancel = self._ready(), self._coordinator.cancel_command
        loop = asyncio.get_running_loop()
        context = current_command_context()
        start: float | None = None

        def submitted() -> None:
            nonlocal start
            start = loop.time()
            if context is not None:
                context.hold_owns_release = True

        async def release() -> None:
            if start is None:
                return
            await self._stop(link, urgent=True)
            if context is not None:
                context.cleanup_stop_sent = True
                context.cleanup_stop_session = (link.generation, link)

        async with self.releasing(release):
            await self._press(control, submitted)
            if start is None:
                return
            deadline = start + self.leased_hold_ms(duration_ms) / 1000
            next_poll = start + app.POLL
            while not cancel.is_set() and self._current(link):
                await _wait(cancel, min(deadline, next_poll))
                if cancel.is_set() or loop.time() >= deadline or next_poll >= deadline:
                    break
                next_poll += app.POLL
                try:
                    async with asyncio.timeout_at(min(deadline, next_poll)):
                        await cancellable(
                            self._send(link, codec.STATUS_QUERY, cancel=cancel, track=False),
                            cancel,
                        )
                except TimeoutError:
                    continue
                except asyncio.CancelledError:
                    task = asyncio.current_task()
                    if cancel.is_set() and task is not None and not task.cancelling():
                        return
                    raise

    async def _stop(self, link: Link, *, urgent: bool) -> None:
        if not self._current(link) or not link.subscribed:
            note_frame_skipped()
            raise BedNotConnectedError("smart_air_bed_gatt")
        self.feedback.target = None
        link.fast_pending = False
        self._publish()
        if urgent or self._admit(link, "stop"):
            await self._send(link, codec.STOP, cancel=asyncio.Event(), urgent=urgent)

    async def stop_all(self) -> None:
        link = self._ready()
        context = current_command_context()
        if context is not None and any(
            owner.cleanup_stop_matches(link.generation, link)
            for owner in context.preempted_contexts
        ):
            return
        await self._stop(link, urgent=True)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        await self._unsupported()

    async def _unsupported(self, memory_num: int | None = None) -> None:
        note_frame_skipped()
        raise self.not_supported("adjustable base motors or position presets")

    move_head_up = move_head_down = move_head_stop = _unsupported
    move_back_up = move_back_down = move_back_stop = _unsupported
    move_legs_up = move_legs_down = move_legs_stop = _unsupported
    move_feet_up = move_feet_down = move_feet_stop = _unsupported
    preset_flat = preset_memory = program_memory = _unsupported


class _Superseded(Exception):
    """Feedback invalidated a pending write before GATT admission."""


async def build_controller(ctx: BuildContext) -> SmartAirBedController:
    prefix = ctx.data.get(CONF_PRODUCT_TYPE)
    if not isinstance(prefix, str) or prefix not in app.MODELS:
        raise BedNotConnectedError("smart_air_bed_receiver")
    name = ctx.live_device_name
    if app.model(name) is None:
        saved = ctx.data.get(CONF_BLE_DEVICE_NAME)
        name = saved if isinstance(saved, str) else None
    if ctx.client is not None and (
        app.model(name) != prefix
        or ctx.client.address.casefold() != ctx.coordinator.address.casefold()
    ):
        raise BedNotConnectedError("smart_air_bed_receiver")
    return SmartAirBedController(ctx.coordinator, prefix, name or prefix)
