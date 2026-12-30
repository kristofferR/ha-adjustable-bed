"""Adjustable bed (Lumbar) and the separate Adjustable bed app's shared GATT route."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Literal

from bleak.exc import BleakError

from ..card import (
    CARD_CONTROLLED_SIDE,
    CARD_LIGHTING,
    CARD_MASSAGE,
    CARD_PRESET_SAVE,
    CARD_PRESETS,
    CARD_UTILITY,
    CardPlacement,
    memory_card,
)
from ..codec import okin_5a, okin_nframe
from ..command_scheduler import (
    Delivery,
    command_frames_not_counted,
    copy_context_without_command,
    delivered,
    note_frame_skipped,
)
from ..const import (
    ADJUSTABLE_LUMBAR_VARIANT_OKIN,
    ADJUSTABLE_LUMBAR_VARIANT_STAR,
    BED_TYPE_ADJUSTABLE_BED,
    BED_TYPE_ADJUSTABLE_LUMBAR,
    CONF_BLE_DEVICE_NAME,
    CONF_PRODUCT_TYPE,
)
from ..controller_state import StateKey
from ..detection import is_mac_like_name
from ..errors import BedNotConnectedError, invalid
from ..profiles import adjustable_bed as app
from ..profiles import adjustable_lumbar as lumbar
from ..profiles.okin_nframe import (
    ADJUSTABLE_LUMBAR_KEYS,
    ADJUSTABLE_LUMBAR_PROFILES,
    ADJUSTABLE_LUMBAR_REFRESH_MS,
    ADJUSTABLE_LUMBAR_SAVE_HOLD_MS,
    OkinNFrameProfile,
)
from ..state_keys import (
    MASSAGE_ACTIVE,
    MASSAGE_PATTERN,
    MASSAGE_TIMER_MINUTES,
    UNDER_BED_LIGHTS_ON,
    massage_intensity,
)
from .base import BedController, ProfileExecution
from .builder import BuildContext
from .cancellation import attempt_all, settled
from .catalog_buttons import Kind, as_save, catalog_button, massage_button, save_button
from .entity_specs import (
    ControllerButtonSpec,
    ControllerSelectSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorCommandCallable,
    MotorControlSpec,
)
from .lifecycle import CapabilitySnapshotPolicy, ControllerSession
from .running_position import BOTH_SIDES, RunningPosition, only_releases

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

type Table = lumbar.Table
Branch = Literal["okin", "star"]

NUS_SERVICE: Final = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_WRITE: Final = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_NOTIFY: Final = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
OKIN_SERVICE: Final = "62741523-52f9-8864-b1ab-3b3a8d65950b"
OKIN_WRITE: Final = "62741525-52f9-8864-b1ab-3b3a8d65950b"
OKIN_NOTIFY: Final = "62741625-52f9-8864-b1ab-3b3a8d65950b"
DEVICE_INFO_SERVICE: Final = "0000180a-0000-1000-8000-00805f9b34fb"
MANUFACTURER_CHAR: Final = "00002a29-0000-1000-8000-00805f9b34fb"
STAR_MANUFACTURER: Final = b"STAR"  # Exact, case-sensitive; a trailing NUL fails.

REFRESH_MS: Final = ADJUSTABLE_LUMBAR_REFRESH_MS
RELEASE_STOP_OFFSETS_S: Final = lumbar.RELEASE_STOP_OFFSETS_S
EXTRA_WRITE_S: Final = 0.1  # One-repeat commands write at 0 and +100 ms.
# The save frame starts at once; storage is unverified.
SAVE_HOLD_MS: Final = ADJUSTABLE_LUMBAR_SAVE_HOLD_MS
# Integration guard, not a protocol value: bounds the manufacturer read.
MANUFACTURER_READ_TIMEOUT_S: Final = 5.0
_CAPABILITY_SNAPSHOT_POLICY: Final = CapabilitySnapshotPolicy(
    deferred_reload=True,
    reconcile_on_persistent_link=True,
    refresh_offline_on_snapshot=True,
)

# 35_22_01 frames are Okin 5A key frames: (page, key) for ``codec/okin_5a.py``.
_STAR_KEYS: Final[dict[str, tuple[int, int]]] = {
    "head_up": (0x30, 0x00),
    "head_down": (0x30, 0x01),
    "feet_up": (0x30, 0x02),
    "feet_down": (0x30, 0x03),
    "lumbar_up": (0x30, 0x06),
    "lumbar_down": (0x30, 0x07),
    "stop": (0x30, 0x0F),
    "flat": (0x30, 0x10),
    "anti_snore": (0x30, 0x16),
    "lounge": (0x30, 0x12),
    "incline": (0x30, 0x11),
    "zero_g": (0x30, 0x13),
    "save_anti_snore": (0x30, 0x93),
    "save_lounge": (0x30, 0x91),
    "save_incline": (0x30, 0x92),
    "save_zero_g": (0x30, 0x90),
    "light": (0x30, 0x71),
    "wave_1": (0x30, 0x52),
    "wave_2": (0x30, 0x53),
    "wave_3": (0x30, 0x54),
    "massage_stop": (0x30, 0x6F),
    "massage_up": (0x40, 0x60),
    "massage_down": (0x40, 0x61),
    "massage_on": (0x30, 0x52),  # The voice massage-on entry equals wave 1.
    "voice_stop": (0x30, 0x1F),  # stopVoice, the voice path's pre-STOP.
}
# The massage-page query is written raw, without the table prefix or suffix.
_CHECK_MASSAGE: Final[dict[Table, bytes]] = {
    "25_42_02": bytes.fromhex("0204"),
    "35_22_01": okin_5a.request(0xB0),
    "36_33_04a": bytes.fromhex("0204"),
}

# Controls the app streams while the finger is down, then releases with STOPs.
HELD_CONTROLS: Final = (
    "head_up",
    "head_down",
    "feet_up",
    "feet_down",
    "lumbar_up",
    "lumbar_down",
    "flat",
    "zero_g",
    "lounge",
    "incline",
    "anti_snore",
    "save_zero_g",
    "save_lounge",
    "save_incline",
    "save_anti_snore",
    "light",
    "wave_1",
    "wave_2",
    "wave_3",
    "massage_up",
    "massage_down",
)
_SAVE_LABELS: Final = {
    "save_zero_g": "Save zero gravity",
    "save_lounge": "Save lounge",
    "save_incline": "Save incline",
    "save_anti_snore": "Save anti-snore",
}
_WAVE_LABELS: Final = {"wave_1": "Wave 1", "wave_2": "Wave 2", "wave_3": "Wave 3"}


def control_frame(table: Table, action: str) -> bytes:
    """Return the exact frame the app writes for ``action`` on ``table``."""
    if table == "35_22_01":
        page, key = _STAR_KEYS[action]
        return okin_5a.command(key, page)
    return okin_nframe.frame(ADJUSTABLE_LUMBAR_KEYS[action], 8)


def _motion_frames(*actions: str) -> frozenset[bytes]:
    tables: tuple[Table, ...] = ("25_42_02", "35_22_01")  # 36_33_04a shares the first's words.
    return frozenset(control_frame(table, action) for table in tables for action in actions)


def check_massage_frame(table: Table) -> bytes:
    """Return the raw massage-page query for ``table``."""
    return _CHECK_MASSAGE[table]


def resolve_branch(name: object) -> Branch | None:
    """Apply the app's lowercase prefix rule: ``okin`` first, then ``star``."""
    lowered = name.lower() if isinstance(name, str) else ""
    if lowered.startswith("okin"):
        return "okin"
    if lowered.startswith("star"):
        return "star"
    return None  # The app ships no dedicated table for a "smartbed" name.


def star_table(manufacturer: bytes | None) -> Table:
    """A ``star`` name uses 35_22_01 only for the exact four-byte ``STAR`` reply."""
    return "35_22_01" if manufacturer == STAR_MANUFACTURER else "25_42_02"


def _protocol_name(live: str | None, stored: object) -> str | None:
    """Use the live name unless it is address-like, then the stored raw name."""
    if not is_mac_like_name(live):
        return live
    return stored if isinstance(stored, str) and not is_mac_like_name(stored) else None


def _voice_label(action: str) -> str:
    label = action.removeprefix("voice_").replace("_", " ")
    return label.replace("zero g", "zero gravity").replace("anti snore", "anti-snore").capitalize()


def _action(name: str) -> MotorCommandCallable:
    async def invoke(controller: BedController) -> None:
        target = controller
        if not isinstance(target, _AdjustableAppController):
            raise TypeError("This action requires the Adjustable bed (Lumbar) app profile")
        await target.execute_app_action(name)

    return invoke


