"""Smart Base app panels over the shared Richmat motion/session runtime."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Final

from bleak.exc import BleakError
from homeassistant.components import bluetooth
from homeassistant.util import dt as dt_util

from ...alarm import AlarmCapability, AlarmRequest
from ...bluetooth_freshness import (
    MAX_ADVERTISEMENT_AGE_SECONDS,
    RSSI_INVALIDATED,
    advertisement_time_marker,
    has_fresh_complete_local_name_matching,
)
from ...card import CARD_CLIMATE, CARD_LIGHT_TOGGLE, CARD_LIGHTING, CARD_PRESET_SAVE
from ...codec import richmat as codec
from ...codec.smart_base_reports import ReportBuffer
from ...command_scheduler import Delivery, current_command_context, delivered, note_frame_skipped
from ...const import CONF_PRODUCT_TYPE
from ...controller_state import StateKey
from ...errors import BedNotConnectedError, failed, invalid
from ...import_executor import async_import_modules
from ...profiles import smart_base as p
from ...profiles.richmat_stop import StopKeys, stop_keys
from ...state_keys import (
    MASSAGE_TIMER_MINUTES,
    SYNCHRO_MODE,
    UNDER_BED_LIGHTS_ON,
    UNDER_BED_LIGHTS_RGB,
)
from ..base import LIGHT_REPORT_WAIT_SECONDS, BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import MUSIC_KEYS, catalog_button, child_lock_button, unique_buttons
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerHoldSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    MotorControlSpec,
)
from ..richmat_classic.protocol import aroma as aroma_frame
from .atlas_lift import AtlasLiftController
from .fixed import _Link
from .key_names import KeyNames, key_names

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from homeassistant.core import HomeAssistant

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

LAMP_SECONDS: Final = StateKey[int | None]("smart_base_lamp_seconds")
REMOTE_MODE: Final = StateKey[str | None]("smart_base_remote_mode")
PRESS_STYLE: Final = StateKey[str | None]("smart_base_press_style")
HEAD_OR_FOOT: Final = StateKey[str | None]("smart_base_head_or_foot")
FAN_TIMER: Final = StateKey[int | None]("smart_base_fan_timer")
EASY_REST_TIMER: Final = StateKey[str | None]("richmat_easy_rest_timer")

_PRESETS: Final = ("flat", "zero_g", "anti_snore", "tv", "lounge")
# The shared buttons that send these actions.
_SHARED_KEYS: Final = {
    **{action: f"preset_{action}" for action in _PRESETS},
    **{f"memory_{slot}": f"preset_memory_{slot}" for slot in range(1, 6)},
    **{f"save_memory_{slot}": f"program_memory_{slot}" for slot in range(1, 6)},
}
_BUTTON_LABELS: Final = {
    "flat_2": "Second flat position",
    "zero_g_2": "Second zero gravity position",
    "save_zero_g_2": "Save second zero gravity position",
    "reset": "Reset bed settings",
    "child_lock": "Toggle child lock",
    "sync_on": "Enable bed synchronization",
    "sync_off": "Disable bed synchronization",
    "save_zero_g": "Save zero gravity",
    "save_anti_snore": "Save anti-snore",
    "save_tv": "Save TV",
    "save_lounge": "Save lounge",
    "light_off": "Turn off bed light",
    "head_up_foot_down": "Head up and foot down",
    "foot_up_head_down": "Foot up and head down",
    "massage_on": "Turn on massage",
    "massage_mode": "Cycle massage mode",
    "massage_head_off": "Turn off head massage",
    "movement_timer_15": "Set motor timer to 15 minutes",
    "movement_timer_30": "Set motor timer to 30 minutes",
    "aroma_mode": "Change aroma mode",
    # The bed speaker's keys. The music lock key (D9) is not exposed.
    "audio_volume_cycle": MUSIC_KEYS[0xB7],
    "audio_track_cycle": MUSIC_KEYS[0xB8],
    "audio_off": MUSIC_KEYS[0xB9],
    "audio_previous_track": MUSIC_KEYS[0xD2],
    "audio_next_track": MUSIC_KEYS[0xD3],
    "audio_toggle": MUSIC_KEYS[0xD8],
    "audio_play_pause": MUSIC_KEYS[0xD7],
    "audio_volume_down": MUSIC_KEYS[0xD5],
    "audio_volume_up": MUSIC_KEYS[0xD4],
    "audio_vibration": MUSIC_KEYS[0xD6],
    **{
        f"motor_{axes}_{direction}": f"{label} {direction}"
        for axes, label in {"1_2": "Motor 1+2", "2_3": "Motor 2+3", "3_4": "Motor 3+4", "3_4_tilt": "Tilt"}.items()
        for direction in ("up", "down")
    },
}

_EASY_REST_ALARM_MAX_MINUTES: Final = 24 * 60
_ALARM_ACTIONS: Final = {
    "tv": (0x58, 0x77, 0x7A, 0x7D),
    "anti_snore": (0x46, 0x78, 0x7B, 0x7E),
    "zero_g": (0x45, 0x79, 0x7C, 0x7F),
    "lounge": (0x59, 0xAC, 0xAD, 0xAE),
    "memory_1": (0x2E, 0x81, 0x82, 0x83),
    "memory_2": (0x2F, 0xA6, 0xA7, 0xA8),
    "memory_3": (0x30, 0xA9, 0xAA, 0xAB),
    "none": (0x00, 0x5D, 0x4C, 0x4E),
}
_ALARM_ZONES: Final = {"both": 1, "head": 2, "feet": 3}
_ALARM_STANDALONE: Final = {"zero_g_2": 0x6B, "flat_sleep": 0xF6, "wake_mode_1": 0xB0, "wake_mode_2": 0xB1}
_ALARM_ALIASES: Final = {"alarm_mode1": "wake_mode_1", "alarm_mode2": "wake_mode_2"}
_ALARM_ACKS: Final = {bytes.fromhex("6e07010177"): "set", bytes.fromhex("6e07010278"): "cancelled"}
# GVRM's actions carry the names of an earlier remote's keys: see ``REUSED_CODES``.
_GVRM_LABELS: Final = {
    "motor_2_up": "Massage head up",
    "motor_1_2_up": "Massage head down",
    "massage_head_off": "Toggle head massage",
    "massage_pulse": "Toggle bed light",
}
_GVRM_ZONED: Final = frozenset(
    {"motor_1_up", "motor_1_down", "motor_2_up", "massage_head_off", "motor_1_2_up"}
)
_TRANSPORT_PRIORITY: Final[tuple[codec.TransportKey, ...]] = ("w1", "w2", "n1", "w4")
_WRITE_ROLES: Final = frozenset({"write", "write-without-response"})
_NOTIFY_ROLES: Final = frozenset({"notify", "indicate"})


def require_receiver(
    hass: HomeAssistant, address: str, app: p.A8rmApp, product: object = None,
) -> str:
    """Require a packet-local name that admits the selected layout on this address."""
    address = address.upper()
    now = advertisement_time_marker()
    sightings = [
        info
        for connectable in (True, False)
        if (info := bluetooth.async_last_service_info(hass, address, connectable=connectable)) is not None
        and info.address.upper() == address
        and 0 <= now - info.time <= MAX_ADVERTISEMENT_AGE_SECONDS
        and info.rssi > RSSI_INVALIDATED
    ]
    name: bytes | None = None

    def matches(candidate: bytes) -> bool:
        nonlocal name
        name = candidate
        return p.receiver_matches(candidate, app, product)

    if not sightings or not has_fresh_complete_local_name_matching(max(sightings, key=lambda info: info.time), matches):
        raise BedNotConnectedError(app.receiver_error)
    assert name is not None
    return name.decode(errors="replace")


def select_link(client: BleakClient, app: p.A8rmApp, *, address: str = "") -> _Link:
    """Use the app's service priority on the current link."""
    if app.requires_verified_receiver and (
        not client.is_connected or client.address.upper() != address.upper()
    ):
        raise BedNotConnectedError(app.receiver_error)
    services = list(client.services)
    for key in _TRANSPORT_PRIORITY:
        route = codec.TRANSPORTS[key]
        matches = [service for service in services if service.uuid.lower() == route.service_uuid]
        if not matches:
            continue
        if len(matches) != 1:
            raise failed(app.gatt_error)
        chars = matches[0].characteristics
        tx = [char for char in chars if char.uuid.lower() == route.write_uuid]
        rx = [char for char in chars if char.uuid.lower() == route.notify_uuid]
        if len(tx) != 1 or len(rx) != 1:
            raise failed(app.gatt_error)
        write_roles = {"write"} if key == "w1" and app is not p.SMART_BASE else _WRITE_ROLES
        notify_roles = {"notify"} if key == "w1" and app is not p.SMART_BASE else _NOTIFY_ROLES
        if app is p.SMART_BASE and write_roles.intersection(tx[0].properties):
            return _Link(client, tx[0], rx[0] if notify_roles.intersection(rx[0].properties) else None, route.single)
        if not write_roles.intersection(tx[0].properties) or not notify_roles.intersection(rx[0].properties):
            raise failed(app.gatt_error)
        return _Link(client, tx[0], rx[0], route.single)
    # All three apps end their service chain on the third service's property roles.
    if len(services) >= 3:
        chars = services[2].characteristics
        tx = next((char for char in reversed(chars) if _WRITE_ROLES.intersection(char.properties)), None)
        rx = next((char for char in reversed(chars) if (_NOTIFY_ROLES | {"read"}).intersection(char.properties)), None)
        if tx is not None and rx is not None:
            return _Link(client, tx, rx if _NOTIFY_ROLES.intersection(rx.properties) else None, True)
    raise failed(app.gatt_error)


