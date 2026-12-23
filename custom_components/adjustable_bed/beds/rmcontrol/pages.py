"""Nisco Base and 普托米亚: the remote apps' keys plus the pages of their code base.

``RemoteAppController`` sends every key, hold, alarm and plain light frame. This
adds the light strip, the bed's speaker, sound and light therapy, Lumbar5's
motor travel and the way these apps start a connection.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping
from dataclasses import replace
from datetime import datetime
from functools import partial
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from ...card import CARD_AUDIO, CARD_LIGHTING
from ...codec import richmat as codec
from ...command_scheduler import Delivery, delivered
from ...controller_state import StateKey
from ...errors import failed, invalid
from ...profiles import richmat_remote_apps as app
from ...profiles.richmat_remote_catalog import ONCE
from ...state_keys import LIGHT_TIMER_OPTION, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import BedController, require_controller
from ..cancellation import cancellable
from ..catalog_buttons import MUSIC_KEYS, Kind, catalog_button
from ..entity_specs import (
    POSITION_AXIS_ICONS,
    POSITION_UNIT_PERCENT,
    ControllerButtonSpec,
    ControllerMediaPlayerSpec,
    ControllerSelectSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
    PositionNumberSpec,
)
from ..goodvibe.controller import light_option
from .apps import MOTORS, RemoteAppController, _press
from .protocol import Notification, NotificationBuffer, StateValue

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext

BLUETOOTH_MUSIC: Final = StateKey[bool | None]("richmat_remote_bluetooth_music")
USB_MUSIC: Final = StateKey[bool | None]("richmat_remote_usb_music")
SOUND_THERAPY: Final = StateKey[str | None]("richmat_remote_sound_therapy")
LIGHT_THERAPY: Final = StateKey[str | None]("richmat_remote_light_therapy")
LIGHT_EFFECT: Final = StateKey[str | None]("richmat_remote_light_effect")

# These apps ask about the menus this long after the exit limit.
_MENU_DELAY_S: Final = 1.0
_BLUETOOTH: Final = 0xD8
_USB: Final = 0xC4
# USB music follows this long after the speaker's Bluetooth key, and the app
# ignores another change for this long.
_USB_DELAY_S: Final = 0.9
_USB_GUARD_S: Final = 2.0
# The speaker page's keys that no reported state goes with.
_SPEAKER_KEYS: Final[Mapping[str, int]] = {"music_pause_play": 0xD7, "music_shake_mode": 0xD6}
_MOTOR_SHAKE: Final = {"music_motor_shake": 0x85}

_SOUNDS: Final[Mapping[str, tuple[int, ...]]] = {
    "off": (0,), "white_noise": (2, 1), "pink_noise": (2, 2), "brown_noise": (2, 3),
}
_SHADES: Final[Mapping[str, tuple[int, int, int]]] = {
    "warm": (255, 140, 20), "neutral": (255, 220, 120), "cool": (255, 255, 255),
}
# The light strip's moving patterns, as the page's group and pattern.
_EFFECTS: Final[Mapping[str, tuple[int, int] | None]] = {
    "cycling": (1, 3),
    "flowing_water": (1, 5),
    "multicolor": (1, 2),
    # The one pattern with a command of its own.
    "breathe": None,
    "energy": (2, 2),
    "rhythm": (2, 3),
    "spectrum": (2, 1),
    "scroll": (2, 4),
}
# The motor numbers in a travel report, and the reading the app shows as fully raised.
_TRAVEL_MOTORS: Final = {1: "Back", 2: "Leg", 3: "Lumber", 4: "Shoulder", 5: "Knee"}
_TRAVEL_MAX: Final = 106
_TRAVEL_REPLY_S: Final = 1.0
_TRAVEL_QUERY: Final = (1, 2, 0, (0,))
# The shared move methods' key on products that name the motor otherwise.
_OTHER_NAMES: Final = {
    "HeadUp": "BackUp", "HeadDown": "BackDown", "FootUp": "LegUp", "FootDown": "LegDown",
}


def _pages(controller: BedController) -> PagedAppController:
    return require_controller(controller, PagedAppController)


async def _speaker_key(controller: BedController, *, code: int) -> None:
    await _pages(controller).speaker_key(code)


async def _set_bluetooth(controller: BedController, on: bool) -> None:
    await _pages(controller).set_bluetooth_music(on)


async def _set_usb(controller: BedController, on: bool) -> None:
    await _pages(controller).set_usb_music(on)


def _speaker_open(controller: BedController) -> bool:
    return isinstance(controller, PagedAppController) and controller.speaker_page_open


def _therapy_open(controller: BedController) -> bool:
    return isinstance(controller, PagedAppController) and controller.therapy_page_open


def _strip_open(controller: BedController) -> bool:
    return isinstance(controller, PagedAppController) and controller.strip_page_open


class Notifications(NotificationBuffer):
    """Two of these apps' long replies carry something else than RMControl's."""

    def decode(self, frame: bytes) -> Notification | None:
        if frame[1] == 0x20 and len(frame) >= 7 and frame[2] == len(frame) and frame[5] in (2, 3):
            body = frame[6:-1]
            if frame[3:5] == b"\x01\x02":
                values: dict[str, StateValue] = {
                    motor: min(int.from_bytes(body[at + 1 : at + 3], "big"), _TRAVEL_MAX)
                    for at in range(0, len(body) - 2, 3)
                    if (motor := _TRAVEL_MOTORS.get(body[at])) is not None
                }
                return Notification("travel", values) if values else None
            if frame[3:5] == b"\x04\x02" and len(body) >= 3:
                # Sent as minutes, but reported as hours and minutes.
                return Notification("light_timer", {"seconds": (body[1] * 60 + body[2]) * 60})
        return super().decode(frame)


class PagedAppController(RemoteAppController):
    """One product of an app with speaker, therapy and light strip pages."""

    def __init__(self, coordinator: AdjustableBedCoordinator, app_key: str, product: str) -> None:
        super().__init__(coordinator, app_key, product)
        self._notification_buffer = Notifications()
        self._pages = app.pages(app_key, product)
        self._usb_changed_at = float("-inf")
        # The speaker states the bed reported since the last key.
        self._speaker_reports: set[StateKey[bool | None]] = set()

    # --- Session ----------------------------------------------------------

    def _clock_frames(self, now: datetime) -> tuple[bytes, ...]:
        return (codec.calendar(now, build=self._record),)

    async def _startup_frames(self) -> AsyncIterator[bytes]:
        yield self._query("ExitLimit", 0)
        await asyncio.sleep(_MENU_DELAY_S)
        for menu in ("CheckClock", "CheckLight", "CheckMusic"):
            yield self._query(menu)
        if self._has_alarm_catalog:
            for frame in self._clock_frames(dt_util.now()):
                yield frame
        if self._pages.travel:
            yield self._record(*_TRAVEL_QUERY)
        if self._pages.model:
            yield self._record(8, 4, 1, self._pages.model)

    def _reset_session(self) -> None:
        super()._reset_session()
        if self._pages.speaker == "reply":
            self._pending_capabilities.add("music")
            self._capabilities_ready.clear()

    async def _execute(self, name: str, *, long_press: bool = False) -> None:
        if name not in self._controls:
            name = _OTHER_NAMES.get(name, name)
        await super()._execute(name, long_press=long_press)

    def _accept_notification(self, notification: Notification) -> None:
        values = notification.values
        if notification.kind == "rgb" and self._pages.light_therapy:
            self._report_therapy(values)
        if notification.kind in ("rgb", "light_timer") and self._remote.light != "strip":
            # The strip is these products' therapy light, not the one on the light page.
            return
        super()._accept_notification(notification)
        if notification.kind == "music":
            for name, key in (("bluetooth_enabled", BLUETOOTH_MUSIC), ("usb_source", USB_MUSIC)):
                if isinstance(on := values.get(name), bool):
                    self._speaker_reports.add(key)
                    self.forward_controller_state_updates(key(on))

    # --- Speaker ----------------------------------------------------------

    @property
    def speaker_page_open(self) -> bool:
        """Whether the app shows the speaker page: always, or once the bed says it has one."""
        return self._pages.speaker == "always" or (
            self._pages.speaker == "reply" and "music" in self._reported_capabilities
        )

    def _speaker_state(self, key: StateKey[bool | None]) -> bool | None:
        return self._coordinator.controller_state.get(key)

    async def speaker_key(self, code: int) -> None:
        """One key of the speaker page. It never carries a side."""
        if not self._pages.speaker:
            raise invalid("richmat_remote_control")
        link = self._current_link()
        if not self.speaker_page_open:
            raise failed("richmat_remote_speaker")
        frame = codec.function(code, single=link.query_single)
        await self._gesture(link, frame, ONCE, 0, motor=False)

    async def _toggle(self, code: int, key: StateKey[bool | None], on: bool) -> None:
        """Send a key that flips ``key``; what the bed reports meanwhile wins."""
        self._speaker_reports.discard(key)

        def show(delivery: Delivery) -> None:
            if delivery is Delivery.SENT and key not in self._speaker_reports:
                self.forward_controller_state_updates(key(on))

        with delivered(show):
            await self.speaker_key(code)

    async def set_bluetooth_music(self, on: bool) -> None:
        """The key only flips it, so a state the bed already has sends nothing."""
        if self._speaker_state(BLUETOOTH_MUSIC) is not on:
            await self._toggle(_BLUETOOTH, BLUETOOTH_MUSIC, on)

    async def set_usb_music(self, on: bool) -> None:
        """Switch USB music as the app does: speaker on first, then the key that flips it."""
        if not self._pages.usb:
            raise invalid("richmat_remote_control")
        loop = asyncio.get_running_loop()
        cancel = self._coordinator.cancel_command
        await cancellable(
            asyncio.sleep(max(0.0, self._usb_changed_at + _USB_GUARD_S - loop.time())), cancel
        )
        if self._speaker_state(USB_MUSIC) is on:
            return
        if not self._speaker_state(BLUETOOTH_MUSIC):
            await self._toggle(_BLUETOOTH, BLUETOOTH_MUSIC, True)
        self._usb_changed_at = loop.time()
        await cancellable(asyncio.sleep(_USB_DELAY_S), cancel)
        await self._toggle(_USB, USB_MUSIC, on)

    @property
    def controller_media_player_specs(self) -> tuple[ControllerMediaPlayerSpec, ...]:
        if not self._pages.speaker:
            return ()
        return (
            ControllerMediaPlayerSpec(
                "richmat_remote_speaker",
                power_key=BLUETOOTH_MUSIC,
                set_power_fn=_set_bluetooth,
                next_fn=partial(_speaker_key, code=0xD3),
                previous_fn=partial(_speaker_key, code=0xD2),
                volume_up_fn=partial(_speaker_key, code=0xD4),
                volume_down_fn=partial(_speaker_key, code=0xD5),
                available_fn=_speaker_open,
                # Off by default, like every other Richmat speaker control.
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._pages.speaker or not self._pages.usb:
            return super().controller_switch_specs
        return (
            *super().controller_switch_specs,
            ControllerSwitchSpec(
                "richmat_remote_usb_music", "richmat_remote_usb_music", _set_usb, USB_MUSIC,
                icon="mdi:usb-flash-drive", available_fn=_speaker_open, cancel_running=False,
                card=CARD_AUDIO, entity_registry_enabled_default=False,
            ),
        )

    @property
    def _speaker_buttons(self) -> Mapping[str, int]:
        if not self._pages.speaker:
            return {}
        return _SPEAKER_KEYS if not self._pages.motor_shake else {**_SPEAKER_KEYS, **_MOTOR_SHAKE}

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        speaker = (
            catalog_button(
                f"richmat_remote_{key}", MUSIC_KEYS.get(code, "Music motor shake"),
                partial(_speaker_key, code=code), kind=Kind.EXTRA, cancel_movement=False,
            )
            for key, code in self._speaker_buttons.items()
        )
        return (*super().controller_button_specs, *(spec for spec in speaker if spec is not None))

    def controller_button_available(self, key: str) -> bool:
        if key.removeprefix("richmat_remote_") in self._speaker_buttons:
            return self.speaker_page_open
        return super().controller_button_available(key)

    # --- Therapy ----------------------------------------------------------

    @property
    def therapy_page_open(self) -> bool:
        """Whether the app shows the therapy page: always, or with the bed's light reply."""
        return self._pages.therapy_always or "light" in self._reported_capabilities

    def _require_therapy(self, offered: bool) -> None:
        if not offered:
            raise invalid("richmat_remote_control")
        if not self.therapy_page_open:
            raise failed("richmat_remote_therapy")

    async def set_sound_therapy(self, sound: str) -> None:
        self._require_therapy(self._pages.sounds)
        with self.sent_state(SOUND_THERAPY(sound)):
            await self.write_command(self._record(9, 4, 1, (0, *_SOUNDS[sound])))

    async def set_light_therapy(self, shade: str) -> None:
        self._require_therapy(self._pages.light_therapy)
        updates = [LIGHT_THERAPY(shade)]
        rgb = _SHADES.get(shade)
        if self._remote.light == "strip":
            updates.append(UNDER_BED_LIGHTS_ON(rgb is not None))
            if rgb is not None:
                updates += [UNDER_BED_LIGHTS_RGB(rgb), LIGHT_EFFECT(None)]
        with self.sent_state(*updates):
            await self.write_command(self._strip_color(rgb) if rgb else self._strip_power(False))

    def _report_therapy(self, values: Mapping[str, StateValue]) -> None:
        if values.get("on") is False:
            self.forward_controller_state_updates(LIGHT_THERAPY("off"))
        elif "rgb" in values:
            shade = next((name for name, rgb in _SHADES.items() if rgb == values["rgb"]), None)
            self.forward_controller_state_updates(LIGHT_THERAPY(shade))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        specs = list(super().controller_select_specs)

        async def sound(controller: BedController, option: str) -> None:
            await _pages(controller).set_sound_therapy(option)

        async def shade(controller: BedController, option: str) -> None:
            await _pages(controller).set_light_therapy(option)

        async def effect(controller: BedController, option: str) -> None:
            await _pages(controller).set_light_effect(option)

        if self._pages.sounds:
            specs.append(
                ControllerSelectSpec(
                    "richmat_remote_sound_therapy", "richmat_remote_sound_therapy", SOUND_THERAPY,
                    tuple(_SOUNDS), sound, available_fn=_therapy_open, cancel_running=False,
                    card=CARD_AUDIO,
                )
            )
        if self._pages.light_therapy:
            specs.append(
                ControllerSelectSpec(
                    "richmat_remote_light_therapy", "richmat_remote_light_therapy", LIGHT_THERAPY,
                    ("off", *_SHADES), shade, available_fn=_therapy_open, cancel_running=False,
                    card=CARD_LIGHTING,
                )
            )
        if self._remote.light == "strip":
            specs.append(
                ControllerSelectSpec(
                    "richmat_remote_light_effect", "richmat_remote_light_effect", LIGHT_EFFECT,
                    tuple(_EFFECTS), effect, available_fn=_strip_open, cancel_running=False,
                    card=CARD_LIGHTING,
                )
            )
        return tuple(specs)

    # --- Light strip ------------------------------------------------------

    @property
    def strip_page_open(self) -> bool:
        """Whether the app shows the light strip page, which waits for the bed's light reply."""
        return self._remote.light == "strip" and self.supports_light_color_control

    def _strip_color(self, rgb: tuple[int, int, int]) -> bytes:
        return self._record(4, 1, 1, (0, *rgb))

    def _strip_power(self, on: bool) -> bytes:
        return self._record(4, 4, 1, (0, int(on)))

    @property
    def supports_explicit_light_on_control(self) -> bool:
        return _strip_open(self) or super().supports_explicit_light_on_control

    @property
    def supports_explicit_light_off_control(self) -> bool:
        return _strip_open(self) or super().supports_explicit_light_off_control

    @property
    def supports_light_state_feedback(self) -> bool:
        return self._remote.light == "strip"

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int] | None:
        # Turning the strip on keeps the color it had.
        return None if self._remote.light == "strip" else super().default_light_rgb_color

    async def _strip(self, frame: bytes) -> None:
        if not self.supports_light_color_control:
            raise failed("richmat_remote_light")
        await self.write_command(frame)

    async def lights_on(self) -> None:
        if self._remote.light != "strip":
            await super().lights_on()
            return
        with self.sent_state(UNDER_BED_LIGHTS_ON(True)):
            await self._strip(self._strip_power(True))

    async def lights_off(self) -> None:
        if self._remote.light != "strip":
            await super().lights_off()
            return
        with self.sent_state(UNDER_BED_LIGHTS_ON(False)):
            await self._strip(self._strip_power(False))

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        if self._remote.light != "strip":
            await super().set_light_color(rgb_color)
            return
        with self.sent_state(UNDER_BED_LIGHTS_RGB(rgb_color), LIGHT_EFFECT(None)):
            await self._strip(self._strip_color(rgb_color))

    async def set_light_effect(self, effect: str) -> None:
        pattern = _EFFECTS[effect]
        frame = (
            self._record(4, 6, 1, (0,)) if pattern is None else self._record(4, 5, 1, (0, *pattern))
        )
        with self.sent_state(LIGHT_EFFECT(effect)):
            await self._strip(frame)

    async def set_light_timer(self, timer_option: str) -> None:
        if self._remote.light != "strip":
            await super().set_light_timer(timer_option)
            return
        minutes = next(
            (
                seconds // 60 for seconds in app.LIGHT_SECONDS["strip"]
                if light_option(seconds) == timer_option
            ),
            None,
        )
        if minutes is None:
            raise invalid("richmat_remote_control")
        with self.sent_state(LIGHT_TIMER_OPTION(timer_option)):
            await self._strip(self._record(4, 2, 1, (0, *minutes.to_bytes(2, "big"))))


