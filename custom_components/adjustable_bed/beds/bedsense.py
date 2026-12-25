"""BedSense 1.8 (com.fenmenbielei.bedsense), separate from Bedsense Bases.

All wire literals and layout gates come from BedSense 1.8.
Memory flags and massage bars reproduce app indicators, not measured positions.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Final

from bleak.backends.characteristic import BleakGATTCharacteristic
from homeassistant.const import EntityCategory

from ..card import (
    CARD_HIDDEN,
    CARD_MASSAGE,
    CardPlacement,
)
from ..codec import ff_frame as codec
from ..const import CONF_BLE_DEVICE_NAME
from ..controller_state import StateKey
from ..detection import is_mac_like_name
from ..profiles.ff_frame import BEDSENSE, BedSenseProfile, bedsense_layout
from ..state_keys import LIGHT_TIMER_OPTION, MASSAGE_TIMER_MINUTES
from .base import BedController, ProfileExecution
from .builder import BuildContext
from .cancellation import settled
from .catalog_buttons import Kind, catalog_button, unique_buttons
from .entity_specs import (
    ControllerButtonSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    MotorCommandCallable,
    MotorControlSpec,
    PositionNumberSpec,
)

if TYPE_CHECKING:
    from ..coordinator import AdjustableBedCoordinator

CHARACTERISTIC = codec.CHARACTERISTIC_UUID
LAYOUTS = BEDSENSE.layouts
ACTIONS = BEDSENSE.actions
MEMORIES = ("m1", "m2", "tv", "zero_g", "anti_snore")
__all__ = ["CHARACTERISTIC", "BedSenseController", "BedSenseSession", "bedsense_layout"]


def _action(key: str) -> MotorCommandCallable:
    async def run(controller: BedController) -> None:
        target = controller
        if not isinstance(target, BedSenseController):
            raise TypeError("BedSense action requires its controller")
        await target.execute_action(key)

    return run


@dataclass(slots=True)
class BedSenseSession:
    """App indicators shared by this bed's offline and connected controllers."""

    saved: dict[int, bool] = field(default_factory=lambda: dict.fromkeys(range(1, 6), False))
    state: dict[str, object] = field(default_factory=dict)
    timer: int = 0
    counts: dict[str, int] = field(default_factory=lambda: {"head": 0, "foot": 0, "wave": 0})


def _state_key(name: str) -> StateKey[object]:
    """BedSense publishes its mixed-type session state under these names."""
    return StateKey[object](name)


_SENSOR_CARDS: Final[Mapping[str, CardPlacement]] = dict.fromkeys(
    ("head_steps", "foot_steps", "wave_steps"), CARD_MASSAGE
)

# The light timer select's options, each one app button.
_LIGHT_TIMERS: Mapping[str, str] = {
    "10 min": "light_10_min",
    "8 hours": "light_8_h",
    "10 hours": "light_10_h",
}
# The app indicator recorded per light button, as its select option.
_LIGHT_OPTIONS: Mapping[str, str] = {"10 min": "10 min", "8 h": "8 hours", "10 h": "10 hours"}
# The massage timer select's durations, each one app button.
_MASSAGE_TIMERS: Mapping[int, str] = {
    10: "massage_timer_10",
    20: "massage_timer_20",
    30: "massage_timer_30",
}


# Entity names for the app's controls; the profile labels describe the wire actions.
_BUTTON_NAMES = {
    "circulation_back_and_leg": "Back and leg movement loop",
    "circulation_default": "Whole bed movement loop",
    "circulation_head": "Head movement loop",
    "circulation_hip": "Hip movement loop",
    "circulation_legs": "Leg movement loop",
    "circulation_waist": "Waist movement loop",
    "circulation_whole_body": "Whole bed movement loop",
    "clear_anti_snore": "Clear Anti-snore position",
    "clear_m1": "Clear M1 position",
    "clear_m2": "Clear M2 position",
    "clear_tv": "Clear TV position",
    "clear_zero_g": "Clear Zero Gravity position",
    "decline": "Decline",
    "rise": "Rise",
    "leg_relax": "Leg relax",
    "lumbar": "Lumbar",
    "music": "Music",
    "massage_head_up": "Head massage up",
    "massage_head_down": "Head massage down",
    "massage_foot_up": "Foot massage up",
    "massage_foot_down": "Foot massage down",
    "massage_wave_up": "Massage frequency up",
    "massage_wave_down": "Massage frequency down",
}


