"""Kaidi Seat controller, and the session glue the Floyd route reuses.

Rize, Floyd Home and ISleep (``com.kaidi_test4.*``) drive the Kaidi mesh codec
(``codec/kaidi.py``). The controller joins the room carried in the bed's
advertisement, finds the bed's virtual address, then sends the command bytes of
its Seat profile (``profiles/kaidi.py``) in control frames.

All three OEM apps (Rize 1.3.0, ISleep 1.6.3, Floyd 1.0.7) use exclusively
SEAT_* command values (1-167).  The BED_* constants (71-115) found in
PLDataTrans.java are legacy/enterprise firmware values and are NOT used by any
consumer mobile app.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Mapping
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, Any, Literal, cast

from bleak.backends.characteristic import BleakGATTCharacteristic

from ...codec import kaidi as codec
from ...command_scheduler import Delivery, delivered, note_frame_skipped
from ...const import (
    CONF_KAIDI_PRODUCT_ID,
    CONF_KAIDI_ROOM_ID,
    CONF_KAIDI_SOFA_ACU_NO,
    CONF_KAIDI_TARGET_VADDR,
    KAIDI_VARIANT_FLOYD,
    KAIDI_VARIANT_SEAT_1,
    KAIDI_VARIANT_SEAT_1_2,
    KAIDI_VARIANT_SEAT_3,
    SIDE_BOTH,
    SIDE_LEFT,
    SIDE_RIGHT,
    VARIANT_AUTO,
)
from ...controller_state import StateKey, StateUpdate, sided
from ...diagnostic_payloads import public_manufacturer_data
from ...execution import NO_EXECUTION_CAPABILITIES, ExecutionCapabilities
from ...profiles.kaidi import (
    DEFAULT_PRODUCT_FAMILY,
    KAIDI_PRODUCT_FAMILIES,
    SEAT_1,
    SEAT_1_2_SECONDARY,
    SEAT_2,
    SEAT_PROFILES,
    KaidiCommandProfile,
    KaidiProductFamily,
    stored_kaidi_product,
)
from ...state_keys import MASSAGE_TIMER_MINUTES, massage_intensity
from ..base import BedController
from ..builder import BuildContext
from ..entity_specs import MotorControlSpec, PositionNumberSpec
from ..lifecycle import CapabilitySnapshotPolicy
from .protocol import extract_kaidi_advertisement

if TYPE_CHECKING:
    from ...coordinator import AdjustableBedCoordinator

_LOGGER = logging.getLogger(__name__)

type _MotorKeys = tuple[int, int, int]  # up, down, stop


class KaidiController(BedController):
    """Controller for Kaidi custom mesh-over-GATT beds."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        *,
        device_name: str | None = None,
        manufacturer_data: dict[int, bytes] | None = None,
        variant: str = KAIDI_VARIANT_SEAT_1,
        variant_source: str = "legacy_fallback",
    ) -> None:
        """Initialize the Kaidi controller."""
        super().__init__(coordinator)
        self._device_name = device_name
        self._manufacturer_data = dict(manufacturer_data or {})
        self._variant = variant
        self._variant_source = variant_source
        profile = SEAT_PROFILES.get(variant)
        if profile is None:
            raise ValueError(
                f"Unsupported Kaidi variant '{variant}'. "
                f"Expected one of: {', '.join(sorted(SEAT_PROFILES))}"
            )
        self.profile: KaidiCommandProfile = profile
        # Seat 1+2 also sends each command's Seat 2 equivalent.
        self._dual_map = SEAT_1_2_SECONDARY if variant == KAIDI_VARIANT_SEAT_1_2 else {}

        self._notify_started = False
        self._session_ready = False
        self._session_lock = asyncio.Lock()

        self._join_event = asyncio.Event()
        self._own_vaddr_event = asyncio.Event()
        self._target_vaddr_event = asyncio.Event()

        self._join_status: int | None = None
        self._room_id: int | None = None
        self._own_vaddr: int | None = None
        self._target_vaddr: int | None = None
        self._write_with_response = True
        self._massage_active: set[str | None] = set()
        self._massage_mode_index = 0

        entry_data = self._coordinator.entry.data
        cached_room_id = entry_data.get(CONF_KAIDI_ROOM_ID)
        cached_target_vaddr = entry_data.get(CONF_KAIDI_TARGET_VADDR)
        self._product_id, self._sofa_acu_no = stored_kaidi_product(entry_data)
        if isinstance(cached_room_id, int):
            self._room_id = cached_room_id
            _LOGGER.debug("Loaded cached room_id=%s from entry data", cached_room_id)
        if isinstance(cached_target_vaddr, int):
            self._target_vaddr = cached_target_vaddr
            _LOGGER.debug("Loaded cached target_vaddr=%s from entry data", cached_target_vaddr)

        if advertised := public_manufacturer_data(self._manufacturer_data):
            _LOGGER.debug(
                "Kaidi init manufacturer_data keys=%s, payload_lengths=%s",
                list(advertised),
                {k: len(v) for k, v in advertised.items()},
            )
            for company_id, payload in advertised.items():
                _LOGGER.debug(
                    "  company_id=%d (0x%04X): %s",
                    company_id, company_id, payload.hex(),
                )
        else:
            _LOGGER.debug("Kaidi init: no manufacturer_data available")

        advertisement = extract_kaidi_advertisement(self._manufacturer_data)
        if advertisement is not None:
            _LOGGER.debug(
                "Parsed Kaidi advertisement: type=%s room_id=%s vaddr=%s product_id=%s sofa_acu_no=%s variant=%s (%s)",
                advertisement.adv_type,
                advertisement.room_id,
                advertisement.vaddr,
                advertisement.product_id,
                advertisement.sofa_acu_no,
                self._variant,
                self._variant_source,
            )
            if advertisement.room_id is not None:
                self._room_id = advertisement.room_id
            if advertisement.vaddr is not None:
                self._target_vaddr = advertisement.vaddr
            if advertisement.product_id is not None:
                self._product_id = advertisement.product_id
            if advertisement.sofa_acu_no is not None:
                self._sofa_acu_no = advertisement.sofa_acu_no
        elif self._manufacturer_data:
            _LOGGER.warning(
                "Manufacturer data present but not recognized as Kaidi advertisement "
                "for %s - room ID cannot be extracted",
                self._coordinator.address,
            )

    # ------------------------------------------------------------------
    # Product family helpers
    # ------------------------------------------------------------------

    @property
    def execution(self) -> ExecutionCapabilities:
        """One start per press, then a per-axis release (#483)."""
        # Floyd has no complete report. A dual-seat bed starts seat 2 only after
        # seat 1's repeats, so an open-ended hold would never move seat 2.
        if self._variant in (KAIDI_VARIANT_FLOYD, KAIDI_VARIANT_SEAT_1_2):
            return NO_EXECUTION_CAPABILITIES
        return ExecutionCapabilities(hold="latched")

    @property
    def _product_family(self) -> KaidiProductFamily:
        """Return the capability set for this bed's product ID."""
        if self._product_id is not None:
            return KAIDI_PRODUCT_FAMILIES.get(self._product_id, DEFAULT_PRODUCT_FAMILY)
        return DEFAULT_PRODUCT_FAMILY

    @property
    def capability_snapshot_policy(self) -> CapabilitySnapshotPolicy | None:
        # Session setup in the first command can still learn the product.
        return CapabilitySnapshotPolicy(deferred_reload=True, after_operations=True)

    def capability_snapshot(self) -> dict[str, Any] | None:
        """The product, when the entities were built for another one or for none."""
        if (
            self._variant == KAIDI_VARIANT_FLOYD  # One product, whatever is stored.
            # An unlisted product changes no key, and storing it could leave an
            # automatic seat without a match.
            or self._product_id not in KAIDI_PRODUCT_FAMILIES
            or self._product_id == stored_kaidi_product(self._coordinator.entry.data)[0]
        ):
            return None
        learned = {
            CONF_KAIDI_PRODUCT_ID: self._product_id,
            CONF_KAIDI_SOFA_ACU_NO: self._sofa_acu_no,
        }
        return {key: value for key, value in learned.items() if value is not None}

    @property
    def _massage_family(self) -> KaidiProductFamily:
        """The product whose massage limits apply.

        Seats 1 and 2 were released with foot massage and 15/30/45 minutes on
        every product, so only Seat 3 follows the product.
        """
        if self._variant == KAIDI_VARIANT_SEAT_3:
            return self._product_family
        return DEFAULT_PRODUCT_FAMILY

    @property
    def _command_profile(self) -> KaidiCommandProfile:
        """Return the profile for the logical side bound to this command."""
        if self._variant != KAIDI_VARIANT_SEAT_1_2:
            return self.profile
        if self.command_side == SIDE_LEFT:
            return SEAT_1
        if self.command_side == SIDE_RIGHT:
            return SEAT_2
        return self.profile

    # ------------------------------------------------------------------
    # Capability properties
    # ------------------------------------------------------------------

    @property
    def protocol_diagnostics(self) -> dict[str, object]:
        return {"variant": self._variant, "variant_source": self._variant_source}

    @property
    def control_characteristic_uuid(self) -> str:
        """Return the UUID of the control characteristic."""
        return codec.WRITE_CHAR_UUID

    @property
    def supports_single_address_pairing(self) -> bool:
        """Only the APK-backed Seat 1+2 family has two addressable lanes."""
        return self._variant == KAIDI_VARIANT_SEAT_1_2

    @property
    def supports_preset_flat(self) -> bool:
        return self._command_profile.preset_flat is not None

    @property
    def supports_preset_zero_g(self) -> bool:
        return self._command_profile.preset_zero_g is not None

    @property
    def supports_preset_anti_snore(self) -> bool:
        return self._command_profile.preset_anti_snore is not None

    @property
    def supports_preset_tv(self) -> bool:
        return (
            self._command_profile.preset_book is not None
            and self._product_family.has_book
        )

    @property
    def supports_preset_lounge(self) -> bool:
        return (
            self._command_profile.preset_leisure is not None
            and self._product_family.has_leisure
        )

    @property
    def supports_memory_presets(self) -> bool:
        return bool(self._command_profile.memory_recall)

    @property
    def memory_slot_count(self) -> int:
        return len(self._command_profile.memory_recall)

    @property
    def supports_memory_programming(self) -> bool:
        return bool(self._command_profile.memory_save)

    @property
    def supports_lights(self) -> bool:
        return (
            self._command_profile.light_on is not None
            and self._product_family.has_lights
        )

    @property
    def supports_discrete_light_control(self) -> bool:
        return self.supports_lights

    @property
    def position_number_specs(self) -> tuple[PositionNumberSpec, ...]:
        """No app can move these beds to a position."""
        return ()

    @property
    def supports_massage(self) -> bool:
        return (
            self._coordinator.has_massage
            and (
                self.supports_massage_toggle_control
                or self.supports_massage_timer
            )
        )

    @property
    def supports_massage_off_control(self) -> bool:
        return self._command_profile.massage_stop is not None

    @property
    def supports_massage_toggle_control(self) -> bool:
        return self._command_profile.massage_start is not None

    @property
    def supports_massage_mode_step_control(self) -> bool:
        return self._command_profile.massage_mode_1 is not None

    @property
    def supports_massage_intensity_control(self) -> bool:
        return self._command_profile.head_massage is not None

    @property
    def always_offers_massage_intensity(self) -> bool:
        return True  # Released as position sliders, for every owner and for a whole pair.

    @property
    def massage_intensity_zones(self) -> list[str]:
        if not self.supports_massage_intensity_control:
            return []
        return ["head", "foot"] if self._massage_family.has_foot_massage else ["head"]

    @property
    def massage_intensity_max(self) -> int:
        return 100

    @property
    def supports_massage_timer(self) -> bool:
        return bool(self.massage_timer_options)

    @property
    def has_lumbar_support(self) -> bool:
        waist_commands_available = (
            self._command_profile.waist_up is not None
            and self._command_profile.waist_down is not None
            and self._command_profile.waist_stop is not None
        )
        if not waist_commands_available:
            return False

        if self._variant == KAIDI_VARIANT_SEAT_3:
            return True

        return self._product_family.has_waist

    @property
    def _massage_timer_codes(self) -> dict[int, int]:
        """The timer keys by the minutes the app writes on them."""
        profile = self._command_profile
        codes = profile.massage_timer_15, profile.massage_timer_30, profile.massage_timer_45
        return {
            minutes: code
            for minutes, code in zip(self._massage_family.timer_minutes, codes, strict=True)
            if code is not None
        }

    @property
    def massage_timer_options(self) -> list[int]:
        return list(self._massage_timer_codes)

    # ------------------------------------------------------------------
    # BLE transport
    # ------------------------------------------------------------------

    def _refresh_write_mode(self) -> None:
        """Refresh write mode from discovered GATT characteristics when available."""
        client = self.client
        services = getattr(client, "services", None)
        if client is None or services is None:
            return

        try:
            iterable = list(services)
        except TypeError:
            return

        for service in iterable:
            for char in getattr(service, "characteristics", []):
                if str(char.uuid).lower() != codec.WRITE_CHAR_UUID:
                    continue
                properties = {prop.lower() for prop in getattr(char, "properties", [])}
                self._write_with_response = "write" in properties
                if not self._write_with_response and "write-without-response" in properties:
                    self._write_with_response = False
                return

    def _build_ping_packet(self) -> bytes:
        """Build a ping-all packet used to discover this bed's virtual address."""
        return codec.ping(self._own_vaddr if self._own_vaddr is not None else codec.BROADCAST)

    def _build_control_packet(self, command_id: int, param: int = 0) -> bytes:
        """Build a framed Kaidi control packet."""
        if self._target_vaddr is None:
            raise RuntimeError("Kaidi target virtual address not initialized")
        own = self._own_vaddr if self._own_vaddr is not None else codec.BROADCAST
        return codec.control(self._target_vaddr, own, command_id, param)

    def _handle_notification(
        self,
        _sender: BleakGATTCharacteristic,
        data: bytearray,
        /,
    ) -> None:
        """Handle Kaidi notifications."""
        payload = bytes(data)
        self.forward_raw_notification(codec.NOTIFY_CHAR_UUID, payload)
        match codec.parse_notification(payload):
            case codec.JoinReply(status):
                self._join_status = status
                self._join_event.set()
            case codec.OwnAddress(vaddr):
                self._own_vaddr = vaddr or codec.BROADCAST
                self._own_vaddr_event.set()
            case codec.PingReply(node, vaddr) if node == self._coordinator.address.upper():
                self._target_vaddr = vaddr
                self._target_vaddr_event.set()

    async def _ensure_notify_started(self) -> None:
        """Ensure protocol notifications are active."""
        if self._notify_started:
            return

        client = self.client
        if client is None or not client.is_connected:
            raise ConnectionError("Not connected to Kaidi bed")

        self._refresh_write_mode()
        async with self._ble_lock:
            await client.start_notify(codec.NOTIFY_CHAR_UUID, self._handle_notification)
        self._notify_started = True

    async def _wait_for_event(self, event: asyncio.Event, timeout: float, name: str) -> None:
        """Wait for an asyncio.Event with a labeled timeout."""
        try:
            await asyncio.wait_for(event.wait(), timeout=timeout)
        except TimeoutError as err:
            raise TimeoutError(f"Timed out waiting for Kaidi {name}") from err

    def _try_resolve_room_id_from_ha(self) -> None:
        """Fill in a missing room or product ID from Home Assistant's Bluetooth scanner."""
        hass = self._coordinator.hass
        room_known = self._room_id is not None
        try:
            from .metadata import resolve_kaidi_advertisement
            advertisement = resolve_kaidi_advertisement(
                hass,
                self._coordinator.address,
                manufacturer_data=(self._manufacturer_data or None),
            )
            if advertisement is not None:
                if advertisement.room_id is not None and self._room_id is None:
                    self._room_id = advertisement.room_id
                    _LOGGER.info(
                        "Resolved Kaidi room ID %s from HA Bluetooth scanner for %s",
                        self._room_id,
                        self._coordinator.address,
                    )
                # In a room that is known already, the bed's own ping reply names the
                # target. A cached address can be from another room.
                if (
                    advertisement.vaddr is not None
                    and self._target_vaddr is None
                    and not room_known
                ):
                    self._target_vaddr = advertisement.vaddr
                    _LOGGER.info(
                        "Resolved Kaidi target vaddr %s from HA Bluetooth scanner for %s",
                        self._target_vaddr,
                        self._coordinator.address,
                    )
                if advertisement.product_id is not None:
                    learned = self._product_id != advertisement.product_id
                    self._product_id = advertisement.product_id
                    if learned:
                        # The product decides the timer's choices, so show them now.
                        self.forward_controller_state_updates(
                            MASSAGE_TIMER_MINUTES(
                                self._coordinator.controller_state.get(MASSAGE_TIMER_MINUTES)
                            )
                        )
                if advertisement.sofa_acu_no is not None:
                    self._sofa_acu_no = advertisement.sofa_acu_no
        except Exception:
            _LOGGER.debug(
                "Could not resolve Kaidi metadata from HA scanner for %s",
                self._coordinator.address,
                exc_info=True,
            )

    async def _ensure_session_ready(self) -> None:
        """Ensure the Kaidi join sequence has completed.

        This can still learn the product. Whatever depends on it, such as which
        keys move a motor, is chosen after this returns.
        """
        if self._session_ready and self._target_vaddr is not None:
            return

        async with self._session_lock:
            if self._session_ready and self._target_vaddr is not None:
                return

            if self._room_id is None:
                advertisement = extract_kaidi_advertisement(self._manufacturer_data)
                if advertisement is not None:
                    self._room_id = advertisement.room_id
                    if self._target_vaddr is None:
                        self._target_vaddr = advertisement.vaddr

            # Last resort: try to get manufacturer data from HA's Bluetooth scanner
            if self._room_id is None or self._product_id is None:
                _LOGGER.debug(
                    "No Kaidi room or product ID from constructor data for %s, "
                    "trying HA Bluetooth scanner...",
                    self._coordinator.address,
                )
                self._try_resolve_room_id_from_ha()

            if self._room_id is None:
                raise RuntimeError(
                    "Kaidi room/home ID not found in advertisement data for "
                    f"{self._coordinator.address}. Ensure the bed is powered on and "
                    "has been provisioned in the official Rize/Floyd/ISleep app. "
                    "The bed must be broadcasting its mesh advertisement for the "
                    "integration to extract the room ID."
                )

            await self._ensure_notify_started()

            join_packet = codec.join(self._room_id)
            _LOGGER.debug(
                "Sending Kaidi join packet for %s: room_id=%s, write_with_response=%s, "
                "packet=%s",
                self._coordinator.address,
                self._room_id,
                self._write_with_response,
                join_packet.hex(),
            )
            self._join_event.clear()
            self._join_status = None
            await self._write_gatt_with_retry(
                codec.WRITE_CHAR_UUID,
                join_packet,
                response=self._write_with_response,
                # Joining the room only prepares the link.
                track_command_write=False,
            )
            await self._wait_for_event(self._join_event, timeout=5.0, name="join response")

            _LOGGER.debug(
                "Kaidi join response for %s: status=%s",
                self._coordinator.address,
                self._join_status,
            )
            if self._join_status != 0:
                raise RuntimeError(f"Kaidi join rejected with status {self._join_status}")

            if self._own_vaddr is None:
                self._own_vaddr_event.clear()
                try:
                    await asyncio.wait_for(self._own_vaddr_event.wait(), timeout=1.0)
                except TimeoutError:
                    pass

            if self._own_vaddr is None:
                self._own_vaddr = codec.BROADCAST

            if self._target_vaddr is None:
                self._target_vaddr_event.clear()
                await self._write_gatt_with_retry(
                    codec.WRITE_CHAR_UUID,
                    self._build_ping_packet(),
                    response=self._write_with_response,
                    track_command_write=False,
                )
                await self._wait_for_event(
                    self._target_vaddr_event,
                    timeout=5.0,
                    name="target virtual address",
                )

            self._session_ready = self._target_vaddr is not None
            _LOGGER.debug(
                "Kaidi session ready for %s (room_id=%s, own_vaddr=%s, target_vaddr=%s)",
                self._coordinator.address,
                self._room_id,
                self._own_vaddr,
                self._target_vaddr,
            )

    # ------------------------------------------------------------------
    # Command helpers
    # ------------------------------------------------------------------

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Write a fully framed Kaidi packet."""
        await self._ensure_session_ready()
        await self._write_gatt_with_retry(
            codec.WRITE_CHAR_UUID,
            command,
            repeat_count=repeat_count,
            repeat_delay_ms=repeat_delay_ms,
            cancel_event=cancel_event,
            response=self._write_with_response,
        )

    def _seat_commands(self, command: int) -> tuple[int, ...]:
        """Expand a command only when both seats are addressed."""
        other = self._dual_map.get(command)
        if other is not None and self.command_side in {None, SIDE_BOTH}:
            return command, other
        return (command,)

    async def _write_control_command(
        self,
        command_id: int,
        *,
        param: int = 0,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        """Send a command to the selected seat or seats, stopping on failure."""
        client = self.client
        await self._ensure_session_ready()
        for command in self._seat_commands(command_id):
            try:
                await self._write_gatt_with_retry(
                    codec.WRITE_CHAR_UUID,
                    self._build_control_packet(command, param=param),
                    repeat_count=repeat_count,
                    repeat_delay_ms=repeat_delay_ms,
                    cancel_event=cancel_event,
                    response=self._write_with_response,
                    expected_client=client,
                )
            except asyncio.CancelledError:
                note_frame_skipped()  # A seat after the first may not have its frame.
                raise

    async def _release_motors(self, *commands: int) -> None:
        """Attempt each release on the same mesh route, then report the first failure."""
        cancel = asyncio.Event()
        if len(commands) == 1 and not self._dual_map:
            # Includes Floyd's session-specific writer.
            await self._write_control_command(commands[0], cancel_event=cancel)
            return

        client = self.client
        await self._ensure_session_ready()
        route = self._own_vaddr, self._target_vaddr

        def release_frame(code: int) -> bytes:
            # Validate under the BLE lock before tracing or submitting a release.
            if (self._own_vaddr, self._target_vaddr) != route:
                raise ConnectionError("Kaidi mesh route changed during STOP")
            return self._build_control_packet(code)

        failure: Exception | None = None
        releases = (target for cmd in commands for target in self._seat_commands(cmd))
        for code in dict.fromkeys(releases):
            try:
                await self._write_gatt_with_retry(
                    codec.WRITE_CHAR_UUID,
                    b"",
                    cancel_event=cancel,
                    response=self._write_with_response,
                    expected_client=client,
                    command_factory=partial(release_frame, code),
                )
            except Exception as exc:
                if failure is None:
                    failure = exc
                if (
                    client is None
                    or client is not self.client
                    or not client.is_connected
                    or (self._own_vaddr, self._target_vaddr) != route
                ):
                    break
        if failure is not None:
            raise failure

    async def start_notify(
        self,
        callback: Callable[[str, float], None] | None = None,
    ) -> None:
        """Start protocol notifications.

        Kaidi notifications are used for protocol session management rather than
        position feedback, so the callback is stored but not populated with motor
        angles.
        """
        self._notify_callback = callback
        await self._ensure_notify_started()

    async def stop_notify(self) -> None:
        """Stop Kaidi notifications."""
        self._notify_callback = None
        if not self._notify_started or self.client is None or not self.client.is_connected:
            return
        async with self._ble_lock:
            await self.client.stop_notify(codec.NOTIFY_CHAR_UUID)
        self._notify_started = False

    # ------------------------------------------------------------------
    # Movement helpers
    # ------------------------------------------------------------------

    async def prepare_for_movement(self) -> None:
        """Finish session setup before the caller starts its movement deadline."""
        await self._ensure_session_ready()

    async def _move_with_stop_command(self, keys: Callable[[], _MotorKeys], *, up: bool) -> None:
        """Send a movement command, then stop that motor.

        ``keys`` is read once the session, and with it the product, is known.
        """
        count = self._coordinator.motor_pulse_count
        delay = self._coordinator.motor_pulse_delay_ms
        if delay > 0:
            # A renewable hold (#483) repeats until its lease ends, within its ceiling.
            count = self.leased_hold_ms(count * delay) // delay

        client = self.client
        # A Stop during the handshake ends the command before it has moved anything.
        await self._ensure_session_ready()
        if self.client is not client:
            raise ConnectionError("Command belongs to a previous BLE connection")
        up_command, down_command, stop_command = keys()

        async def release() -> None:
            if self.client is not client:
                raise ConnectionError("Command belongs to a previous BLE connection")
            await self._release_motors(stop_command)

        async with self.releasing(release):
            await self._write_control_command(
                up_command if up else down_command,
                repeat_count=count,
                repeat_delay_ms=delay,
            )

    def _require_memory_command(self, command_map: Mapping[int, int], memory_num: int) -> int:
        """Resolve a Kaidi memory command or raise a helpful error."""
        if not command_map:
            raise NotImplementedError(
                f"Kaidi variant {self._variant} does not expose memory presets"
            )
        try:
            return command_map[memory_num]
        except KeyError as err:
            raise ValueError(f"Invalid Kaidi memory slot {memory_num}") from err

    async def _write_optional_control_command(self, command_id: int | None, label: str) -> None:
        """Send a variant-specific command that may not exist on all profiles."""
        if command_id is None:
            raise NotImplementedError(
                f"Kaidi variant {self._variant} does not support {label}"
            )
        await self._write_control_command(command_id)

    # ------------------------------------------------------------------
    # Core motor methods (all beds)
    # ------------------------------------------------------------------

    @property
    def _can_move_head(self) -> bool:
        """No app moves both sides' pillow ends, so Seat 3 has no key for them."""
        return (
            self._command_profile.back_up is not None
            or not self._product_family.back_keys_tilt_head
        )

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        specs = super().motor_control_specs
        if self._variant != KAIDI_VARIANT_SEAT_3:
            return specs
        return tuple(
            replace(spec, available_fn=lambda c: cast(KaidiController, c)._can_move_head)
            if spec.key == "head"
            else spec
            for spec in specs
        )

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        if motor == "head" and not self._can_move_head:
            raise self.not_supported("moving the head on its own")

    def _upper_row(self, section: Literal["back", "head"]) -> _MotorKeys:
        """The key row the apps draw on the back or the pillow end."""
        profile, family = self._command_profile, self._product_family
        head = profile.head_up, profile.head_down, profile.head_stop
        up, down, stop = profile.back_up, profile.back_down, profile.back_stop
        if not family.has_back or up is None or down is None or stop is None:
            return head
        on_back_keys = "head" if family.back_keys_tilt_head else "back"
        return (up, down, stop) if section == on_back_keys else head

    def _back_keys(self) -> _MotorKeys:
        return self._upper_row("back")

    def _head_keys(self) -> _MotorKeys:
        if not self._can_move_head:
            raise self.not_supported("moving the head on its own")
        return self._upper_row("head")

    def _leg_keys(self) -> _MotorKeys:
        profile = self._command_profile
        return profile.foot_up, profile.foot_down, profile.foot_stop

    def _lumbar_keys(self) -> _MotorKeys:
        profile = self._command_profile
        up, down, stop = profile.waist_up, profile.waist_down, profile.waist_stop
        if not self.has_lumbar_support or up is None or down is None or stop is None:
            raise NotImplementedError(
                f"Kaidi variant {self._variant} does not support waist control"
            )
        return up, down, stop

    def _upper_stops(self, section: Literal["back", "head"]) -> tuple[int, ...]:
        """The section's own release. An unknown product may have either motor running."""
        profile = self._command_profile
        own = self._upper_row(section)[2]
        if self._product_id is not None:
            return (own,)
        stops = (own, profile.head_stop, profile.back_stop)
        return tuple(dict.fromkeys(stop for stop in stops if stop is not None))

    async def move_head_up(self) -> None:
        await self._move_with_stop_command(self._head_keys, up=True)

    async def move_head_down(self) -> None:
        await self._move_with_stop_command(self._head_keys, up=False)

    async def move_head_stop(self) -> None:
        await self._release_motors(*self._upper_stops("head"))

    async def move_back_up(self) -> None:
        await self._move_with_stop_command(self._back_keys, up=True)

    async def move_back_down(self) -> None:
        await self._move_with_stop_command(self._back_keys, up=False)

    async def move_back_stop(self) -> None:
        await self._release_motors(*self._upper_stops("back"))

    async def move_legs_up(self) -> None:
        await self._move_with_stop_command(self._leg_keys, up=True)

    async def move_legs_down(self) -> None:
        await self._move_with_stop_command(self._leg_keys, up=False)

    async def move_legs_stop(self) -> None:
        await self._release_motors(self._command_profile.foot_stop)

    async def move_feet_up(self) -> None:
        await self.move_legs_up()

    async def move_feet_down(self) -> None:
        await self.move_legs_down()

    async def move_feet_stop(self) -> None:
        await self.move_legs_stop()

    async def move_lumbar_up(self) -> None:
        await self._move_with_stop_command(self._lumbar_keys, up=True)

    async def move_lumbar_down(self) -> None:
        await self._move_with_stop_command(self._lumbar_keys, up=False)

    async def move_lumbar_stop(self) -> None:
        waist_stop = self._command_profile.waist_stop
        known_without = self._product_id is not None and not self.has_lumbar_support
        if waist_stop is None or known_without:
            raise NotImplementedError(
                f"Kaidi variant {self._variant} does not support waist control"
            )
        await self._release_motors(waist_stop)

    async def stop_all(self) -> None:
        profile = self._command_profile
        # The apps use ALL_MOTOR_STOP (1C/1D) for Flat. Release only the
        # axes this Seat layout can drive, respecting any bound side. An
        # unknown product may have any of them running.
        unknown = self._product_id is None
        stop_commands = [profile.head_stop, profile.foot_stop]
        if (unknown or self._product_family.has_back) and profile.back_stop is not None:
            stop_commands.append(profile.back_stop)
        if (unknown or self.has_lumbar_support) and profile.waist_stop is not None:
            stop_commands.append(profile.waist_stop)

        await self._release_motors(*stop_commands)

    # ------------------------------------------------------------------
    # Presets
    # ------------------------------------------------------------------

    async def preset_flat(self) -> None:
        await self._write_optional_control_command(
            self._command_profile.preset_flat,
            "the flat preset",
        )

    async def preset_zero_g(self) -> None:
        await self._write_optional_control_command(
            self._command_profile.preset_zero_g,
            "the Zero-G preset",
        )

    async def preset_anti_snore(self) -> None:
        await self._write_optional_control_command(
            self._command_profile.preset_anti_snore,
            "the anti-snore preset",
        )

    async def preset_tv(self) -> None:
        await self._write_optional_control_command(
            self._command_profile.preset_book,
            "the book preset",
        )

    async def preset_lounge(self) -> None:
        await self._write_optional_control_command(
            self._command_profile.preset_leisure,
            "the leisure preset",
        )

    async def preset_memory(self, memory_num: int) -> None:
        command_id = self._require_memory_command(
            self._command_profile.memory_recall,
            memory_num,
        )
        await self._write_control_command(command_id)

    async def program_memory(self, memory_num: int) -> None:
        command_id = self._require_memory_command(
            self._command_profile.memory_save,
            memory_num,
        )
        await self._write_control_command(command_id)

    # ------------------------------------------------------------------
    # Lights
    # ------------------------------------------------------------------

    async def lights_on(self) -> None:
        await self._write_optional_control_command(
            self._command_profile.light_on,
            "lights",
        )

    async def lights_off(self) -> None:
        await self._write_optional_control_command(
            self._command_profile.light_off,
            "lights",
        )

    # ------------------------------------------------------------------
    # Massage
    # ------------------------------------------------------------------

    @property
    def _massage_sides(self) -> tuple[str | None, ...]:
        """Whose massage state this command changes: one side's, or the whole base's."""
        if self._variant != KAIDI_VARIANT_SEAT_1_2:
            return (None,)
        if self.command_side in (SIDE_LEFT, SIDE_RIGHT):
            return (self.command_side,)
        return (None, SIDE_LEFT, SIDE_RIGHT)

    def _massage_state[T](self, key: StateKey[T], value: T) -> tuple[StateUpdate, ...]:
        return tuple(sided(key, side)(value) for side in self._massage_sides)

    async def massage_toggle(self) -> None:
        """Toggle Kaidi massage on/off using the dedicated start/stop commands."""
        # The whole base is active while one of its sides is.
        if self._massage_active.intersection(self._massage_sides[1:] or self._massage_sides):
            await self.massage_off()
            return

        await self._write_optional_control_command(
            self._command_profile.massage_start,
            "massage start",
        )
        self._massage_active.update(self._massage_sides)

    async def massage_off(self) -> None:
        """Turn off Kaidi massage when the profile exposes a stop command."""

        def stopped(delivery: Delivery) -> None:
            if delivery is Delivery.SENT:  # Else a seat may still run.
                updates = [*self._massage_state(MASSAGE_TIMER_MINUTES, 0)]
                # The app clears both strengths when massage stops.
                for zone in self.massage_intensity_zones:
                    updates += self._massage_state(massage_intensity(zone), 0)
                self._massage_active.difference_update(self._massage_sides)
                self._massage_mode_index = 0
                self.forward_controller_state_updates(*updates)

        with delivered(stopped):
            await self._write_optional_control_command(
                self._command_profile.massage_stop,
                "massage stop",
            )

    async def set_massage_intensity(self, zone: str, level: int) -> None:
        """Set one zone's massage strength from 0 to 100."""
        if not 0 <= level <= 100:
            raise ValueError("Massage strength must be from 0 to 100")
        await self._ensure_session_ready()
        command_id = {
            "head": self._command_profile.head_massage,
            "foot": self._command_profile.leg_massage,
        }.get(zone)
        if command_id is None or zone not in self.massage_intensity_zones:
            raise self.not_supported(f"{zone} massage strength")
        with self.sent_state(*self._massage_state(massage_intensity(zone), level)):
            await self._write_control_command(command_id, param=level)

    async def massage_mode_step(self) -> None:
        """Cycle through the APK-backed Kaidi massage modes."""
        mode_commands = [
            command_id
            for command_id in (
                self._command_profile.massage_mode_1,
                self._command_profile.massage_mode_2,
                self._command_profile.massage_mode_3,
            )
            if command_id is not None
        ]
        if not mode_commands:
            raise NotImplementedError(
                f"Kaidi variant {self._variant} does not support massage modes"
            )

        next_mode_index = self._massage_mode_index % len(mode_commands)
        await self._write_control_command(mode_commands[next_mode_index])
        self._massage_active.update(self._massage_sides)
        self._massage_mode_index = next_mode_index + 1

    async def set_massage_timer(self, minutes: int) -> None:
        """Set the massage timer to one of the bed's choices, or cancel it with 0."""
        if minutes == 0:
            # As in the apps, the massage and its strengths carry on.
            with self.sent_state(*self._massage_state(MASSAGE_TIMER_MINUTES, 0)):
                await self._write_optional_control_command(
                    self._command_profile.massage_timer_cancel,
                    "cancelling the massage timer",
                )
            return

        await self._ensure_session_ready()
        command_id = self._massage_timer_codes.get(minutes)
        if command_id is None:
            raise self.not_supported(f"a massage timer of {minutes} minutes")

        def started(delivery: Delivery) -> None:
            if delivery is not Delivery.NONE:
                self._massage_active.update(self._massage_sides)

        with (
            delivered(started),
            self.sent_state(*self._massage_state(MASSAGE_TIMER_MINUTES, minutes)),
        ):
            await self._write_control_command(command_id)


