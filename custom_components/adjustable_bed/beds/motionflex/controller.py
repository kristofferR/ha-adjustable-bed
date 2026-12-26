"""MotionFlex's explicit Motion products and exact-client BLE sessions."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, replace
from functools import partial
from typing import TYPE_CHECKING

from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...card import CARD_LIGHT_TOGGLE, CARD_LIGHTING
from ...codec import richmat as codec
from ...command_scheduler import (
    Delivery,
    admit_frame,
    delivered,
    note_frame_skipped,
    note_frame_written,
    note_write_not_counted,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import invalid
from ...profiles.motionflex import (
    LIGHT_DELAY_S,
    MENU_DELAY_S,
    MUSIC_PAGE,
    MUSIC_SOURCE,
    MUSIC_SOURCE_DELAY_S,
    MUSIC_SOURCE_GUARD_S,
    PRODUCTS,
    REFRESH_MS,
    REPEAT_ALARM_IDS,
    REPEAT_ALARM_PRESETS,
    REPEAT_ALARM_READ_S,
    REPEAT_ALARM_REFRESH_S,
    TRANSPORTS,
)
from ...profiles.richmat import Button
from ...state_keys import LIGHT_TIMER_OPTION, MASSAGE_TIMER_MINUTES, UNDER_BED_LIGHTS_RGB
from ..base import BedController, require_controller
from ..builder import BuildContext
from ..cancellation import cancellable, settled
from ..catalog_buttons import Kind, as_save, catalog_button
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from ..lifecycle import ControllerSession
from ..richmat.controller import RICHMAT_LEGACY_RGB_LIGHT_DEFAULT_COLOR, RichmatProfileController
from .receive import RepeatAlarmReply, Stream, Value, parse

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

ALARM = StateKey[dict[str, object] | None]("motionflex_alarm")
MUSIC_BLUETOOTH = StateKey[bool | None]("motionflex_music_bluetooth")
# The music page's Zen/USB switch, as the speaker's source.
MUSIC_SOURCE_SHOWN = StateKey[str | None]("motionflex_music_source")
SOURCE_BLUETOOTH = "Bluetooth"
SOURCE_USB = "USB"
_MUSIC = "motionflex_music_"
# Music page keys the speaker does not cover: play/pause only toggles and the bed
# reports no playback, and the vibration mode belongs with massage.
_MUSIC_BUTTONS = ("pause_play", "shake_mode")
_RGB_LIGHT = "under_bed_lights"
_LIGHT_CLOSE = "motionflex_light_off"
_REFRESH_ALARMS = "motionflex_refresh_alarms"


@dataclass(frozen=True)
class Link:
    client: BleakClient
    tx: BleakGATTCharacteristic
    rx: BleakGATTCharacteristic
    compact: bool
    generation: int


def select_link(client: BleakClient, generation: int) -> Link:
    """First write/notify handles and last matching service's encoding are independent."""
    tx = rx = None
    compact = False
    transports = {
        codec.TRANSPORTS[k].service_uuid.lower(): codec.TRANSPORTS[k]
        for k in TRANSPORTS
    }
    for service in client.services:
        transport = transports.get(service.uuid.lower())
        if transport is None:
            continue
        compact = transport.single
        for char in service.characteristics:
            if (
                tx is None
                and char.uuid.lower() == transport.write_uuid.lower()
                and "write" in char.properties
            ):
                tx = char
            if rx is None and "notify" in char.properties:
                rx = char
    if tx is None or rx is None:
        raise ValueError("MotionFlex requires a supported write and notification endpoint")
    return Link(client, tx, rx, compact, generation)


async def _save(controller: BedController, *, code: int) -> None:
    await require_controller(controller, MotionFlexController).save_preset(code)


