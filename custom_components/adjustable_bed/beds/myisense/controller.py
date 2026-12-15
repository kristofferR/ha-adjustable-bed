"""myisense base. Positions are local seek feedback in device counts."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.components.sensor import SensorDeviceClass

from ...card import CARD_LIGHTING, CARD_MASSAGE, CARD_PRESETS, memory_card
from ...codec import keeson
from ...codec.myisense import Status, parse_status
from ...command_scheduler import note_frame_skipped
from ...const import CONF_SIDE, KEESON_BASE_NOTIFY_SERVICE_UUID
from ...controller_state import StateKey
from ...errors import BedCommandTimedOutError, BedNotConnectedError, failed, invalid
from ...profiles import myisense as app
from ...profiles.keeson import KeesonCommands as K
from ...profiles.keeson import Preset
from ...state_keys import UNDER_BED_LIGHTS_ON, massage_intensity
from .. import base
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..catalog_buttons import LIGHT_KEY, MASSAGE_KEY, PRESET_KEY
from ..entity_specs import ControllerButtonSpec, ControllerStateSensorSpec, MotorControlSpec
from ..keeson.controller import KeesonController
from .light import Light
from .paired import Pair, current_pair
from .session import BASE, Session, validate_roles

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

TIMER: Final = StateKey[int | None]("myisense_remaining")
LEVELS: Final = {
    K.MASSAGE_HEAD_UP: ("head", 6),
    K.MASSAGE_HEAD_DOWN: ("head", 0),
    K.MASSAGE_FOOT_UP: ("foot", 6),
    K.MASSAGE_FOOT_DOWN: ("foot", 0),
}
SHORTCUTS: Final = {
    "flat": "Flat",
    "zero_g": "Zero G",
    "tv": "TV",
    "light_on": "Light on",
    "light_off": "Light off",
    "massage_on": "Massage on",
    "massage_off": "Massage off",
}
STEPS: Final = {
    "massage_head_up": K.MASSAGE_HEAD_UP,
    "massage_head_down": K.MASSAGE_HEAD_DOWN,
    "massage_foot_up": K.MASSAGE_FOOT_UP,
    "massage_foot_down": K.MASSAGE_FOOT_DOWN,
    "massage_mode_step": K.MASSAGE_TIMER_STEP,
}
# No released preset key stops a seek. Bound stale feedback and total travel here.
SEEK_LIMIT: Final = 30
# Allow two idle polls to finish the first correction cycle, then wait for confirmation.
LIGHT_CONFIRM_SECONDS: Final = 4


async def _shortcut(ctrl: BedController, *, key: str) -> None:
    await require_controller(ctrl, Base).shortcut(key)


async def _step(ctrl: BedController, *, word: int) -> None:
    await require_controller(ctrl, Base)._step(word)


async def _recall(ctrl: BedController, *, snoring: bool, side: str | None) -> None:
    await require_controller(ctrl, Base).recall(snoring=snoring, side=side)


async def _identify(ctrl: BedController, *, finish: bool) -> None:
    await require_controller(ctrl, Base).identify(finish=finish)


class Base(KeesonController, Session):
    def __init__(self, coordinator: AdjustableBedCoordinator, layout: str) -> None:
        if layout not in app.LAYOUTS:
            raise invalid("myisense_layout")
        super().__init__(coordinator, char_uuid=BASE.write_uuid)
        self.profile = app.BASE
        self.layout = layout
        self.status: Status | None = None
        self._received = 0.0
        self._sequence = 0
        self._light = Light()
        self._correction: int | None = None
        self._memory: tuple[int, int] | None = None
        self._subscribed = False
        self._next_query = 0.0
        self.linked_operation: Pair | None = None

    @property
    def auto_stops_on_idle(self) -> bool:
        return True

    @property
    def requires_linked_live_readiness(self) -> bool:
        return True

    async def async_validate_linked_readiness(self) -> None:
        self.live()

    @property
    def supports_stop_all(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def supports_massage_off_control(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            *(
                ControllerStateSensorSpec(
                    f"myisense_{zone}_level",
                    f"myisense_{zone}_level",
                    massage_intensity(zone),
                    "mdi:vibrate",
                    entity_registry_enabled_default=True,
                    card=CARD_MASSAGE,
                    entity_category=None,
                )
                for zone in ("head", "foot")
            ),
            ControllerStateSensorSpec(
                "myisense_remaining",
                "myisense_remaining",
                TIMER,
                "mdi:timer-outline",
                "s",
                entity_registry_enabled_default=True,
                card=CARD_MASSAGE,
                entity_category=None,
                device_class=SensorDeviceClass.DURATION,
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "layout": self.layout,
            "secondary_frame": self._light.secondary,
            "head": self.status.head if self.status else None,
            "foot": self.status.foot if self.status else None,
        }

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {"position": list(self._memory)} if self._memory else {}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        position = state.get("position")
        self._memory = None
        if (
            isinstance(position, list)
            and len(position) == 2
            and all(type(n) is int and 0 <= n <= 65535 for n in position)
        ):
            self._memory = (position[0], position[1])

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, app.INTERVAL_MS

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self.bind()
        client = self.live()
        validate_roles(client, pump=False)
        reader = self.role(KEESON_BASE_NOTIFY_SERVICE_UUID, BASE.notify_uuid, "notify")
        self._next_query = self._connected + 1

        def receive(_: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._link is client
                and self.client is client
                and client.is_connected
                and self._coordinator.controller is self
            ):
                self.receive(bytes(data))

        await client.start_notify(reader, receive)
        self.live()
        self._subscribed = True

    async def stop_notify(self) -> None:
        client = self._link
        if self._subscribed and client is not None and client.is_connected:
            reader = self.role(KEESON_BASE_NOTIFY_SERVICE_UUID, BASE.notify_uuid, "notify")
            self.on_disconnect()
            await client.stop_notify(reader)

    def on_disconnect(self) -> None:
        if self.linked_operation is not None:
            self.linked_operation.abort()
        super().on_disconnect()
        self._subscribed = False
        self.status = None
        self._light = Light(secondary=self._light.secondary)
        self._correction = None
        self.forward_controller_state_updates(
            TIMER(None),
            massage_intensity("head")(None),
            massage_intensity("foot")(None),
            UNDER_BED_LIGHTS_ON(None),
        )

    def receive(self, data: bytes) -> None:
        self.forward_raw_notification(BASE.notify_uuid, data)
        status = parse_status(data, app.STATUS_LAYOUTS)
        if status is None:
            return
        if status == "secondary":
            self._light.secondary = True
            self._light.pending = False
            self._correction = None
            return
        self.status = status
        self._sequence += 1
        self._received = asyncio.get_running_loop().time()
        self._next_query = self._received + 1
        correction = self._light.observe(status.light)
        if correction is not None:
            self._correction = correction
        elif not self._light.pending:
            self._correction = None
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(status.light),
            TIMER(status.seconds),
            massage_intensity("head")(status.head_level),
            massage_intensity("foot")(status.foot_level),
        )

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        deadline: float | None = None,
    ) -> None:
        pair = current_pair.get()
        if pair is not None and pair is not self.linked_operation:
            raise BedNotConnectedError

        def before_write() -> None:
            if pair is not None:
                pair.check()
            if deadline is not None and asyncio.get_running_loop().time() >= deadline:
                raise BedCommandTimedOutError

        await self._write_gatt_with_retry(
            BASE.write_uuid,
            command,
            repeat_count,
            repeat_delay_ms,
            cancel_event,
            response=True,
            expected_client=self.live(),
            wall_clock_pacing=True,
            characteristic=self.role(BASE.service_uuid, BASE.write_uuid, "write"),
            settle_write=True,
            write_deadline=deadline,
            before_write=before_write,
        )

    @property
    def paired(self) -> bool:
        return self._coordinator.entry.data.get(CONF_SIDE) in ("left", "right")

    @property
    def shared_foot(self) -> bool:
        return self.paired and self.layout == "flex"

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            replace(spec, combined_only=True) if self.shared_foot and spec.key == "feet" else spec
            for spec in super().motor_control_specs
        )

    def require_both(self) -> None:
        if self.shared_foot and current_pair.get() is None:
            raise invalid("myisense_both")

    async def _move_motor(self, motor: str, direction: bool | None) -> None:
        if motor not in ("head", "feet"):
            raise NotImplementedError
        if motor == "feet" and direction is not None:
            self.require_both()
        await super()._move_motor(motor, direction)

    @property
    def pending_since(self) -> float | None:
        pair = current_pair.get()
        return pair.opened if pair is not None else super().pending_since

    async def _preset(self, preset: Preset) -> None:
        self.require_both()
        if self.pending_since is not None:
            await self.after_connect(1.5)
        await super()._preset(preset)

    async def preset_lounge(self) -> None:
        raise NotImplementedError

    async def identify(self, *, finish: bool) -> None:
        """Explicitly confirmed motions on the first, still separate receiver."""
        if self.layout not in app.PAIRED or self.paired:
            raise invalid("myisense_pair")
        if finish:
            client = self.live()
            await super()._preset("flat")
            await self.pause(0.2)
            released = await self._coordinator.async_disconnect(
                expected_session=lambda: self._link is client and self.client is client
            )
            if released is False:
                raise failed("myisense_disconnect")
            return
        sequence = self._sequence
        async with asyncio.timeout(15):
            while sequence == self._sequence:
                await self.pause(0.25)
                if sequence == self._sequence:
                    await self._query()
        await self.pause(0.9)
        await super()._preset("zero_g")

    async def _query(self, *, deadline: float | None = None) -> None:
        await self._write_gatt_with_retry(
            BASE.write_uuid,
            keeson.frame(app.ZERO),
            response=True,
            expected_client=self.live(),
            characteristic=self.role(BASE.service_uuid, BASE.write_uuid, "write"),
            track_command_write=False,
            write_deadline=deadline,
        )

    @property
    def diagnostic_poll_interval(self) -> float:
        return 1

    async def _correct(self, *, deadline: float | None = None) -> None:
        if self._correction is not None:
            word, self._correction = self._correction, None
            await self.write_command(keeson.frame(word), deadline=deadline)

    async def async_refresh_diagnostics(self) -> None:
        if self.status is not None:
            remaining = max(
                0, self.status.seconds - int(asyncio.get_running_loop().time() - self._received)
            )
            self.forward_controller_state_update(TIMER, remaining)
        if self._correction is not None:
            await self._correct()
        elif asyncio.get_running_loop().time() >= self._next_query:
            if self.paired and self._coordinator.entry.data[CONF_SIDE] == "right":
                await self.pause(0.025)
            if asyncio.get_running_loop().time() >= self._next_query:
                await self._query()

    async def _feedback(self) -> Status:
        if self.status is None or asyncio.get_running_loop().time() - self._received > 2:
            sequence = self._sequence
            if not await self.await_report(lambda: self._sequence != sequence, self._query):
                raise invalid("myisense_status")
        if self.status is None:
            raise invalid("myisense_status")
        return self.status

    async def lights_on(self) -> None:
        if not (await self._feedback()).light:
            await self.lights_toggle()

    async def lights_off(self) -> None:
        if (await self._feedback()).light:
            await self.lights_toggle()

    async def lights_toggle(self) -> None:
        if self.pending_since is not None:
            await self.after_connect(1.5)
        light = self._light
        if light.secondary:
            await self.write_command(keeson.frame(K.TOGGLE_SAFETY_LIGHTS))
            return
        if light.pending:
            note_frame_skipped()
            return
        light.pending = True
        if light.expected is not None:
            light.desired = not light.expected
        start = asyncio.get_running_loop().time()
        try:
            for ms in (100, 200, 400, 600, 800, 1000):
                await self.pause(start + ms / 1000 - asyncio.get_running_loop().time())
                if ms <= 200:
                    await self.write_command(keeson.frame(K.TOGGLE_SAFETY_LIGHTS))
                if ms == 600:
                    light.prime()
                if ms >= 200:
                    await self._query()
                if ms < 1000:
                    await self._correct()
            await self._confirm_light(light)
            if self._light is not light:
                raise BedNotConnectedError
        except BaseException:
            if self._light is light:
                self._light = Light(secondary=light.secondary)
                if self.status is not None:
                    self._light.observe(self.status.light)
                self._correction = None
            raise

    async def _confirm_light(self, light: Light) -> None:
        """Keep polling for feedback while this command owns the idle poll's lane."""
        loop = asyncio.get_running_loop()
        deadline = loop.time() + LIGHT_CONFIRM_SECONDS
        poll = loop.time() + self.diagnostic_poll_interval
        while light.pending and self._light is light:
            now = loop.time()
            if now >= deadline:
                raise BedCommandTimedOutError
            if self._correction is not None:
                toggled = self._correction == K.TOGGLE_SAFETY_LIGHTS
                await self._correct(deadline=deadline)
                if toggled and light.pending and self._light is light and loop.time() < deadline:
                    await self._query(deadline=deadline)
                poll = loop.time() + self.diagnostic_poll_interval
            elif now >= max(poll, self._next_query):
                await self._query(deadline=deadline)
                poll = loop.time() + self.diagnostic_poll_interval
            else:
                await self.pause(min(0.05, deadline - now, max(poll, self._next_query) - now))

    async def _step(self, word: int) -> None:
        if word not in STEPS.values():
            raise NotImplementedError
        if self.pending_since is not None:
            if word in LEVELS:
                await self._feedback()
                await self.pause(1)
            else:
                await self.after_connect(1.5)
        if word in LEVELS:
            zone, blocked = LEVELS[word]
            status = await self._feedback()
            if (status.head_level if zone == "head" else status.foot_level) == blocked:
                note_frame_skipped()
                return
        await self.write_command(keeson.frame(word))
        if word == K.MASSAGE_TIMER_STEP:
            await self.pause(0.1)
            await self.write_command(keeson.frame(app.RESET))

    async def massage_toggle(self) -> None:
        raise NotImplementedError

    async def massage_off(self) -> None:
        start = asyncio.get_running_loop().time()
        for attempt in range(1, 11):
            if not (await self._feedback()).seconds:
                return
            await self.pause(start + attempt * 2 - asyncio.get_running_loop().time())
            if not (await self._feedback()).seconds:
                return
            sequence = self._sequence
            await self.massage_mode_step()
            if attempt == 10:
                await self._confirm_massage_off(sequence)

    async def _confirm_massage_off(self, sequence: int) -> None:
        def confirmed() -> bool:
            return (
                self._sequence != sequence and self.status is not None and not self.status.seconds
            )

        try:
            async with asyncio.timeout(base.LIGHT_REPORT_WAIT_SECONDS) as limit:
                if await self.await_report(confirmed, partial(self._query, deadline=limit.when())):
                    return
        except TimeoutError as err:
            raise BedCommandTimedOutError from err
        raise BedCommandTimedOutError

    async def shortcut(self, key: str) -> None:
        """Android shortcuts wait for a delivered report, then reset before a preset."""
        position = key in ("zero_g", "flat", "tv", "anti_snore")
        if position:
            self.require_both()
        await self.after_connect(1)
        i5 = "base.i5" in self.model
        status = await self._listener_status(i5)
        if position:
            if (
                current_pair.get() is not None
                and self._coordinator.entry.data[CONF_SIDE] == "right"
            ):
                await self.pause(0.25)
            await self.write_command(keeson.frame(app.RESET))
            await self.pause(2)
            await self.write_command(keeson.frame(self._preset_word(key)))
            return
        light = key.startswith("light")
        on = key.endswith("_on")
        attempts = 0
        while (status.light if light else bool(status.timer)) != on:
            if attempts == 10:
                raise BedCommandTimedOutError
            attempts += 1
            sequence = self._sequence
            if light:
                await self.lights_toggle()
                if self._light.secondary:
                    await self.pause(0.5)
            else:
                await self.massage_mode_step()
                await self.pause((1.75 if on else 0.5 if i5 else 1) - 0.1)
            status = await self._listener_status(i5, sequence)
        if not light:
            await self.pause(0.25)

    async def _listener_status(self, i5: bool, sequence: int | None = None) -> Status:
        if sequence is None:
            sequence = self._sequence
        for _ in range(5 if i5 else 1):
            if i5:
                await self.pause(0.2)
            if sequence == self._sequence:
                await self._query()
            if self.status is not None and self._sequence != sequence:
                return self.status
        if not await self.await_report(lambda: self._sequence != sequence) or self.status is None:
            raise invalid("myisense_status")
        return self.status

    async def preset_anti_snore(self) -> None:
        await self.shortcut("anti_snore")

    @property
    def memory_slot_count(self) -> int:
        return 1

    @property
    def supports_memory_presets(self) -> bool:
        # Paired Flex needs a specific head and a coordinated two-foot recall.
        return not self.shared_foot

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        self.target(snoring=False)

    async def program_memory(self, memory_num: int) -> None:
        if memory_num != 1:
            raise invalid("myisense_unsaved")
        status = await self._feedback()
        self._memory = (status.head, status.foot)
        self._coordinator.save_app_state(self)

    def target(self, snoring: bool) -> tuple[int, int]:
        if snoring:
            return (2000, 0)
        if self._memory is None:
            raise invalid("myisense_unsaved")
        return self._memory

    async def preset_memory(self, memory_num: int) -> None:
        if memory_num != 1:
            raise invalid("myisense_unsaved")
        await self.recall(snoring=False, side=None)

    async def recall(self, *, snoring: bool, side: str | None) -> None:
        pair = current_pair.get()
        shared = None
        if self.shared_foot:
            if side not in ("left", "right") or pair is None:
                raise invalid("myisense_both")
            if self._coordinator.entry.data[CONF_SIDE] != side:
                if pair.opened is not None:
                    await self._feedback()
                    pair.peer_reported.set()
                await pair.follow(self.write_command, self._coordinator.cancel_command)
                return
            shared = partial(
                pair.send, write=self.write_command, cancel=self._coordinator.cancel_command
            )
        elif side is not None or pair is not None:
            raise invalid("myisense_pair")
        target = self.target(snoring)
        if snoring or self.pending_since is not None:
            await self._feedback()
            if (
                pair is not None
                and pair.opened is not None
                and not await self.await_report(pair.peer_reported.is_set)
            ):
                raise invalid("myisense_status")
            await self.pause(1)
        await self.seek(target, shared=shared)

    async def seek(
        self,
        target: tuple[int, int],
        *,
        shared: Callable[[bytes, float], Awaitable[None]] | None = None,
    ) -> None:
        """Press before comparing, including on equality. Stop on lost feedback."""
        pair = current_pair.get()
        await self._feedback()
        loop = asyncio.get_running_loop()
        for head, goal in ((True, target[0]), (False, target[1])):
            if pair is not None:
                pair.check()
            await self.pause(1)
            status = await self._feedback()
            up = goal > (status.head if head else status.foot)
            word = (
                (keeson.HEAD_UP if up else keeson.HEAD_DOWN)
                if head
                else (keeson.FOOT_UP if up else keeson.FOOT_DOWN)
            )
            frame = keeson.frame(word)
            check = tick = loop.time()
            until = tick + SEEK_LIMIT
            last = None
            while loop.time() < until:
                now = loop.time()
                if self.status is None or now - self._received > 2:
                    raise invalid("myisense_status")
                if now >= tick:
                    if pair is not None:
                        pair.check()
                    # The same budget covers the lane, both writes and the peer's reply.
                    async with asyncio.timeout_at(until):
                        if not head and shared is not None:
                            await shared(frame, until)
                        else:
                            await self.write_command(frame, deadline=until)
                    now = loop.time()
                    if now >= until:
                        raise BedCommandTimedOutError
                    tick = max(tick + app.INTERVAL_MS / 1000, now)
                if now >= check:
                    if self.status is None or self._sequence == last:
                        raise invalid("myisense_status")
                    value = self.status.head if head else self.status.foot
                    if value >= goal if up else value <= goal:
                        break
                    check += 1
                    last = self._sequence
                await self.pause(min(tick, check, until) - loop.time())
            else:
                raise BedCommandTimedOutError

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        keys = frozenset((*STEPS, "preset_anti_snore", "preset_memory_1", "program_memory_1"))
        if self.shared_foot:
            return keys | {"preset_flat", "preset_zero_g", "preset_tv"}
        return keys

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = [
            ControllerButtonSpec(
                "myisense_save",
                "Save position",
                lambda c: c.program_memory(1),
                translation_key="program_memory_1",
                combine_sides=False,
                requires_confirmation=True,
                enforce_confirmation=True,
                card=memory_card(1, save=True),
            ),
            *(
                ControllerButtonSpec(
                    key,
                    key.replace("_", " ").capitalize(),
                    partial(_step, word=word),
                    translation_key="massage_timer_step" if key == "massage_mode_step" else key,
                    combine_sides=False,
                    card=CARD_MASSAGE,
                )
                for key, word in STEPS.items()
            ),
            ControllerButtonSpec(
                "preset_anti_snore",
                "Anti-snore",
                lambda c: c.preset_anti_snore(),
                translation_key="preset_anti_snore",
                invalidates_position=True,
                combined_only=self.shared_foot,
                combine_sides=self.layout != "split",
                card=CARD_PRESETS,
            ),
        ]
        if self.shared_foot:
            for key, label, press in (
                ("preset_flat", "Flat", lambda ctrl: ctrl.preset_flat()),
                ("preset_zero_g", "Zero G", lambda ctrl: ctrl.preset_zero_g()),
                ("preset_tv", "TV", lambda ctrl: ctrl.preset_tv()),
            ):
                buttons.append(
                    ControllerButtonSpec(
                        key,
                        label,
                        press,
                        translation_key=key,
                        combined_only=True,
                        invalidates_position=True,
                        card=CARD_PRESETS,
                    )
                )
        for key, label in SHORTCUTS.items():
            light = key.startswith("light")
            massage = key.startswith("massage")
            position = not (light or massage)
            buttons.append(
                ControllerButtonSpec(
                    f"myisense_shortcut_{key}",
                    f"{label} shortcut",
                    partial(_shortcut, key=key),
                    translation_key=LIGHT_KEY if light else MASSAGE_KEY if massage else PRESET_KEY,
                    translation_placeholders={"action": f"{label} shortcut"},
                    combined_only=self.paired and (light or position and self.shared_foot),
                    combine_sides=light or position and self.layout != "split",
                    card=CARD_LIGHTING if light else CARD_MASSAGE if massage else CARD_PRESETS,
                    invalidates_position=position,
                )
            )
        for side in ("left", "right") if self.shared_foot else (None,):
            for snoring, label in ((True, "Snoring position"), (False, "Memory")):
                name = f"{label} for the {side} side and both feet" if side else label
                key = "snoring" if snoring else "recall"
                buttons.append(
                    ControllerButtonSpec(
                        f"myisense_{key}" + (f"_{side}" if side else ""),
                        name,
                        partial(_recall, snoring=snoring, side=side),
                        translation_key=PRESET_KEY if snoring or side else "preset_memory_1",
                        translation_placeholders={"action": name} if snoring or side else None,
                        invalidates_position=True,
                        combined_only=self.shared_foot,
                        combine_sides=self.shared_foot,
                        card=CARD_PRESETS if side or snoring else memory_card(1, save=False),
                    )
                )
        if self.layout in app.PAIRED and not self.paired:
            for finish, label in (
                (False, "Identify side with Zero G"),
                (True, "Finish identification with Flat"),
            ):
                buttons.append(
                    ControllerButtonSpec(
                        "myisense_finish" if finish else "myisense_identify",
                        label,
                        partial(_identify, finish=finish),
                        translation_key="catalog_action",
                        translation_placeholders={"action": label},
                        config=True,
                        combine_sides=False,
                        requires_confirmation=True,
                        enforce_confirmation=True,
                        invalidates_position=True,
                    )
                )
        return tuple(buttons)


async def build_controller(ctx: BuildContext) -> Base:
    return Base(ctx.coordinator, ctx.variant or "")