class SmartBaseController(AtlasLiftController):
    """One selected product, with optional settings admitted by this connection."""

    tap_repeat_s = 0.15

    def __init__(
        self, coordinator: AdjustableBedCoordinator, *, app: p.A8rmApp = p.SMART_BASE,
        device_name: str | None = None,
    ) -> None:
        product = coordinator.entry.data.get(CONF_PRODUCT_TYPE)
        layout = p.app_layout(app, product)
        if not isinstance(product, str) or (product != app.product and layout is None):
            raise invalid(app.product_error)
        super().__init__(coordinator, profile=replace(p.PROFILE, codes={}) if layout else p.PROFILE)
        self._app = app
        self.product = product
        self._layout = layout
        self._device_name = device_name
        self._mode = 0
        self._press_style = "release"
        self._head_or_foot = "head"
        self._worker_ms = p.TICK_MS
        self._is_current: Callable[[], bool] = lambda: False
        self._flags: set[str] = set()
        self._reports = ReportBuffer()
        self._alarm_ack: str | None = None
        self._seconds: int | None = None
        self._fan_hours: int | None = None
        self._led_revision = 0

    @property
    def key_names(self) -> KeyNames | None:
        bindings = self._layout.bindings if self._layout else {}
        return key_names(self.product, drawn=True, presets=tuple(
            (key, binding.framed)
            for action, binding in bindings.items()
            if (key := _SHARED_KEYS.get(action)) is not None
        ))

    @property
    def persisted_app_state_key(self) -> str:
        return f"{self._app.key}:{self.product}"

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        state = {"lamp_seconds": self._seconds}
        if self._has_fan_timer or self._has_easy_rest_timer:
            state["fan_hours"] = self._fan_hours
        return state

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        value = state.get("lamp_seconds")
        if type(value) is int and 0 <= value <= 300:
            self._seconds = value
        value = state.get("fan_hours")
        if type(value) is int and (
            self._has_fan_timer and value in range(6)
            or self._has_easy_rest_timer and str(value) in p.EASY_REST_TIMER_OPTIONS
        ):
            self._fan_hours = value
        # Restoring a local preference neither writes nor admits capabilities.

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "product": self.product,
            "settings_flags": sorted(self._flags),
            **({"alarm_acknowledgement": self._alarm_ack} if self._alarm_ack else {}),
            "hardware": "UNVERIFIED",
        }

    def _current_link(self, expected: _Link | None = None) -> _Link:
        link = super()._current_link(expected)
        if not self._is_current():
            raise BedNotConnectedError
        return link

    async def async_on_connect(self, session: ControllerSession) -> None:
        self.on_disconnect()
        client = session.client
        if client is None or not session.is_current():
            raise BedNotConnectedError
        if self._app.requires_verified_receiver:
            name = require_receiver(session.hass, session.address, self._app, self.product)
            link = select_link(client, self._app, address=session.address)
        else:
            link = select_link(client, self._app)
            name = (self._device_name or "").strip().upper()
        if name.startswith(("TWRM", "MLRM")):
            self._worker_ms = 110
        elif name.startswith("6BRM") and link.single:
            self._worker_ms = 170
        else:
            self._worker_ms = p.TICK_MS
        self._is_current = session.is_current
        self._link = link
        try:
            if link.notify is not None:
                try:
                    await session.async_start_notify()
                except BleakError:
                    if self._app is not p.SMART_BASE:
                        raise
                    self._current_link(link)
            if not link.single and self._notifying:
                await asyncio.sleep(p.STARTUP_MS / 1000)
                await self._write_on(link, p.INITIALIZE, asyncio.Event(), track_command_write=False)
            if self._layout and self._layout.highest_mode:
                mode = ("left", "right")[self._mode] if self._labelled_sides else str(self._mode)
                self.forward_controller_state_update(REMOTE_MODE, mode)
            if self._press_styles:
                self.forward_controller_state_update(PRESS_STYLE, self._press_style)
            if self.product == "GVRM":
                self.forward_controller_state_update(HEAD_OR_FOOT, self._head_or_foot)
            if self._has_fan_timer:
                self.forward_controller_state_update(FAN_TIMER, self._fan_hours)
            if self._has_easy_rest_timer and self._fan_hours is not None:
                self.forward_controller_state_update(EASY_REST_TIMER, str(self._fan_hours))
        except BaseException:
            if self._link is link:
                self.on_disconnect()
            raise

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        link = self._current_link()
        if link.notify is None:
            return

        def receive(sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if (
                self._link is not link
                or not self._notifying
                or not self._is_current()
                or self.client is not link.client
                or not link.client.is_connected
            ):
                return
            value = bytes(data)
            self.forward_raw_notification(sender.uuid, value)
            if self._app is p.SMART_BASE or self._app is p.EASY_REST and self._offers_alarm:
                parsed = self._reports.feed(value)
                if parsed is None:
                    return
                value = parsed
                if (ack := _ALARM_ACKS.get(value)) and self._offers_alarm:
                    self._alarm_ack = ack
            if (flag := p.FLAGS.get(value)) and (flag != "alarm" or self._offers_alarm):
                self._flags.add(flag)
                if flag.startswith("led_"):
                    self._led_revision += 1
                    self.forward_controller_state_updates(
                        UNDER_BED_LIGHTS_ON(flag == "led_on"), LAMP_SECONDS(self._seconds)
                    )
                self.forward_controller_state_update(LAMP_SECONDS, self._seconds)

        async with self.ble_lock:
            if self._notifying:
                return
            self._notifying = True
            try:
                await link.client.start_notify(link.notify, receive)
                self._current_link(link)
            except BaseException:
                self._notifying = False
                raise

    async def stop_notify(self) -> None:
        try:
            await super().stop_notify()
        finally:
            self.on_disconnect()

    def on_disconnect(self) -> None:
        super().on_disconnect()
        self._is_current = lambda: False
        self._flags.clear()
        self._reports = ReportBuffer()
        self._alarm_ack = None
        self.forward_controller_state_updates(
            UNDER_BED_LIGHTS_ON(None), UNDER_BED_LIGHTS_RGB(None), LAMP_SECONDS(None),
            MASSAGE_TIMER_MINUTES(None), REMOTE_MODE(None), SYNCHRO_MODE(None),
            PRESS_STYLE(None), HEAD_OR_FOOT(None), FAN_TIMER(None), EASY_REST_TIMER(None),
        )

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return self._layout is not None and self._layout.massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        if self._layout is not None:
            return tuple(
                MotorControlSpec(
                    f"motor_{index}", f"motor_{index}",
                    partial(self._layout_button, action=f"motor_{index}_up"),
                    partial(self._layout_button, action=f"motor_{index}_down"),
                    lambda c: c.stop_all(), stop_scope="side",
                    key_codes=(
                        self._layout.bindings[f"motor_{index}_up"].framed,
                        self._layout.bindings[f"motor_{index}_down"].framed,
                    ),
                )
                for index in self._layout.motors
            )
        return tuple(
            MotorControlSpec(
                f"motor_{index}",
                f"motor_{index}",
                partial(self._motor, code=up),
                partial(self._motor, code=down),
                lambda c: c.stop_all(),
                stop_scope="side",
            )
            for index, (up, down) in enumerate(p.MOTORS, 1)
        )

    @staticmethod
    async def _motor(controller: BedController, *, code: int) -> None:
        await require_controller(controller, SmartBaseController)._move_with_stop(code)

    async def _release_on(self, link: _Link) -> None:
        await asyncio.sleep(p.HELD_RELEASE_MS / 1000)
        await super()._release_on(link)

    def _encode(self, link: _Link, command_byte: int) -> bytes:
        return codec.encode("nordic", command_byte) if link.single else codec.command(command_byte, self._mode)

    @property
    def stop_keys(self) -> StopKeys | None:
        single = self._link is not None and self._link.single
        if self._layout is None:
            codes = (*(self.profile.codes or {}).values(), *(code for pair in p.MOTORS for code in pair))
            return stop_keys(codes, sends_all_off=True, remote=self.product, one_byte=single)
        bindings = self._layout.bindings.values()
        return stop_keys(
            {
                binding.framed: binding.raw if single else binding.framed
                for binding in bindings
                if binding.framed is not None and (not single or binding.raw is not None)
            },
            sends_all_off=True, remote=self.product, one_byte=single,
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, self._worker_ms

    async def _tap(
        self, code: int, *, expected_link: _Link | None = None, release_ms: int | None = p.TAP_RELEASE_MS,
    ) -> None:
        link = self._current_link(expected_link)
        attempted = not self._app.requires_verified_receiver
        context = current_command_context()

        def mark_attempt() -> None:
            nonlocal attempted
            attempted = True

        async def release() -> None:
            if attempted and release_ms is not None:
                await asyncio.sleep(release_ms / 1000)
                await AtlasLiftController._release_on(self, link)
                if self._app.requires_verified_receiver and context is not None:
                    context.cleanup_stop_sent = True
                    self._cleanup_context = context

        async with self.releasing(release):
            await self._write_on(
                link, self._encode(link, code), self._coordinator.cancel_command, before_write=mark_attempt,
            )

    async def _recall(self, code: int) -> None:
        await self._tap(code)

    def _has(self, action: str) -> bool:
        binding = self._layout.bindings.get(action) if self._layout else None
        if binding is None:
            return False
        if self._link is not None:
            return (binding.raw if self._link.single else binding.framed) is not None
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return self._layout is None or self._has("flat")

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._layout is None or self._has("zero_g")

    @property
    def supports_preset_tv(self) -> bool:
        return self._has("tv")

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._has("anti_snore")

    @property
    def supports_preset_lounge(self) -> bool:
        return self._has("lounge")

    async def preset_flat(self) -> None:
        if self._layout is None:
            await super().preset_flat()
        else:
            await self._layout_action("flat")

    async def preset_zero_g(self) -> None:
        if self._layout is None:
            await super().preset_zero_g()
        else:
            await self._layout_action("zero_g")

    async def preset_tv(self) -> None:
        if self._layout is None:
            await super().preset_tv()
        else:
            await self._layout_action("tv")

    async def preset_anti_snore(self) -> None:
        if self._layout is None:
            await super().preset_anti_snore()
        else:
            await self._layout_action("anti_snore")

    async def preset_lounge(self) -> None:
        if self._layout is None:
            await super().preset_lounge()
        else:
            await self._layout_action("lounge")

    @property
    def memory_slot_count(self) -> int:
        return max((n for n in range(1, 6) if self._has(f"memory_{n}") or self._has(f"save_memory_{n}")), default=0)

    @property
    def supports_memory_presets(self) -> bool:
        return any(self.is_memory_slot_recallable(n) for n in range(1, 6))

    def is_memory_slot_recallable(self, memory_num: int) -> bool:
        return self._has(f"memory_{memory_num}")

    @property
    def supports_memory_programming(self) -> bool:
        return any(self.is_memory_slot_programmable(n) for n in range(1, 6))

    def is_memory_slot_programmable(self, memory_num: int) -> bool:
        return self._has(f"save_memory_{memory_num}")

    async def preset_memory(self, memory_num: int) -> None:
        if self._layout is None:
            await super().preset_memory(memory_num)
        else:
            await self._layout_action(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        if self._layout is None:
            await super().program_memory(memory_num)
        else:
            await self._layout_action(f"save_memory_{memory_num}")

    @property
    def supports_lights(self) -> bool:
        return self.supports_light_toggle_control or self.supports_light_color_control

    @property
    def supports_synchro(self) -> bool:
        return self._has("sync_on") and self._has("sync_off")

    async def set_synchro(self, enabled: bool) -> None:
        if not self.supports_synchro:
            raise NotImplementedError("Synchronization is unavailable on this panel")
        link = self._current_link()
        with self.sent_state(SYNCHRO_MODE(enabled), is_current=lambda: self._link is link):
            await self._layout_action("sync_on" if enabled else "sync_off")

    @property
    def supports_child_lock(self) -> bool:
        return self._has("child_lock")

    @property
    def replaced_standard_button_keys(self) -> frozenset[str]:
        return super().replaced_standard_button_keys | {"child_lock_toggle"}

    async def child_lock_toggle(self) -> None:
        if not self.supports_child_lock:
            raise NotImplementedError("Child lock is unavailable on this panel")
        await self._layout_action("child_lock")

    async def lights_toggle(self) -> None:
        if self._layout is None:
            await self._tap(self._code("light_toggle"))
        else:
            await self._layout_action("light_toggle")

    @staticmethod
    async def _layout_button(controller: BedController, *, action: str) -> None:
        await require_controller(controller, SmartBaseController)._layout_action(action)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return tuple(spec.key for spec in self.controller_button_specs if spec.hold is not None)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise invalid("option_unavailable")
        await self._layout_action(control.removeprefix("smart_base_"), hold_ms=duration_ms)

    async def _layout_action(self, action: str, *, hold_ms: int | None = None) -> None:
        bindings = self._layout.bindings if self._layout else {}
        binding = bindings.get(action)
        if self._press_style == "hold":
            binding = bindings.get(f"hold:{action}", binding)
        if binding is None:
            raise invalid("option_unavailable")
        if self.product == "GVRM" and self._head_or_foot == "foot" and action in _GVRM_ZONED:
            note_frame_skipped()  # This branch reads the unpopulated long-old operand.
            return
        link = self._current_link()
        code = binding.raw if link.single else binding.framed
        if code is None:
            raise invalid("option_unavailable")
        if binding.held:
            await self._move_with_stop(code, duration_ms=hold_ms)
            return
        if binding.delay_ms:
            _, tick = self.motor_pulse_settings()
            wait = (binding.delay_ms // tick + 1) * tick
            await cancellable(asyncio.sleep(wait / 1000), self._coordinator.cancel_command)
        release = p.TAP_RELEASE_MS
        if self.product == "E3RM" and action.startswith("save_memory_"):
            release = p.HELD_RELEASE_MS
        if not binding.raw_release:
            release = None if link.single else p.HELD_RELEASE_MS
        await self._tap(code, expected_link=link, release_ms=release)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if self._has_easy_rest_timer:
            return (ControllerSelectSpec(
                "richmat_easy_rest_timer", "richmat_easy_rest_timer", EASY_REST_TIMER,
                p.EASY_REST_TIMER_OPTIONS, self._set_easy_rest_timer, card=CARD_CLIMATE,
            ),)
        if styles := self._press_styles:
            return (ControllerSelectSpec(
                "smart_base_press_style", "richmat_classic_hold", PRESS_STYLE,
                styles, self._set_press_style,
            ),)
        if self.product == "GVRM":
            return (ControllerSelectSpec(
                "smart_base_head_foot", "dreamlab_head_foot", HEAD_OR_FOOT,
                ("head", "foot"), self._select_head_foot,
            ),)
        if self._layout is None or not self._layout.highest_mode:
            return ()
        return (ControllerSelectSpec(
            "smart_base_remote_mode", "dreamlab_mode" if self._labelled_sides else "richmat_classic_mode",
            REMOTE_MODE,
            ("left", "right") if self._labelled_sides else
            tuple(str(mode) for mode in range(self._layout.highest_mode + 1)),
            self._set_mode,
            available_fn=lambda c: require_controller(c, SmartBaseController)._framed_mode_available,
        ),)

    @property
    def _press_styles(self) -> tuple[str, ...]:
        return tuple(style for style in ("release", "hold") if self._has(f"style_{style}"))

    @property
    def _labelled_sides(self) -> bool:
        return self._app is not p.BEDTECH and self._layout is not None and self._layout.highest_mode == 1

    @property
    def _framed_mode_available(self) -> bool:
        return self._link is not None and self._link.client.is_connected and not self._link.single

    @staticmethod
    async def _set_mode(controller: BedController, option: str) -> None:
        target = require_controller(controller, SmartBaseController)
        target._mode = ("left", "right").index(option) if target._labelled_sides else int(option)
        target.forward_controller_state_update(REMOTE_MODE, option)

    @staticmethod
    async def _set_press_style(controller: BedController, option: str) -> None:
        target = require_controller(controller, SmartBaseController)
        # The selector's own touch sends its operand before the app switches the style.
        link = target._current_link()

        def selected(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and target._link is link:
                target._press_style = option

        with target.sent_state(PRESS_STYLE(option), is_current=lambda: target._link is link), delivered(selected):
            await target._layout_action(f"style_{option}")

    @staticmethod
    async def _select_head_foot(controller: BedController, option: str) -> None:
        target = require_controller(controller, SmartBaseController)
        target._head_or_foot = option
        target.forward_controller_state_update(HEAD_OR_FOOT, option)

    async def _save_zero_g(self) -> None:
        # Cancel before the proven threshold must never program the preset.
        link = self._current_link()
        await cancellable(asyncio.sleep(p.SAVE_MS / 1000), self._coordinator.cancel_command)
        await self._tap(self._code("save_zero_g"), expected_link=link)

    @property
    def has_dynamic_controller_entities(self) -> bool:
        return True

    @property
    def has_dynamic_buttons(self) -> bool:
        return True

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = [
            ControllerButtonSpec(
                "smart_base_save_zero_g",
                "Save zero gravity",
                lambda c: require_controller(c, SmartBaseController)._save_zero_g(),
                translation_key="catalog_save",
                translation_placeholders={"preset": "Zero gravity"},
                requires_confirmation=True,
                card=CARD_PRESET_SAVE,
            ),
            ControllerButtonSpec(
                "smart_base_light_toggle",
                "Toggle bed light",
                lambda c: c.lights_toggle(),
                translation_key="lights_toggle",
                card=CARD_LIGHT_TOGGLE,
            ),
            ControllerButtonSpec(
                "smart_base_query",
                "Refresh bed settings",
                lambda c: require_controller(c, SmartBaseController)._query(),
                translation_key="smart_base_query",
                diagnostic=True,
            ),
        ]
        if self._layout is not None:
            specs = [spec for spec in specs if spec.key == "smart_base_query"]
            if self.supports_light_toggle_control:
                specs.append(ControllerButtonSpec(
                    "smart_base_light_toggle", "Toggle bed light", lambda c: c.lights_toggle(),
                    translation_key="lights_toggle", card=CARD_LIGHT_TOGGLE,
                ))
            motor_directions = {
                f"motor_{index}_{direction}"
                for index in self._layout.motors
                for direction in ("up", "down")
            }
            for action, binding in self._layout.bindings.items():
                if (
                    action in (*_PRESETS, "light_toggle", "child_lock", "sync_on", "sync_off", "audio_lock")
                    or action.startswith(("memory_", "save_memory_", "massage_timer_", "style_", "hold:"))
                    or action in motor_directions
                ):
                    continue
                label = _BUTTON_LABELS.get(action, action.replace("_", " ").capitalize())
                if self.product == "GVRM":
                    label = _GVRM_LABELS.get(action, label)
                key = f"smart_base_{action}"
                # The light-off key also updates a reported light's state.
                press = (lambda c: c.lights_off()) if action == "light_off" else partial(
                    self._layout_button, action=action,
                )
                if spec := catalog_button(
                    key, label, press,
                    requires_confirmation=action == "reset",
                    enforce_confirmation=action == "reset",
                    hold=ControllerHoldSpec(key) if binding.held else None,
                    invalidates_position=binding.held,
                    key_code=binding.framed,
                ):
                    specs.append(spec)
        if self.supports_child_lock:
            specs.append(child_lock_button())
        if self._alarm_admitted:
            specs.append(
                ControllerButtonSpec(
                    "smart_base_cancel_alarm",
                    "Cancel alarm",
                    lambda c: require_controller(c, SmartBaseController)._cancel_alarm(),
                    translation_key="smart_base_cancel_alarm",
                )
            )
        return unique_buttons(specs)

    async def _query(self) -> None:
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        packets = (p.ALARM_QUERY, *p.QUERIES) if self._layout and self._layout.alarm_actions and self._offers_alarm else p.QUERIES
        for packet in packets:
            await self._write_on(link, packet, cancel)
            await cancellable(asyncio.sleep(p.QUERY_MS / 1000), cancel)

    def validate_aroma(self, values: tuple[int, int, int]) -> None:
        if any(
            not 1 <= value <= limit for value, limit in zip(values, (60, 60, 12), strict=True)
        ):
            raise invalid("smart_base_settings")

    async def set_aroma(self, values: tuple[int, int, int]) -> None:
        self.validate_aroma(values)
        link = self._current_link()
        cancel = self._coordinator.cancel_command
        if "aroma" not in self._flags:
            await self._write_on(link, p.QUERIES[1], cancel, track_command_write=False)
            await cancellable(asyncio.sleep(p.QUERY_MS / 1000), cancel)
        if "aroma" not in self._flags:
            raise invalid("smart_base_settings")
        for opcode, value in zip((0x1B, 0x1C, 0x1D), values, strict=True):
            await self._write_on(link, aroma_frame(opcode, value), cancel)
            await cancellable(asyncio.sleep(p.TICK_MS / 1000), cancel)

    async def _cancel_alarm(self) -> None:
        await self.configure_alarm(AlarmRequest(enabled=False, reference_time=dt_util.now()))

    @property
    def _has_alarm_shortcut(self) -> bool:
        return self._app is p.EASY_REST and self.product in p.EASY_REST_ALARM_SHORTCUTS

    @property
    def alarm_capability(self) -> AlarmCapability | None:
        if self._layout is None or not self._layout.alarm_actions:
            return None
        tags = self._layout.alarm_actions
        zones = tuple(
            zone for zone, action in {"both": "massage_on", "head": "massage_head_up", "feet": "massage_foot_up"}.items()
            if action in tags or zone == "both" and {"massage_head_up", "massage_foot_up"}.issubset(tags)
        )
        actions = tuple(dict.fromkeys(
            action for tag in tags
            if (action := _ALARM_ALIASES.get(tag, tag)) in _ALARM_ACTIONS or action in _ALARM_STANDALONE
            if self._app is p.BEDTECH or action != "zero_g_2"
        ))
        if self._app is p.EASY_REST:
            return AlarmCapability(
                wake_actions=(*actions, "none") if zones else actions,
                massage=bool(zones), massage_zones=zones, live_check=not self._has_alarm_shortcut,
                requires_wake_action=True,
            )
        return AlarmCapability(
            wake_actions=(*actions, "none"), massage=bool(zones), massage_zones=zones,
            sounds=("none", "alarm"), live_check=True,
        )

    def _alarm_operand(self, alarm: AlarmRequest) -> int:
        if not alarm.enabled:
            return 0
        if self._app is p.EASY_REST:
            capability = self.alarm_capability
            if (
                capability is None or alarm.wake_action not in capability.wake_actions
                or alarm.sound != "none"
                or alarm.massage and (alarm.massage_zone or "both") not in capability.massage_zones
            ):
                raise invalid("smart_base_settings")
        if alarm.sound == "alarm":
            if self._app is not p.SMART_BASE and (alarm.wake_action != "none" or alarm.massage):
                raise invalid("smart_base_buzzer_combination")
            return 0x80
        if alarm.wake_action in _ALARM_STANDALONE:
            if alarm.massage:
                raise invalid("smart_base_settings")
            return _ALARM_STANDALONE[alarm.wake_action]
        zone = _ALARM_ZONES[alarm.massage_zone or "both"] if alarm.massage else 0
        if not (choices := _ALARM_ACTIONS.get(alarm.wake_action)) or not choices[zone]:
            raise invalid("smart_base_settings")
        return choices[zone]

    def _alarm_minutes(self, alarm: AlarmRequest) -> int:
        if not alarm.enabled:
            return 0
        if self._app is p.EASY_REST and not alarm.time_provided:
            return _EASY_REST_ALARM_MAX_MINUTES
        minutes = alarm.minutes_until(dt_util.now())
        if self._app is p.EASY_REST and minutes > _EASY_REST_ALARM_MAX_MINUTES:
            raise invalid("richmat_easy_rest_alarm_countdown")
        return minutes

    def validate_alarm(self, alarm: AlarmRequest) -> None:
        super().validate_alarm(alarm)
        self._alarm_operand(alarm)
        if self._app is p.EASY_REST:
            self._alarm_minutes(alarm)

    async def check_alarm(self, alarm: AlarmRequest) -> None:
        if self._app is p.EASY_REST:
            if not self._offers_alarm:
                raise invalid("smart_base_settings")
            self.validate_alarm(alarm)
        link = self._current_link()
        if self._alarm_admitted:
            return
        cancel = self._coordinator.cancel_command
        await self._write_on(link, p.ALARM_QUERY, cancel, track_command_write=False)
        await cancellable(asyncio.sleep(p.QUERY_MS / 1000), cancel)
        if not self._alarm_admitted:
            raise invalid("smart_base_settings")

    async def configure_alarm(self, alarm: AlarmRequest) -> None:
        link = self._current_link()
        if not self._alarm_admitted:
            raise invalid("smart_base_settings")
        minutes = self._alarm_minutes(alarm)
        cancel = self._coordinator.cancel_command
        packets = codec.countdown(minutes, self._alarm_operand(alarm))

        def forget_ack() -> None:
            self._alarm_ack = None

        for index, packet in enumerate(packets):
            await self._write_on(link, packet, cancel, before_write=None if index else forget_ack)
            try:
                await cancellable(asyncio.sleep(p.ALARM_MS / 1000), cancel)
            except asyncio.CancelledError:
                if index == 0:
                    note_frame_skipped()
                raise

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.massage_timer_options)

    @property
    def massage_timer_is_assumed(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        if self._app is not p.EASY_REST and self.product == "Y6RM":
            return [15, 30, 45]
        if self._app is p.BEDTECH and self.product in ("D1RM", "D9RM"):
            return [10, 20, 30]
        if self._app is p.EASY_REST and self._layout:
            return sorted(
                int(key.removeprefix("massage_timer_")) for key in self._layout.bindings
                if key.startswith("massage_timer_")
            )
        return [n for n in (10, 20, 30) if self._has(f"massage_timer_{n}")]

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self._has("massage_off") or self.product in ("D1RM", "D9RM") or (
            self.product == "Y6RM" and self._app is p.SMART_BASE
        )

    async def set_massage_timer(self, minutes: int) -> None:
        if not self.supports_massage_timer:
            raise NotImplementedError("Massage timer selection is unavailable on this panel")
        link = self._current_link()
        if minutes not in self.massage_timer_options and (minutes or not self.massage_timer_can_turn_off):
            raise invalid("option_unavailable")
        with self.sent_state(MASSAGE_TIMER_MINUTES(minutes), is_current=lambda: self._link is link):
            if self.product == "Y6RM" and self._app is not p.EASY_REST and (minutes or self._app is p.SMART_BASE):
                code = {0: 0x5E, 15: 0x5F, 30: 0x63, 45: 0x61}[minutes]
                await self._write_on(link, codec.command(code), self._coordinator.cancel_command)
            elif self.product in ("D1RM", "D9RM"):
                off = 0x5E if self.product == "D1RM" else 0x8B
                code = {0: off, 10: 0x5F, 20: 0x63, 30: 0x61}[minutes]
                await self._write_on(link, codec.command(code), self._coordinator.cancel_command)
            else:
                await self._layout_action(f"massage_timer_{minutes}" if minutes else "massage_off")

    @property
    def exposes_assumed_toggle_light(self) -> bool:
        return False

    @property
    def retain_live_controller_offline(self) -> bool:
        return True

    @property
    def retained_entity_keys(self) -> frozenset[tuple[str, str]]:
        keys = {
            ("light", "under_bed_lights"),
            ("number", "controller_number_smart_base_lamp_seconds"),
        }
        if self._offers_alarm:
            keys.add(("button", "smart_base_cancel_alarm"))
        return frozenset(keys)

    @property
    def _alarm_admitted(self) -> bool:
        return self._offers_alarm and (self._has_alarm_shortcut or "alarm" in self._flags)

    @property
    def _offers_alarm(self) -> bool:
        return self._app.alarm or self.alarm_capability is not None

    def controller_button_available(self, key: str) -> bool:
        if key == "smart_base_cancel_alarm":
            return self._alarm_admitted
        if self._layout and self._link:
            if binding := self._layout.bindings.get(key.removeprefix("smart_base_")):
                return (binding.raw if self._link.single else binding.framed) is not None
        return True

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return (
            ()
            if self.supports_light_color_control
            else ("under_bed_lights", "controller_number_smart_base_lamp_seconds")
        ) + (
            ("smart_base_cancel_alarm",) if self._offers_alarm and not self._alarm_admitted else ()
        )

    @property
    def supports_light_toggle_control(self) -> bool:
        return self._layout is None or self._has("light_toggle")

    @property
    def supports_light_state_feedback(self) -> bool:
        return self.supports_light_color_control

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return self.supports_light_color_control and self.supports_light_toggle_control

    @property
    def supports_explicit_light_off_control(self) -> bool:
        return self._has("light_off")

    async def lights_on(self) -> None:
        await self._power(True)

    async def lights_off(self) -> None:
        if self._has("light_off"):
            link = self._current_link()
            with self.sent_state(UNDER_BED_LIGHTS_ON(False), is_current=lambda: self._link is link):
                await self._layout_action("light_off")
        else:
            await self._power(False)

    async def _power(self, on: bool) -> None:
        link = self._current_link()
        if not self.supports_light_state_feedback:
            raise NotImplementedError("Light control not supported on this bed")
        state = self._coordinator.controller_state
        cancel = self._coordinator.cancel_command
        if state.get(UNDER_BED_LIGHTS_ON) is None:
            await self.async_refresh_diagnostics()
            deadline = asyncio.get_running_loop().time() + LIGHT_REPORT_WAIT_SECONDS
            while state.get(UNDER_BED_LIGHTS_ON) is None:
                self._current_link(link)
                if asyncio.get_running_loop().time() >= deadline:
                    raise invalid("light_state_unknown")
                await cancellable(asyncio.sleep(0.05), cancel)
        self._current_link(link)
        if state.get(UNDER_BED_LIGHTS_ON) is on:
            return
        revision = self._led_revision
        with self.sent_state(
            UNDER_BED_LIGHTS_ON(on),
            is_current=lambda: (
                self._link is link
                and self._is_current()
                and self.client is link.client
                and link.client.is_connected
                and self._notifying
                and self._led_revision == revision
            ),
        ):
            await self.lights_toggle()

    @property
    def supports_light_color_control(self) -> bool:
        return bool(self._flags & {"led_on", "led_off"})

    @property
    def supported_color_mode(self) -> str | None:
        return "rgb" if self.supports_light_color_control else None

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        link = self._current_link()
        if (
            not self.supports_light_color_control
            or len(rgb_color) != 3
            or any(type(v) is not int or not 0 <= v <= 255 for v in rgb_color)
        ):
            raise invalid("smart_base_settings")
        cancel = self._coordinator.cancel_command
        with self.sent_state(
            UNDER_BED_LIGHTS_RGB(rgb_color),
            is_current=lambda: self._link is link and self._is_current(),
        ):
            await self._write_on(link, codec.rgb(*rgb_color), cancel)
            await cancellable(asyncio.sleep(p.TICK_MS / 1000), cancel)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs: list[ControllerNumberSpec] = []
        if self.supports_light_color_control:
            specs.append(ControllerNumberSpec(
                "smart_base_lamp_seconds",
                self._app.timeout_translation_key,
                LAMP_SECONDS,
                0,
                300,
                1,
                lambda c, value: require_controller(c, SmartBaseController)._set_seconds(value),
                "s",
                card=CARD_LIGHTING,
            ))
        if self._has_fan_timer:
            specs.append(ControllerNumberSpec(
                "smart_base_fan_timer", "smart_base_fan_timer", FAN_TIMER, 0, 5, 1,
                lambda c, value: require_controller(c, SmartBaseController)._set_fan_hours(value),
                "h", assumed_state=True, card=CARD_CLIMATE,
            ))
        return tuple(specs)

    @property
    def _has_fan_timer(self) -> bool:
        return self._app is p.SMART_BASE and self.product in ("D1RM", "D9RM")

    @property
    def _has_easy_rest_timer(self) -> bool:
        return self._app is p.EASY_REST and self.product in p.EASY_REST_TIMER_OFF

    @staticmethod
    async def _set_easy_rest_timer(controller: BedController, option: str) -> None:
        target = require_controller(controller, SmartBaseController)
        if not target._has_easy_rest_timer or option not in p.EASY_REST_TIMER_OPTIONS:
            raise invalid("option_unavailable")
        code = p.EASY_REST_TIMER_OFF[target.product] if option == "0" else p.EASY_REST_TIMER_CODES[option]
        link = target._current_link()

        def remember(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and target._link is link:
                target._fan_hours = int(option)

        with target.sent_state(EASY_REST_TIMER(option), is_current=lambda: target._link is link), delivered(remember):
            await target._write_on(link, codec.command(code), target._coordinator.cancel_command)

    async def _set_fan_hours(self, value: float) -> None:
        if not self._has_fan_timer or value not in range(6):
            raise invalid("option_unavailable")
        hours = int(value)
        off = 0x5E if self.product == "D1RM" else 0x8B
        code = {0: off, 2: 0x5F, 3: 0x63, 5: 0x61}.get(hours, hours)
        link = self._current_link()

        def remember(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and self._link is link:
                self._fan_hours = hours

        with self.sent_state(FAN_TIMER(hours), is_current=lambda: self._link is link), delivered(remember):
            await self._write_on(link, codec.command(code), self._coordinator.cancel_command)

    async def _set_seconds(self, value: float) -> None:
        link = self._current_link()
        if (
            not self.supports_light_color_control
            or not math.isfinite(value)
            or not 0 <= value <= 300
            or int(value) != value
        ):
            raise invalid("smart_base_settings")
        cancel = self._coordinator.cancel_command
        if cancel.is_set():
            note_frame_skipped()
            return
        seconds = int(value)
        encoded = seconds or self._app.zero_timeout

        def remember(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and self._link is link and self._is_current():
                self._seconds = seconds

        with (
            self.sent_state(
                LAMP_SECONDS(seconds), is_current=lambda: self._link is link and self._is_current()
            ),
            delivered(remember),
        ):
            await self._write_on(
                link,
                codec.light_timer(encoded >> 8, encoded & 255),
                cancel,
            )


async def build_verified_app(ctx: BuildContext) -> SmartBaseController:
    app = p.VERIFIED_APPS[ctx.bed_type]
    if ctx.data.get(CONF_PRODUCT_TYPE) != app.product:
        await async_import_modules(ctx.coordinator.hass, "profiles.smart_base_layouts")
    return SmartBaseController(ctx.coordinator, app=app)


async def build_smart_base(ctx: BuildContext) -> SmartBaseController:
    if ctx.data.get(CONF_PRODUCT_TYPE) != p.PRODUCT:
        await async_import_modules(ctx.coordinator.hass, "profiles.smart_base_layouts")
    return SmartBaseController(
        ctx.coordinator, device_name=ctx.advertisement_local_name or ctx.live_device_name
    )