class MotionFlexController(RichmatProfileController):
    """Shared fixed-table actions with app-specific gating and pinned cleanup."""

    def __init__(self, coordinator: AdjustableBedCoordinator, *, product: str) -> None:
        if product not in PRODUCTS:
            raise ValueError("Choose a MotionFlex model")
        self.product = PRODUCTS[product]
        self.model = product
        super().__init__(
            coordinator, self.product.wire, char_uuid=codec.TRANSPORTS["w1"].write_uuid
        )
        self._link: Link | None = None
        self._resume_link: Link | None = None
        self._notifying = False
        self._stream = Stream()
        self._events: dict[str, object] = {}
        self._last_event: str | None = None
        self._alarm: dict[str, object] | None = None
        self._repeat_alarms: dict[int, RepeatAlarmReply] = {}
        # Alarms the bed listed on this link and nobody deleted here.
        self._listed_alarms: set[int] = set()
        self._repeat_alarm_tokens: dict[int, int] = {}
        self._repeat_alarm_revision = 0
        self._repeat_alarm_allocation: tuple[int, int] | None = None
        self._repeat_alarm_event = asyncio.Event()
        self._pending_alarm: dict[str, object] | None = None
        self._alarm_ack: str | None = None
        self._alarm_complete = False
        self._alarm_ack_armed = False
        self._next_write = 0.0
        # The music page's Bluetooth and USB states: reported, or set by the
        # speaker's power and source. A report after a frame's submission wins.
        self._music_bluetooth: bool | None = None
        self._music_usb: bool | None = None
        self._bluetooth_reports = self._usb_reports = 0
        self._music_source_ready_at = 0.0

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        # These keys protect existing rows even on an offline reload. Entity
        # construction still requires a fresh reply for the selected model.
        keys = set()
        if self._has_rgb_menu:
            keys.update({("light", _RGB_LIGHT), ("select", "light_timer"), ("button", _LIGHT_CLOSE)})
        if self.product.repeat_alarm:
            keys.add(("button", _REFRESH_ALARMS))
        if self.product.music:
            keys.update(("button", _MUSIC + name) for name in _MUSIC_BUTTONS)
        return frozenset(keys)

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return () if self.supports_light_color_control else (_RGB_LIGHT,)

    def controller_button_available(self, key: str) -> bool:
        if key == _LIGHT_CLOSE:
            return self.supports_light_color_control
        if key == _REFRESH_ALARMS:
            return self._supports_alarm_list
        if key.startswith(_MUSIC):
            return self._supports_music
        return super().controller_button_available(key)

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        link = self._link
        return {
            "app": "com.richmat.motionflex",
            "model": self.model,
            "encoding": "nordic" if link and link.compact else "wilinke",
            "write_handle": link.tx.handle if link else None,
            "notify_handle": link.rx.handle if link else None,
            "last_event": self._last_event,
            "alarm": deepcopy(self._alarm),
            "repeat_alarms": [row.attributes() for row in self._repeat_alarms.values()],
            "observed": deepcopy(self._events),
        }

    def _owns_state(self) -> bool:
        owner = self._coordinator.controller
        return not isinstance(owner, BedController) or owner is self

    def _publish(self) -> None:
        if not self._owns_state():
            return
        self.forward_controller_state_updates(ALARM(deepcopy(self._alarm)))

    def _clear(self) -> None:
        self._events.clear()
        self._clear_repeat_alarms()
        self._listed_alarms.clear()
        self._repeat_alarm_event.set()
        self._stream = Stream()
        self._last_event = None
        self._pending_alarm = self._alarm = None
        self._alarm_ack = None
        self._alarm_complete = False
        self._alarm_ack_armed = False
        self._music_bluetooth = None
        self._music_usb = None
        self._publish()
        if self._owns_state():
            self.forward_controller_state_updates(
                LIGHT_TIMER_OPTION(None), MASSAGE_TIMER_MINUTES(None), UNDER_BED_LIGHTS_RGB(None)
            )
            if self.product.music:
                self.forward_controller_state_updates(MUSIC_BLUETOOTH(None), MUSIC_SOURCE_SHOWN(None))

    async def async_discover_capabilities(self) -> None:
        if self._link is not None:
            await self.stop_notify()
        self._link = None
        self._resume_link = None
        self._notifying = False
        self._clear()
        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("MotionFlex is not connected")
        self._link = select_link(client, self._coordinator.connection_generation)
        self._char_uuid = self._link.tx.uuid
        self._next_write = 0

    async def async_on_connect(self, session: ControllerSession) -> None:
        # HA creates its connection generation after capability discovery.
        link = self._link
        if link is None or self.client is not link.client or not session.is_current():
            raise ConnectionError("MotionFlex startup session changed")
        self._link = replace(link, generation=self._coordinator.connection_generation)
        await session.async_start_notify()

    def _current(self) -> Link:
        link = self._link
        if link is None:
            raise ConnectionError("MotionFlex session is not ready")
        self._check(link)
        if self.command_side not in (None, "both"):
            raise ValueError("MotionFlex's selected products do not expose split-side controls")
        return link

    def _link_is_current(self, link: Link) -> bool:
        return (
            self._link is link
            and self.client is link.client
            and link.client.is_connected
            and self._coordinator.connection_generation == link.generation
            and self._owns_state()
        )

    def _has_live_reply(self, event: str) -> bool:
        link = self._link
        return (
            self._notifying and link is not None and self._link_is_current(link)
            and self._events.get(event) is True
        )

    def _check(self, link: Link, *, cleanup: bool = False) -> None:
        if not link.client.is_connected:
            raise ConnectionError("MotionFlex client disconnected")
        if not cleanup and not self._link_is_current(link):
            raise ConnectionError("MotionFlex session changed")

    async def _write(
        self,
        link: Link,
        packet: bytes,
        *,
        cleanup: bool = False,
        own: bool = True,
        cancel: asyncio.Event | None = None,
        dispatch: Callable[[], None] | None = None,
        deadline: float | None = None,
        unless: Callable[[], bool] | None = None,
    ) -> bool:
        cancel = cancel if cancel is not None else self._coordinator.cancel_command
        async with self._ble_lock:
            self._check(link, cleanup=cleanup)
            if not cleanup and cancel.is_set():
                raise asyncio.CancelledError
            loop = asyncio.get_running_loop()
            await asyncio.sleep(max(0, self._next_write - loop.time()))
            self._check(link, cleanup=cleanup)
            if not cleanup and cancel.is_set():
                raise asyncio.CancelledError
            if deadline is not None and loop.time() >= deadline:
                return False
            if unless is not None and unless():
                return False
            if own and not cleanup:
                admit_frame(cancel)
            if dispatch is not None:
                dispatch()
            response = "write-without-response" not in link.tx.properties
            self._record_command_trace(
                link.tx.uuid, packet, response=response, characteristic=link.tx
            )

            async def write_and_record() -> None:
                self._next_write = asyncio.get_running_loop().time() + REFRESH_MS / 1000
                self._frame_submitted(packet)
                await link.client.write_gatt_char(link.tx, packet, response=response)
                self._frame_written(packet)
                if own:
                    note_frame_written(asyncio.Event() if cleanup else cancel)
                else:
                    note_write_not_counted()

            # Never hand the command lane to STOP while this write is in flight.
            await settled(write_and_record(), eager_start=True)
            self._check(link, cleanup=cleanup)
            if not cleanup and cancel.is_set():
                raise asyncio.CancelledError
            return True

    def _frame(self, link: Link, code: int) -> bytes:
        return codec.function(code, single=link.compact)

    async def _release(self, link: Link) -> None:
        if link.client.is_connected:
            await settled(self._write(link, self._frame(link, codec.STOP), cleanup=True))

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        link = self._current()
        for index in range(repeat_count):
            if index:
                await asyncio.sleep(repeat_delay_ms / 1000)
            await self._write(link, command, cancel=cancel_event)

    def _build_command(self, command_byte: int) -> bytes:
        return self._frame(self._current(), command_byte)

    async def _send(self, button: Button) -> None:
        link = self._current()
        packet = self._frame(link, self._code(button))
        # Massage and the basic-light callbacks release with STOP. Advanced
        # close is a distinct one-shot, as are preset recall and Save.
        release = button == "light_toggle" or button.startswith("massage_")
        try:
            await self._write(link, packet)
        finally:
            if release:
                await self._release(link)

    async def _move_with_stop(self, command_byte: int) -> None:
        leased_refreshes = self.leased_hold_refreshes(REFRESH_MS)
        await self._repeat_movement(
            command_byte,
            leased_refreshes or self._coordinator.motor_pulse_count,
            held=leased_refreshes is not None,
        )

    async def _repeat_movement(
        self, code: int, refreshes: int, *, held: bool, duration_ms: int | None = None
    ) -> None:
        link = self._current()
        loop = asyncio.get_running_loop()
        deadline = loop.time() + duration_ms / 1000 if duration_ms is not None else None
        submitted = False

        def mark_submitted() -> None:
            nonlocal submitted
            submitted = True

        try:
            if held and not self.product.legacy:
                await asyncio.sleep(min(duration_ms or REFRESH_MS, REFRESH_MS) / 1000)
            packet = self._frame(link, code)
            for _ in range(refreshes):
                if not await self._write(link, packet, dispatch=mark_submitted, deadline=deadline):
                    if not submitted:
                        note_frame_skipped()
                    break
        finally:
            if submitted:
                await self._release(link)

    async def _send_stop(self) -> None:
        await self._release(self._current())

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self.leased_hold_refreshes(
            REFRESH_MS
        ) or self._coordinator.motor_pulse_count, REFRESH_MS

    async def preset_memory(self, memory_num: int) -> None:
        if type(memory_num) is not int or not 1 <= memory_num <= self.memory_slot_count:
            raise ValueError("This MotionFlex model has no such memory")
        await super().preset_memory(memory_num)

    async def program_memory(self, memory_num: int) -> None:
        if type(memory_num) is not int or not 1 <= memory_num <= self.memory_slot_count:
            raise ValueError("This MotionFlex model has no such memory")
        await super().program_memory(memory_num)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(
            key for key in self.profile.codes or {}
            if key.endswith(("_up", "_down")) and not key.startswith("massage_")
        )

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if (
            control not in self.held_control_options
            or type(duration_ms) is not int
            or not 0 < duration_ms <= 60000
        ):
            raise ValueError("Choose a supported MotionFlex motor and 1..60000 ms")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        code = next(code for key, code in (self.profile.codes or {}).items() if key == control)
        await self._repeat_movement(code, duration_ms // REFRESH_MS + 1, held=True, duration_ms=duration_ms)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        if self._link is None and self._resume_link is not None:
            previous, self._resume_link = self._resume_link, None
            if (
                self.client is not previous.client
                or not previous.client.is_connected
                or self._coordinator.connection_generation != previous.generation
                or not self._owns_state()
            ):
                raise ConnectionError("MotionFlex retained session changed")
            # Never reactivate an identity captured by a retired callback.
            self._link = replace(previous)
        link = self._current()
        if self._notifying:
            return
        self._notify_callback = callback

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if not self._notifying or not self._link_is_current(link):
                return
            self.forward_raw_notification(sender.uuid, bytes(data))
            for packet in self._stream.feed(bytes(data)):
                values = parse(packet)
                if values is not None:
                    self._received(values)

        try:
            async with self._ble_lock:
                self._notifying = True
                await settled(link.client.start_notify(link.rx, receive))
            self._check(link)
            self._notifying = True
            await self._write(
                link, codec.function(0, action="deviceFunctionItemExitLimit", single=link.compact)
            )
            if self.supports_clock_sync:
                await self._sync(link)
            queries = ("deviceFunctionItemCheckClock", "deviceFunctionItemCheckLight")
            if not self.product.legacy:
                queries += ("deviceFunctionItemCheckMusic",)
            for action in queries:
                await asyncio.sleep(MENU_DELAY_S)
                await self._write(link, codec.function(1, action=action, single=link.compact))
        except BaseException:
            await self._retire(link, notifying=True)
            raise

    def on_disconnect(self) -> None:
        self._link = None
        self._resume_link = None
        self._notifying = False
        self._notify_callback = None
        self._clear()

    async def stop_notify(self) -> None:
        link = self._link
        if link is not None:
            await self._retire(link, notifying=self._notifying)

    async def _retire(self, link: Link, *, notifying: bool) -> None:
        # Fence callbacks before awaiting the old subscription's removal.
        if self._link is link:
            resumable = (
                self.client is link.client
                and link.client.is_connected
                and self._coordinator.connection_generation == link.generation
                and self._owns_state()
            )
            self.on_disconnect()
            if resumable:
                self._resume_link = link
        if notifying and link.client.is_connected:
            async with self._ble_lock:
                await settled(link.client.stop_notify(link.rx))

    def _received(self, values: dict[str, Value] | RepeatAlarmReply) -> None:
        if isinstance(values, RepeatAlarmReply):
            if self._supports_alarm_list and (values.listed or values.alarm_id in self._repeat_alarms):
                previous = self._repeat_alarms.get(values.alarm_id)
                if previous is None or replace(previous, listed=values.listed) != values:
                    self._repeat_alarm_revision += 1
                    self._repeat_alarm_tokens[values.alarm_id] = self._repeat_alarm_revision
                self._repeat_alarms[values.alarm_id] = values
                self._listed_alarms.add(values.alarm_id)
                self._last_event = "repeat_alarm_list" if values.listed else "repeat_alarm_update"
                self._repeat_alarm_event.set()
            return
        event = values.get("event")
        if isinstance(event, str):
            self._last_event = event
            self._events[event] = True
            if event == "alarm_capability":
                self._repeat_alarm_event.set()
            if (
                event in ("alarm_add_success", "alarm_cancel_success")
                and self._pending_alarm is not None
                and self._alarm_ack_armed
            ):
                self._alarm_ack = event
                self._ack_alarm()
        else:
            # Do not assign synthetic motor indexes to physical positions.
            self._events.update(values)
            self._last_event = "selected_reply"
            if self.product.music and self._owns_state():
                if "music_bluetooth" in values:
                    self._bluetooth_reports += 1
                    self._music_bluetooth = values["music_bluetooth"] is True
                    self.forward_controller_state_updates(MUSIC_BLUETOOTH(self._music_bluetooth))
                if "music_usb" in values:
                    self._usb_reports += 1
                    self._music_usb = values["music_usb"] is True
                    self.forward_controller_state_updates(_source(self._music_usb))
        color = values.get("rgb")
        # Legacy entries already use unsolicited RGB reports for their displayed color.
        if self.product.legacy and isinstance(color, list) and len(color) == 3:
            self.forward_controller_state_updates(
                UNDER_BED_LIGHTS_RGB((color[0], color[1], color[2]))
            )
        self._publish()

    def _ack_alarm(self) -> None:
        pending = self._pending_alarm
        if (
            pending is not None
            and self._alarm_complete
            and self._alarm_ack
            == ("alarm_add_success" if pending["enabled"] else "alarm_cancel_success")
        ):
            self._alarm = pending
            self._pending_alarm = None

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        axes = [("back", "head_up", "head_down"), ("legs", "feet_up", "feet_down")]
        if self.has_lumbar_support:
            axes.append(("lumbar", "lumbar_up", "lumbar_down"))
        if self.has_pillow_support:
            axes.append(("pillow", "pillow_up", "pillow_down"))
        if "head_feet_up" in (self.profile.codes or {}):
            axes.append(("head_feet", "head_feet_up", "head_feet_down"))

        def move(key: str):
            async def run(controller: BedController) -> None:
                target = require_controller(controller, MotionFlexController)
                code = next(
                    code for name, code in (target.profile.codes or {}).items() if name == key
                )
                await target._move_with_stop(code)

            return run

        return tuple(
            MotorControlSpec(
                key,
                key,
                move(up),
                move(down),
                lambda c: c.stop_all(),
                scheduler_resource="*",
                stop_scope="side",
            )
            for key, up, down in axes
        )

    async def move_head_feet_up(self) -> None:
        await self._move("head_feet_up")

    async def move_head_feet_down(self) -> None:
        await self._move("head_feet_down")

    async def preset_flat(self) -> None:
        link = self._current()
        try:
            await self._write(link, self._frame(link, self._code("flat")))
        finally:
            await self._release(link)

    async def save_preset(self, code: int) -> None:
        if code not in dict(self.product.saves).values():
            raise ValueError("This MotionFlex model has no such preset Save")
        await self.write_command(self._build_command(code))

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = []
        if super().supports_lights:
            toggle = catalog_button("toggle_light", "Toggle under-bed light", lambda c: c.lights_toggle())
            assert toggle is not None
            specs.append(replace(
                toggle, translation_key="toggle_light", translation_placeholders=None,
                card=CARD_LIGHT_TOGGLE, icon="mdi:lightbulb",
            ))
        for name, code in self.product.saves:
            spec = catalog_button(
                "motionflex_save_" + name,
                "Save " + name.replace("_", " "),
                partial(_save, code=code),
            )
            assert spec is not None
            specs.append(as_save(spec))
        if self.supports_light_color_control:

            async def close(controller: BedController) -> None:
                await require_controller(controller, MotionFlexController).lights_off()

            specs.append(
                ControllerButtonSpec(
                    _LIGHT_CLOSE, "Turn light off", close, card=CARD_LIGHTING
                )
            )
        if self._supports_music:
            for name in _MUSIC_BUTTONS:
                label = MUSIC_PAGE[name][0]
                spec = catalog_button(
                    _MUSIC + name,
                    label,
                    partial(_music, name=name),
                    kind=Kind.EXTRA,
                    cancel_movement=False,
                )
                assert spec is not None
                specs.append(spec)
        if self._supports_alarm_list:
            specs.append(
                ControllerButtonSpec(
                    _REFRESH_ALARMS,
                    "Refresh alarms",
                    lambda c: require_controller(c, MotionFlexController).refresh_alarms(),
                    diagnostic=True,
                    scheduler_resource="configuration",
                    cancel_movement=False,
                    requires_live_connection=True,
                )
            )
        return tuple(specs)

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if not self.product.music:
            return ()
        return (
            ControllerMediaPlayerSpec(
                "speaker",
                # Bluetooth music is the page's power; D8 toggles it, so the
                # controller sends it only to change the reported state.
                power_key=MUSIC_BLUETOOTH,
                set_power_fn=lambda c, on: require_controller(
                    c, MotionFlexController
                ).set_music_bluetooth(on),
                next_fn=partial(_music, name="next_song"),
                previous_fn=partial(_music, name="previous_song"),
                volume_up_fn=partial(_music, name="volume_up"),
                volume_down_fn=partial(_music, name="volume_down"),
                source_key=MUSIC_SOURCE_SHOWN,
                sources=(SOURCE_BLUETOOTH, SOURCE_USB),
                select_source_fn=lambda c, source: require_controller(
                    c, MotionFlexController
                ).set_music_usb(source == SOURCE_USB),
                available_fn=lambda c: isinstance(c, MotionFlexController) and c._supports_music,
                # Off by default, like the page's other music controls.
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def _supports_music(self) -> bool:
        return self.product.music and self._has_live_reply("music_capability")

    async def music(self, name: str) -> None:
        """One button of the music page, which opens after the music reply."""
        if name not in MUSIC_PAGE or name == "bluetooth":
            raise invalid("option_unavailable")
        if not self._supports_music:
            raise invalid("motionflex_music_not_reported")
        link = self._current()
        await self._write(link, self._frame(link, MUSIC_PAGE[name][1]))

    async def set_music_bluetooth(self, on: bool) -> None:
        """Bluetooth music on or off: D8 toggles, so it is sent only to change it."""
        if not self._supports_music:
            raise invalid("motionflex_music_not_reported")
        if self._music_bluetooth is None:
            raise invalid("motionflex_music_bluetooth_unknown")
        if on == self._music_bluetooth:
            return
        # A report that it already matches makes the toggle unneeded.
        await self._toggle_bluetooth(self._current(), on, unless=lambda: self._music_bluetooth == on)

    async def _toggle_bluetooth(
        self,
        link: Link,
        on: bool,
        *,
        submitted: Callable[[], None] | None = None,
        unless: Callable[[], bool] | None = None,
    ) -> bool:
        # The page shows the new state once the toggle is sent; a bed report
        # after submission wins. Reports are counted as the frame is submitted.
        reports: int | None = None

        def dispatch() -> None:
            nonlocal reports
            reports = self._bluetooth_reports
            if submitted is not None:
                submitted()

        def show(delivery: Delivery) -> None:
            if (
                delivery is Delivery.SENT
                and reports == self._bluetooth_reports
                and self._link_is_current(link)
            ):
                self._music_bluetooth = on
                self.forward_controller_state_updates(MUSIC_BLUETOOTH(on))

        with delivered(show):
            return await self._write(
                link,
                self._frame(link, MUSIC_PAGE["bluetooth"][1]),
                dispatch=dispatch,
                unless=unless,
            )

    async def set_music_usb(self, on: bool) -> None:
        """The music page's Zen/USB switch: Bluetooth music on first, then the source."""
        if not self._supports_music:
            raise invalid("motionflex_music_not_reported")
        if self._music_usb is None:
            raise invalid("motionflex_music_source_unknown")
        link = self._current()
        loop = asyncio.get_running_loop()
        if on == self._music_usb or loop.time() < self._music_source_ready_at:
            return  # The app's switch only reports changes, and ignores taps for 2 s.
        self._music_source_ready_at = loop.time() + MUSIC_SOURCE_GUARD_S
        frames = 1 if self._music_bluetooth else 2
        submitted = 0
        captured: int | None = None

        def count() -> None:
            nonlocal submitted
            submitted += 1

        def source_sent() -> None:
            nonlocal captured
            captured = self._usb_reports
            count()

        def show(delivery: Delivery) -> None:
            if (
                delivery is Delivery.SENT
                and captured is not None
                and self._link_is_current(link)
                and self._usb_reports == captured
            ):
                self._music_usb = on
                self.forward_controller_state_updates(_source(on))

        try:
            if frames == 2 and not await self._toggle_bluetooth(
                # A report that Bluetooth is already on, or that the source already
                # matches, makes the toggle unneeded.
                link,
                True,
                submitted=count,
                unless=lambda: self._music_bluetooth or self._music_usb == on,
            ):
                if self._music_usb == on:
                    frames = 0  # The bed already plays the requested source.
                    return
                frames = 1
            await cancellable(
                asyncio.sleep(MUSIC_SOURCE_DELAY_S), self._coordinator.cancel_command
            )
            with delivered(show):
                # A report that the source already matches makes C4 unneeded.
                if not await self._write(
                    link,
                    self._frame(link, MUSIC_SOURCE),
                    dispatch=source_sent,
                    unless=lambda: self._music_usb == on,
                ):
                    frames -= 1
        finally:
            for _ in range(frames - submitted):
                # A frame held back: the switch reached the bed in part or not at all.
                note_frame_skipped()

    @property
    def supports_massage(self) -> bool:
        return self.product.has_massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_toggle_control(self) -> bool:
        return False

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_head_massage_toggle_control(self) -> bool:
        return self.product.legacy

    @property
    def supports_foot_massage_toggle_control(self) -> bool:
        return self.product.legacy

    @property
    def supports_head_massage_intensity_up_control(self) -> bool:
        return "massage_head_up" in (self.profile.codes or {})

    @property
    def supports_foot_massage_intensity_up_control(self) -> bool:
        return "massage_foot_up" in (self.profile.codes or {})

    async def massage_head_up(self) -> None:
        await self._send("massage_head_up")

    async def massage_foot_up(self) -> None:
        await self._send("massage_foot_up")

    @property
    def supports_massage_timer(self) -> bool:
        return self.supports_massage

    @property
    def massage_timer_options(self) -> list[int]:
        return [10, 20, 30] if self.supports_massage else []

    async def massage_off(self) -> None:
        await self._send("massage_off")

    async def set_massage_timer(self, minutes: int) -> None:
        buttons: dict[int, Button] = {
            0: "massage_off",
            10: "massage_timer_10",
            20: "massage_timer_20",
            30: "massage_timer_30",
        }
        if type(minutes) is not int or minutes not in buttons:
            raise ValueError("Choose Off, 10, 20 or 30 minutes")
        link = self._current()
        with self.sent_state(
            MASSAGE_TIMER_MINUTES(minutes),
            is_current=lambda: self._link is link and self._owns_state(),
        ):
            await self._send(buttons[minutes])

    @property
    def _has_rgb_menu(self) -> bool:
        return "light_off" in (self.profile.codes or {})

    def _light_ready(self) -> None:
        if not self._has_rgb_menu:
            raise NotImplementedError
        if not self.supports_light_color_control:
            raise invalid("motionflex_light_not_reported")

    @property
    def supports_lights(self) -> bool:
        return super().supports_lights or self.supports_light_color_control

    @property
    def supports_discrete_light_control(self) -> bool:
        # The RGB entity uses the verified close; authorization stays reply-gated.
        return self.supports_light_color_control

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return False

    @property
    def supports_light_toggle_control(self) -> bool:
        # A retained RGB entity must not fall back to toggle on capability loss.
        return False

    @property
    def supports_light_color_control(self) -> bool:
        return self._has_rgb_menu and self._has_live_reply("light_capability")

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        # MotionFlex uses the same Richmat two-frame RGB write as legacy RGB.
        return RICHMAT_LEGACY_RGB_LIGHT_DEFAULT_COLOR if self._has_rgb_menu else None

    @property
    def supports_light_timer(self) -> bool:
        return self.supports_light_color_control

    @property
    def light_timer_available_fn(self) -> Callable[[BedController], bool]:
        return lambda controller: (
            isinstance(controller, MotionFlexController) and controller.supports_light_color_control
        )

    @property
    def light_timer_options(self) -> list[str]:
        return ["Always On", *(f"{m} min" for m in range(1, 16))]

    async def lights_off(self) -> None:
        self._light_ready()
        await self._send("light_off")

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        self._light_ready()
        if len(rgb_color) != 3 or any(type(v) is not int or not 0 <= v <= 255 for v in rgb_color):
            raise invalid("motionflex_light_color")
        link = self._current()
        with self.sent_state(
            UNDER_BED_LIGHTS_RGB(rgb_color),
            is_current=lambda: self._link_is_current(link),
        ):
            await self._write(link, codec.rgb(*rgb_color))

    async def set_light_timer(self, timer_option: str) -> None:
        self._light_ready()
        if timer_option not in self.light_timer_options:
            raise invalid("motionflex_light_timer")
        seconds = 0 if timer_option == "Always On" else int(timer_option.split()[0]) * 60
        link = self._current()
        await asyncio.sleep(LIGHT_DELAY_S)
        encoded = seconds or 65535
        with self.sent_state(
            LIGHT_TIMER_OPTION(timer_option),
            is_current=lambda: self._link_is_current(link),
        ):
            await self._write(link, codec.light_timer(encoded >> 8, encoded & 255))

    @property
    def supports_clock_sync(self) -> bool:
        return self.product.clock

    async def _sync(self, link: Link) -> None:
        packets = codec.time_sync(dt_util.now(), build=codec.record_20_len, first_hex=True)
        for packet in packets:
            await self._write(link, packet)

    async def sync_clock(self) -> None:
        if not self.supports_clock_sync:
            raise NotImplementedError
        await self._sync(self._current())

    @property
    def _supports_alarm_list(self) -> bool:
        return self.product.repeat_alarm and self._has_live_reply("alarm_capability")

    def _clear_repeat_alarms(self) -> None:
        self._repeat_alarms.clear()
        self._repeat_alarm_tokens.clear()
        self._repeat_alarm_allocation = None
        self._repeat_alarm_revision += 1
        self._repeat_alarm_event.clear()

    async def refresh_alarms(self, *, own: bool = True) -> None:
        if not self._supports_alarm_list:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        await self._write(
            self._current(), codec.record_20_len(5, 1, 0, (0,)), own=own,
            dispatch=self._clear_repeat_alarms,
        )

    @property
    def alarm_capability_requires_live(self) -> bool:
        return self.product.repeat_alarm

    async def async_prepare_alarm_capability(self) -> None:
        if self.product.repeat_alarm and not self._supports_alarm_list:
            link = self._current()
            try:
                await self._wait_for_repeat_alarm_reply(link, lambda: self._supports_alarm_list)
            except TimeoutError as err:
                raise invalid("alarm_not_supported", device_name=self._coordinator.name) from err

    async def _wait_for_repeat_alarm_reply(self, link: Link, received: Callable[[], bool]) -> None:
        # The notification listener sets this event for the clock and record replies.
        async with asyncio.timeout(REPEAT_ALARM_READ_S):
            while not received():
                self._repeat_alarm_event.clear()
                await cancellable(self._repeat_alarm_event.wait(), self._coordinator.cancel_command)
                self._check(link)
        self._check(link)

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self._supports_alarm_list:
            return AlarmCapability(
                wake_actions=tuple(REPEAT_ALARM_PRESETS), weekdays=True, slots=255, first_slot=0,
                live_check=True, live_slots=True, requires_wake_action=True,
                confirm_actions=frozenset({"memory_1"}),
            )
        if not self.product.legacy:
            return None
        return AlarmCapability(
            wake_actions=tuple(
                k for k in ("zero_g", "anti_snore", "tv") if k in (self.profile.codes or {})
            )
            + (("memory_1",) if self.profile.memory else ()),
            requires_wake_action=True,
        )

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        capability = self.alarm_capability
        if capability is None:
            raise invalid("alarm_not_supported", device_name=self._coordinator.name)
        unused: dict[str, object] = {
            "massage": False,
            "head_massage_level": 0,
            "foot_massage_level": 0,
            "massage_intensity": 1,
            "massage_duration": None,
            "sleep_timer": None,
            "massage_zone": None,
            "mattress_side": None,
            "sound": "none",
            "light": False,
        }
        if not self.product.repeat_alarm:
            unused.update(weekdays=(), slot=1, confirm_custom_position=False, record_identity=None)
        if any(
            type(getattr(alarm, key)) is not type(value) or getattr(alarm, key) != value
            for key, value in unused.items()
        ):
            raise ValueError("Unsupported MotionFlex alarm field")
        if (
            type(alarm.enabled) is not bool
            or type(alarm.hour) is not int
            or not 0 <= alarm.hour <= 23
            or type(alarm.minute) is not int
            or not 0 <= alarm.minute <= 59
            or alarm.reference_time.utcoffset() is None
            or alarm.enabled
            and (
                not alarm.time_provided
                or alarm.wake_action not in capability.wake_actions
            )
            or not alarm.enabled
            and alarm.wake_action not in ("none", *capability.wake_actions)
        ):
            raise ValueError(
                "MotionFlex requires a valid local time and a model-supported wake preset"
            )
        if self.product.repeat_alarm:
            if not alarm.enabled and not alarm.slot_provided:
                raise invalid("alarm_slot_required", device_name=self._coordinator.name)
            if (
                type(alarm.slot) is not int or not 0 <= alarm.slot <= 255
                or any(type(day) is not int or not 0 <= day <= 6 for day in alarm.weekdays)
            ):
                raise invalid("option_unavailable")
            return
        self._alarm_packets(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if not self.product.repeat_alarm:
            return
        self.validate_alarm(alarm)
        link = self._current()
        await self.refresh_alarms(own=False)
        if alarm.slot_provided:
            await self._wait_for_repeat_alarm_record(link, alarm.slot)
            return
        await cancellable(asyncio.sleep(REPEAT_ALARM_READ_S), self._coordinator.cancel_command)
        self._check(link)
        if self._listed_alarms - self._repeat_alarms.keys():
            # A lost record looks like a free number, and the new alarm would replace it.
            raise invalid("motionflex_alarm_list")
        number = next((number for number in REPEAT_ALARM_IDS if number not in self._repeat_alarms), None)
        if number is None:
            raise invalid("motionflex_alarm_full")
        self._repeat_alarm_allocation = (number, self._repeat_alarm_revision)

    async def _wait_for_repeat_alarm_record(self, link: Link, number: int) -> None:
        try:
            await self._wait_for_repeat_alarm_reply(link, lambda: number in self._repeat_alarms)
        except TimeoutError as err:
            raise invalid("motionflex_alarm_record") from err

    def _record_identity(self, number: int) -> tuple[int, int] | None:
        if self._supports_alarm_list and (token := self._repeat_alarm_tokens.get(number)) is not None:
            return number, token
        return None

    def alarm_record_identity(self, alarm: AlarmRequest) -> tuple[int, int] | None:
        if not self._supports_alarm_list:
            return None
        if alarm.slot_provided:
            return self._record_identity(alarm.slot)
        if self._repeat_alarm_allocation is not None and self._repeat_alarm_allocation[1] == self._repeat_alarm_revision:
            return self._repeat_alarm_allocation
        return None

    async def _write_repeat_alarm(
        self,
        packet: bytes,
        current_identity: Callable[[], tuple[int, int] | None],
        identity: tuple[int, int],
        *,
        deletes: bool = False,
    ) -> None:
        link = self._current()
        submitted = False

        def admit() -> None:
            nonlocal submitted
            if current_identity() != identity:
                raise invalid("motionflex_alarm_record")
            submitted = True

        try:
            await self._write(link, packet, dispatch=admit)
        finally:
            if submitted and self._link_is_current(link):
                self._clear_repeat_alarms()
                # The bed can have saved it even if the write failed or STOP cut it short.
                self._listed_alarms.add(identity[0])
        if deletes:
            self._listed_alarms.discard(identity[0])
        await cancellable(asyncio.sleep(REPEAT_ALARM_REFRESH_S), self._coordinator.cancel_command)
        self._check(link)
        await self.refresh_alarms(own=False)

    async def _configure_repeat_alarm(self, alarm: AlarmRequest) -> None:
        identity = self.alarm_record_identity(alarm)
        if identity is None or (alarm.record_identity is not None and identity != alarm.record_identity):
            raise invalid("motionflex_alarm_record")
        number = identity[0]
        if alarm.enabled:
            mask = 1 | sum(0x80 >> day for day in set(alarm.weekdays))
            packet = codec.record_20_len(5, 1, 1, (
                number, 0, alarm.hour, alarm.minute, REPEAT_ALARM_PRESETS[alarm.wake_action], mask,
            ))
        else:
            row = self._repeat_alarms[number]
            packet = codec.record_20_len(5, 1, 1, (
                number, row.auxiliary, row.hour, row.minute, row.preset_code, row.mask & 0xFE,
            ))
        await self._write_repeat_alarm(packet, partial(self.alarm_record_identity, alarm), identity)

    async def delete_repeat_alarm(self, number: int) -> None:
        await self.async_prepare_alarm_capability()
        link = self._current()
        await self.refresh_alarms(own=False)
        await self._wait_for_repeat_alarm_record(link, number)
        identity = self._record_identity(number)
        if identity is None:
            raise invalid("motionflex_alarm_record")
        await self._write_repeat_alarm(
            codec.record_20_len(5, 2, 1, (number,)), partial(self._record_identity, number), identity,
            deletes=True,
        )

    def _alarm_packets(self, alarm: AlarmRequest) -> tuple[bytes, bytes]:
        if not alarm.enabled:
            return codec.countdown(0, 0)
        # Use the service's selected occurrence but reject a stale queued request.
        # Never clamp a negative helper result into a different wire operation.
        start = dt_util.now().replace(second=0, microsecond=0)
        minutes = int((alarm.occurrence().timestamp() - start.timestamp()) / 60)
        if type(minutes) is not int or not 1 <= minutes <= 65535:
            raise ValueError("MotionFlex alarm countdown must be 1..65535 minutes")
        code = (
            self.profile.memory[0][0]
            if alarm.wake_action == "memory_1"
            else next(
                code for key, code in (self.profile.codes or {}).items() if key == alarm.wake_action
            )
        )
        return codec.countdown(minutes, code)

    def _arm_alarm_ack(self) -> None:
        self._alarm_ack_armed = True

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        self.validate_alarm(alarm)
        if self.product.repeat_alarm:
            await self._configure_repeat_alarm(alarm)
            return
        link = self._current()
        packets = self._alarm_packets(alarm)
        started = False

        def start() -> None:
            nonlocal started
            started = True
            self._pending_alarm = {
                "enabled": alarm.enabled,
                "hour": alarm.hour,
                "minute": alarm.minute,
                "wake_action": alarm.wake_action,
            }
            self._alarm_complete = False
            self._alarm_ack_armed = False
            self._alarm_ack = None

        try:
            for index, packet in enumerate(packets):
                await self._write(link, packet, dispatch=self._arm_alarm_ack if index else start)
            self._alarm_complete = True
            self._ack_alarm()
            self._publish()
        except BaseException:
            if not started:
                raise  # The bed still has its previous alarm.
            self._pending_alarm = self._alarm = None
            self._alarm_complete = False
            self._alarm_ack_armed = False
            self._alarm_ack = None
            self._publish()
            raise


def _source(usb: bool) -> StateUpdate:
    """The speaker source the page's USB state shows."""
    return MUSIC_SOURCE_SHOWN(SOURCE_USB if usb else SOURCE_BLUETOOTH)


async def _music(controller: BedController, *, name: str) -> None:
    await require_controller(controller, MotionFlexController).music(name)


async def build_controller(ctx: BuildContext) -> MotionFlexController:
    return MotionFlexController(ctx.coordinator, product=ctx.variant or "")
