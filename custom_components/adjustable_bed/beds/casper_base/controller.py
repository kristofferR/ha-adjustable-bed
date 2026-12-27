"""Casper Base app controller: drives ``codec/richmat.py`` from the selected profile."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, ClassVar, Final, Protocol

from homeassistant.util import dt as dt_util

from ...card import CARD_AUDIO
from ...codec import richmat as codec
from ...command_scheduler import (
    Delivery,
    copy_context_without_command,
    delivered,
    note_frame_skipped,
)
from ...controller_state import StateKey, StateUpdate
from ...errors import failed, invalid
from ...execution import ExecutionProfile
from ...position_estimate import notify_untracked_preset
from ...profiles.casper import (
    ACTIONS,
    ANTI_SNORE,
    LIGHT_OFF,
    MUSIC_BLUETOOTH,
    PROFILES,
    QUERIES,
    TRANSPORTS,
    Action,
    ProductRow,
    light_duration,
)
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import (
    LIGHT_LEVEL,
    LIGHT_TIMER_OPTION,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..base import BedController, ProfileExecution, require_controller
from ..builder import BuildContext
from ..cancellation import settled
from ..catalog_buttons import Kind, catalog_button, massage_timer_minutes, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)
from ..richmat.key_names import KeyNames, key_names
from ..richmat.labels import function_label
from ..richmat_stop import RichmatStop, ends_position
from .protocol import (
    RGB_TIMERS,
    CasperBaseActions,
    Event,
    MainReceive,
    Request,
    alarm_countdown,
    decode_main,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

CASPER_BASE_MODEL: Final = StateKey[str]("casper_base_model")
CASPER_BASE_EVENTS: Final = StateKey[dict[str, object]]("casper_base_events")
CASPER_BASE_ALARMS: Final = StateKey[list[dict[str, object]]]("casper_base_alarms")
CASPER_BASE_ERROR: Final = StateKey[str]("casper_base_error")
CASPER_BASE_MUSIC_BLUETOOTH: Final = StateKey[bool | None]("casper_base_music_bluetooth")
# The state the Bluetooth music switch asks for, through the music page's action.
_BLUETOOTH_REQUEST: ContextVar[bool | None] = ContextVar(
    "casper_music_bluetooth_request", default=None
)


class _Unneeded(Exception):
    """A report before submission already shows the state a toggle would set."""
# Service -> (write characteristic, bare opcodes), in the library's lookup order.
GATT = {
    transport.service_uuid: (transport.write_uuid, transport.single)
    for transport in (codec.TRANSPORTS[key] for key in TRANSPORTS)
}
TICK_S = 0.1
"""Every write, the first and each queued one, waits one tick."""
SOUNDTRACK_GUARD_S = 2
"""A soundtrack switch within this time of the last one is dropped."""
SOUNDTRACK_DELAY_S = 0.9
"""The soundtrack switch follows its Bluetooth switch after this delay."""
LIGHT_ALWAYS_ON: Final = "Always On"
"""The light timer option that keeps the light on until it is turned off."""
LIGHT_TIMER_OPTIONS: Final = (LIGHT_ALWAYS_ON, *(f"{minute} min" for minute in range(1, 16)))
LIGHT_PAGE_WAIT_S = 1.0
"""Time to wait for the light capability reply after connecting."""
MUSIC_PAGE_WAIT_S = LIGHT_PAGE_WAIT_S
"""Time to wait for the music capability reply after connecting."""
LIGHT_FRAME_GAP_S = 0.4
"""Minimum spacing after a light write, based on Casper Base MAX hardware."""
LIGHT_REPEAT_WINDOW_S = 5.0
"""How long a repeat of the last delivered light setting can be skipped."""
PRESET_SETTLE_S = 45.0
"""Allow a recalled position to finish moving before writing a light frame."""
LIGHT_FLUSH_TRIES = 3
"""Sends of held light frames before giving up, when newer commands keep cancelling them."""
SNORE_POLL_S = 3
"""The external snore detector is sampled this often, first after one period."""
PRESET_MOVES: Final = frozenset(
    {
        "MemoryPosition1",
        "MemoryPosition2",
        "MemoryPosition3",
        "AntiSnoring",
        "LoungePosition",
        "ZeroGravity",
        "TVPosition",
        "MotorReset",
    }
)
"""Recalls the base runs on its own, so travel-time estimates cannot follow them."""


@dataclass(frozen=True, slots=True)
class _LightWrite:
    packet: bytes
    updates: tuple[StateUpdate, ...] = ()
    colour: tuple[tuple[int, int, int], int] | None = None


def light_colour_frame(red: int, green: int, blue: int) -> bytes:
    """The colour frames, with no ``6E`` after either frame's header.

    The bed splits its input at ``6E``, so a channel or checksum byte of that
    value cuts the colour short and the bed ignores it. A one-step change to a
    channel avoids it and is not visible.
    """
    rgb = [red, green, blue]
    for _ in range(8):
        packet = codec.rgb(*rgb)
        clash = [i for i in (1, 2, 3, 4, 6, 7, 8, 9) if packet[i] == codec.BED]
        if not clash:
            return packet
        i = clash[0]
        # Bytes 3-4 belong to red's frame; 7-9 to green and blue's.
        channel = 0 if i <= 4 else 1 if i == 7 else 2
        rgb[channel] += -1 if rgb[channel] > 0 else 1
    return codec.rgb(*rgb)


class ProductProfile(ExecutionProfile, Protocol):
    """What this controller reads from a Casper Base or Hush Base profile."""

    @property
    def key(self) -> str: ...

    @property
    def row(self) -> ProductRow: ...


# Memory slots the shared memory buttons recall and save.
_GENERIC_MEMORY: Final = frozenset(f"MemoryPosition{slot}" for slot in range(1, 4))


def action_label(name: str) -> str:
    return function_label(name)


async def invoke(
    controller: BedController, action: str, *, save: bool = False, music_page: bool = False
) -> None:
    target = controller
    if not isinstance(target, CasperBaseController):
        raise TypeError("Casper Base controller required")
    await target.async_perform_casper_base_action(action, save=save, music_page=music_page)


async def _set_music_bluetooth(controller: BedController, on: bool) -> None:
    await require_controller(controller, CasperBaseController).set_music_bluetooth(on)


def _music_bluetooth_known(controller: BedController) -> bool:
    # D8 toggles, so a request needs the reported state.
    return (
        isinstance(controller, CasperBaseController)
        and controller._music_page_offered
        and controller._music_bluetooth is not None
    )


# One spec for every receiver, so a two-address pair's parent offers it for both sides.
_MUSIC_BLUETOOTH_SWITCH: Final = ControllerSwitchSpec(
    "casper_music_bluetooth",
    "casper_music_bluetooth",
    _set_music_bluetooth,
    CASPER_BASE_MUSIC_BLUETOOTH,
    icon="mdi:bluetooth-audio",
    available_fn=_music_bluetooth_known,
    cancel_running=False,
    # The pair's parent switches both sides, as its button did.
    combine_sides=True,
    card=CARD_AUDIO,
    # Off by default, like the page's other music controls.
    entity_registry_enabled_default=False,
)


class CasperBaseController(ProfileExecution[ProductProfile], RichmatStop, CasperBaseActions):
    """Use selected product actions with live coherent service/characteristic pairing."""

    profiles: ClassVar[Mapping[str, ProductProfile]] = PROFILES
    action_catalog: ClassVar[Sequence[Action]] = ACTIONS

    def __init__(self, coordinator: AdjustableBedCoordinator, *, product: str) -> None:
        super().__init__(coordinator)
        profile = self.profiles.get(product)
        if profile is None:
            raise ValueError("Choose an explicit Casper Base product profile")
        self.profile = profile
        self.product = profile.row
        self.model = product
        self._link_client: BleakClient | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._notify_char: BleakGATTCharacteristic | None = None
        self._single = False
        self._receive = MainReceive()
        self.events: dict[str, object] = {}
        self.alarms: list[dict[str, object]] = []
        self._snore_poll: asyncio.Task[None] | None = None
        self._snore_count = 0
        self._music_debounce_until = 0.0
        self._light_rgb: tuple[int, int, int] = (255, 255, 255)
        self._light_level = 100
        self._light_frame_at = 0.0
        self._light_state_at = 0.0  # when the last colour or off frame reached the bed
        self._light_frame_sent = False
        self._last_light_packet = b""
        previous = coordinator.capability_controller
        if not isinstance(previous, CasperBaseController) or previous.model != product:
            previous = None
        self._preset_until = previous._preset_until if previous is not None else 0.0
        self._light_previously_confirmed = previous is not None and (
            previous._light_previously_confirmed or "light_available" in previous.events
        )
        # The latest held light frame of each kind ("state" or "timer"), with
        # the values it publishes once sent.
        self._pending_light: dict[str, _LightWrite] = {}
        self._hold_ended = asyncio.Event()
        self._light_flush: asyncio.Task[None] | None = None
        self._light_page_ready = asyncio.Event()
        # The music page opens on this connection's music reply. A bed that has
        # answered before keeps its buttons available between connections.
        self._music_page_ready = asyncio.Event()
        self._music_previously_confirmed = previous is not None and (
            previous._music_previously_confirmed or "music_available" in previous.events
        )
        # The last Bluetooth audio state carries over until the bed reports again;
        # None until the bed reports it or the page switches it.
        self._music_bluetooth: bool | None = (
            previous._music_bluetooth if previous is not None else None
        )
        # Bluetooth audio reports, so a later one wins over a pending write's own update.
        self._music_bluetooth_reports = 0
        self._startup_deferred = False

    @property
    def control_characteristic_uuid(self) -> str:
        return self._write_char.uuid if self._write_char else codec.TRANSPORTS["w1"].write_uuid

    @property
    def supports_single_address_pairing(self) -> bool:
        return self.product[11] and self._write_char is not None and not self._single

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_casper_base_controls(self) -> bool:
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return "MotorReset" in self.actions

    @property
    def supports_memory_presets(self) -> bool:
        return self.memory_slot_count > 0

    @property
    def memory_slot_count(self) -> int:
        return max((i for i in range(1, 4) if f"MemoryPosition{i}" in self.actions), default=0)

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets

    def validate_memory_recall(self, memory_num: int) -> None:
        if f"MemoryPosition{memory_num}" not in self.actions:
            raise ValueError("This memory slot is unavailable")

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        item = self.actions.get(f"MemoryPosition{memory_num}")
        return item is not None and item[1] is not None

    @property
    def requires_persistent_connection(self) -> bool:
        return super().requires_persistent_connection or self._snore_poll is not None

    def controller_button_available(self, key: str) -> bool:
        return not key.startswith("casper_music_page_") or self._music_page_offered

    @property
    def _music_page_offered(self) -> bool:
        return bool(self.product[8]) and (
            "music_available" in self.events or self._music_previously_confirmed
        )

    offers_ordinary_light: ClassVar[bool] = True
    """Subclasses give the light flags their own meaning and drive their own light."""

    # Ordinary light page: the product's light flag without the RGB-strip flag,
    # opened by the bed's light capability reply. The bed reports no light state.
    @property
    def _has_light_page(self) -> bool:
        return self.offers_ordinary_light and bool(self.product[6]) and not self.product[7]

    @property
    def _light_page_open(self) -> bool:
        return self._has_light_page and "light_available" in self.events

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return self._has_light_page

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        # The light and its timer appear once the light capability reply arrives.
        if self._has_light_page and not self._light_page_open:
            return frozenset(
                {("light", "under_bed_lights"), ("select", "light_timer"), ("number", "light_level")}
            )
        return frozenset()

    @property
    def supports_lights(self) -> bool:
        return self._light_page_open

    @property
    def supports_discrete_light_control(self) -> bool:
        return self._light_page_open

    @property
    def supports_explicit_light_off_control(self) -> bool:
        # An existing light can wait for the capability reply on the new link.
        return self._has_light_page or super().supports_explicit_light_off_control

    @property
    def light_state_is_assumed(self) -> bool:
        return self._has_light_page or super().light_state_is_assumed

    @property
    def supports_explicit_light_on_control(self) -> bool:
        # The colour frame is the light-on command: one frame per change, since
        # the bed shows only the first of two light frames sent close together.
        return False

    @property
    def supports_light_color_control(self) -> bool:
        return self._light_page_open

    @property
    def light_color_control_pending(self) -> bool:
        return self._has_light_page and not self._light_page_open

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self._light_page_open else None

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        return self._light_rgb

    @property
    def supports_light_level_control(self) -> bool:
        return self._light_page_open

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def persisted_app_state(self) -> Mapping[str, object] | None:
        # The bed reports neither, so a new connection starts from the last ones
        # sent, and the brightness number dims the light's own colour.
        if not self._has_light_page:
            return None
        return {"light_rgb": list(self._light_rgb), "light_level": self._light_level}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        if not state:
            return  # Nothing saved yet: keep white at full brightness.
        rgb, level = state.get("light_rgb"), state.get("light_level")
        if not (
            isinstance(rgb, list)
            and len(rgb) == 3
            and all(type(c) is int and 0 <= c <= 255 for c in rgb)
        ):
            raise ValueError("Invalid saved light colour")
        if type(level) is not int or not 1 <= level <= 100:
            raise ValueError("Invalid saved light level")
        self._light_rgb = (rgb[0], rgb[1], rgb[2])
        self._light_level = level

    @property
    def light_color_carries_level(self) -> bool:
        return self._has_light_page

    @property
    def supports_rgb_turn_on(self) -> bool:
        return self._has_light_page

    @property
    def publishes_rgb_light_state(self) -> bool:
        return self._has_light_page

    async def lights_on(self) -> None:
        await self.lights_on_rgb(None, None)

    async def lights_on_rgb(
        self, rgb_color: tuple[int, int, int] | None, level: int | None
    ) -> None:
        if level is not None and level <= 0:
            await self.lights_off()
            return
        if await self._require_light_page():
            await self._send_light_colour(rgb_color, level)

    async def set_light_color_with_level(
        self, rgb_color: tuple[int, int, int], level: int
    ) -> None:
        await self.lights_on_rgb(rgb_color, level)

    async def set_light_level(self, level: int) -> None:
        if level <= 0:
            await self.lights_off()
            return
        if not await self._require_light_page():
            return
        level = min(level, 100)
        if (
            level == self._light_level
            and self._last_light_packet == self._light_colour_frame(self._light_rgb, level)
            and asyncio.get_running_loop().time() - self._light_state_at < LIGHT_REPEAT_WINDOW_S
            and "state" not in self._pending_light  # a held change still needs replacing
        ):
            return  # The colour frame just sent already carried this level.
        await self._send_light_colour(level=level)

    @staticmethod
    def _light_colour_frame(rgb: tuple[int, int, int], level: int) -> bytes:
        # The bed dims by channel value, so brightness scales the colour.
        red, green, blue = rgb
        return light_colour_frame(*(round(c * level / 100) for c in (red, green, blue)))

    async def _send_light_colour(
        self,
        rgb: tuple[int, int, int] | None = None,
        level: int | None = None,
    ) -> None:
        pending = self._pending_light.get("state")
        current_rgb, current_level = (
            pending.colour if pending and pending.colour else (self._light_rgb, self._light_level)
        )
        rgb = current_rgb if rgb is None else rgb
        level = current_level if level is None else min(level, 100)
        await self._send_light(_LightWrite(
            self._light_colour_frame(rgb, level),
            (LIGHT_LEVEL(level), UNDER_BED_LIGHTS_ON(True), UNDER_BED_LIGHTS_RGB(rgb)),
            (rgb, level),
        ))

    async def _send_light(
        self, write: _LightWrite, *, slot: str = "state", held: bool = False
    ) -> None:
        """Keep the latest light request per slot until the moving recall settles."""
        if self._startup_deferred and not await self._await_reopened_light_link():
            return
        loop = asyncio.get_running_loop()
        if loop.time() < self._preset_until:
            self._pending_light[slot] = write
            note_frame_skipped()
            return
        def record(delivery: Delivery) -> None:
            # Only a frame that reached the bed counts: one STOP held back must
            # not make a retry look like a repeat.
            if delivery is Delivery.SENT:
                self._light_frame_at = loop.time()
                self._light_frame_sent = True
                if slot == "state":
                    self._light_state_at = self._light_frame_at
                    self._last_light_packet = write.packet
                    if write.colour is not None:
                        self._light_rgb, self._light_level = write.colour
                # A delivered new request supersedes any older held one.
                if not held or self._pending_light.get(slot) is write:
                    self._pending_light.pop(slot, None)

        await self._wait_after_light()
        with self.sent_state(*write.updates), delivered(record):
            await self._send(write.packet)

    async def _wait_after_light(self) -> None:
        wait = self._light_frame_at + LIGHT_FRAME_GAP_S - asyncio.get_running_loop().time()
        if self._light_frame_sent and wait > 0:
            await asyncio.sleep(wait)

    async def prepare_for_movement(self) -> None:
        await self._finish_deferred_startup()
        await self._wait_after_light()

    def _watch_recall(self) -> None:
        if self._light_flush is None or self._light_flush.done():
            self._light_flush = copy_context_without_command().run(
                self._coordinator.hass.async_create_background_task,
                self._flush_light_after_preset(), "Casper Base light after a recall"
            )

    async def _flush_light_after_preset(self) -> None:
        # Keep the link up for the whole recall: an idle disconnect would drop
        # this controller, and with it the hold and any held frames.
        with self._coordinator.hold_command_connection():
            loop = asyncio.get_running_loop()
            tries = 0
            while True:
                while (wait := self._preset_until - loop.time()) > 0:
                    with contextlib.suppress(TimeoutError):
                        await asyncio.wait_for(self._hold_ended.wait(), wait)
                    tries = 0
                if not self._pending_light and not self._startup_deferred:
                    return
                if tries == LIGHT_FLUSH_TRIES:
                    self._pending_light.clear()
                    return
                tries += 1
                await self._coordinator.async_execute_controller_command(
                    self._send_pending_light, cancel_running=False, read_positions_after_operation=False
                )
                # A newer recall may hold them again, or a newer command may
                # cancel the send: keep watching until they reach the bed.

    async def _send_pending_light(self, controller: BedController) -> None:
        # Each stays held until it reaches the bed, so a cancelled send keeps it.
        if controller is not self:
            self._pending_light.clear()
            return
        if asyncio.get_running_loop().time() >= self._preset_until:
            await self._finish_deferred_startup()
        for slot, write in list(self._pending_light.items()):
            await self._send_light(write, slot=slot, held=True)

    def _start_preset_hold(self) -> None:
        self._preset_until = asyncio.get_running_loop().time() + PRESET_SETTLE_S
        self._hold_ended.clear()
        self._coordinator.cache_capability_controller()
        self._watch_recall()

    def _end_preset_hold(self) -> None:
        """A move or STOP ends the recall: held light frames may go now."""
        self._preset_until = 0.0
        self._hold_ended.set()

    async def _await_reopened_light_link(self) -> bool:
        """A sequential side keeps its one-link reservation until this light can write."""
        cancel = self._coordinator.cancel_command
        wait = self._preset_until - asyncio.get_running_loop().time()
        if wait > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(cancel.wait(), wait)
        if cancel.is_set():
            note_frame_skipped()
            return False
        await self._finish_deferred_startup()
        return True

    async def _require_light_page(self) -> bool:
        """Wait briefly for this connection's light reply, which follows the startup query."""
        if not self._has_light_page:
            raise NotImplementedError("This product has no ordinary light controls")
        if self._startup_deferred and not await self._await_reopened_light_link():
            return False
        if not self._light_page_open:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._light_page_ready.wait(), LIGHT_PAGE_WAIT_S)
        if not self._light_page_open:
            raise failed("casper_base_light_unavailable")
        return True

    async def lights_off(self) -> None:
        if not await self._require_light_page():
            return
        packet = codec.function(LIGHT_OFF, single=self._single)
        # Any frame stops a preset that is still moving, so an off that repeats
        # the last frame moments later (two routines both switching the light
        # off) is dropped rather than cancelling a bedtime recall.
        loop = asyncio.get_running_loop()
        if (
            self._last_light_packet == packet
            and loop.time() - self._light_state_at < LIGHT_REPEAT_WINDOW_S
            and "state" not in self._pending_light  # a held change still needs replacing
        ):
            return
        await self._send_light(_LightWrite(packet, (UNDER_BED_LIGHTS_ON(False),)))

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        # The colour frame also switches the light on.
        if await self._require_light_page():
            await self._send_light_colour(rgb_color)

    @property
    def supports_light_timer(self) -> bool:
        return self._light_page_open

    @property
    def light_timer_pending(self) -> bool:
        return self._has_light_page and not self._light_page_open

    @property
    def light_timer_options(self) -> list[str]:
        return list(LIGHT_TIMER_OPTIONS) if self._light_page_open else []

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in LIGHT_TIMER_OPTIONS:
            raise invalid("casper_base_light_timer")
        if not await self._require_light_page():
            return
        seconds = 0 if timer_option == LIGHT_ALWAYS_ON else int(timer_option.split()[0]) * 60
        await self._send_light_timer(seconds, timer_option)

    async def _send_light_timer(self, seconds: int, option: str | None) -> None:
        await self._send_light(_LightWrite(
            codec.light_timer(*light_duration(seconds)), (LIGHT_TIMER_OPTION(option),)
        ), slot="timer")

    @property
    def actions(self) -> dict[str, tuple[int, int | None]]:
        return {
            self.action_catalog[i][0]: (self.action_catalog[i][1], self.action_catalog[i][2])
            for group in self.product[1:6]
            for i in group
        }

    @property
    def key_names(self) -> KeyNames | None:
        # Only NEB300 has names of its own: it runs fans with the massage codes.
        return key_names(self.product[0])

    @property
    def massage_timer_actions(self) -> dict[int, str]:
        """The product's fixed-duration massage timer actions, by their minutes."""
        return {
            minutes: name
            for name in self.actions
            if (minutes := massage_timer_minutes(name)) is not None
        }

    @property
    def auto_enable_massage(self) -> bool:
        # The app always shows a product's massage timers.
        return super().auto_enable_massage or bool(self.massage_timer_actions)

    # Each timer action sets its duration, so they are one timer select.
    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.massage_timer_actions)

    @property
    def massage_timer_options(self) -> list[int]:
        return sorted(self.massage_timer_actions)

    @property
    def massage_timer_can_turn_off(self) -> bool:
        # No timer action turns the timer off.
        return False

    async def set_massage_timer(self, minutes: int) -> None:
        action = self.massage_timer_actions.get(minutes)
        if action is None:
            raise ValueError("Choose a massage timer this product offers")
        # The bed reports no timer.
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes)):
            await self.async_perform_casper_base_action(action)

    def _sides(self) -> tuple[int, ...]:
        side = self.command_side
        if side is None:
            return (0,)
        if not self.supports_single_address_pairing:
            raise ValueError("This bed has no sides. Leave out the side")
        return (0, 1) if side == "both" else (1,) if side == "right" else (0,)

    async def _send(
        self,
        packet: bytes,
        *,
        cleanup: bool = False,
        on_submit: Callable[[], None] | None = None,
    ) -> None:
        await asyncio.sleep(TICK_S)
        await self._write_gatt_with_retry(
            self.control_characteristic_uuid,
            packet,
            response=self._write_with_response,
            characteristic=self._write_char,
            cancel_event=asyncio.Event() if cleanup else None,
            expected_client=self._link_client,
            track_command_write=not cleanup,
            on_submit=on_submit,
        )

    async def _opcode(self, opcode: int, *, cleanup: bool = False) -> None:
        for side in self._sides():
            await self._send(codec.function(opcode, side, single=self._single), cleanup=cleanup)

    async def async_perform_casper_base_action(
        self, action: str, *, save: bool = False, music_page: bool = False
    ) -> None:
        item = self.actions.get(action)
        if music_page:
            item = None
            if self.product[8] and "music_available" not in self.events:
                # A reopened sequential side sends its music query only after startup.
                if self._startup_deferred and not await self._await_reopened_light_link():
                    return
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._music_page_ready.wait(), MUSIC_PAGE_WAIT_S)
            # Music page callbacks belong to its capability-gated page, not a product list.
            if self.product[8] and "music_available" in self.events and action.startswith("Music"):
                item = next(
                    ((short, long) for name, short, long in self.action_catalog if name == action),
                    None,
                )
        if item is None or (save and item[1] is None):
            raise ValueError("Action unavailable for the selected product")
        opcode = item[1] if save else item[0]
        assert opcode is not None
        if music_page:
            if action == "MusicSwitchSoundTrack":
                now = asyncio.get_running_loop().time()
                if now < self._music_debounce_until:
                    return
                self._music_debounce_until = now + SOUNDTRACK_GUARD_S
                # The page turns Bluetooth audio on before it switches the sound track.
                if not self._music_bluetooth:
                    with delivered(self._music_bluetooth_sent(True)):
                        await self._send(codec.function(MUSIC_BLUETOOTH, single=self._single))
                delay = now + SOUNDTRACK_DELAY_S - asyncio.get_running_loop().time()
                await asyncio.sleep(max(0, delay))
            elif action == "MusicBlueToothSwitch":
                # D8 flips the bed's Bluetooth audio, so it goes out only to change
                # the state the bed reports, also as the frame is submitted.
                requested = _BLUETOOTH_REQUEST.get()
                if requested is None or self._music_bluetooth is None:
                    raise invalid("casper_music_bluetooth_unknown")
                if requested == self._music_bluetooth:
                    return
                reports: int | None = None

                def submit() -> None:
                    nonlocal reports
                    if self._music_bluetooth == requested:
                        raise _Unneeded
                    reports = self._music_bluetooth_reports

                def show(delivery: Delivery) -> None:
                    # A report after submission wins.
                    if delivery is Delivery.SENT and reports == self._music_bluetooth_reports:
                        self._music_bluetooth = requested
                        self._publish()

                with contextlib.suppress(_Unneeded), delivered(show):
                    await self._send(codec.function(opcode, single=self._single), on_submit=submit)
                return
            await self._send(codec.function(opcode, single=self._single))
            return
        if self.offers_ordinary_light and action in ("BedLight", "BedLightClose", "LightBoard"):
            bed_light = action != "LightBoard"
            updates = (UNDER_BED_LIGHTS_ON(action == "BedLight"),) if bed_light else ()
            for side in self._sides():
                slot = "state" if bed_light else "board"
                if self.command_side is not None:
                    slot = f"{slot}:{side}"
                packet = codec.function(opcode, side, single=self._single)
                await self._send_light(_LightWrite(packet, updates), slot=slot)
            return
        moving = action.endswith(("Up", "Down")) and not action.startswith("Music")
        # The bed ignores a command that arrives right after a light frame (a
        # wake-up Lounge sent 0.1 s after the lights came on never moved).
        await self.prepare_for_movement()
        if moving:
            self._end_preset_hold()
        elif self.offers_ordinary_light and not save and action in PRESET_MOVES:
            with delivered(self._settle_recall):
                await self._opcode(opcode)
            return
        release = moving or action in (
            "MassageHeadInstensityStrengthen",
            "MassageFootInstensityStrengthen",
            "Fan1InstensityStrengthen",
            "Fan2InstensityStrengthen",
        )
        try:
            for _ in range(self._coordinator.motor_pulse_count if moving else 1):
                if self._coordinator.cancel_command.is_set():
                    note_frame_skipped()
                    break
                await self._opcode(opcode)
        finally:
            if release:
                await settled(self._opcode(codec.STOP, cleanup=True))

    def _settle_recall(self, delivery: Delivery) -> None:
        if delivery is not Delivery.NONE:
            self._start_preset_hold()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        names = {
            "Head": ("back", "back"),
            "Foot": ("legs", "legs"),
            "Pillow": ("head", "head"),
            "Lumber": ("lumbar", "lumbar"),
            "HeadAndFoot": ("head_feet", "head_feet"),
            "Motor3": ("motor_3", "motor_3"),
        }
        return tuple(
            MotorControlSpec(
                key,
                translation,
                partial(invoke, action=axis + "Up"),
                partial(invoke, action=axis + "Down"),
                lambda c: c.stop_all(),
                scheduler_resource="*",
            )
            for axis, (key, translation) in names.items()
            if axis + "Up" in self.actions and axis + "Down" in self.actions
        )

    @property
    def estimated_position_motor_groups(self) -> Mapping[str, tuple[str, ...]]:
        """Each axis is a directional pulse train that always ends with STOP.

        Lumbar and the third motor are separate actuators, so moving them
        leaves the other estimates intact. A model with a hardware alarm gets
        none, because the alarm recalls a preset later with no command to time.
        """
        if self.product[4] or self.product[10]:
            return {}
        groups: dict[str, tuple[str, ...]] = {
            "back": ("back",),
            "legs": ("legs",),
            "head": ("head",),
            "head_feet": ("back", "legs"),
            "lumbar": (),
            "motor_3": (),
        }
        keys = {spec.key for spec in self.motor_control_specs}
        return {key: motors for key, motors in groups.items() if key in keys}

    @property
    def estimated_movement_requires_delivery(self) -> bool:
        # A timed move can expire before its first pulse. Release uses a fresh
        # event and never counts as a movement frame.
        return self.offers_ordinary_light

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs: list[ControllerButtonSpec | None] = []
        for name, (_short, long) in self.actions.items():
            if name.endswith(("Up", "Down")) and not name.startswith("Music"):
                continue
            # The shared Flat, memory and timer controls already send these.
            if name == "MotorReset" or name in _GENERIC_MEMORY or name in self.massage_timer_actions.values():
                continue
            for save in (False, True) if long is not None else (False,):
                key = name.lower() + ("_save" if save else "")
                label = ("Save " if save else "") + action_label(name)
                specs.append(
                    catalog_button(
                        "casper_" + key,
                        label,
                        partial(invoke, action=name, save=save),
                        kind=Kind.SAVE if save else None,
                        invalidates_position=not save and name in PRESET_MOVES,
                    )
                )
        if self.product[8]:
            for name, _, _ in self.action_catalog:
                # The page's Bluetooth switch is the Bluetooth music switch.
                if name.startswith("Music") and name != "MusicBlueToothSwitch":
                    specs.append(
                        catalog_button(
                            "casper_music_page_" + name.lower(),
                            action_label(name),
                            partial(invoke, action=name, music_page=True),
                        )
                    )
        return unique_buttons(specs)

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "casper_base",
                "casper_base",
                CASPER_BASE_MODEL,
                "mdi:bed",
                attribute_keys=(
                    CASPER_BASE_EVENTS,
                    CASPER_BASE_ALARMS,
                    CASPER_BASE_ERROR,
                    CASPER_BASE_MUSIC_BLUETOOTH,
                ),
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self.product[8]:
            return ()
        return (_MUSIC_BLUETOOTH_SWITCH,)

    async def set_music_bluetooth(self, on: bool) -> None:
        """The music page's Bluetooth switch, through the page's own action."""
        token = _BLUETOOTH_REQUEST.set(on)
        try:
            await self.async_perform_casper_base_action("MusicBlueToothSwitch", music_page=True)
        finally:
            _BLUETOOTH_REQUEST.reset(token)

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        client = self.client
        if client is None:
            raise ConnectionError("Not connected")
        self._link_client = client
        if self.offers_ordinary_light and "light_available" in self.events:
            self._light_previously_confirmed = True
            del self.events["light_available"]
        self._light_page_ready.clear()
        self.events.pop("music_available", None)
        self._music_page_ready.clear()
        for service in client.services:
            match = GATT.get(service.uuid.lower())
            if match is None:
                continue
            uuid, single = match
            write = next(
                (
                    c
                    for c in service.characteristics
                    if c.uuid.lower() == uuid and "write" in c.properties
                ),
                None,
            )
            notify = next((c for c in service.characteristics if "notify" in c.properties), None)
            if write is not None:
                self._write_char, self._notify_char, self._single = write, notify, single
                self._write_with_response = "write-without-response" not in write.properties
                break
        if self._write_char is None:
            raise ValueError("No supported writable Casper Base service")
        if self._notify_char is not None:
            await client.start_notify(self._notify_char, self._build_notification_callback())
        if self._preset_until > asyncio.get_running_loop().time():
            # A sequential switch can reconnect while this receiver still
            # runs a recall. Even setup queries can interrupt it.
            self._startup_deferred = True
            if self._coordinator.last_disconnect_reason != "sequential_switch":
                self._watch_recall()
        else:
            await self._initialize()
            self._startup_deferred = False
        self._publish()

    async def _finish_deferred_startup(self) -> None:
        if self._startup_deferred:
            await self._initialize()
            self._startup_deferred = False

    async def _initialize(self) -> None:
        """Run this app's startup after subscribing to the selected service."""
        # A STOP sent while no command ran leaves the shared cancel event set;
        # it must not skip these queries, or the light and clock pages never open.
        for action, code in QUERIES:
            await self._send(codec.function(code, action=action, single=self._single), cleanup=True)
        if self.product[10]:
            await self._send(codec.calendar(dt_util.now(), build=codec.record_20_len), cleanup=True)

    def _build_notification_callback(self) -> Callable[[BleakGATTCharacteristic, bytearray], None]:
        return self._on_notification

    async def stop_notify(self) -> None:
        if self.client and self.client.is_connected and self._notify_char:
            await self.client.stop_notify(self._notify_char)
        self.on_disconnect()

    def on_disconnect(self) -> None:
        if self._light_flush is not None:
            self._light_flush.cancel()
            self._light_flush = None
        self._pending_light.clear()
        if self._snore_poll is not None:
            self._snore_poll.cancel()
            self._snore_poll = None
        self._receive = MainReceive()
        self._write_char = self._notify_char = None

    def on_connection_release(self, reason: str) -> None:
        if reason != "sequential_switch":
            self._end_preset_hold()

    def _on_notification(self, _sender: BleakGATTCharacteristic, data: bytearray, /) -> None:
        self.forward_raw_notification(
            self._notify_char.uuid if self._notify_char else "", bytes(data)
        )
        try:
            for packet in self._receive.feed(bytes(data)):
                if event := self._decode_notification(packet):
                    self._consume(event)
        except (ValueError, IndexError) as err:
            self._notification_error(str(err))
        self._publish()

    def _notification_error(self, message: str) -> None:
        self.forward_controller_state_update(CASPER_BASE_ERROR, message)

    def _decode_notification(self, packet: bytes) -> Event | None:
        return decode_main(packet)

    def _consume(self, event: Event) -> None:
        self.events[event.name] = event.values
        if event.name == "light_available":
            self._light_page_ready.set()
            self._coordinator.cache_capability_controller()
        if event.name == "music_available":
            self._music_previously_confirmed = True
            self._music_page_ready.set()
            self._coordinator.cache_capability_controller()
        if event.name == "accessories":
            self._music_bluetooth = event.values["bluetooth"] is True
            self._music_bluetooth_reports += 1
        elif event.name == "music_bluetooth":
            self._music_bluetooth = event.values["value"] is True
            self._music_bluetooth_reports += 1
        if event.name in ("clock_add_ok", "clock_cancel_ok"):
            self.events["clock_status"] = "set" if event.name == "clock_add_ok" else "cancelled"
        if event.name == "alarm_list":
            if event.values not in self.alarms:
                self.alarms.append(event.values)
        elif event.name == "alarm_update":
            for index, alarm in enumerate(self.alarms):
                if alarm["id"] == event.values["id"]:
                    self.alarms[index] = event.values
                    break
            else:
                self.alarms.append(event.values)

    def _music_bluetooth_sent(self, enabled: bool) -> Callable[[Delivery], None]:
        reports = self._music_bluetooth_reports

        def show(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and self._music_bluetooth_reports == reports:
                self._music_bluetooth = enabled
                self._publish()

        return show

    def _publish(self) -> None:
        self.forward_controller_state_updates(
            CASPER_BASE_MODEL(self.product[0]),
            CASPER_BASE_EVENTS(dict(self.events)),
            CASPER_BASE_ALARMS(list(self.alarms)),
            CASPER_BASE_MUSIC_BLUETOOTH(self._music_bluetooth),
        )

    def validate_casper_base_request(self, request: Request) -> None:
        op = request.operation
        light_page = self.product[6] and "light_available" in self.events
        if op in ("light_rgb", "light_seconds", "light_off"):
            if self.product[7] or not (
                light_page or self._has_light_page and self._light_previously_confirmed
            ):
                raise ValueError("This light operation is not available on this bed. Use the color light operations if it has a color light")
        elif op.startswith("rgb_"):
            if not light_page or not self.product[7]:
                raise ValueError("This bed has no color light")
            if op == "rgb_timer" and request.value not in RGB_TIMERS:
                raise ValueError("Choose a light timer this bed offers")
            if op == "rgb_mode" and request.value not in (2, 3, 5):
                raise ValueError("Choose a color mode this bed offers")
            if op == "rgb_groove" and request.value not in (1, 2, 3, 4):
                raise ValueError("Choose a light effect this bed offers")
        elif op in ("alarm", "alarm_cancel"):
            if not self.product[4] or "clock_available" not in self.events:
                raise ValueError("This bed has no alarm")
        elif op in ("repeat_alarm", "repeat_delete", "repeat_query", "time_sync"):
            if not self.product[10] or "clock_available" not in self.events:
                raise ValueError("This bed has no repeating alarm")
        elif op == "sleep_name":
            if not self.product[9]:
                raise ValueError("This bed has no sleep sensor settings")
        elif op == "snore_detector":
            if request.enabled and not request.source:
                raise ValueError("Choose an external detector status entity")
        else:
            raise ValueError("Unknown Casper Base operation")
        if op in ("alarm", "repeat_alarm"):
            if not any(self.action_catalog[i][0] == request.mode for i in self.product[4]):
                raise ValueError("Choose an alarm position this bed offers")

    def alarm_opcode(self, mode: str) -> int:
        return self.actions[mode][0]

    async def async_execute_casper_base_request(self, request: Request) -> None:
        r = request
        self.validate_casper_base_request(r)
        op = r.operation
        if op == "snore_detector":
            if self._snore_poll is not None:
                self._snore_poll.cancel()
                self._snore_poll = None
            self._snore_count = 0
            if r.enabled:
                self._snore_poll = copy_context_without_command().run(
                    self._coordinator.hass.async_create_background_task,
                    self._poll_snore(r.source), "Casper Base external snore detector"
                )
            return
        if self._has_light_page and op in ("light_rgb", "light_seconds", "light_off"):
            if not await self._require_light_page():
                return
            if op == "light_rgb":
                await self._send_light_colour(r.rgb, 100)
                return
            if op == "light_seconds":
                minutes, rest = divmod(r.value, 60)
                option = LIGHT_ALWAYS_ON if r.value == 0 else f"{minutes} min"
                await self._send_light_timer(
                    r.value, option if not rest and option in LIGHT_TIMER_OPTIONS else None
                )
                return
            if op == "light_off":
                await self.lights_off()
                return
        packets: tuple[bytes, ...]
        record = codec.record_20_len
        if op == "sleep_name":
            packets = (record(6, 3, 0, (0,)),)
        elif op == "light_rgb":
            packets = (codec.rgb(*r.rgb),)
        elif op == "light_seconds":
            packets = (codec.light_timer(*light_duration(r.value)),)
        elif op == "light_off":
            packets = (codec.function(LIGHT_OFF, single=self._single),)
        elif op == "rgb_power":
            packets = (record(4, 4, 1, (0, int(r.enabled))),)
        elif op == "rgb_color":
            packets = (record(4, 1, 1, (0, *r.rgb)),)
        elif op == "rgb_timer":
            packets = (record(4, 2, 1, (0, r.value // 256, r.value & 255)),)
        elif op in ("rgb_mode", "rgb_groove"):
            packets = (record(4, 5, 1, (0, 2 if op == "rgb_groove" else 1, r.value)),)
        elif op == "rgb_breathe":
            packets = (record(4, 6, 1, (0,)),)
        elif op == "alarm_cancel":
            # The high and mode frame goes first.
            packets = codec.countdown(0, 0)[::-1]
        elif op == "alarm":
            now = dt_util.now()
            minutes = alarm_countdown(r.hour, r.minute, now)
            packets = codec.countdown(minutes, self.alarm_opcode(r.mode))[::-1]
        elif op == "repeat_alarm":
            mask = sum(1 << (7 - day) for day in set(r.days)) | int(r.enabled)
            existing = next((alarm for alarm in self.alarms if alarm["id"] == r.slot), {})
            reserved = existing.get("reserved", 0)
            if type(reserved) is not int:
                raise ValueError("Invalid stored alarm byte")
            fields = (r.slot, reserved, r.hour, r.minute, self.alarm_opcode(r.mode), mask)
            packets = (record(5, 1, 1, fields),)
        elif op == "repeat_delete":
            packets = (record(5, 2, 1, (r.slot,)),)
        elif op == "repeat_query":
            self.alarms.clear()
            self._publish()
            packets = (record(5, 1, 0, (0,)),)
        elif op == "time_sync":
            packets = (codec.calendar(dt_util.now(), build=record),)
        else:
            raise ValueError("Unknown Casper Base operation")
        await self.prepare_for_movement()
        for packet in packets:
            await self._send(packet)

    async def _poll_snore(self, source: str) -> None:
        try:
            while True:
                await asyncio.sleep(SNORE_POLL_S)
                state = self._coordinator.hass.states.get(source)
                try:
                    result = int(state.state) if state is not None else None
                except ValueError:
                    result = None
                await self._coordinator.async_execute_controller_command(
                    lambda _, value=result: self._snore_result(value),
                    cancel_running=False,
                    resource="configuration",
                )
        except asyncio.CancelledError:
            raise
        except ConnectionError, ValueError:
            _LOGGER.debug("External snore detector session stopped", exc_info=True)
        finally:
            if self._snore_poll is asyncio.current_task():
                self._snore_poll = None
                self._coordinator.resume_disconnect_timer()

    async def _snore_result(self, result: int | None) -> None:
        if result is None or result == 0:
            self._snore_count = 0
        elif result == 1:
            self._snore_count += 1
        if self._snore_count >= 5:
            # Automatic path always uses default left, independent of manual side.
            self._snore_count = 0
            await self.prepare_for_movement()
            with delivered(self._settle_snore):
                await self._send(codec.function(ANTI_SNORE, single=self._single))

    def _settle_snore(self, delivery: Delivery) -> None:
        if delivery is not Delivery.NONE:
            notify_untracked_preset(self._coordinator)
            if self.offers_ordinary_light:
                self._start_preset_hold()

    async def _axis(self, name: str, direction: str) -> None:
        await self.async_perform_casper_base_action(name + direction)

    async def move_head_up(self) -> None:
        await self._axis("Pillow", "Up")

    async def move_head_down(self) -> None:
        await self._axis("Pillow", "Down")

    async def move_back_up(self) -> None:
        await self._axis("Head", "Up")

    async def move_back_down(self) -> None:
        await self._axis("Head", "Down")

    async def move_legs_up(self) -> None:
        await self._axis("Foot", "Up")

    async def move_legs_down(self) -> None:
        await self._axis("Foot", "Down")

    move_feet_up = move_legs_up
    move_feet_down = move_legs_down

    @property
    def stop_keys(self) -> StopKeys | None:
        return stop_keys((short for short, _long in self.actions.values()), sends_all_off=False)

    async def _write_stop_key(self, code: int) -> None:
        await self._opcode(code, cleanup=True)

    @ends_position
    async def stop_all(self) -> None:
        # Let STOP through immediately, then let the watcher settle held lights
        # in its own command once the coordinator has released STOP's reservation.
        await self._opcode(codec.STOP, cleanup=True)
        self._end_preset_hold()

    move_head_stop = stop_all
    move_back_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all

    async def preset_flat(self) -> None:
        await self.async_perform_casper_base_action("MotorReset")

    async def preset_memory(self, memory_num: int) -> None:
        await self.async_perform_casper_base_action(f"MemoryPosition{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        await self.async_perform_casper_base_action(f"MemoryPosition{memory_num}", save=True)


async def build_controller(ctx: BuildContext) -> CasperBaseController:
    """Build the controller for the selected Casper base product."""
    return CasperBaseController(ctx.coordinator, product=ctx.variant or "")