class _AdjustableAppController(
    ProfileExecution[OkinNFrameProfile | app.AdjustableAppProfile | None], RunningPosition
):
    """Common controls and the qualified GATT route used by both app profiles."""

    _write_client: BleakClient | None = None
    _before_write: Callable[[], None] | None = None

    position_frames = _motion_frames("flat", "zero_g", "lounge", "incline", "anti_snore")
    motor_frames = _motion_frames(
        "head_up", "head_down", "feet_up", "feet_down", "lumbar_up", "lumbar_down"
    )

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        protocol_variant: str | None = None,
        device_name: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        branch: Branch | None
        if protocol_variant == ADJUSTABLE_LUMBAR_VARIANT_OKIN:
            branch = "okin"
        elif protocol_variant == ADJUSTABLE_LUMBAR_VARIANT_STAR:
            branch = "star"
        else:
            stored = coordinator.entry.data.get(CONF_BLE_DEVICE_NAME)
            branch = resolve_branch(_protocol_name(device_name, stored))
        self._branch = branch
        # Star beds start on 25_42_02; the manufacturer read may upgrade them.
        self._table: Table | None = (
            "36_33_04a" if branch == "okin" else "25_42_02" if branch == "star" else None
        )
        self._manufacturer: bytes | None = None
        self._write_char: BleakGATTCharacteristic | None = None
        self._notify_char: BleakGATTCharacteristic | None = None

    # ------------------------------------------------------------------ profile

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy:
        return _CAPABILITY_SNAPSHOT_POLICY

    @property
    def defer_entity_reconciliation(self) -> bool:
        # Falling back to the long table does not disprove the previous controls.
        return self._branch == "star" and self._manufacturer is None

    @property
    def has_dynamic_buttons(self) -> bool:
        return self._branch == "star"

    @property
    def table(self) -> Table | None:
        return self._table

    # ProfileExecution only reads profile; this controller derives it.
    @property
    def profile(self) -> OkinNFrameProfile | app.AdjustableAppProfile | None:  # ty: ignore[incompatible-property-override]
        """The N-frame table's profile; ``None`` on 35_22_01 or with no table."""
        return ADJUSTABLE_LUMBAR_PROFILES.get(self._table) if self._table else None

    @property
    def control_characteristic_uuid(self) -> str:
        if self._write_char is not None:
            return self._write_char.uuid
        return OKIN_WRITE if self._branch == "okin" else NUS_WRITE

    @property
    def requires_notification_channel(self) -> bool:
        # The app only allows control after notifications are enabled.
        return True

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            "adjustable_lumbar_branch": self._branch,
            "adjustable_lumbar_table": self._table,
            "adjustable_lumbar_manufacturer": (
                self._manufacturer.hex(" ") if self._manufacturer is not None else None
            ),
        }

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        # Every release writes the global STOP, so the axes share one resource.
        specs = (
            MotorControlSpec(
                key=key,
                translation_key=key,
                open_fn=lambda ctrl, key=key: getattr(ctrl, f"move_{key}_up")(),
                close_fn=lambda ctrl, key=key: getattr(ctrl, f"move_{key}_down")(),
                stop_fn=lambda ctrl, key=key: getattr(ctrl, f"move_{key}_stop")(),
                max_angle=max_angle,
            )
            for key, max_angle in (("head", 68), ("feet", 45), ("lumbar", 68))
        )
        return tuple(replace(spec, scheduler_resource="*") for spec in specs)

    def motor_pulse_settings(self) -> tuple[int, int]:
        return self._coordinator.motor_pulse_count, REFRESH_MS

    @property
    def has_lumbar_support(self) -> bool:
        return True

    @property
    def supports_preset_zero_g(self) -> bool:
        return True

    @property
    def supports_preset_anti_snore(self) -> bool:
        return True

    @property
    def supports_preset_lounge(self) -> bool:
        return True

    @property
    def supports_preset_incline(self) -> bool:
        return True

    @property
    def supports_massage(self) -> bool:
        return True

    @property
    def auto_enable_massage(self) -> bool:
        # The app shows its massage page for every table.
        return True

    @property
    def held_control_options(self) -> tuple[str, ...]:
        return HELD_CONTROLS

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        labels = {
            **_SAVE_LABELS,
            **_WAVE_LABELS,
            "massage_on": "Massage on",
            "check_massage": "Refresh massage",
        }
        specs = (
            ControllerButtonSpec(
                f"adjustable_lumbar_{key}",
                label,
                _action(key),
                translation_key=f"adjustable_lumbar_{key}",
                icon="mdi:content-save" if key.startswith("save_") else "mdi:gesture-tap",
                diagnostic=key == "check_massage",
                # Saving overwrites the stored preset, so the card asks first.
                requires_confirmation=key in _SAVE_LABELS,
                card=CARD_MASSAGE
                if key in _WAVE_LABELS or key == "massage_on"
                else CARD_PRESET_SAVE
                if key in _SAVE_LABELS
                else CARD_UTILITY,
            )
            for key, label in labels.items()
        )
        return tuple(
            as_save(spec) if spec.key.removeprefix("adjustable_lumbar_") in _SAVE_LABELS else spec
            for spec in specs
        )

    # --------------------------------------------------------------- transport

    async def async_discover_capabilities(self) -> None:
        """Resolve the app's GATT roles and run its manufacturer read."""
        client = self.client
        if client is None:
            raise ConnectionError("Adjustable bed (Lumbar) is not connected")
        if self._branch is None:
            raise ValueError(
                "The Bluetooth name does not start with OKIN or Star, so the app has no "
                "command table for it; choose the OKIN or Star protocol variant"
            )
        service_uuid, write_uuid, notify_uuid = (
            (OKIN_SERVICE, OKIN_WRITE, OKIN_NOTIFY)
            if self._branch == "okin"
            else (NUS_SERVICE, NUS_WRITE, NUS_NOTIFY)
        )
        services = list(client.services or ())
        # The app takes the first matching service and characteristic.
        primary = next((s for s in services if s.uuid.lower() == service_uuid), None)
        chars = list(primary.characteristics) if primary is not None else []
        write = next((c for c in chars if c.uuid.lower() == write_uuid), None)
        notify = next((c for c in chars if c.uuid.lower() == notify_uuid), None)
        if write is None or notify is None:
            raise ValueError("Adjustable bed (Lumbar) requires its write and notify roles")
        required = "write" if self._branch == "okin" else "write-without-response"
        if required not in write.properties:
            raise ValueError(f"The Adjustable bed (Lumbar) write role lacks '{required}'")
        if not {"notify", "indicate"} & set(notify.properties):
            raise ValueError("The Adjustable bed (Lumbar) notify role cannot notify")
        info = next((s for s in services if s.uuid.lower() == DEVICE_INFO_SERVICE), None)
        if info is None:
            # The app fails before enabling notifications without this service.
            raise ValueError("Adjustable bed (Lumbar) requires the Device Information service")
        manufacturer = next(
            (c for c in info.characteristics if c.uuid.lower() == MANUFACTURER_CHAR), None
        )
        if manufacturer is None and self._branch == "okin":
            raise ValueError("Adjustable bed (Lumbar) requires the manufacturer characteristic")
        self._write_char, self._notify_char = write, notify
        self._manufacturer = None
        if manufacturer is not None:
            try:
                async with asyncio.timeout(MANUFACTURER_READ_TIMEOUT_S):
                    async with self._ble_lock:
                        self._manufacturer = bytes(await client.read_gatt_char(manufacturer))
            except (BleakError, OSError, TimeoutError) as error:
                # An absent reply keeps a star bed on 25_42_02; okin ignores it.
                _LOGGER.debug("Manufacturer read failed: %s", error)
        if self._branch == "star":
            self._table = star_table(self._manufacturer)

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        if self._write_char is None:
            raise ConnectionError("Adjustable bed (Lumbar) write role is not resolved")
        await self._write_gatt_with_retry(
            self._write_char.uuid,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            # 36_33_04a writes with response; both Nordic UART tables without.
            response=self._table == "36_33_04a",
            wall_clock_pacing=True,
            characteristic=self._write_char,
            expected_client=self._write_client,
            before_write=self._before_write,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        client = self.client
        if client is None or self._notify_char is None:
            return
        async with self._ble_lock:
            await client.start_notify(self._notify_char, self._handle_notification)

    async def stop_notify(self) -> None:
        self._notify_callback = None
        client = self.client
        if client is None or not client.is_connected or self._notify_char is None:
            return
        async with self._ble_lock:
            await client.stop_notify(self._notify_char)

    def _handle_notification(self, sender: object, data: bytearray) -> None:
        # Keep the raw reply available for diagnostics on both app profiles.
        if self._notify_char is not None:
            self.forward_raw_notification(self._notify_char.uuid, bytes(data))

    # --------------------------------------------------------------- controls

    def _frame(self, action: str) -> bytes:
        if self._table is None:
            raise ConnectionError("Adjustable bed (Lumbar) command table is not resolved")
        return control_frame(self._table, action)

    async def _release(self, *, interrupt: bool = False) -> None:
        """Send both release STOPs, even after cancellation.

        ``interrupt`` sends the star box's stopVoice right after each. It goes last,
        because STOP is also what sets a recalled position moving there.
        """
        if self._interrupted and not interrupt:
            return
        actions = ("stop", "voice_stop") if interrupt else ("stop",)

        async def release() -> None:
            failure: Exception | None = None
            loop = asyncio.get_running_loop()
            started = loop.time()
            for offset in RELEASE_STOP_OFFSETS_S:
                await asyncio.sleep(max(0, started + offset - loop.time()))
                for action in actions:
                    try:
                        await self.write_command(self._frame(action), cancel_event=asyncio.Event())
                        if action == "voice_stop":
                            self._interrupted_client = self.client
                    except Exception as error:
                        failure = failure or error
            if failure is not None:
                raise failure

        await settled(release())

    async def _move(self, action: str) -> None:
        count, delay = self.motor_pulse_settings()
        try:
            await self.write_command(self._frame(action), repeat_count=count, repeat_delay_ms=delay)
        finally:
            await self._release()

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            raise ValueError(f"'{control}' is not an Adjustable bed (Lumbar) held control")
        if (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, int)
            or not 0 < duration_ms <= 60000
        ):
            raise ValueError("Choose a duration of up to 60 seconds")

    async def hold_control(self, control: str, duration_ms: int) -> None:
        """Stream a control every 100 ms for the hold, then release it."""
        self.validate_hold_control(control, duration_ms)
        deadline = asyncio.timeout(duration_ms / 1000)
        write_timeout = False
        try:
            try:
                async with deadline:
                    try:
                        await self.write_command(
                            self._frame(control),
                            repeat_count=self.timed_move_repeat_count(duration_ms, REFRESH_MS),
                            repeat_delay_ms=REFRESH_MS,
                        )
                    except TimeoutError:
                        write_timeout = True
                        raise
            except TimeoutError:
                if write_timeout or not deadline.expired():
                    raise
        finally:
            await self._release()

    async def tap(self, control: str) -> None:
        """An app tap: the button-down write, then the release STOPs."""
        if control not in self.held_control_options:
            raise ValueError(f"'{control}' is not an Adjustable bed (Lumbar) control")
        try:
            await self.write_command(self._frame(control))
        finally:
            await self._release()

    async def move_head_up(self) -> None:
        await self._move("head_up")

    async def move_head_down(self) -> None:
        await self._move("head_down")

    async def move_head_stop(self) -> None:
        await self.stop_all()

    async def move_back_up(self) -> None:
        await self._move("head_up")

    async def move_back_down(self) -> None:
        await self._move("head_down")

    async def move_back_stop(self) -> None:
        await self.stop_all()

    async def move_feet_up(self) -> None:
        await self._move("feet_up")

    async def move_feet_down(self) -> None:
        await self._move("feet_down")

    async def move_feet_stop(self) -> None:
        await self.stop_all()

    async def move_legs_up(self) -> None:
        await self._move("feet_up")

    async def move_legs_down(self) -> None:
        await self._move("feet_down")

    async def move_legs_stop(self) -> None:
        await self.stop_all()

    async def move_lumbar_up(self) -> None:
        await self._move("lumbar_up")

    async def move_lumbar_down(self) -> None:
        await self._move("lumbar_down")

    async def move_lumbar_stop(self) -> None:
        await self.stop_all()

    async def stop_all(self) -> None:
        """Stop, and end a position the bed runs by itself.

        The app sends stopVoice to the star box for a spoken "stop" and before every
        other spoken command. The other tables get its ordinary STOP, which only lets a
        key go, so a motor key ends the position there.
        """
        if self._table == "35_22_01":
            await self._release(interrupt=not only_releases())
            return
        await self._press_then_stop(
            lambda: self.write_command(self._frame("head_up"), cancel_event=asyncio.Event()),
            self._release,
        )

    async def preset_flat(self) -> None:
        await self.tap("flat")

    async def preset_zero_g(self) -> None:
        await self.tap("zero_g")

    async def preset_lounge(self) -> None:
        await self.tap("lounge")

    async def preset_incline(self) -> None:
        await self.tap("incline")

    async def preset_anti_snore(self) -> None:
        await self.tap("anti_snore")

    async def preset_memory(self, memory_num: int) -> None:
        # M1/M2 table constants have no reachable recall path in the app.
        raise NotImplementedError("The Adjustable bed (Lumbar) app has no numbered memories")

    async def program_memory(self, memory_num: int) -> None:
        raise NotImplementedError(
            "Use the Save Zero Gravity/Lounge/Incline/Anti-Snore buttons instead"
        )

    async def lights_toggle(self) -> None:
        await self.tap("light")

    async def massage_intensity_up(self) -> None:
        await self.tap("massage_up")

    async def massage_intensity_down(self) -> None:
        await self.tap("massage_down")

    async def massage_off(self) -> None:
        """Tap massage stop: its +100 ms repeat is replaced by the release STOPs."""
        try:
            await self.write_command(self._frame("massage_stop"))
        finally:
            await self._release()

    async def massage_on(self) -> None:
        """The voice massage-on action: one pre-STOP, then two writes 100 ms apart."""
        await self.write_command(self._frame("voice_stop"))
        await self.write_command(
            self._frame("massage_on"), repeat_count=2, repeat_delay_ms=int(EXTRA_WRITE_S * 1000)
        )

    async def check_massage(self) -> None:
        """Write the massage page's raw query once."""
        if self._table is None:
            raise ConnectionError("Adjustable bed (Lumbar) command table is not resolved")
        await self.write_command(check_massage_frame(self._table))

    async def execute_app_action(self, action: str) -> None:
        if action in _SAVE_LABELS:
            await self.hold_control(action, SAVE_HOLD_MS)
        elif action in _WAVE_LABELS:
            await self.tap(action)
        elif action == "massage_on":
            await self.massage_on()
        elif action == "check_massage":
            await self.check_massage()
        else:
            raise ValueError(f"Unknown Adjustable bed (Lumbar) action '{action}'")