async def build_controller(ctx: BuildContext) -> BedController:
    """Build the controller for the command family the product metadata selects."""
    from ...profiles.kaidi import resolve_kaidi_variant
    from .protocol import extract_kaidi_advertisement

    advertisement = extract_kaidi_advertisement(ctx.manufacturer_data)
    stored_product, stored_acu = stored_kaidi_product(ctx.data)
    resolution = resolve_kaidi_variant(
        ctx.variant or VARIANT_AUTO,
        product_id=(
            advertisement.product_id
            if advertisement is not None and advertisement.product_id is not None
            else stored_product
        ),
        sofa_acu_no=(
            advertisement.sofa_acu_no
            if advertisement is not None and advertisement.sofa_acu_no is not None
            else stored_acu
        ),
    )
    if resolution.variant is None:
        raise ValueError(
            "Kaidi product metadata could not be mapped to a command family. "
            "Select a Kaidi protocol variant manually in options."
        )
    if resolution.variant == KAIDI_VARIANT_FLOYD:
        await ctx.preload("kaidi.floyd")
        from .floyd import FloydController

        return FloydController(
            ctx.coordinator, device_name=ctx.device_name, manufacturer_data=ctx.manufacturer_data
        )
    return KaidiController(
        ctx.coordinator,
        device_name=ctx.device_name,
        manufacturer_data=ctx.manufacturer_data,
        variant=resolution.variant,
        variant_source=resolution.source,
    )