class BedSenseController(ProfileExecution[BedSenseProfile], BedController):
    """One GATT target, with explicit app-labelled controls for nine layouts."""

    profile: BedSenseProfile = BEDSENSE

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        variant: str = "auto",
        device_name: str | None = None,
        session: BedSenseSession | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.layout = self._select_layout(variant, device_name)
        self._subscribed: list[BleakGATTCharacteristic] = []
        self._session = session if session is not None else BedSenseSession()
        self._saved = self._session.saved
        self._n = 0
        self._state = self._session.state
        self._counts = self._session.counts

    def _select_layout(self, variant: str, device_name: str | None) -> int:
        if variant == "auto":
            if is_mac_like_name(device_name):
                stored = self._coordinator.entry.data.get(CONF_BLE_DEVICE_NAME)
                device_name = stored if isinstance(stored, str) else None
            return bedsense_layout(device_name)
        if variant.startswith("bedsense_") and variant[9:] in {str(i) for i in LAYOUTS}:
            return int(variant[9:])
        raise ValueError(f"Unknown BedSense layout: {variant}")

    def _key(self, suffix: str) -> str:
        return f"{self.profile.key}_{suffix}"

    def _button_name(self, key: str) -> str:
        return _BUTTON_NAMES.get(key) or self.profile.actions[key].label

    @property
    def control_characteristic_uuid(self) -> str:
        return CHARACTERISTIC

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_memory_presets(self) -> bool:
        return True

    @property
    def supports_memory_programming(self) -> bool:
        return True

    @property
    def memory_slot_count(self) -> int:
        return 5

    @property
    def memory_slot_names(self) -> tuple[str, ...]:
        return (
            "M1",
            "M2",
            "TV",
            "Zero gravity",
            "Flat" if self.layout in (6, 8) else "Anti-snore",
        )

    @property
    def memory_slots_recalled_by_presets(self) -> frozenset[int]:
        # TV, Zero Gravity and Anti-Snore (Flat on layouts 6 and 8) recall slots 3 to 5.
        return frozenset({3, 4, 5})

    @property
    def supports_preset_tv(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self.layout not in (6, 8)

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        return ()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return tuple(
            MotorControlSpec(
                axis,
                self._key(axis),
                _action(f"{axis}_up"),
                _action(f"{axis}_down"),
                lambda c: c.stop_all(),
                scheduler_resource="*",
            )
            for axis in self.profile.layouts[self.layout]
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # Memory recall/save and Flat/TV/Zero Gravity/Anti Snore have standard
        # entities; the timer buttons are the massage and light timer selects.
        keys = [
            k
            for k, a in self.profile.actions.items()
            if self.layout in a.variants
            and (
                k.startswith(("circulation_", "clear_", "massage_", "light_"))
                or k in ("lumbar", "music", "leg_relax", "rise", "decline")
            )
            and not k.startswith(("massage_timer_", "light_"))
        ]
        specs: list[ControllerButtonSpec | None] = []
        for key in keys:
            loop = key.startswith("circulation_")
            specs.append(
                catalog_button(
                    self._key(key),
                    self._button_name(key),
                    _action(key),
                    kind=Kind.MASSAGE
                    if key.startswith("massage_")
                    else Kind.LIGHT
                    if key.startswith("light_")
                    # Shortcuts to a position the bed knows, and the loops that raise
                    # and lower a section until Stop. The app has those on its motor page.
                    else Kind.PRESET
                    if loop or key in ("lumbar", "leg_relax", "rise", "decline")
                    else None,
                    scheduler_resource="*",
                    invalidates_position=loop,
                    # Clearing forgets a saved position.
                    requires_confirmation=key.startswith("clear_"),
                    enforce_confirmation=key.startswith("clear_"),
                )
            )
        return unique_buttons(specs)

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return tuple(
            ControllerStateBinarySensorSpec(
                self._key(f"m{i}_saved"),
                self._key(f"m{i}_saved"),
                _state_key(self._key(f"m{i}_saved")),
                "mdi:content-save",
                attribute_keys=(_state_key(self._key("state_source")),),
                entity_registry_enabled_default=False,
            )
            for i in range(1, 6)
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return tuple(
            ControllerStateSensorSpec(
                self._key(key),
                self._key(key),
                _state_key(self._key(key)),
                "mdi:vibrate" if key in _SENSOR_CARDS else "mdi:information-outline",
                attribute_keys=(_state_key(self._key("state_source")),),
                # Step counts only mirror the up/down buttons; the bed takes no level.
                entity_registry_enabled_default=key == "circulation",
                card=_SENSOR_CARDS.get(key, CARD_HIDDEN),
                entity_category=None if key in _SENSOR_CARDS else EntityCategory.DIAGNOSTIC,
            )
            # The timer selects show the massage timer and light duration.
            for key in ("circulation", "head_steps", "foot_steps", "wave_steps")
        )

    def _layout_has(self, key: str) -> bool:
        return self.layout in self.profile.actions[key].variants

    @property
    def auto_enable_massage(self) -> bool:
        # Every layout's app screen has the massage controls, timer included.
        return True

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.massage_timer_options)

    @property
    def massage_timer_options(self) -> list[int]:
        return [m for m, key in _MASSAGE_TIMERS.items() if self._layout_has(key)]

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return self._layout_has("massage_timer_cancel")

    async def set_massage_timer(self, minutes: int) -> None:
        """Choosing the running timer keeps it; the app's button would cancel it."""
        if minutes and minutes not in self.massage_timer_options:
            raise ValueError("Choose a massage timer this bed model offers")
        if minutes and minutes == self._session.timer:
            return
        await self.execute_action(_MASSAGE_TIMERS[minutes] if minutes else "massage_timer_cancel")

    @property
    def supports_light_timer(self) -> bool:
        return bool(self.light_timer_options)

    @property
    def light_timer_options(self) -> list[str]:
        return [option for option, key in _LIGHT_TIMERS.items() if self._layout_has(key)]

    async def set_light_timer(self, timer_option: str) -> None:
        if timer_option not in self.light_timer_options:
            raise ValueError("Choose a light timer this bed model offers")
        await self.execute_action(_LIGHT_TIMERS[timer_option])

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "app_package": "com.fenmenbielei.bedsense",
            "app_version": "1.8 (18)",
            "layout": self.layout,
            "memory_parser_n": self._n,
            "state_semantics": "App indicators; writes are not device acknowledgments",
            **self._state,
        }

    @property
    def persisted_app_state_key(self) -> str:
        return self.profile.key

    @property
    def persisted_app_state(self) -> Mapping[str, object]:
        return {f"m{i}": saved for i, saved in self._saved.items()}

    def restore_persisted_app_state(self, state: Mapping[str, object]) -> None:
        restored: dict[int, bool] = {}
        for i in self._saved:
            value = state.get(f"m{i}", False)
            if not isinstance(value, bool):
                raise ValueError("BedSense saved flags must be boolean")
            restored[i] = value
        self._saved.update(restored)
        self._publish("restored_app_state")

    def _publish(self, source: str) -> None:
        self._state.update({self._key(f"m{i}_saved"): saved for i, saved in self._saved.items()})
        self._state[self._key("state_source")] = source
        light = self._state.get(self._key("light_duration"))
        self.forward_controller_state_updates(
            *(_state_key(name)(value) for name, value in self._state.items()),
            MASSAGE_TIMER_MINUTES(self._session.timer),
            LIGHT_TIMER_OPTION(_LIGHT_OPTIONS.get(light) if isinstance(light, str) else None),
        )

    def _roles(self) -> list[BleakGATTCharacteristic]:
        if self.client is None or not self.client.is_connected:
            raise ConnectionError("BedSense is disconnected")
        roles = [
            c
            for s in self.client.services
            for c in s.characteristics
            if c.uuid.lower() == CHARACTERISTIC
        ]
        if not roles:
            raise ConnectionError("BedSense FFE1 characteristic is missing")
        return roles

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
        *,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        characteristic = self._roles()[-1]

        def publish_write() -> None:
            if on_write is not None:
                on_write()
            self._parse(command, "local_write")

        # Android's default is NO_RESPONSE when that property exists, DEFAULT otherwise.
        await self._write_gatt_with_retry(
            CHARACTERISTIC,
            command,
            cancel_event=cancel_event,
            response="write-without-response" not in characteristic.properties,
            characteristic=characteristic,
            on_write=publish_write,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        client = self.client
        if client is None:
            raise ConnectionError("BedSense is disconnected")
        roles = self._roles()
        if self._subscribed:
            return
        try:
            for characteristic in roles:
                await client.start_notify(characteristic, self._notification)
                self._subscribed.append(characteristic)
            await asyncio.sleep(self.profile.read_delay_ms / 1000)
            for characteristic in roles:
                async with self._ble_lock:
                    data = await client.read_gatt_char(characteristic)
                self._parse(bytes(data), "read")
            # askState's first write follows setup by query_start_ms.
            await asyncio.sleep((self.profile.query_start_ms - self.profile.read_delay_ms) / 1000)
            await self._query_memory(initial_delay=False)
        except BaseException:
            await self.stop_notify()
            raise

    async def stop_notify(self) -> None:
        roles, self._subscribed = self._subscribed, []
        client = self.client
        try:
            if client is not None and client.is_connected:
                for characteristic in roles:
                    await client.stop_notify(characteristic)
        finally:
            self._notify_callback = None

    def on_disconnect(self) -> None:
        self._subscribed = []
        self._n = 0

    def _notification(self, _sender: BleakGATTCharacteristic, data: bytearray) -> None:
        self.forward_raw_notification(CHARACTERISTIC, bytes(data))
        self._parse(bytes(data), "notification")

    def _parse(self, data: bytes, source: str) -> None:
        s = data.hex(" ").upper() + " "
        for rule in self.profile.memory_rules:
            if rule.required_n is not None and rule.required_n != self._n:
                continue
            if not (s == rule.pattern if rule.exact else rule.pattern in s):
                continue
            if any(s == v if rule.excluded_exact else v in s for v in rule.excluded):
                continue
            self._saved[rule.slot] = rule.saved
            if rule.next_n is not None:
                self._n = rule.next_n
            break
        else:
            self._n = 10
        # BedSense routes both sets of tokens to the head bar. Adjustable
        # bed 8.0 has a separate foot bar for the second set.
        second_bar = self.profile.massage_02_bar
        bars = (
            ("01 00", "head", 0),
            ("01 1E", "head", 20),
            ("01 1F", "head", 40),
            ("01 20", "head", 60),
            ("02 00", second_bar, 0),
            ("02 21", second_bar, 20),
            ("02 22", second_bar, 40),
            ("02 23", second_bar, 60),
            ("03 24", "wave", 15),
            ("03 25", "wave", 30),
            ("03 26", "wave", 45),
            ("03 27", "wave", 60),
        )
        for pattern, bar, width in bars:
            if pattern in s:
                self._state[self._key(f"{bar}_bar")] = width
                break
        else:
            if "00 1C" in s:
                for bar in ("head", second_bar, "wave"):
                    self._state[self._key(f"{bar}_bar")] = 0
        # Independent tests in the artifact; a later match takes precedence.
        circulation = (
            ("FF FF FF FF 05 00 00 00 E7 97 4A ", "whole_body"),
            ("FF FF FF FF 05 00 05 00 E4 C7 4A ", "whole_body"),
            ("FF FF FF FF 05 00 05 00 E4 D7 4B ", "hip" if self.layout in (4, 5) else "waist"),
            ("FF FF FF FF 05 00 05 00 E3 86 88 ", "head"),
            ("FF FF FF FF 05 00 05 00 E5 06 8A ", "legs"),
            ("FF FF FF FF 05 00 05 00 E6 46 8B ", "hip" if self.layout in (4, 5) else "waist"),
            ("FF FF FF FF 05 00 05 00 E8 C7 4F ", "back_and_leg"),
        )
        for index, (pattern, value) in enumerate(circulation):
            if pattern in s if index < 3 else pattern == s:
                self._state[self._key("circulation")] = value
        self._publish(source)

    async def _query_memory(
        self,
        *,
        initial_delay: bool = True,
        send: Callable[[bytes], Awaitable[None]] | None = None,
    ) -> None:
        if initial_delay:
            await asyncio.sleep(self.profile.query_start_ms / 1000)
        group = "68" if self.layout in (6, 8) else "7" if self.layout == 7 else "default"
        for index, slot in enumerate((3, 4, 1, 2, 5)):
            if send is None and self._coordinator.cancel_command.is_set():
                return
            if index:
                await asyncio.sleep(self.profile.query_spacing_ms / 1000)
            await (send or self.write_command)(self.profile.actions[f"query_{group}_{slot}"].frame)

    async def execute_action(self, key: str) -> None:
        if key == "refresh_memory":
            await self._query_memory()
            return
        action = self.profile.actions.get(key)
        if action is None or self.layout not in action.variants:
            raise ValueError(f"This bed model does not offer {key}")
        if key.endswith(("_up", "_down")) and not key.startswith("massage_"):
            await self._move_latched(action.frame)
            return
        if key.startswith("massage_timer_"):
            requested = 0 if key.endswith("cancel") else int(key.rsplit("_", 1)[1])
            selected = 0 if requested == self._session.timer else requested
            frame = self.profile.actions[
                f"massage_timer_{selected}" if selected else "massage_timer_cancel"
            ].frame

            def record_timer() -> None:
                self._session.timer = selected
                self._state[self._key("massage_timer")] = selected

            await self.write_command(frame, on_write=record_timer)
            return

        def record_selection() -> None:
            if key.startswith("light_"):
                self._state[self._key("light_duration")] = {
                    "light_10_min": "10 min",
                    "light_8_h": "8 h",
                    "light_10_h": "10 h",
                }[key]
            if key.startswith("massage_"):
                _, zone, direction = key.split("_")
                self._counts[zone] = max(
                    0,
                    min(
                        4 if zone == "wave" else 3,
                        self._counts[zone] + (1 if direction == "up" else -1),
                    ),
                )
                self._state[self._key(f"{zone}_steps")] = self._counts[zone]

        await self.write_command(action.frame, on_write=record_selection)

    async def _move_latched(self, frame: bytes) -> None:
        await self._latched_motion(lambda: self.write_command(frame), self.stop_all)

    async def _latched_motion(
        self,
        start: Callable[[], Awaitable[None]],
        release: Callable[[], Coroutine[object, object, None]],
    ) -> None:
        count, delay = self.motor_pulse_settings()
        try:
            await start()
            try:
                # The HA request sets the hold duration; the protocol sends one start.
                async with asyncio.timeout(self.leased_hold_ms(count * delay) / 1000):
                    await self._coordinator.cancel_command.wait()
            except TimeoutError:
                pass
        finally:
            await settled(release())

    async def stop_all(self) -> None:
        await self.write_command(self.profile.actions["release"].frame, cancel_event=asyncio.Event())

    def validate_memory_recall(self, memory_num: int) -> None:
        super().validate_memory_recall(memory_num)
        if memory_num in (1, 2) and not self._saved[memory_num]:
            raise ValueError("Save this memory position before recalling it")

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        name = "flat" if memory_num == 5 and self.layout in (6, 8) else MEMORIES[memory_num - 1]
        prefix = "recall" if self._saved[memory_num] or name == "flat" else "builtin"
        await self.execute_action(f"{prefix}_{name}")

    async def program_memory(self, memory_num: int) -> None:
        if not 1 <= memory_num <= 5:
            raise ValueError("BedSense has five memory slots")
        name = "flat" if memory_num == 5 and self.layout in (6, 8) else MEMORIES[memory_num - 1]
        await self.execute_action(f"save_{name}")

    async def preset_flat(self) -> None:
        await self.execute_action("recall_flat" if self.layout in (6, 8) else "flat")

    async def preset_tv(self) -> None:
        await self.preset_memory(3)

    async def preset_zero_g(self) -> None:
        await self.preset_memory(4)

    async def preset_anti_snore(self) -> None:
        if not self.supports_preset_anti_snore:
            raise ValueError("This bed model has Flat instead of Anti-snore")
        await self.preset_memory(5)

    async def move_back_up(self) -> None:
        await self.execute_action("back_up")

    async def move_back_down(self) -> None:
        await self.execute_action("back_down")

    async def move_head_up(self) -> None:
        await self.execute_action("head_up")

    async def move_head_down(self) -> None:
        await self.execute_action("head_down")

    async def move_legs_up(self) -> None:
        await self.execute_action("legs_up")

    async def move_legs_down(self) -> None:
        await self.execute_action("legs_down")

    async def move_feet_up(self) -> None:
        raise ValueError("BedSense has no separate feet control")

    async def move_feet_down(self) -> None:
        raise ValueError("BedSense has no separate feet control")

    move_back_stop = stop_all
    move_head_stop = stop_all
    move_legs_stop = stop_all
    move_feet_stop = stop_all


async def build_controller(ctx: BuildContext) -> BedSenseController:
    """Build the controller with the connection-independent app session."""
    from ..app_session import app_session

    return BedSenseController(
        ctx.coordinator,
        variant=ctx.variant or "auto",
        device_name=ctx.live_device_name,
        session=app_session(ctx.coordinator.hass, ctx.coordinator.address, "bedsense", BedSenseSession),
    )