class TravelAppController(PagedAppController):
    """Lumbar5, whose bed reports how far each motor has travelled."""

    def __init__(self, coordinator: AdjustableBedCoordinator, app_key: str, product: str) -> None:
        super().__init__(coordinator, app_key, product)
        self._travel_reported = asyncio.Event()

    def _accept_notification(self, notification: Notification) -> None:
        if notification.kind != "travel":
            super()._accept_notification(notification)
            return
        self._travel_reported.set()
        if self._notify_callback is not None:
            for motor, reading in notification.values.items():
                assert isinstance(reading, int)
                self._notify_callback(MOTORS[motor], round(reading * 100 / _TRAVEL_MAX, 1))

    async def read_positions(self, motor_count: int = 2) -> None:
        self._travel_reported.clear()
        await self.write_command(self._record(*_TRAVEL_QUERY))
        # A STOP ends the wait as well; the seek that asked checks for it itself.
        waits = [
            asyncio.create_task(event.wait())
            for event in (self._travel_reported, self._coordinator.cancel_command)
        ]
        try:
            await asyncio.wait(
                waits, timeout=_TRAVEL_REPLY_S, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            for wait in waits:
                wait.cancel()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # The covers show the same percentages as the sliders.
        return tuple(
            replace(spec, position_key=spec.translation_key, max_angle=100)
            for spec in super().motor_control_specs
        )

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return tuple(
            PositionNumberSpec(
                key=f"{MOTORS[motor]}_position",
                translation_key=f"{MOTORS[motor]}_position",
                position_key=MOTORS[motor],
                icon=POSITION_AXIS_ICONS.get(MOTORS[motor], "mdi:bed-outline"),
                native_max_value=100.0,
                native_unit_of_measurement=POSITION_UNIT_PERCENT,
                open_fn=partial(_press, item=f"{motor}Up"),
                close_fn=partial(_press, item=f"{motor}Down"),
                stop_fn=lambda controller: controller.stop_all(),
                motor=MOTORS[motor],
            )
            for motor in _TRAVEL_MOTORS.values()
        )


async def build_controller(ctx: BuildContext) -> PagedAppController:
    """The bed type is the app and its variant the product."""
    product = ctx.variant or ""
    controller = (
        TravelAppController if app.pages(ctx.bed_type, product).travel else PagedAppController
    )
    return controller(ctx.coordinator, ctx.bed_type, product)
