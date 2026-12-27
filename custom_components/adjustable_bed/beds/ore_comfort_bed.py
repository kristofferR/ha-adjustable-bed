"""ORE comfort-bed app controller for explicitly verified app profiles.

Implements com.ore.maxcoil 1.1.0 (5), com.ore.Dynasty 1.0.2 (3) and
com.ore.sfmc2bedsence 1.1 (3). ``DynastyBasesController`` adds what the iPhone app
of Dynasty Bases reads from the bed. MaxCoil Una and Dynasty Bases ship the same
``com.ore.okincomfortbed`` code base. Bedsense Bases is a separate package with
byte-identical frames, screens, timing, release and reply handling. Avanti
Bases 1.0.5 (7, com.ore.AvantiBases), AMERICANSTAR 1.0 (1) and OKIN Comfort Bed
1.1.6 (8, com.ore.okincomfortbed) show the same behavior; the last with 104
literal command/variant vectors.

Every command is ``E5 FE 16`` + a big-endian 32-bit word + the complement of the
byte sum, written to the last FFE9 characteristic found in any service. The app
picks a 2-, 3- or 4-motor screen by hand; the configured motor count selects the
same screen. Holds write the key at 0 ms and then every 100 ms; every other
action, including the release zero word, sleeps 100 ms and is written once.

Hardware is unverified: the frames come from the artifact, not captures.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, ClassVar, Final, cast

from bleak.backends.characteristic import BleakGATTCharacteristic
from bleak.exc import BleakError

from ..card import CARD_MASSAGE, CARD_PRESET_SAVE, CARD_UTILITY
from ..codec.keeson import ends_hold
from ..command_scheduler import note_frame_skipped
from ..const import (
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
    KEESON_VARIANT_AMERICANSTAR,
    KEESON_VARIANT_AVANTI_BASES,
    KEESON_VARIANT_BEDSENSE_BASES,
    KEESON_VARIANT_CHEERS_REMOTE,
    KEESON_VARIANT_COMFORTFURNITURE,
    KEESON_VARIANT_DYNASTY_BASES,
    KEESON_VARIANT_LEVA_SLEEP,
    KEESON_VARIANT_MAXCOIL_UNA,
    KEESON_VARIANT_OKIN_COMFORT_BED,
    KEESON_VARIANT_ORE_ULTRAMATIC,
    KEESON_VARIANT_SIALIY,
)
from ..controller_state import StateKey
from ..errors import failed
from ..profiles import cheers_remote
from ..profiles import keeson as profiles
from ..profiles.keeson import KeesonProfile
from ..state_keys import MASSAGE_TIMER_MINUTES
from .base import BedController, ProfileExecution
from .catalog_buttons import as_save
from .entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    MotorCommandCallable,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.service import BleakGATTService

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class OreComfortBedApp:
    """One accepted app built on the shared code base."""

    name: str
    package: str
    version: str
    # The app shows the 4-motor screen's Waist keys sliding the lumbar support
    # along the back and its Lumbar keys pushing the support in and out. The
    # apps without this draw Waist as the pillow end or as the support.
    waist_slides_lumbar: bool = True


# Sibling apps of this code base register their own entry here.
ORE_COMFORT_BED_APPS: Final[dict[str, OreComfortBedApp]] = {
    KEESON_VARIANT_COMFORTFURNITURE: OreComfortBedApp("ComfortFurniture", "com.ore.comfortfurniture", "2.3 (10)"),
    KEESON_VARIANT_LEVA_SLEEP: OreComfortBedApp("Leva Sleep", "com.ore.LevaSleep", "1.0.2 (3)"),
    KEESON_VARIANT_ORE_ULTRAMATIC: OreComfortBedApp(
        "ORE Ultramatic", "com.ore.ultramatic", "1.0.5 (9)", waist_slides_lumbar=False
    ),
    KEESON_VARIANT_OKIN_COMFORT_BED: OreComfortBedApp(
        "OKIN Comfort Bed", "com.ore.okincomfortbed", "1.1.6 (8)"
    ),
    KEESON_VARIANT_AVANTI_BASES: OreComfortBedApp(
        "Avanti Bases", "com.ore.AvantiBases", "1.0.5 (7)", waist_slides_lumbar=False
    ),
    KEESON_VARIANT_AMERICANSTAR: OreComfortBedApp(
        "AMERICANSTAR", "com.ore.americanstar", "1.0 (1)"
    ),
    KEESON_VARIANT_MAXCOIL_UNA: OreComfortBedApp("MaxCoil Una", "com.ore.maxcoil", "1.1.0 (5)"),
    KEESON_VARIANT_DYNASTY_BASES: OreComfortBedApp(
        "Dynasty Bases", "com.ore.Dynasty", "1.0.2 (3)", waist_slides_lumbar=False
    ),
    KEESON_VARIANT_BEDSENSE_BASES: OreComfortBedApp(
        "Bedsense Bases", "com.ore.sfmc2bedsence", "1.1 (3)"
    ),
    KEESON_VARIANT_SIALIY: OreComfortBedApp("SIALIY", "com.ore.sialiy", "1.0 (1)"),
    KEESON_VARIANT_CHEERS_REMOTE: OreComfortBedApp(
        cheers_remote.APP_NAME, "com.ore.jalon.cheersandroid", "1.0 (1)"
    ),
}

# Action words (MainActivity key codes); frames and timing are the profiles.
BACK_UP: Final = 0x00000001
BACK_DOWN: Final = 0x00000002
FOOT_UP: Final = 0x00000004
FOOT_DOWN: Final = 0x00000008
# Combined back+foot on the 2-motor screen, head on 3-motor, waist on 4-motor.
THIRD_UP: Final = 0x00000010
THIRD_DOWN: Final = 0x00000020
LUMBAR_UP: Final = 0x00000040
LUMBAR_DOWN: Final = 0x00000080
RECALL_ZERO_G: Final = 0x01000001
RECALL_FLAT: Final = 0x01000002
RECALL_MEMORY: Final = {1: 0x01000008, 2: 0x01000009}
SAVE_ZERO_G: Final = 0x20000001
SAVE_FLAT: Final = 0x20000002
SAVE_MEMORY: Final = {1: 0x20000008, 2: 0x20000009}
LIGHT_ON: Final = 0x31000001
LIGHT_OFF: Final = 0x31000000
# Slider word = base + progress // 10 for progress 0..39, i.e. level 0..3.
MASSAGE_BASE: Final = {"wave": 0x10000020, "head": 0x10000010, "foot": 0x11000010}
MASSAGE_LEVEL_MAX: Final = 3
# Fresh install restores slider progress 10, i.e. level 1.
MASSAGE_DEFAULT_LEVEL: Final = 1
MASSAGE_TIMER: Final = {"10": 0x10000030, "20": 0x10000031, "30": 0x10000032}
START_MASSAGE: Final = "ore_comfort_massage_start"

STATE_LEVEL: Final = {
    zone: StateKey[int | None](f"ore_comfort_massage_{zone}_level") for zone in MASSAGE_BASE
}
# The shared massage timer select reads this; the bed reports no timer.
STATE_TIMER: Final = MASSAGE_TIMER_MINUTES

# (cover key, translation key, up word, down word) for each app screen.
_Axis = tuple[str, str, int, int]
_BACK: Final[_Axis] = ("back", "back", BACK_UP, BACK_DOWN)
_FOOT: Final[_Axis] = ("feet", "feet", FOOT_UP, FOOT_DOWN)
LAYOUTS: Final[dict[int, tuple[_Axis, ...]]] = {
    2: (_BACK, _FOOT, ("both", "both", THIRD_UP, THIRD_DOWN)),
    3: (_BACK, _FOOT, ("head", "head", THIRD_UP, THIRD_DOWN)),
    4: (
        _BACK,
        _FOOT,
        ("waist", "waist", THIRD_UP, THIRD_DOWN),
        ("lumbar", "lumbar", LUMBAR_UP, LUMBAR_DOWN),
    ),
}
# What the 4-motor keys move in the apps that draw it.
_LUMBAR_SUPPORT_NAMES: Final = {"waist": "lumbar_height", "lumbar": "lumbar_in_out"}
_LAYOUT_NAMES: Final = {2: "bedding2 (2M)", 3: "bedding3 (3M)", 4: "bedding4 (4M)"}


def resolve_roles(
    services: Iterable[BleakGATTService],
) -> tuple[BleakGATTCharacteristic | None, BleakGATTCharacteristic | None]:
    """Find the last FFE9 and FFE4 independently across the GATT table."""
    write = notify = None
    for service in services:
        for char in service.characteristics:
            uuid = str(char.uuid).lower()
            if uuid == KEESON_BASE_WRITE_CHAR_UUID:
                write = char
            elif uuid == KEESON_BASE_NOTIFY_CHAR_UUID:
                notify = char
    return write, notify


class OreComfortBedController(ProfileExecution[KeesonProfile], BedController):
    """Controller for the artifact-verified ORE comfort-bed app profiles."""

    default_massage_level: ClassVar[int] = MASSAGE_DEFAULT_LEVEL
    # The Android apps keep their controls disabled until they found FFE4 too.
    needs_status_characteristic: ClassVar[bool] = True

    def __init__(self, coordinator: AdjustableBedCoordinator, *, app: str) -> None:
        super().__init__(coordinator)
        self._app = ORE_COMFORT_BED_APPS[app]
        self.profile: KeesonProfile = profiles.PROFILES[app]
        motor_count = coordinator.motor_count
        self._motor_count = motor_count if motor_count in LAYOUTS else 2
        self._axes = {key: (up, down) for key, _tk, up, down in LAYOUTS[self._motor_count]}
        self._levels = dict.fromkeys(MASSAGE_BASE, self.default_massage_level)
        self._write_char: BleakGATTCharacteristic | None = None
        self._write_with_response = True

    # ------------------------------------------------------------ transport
    @property
    def control_characteristic_uuid(self) -> str:
        return KEESON_BASE_WRITE_CHAR_UUID

    def _resolve_write_characteristic(self) -> BleakGATTCharacteristic:
        """Return the app's write role, discovered once per connection.

        The app scans every service, ignores service UUIDs and properties, and
        keeps the last FFE9 and the last FFE4 it sees. Controls stay disabled
        unless both exist. The artifact never sets a write type; its effective
        mode needs runtime evidence. HA chooses from the live properties,
        preferring write-without-response when offered.
        """
        if self._write_char is not None:
            return self._write_char
        client = self.client
        if client is None or not client.is_connected or client.services is None:
            raise ConnectionError("Not connected to bed")
        write, notify = resolve_roles(client.services)
        if write is None or (notify is None and self.needs_status_characteristic):
            self.log_discovered_services(level=logging.INFO)
            raise failed("bed_missing_service")
        props = {prop.lower() for prop in write.properties}
        self._write_with_response = "write-without-response" not in props
        self._write_char = write
        return write

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Write to the resolved FFE9 instance using its live GATT properties."""
        characteristic = self._resolve_write_characteristic()
        await self._write_gatt_with_retry(
            KEESON_BASE_WRITE_CHAR_UUID,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=self._write_with_response,
            characteristic=characteristic,
        )

    def _frame(self, word: int) -> bytes:
        return profiles.encode(self.profile, word)

    async def _send_single(self, word: int) -> None:
        """sendSingleMessage: sleep 100 ms, then write the frame once."""
        await asyncio.sleep(self.profile.tap_wait_ms / 1000)
        await self.write_command(self._frame(word))

    async def _send_release(self) -> None:
        """buttonUp: the zero word after 100 ms, never suppressed by cancellation."""
        ((wait_ms, word),) = self.profile.release.steps
        assert isinstance(word, int)
        try:
            await asyncio.sleep(wait_ms / 1000)
        finally:
            await self.write_command(self._frame(word), cancel_event=asyncio.Event())

    async def _hold(self, word: int) -> None:
        """Repeat a held key every 100 ms, then release with the zero word."""
        repeat_count, repeat_delay_ms = self.motor_pulse_settings()
        # A leased hold (#483) refreshes until its lease ends.
        repeat_count = self.leased_hold_refreshes(repeat_delay_ms) or repeat_count
        try:
            await self._repeat_held(word, repeat_count, repeat_delay_ms)
        finally:
            await self._send_release()

    async def _repeat_held(self, word: int, repeat_count: int, repeat_delay_ms: int) -> None:
        await self.write_command(
            self._frame(word), repeat_count=repeat_count, repeat_delay_ms=repeat_delay_ms
        )

    async def _move_axis(self, key: str, up: bool) -> None:
        if key not in self._axes:
            raise NotImplementedError(
                f"The {_LAYOUT_NAMES[self._motor_count]} screen has no {key} control"
            )
        up_word, down_word = self._axes[key]
        await self._hold(up_word if up else down_word)

    def motor_pulse_settings(self) -> tuple[int, int]:
        """The configured hold length at the app's fixed 100 ms refresh."""
        assert self.profile.refresh_ms is not None
        return self._coordinator.motor_pulse_count, self.profile.refresh_ms

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """The app enables FFE4 locally only: it writes no CCCD and parses nothing."""

    async def stop_notify(self) -> None:
        """No subscription exists to stop."""

    async def read_positions(self, motor_count: int = 2) -> None:
        """The app has no position feedback."""

    # ------------------------------------------------------------- motors
    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        names = _LUMBAR_SUPPORT_NAMES if self._app.waist_slides_lumbar else {}
        # One global key and a global zero release: any STOP ends every motion.
        return tuple(
            MotorControlSpec(
                key=key,
                translation_key=names.get(key, translation_key),
                open_fn=_axis_command(key, True),
                close_fn=_axis_command(key, False),
                stop_fn=lambda ctrl: ctrl.stop_all(),
                scheduler_resource="*",
            )
            for key, translation_key, _up, _down in LAYOUTS[self._motor_count]
        )

    @property
    def has_lumbar_support(self) -> bool:
        return "lumbar" in self._axes

    async def move_head_up(self) -> None:
        await self._move_axis("head", True)

    async def move_head_down(self) -> None:
        await self._move_axis("head", False)

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self._move_axis("back", True)

    async def move_back_down(self) -> None:
        await self._move_axis("back", False)

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._move_axis("feet", True)

    async def move_legs_down(self) -> None:
        await self._move_axis("feet", False)

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self._move_axis("feet", True)

    async def move_feet_down(self) -> None:
        await self._move_axis("feet", False)

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    async def move_lumbar_up(self) -> None:
        await self._move_axis("lumbar", True)

    async def move_lumbar_down(self) -> None:
        await self._move_axis("lumbar", False)

    async def move_lumbar_stop(self) -> None:
        await self.stop_all()

    async def stop_all(self) -> None:
        """The zero word: movement release and the second tap of a running preset."""
        await self._send_release()

    # ------------------------------------------------------- presets/memory
    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 2

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_names(self) -> tuple[str | None, ...]:
        return ("Memory A", "Memory B")

    async def preset_flat(self) -> None:
        await self._send_single(RECALL_FLAT)

    async def preset_zero_g(self) -> None:
        await self._send_single(RECALL_ZERO_G)

    async def preset_memory(self, memory_num: int) -> None:
        if memory_num not in RECALL_MEMORY:
            raise ValueError(f"{self._app.name} has memory slots 1 (A) and 2 (B) only")
        await self._send_single(RECALL_MEMORY[memory_num])

    async def program_memory(self, memory_num: int) -> None:
        if memory_num not in SAVE_MEMORY:
            raise ValueError(f"{self._app.name} has memory slots 1 (A) and 2 (B) only")
        await self._send_single(SAVE_MEMORY[memory_num])

    async def program_flat(self) -> None:
        """Long-press Flat: the app saves this preset like a memory slot."""
        await self._send_single(SAVE_FLAT)

    async def program_zero_g(self) -> None:
        """Long-press ZG: the app saves this preset like a memory slot."""
        await self._send_single(SAVE_ZERO_G)

    # -------------------------------------------------------------- light
    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def light_state_is_assumed(self) -> bool:
        """The app only keeps a local flag; the bed never reports its light."""
        return True

    async def lights_on(self) -> None:
        await self._send_single(LIGHT_ON)

    async def lights_off(self) -> None:
        await self._send_single(LIGHT_OFF)

    # ------------------------------------------------------------ massage
    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        """Every app screen includes the massage page."""
        return True

    def keep_massage_level(self, zone: str, level: int) -> None:
        """Keep a slider for Start, like the app's preference, even if its write fails."""
        if zone not in MASSAGE_BASE or not 0 <= level <= MASSAGE_LEVEL_MAX:
            raise ValueError(f"Invalid massage level {zone}={level}")
        self._levels[zone] = level
        self.forward_controller_state_updates(STATE_LEVEL[zone](level))

    async def set_massage_level(self, zone: str, level: int) -> None:
        """A slider change: send the zone's level word and keep it for Start."""
        self.keep_massage_level(zone, level)
        await self._send_single(MASSAGE_BASE[zone] + level)

    async def massage_start(self) -> None:
        """Start: the current wave, head and foot levels, in that order."""
        for zone in ("wave", "head", "foot"):
            await self._send_single(MASSAGE_BASE[zone] + self._levels[zone])

    async def massage_off(self) -> None:
        """Stop: head then foot level zero; the timer indicator resets locally."""
        await self._send_single(MASSAGE_BASE["head"])
        await self._send_single(MASSAGE_BASE["foot"])
        self.forward_controller_state_updates(STATE_TIMER(None))

    async def set_massage_timer_option(self, option: str) -> None:
        """One of the 10/20/30 minute words the timer button cycles through."""
        if option not in MASSAGE_TIMER:
            raise ValueError(f"Invalid massage timer {option}")
        await self._send_single(MASSAGE_TIMER[option])
        self.forward_controller_state_updates(STATE_TIMER(int(option)))

    @property
    def supports_massage_timer(self) -> bool:
        return True

    @property
    def massage_timer_options(self) -> list[int]:
        return [int(option) for option in MASSAGE_TIMER]

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False  # The timer words are durations; Stop is its own button.

    async def set_massage_timer(self, minutes: int) -> None:
        await self.set_massage_timer_option(str(minutes))

    @property
    def persisted_app_state(self) -> Mapping[str, Any] | None:
        """The app keeps slider levels in its preferences across restarts."""
        return dict(self._levels)

    def restore_persisted_app_state(self, state: Mapping[str, Any]) -> None:
        if set(state) - set(MASSAGE_BASE):
            raise ValueError("Unknown massage preference")
        levels = {zone: state.get(zone, self.default_massage_level) for zone in MASSAGE_BASE}
        if any(type(v) is not int or not 0 <= v <= MASSAGE_LEVEL_MAX for v in levels.values()):
            raise ValueError("Invalid massage level preference")
        self._levels = levels
        self.forward_controller_state_updates(*(STATE_LEVEL[z](v) for z, v in levels.items()))

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        return tuple(
            ControllerNumberSpec(
                key=f"ore_comfort_massage_{zone}",
                translation_key=f"massage_{zone}_intensity",
                state_key=STATE_LEVEL[zone],
                native_min_value=0,
                native_max_value=MASSAGE_LEVEL_MAX,
                native_step=1,
                set_fn=_level_setter(zone),
                card=CARD_MASSAGE,
            )
            for zone in ("head", "foot", "wave")
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        def spec(
            key: str, name: str, icon: str, press: Callable[[OreComfortBedController], Any]
        ) -> ControllerButtonSpec:
            button = ControllerButtonSpec(
                key,
                name,
                lambda ctrl: press(cast(OreComfortBedController, ctrl)),
                icon,
                translation_key=key,
                # Saving overwrites the stored preset, so the card asks first.
                requires_confirmation=key.startswith("ore_comfort_program_"),
                card=CARD_MASSAGE
                if key == START_MASSAGE
                else CARD_PRESET_SAVE
                if key.startswith("ore_comfort_program_")
                else CARD_UTILITY,
            )
            return as_save(button) if key.startswith("ore_comfort_program_") else button

        return (
            spec(
                "ore_comfort_program_flat",
                "Save flat",
                "mdi:content-save",
                lambda c: c.program_flat(),
            ),
            spec(
                "ore_comfort_program_zero_g",
                "Save zero gravity",
                "mdi:content-save",
                lambda c: c.program_zero_g(),
            ),
            spec(
                START_MASSAGE,
                "Start massage",
                "mdi:play",
                lambda c: c.massage_start(),
            ),
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        return {
            "app": self._app.name,
            "app_package": f"{self._app.package} {self._app.version}",
            "layout": _LAYOUT_NAMES[self._motor_count],
        }


class _HoldEnded(Exception):
    """The bed ended the running hold, so its key is not repeated."""


class DynastyBasesController(OreComfortBedController):
    """The Dynasty Bases controls, and the bed message that ends a held movement.

    The Android app (com.ore.Dynasty 1.0.2) and the iPhone app (com.ore.Dynasty-release
    1.0.1) send the same frames. Only the iPhone app subscribes to FFE4, for this message,
    and its controls work without FFE4. The zero release still follows an ended hold.
    """

    needs_status_characteristic: ClassVar[bool] = False

    def __init__(self, coordinator: AdjustableBedCoordinator) -> None:
        super().__init__(coordinator, app=KEESON_VARIANT_DYNASTY_BASES)
        self._bed_ended_hold = False
        self._subscription: tuple[BleakClient, BleakGATTCharacteristic] | None = None

    @property
    def requires_notification_channel(self) -> bool:
        """The bed reports no angles, so angle sensing does not decide this subscription."""
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        """Subscribe to FFE4. The bed works without it, so a refusal is not an error."""
        client = self.client
        if client is None or not client.is_connected or client.services is None:
            return
        if self._subscription is not None and self._subscription[0] is client:
            return
        _write, status = resolve_roles(client.services)
        if status is None:
            return

        def received(_sender: BleakGATTCharacteristic, data: bytearray) -> None:
            if client is not self.client:
                return
            self.forward_raw_notification(KEESON_BASE_NOTIFY_CHAR_UUID, bytes(data))
            if ends_hold(bytes(data)):
                self._bed_ended_hold = True

        try:
            await client.start_notify(status, received)
        except (BleakError, TimeoutError) as err:
            if not client.is_connected:
                raise
            _LOGGER.debug("The bed refused notifications, so it cannot end a hold early: %s", err)
        else:
            self._subscription = client, status

    async def stop_notify(self) -> None:
        subscription, self._subscription = self._subscription, None
        if subscription is not None and subscription[0].is_connected:
            await subscription[0].stop_notify(subscription[1])

    async def _repeat_held(self, word: int, repeat_count: int, repeat_delay_ms: int) -> None:
        characteristic = self._resolve_write_characteristic()
        started = False

        def still_held() -> None:
            nonlocal started
            if not started:
                started, self._bed_ended_hold = True, False
            elif self._bed_ended_hold:
                note_frame_skipped()
                raise _HoldEnded

        with contextlib.suppress(_HoldEnded):
            await self._write_gatt_with_retry(
                KEESON_BASE_WRITE_CHAR_UUID,
                self._frame(word),
                repeat_count=repeat_count,
                repeat_delay_ms=repeat_delay_ms,
                response=self._write_with_response,
                characteristic=characteristic,
                before_write=still_held,
            )


def _axis_command(key: str, up: bool) -> MotorCommandCallable:
    async def command(ctrl: BedController) -> None:
        await cast(OreComfortBedController, ctrl)._move_axis(key, up)

    return command


def _level_setter(zone: str) -> Callable[[BedController, float], Awaitable[None]]:
    async def set_level(ctrl: BedController, value: float) -> None:
        await cast(OreComfortBedController, ctrl).set_massage_level(zone, int(value))

    return set_level