class AdjustableLumbarController(_AdjustableAppController):
    """Adjustable bed (Lumbar), with independent name layout and table selection."""

    position_frames = _AdjustableAppController.position_frames | lumbar.MEMORY_RECALL_FRAMES
    motor_frames = _AdjustableAppController.motor_frames | frozenset(
        okin_5a.command(key, 0x40) for key in lumbar.VOICE_MOTORS.values()
    )

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        protocol_variant: str | None = None,
        device_name: str | None = None,
        stored_5a: bool = False,
        stored_three_motor: bool = False,
    ) -> None:
        super().__init__(coordinator, protocol_variant=protocol_variant, device_name=device_name)
        name = _protocol_name(device_name, coordinator.entry.data.get(CONF_BLE_DEVICE_NAME))
        self._three_motor_layout = self._branch == "star" and (
            name.lower().startswith(lumbar.THREE_MOTOR_PREFIX) if name else stored_three_motor
        )
        self._stored_5a = stored_5a
        self._before_write = self._require_link
        self._session: ControllerSession | None = None
        self._notification_token: object | None = None
        self._massage_report: lumbar.MassageReport | None = None
        self._white_task: asyncio.Task[None] | None = None

    @property
    def _has_5a(self) -> bool:
        return self._table == "35_22_01" or (self._branch == "star" and self._stored_5a)

    @property
    def _massage_time(self) -> int:
        return self._massage_report.time if self._massage_report else 0

    @property
    def _modern_5a(self) -> bool:
        return self._three_motor_layout and self._has_5a

    def capability_snapshot(self) -> dict[str, bool] | None:
        # The long table is a live fallback until the manufacturer replies.
        if self._branch != "star" or self._write_client is None or self._manufacturer is None:
            return None
        return {
            "star_5a": self._table == "35_22_01",
            "three_motor_layout": self._three_motor_layout,
        }

    async def async_discover_capabilities(self) -> None:
        self._write_client = None
        self._write_char = self._notify_char = None
        self._session = None
        self._notification_token = None
        self._massage_report = None
        self._white_task = None
        self._stored_5a = False
        client = self.client
        await super().async_discover_capabilities()
        if client is None or self.client is not client or not client.is_connected:
            raise BedNotConnectedError
        self._write_client = client

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        await super().async_on_connect(session)
        if self._session is not session or not self._link_current():
            return
        session.persist_capability_snapshot()
        if self._table is None:
            return
        loop = asyncio.get_running_loop()
        started = loop.time()
        for offset, frame in (
            (0.1, lumbar.STATUS_QUERY[self._table]),
            (0.4, check_massage_frame(self._table)),
        ):
            await asyncio.sleep(max(0, started + offset - loop.time()))
            try:
                await self._write_session_frame(frame)
            except BleakError, OSError:
                # A rejected status query must not prevent STOP on a live link.
                self._require_link()

    def _link_current(self) -> bool:
        client = self._write_client
        return (
            client is not None
            and self.client is client
            and client.is_connected
            and (self._session is None or self._session.is_current())
        )

    def _require_link(self) -> None:
        if not self._link_current():
            raise BedNotConnectedError

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = REFRESH_MS,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        self._require_link()
        await super().write_command(command, repeat_count, repeat_delay_ms, cancel_event)

    async def _write_session_frame(self, frame: bytes) -> None:
        self._require_link()
        assert self._write_char is not None
        await self._write_gatt_with_retry(
            self._write_char.uuid,
            frame,
            response=self._table == "36_33_04a",
            characteristic=self._write_char,
            expected_client=self._write_client,
            before_write=self._require_link,
            cancel_event=asyncio.Event(),
            track_command_write=False,
        )

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        client, char = self._write_client, self._notify_char
        if client is None or char is None:
            return
        token = self._notification_token = object()

        def receive(sender: object, data: bytearray) -> None:
            if self._notification_token is token and self._link_current():
                self._handle_notification(sender, data)

        async with self._ble_lock:
            self._require_link()
            await client.start_notify(char, receive)

    def _retire_notifications(self) -> None:
        subscribed = self._notification_token is not None
        self._notification_token = None
        self._white_task = None
        self._massage_report = None
        if subscribed and self._table == "35_22_01":
            self.forward_controller_state_updates(
                MASSAGE_ACTIVE(None),
                MASSAGE_PATTERN(None),
                MASSAGE_TIMER_MINUTES(None),
                massage_intensity("all")(None),
                massage_intensity("head")(None),
                massage_intensity("foot")(None),
            )

    def on_disconnect(self) -> None:
        self._retire_notifications()
        self._write_client = None
        super().on_disconnect()

    async def stop_notify(self) -> None:
        self._retire_notifications()
        if self._link_current():
            await super().stop_notify()

    def _handle_notification(self, sender: object, data: bytearray) -> None:
        super()._handle_notification(sender, data)
        if self._table != "35_22_01":
            return
        if (report := lumbar.parse_massage_report(bytes(data))) is None:
            return
        self._massage_report = report
        self.forward_controller_state_updates(
            MASSAGE_ACTIVE(report.time > 0),
            MASSAGE_PATTERN(report.wave),
            MASSAGE_TIMER_MINUTES(
                lumbar.MASSAGE_TIMERS[report.time - 1] if 1 <= report.time <= 3 else None
            ),
            massage_intensity("all")(max(report.head, report.foot)),
            massage_intensity("head")(report.head),
            massage_intensity("foot")(report.foot),
        )
        if report.light == 1 and self._white_task is None and self._notification_token is not None:
            self._white_task = self._coordinator.hass.async_create_task(
                self._select_white_light(self._notification_token),
                "adjustable_lumbar_white_light",
                eager_start=False,
            )

    async def _select_white_light(self, token: object) -> None:
        def current() -> bool:
            return self._notification_token is token and self._link_current()

        async def select_white(controller: BedController) -> bool:
            if controller is not self or not current():
                return False
            await self._write_session_frame(self._frame("white_light"))
            return True

        async def refresh(controller: BedController) -> None:
            if controller is self and current():
                # A reply to this query may request white again.
                self._white_task = None
                await self._write_session_frame(check_massage_frame("35_22_01"))

        execute_query = self._coordinator.async_execute_controller_query
        try:
            if not current() or not await execute_query(
                select_white,
                skip_disconnect=True,
                run_if=current,
                preserve_idle_deadline=True,
            ):
                return
            # The delay belongs to this subscription and does not hold the command lane.
            await asyncio.sleep(0.3)
            if current():
                await execute_query(
                    refresh,
                    skip_disconnect=True,
                    run_if=current,
                    preserve_idle_deadline=True,
                )
        except BleakError, ConnectionError, TimeoutError:
            _LOGGER.debug("Automatic white light could not finish on this connection")
        finally:
            if self._white_task is asyncio.current_task():
                self._white_task = None

    def _frame(self, action: str) -> bytes:
        if self._table and (frame := lumbar.layout_frame(self._table, action)) is not None:
            return frame
        return super()._frame(action)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        if not self._three_motor_layout:
            return HELD_CONTROLS
        steps = lumbar.MASSAGE_STEP_KEYS if self._has_5a else lumbar.MASSAGE_STEP_KEYS[::2]
        return (*HELD_CONTROLS, "memory_1", "memory_2", *steps)

    @property
    def held_control_options_require_live(self) -> bool:
        return self._three_motor_layout

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        super().validate_hold_control(control, duration_ms)
        if control in ("head_massage_down", "foot_massage_down"):
            self._require_massage_feedback()

    async def hold_control(self, control: str, duration_ms: int) -> None:
        await super().hold_control(control, duration_ms)
        if control in lumbar.MASSAGE_STEP_KEYS:
            await self.check_massage()

    @property
    def supports_memory_presets(self) -> bool:
        return self._three_motor_layout

    @property
    def memory_slot_count(self) -> int:
        return 2 if self._three_motor_layout else 0

    @property
    def supports_memory_programming(self) -> bool:
        return self._modern_5a

    def command_capabilities_require_live(self, action: str) -> bool:
        return action == "memory_save" and self._three_motor_layout

    @property
    def command_capability_session(self) -> ControllerSession | None:
        if self._table == "35_22_01" and self._three_motor_layout and self._link_current():
            return self._session
        return None

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset((1, 2)) if self._modern_5a else frozenset()

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    async def preset_memory(self, memory_num: int) -> None:
        self.validate_memory_recall(memory_num)
        await self.tap(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if self._table != "35_22_01" or not self._three_motor_layout or memory_num not in (1, 2):
            raise invalid("option_unavailable")
        await self._tap_frame(f"save_memory_{memory_num}")

    @property
    def supports_discrete_light_control(self) -> bool:
        return self._modern_5a

    @property
    def sequential_stop_on_current_link(self) -> bool:
        # Finish an admitted STOP before the pair hands its link to the other side.
        return True

    @property
    def uses_assumed_light_entity(self) -> bool:
        return True

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return True

    async def lights_on(self) -> None:
        await self._set_light(True)

    async def lights_off(self) -> None:
        await self._set_light(False)

    async def _set_light(self, on: bool) -> None:
        if not self._modern_5a:
            raise invalid("option_unavailable")
        await self._voice_finite("light_on" if on else "light_off")

    @property
    def supports_massage_timer(self) -> bool:
        return self._modern_5a

    @property
    def massage_timer_options(self) -> list[int]:
        return list(lumbar.MASSAGE_TIMERS) if self._modern_5a else []

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return ("massage_timer",) if not self._massage_time else ()

    def _require_massage_feedback(self) -> None:
        if not self._modern_5a or not self._massage_time or not self._link_current():
            raise invalid("option_unavailable")

    async def set_massage_timer(self, minutes: int) -> None:
        self._require_massage_feedback()
        if minutes not in lumbar.MASSAGE_TIMERS:
            raise invalid("option_unavailable")
        await self.write_command(lumbar.massage_timer_frame(minutes))

    async def _tap_frame(self, action: str, *, refresh: bool = False, repeats: int = 1) -> None:
        frame = self._frame(action)
        stopped = self._massage_report if action == "massage_stop" else None

        def settle(result: Delivery) -> None:
            # A report received during the tap supersedes the timer we stopped.
            if (
                stopped is not None
                and self._massage_report is stopped
                and result is not Delivery.NONE
            ):
                self._massage_report = None
                self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(None))

        try:
            with delivered(settle):
                await self.write_command(frame, repeat_count=repeats)
        finally:
            await self._release()
        if refresh:
            await self.check_massage()

    async def massage_on(self) -> None:
        if self._three_motor_layout:
            await self._tap_frame("massage_on", refresh=True, repeats=2)
        else:
            await self._voice_finite("massage_on")

    async def massage_off(self) -> None:
        if self._modern_5a and self._massage_time:
            await self._tap_frame("massage_stop", refresh=True, repeats=2)
        elif self._three_motor_layout:
            # The voice off works before the page receives its first status reply.
            await self._voice_finite("massage_stop")
        else:
            await super().massage_off()

    async def _voice_finite(self, action: str) -> None:
        frame = self._frame(action)
        # Preparing the receiver must not count as delivering the requested action.
        with command_frames_not_counted():
            await self.write_command(self._frame("voice_stop"))
        await self.write_command(frame, repeat_count=2, repeat_delay_ms=REFRESH_MS)

    async def _voice_move(self, action: str) -> None:
        if self._table != "35_22_01":
            raise invalid("option_unavailable")
        count = min(self._coordinator.motor_pulse_count, 10)
        try:
            await self.write_command(self._frame("voice_stop"))
            await self.write_command(self._frame(action))
            # A spoken 5A motor command latches. Give it a bounded pulse.
            try:
                await asyncio.wait_for(self._coordinator.cancel_command.wait(), count / 10)
            except TimeoutError:
                pass
        finally:
            await self._release(interrupt=True)

    @property
    def _voice_controls(self) -> tuple[str, ...]:
        if self._has_5a:
            return tuple(lumbar.VOICE_MOTORS)
        if self._three_motor_layout:
            # This table cannot unlock the touch decrease controls.
            return ("voice_head_massage_down", "voice_foot_massage_down")
        return ()

    @property
    def _voice_buttons(self) -> tuple[ControllerButtonSpec, ...]:
        return tuple(
            ControllerButtonSpec(
                f"adjustable_lumbar_{action}",
                _voice_label(action),
                _action(action),
                translation_key="adjustable_bed_speech",
                translation_placeholders={"action": f"Voice: {_voice_label(action)}"},
                diagnostic=True,
                requires_live_connection=True,
                invalidates_position=action in lumbar.VOICE_MOTORS,
                card=CARD_UTILITY,
            )
            for action in self._voice_controls
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._has_5a:
            return ()
        return tuple(
            ControllerStateSensorSpec(
                key, key, state, "mdi:vibrate", entity_registry_enabled_default=True
            )
            for key, state in (
                ("massage_intensity", massage_intensity("all")),
                ("massage_head_intensity", massage_intensity("head")),
                ("massage_foot_intensity", massage_intensity("foot")),
                ("adjustable_lumbar_massage_wave", MASSAGE_PATTERN),
            )
        )

    def controller_button_available(self, key: str) -> bool:
        action = key.removeprefix("adjustable_lumbar_")
        if action in (
            "head_massage_down",
            "foot_massage_down",
            "next_massage_mode",
            "next_massage_timer",
        ):
            return self._modern_5a and self._link_current() and self._massage_time > 0
        return super().controller_button_available(key)

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        specs = list(super().controller_button_specs)
        specs.extend(self._voice_buttons)
        if self._three_motor_layout:
            specs.extend(
                massage_button(f"adjustable_lumbar_{action}", label, _action(action))
                for action, label in (
                    ("head_massage_up", "Increase head massage"),
                    ("foot_massage_up", "Increase foot massage"),
                )
            )
        if self._modern_5a:
            specs.extend(
                massage_button(f"adjustable_lumbar_{action}", label, _action(action))
                for action, label in (
                    ("head_massage_down", "Decrease head massage"),
                    ("foot_massage_down", "Decrease foot massage"),
                    ("next_massage_mode", "Next massage mode"),
                    ("next_massage_timer", "Next massage timer"),
                )
            )
            specs.extend(
                replace(
                    save_button(
                        f"program_memory_{slot}",
                        f"Save to memory {slot}",
                        lambda ctrl, slot=slot: ctrl.program_memory(slot),
                        confirmed_press_fn=lambda ctrl, slot=slot: ctrl.program_memory_confirmed(
                            slot
                        ),
                        enforce_confirmation=True,
                    ),
                    card=memory_card(slot, save=True),
                )
                for slot in (1, 2)
            )
            specs.append(
                ControllerButtonSpec(
                    "adjustable_lumbar_reset_memories",
                    "Initialize memory positions",
                    _action("reset_memories"),
                    config=True,
                    requires_confirmation=True,
                    enforce_confirmation=True,
                )
            )
            for action, label in (
                ("light_up", "Increase light brightness"),
                ("light_down", "Decrease light brightness"),
            ):
                spec = catalog_button(
                    f"adjustable_lumbar_{action}",
                    label,
                    _action(action),
                    kind=Kind.LIGHT,
                )
                assert spec is not None
                specs.append(spec)
        return tuple(specs)

    async def execute_app_action(self, action: str) -> None:
        if action in lumbar.VOICE_MOTORS:
            await self._voice_move(action)
        elif action in self._voice_controls:
            await self._voice_finite(action.removeprefix("voice_"))
        elif action in ("reset_memories", "light_up", "light_down"):
            if not self._modern_5a:
                raise invalid("option_unavailable")
            await self._voice_finite(action)
        elif action in (*lumbar.MASSAGE_STEP_KEYS, "next_massage_mode", "next_massage_timer"):
            if action not in ("head_massage_up", "foot_massage_up"):
                self._require_massage_feedback()
            elif not self._three_motor_layout:
                raise invalid("option_unavailable")
            if action == "next_massage_timer":
                try:
                    next_index = self._massage_time if self._massage_time < 3 else 0
                    await self.set_massage_timer(lumbar.MASSAGE_TIMERS[next_index])
                finally:
                    await self._release()
                await self.check_massage()
            else:
                await self._tap_frame(action, refresh=True)
        else:
            await super().execute_app_action(action)


SIDE: Final = StateKey[str | None]("adjustable_bed_side")
HEAD_INTENSITY: Final = StateKey[int | None]("adjustable_bed_head_intensity")
FOOT_INTENSITY: Final = StateKey[int | None]("adjustable_bed_foot_intensity")
INTENSITY: Final = StateKey[int | None]("adjustable_bed_intensity")
_SAVE_NUMBERED: Final = ("save_memory_1", "save_memory_2")
_NUMBERED_SAVE_VOICE: Final = (*_SAVE_NUMBERED, "save_lounge", "save_incline", "save_zero_g")
_NUMBERED: Final = ("memory_1", "memory_2")
_HEAD_FEET: Final = ("head_feet_up", "head_feet_down")
_ZONE_MASSAGE: Final = (
    "massage_head_up",
    "massage_head_down",
    "massage_foot_up",
    "massage_foot_down",
)
_MASSAGE_HOLD: Final = (*_ZONE_MASSAGE, "massage_up", "massage_down", "wave_1", "wave_2", "wave_3")
_MASSAGE_RELEASE: Final = (*_MASSAGE_HOLD, "massage_on", "massage_stop", "wave_step", "timer_cycle")
_NAMED_SAVES: Final = ("save_anti_snore", "save_incline", "save_lounge", "save_zero_g")


class _WhiteRequestSuperseded(Exception):
    """A newer report or an ended session withdrew a pending correction."""


@dataclass(frozen=True)
class _WhiteRequest:
    side: int | None
    stop_epoch: int
    cancel_counter: int


class AdjustableBedAppController(_AdjustableAppController):
    """A single receiver, with side-qualified keys on the split layout."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        protocol_variant: str | None = None,
        device_name: str | None = None,
        snapshot: object = None,
    ) -> None:
        variant = {
            "adjustable_bed_okin": ADJUSTABLE_LUMBAR_VARIANT_OKIN,
            "adjustable_bed_star": ADJUSTABLE_LUMBAR_VARIANT_STAR,
            "adjustable_bed_star_5a": ADJUSTABLE_LUMBAR_VARIANT_STAR,
        }.get(protocol_variant or "", protocol_variant)
        super().__init__(coordinator, protocol_variant=variant, device_name=device_name)
        self._fixed_star = protocol_variant == "adjustable_bed_star_5a"
        if self._fixed_star or (self._branch == "star" and snapshot is True):
            self._table = "35_22_01"
        name = _protocol_name(device_name, coordinator.entry.data.get(CONF_BLE_DEVICE_NAME))
        self.layout: app.Layout = (
            app.layout_for_name(name, coordinator.entry.data.get(CONF_PRODUCT_TYPE))
            if self._branch == "star"
            else "legacy"
        )
        self._session: ControllerSession | None = None
        self._timer_minutes: int | None = None
        self._white_request: _WhiteRequest | None = None
        self._white_seen: set[int | None] = set()
        self._white_task: asyncio.Task[object] | None = None

    @property
    def profile(self) -> app.AdjustableAppProfile | None:
        return app.PROFILES.get(self._table) if self._table else None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            **{
                key.replace("adjustable_lumbar", "adjustable_bed"): value
                for key, value in super().protocol_diagnostics.items()
            },
            "adjustable_bed_layout": self.layout,
        }

    @property
    def defer_entity_reconciliation(self) -> bool:
        return not self._fixed_star and super().defer_entity_reconciliation

    def capability_snapshot(self) -> dict[str, bool] | None:
        if self._branch != "star" or self._write_char is None or self._manufacturer is None:
            return None
        # An explicit 5A choice must not change what Auto observed.
        return {"star_table": star_table(self._manufacturer) == "35_22_01"}

    async def async_discover_capabilities(self) -> None:
        await super().async_discover_capabilities()
        if self._fixed_star:
            self._table = "35_22_01"

    @property
    def _short(self) -> bool:
        return self.table == "35_22_01"

    @property
    def _split(self) -> bool:
        return self._short and self.layout == "split"

    @property
    def _shared_massage(self) -> bool:
        return self.layout in ("massage", "split")

    @property
    def memory_confirmation_target(self) -> str:
        selection = self._coordinator.controller_state.get(SIDE)
        # After a timed-out read the offline table is provisional. Retain a
        # known selection for reconnect, then require the live table to match.
        if self._split or (
            self.layout == "split" and selection is not None
            and self._manufacturer is None and not self._coordinator.is_connected
        ):
            return "right" if selection == "Right" else "left"
        return "unsided"

    @property
    def _selected_side(self) -> int | None:
        return app.SIDES[self.memory_confirmation_target] if self._split else None

    def _session_is_current(self, session: ControllerSession | None) -> bool:
        return session is not None and self._session is session and session.is_current()

    def pending_motor_resource(self, motor: str) -> str | None:
        # A split head can be missing from the offline table after a read timeout.
        if motor == "head" and self.layout == "split" and not self._fixed_star:
            return "*"
        return None

    def command_capabilities_require_live(self, action: str) -> bool:
        # Numbered presets can be recalled on either table, but saving needs 5A.
        return action == "memory_save" and self._shared_massage and not self._fixed_star

    @property
    def command_capability_session(self) -> object | None:
        session = self._session
        return session if self._session_is_current(session) else None

    def _frame(self, action: str) -> bytes:
        profile = self.profile
        if profile is None:
            raise BedNotConnectedError()
        if action not in profile.frames:
            raise self.not_supported(action.replace("_", " "))
        return profile.frame(action, self._selected_side)

    def _frame_side(self, frame: bytes) -> int:
        if self._split and len(frame) == 8 and frame[:3] == b"\x5a\x01\x04":
            return frame[6] - 1
        return BOTH_SIDES

    def _normal_key(self, frame: bytes) -> bytes:
        if self._split and len(frame) == 8 and frame[:3] == b"\x5a\x01\x04":
            return b"\x5a\x01\x03" + frame[3:6] + frame[7:]
        return frame

    def _starts_position(self, frame: bytes) -> bool:
        normal = self._normal_key(frame)
        if super()._starts_position(normal):
            return True
        if self._short and len(normal) == 7 and normal[:4] == b"\x5a\x01\x03\x10":
            return normal[5] in (0x1A, 0x1B) or (
                normal[4] == 0x40 and normal[5] in (0x10, 0x11, 0x12, 0x13, 0x16)
            )
        return any(self.profile and normal == self.profile.frames.get(key) for key in _NUMBERED)

    def _supersedes_position(self, frame: bytes) -> bool:
        normal = self._normal_key(frame)
        if super()._supersedes_position(normal):
            return True
        return self._short and (
            (
                len(normal) == 7
                and normal[:5] == b"\x5a\x01\x03\x10\x40"
                and normal[5] in (0, 1, 2, 3, 6, 7)
            )
            or frame in (app.all_motion(False), app.all_motion(True))
            or normal in (self.profile.frames[key] for key in _HEAD_FEET if self.profile)
        )

    async def _write(
        self,
        client: BleakClient | None,
        frame: bytes,
        *,
        repeat: int = 1,
        release: bool = False,
        query: bool = False,
        on_submit: Callable[[], None] | None = None,
        before_write: Callable[[], None] | None = None,
    ) -> None:
        char = self._write_char
        if char is None or client is None or self.client is not client:
            raise BedNotConnectedError()
        session = self._session

        def admit() -> None:
            if session is not None and (self._session is not session or not session.is_current()):
                raise BedNotConnectedError()
            if before_write is not None:
                before_write()

        await self._write_gatt_with_retry(
            char.uuid,
            frame,
            characteristic=char,
            expected_client=client,
            repeat_count=repeat,
            repeat_delay_ms=REFRESH_MS,
            cancel_event=asyncio.Event() if release else None,
            response=self.table == "36_33_04a",
            wall_clock_pacing=True,
            settle_write=True,
            track_command_write=not query,
            on_submit=on_submit,
            before_write=admit,
        )

    def _release_link(self, client: BleakClient | None) -> Callable[[], bool]:
        session = self._session

        def is_current() -> bool:
            return (
                client is not None
                and self.client is client
                and client.is_connected
                and self._session is session
                and (session is None or session.is_current())
            )

        return is_current

    async def _stops(
        self,
        client: BleakClient | None,
        *,
        count: int,
        interrupt: bytes | None = None,
    ) -> None:
        stop = self._frame("stop")

        async def ordinary() -> None:
            await self._write(client, stop, repeat=count, release=True)

        async def voice_stop() -> None:
            assert interrupt is not None
            await self._write(client, interrupt, release=True)
            self._interrupted_client = client

        steps = (ordinary, voice_stop) if interrupt is not None else (ordinary,)
        await settled(attempt_all(steps, link_is_current=self._release_link(client)))

    async def _release(self, *, interrupt: bool = False) -> None:
        if self._interrupted and not interrupt:
            return
        client = self.client
        if not interrupt:
            await self._stops(client, count=3 if self.layout == "split" else 2)
            return

        voice_stop = self._frame("voice_stop")
        loop = asyncio.get_running_loop()
        next_stop = loop.time() + REFRESH_MS / 1000
        link_is_current = self._release_link(client)

        async def first() -> None:
            await self._stops(client, count=1, interrupt=voice_stop)

        async def second() -> None:
            await asyncio.sleep(max(0, next_stop - loop.time()))
            if not link_is_current():
                raise BedNotConnectedError()
            await first()

        # Interrupt after each key release, so a lost first release cannot
        # turn the final write into an unopposed preset start.
        await settled(attempt_all((first, second), link_is_current=link_is_current))

    async def _gesture(
        self,
        action: str,
        *,
        count: int = 1,
        duration_ms: int | None = None,
        fixed_side: int | None = None,
        frame: bytes | None = None,
        before_write: Callable[[], None] | None = None,
        submitted_action: Callable[[], None] | None = None,
    ) -> None:
        client = self.client
        target = (
            frame
            if frame is not None
            else (
                self.profile.frame(action, fixed_side)
                if fixed_side is not None and self.profile
                else self._frame(action)
            )
        )
        started = False

        def submitted() -> None:
            nonlocal started
            started = True
            if submitted_action is not None:
                submitted_action()

        async def press() -> None:
            await self._write(
                client, target, repeat=count, on_submit=submitted, before_write=before_write,
            )

        massage = action in _MASSAGE_RELEASE
        try:
            if duration_ms is None:
                await press()
            else:
                count = (duration_ms + REFRESH_MS - 1) // REFRESH_MS
                timeout = asyncio.timeout(duration_ms / 1000)
                try:
                    async with timeout:
                        await press()
                        await self._coordinator.cancel_command.wait()
                except TimeoutError:
                    if not timeout.expired():
                        raise
        finally:
            if started:
                await self._stops(client, count=3 if self.layout == "split" and not massage else 2)
        if started and massage and self._shared_massage:
            await self._write(client, self._frame("check_massage"), query=True)

    async def _move(self, action: str) -> None:
        if action.startswith("head_") and self.layout == "split" and not self._short:
            raise self.not_supported("split head movement")
        if action.startswith("lumbar_") and not self.has_lumbar_support:
            raise self.not_supported("lumbar movement")
        count, _ = self.motor_pulse_settings()
        if self._short and action.startswith("lumbar_"):
            await self._voice_move(f"voice_{action}", count * REFRESH_MS)
        else:
            await self._gesture(action, count=count)

    def motor_pulse_settings(self) -> tuple[int, int]:
        count = self._coordinator.motor_pulse_count
        if ceiling_ms := self.leased_hold_ms(0):
            count = self.timed_move_repeat_count(ceiling_ms, REFRESH_MS)
        return count, REFRESH_MS

    def validate_hold_control(self, control: str, duration_ms: int) -> None:
        if control not in self.held_control_options:
            if control in _NAMED_SAVES:
                raise invalid("button_confirmation_required")
            raise self.not_supported(control.replace("_", " "))
        if (
            isinstance(duration_ms, bool)
            or not isinstance(duration_ms, int)
            or not 0 < duration_ms <= 60000
        ):
            raise invalid("hold_lease_duration", min=1, max=60000)

    @property
    def held_control_options(self) -> tuple[str, ...]:
        excluded = set(_NAMED_SAVES)
        if self.layout != "legacy":
            excluded.update(("lumbar_up", "lumbar_down", "massage_up", "massage_down"))
        if self.layout == "split" and not self._short:
            excluded.update(("head_up", "head_down"))
        if not self._shared_massage and self.layout != "legacy":
            excluded.update(("lounge", "incline", "wave_1", "wave_2", "wave_3"))
        return (
            *(key for key in HELD_CONTROLS if key not in excluded),
            *(_NUMBERED if self.supports_memory_presets else ()),
            *(_HEAD_FEET + _ZONE_MASSAGE if self._short and self._shared_massage else ()),
        )

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if self._short and control.startswith("lumbar_"):
            await self._voice_move(f"voice_{control}", duration_ms)
            return
        await self._gesture(control, duration_ms=duration_ms)

    async def tap(self, control: str) -> None:
        if control in ("lounge", "incline") and not self.supports_preset_lounge:
            raise self.not_supported("this preset")
        if control in ("massage_up", "massage_down") and self.layout != "legacy":
            raise self.not_supported("overall massage intensity")
        await self._gesture(control)

    async def _voice_move(
        self,
        action: str,
        duration_ms: int,
        *,
        frame: bytes | None = None,
        repeat: int = 1,
        fixed_side: int | None = None,
    ) -> None:
        client = self.client
        stop = self._frame("voice_stop")
        profile = self.profile
        assert profile is not None
        release = stop if fixed_side is None else profile.frame("voice_stop", fixed_side)
        movement = frame or self._frame(action if self._short else action.removeprefix("voice_"))
        started = False

        def submitted() -> None:
            nonlocal started
            started = True

        try:
            await self._write(client, stop)
            if not self._short:
                repeat = self.timed_move_repeat_count(duration_ms, REFRESH_MS)
            await self._write(client, movement, repeat=repeat, on_submit=submitted)
            if self._short and started:
                try:
                    await asyncio.wait_for(
                        self._coordinator.cancel_command.wait(),
                        min(duration_ms, self.leased_hold_ms(duration_ms)) / 1000,
                    )
                except TimeoutError:
                    pass
        finally:
            if started:
                await self._stops(client, count=2, interrupt=release if self._short else None)

    async def _voice_press(
        self, frame: bytes, *, on_submit: Callable[[], None] | None = None
    ) -> None:
        client = self.client
        await self._write(client, self._frame("voice_stop"))
        await self._write(client, frame, repeat=2, on_submit=on_submit)

    @property
    def sequential_stop_on_current_link(self) -> bool:
        return True

    async def stop_all(self) -> None:
        if self._short and self._split and not only_releases():
            # The ordinary release is global. A pressed Stop also interrupts
            # a running preset on either side.
            client = self.client
            profile = self.profile
            assert profile is not None

            link_is_current = self._release_link(client)

            async def stop() -> None:
                await self._stops(client, count=3)

            async def interrupt() -> None:
                steps = (
                    lambda side=side: self._write(
                        client,
                        profile.frame("voice_stop", side),
                        release=True,
                    )
                    for side in app.SIDES.values()
                )
                await attempt_all(steps, link_is_current=link_is_current)
                self._interrupted_client = client

            await settled(attempt_all((stop, interrupt), link_is_current=link_is_current))
        elif self.layout == "split" and not self._short:
            # The long table has a shared foot key even when its split head
            # keys are absent. A pressed STOP can interrupt a running preset.
            client = self.client
            await self._press_then_stop(
                lambda: self._write(client, self._frame("feet_up"), release=True),
                lambda: self._stops(client, count=3),
            )
        else:
            await super().stop_all()

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        base = super().motor_control_specs
        if self.layout == "legacy":
            return base
        specs = tuple(spec for spec in base if spec.key != "lumbar")
        if self.layout == "split":
            specs = tuple(spec for spec in specs if spec.key != "head" or self._short)
        return specs

    @property
    def has_lumbar_support(self) -> bool:
        return self.layout == "legacy"

    @property
    def supports_preset_lounge(self) -> bool:
        return self.layout == "legacy" or self._shared_massage

    @property
    def supports_preset_incline(self) -> bool:
        return self.supports_preset_lounge

    @property
    def supports_memory_presets(self) -> bool:
        return self._shared_massage

    @property
    def memory_slot_count(self) -> int:
        return 2 if self.supports_memory_presets else 0

    @property
    def supports_memory_programming(self) -> bool:
        return self.supports_memory_presets and self._short

    @property
    def memory_programming_requires_confirmation(self) -> bool:
        return True

    @property
    def memory_slots_programmed_by_presets(self) -> frozenset[int]:
        return frozenset((1, 2)) if self.supports_memory_programming else frozenset()

    async def preset_memory(self, memory_num: int) -> None:
        if not self.supports_memory_presets or memory_num not in (1, 2):
            raise self.not_supported("memory position")
        await self._gesture(f"memory_{memory_num}")

    async def program_memory(self, memory_num: int) -> None:
        raise invalid("button_confirmation_required")

    async def program_memory_confirmed(self, memory_num: int) -> None:
        if not self.supports_memory_programming or memory_num not in (1, 2):
            raise self.not_supported("saving memory positions")
        await self._save(f"save_memory_{memory_num}")

    async def _save(self, action: str) -> None:
        if action == "save_anti_snore" and self.layout == "split":
            raise self.not_supported("saving anti-snore")
        if action in ("save_incline", "save_lounge") and not self.supports_preset_lounge:
            raise self.not_supported("saving this preset")
        await self._gesture(action, duration_ms=SAVE_HOLD_MS)

    @property
    def supports_massage(self) -> bool:
        return self.layout == "legacy" or self._shared_massage

    @property
    def auto_enable_massage(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_off_control(self) -> bool:
        return self.supports_massage

    @property
    def supports_massage_intensity_step_control(self) -> bool:
        return self.layout == "legacy"

    @property
    def supports_head_massage_intensity_step_control(self) -> bool:
        return self._short and self._shared_massage

    @property
    def supports_foot_massage_intensity_step_control(self) -> bool:
        return self.supports_head_massage_intensity_step_control

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self._shared_massage

    async def massage_head_up(self) -> None:
        if not self.supports_head_massage_intensity_step_control:
            raise self.not_supported("head massage intensity")
        await self._gesture("massage_head_up")

    async def massage_head_down(self) -> None:
        if not self.supports_head_massage_intensity_step_control:
            raise self.not_supported("head massage intensity")
        await self._gesture("massage_head_down")

    async def massage_foot_up(self) -> None:
        if not self.supports_foot_massage_intensity_step_control:
            raise self.not_supported("foot massage intensity")
        await self._gesture("massage_foot_up")

    async def massage_foot_down(self) -> None:
        if not self.supports_foot_massage_intensity_step_control:
            raise self.not_supported("foot massage intensity")
        await self._gesture("massage_foot_down")

    async def massage_mode_step(self) -> None:
        if not self.supports_massage_mode_step_control:
            raise self.not_supported("massage mode")
        await self._gesture("wave_step")

    async def _set_shared_massage(self, on: bool) -> None:
        session = self._session
        with self.sent_state(
            MASSAGE_ACTIVE(on),
            is_current=lambda: self._session_is_current(session),
        ):
            await self._gesture(
                "massage_on" if on else "massage_stop",
                count=2,
                submitted_action=None if on else self._clear_timer,
            )

    async def massage_on(self) -> None:
        if self._shared_massage:
            await self._set_shared_massage(True)
        else:
            await self._voice_press(self._frame("massage_on"))

    def _clear_timer(self) -> None:
        self._timer_minutes = None
        self.forward_controller_state_updates(MASSAGE_TIMER_MINUTES(None))

    async def massage_off(self) -> None:
        if not self.supports_massage:
            raise self.not_supported("massage")
        if self._shared_massage:
            await self._set_shared_massage(False)
        else:
            await self._gesture("massage_stop")

    @property
    def supports_massage_timer(self) -> bool:
        return self._short and self._shared_massage

    @property
    def massage_timer_can_turn_off(self) -> bool:
        return False

    @property
    def massage_timer_options(self) -> list[int]:
        return list(app.TIMER_MINUTES) if self.supports_massage_timer else []

    @property
    def unavailable_controller_entity_keys(self) -> tuple[str, ...]:
        return ("massage_timer",) if self._timer_minutes is None else ()

    def _timer_frame(self, minutes: int) -> bytes:
        if (
            not self.supports_massage_timer
            or self._timer_minutes is None
            or minutes not in app.TIMER_MINUTES
        ):
            raise invalid("option_unavailable")
        return app.timer_frame(minutes, self._selected_side)

    def _check_timer_frame(self, minutes: int, expected: bytes) -> None:
        if self._timer_frame(minutes) != expected:
            raise invalid("option_unavailable")

    async def set_massage_timer(self, minutes: int) -> None:
        frame = self._timer_frame(minutes)
        await self._write(
            self.client,
            frame,
            before_write=lambda: self._check_timer_frame(minutes, frame),
        )

    @property
    def supports_discrete_light_control(self) -> bool:
        return self._short and self.layout != "legacy"

    @property
    def light_state_is_assumed(self) -> bool:
        return True

    @property
    def exposes_light_toggle_beside_light(self) -> bool:
        return self.supports_discrete_light_control

    async def lights_toggle(self) -> None:
        if self.supports_discrete_light_control:
            session = self._session
            with self.sent_state(
                UNDER_BED_LIGHTS_ON(None), is_current=lambda: self._session_is_current(session),
            ):
                await super().lights_toggle()
        else:
            await super().lights_toggle()

    async def lights_on(self) -> None:
        if not self.supports_discrete_light_control:
            raise self.not_supported("light on")
        await self._set_light(True)

    async def lights_off(self) -> None:
        if not self.supports_discrete_light_control:
            raise self.not_supported("light off")
        await self._set_light(False)

    async def _set_light(self, on: bool) -> None:
        session = self._session
        with self.sent_state(
            UNDER_BED_LIGHTS_ON(on), is_current=lambda: self._session_is_current(session),
        ):
            await self._voice_press(self._frame("light_on" if on else "light_off"))

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        if not self._split:
            return ()
        return (
            ControllerSelectSpec(
                str(SIDE),
                str(SIDE),
                SIDE,
                ("Left", "Right"),
                _select_side,
                cancel_running=False,
                scheduler_resource="*",
                card=CARD_CONTROLLED_SIDE,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        if not self._shared_massage:
            return ()
        return (
            ControllerSwitchSpec(
                "adjustable_bed_massage",
                "adjustable_bed_massage",
                _set_massage,
                state_key=MASSAGE_ACTIVE,
                assumed_state=True,
                icon="mdi:vibrate",
                card=CARD_MASSAGE,
            ),
        )

    def controller_button_available(self, key: str) -> bool:
        if key == "adjustable_bed_timer_cycle":
            return self.supports_massage_timer and self._timer_minutes is not None
        return any(spec.key == key for spec in self.controller_button_specs)

    def validate_button_press(self, key: str) -> None:
        if key.startswith("adjustable_bed_") and not self.controller_button_available(key):
            raise invalid("option_unavailable")

    def _select(self, side: str) -> None:
        if self._coordinator.controller_state.get(SIDE) != side:
            self.forward_controller_state_updates(
                SIDE(side), UNDER_BED_LIGHTS_ON(None), MASSAGE_ACTIVE(None),
            )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        if not self._short:
            return ()
        return tuple(
            ControllerStateSensorSpec(str(key), translation, key, "mdi:vibrate")
            for key, translation in (
                (HEAD_INTENSITY, str(HEAD_INTENSITY)),
                (FOOT_INTENSITY, str(FOOT_INTENSITY)),
                (INTENSITY, str(INTENSITY)),
                (MASSAGE_PATTERN, "adjustable_bed_wave"),
            )
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        buttons = []
        for spec in super().controller_button_specs:
            action = spec.key.removeprefix("adjustable_lumbar_")
            if action in ("save_incline", "save_lounge") and not self.supports_preset_lounge:
                continue
            if action == "save_anti_snore" and self.layout == "split":
                continue
            if action in ("wave_1", "wave_2", "wave_3", "massage_on") and not self.supports_massage:
                continue
            buttons.append(replace(
                spec, key=f"adjustable_bed_{action}",
                enforce_confirmation=spec.requires_confirmation,
                confirm_selected_target=spec.requires_confirmation,
                confirmed_press_fn=spec.press_fn if spec.requires_confirmation else None,
            ))
        if self.profile and "check_state" in self.profile.frames:
            buttons.append(_button("check_state", "Refresh bed status", diagnostic=True))
        if self.supports_memory_programming:
            buttons.extend(
                replace(
                    _button(action, f"Save memory {slot}", save=True),
                    card=memory_card(slot, save=True),
                    confirm_selected_target=True,
                )
                for slot, action in enumerate(_SAVE_NUMBERED, start=1)
            )
        buttons.extend(
            _button(action, "Voice: " + _voice_label(action), diagnostic=True, voice=True)
            for action in self._released_voice_actions()
        )
        if self.supports_massage_timer:
            buttons.append(replace(
                _button("timer_cycle", "Cycle massage timer", card=CARD_MASSAGE),
                requires_live_connection=True,
            ))
        if self._short and self._shared_massage:
            buttons.extend(
                _button(action, name, moves=True)
                for action, name in zip(
                    _HEAD_FEET, ("Raise head and feet", "Lower head and feet"), strict=True
                )
            )
        if self.supports_discrete_light_control:
            buttons.extend(
                (
                    _button("light_up", "Increase light brightness", card=CARD_LIGHTING),
                    _button("light_down", "Decrease light brightness", card=CARD_LIGHTING),
                    replace(
                        _button("reset_memory", "Reset saved positions", save=True),
                        confirm_selected_target=True,
                    ),
                )
            )
        if self._short and self._shared_massage:
            for action in _ZONE_MASSAGE:
                buttons.append(
                    _button(
                        f"voice_{action}",
                        "Voice: " + _voice_label(action),
                        diagnostic=True,
                        voice=True,
                    )
                )
        if self.layout in ("normal", "base", "massage") and self._short:
            for action in ("save_zero_g",) if self.layout != "massage" else _NUMBERED_SAVE_VOICE:
                # The voice shortcut is a separate preset, not the memory tile's held save.
                label = f"{_voice_label(action)} (voice shortcut)"
                buttons.append(_button(f"voice_{action}", label, save=True))
        if self.layout == "massage":
            for action in _NUMBERED:
                buttons.append(
                    _button(
                        f"voice_{action}",
                        "Voice: " + _voice_label(action),
                        diagnostic=True,
                        voice=True,
                        moves=True,
                    )
                )
        if self.layout == "massage" and self._short:
            buttons.extend(
                (
                    _button(
                        "all_motion_up", "Raise all", moves=True
                    ),
                    _button(
                        "all_motion_down", "Lower all", moves=True
                    ),
                )
            )
        if self._split:
            for side in app.SIDES:
                for move, verb in (("up", "Raise"), ("down", "Lower")):
                    buttons.append(
                        _button(f"{side}_head_{move}", f"{verb} {side} head", moves=True)
                    )
                    buttons.append(
                        _button(
                            f"voice_{side}_head_{move}",
                            f"{verb} {side} head with one press",
                            moves=True,
                        )
                    )
                for preset in app.SIDE_PRESETS:
                    label = _voice_label(preset).lower()
                    save = preset.startswith("save_")
                    name = (
                        f"Save {side} {label.removeprefix('save ')}"
                        if save
                        else f"{side.capitalize()} {label}"
                    )
                    buttons.append(
                        _button(f"voice_{side}_{preset}", name, moves=not save, save=save, card=CARD_PRESETS)
                    )
        return tuple(buttons)

    def _released_voice_actions(self) -> tuple[str, ...]:
        motors = app.VOICE_MOTORS
        finite = app.VOICE_FINITE
        if self.layout != "legacy":
            motors = tuple(action for action in motors if "lumbar" not in action)
            finite = tuple(action for action in finite if action != "light")
        if self.layout == "split":
            motors = tuple(action for action in motors if "head" not in action)
            finite = tuple(action for action in finite if action not in app.VOICE_PRESETS)
        elif self.layout in ("normal", "base"):
            finite = ("flat", "zero_g", "anti_snore")
        return (*motors, *(f"voice_{key}" for key in finite), "voice_stop")

    async def execute_app_action(self, action: str) -> None:
        # The entity can outlive the table or layout that offered its action.
        self.validate_button_press(f"adjustable_bed_{action}")
        if action in app.VOICE_MOTORS:
            await self._voice_move(action, self._coordinator.motor_pulse_count * REFRESH_MS)
        elif action == "voice_stop":
            await self.stop_all()
        elif action.startswith("voice_") and action[6:] in (
            *app.VOICE_FINITE,
            *_NUMBERED,
            *_NUMBERED_SAVE_VOICE,
            *_ZONE_MASSAGE,
        ):
            await self._voice_press(
                self._frame(action[6:]),
                on_submit=self._clear_timer
                if action == "voice_massage_stop" and self._shared_massage
                else None,
            )
        elif action.startswith(("left_head_", "right_head_")):
            side, _, direction = action.split("_")
            await self._gesture(
                f"head_{direction}",
                count=self.motor_pulse_settings()[0],
                fixed_side=app.SIDES[side],
            )
        elif action.startswith(("voice_left_", "voice_right_")):
            _, side, control = action.split("_", 2)
            if control.startswith("head_"):
                assert self.profile is not None
                frame = self.profile.frame(f"voice_{control}", app.SIDES[side])
                await self._voice_move(
                    f"voice_{control}",
                    REFRESH_MS,
                    frame=frame,
                    repeat=2,
                    fixed_side=app.SIDES[side],
                )
            else:
                await self._voice_press(app.side_voice_preset(control, side))
        elif action.startswith("all_motion_"):
            await self._voice_move(
                action, REFRESH_MS, frame=app.all_motion(action.endswith("down")), repeat=2
            )
        elif action in ("light_up", "light_down", "reset_memory"):
            await self._voice_press(self._frame(action))
        elif action in _HEAD_FEET:
            await self._move(action)
        elif action in _SAVE_NUMBERED:
            await self.program_memory_confirmed(_SAVE_NUMBERED.index(action) + 1)
        elif action in _NAMED_SAVES:
            await self._save(action)
        elif action == "check_state":
            await self._write(self.client, self._frame(action))
        elif action == "timer_cycle":
            frame = self._timer_frame(20)
            await self._gesture(
                action,
                frame=frame,
                before_write=lambda: self._check_timer_frame(20, frame),
            )
        else:
            await super().execute_app_action(action)

    async def check_massage(self) -> None:
        await self._write(self.client, self._frame("check_massage"))

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        self._notify_callback = callback
        client, char = self.client, self._notify_char
        if client is None or char is None:
            return

        session = self._session

        def receive(sender: object, data: bytearray) -> None:
            if self.client is client and client.is_connected and self._session is session:
                self._handle_notification(sender, data)

        async with self._ble_lock:
            await client.start_notify(char, receive)

    async def async_on_connect(self, session: ControllerSession) -> None:
        self._session = session
        if self._split and self._coordinator.controller_state.get(SIDE) is None:
            self._select("Left")
        await session.async_start_notify()
        if not self._session_is_current(session):
            return
        session.persist_capability_snapshot()
        loop = asyncio.get_running_loop()
        began = loop.time()
        profile = self.profile
        if profile is None:
            return
        for delay_ms, action in (
            (app.START_STATE_MS, "check_state"), (app.START_MASSAGE_MS, "check_massage"),
        ):
            if action not in profile.frames:
                continue
            await asyncio.sleep(max(0, began + delay_ms / 1000 - loop.time()))
            if not self._session_is_current(session):
                return
            try:
                await self._write(session.client, self._frame(action), query=True)
            except (BleakError, OSError):
                if not self._session_is_current(session):
                    raise
                _LOGGER.debug("Optional startup query %s failed", action, exc_info=True)

    def on_disconnect(self) -> None:
        self._session = None
        self._write_char = self._notify_char = None
        self._white_request = None
        self._white_seen.clear()
        if self._white_task is not None and self._white_task is not asyncio.current_task():
            self._white_task.cancel()
        self._white_task = None
        self._clear_timer()
        self.forward_controller_state_updates(
            MASSAGE_PATTERN(None),
            HEAD_INTENSITY(None),
            FOOT_INTENSITY(None),
            INTENSITY(None),
        )
        if self._coordinator.last_disconnect_reason == "unexpected":
            self.forward_controller_state_updates(MASSAGE_ACTIVE(None))

    def _handle_notification(self, sender: object, data: bytearray) -> None:
        super()._handle_notification(sender, data)
        if not self._short or (status := app.massage_status(bytes(data))) is None:
            return
        self._timer_minutes = status.timer_minutes
        self.forward_controller_state_updates(
            MASSAGE_TIMER_MINUTES(status.timer_minutes),
            MASSAGE_PATTERN(status.wave),
            HEAD_INTENSITY(status.head),
            FOOT_INTENSITY(status.foot),
            INTENSITY(max(status.head, status.foot)),
        )
        side, session = self._selected_side, self._session
        if not status.change_white:
            self._white_request = None
            self._white_seen.clear()
        elif session is not None and side not in self._white_seen:
            scheduler = self._coordinator.command_scheduler
            request = _WhiteRequest(
                side, scheduler.stop_epoch, self._coordinator.cancel_counter
            )
            if self._white_request != request:
                self._white_request = request
            if self._white_task is None:
                self._white_task = copy_context_without_command().run(
                    self._coordinator.entry.async_create_background_task,
                    self._coordinator.hass,
                    self._restore_white_requests(session),
                    "adjustable bed white light",
                    eager_start=False,
                )

    async def _restore_white_requests(self, session: ControllerSession) -> None:
        try:
            while self._session is session and (request := self._white_request) is not None:
                await self._restore_white(session, request)
                if self._white_request is request:
                    self._white_request = None
        finally:
            if self._white_task is asyncio.current_task():
                self._white_task = None

    async def _restore_white(self, session: ControllerSession, request: _WhiteRequest) -> None:
        scheduler = self._coordinator.command_scheduler

        def current() -> bool:
            return (
                self._session is session
                and session.is_current()
                and self._selected_side == request.side
                and scheduler.stop_epoch == request.stop_epoch
                and self._coordinator.cancel_counter == request.cancel_counter
            )

        def pending() -> bool:
            return current() and self._white_request == request

        def require(condition: Callable[[], bool]) -> None:
            if not condition():
                note_frame_skipped()
                raise _WhiteRequestSuperseded

        async def restore(controller: BedController) -> None:
            if controller is not self or not pending():
                note_frame_skipped()
                return
            loop = asyncio.get_running_loop()
            deadline = loop.time() + app.LIGHT_REFRESH_MS / 1000

            def submitted() -> None:
                nonlocal deadline
                self._white_request = None
                self._white_seen.add(request.side)
                deadline = loop.time() + app.LIGHT_REFRESH_MS / 1000

            try:
                await self._write(
                    session.client,
                    self._frame("white_light"),
                    on_submit=submitted,
                    before_write=lambda: require(pending),
                )
                try:
                    async with asyncio.timeout_at(deadline):
                        await self._coordinator.cancel_command.wait()
                    return
                except TimeoutError:
                    pass
                await self._write(
                    session.client,
                    self._frame("check_massage"),
                    query=True,
                    before_write=lambda: require(current),
                )
            except _WhiteRequestSuperseded:
                return

        try:
            if pending():
                await self._coordinator.async_execute_controller_command(
                    restore,
                    cancel_running=False,
                    resource="*",
                    expected_stop_epoch=request.stop_epoch,
                    admit_if=pending,
                    read_positions_after_operation=False,
                )
        except BleakError, BedNotConnectedError, OSError, TimeoutError:
            # The status path is best-effort on a link the user can release at any time.
            pass


async def _set_massage(controller: BedController, on: bool) -> None:
    if not isinstance(controller, AdjustableBedAppController):
        raise invalid("option_unavailable")
    if on:
        await controller.massage_on()
    else:
        await controller.massage_off()


async def _select_side(controller: BedController, side: str) -> None:
    if isinstance(controller, AdjustableBedAppController):
        controller._select(side)


def _button(
    action: str,
    name: str,
    *,
    diagnostic: bool = False,
    voice: bool = False,
    moves: bool = False,
    save: bool = False,
    card: CardPlacement = CARD_UTILITY,
) -> ControllerButtonSpec:
    spec = ControllerButtonSpec(
        f"adjustable_bed_{action}",
        name,
        _action(action),
        diagnostic=diagnostic,
        invalidates_position=moves
        or (voice and (action in app.VOICE_MOTORS or action[6:] in app.VOICE_PRESETS)),
        inspection=action == "check_state",
        translation_key="adjustable_bed_speech" if voice else "remote_action",
        translation_placeholders={"action": name},
        card=card,
    )
    if action == "reset_memory":
        return replace(
            spec,
            requires_confirmation=True,
            enforce_confirmation=True,
            confirmed_press_fn=spec.press_fn,
        )
    if save:
        return replace(
            as_save(spec),
            requires_confirmation=True,
            enforce_confirmation=True,
            confirmed_press_fn=spec.press_fn,
        )
    return spec


async def build_controller(ctx: BuildContext) -> _AdjustableAppController:
    """Build the selected app, using the real advertisement name on live links."""
    if ctx.bed_type == BED_TYPE_ADJUSTABLE_BED:
        snapshot = ctx.stored_capabilities(BED_TYPE_ADJUSTABLE_BED)
        return AdjustableBedAppController(
            ctx.coordinator, protocol_variant=ctx.variant, device_name=ctx.live_device_name,
            snapshot=snapshot.get("star_table") if ctx.client is None and snapshot else None,
        )
    snapshot = ctx.stored_capabilities(BED_TYPE_ADJUSTABLE_LUMBAR) or {}
    return AdjustableLumbarController(
        ctx.coordinator,
        protocol_variant=ctx.variant,
        device_name=ctx.live_device_name,
        stored_5a=ctx.client is None and snapshot.get("star_5a") is True,
        stored_three_motor=snapshot.get("three_motor_layout") is True,
    )
