"""Adjustable bed (Lumbar) app profile (com.okin.bedding.adjustablelumbar 1.2.2).

Based on Adjustable bed (Lumbar) 1.2.2. The app ships three command tables and picks one
from the lowercase Bluetooth name: ``okin`` selects ``36_33_04a`` (OKIN service,
write with response); ``star`` selects ``25_42_02`` (Nordic UART, write without
response), upgraded to ``35_22_01`` when the Device Information manufacturer
characteristic returns exactly the four bytes ``STAR``. Any other name has no
table. All tables expose the same controls. Hardware is unverified.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Final, Literal

from bleak.exc import BleakError

from ..card import CARD_MASSAGE, CARD_PRESET_SAVE, CARD_UTILITY
from ..codec import okin_5a, okin_nframe
from ..const import (
    ADJUSTABLE_LUMBAR_VARIANT_OKIN,
    ADJUSTABLE_LUMBAR_VARIANT_STAR,
    BED_TYPE_ADJUSTABLE_BED,
    CONF_BLE_DEVICE_NAME,
)
from ..detection import is_mac_like_name
from ..profiles.adjustable_bed import (
    PROFILES,
    VOICE_FINITE,
    VOICE_MOTORS,
    VOICE_PRESETS,
    AdjustableAppProfile,
)
from ..profiles.okin_nframe import (
    ADJUSTABLE_LUMBAR_KEYS,
    ADJUSTABLE_LUMBAR_PROFILES,
    ADJUSTABLE_LUMBAR_REFRESH_MS,
    ADJUSTABLE_LUMBAR_SAVE_HOLD_MS,
    OkinNFrameProfile,
)
from .base import BedController, ProfileExecution
from .builder import BuildContext
from .cancellation import settled
from .catalog_buttons import as_save
from .entity_specs import ControllerButtonSpec, MotorCommandCallable, MotorControlSpec
from .running_position import RunningPosition, only_releases

if TYPE_CHECKING:
    from bleak.backends.characteristic import BleakGATTCharacteristic

    from ..coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

Table = Literal["25_42_02", "35_22_01", "36_33_04a"]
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
_RELEASE: Final = ADJUSTABLE_LUMBAR_PROFILES["25_42_02"].hold
RELEASE_STOP_OFFSETS_S: Final = tuple(  # Release: STOP now and at +300 ms.
    (_RELEASE.release_after_ms + index * _RELEASE.release_ms) / 1000
    for index in range(_RELEASE.releases)
)
EXTRA_WRITE_S: Final = 0.1  # One-repeat commands write at 0 and +100 ms.
# The save frame starts at once; storage is unverified.
SAVE_HOLD_MS: Final = ADJUSTABLE_LUMBAR_SAVE_HOLD_MS
# Integration guard, not a protocol value: bounds the manufacturer read.
MANUFACTURER_READ_TIMEOUT_S: Final = 5.0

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
    return None  # e.g. "smartbed": the app has no table for it.


def star_table(manufacturer: bytes | None) -> Table:
    """A ``star`` name uses 35_22_01 only for the exact four-byte ``STAR`` reply."""
    return "35_22_01" if manufacturer == STAR_MANUFACTURER else "25_42_02"


def _protocol_name(live: str | None, stored: object) -> str | None:
    """Use the live name unless it is address-like, then the stored raw name."""
    if not is_mac_like_name(live):
        return live
    return stored if isinstance(stored, str) and not is_mac_like_name(stored) else None


def _voice_label(action: str) -> str:
    """Sentence-case label of a voice-route action, e.g. ``voice_zero_g`` -> "Zero g"."""
    label = action.removeprefix("voice_").replace("_", " ")
    return {"zero g": "Zero gravity", "anti snore": "Anti-snore"}.get(label, label).capitalize()


def _action(name: str) -> MotorCommandCallable:
    async def invoke(controller: BedController) -> None:
        target = controller
        if not isinstance(target, AdjustableLumbarController):
            raise TypeError("This action requires the Adjustable bed (Lumbar) app profile")
        await target.execute_app_action(name)

    return invoke


class AdjustableLumbarController(
    ProfileExecution[OkinNFrameProfile | AdjustableAppProfile | None], RunningPosition
):
    """Faithful Adjustable bed (Lumbar) app controls for all three tables."""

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
    def table(self) -> Table | None:
        return self._table

    # ProfileExecution only reads profile; this controller derives it.
    @property
    def profile(self) -> OkinNFrameProfile | AdjustableAppProfile | None:  # ty: ignore[incompatible-property-override]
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

    def _handle_notification(self, _: object, data: bytearray) -> None:
        # Every shipped dispatch is dead, log-only or fans out to empty
        # callbacks, so replies are kept for diagnostics but never parsed.
        if self._notify_char is not None:
            self.forward_raw_notification(self._notify_char.uuid, bytes(data))

    # --------------------------------------------------------------- controls

    def _frame(self, action: str) -> bytes:
        if self._table is None:
            raise ConnectionError("Adjustable bed (Lumbar) command table is not resolved")
        return control_frame(self._table, action)

    async def _release(self, *, interrupt: bool = False) -> None:
        """Send STOP now and at +300 ms, both attempted and never cancelled.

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
        if control not in HELD_CONTROLS:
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
        if control not in HELD_CONTROLS:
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
        """Write the massage page's raw query once; no reply is parsed."""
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


class AdjustableBedAppController(AdjustableLumbarController):
    """Adjustable bed 1.2.1 app route, sharing the proven transport, gestures and release."""

    motor_frames = AdjustableLumbarController.motor_frames | {
        PROFILES["35_22_01"].frames[action] for action in VOICE_MOTORS
    }

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        protocol_variant: str | None = None,
        device_name: str | None = None,
    ) -> None:
        variant = {
            "adjustable_bed_okin": ADJUSTABLE_LUMBAR_VARIANT_OKIN,
            "adjustable_bed_star": ADJUSTABLE_LUMBAR_VARIANT_STAR,
            "adjustable_bed_star_5a": ADJUSTABLE_LUMBAR_VARIANT_STAR,
        }.get(protocol_variant or "", protocol_variant)
        super().__init__(coordinator, protocol_variant=variant, device_name=device_name)
        self._fixed_star = protocol_variant == "adjustable_bed_star_5a"
        if self._fixed_star:
            self._table = "35_22_01"

    @property
    def profile(self) -> AdjustableAppProfile | None:
        return PROFILES.get(self._table) if self._table else None

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {
            key.replace("adjustable_lumbar", "adjustable_bed"): value
            for key, value in super().protocol_diagnostics.items()
        }

    async def async_discover_capabilities(self) -> None:
        await super().async_discover_capabilities()
        if self._fixed_star:
            self._table = "35_22_01"

    def _frame(self, action: str) -> bytes:
        if self.profile is None:
            raise ConnectionError("Adjustable bed command table is not resolved")
        return self.profile.frames[action]

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        # Keep existing translated save/wave controls and expose the alternate
        # BLE route without requiring a speech recognizer in Home Assistant.
        buttons = tuple(
            replace(spec, key=spec.key.replace("adjustable_lumbar", "adjustable_bed"))
            for spec in super().controller_button_specs
        )
        # The voice route repeats controls the touch entities already offer, so
        # these stay disabled diagnostics for testing that route.
        return buttons + tuple(
            ControllerButtonSpec(
                f"adjustable_bed_{action}",
                "Voice: " + _voice_label(action),
                _action(action),
                invalidates_position=(
                    action in VOICE_MOTORS or action.removeprefix("voice_") in VOICE_PRESETS
                ),
                icon="mdi:gesture-tap",
                translation_key="adjustable_bed_speech",
                translation_placeholders={"action": "Voice: " + _voice_label(action)},
                diagnostic=True,
                card=CARD_UTILITY,
            )
            for action in (*VOICE_MOTORS, *(f"voice_{key}" for key in VOICE_FINITE), "voice_stop")
        )

    def motor_pulse_settings(self) -> tuple[int, int]:
        count = self._coordinator.motor_pulse_count
        # P2 touch motors still refresh, under its conservative latched ceiling.
        if ceiling_ms := self.leased_hold_ms(0):
            count = self.timed_move_repeat_count(ceiling_ms, REFRESH_MS)
        return count, REFRESH_MS

    async def _voice_move(self, action: str, duration_ms: int) -> None:
        """Bound the app's otherwise unbounded speech movement, then release."""
        try:
            await self.write_command(self._frame("voice_stop"))
            if self._table == "35_22_01":
                duration_ms = min(duration_ms, self.leased_hold_ms(duration_ms))
                await self.write_command(self._frame(action))
                try:
                    await asyncio.wait_for(
                        self._coordinator.cancel_command.wait(), duration_ms / 1000
                    )
                except TimeoutError:
                    pass
            else:
                await self.write_command(
                    self._frame(action.removeprefix("voice_")),
                    repeat_count=self.timed_move_repeat_count(duration_ms, REFRESH_MS),
                    repeat_delay_ms=REFRESH_MS,
                )
        finally:
            try:
                await self.write_command(self._frame("voice_stop"), cancel_event=asyncio.Event())
            finally:
                await self._release()

    async def _move(self, action: str) -> None:
        if self._table == "35_22_01" and action.startswith("lumbar_"):
            await self._voice_move(
                f"voice_{action}",
                self.leased_hold_ms(self._coordinator.motor_pulse_count * REFRESH_MS),
            )
        else:
            await super()._move(action)

    async def hold_control(self, control: str, duration_ms: int) -> None:
        self.validate_hold_control(control, duration_ms)
        if self._table == "35_22_01" and control.startswith("lumbar_"):
            await self._voice_move(f"voice_{control}", duration_ms)
        else:
            await super().hold_control(control, duration_ms)

    async def execute_app_action(self, action: str) -> None:
        if action in VOICE_MOTORS:
            await self._voice_move(action, self._coordinator.motor_pulse_count * REFRESH_MS)
        elif action == "voice_stop":
            await self.stop_all()
        elif action.removeprefix("voice_") in VOICE_FINITE and action.startswith("voice_"):
            await self.write_command(self._frame("voice_stop"))
            await self.write_command(
                self._frame(action.removeprefix("voice_")), repeat_count=2, repeat_delay_ms=100
            )
        else:
            await super().execute_app_action(action)


async def build_controller(ctx: BuildContext) -> AdjustableLumbarController:
    """Build the controller; the app's name rule picks the table unless the variant fixes it."""
    controller = (
        AdjustableBedAppController
        if ctx.bed_type == BED_TYPE_ADJUSTABLE_BED
        else AdjustableLumbarController
    )
    return controller(
        ctx.coordinator, protocol_variant=ctx.variant, device_name=ctx.live_device_name
    )
