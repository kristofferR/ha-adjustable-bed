"""Stagehands (Ceily and Wally) BLE controller."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final

from bleak.exc import BleakError
from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.const import PERCENTAGE

from ...app_session import app_session
from ...ble_auth import is_ble_authentication_error
from ...bluetooth_freshness import RSSI_INVALIDATED
from ...card import CARD_LIGHT_MOOD, CARD_LIGHTING, CARD_UTILITY
from ...codec import stagehands as codec
from ...codec.stagehands import (
    ErrorCode,
    FirmwareInfo,
    LedOnOffEncoding,
    LedStatus,
    LightChannel,
    MoodPreset,
    MotionCode,
    MotorCommand,
    PairingMode,
)
from ...command_scheduler import note_frame_skipped
from ...const import CONF_BLE_DEVICE_NAME
from ...controller_state import StateKey, StateUpdate
from ...errors import BedNotConnectedError, invalid
from ...profiles import stagehands as app
from ...state_keys import LIGHT_LEVEL, UNDER_BED_LIGHTS_ON, UNDER_BED_LIGHTS_RGB
from ..base import BedController, require_controller
from ..entity_specs import (
    ControllerButtonSpec,
    ControllerNumberSpec,
    ControllerSelectSpec,
    ControllerStateBinarySensorSpec,
    ControllerStateSensorSpec,
    ControllerSwitchSpec,
    MotorControlSpec,
)

if TYPE_CHECKING:
    from bleak import BleakClient, BleakGATTCharacteristic

    from ...coordinator import AdjustableBedCoordinator
    from ..builder import BuildContext
    from ..lifecycle import ControllerSession

_LOGGER = logging.getLogger(__name__)

MOTION_STATE: Final = StateKey[str | None]("stagehands_motion_state")
CLOSED_STATE: Final = StateKey[bool | None]("stagehands_closed_state")
MAIN_LIGHT_ON: Final = StateKey[bool | None]("stagehands_main_light")
MAIN_LIGHT_BRIGHTNESS: Final = StateKey[int | None]("stagehands_main_light_brightness")
MOOD_LIGHT_ON: Final = StateKey[bool | None]("stagehands_mood_light")
MOOD_LIGHT_BRIGHTNESS: Final = StateKey[int | None]("stagehands_mood_light_brightness")
MOOD_PRESET: Final = StateKey[str | None]("stagehands_mood_preset")
HEAD_LIGHT_ON: Final = StateKey[bool | None]("stagehands_head_light")
HEAD_LIGHT_BRIGHTNESS: Final = StateKey[int | None]("stagehands_head_light_brightness")
FAULT: Final = StateKey[str | None]("stagehands_fault")
EMERGENCY_STOP: Final = StateKey[bool | None]("stagehands_emergency_stop")
FIRMWARE: Final = StateKey[str | None]("stagehands_firmware")
REGISTERED_USERS: Final = StateKey[int | None]("stagehands_registered_users")

_WRITABLE_PROPS: Final = frozenset({"write", "write-without-response"})

_PRESET_TO_WIRE: Final[dict[str, MoodPreset]] = {
    app.MOOD_PRESET_WHITE: MoodPreset.WHITE,
    app.MOOD_PRESET_WARM: MoodPreset.WARM,
}
_INDEX_TO_PRESET: Final[dict[int, str]] = {
    0: app.MOOD_PRESET_WHITE,
    1: app.MOOD_PRESET_WARM,
    2: app.MOOD_PRESET_CUSTOM,
}


def _find_char(
    client: BleakClient, service_uuid: str, char_uuid: str
) -> BleakGATTCharacteristic | None:
    """Locate ``char_uuid`` inside ``service_uuid`` (or across services if flat)."""
    services = client.services
    if services is None:
        return None
    service = services.get_service(service_uuid)
    if service is not None:
        char = service.get_characteristic(char_uuid)
        if char is not None:
            return char
    for svc in services:
        if svc.uuid.lower() == service_uuid:
            for char in svc.characteristics:
                if char.uuid.lower() == char_uuid:
                    return char
    return None


def _is_writable(char: BleakGATTCharacteristic | None) -> bool:
    return char is not None and bool(_WRITABLE_PROPS & set(char.properties))


def _is_readable(char: BleakGATTCharacteristic | None) -> bool:
    return char is not None and "read" in char.properties


def _is_notifiable(char: BleakGATTCharacteristic | None) -> bool:
    return char is not None and "notify" in char.properties


@dataclass(slots=True)
class _StagehandsSession:
    """Process-local lighting intent kept across idle disconnects for one unit."""

    brightness_before_off: dict[LightChannel, int] = field(default_factory=dict)
    custom_mood_rgb: tuple[int, int, int] | None = None


@dataclass(slots=True)
class _Link:
    """State scoped to one active BLE connection."""

    client: BleakClient
    is_current: Callable[[], bool]
    v2: bool
    motor_char: BleakGATTCharacteristic | None
    led_char: BleakGATTCharacteristic | None
    led_status_char: BleakGATTCharacteristic | None
    device_status_char: BleakGATTCharacteristic | None
    event_log_char: BleakGATTCharacteristic | None
    user_name_char: BleakGATTCharacteristic | None
    user_list_char: BleakGATTCharacteristic | None
    auth_nonce_char: BleakGATTCharacteristic | None
    auth_hmac_char: BleakGATTCharacteristic | None
    auth_status_char: BleakGATTCharacteristic | None
    dis_serial_char: BleakGATTCharacteristic | None
    dis_fw_char: BleakGATTCharacteristic | None
    pairing_mode: PairingMode = PairingMode.LEGACY
    subscribed: list[BleakGATTCharacteristic] = field(default_factory=list)
    device_status_subscribed: bool = False
    encoding: LedOnOffEncoding = LedOnOffEncoding.LED_STATE
    firmware: FirmwareInfo | None = None
    authenticated: bool = False
    initial_sync_done: bool = False
    raw_led_status: bytes | None = None
    led_status: LedStatus | None = None
    channel_state: dict[LightChannel, tuple[bool, int]] = field(default_factory=dict)
    reported_mood_rgb: tuple[int, int, int] | None = None
    mood_preset: str | None = None
    device_position: float = 0.0
    position_known: bool = False
    raw_pos_pct: int | None = None
    motion_code: int | None = None
    last_error_code: int | None = None
    estop_active: bool = False
    registered_user_count: int | None = None
    status_generation: int = 0
    unsub_task: asyncio.Task[None] | None = None


def _coerce_timestamp(raw: Any) -> float | None:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        val = float(raw)
        if math.isfinite(val):
            return val
    return None


def _raw_manufacturer_data(raw: bytes, company_id: int) -> bytes | None:
    """Return manufacturer payload for ``company_id`` from one raw BLE AD packet."""
    offset = 0
    total = len(raw)
    matched: bytes | None = None
    while offset < total:
        length = raw[offset]
        if length == 0:
            break
        end = offset + 1 + length
        if end > total:
            return None
        if raw[offset + 1] == 0xFF and length >= 3:
            cid = int.from_bytes(raw[offset + 2 : offset + 4], "little")
            if cid == company_id:
                matched = raw[offset + 4 : end]
        offset = end
    return matched


def _scanner_raw_and_timestamp(
    scanner: Any, address: str, ble_address: str | None
) -> tuple[bytes | None, float | None]:
    raw_map: Any = None
    timestamps = getattr(scanner, "discovered_device_timestamps", None)
    serializer = getattr(scanner, "serialize_discovered_devices", None)
    if callable(serializer):
        with suppress(Exception):
            snapshot = serializer()
            raw_map = getattr(snapshot, "discovered_device_raw", None)
            if not isinstance(timestamps, Mapping):
                timestamps = getattr(snapshot, "discovered_device_timestamps", None)
    keys = (address, address.upper(), ble_address)
    raw_bytes: bytes | None = None
    if isinstance(raw_map, Mapping):
        for key in keys:
            if key and key in raw_map:
                candidate = raw_map[key]
                if isinstance(candidate, (bytes, bytearray)):
                    raw_bytes = bytes(candidate)
                break
    seen_at: float | None = None
    if isinstance(timestamps, Mapping):
        for key in keys:
            if key and key in timestamps:
                seen_at = _coerce_timestamp(timestamps[key])
                break
    return raw_bytes, seen_at


def _record_pairing_candidate(
    *,
    raw: bytes | None,
    mfg_data: Any,
    seen_at: float | None,
    connectable: bool,
    timed: list[tuple[float, bool, bytes]],
    untimed: list[tuple[bool, bytes]],
) -> None:
    """Add one sighting's 0xFFFF payload, rejecting carried-forward raw packets from timing."""
    if raw is not None:
        raw_payload = _raw_manufacturer_data(raw, codec.MANUFACTURER_ID)
        if raw_payload is not None:
            if seen_at is not None:
                timed.append((seen_at, connectable, raw_payload))
            else:
                untimed.append((connectable, raw_payload))
            return
        if isinstance(mfg_data, Mapping) and codec.MANUFACTURER_ID in mfg_data:
            untimed.append((connectable, bytes(mfg_data[codec.MANUFACTURER_ID])))
        return

    if isinstance(mfg_data, Mapping) and codec.MANUFACTURER_ID in mfg_data:
        payload = bytes(mfg_data[codec.MANUFACTURER_ID])
        if seen_at is not None:
            timed.append((seen_at, connectable, payload))
        else:
            untimed.append((connectable, payload))


def _read_pairing_mode(
    coordinator: AdjustableBedCoordinator,
    fallback_manufacturer_data: Mapping[int, bytes] | None = None,
) -> PairingMode:
    """Read 0xFFFF pairing mode from the newest verified per-scanner or merged advertisement."""
    address = coordinator.address.upper()
    timed_candidates: list[tuple[float, bool, bytes]] = []
    untimed_candidates: list[tuple[bool, bytes]] = []
    saw_live_info = False

    try:
        from homeassistant.components import bluetooth

        sightings = bluetooth.async_scanner_devices_by_address(
            coordinator.hass, address, connectable=False
        )
        for sighting in sightings:
            adv = getattr(sighting, "advertisement", None)
            if adv is None:
                continue
            rssi = getattr(adv, "rssi", None)
            if (
                isinstance(rssi, (int, float))
                and not isinstance(rssi, bool)
                and rssi <= RSSI_INVALIDATED
            ):
                continue
            saw_live_info = True
            scanner = getattr(sighting, "scanner", None)
            ble_dev = getattr(sighting, "ble_device", None)
            raw_bytes, seen_at = _scanner_raw_and_timestamp(
                scanner, address, getattr(ble_dev, "address", None)
            )
            _record_pairing_candidate(
                raw=raw_bytes,
                mfg_data=getattr(adv, "manufacturer_data", None),
                seen_at=seen_at,
                connectable=bool(getattr(scanner, "connectable", False)),
                timed=timed_candidates,
                untimed=untimed_candidates,
            )
    except Exception:
        pass

    try:
        from homeassistant.components import bluetooth

        for connectable in (True, False):
            info = bluetooth.async_last_service_info(
                coordinator.hass, coordinator.address, connectable=connectable
            )
            if info is None:
                continue
            rssi = getattr(info, "rssi", None)
            if (
                isinstance(rssi, (int, float))
                and not isinstance(rssi, bool)
                and rssi <= RSSI_INVALIDATED
            ):
                continue
            saw_live_info = True
            raw_attr = getattr(info, "raw", None)
            raw_bytes = bytes(raw_attr) if isinstance(raw_attr, (bytes, bytearray)) else None
            _record_pairing_candidate(
                raw=raw_bytes,
                mfg_data=getattr(info, "manufacturer_data", None),
                seen_at=_coerce_timestamp(getattr(info, "time", None)),
                connectable=connectable,
                timed=timed_candidates,
                untimed=untimed_candidates,
            )
    except Exception:
        pass

    if timed_candidates:
        newest = max(timed_candidates, key=lambda item: (item[0], item[1]))
        return codec.parse_pairing_mode(newest[2])

    if untimed_candidates:
        best = max(untimed_candidates, key=lambda item: item[0])
        return codec.parse_pairing_mode(best[1])

    if not saw_live_info and fallback_manufacturer_data is not None:
        raw = fallback_manufacturer_data.get(codec.MANUFACTURER_ID)
        if raw is not None:
            return codec.parse_pairing_mode(bytes(raw))
    return PairingMode.LEGACY


class StagehandsController(BedController):
    """Controller for Stagehands Ceily and Wally BLE furniture units."""

    def __init__(
        self,
        coordinator: AdjustableBedCoordinator,
        model: app.StagehandsModel,
        *,
        manufacturer_data: Mapping[int, bytes] | None = None,
    ) -> None:
        super().__init__(coordinator)
        self.model = model
        self._session = app_session(
            coordinator.hass,
            coordinator.address,
            ("stagehands", model.key),
            _StagehandsSession,
        )
        self._initial_manufacturer_data = (
            dict(manufacturer_data) if manufacturer_data is not None else None
        )
        self._link: _Link | None = None
        self._private_write = False

    def _format_command_trace_payload(self, command: bytes) -> dict[str, Any] | None:
        """Redact V2 HMAC responses and user-typed registration names from command traces."""
        if self._private_write:
            return {"redacted": True, "length": len(command)}
        return super()._format_command_trace_payload(command)

    @property
    def control_characteristic_uuid(self) -> str:
        if self._link is not None and self._link.v2:
            return codec.UNIFIED_V2_WRITE
        return codec.MOTOR_V1_WRITE

    @property
    def requires_notification_channel(self) -> bool:
        return True

    @property
    def supports_single_address_pairing(self) -> bool:
        return False

    @property
    def supports_motor_control(self) -> bool:
        return True

    @property
    def supports_preset_flat(self) -> bool:
        return False

    @property
    def supports_memory_presets(self) -> bool:
        return False

    @property
    def supports_memory_programming(self) -> bool:
        return False

    @property
    def supports_lights(self) -> bool:
        return True

    @property
    def supports_discrete_light_control(self) -> bool:
        return True

    @property
    def supports_light_state_feedback(self) -> bool:
        return True

    @property
    def supports_light_color_control(self) -> bool:
        return True

    @property
    def supported_color_mode(self) -> str:
        return "rgb"

    @property
    def default_light_rgb_color(self) -> tuple[int, int, int]:
        return codec.DEFAULT_CUSTOM_MOOD_RGB

    @property
    def current_light_rgb_color(self) -> tuple[int, int, int] | None:
        link = self._link
        return link.reported_mood_rgb if link is not None else None

    @property
    def supports_rgb_turn_on(self) -> bool:
        return True

    @property
    def publishes_rgb_light_state(self) -> bool:
        return True

    @property
    def preserves_unknown_rgb_power(self) -> bool:
        return True

    @property
    def reads_light_state_on_connect(self) -> bool:
        return True

    @property
    def supports_light_level_control(self) -> bool:
        return True

    @property
    def light_level_min(self) -> int:
        return 0

    @property
    def light_level_max(self) -> int:
        return 100

    @property
    def position_number_specs(self) -> tuple[()]:
        # Position is reported via telemetry, but firmware has no target-position seek command.
        return ()

    @property
    def diagnostic_read_exclusions(self) -> frozenset[str]:
        """Keep auth, serial, dormant 2201 log read, and Wi-Fi out of diagnostic reads."""
        return frozenset(
            {
                codec.AUTH_NONCE_READ,
                codec.AUTH_STATUS_READ,
                codec.DIS_SERIAL,
                codec.EVENT_LOG_NOTIFY,
                codec.WIFI_CHAR,
            }
        )

    @property
    def protocol_diagnostics(self) -> dict[str, Any]:
        """Return safe connection and protocol state without PII or auth material."""
        link = self._link
        if link is None or not link.is_current():
            return {"model": self.model.key}
        return {
            "model": self.model.key,
            "transport": "P2" if link.v2 else "P1",
            "authenticated": link.authenticated,
            "pairing_mode": link.pairing_mode.value,
            "led_on_off_encoding": link.encoding.value,
            "firmware": link.firmware.raw if link.firmware is not None else None,
            "protocol_version": (
                link.firmware.protocol_version if link.firmware is not None else None
            ),
            "initial_sync_done": link.initial_sync_done,
            "raw_position_pct": link.raw_pos_pct,
            "device_position": link.device_position if link.position_known else None,
            "motion_code": link.motion_code,
            "error_code": link.last_error_code,
            "estop_active": link.estop_active,
            "registered_user_count": link.registered_user_count,
        }

    # ---- Connection Lifecycle ----

    async def async_on_connect(self, session: ControllerSession) -> None:
        """Discover transport, subscribe notifications, read FW, authenticate, and sync state."""
        self._link = None
        client = session.client
        if client is None or not session.is_current() or client.services is None:
            raise BedNotConnectedError

        service_uuids = {svc.uuid.lower() for svc in client.services}
        v2_char = _find_char(client, codec.UNIFIED_V2_SERVICE, codec.UNIFIED_V2_WRITE)
        v2 = _is_writable(v2_char)
        motor_v1_char = _find_char(client, codec.MOTOR_V1_SERVICE, codec.MOTOR_V1_WRITE)
        led_v1_char = _find_char(client, codec.LED_SERVICE, codec.LED_WRITE)
        motor_char = v2_char if v2 else (motor_v1_char if _is_writable(motor_v1_char) else None)
        led_char = v2_char if v2 else (led_v1_char if _is_writable(led_v1_char) else None)

        if not (service_uuids & app.APP_SERVICES) or (motor_char is None and led_char is None):
            raise BedNotConnectedError("stagehands_gatt_missing")

        link = _Link(
            client=client,
            is_current=session.is_current,
            v2=v2,
            motor_char=motor_char,
            led_char=led_char,
            led_status_char=_find_char(client, codec.LED_SERVICE, codec.LED_STATUS),
            device_status_char=_find_char(
                client, codec.DEVICE_STATUS_SERVICE, codec.DEVICE_STATUS
            ),
            event_log_char=_find_char(client, codec.EVENT_LOG_SERVICE, codec.EVENT_LOG_NOTIFY),
            user_name_char=_find_char(client, codec.AUTH_USER_SERVICE, codec.USER_NAME_WRITE),
            user_list_char=_find_char(client, codec.AUTH_USER_SERVICE, codec.USER_LIST_NOTIFY),
            auth_nonce_char=_find_char(client, codec.AUTH_USER_SERVICE, codec.AUTH_NONCE_READ),
            auth_hmac_char=_find_char(client, codec.AUTH_USER_SERVICE, codec.AUTH_HMAC_WRITE),
            auth_status_char=_find_char(client, codec.AUTH_USER_SERVICE, codec.AUTH_STATUS_READ),
            dis_serial_char=_find_char(client, codec.DIS_SERVICE, codec.DIS_SERIAL),
            dis_fw_char=_find_char(client, codec.DIS_SERVICE, codec.DIS_FW_REV),
            pairing_mode=_read_pairing_mode(
                self._coordinator, self._initial_manufacturer_data
            ),
        )
        self._link = link

        try:
            if link.pairing_mode is PairingMode.PAIRING_ACTIVE:
                await session.async_require_native_bond()
            await session.async_start_notify()
            await self._read_firmware_revision(link)
            await self._authenticate_if_required(link)
            await self._read_initial_led_status(link)
            await self._read_initial_device_status(link)
        except BaseException:
            await self._cleanup_link(link)
            raise

    async def async_read_device_info(self, session: ControllerSession) -> bool:
        """DIS firmware and serial reads are owned by the startup handshake."""
        return True

    async def start_notify(self, callback: Callable[[str, float], None] | None = None) -> None:
        await super().start_notify(callback)
        link = self._link
        if link is None or not link.is_current() or self.client is not link.client:
            raise BedNotConnectedError

        # Essential CCCD subscriptions: Event Log (2201), LED Status (0002), and
        # Device Status (501a8cf5...0001) ONLY when notify-only (lacks READ).
        essential: list[
            tuple[BleakGATTCharacteristic | None, Callable[[BleakGATTCharacteristic, bytearray], None]]
        ] = [
            (
                link.event_log_char if _is_notifiable(link.event_log_char) else None,
                lambda _sender, data, lnk=link: self._on_event_log(lnk, bytes(data)),
            ),
            (
                link.led_status_char if _is_notifiable(link.led_status_char) else None,
                lambda _sender, data, lnk=link: self._on_led_status(lnk, bytes(data)),
            ),
        ]
        if (
            link.device_status_char is not None
            and _is_notifiable(link.device_status_char)
            and not _is_readable(link.device_status_char)
        ):
            essential.append(
                (
                    link.device_status_char,
                    lambda _sender, data, lnk=link: self._on_device_status_notify(
                        lnk, bytes(data)
                    ),
                )
            )

        for char, handler in essential:
            if char is None or char in link.subscribed:
                continue
            is_status = char is link.device_status_char
            if is_status:
                link.device_status_subscribed = True
            try:
                async with asyncio.timeout(app.STATUS_READ_TIMEOUT_S), self._ble_lock:
                    await link.client.start_notify(char, handler)
                    link.subscribed.append(char)
            except (BleakError, TimeoutError) as err:
                if is_status:
                    link.device_status_subscribed = False
                if isinstance(err, BleakError) and is_ble_authentication_error(err):
                    raise
                raise BedNotConnectedError("stagehands_notify_failed") from err

        # Non-essential CCCD subscriptions: User List TLV (0402) and optional 0401 notify.
        non_essential: list[
            tuple[BleakGATTCharacteristic | None, Callable[[BleakGATTCharacteristic, bytearray], None]]
        ] = [
            (
                link.user_list_char if _is_notifiable(link.user_list_char) else None,
                lambda _sender, data, lnk=link: self._on_user_list(lnk, bytes(data)),
            ),
            (
                link.user_name_char if _is_notifiable(link.user_name_char) else None,
                lambda _sender, data, lnk=link: self._on_user_name_notify(lnk, bytes(data)),
            ),
        ]
        for char, handler in non_essential:
            if char is None or char in link.subscribed:
                continue
            with suppress(BleakError, TimeoutError):
                async with asyncio.timeout(app.STATUS_READ_TIMEOUT_S), self._ble_lock:
                    await link.client.start_notify(char, handler)
                link.subscribed.append(char)

    async def stop_notify(self) -> None:
        await super().stop_notify()
        if (link := self._link) is not None:
            await self._unsubscribe_all(link)

    def on_disconnect(self) -> None:
        link, self._link = self._link, None
        if link is not None and link.unsub_task is not None and not link.unsub_task.done():
            link.unsub_task.cancel()
        self._clear_connection_state()

    async def _cleanup_link(self, link: _Link) -> None:
        if self._link is link:
            self._link = None
        await self._unsubscribe_all(link)
        self._clear_connection_state()

    async def _unsubscribe_all(self, link: _Link) -> None:
        if link.unsub_task is not None:
            if not link.unsub_task.done():
                link.unsub_task.cancel()
            await asyncio.gather(link.unsub_task, return_exceptions=True)
            link.unsub_task = None
        if not link.client.is_connected:
            link.subscribed.clear()
            link.device_status_subscribed = False
            return
        for char in list(link.subscribed):
            with suppress(BleakError, TimeoutError):
                async with self._ble_lock:
                    await link.client.stop_notify(char)
        link.subscribed.clear()
        link.device_status_subscribed = False

    def _clear_connection_state(self) -> None:
        updates: list[StateUpdate] = [
            MOTION_STATE(None),
            CLOSED_STATE(None),
            UNDER_BED_LIGHTS_ON(None),
            LIGHT_LEVEL(None),
            UNDER_BED_LIGHTS_RGB(None),
            MAIN_LIGHT_ON(None),
            MAIN_LIGHT_BRIGHTNESS(None),
            MOOD_LIGHT_ON(None),
            MOOD_LIGHT_BRIGHTNESS(None),
            MOOD_PRESET(None),
            FAULT(None),
            EMERGENCY_STOP(None),
            REGISTERED_USERS(None),
        ]
        if self.model.has_head_light:
            updates.extend((HEAD_LIGHT_ON(None), HEAD_LIGHT_BRIGHTNESS(None)))
        self.forward_controller_state_updates(*updates)

    def _live(self, *, require_auth: bool = True) -> _Link:
        link = self._link
        if (
            link is None
            or self.client is not link.client
            or not link.client.is_connected
            or not link.is_current()
        ):
            raise BedNotConnectedError
        if require_auth and not link.authenticated:
            raise BedNotConnectedError("stagehands_auth_failed")
        return link

    async def _read_char(
        self, link: _Link, char: BleakGATTCharacteristic, *, timeout_s: float
    ) -> bytes:
        async with asyncio.timeout(timeout_s), self._ble_lock:
            if self._link is not link or not link.is_current() or not link.client.is_connected:
                raise BedNotConnectedError
            return bytes(await link.client.read_gatt_char(char))

    async def _read_firmware_revision(self, link: _Link) -> None:
        if not _is_readable(link.dis_fw_char):
            return
        assert link.dis_fw_char is not None
        try:
            raw = await self._read_char(link, link.dis_fw_char, timeout_s=app.STATUS_READ_TIMEOUT_S)
        except (BleakError, TimeoutError) as err:
            if isinstance(err, BleakError) and is_ble_authentication_error(err):
                raise
            _LOGGER.debug("Could not read Stagehands firmware revision", exc_info=True)
            return
        info = codec.parse_firmware_revision(raw)
        previous_encoding = link.encoding
        link.firmware = info
        link.encoding = info.encoding
        self.forward_controller_state_update(FIRMWARE, info.raw or None)
        if link.raw_led_status is not None and link.encoding is not previous_encoding:
            self._apply_led_status(link, link.raw_led_status)

    async def _authenticate_if_required(self, link: _Link) -> None:
        if link.auth_nonce_char is None or link.auth_hmac_char is None:
            link.authenticated = True
            return
        if (
            not _is_readable(link.dis_serial_char)
            or not _is_readable(link.auth_nonce_char)
            or not _is_writable(link.auth_hmac_char)
        ):
            raise BedNotConnectedError("stagehands_auth_failed")
        assert link.dis_serial_char is not None
        try:
            raw_serial = await self._read_char(
                link, link.dis_serial_char, timeout_s=app.AUTH_IO_TIMEOUT_S
            )
            serial = codec.parse_serial(raw_serial)
            if not serial:
                raise BedNotConnectedError("stagehands_auth_failed")
            nonce = await self._read_char(
                link, link.auth_nonce_char, timeout_s=app.AUTH_IO_TIMEOUT_S
            )
            if len(nonce) != codec.AUTH_NONCE_LEN:
                raise BedNotConnectedError("stagehands_auth_failed")
            digest = codec.auth_hmac(serial, nonce)
            await self._write_to(
                link,
                link.auth_hmac_char,
                digest,
                cancel=asyncio.Event(),
                track_command_write=False,
                write_timeout=app.AUTH_IO_TIMEOUT_S,
                private=True,
            )
            if _is_readable(link.auth_status_char):
                assert link.auth_status_char is not None
                status = await self._read_char(
                    link, link.auth_status_char, timeout_s=app.AUTH_IO_TIMEOUT_S
                )
                if not status or status[0] != 1:
                    raise BedNotConnectedError("stagehands_auth_failed")
        except BedNotConnectedError:
            raise
        except (BleakError, TimeoutError, ValueError) as err:
            if isinstance(err, BleakError) and is_ble_authentication_error(err):
                raise
            raise BedNotConnectedError("stagehands_auth_failed") from err
        link.authenticated = True

    async def _read_initial_led_status(self, link: _Link) -> None:
        if not _is_readable(link.led_status_char):
            return
        assert link.led_status_char is not None
        try:
            data = await self._read_char(
                link, link.led_status_char, timeout_s=app.STATUS_READ_TIMEOUT_S
            )
        except (BleakError, TimeoutError) as err:
            if isinstance(err, BleakError) and is_ble_authentication_error(err):
                raise
            _LOGGER.debug("Could not read initial Stagehands LED status", exc_info=True)
            return
        self._apply_led_status(link, data)

    async def _read_initial_device_status(self, link: _Link) -> None:
        if not _is_readable(link.device_status_char) or link.initial_sync_done:
            return
        assert link.device_status_char is not None
        try:
            data = await self._read_char(
                link, link.device_status_char, timeout_s=app.STATUS_READ_TIMEOUT_S
            )
        except (BleakError, TimeoutError) as err:
            if isinstance(err, BleakError) and is_ble_authentication_error(err):
                raise
            _LOGGER.debug("Could not read initial Stagehands device status", exc_info=True)
            return
        self._apply_device_status(link, data)

    # ---- Notification Handlers ----

    def _on_led_status(self, link: _Link, data: bytes) -> None:
        if self._link is not link or not link.is_current():
            return
        self.forward_raw_notification(codec.LED_STATUS, data)
        self._apply_led_status(link, data)

    def _apply_led_status(self, link: _Link, data: bytes) -> None:
        link.raw_led_status = data
        parsed = codec.parse_led_status(data, link.encoding)
        if parsed is None:
            return
        link.led_status = parsed
        link.status_generation += 1
        for channel, status in parsed.channels.items():
            link.channel_state[channel] = (status.is_on, status.brightness)
            if status.brightness > 0:
                self._session.brightness_before_off[channel] = status.brightness
        preset = _INDEX_TO_PRESET.get(parsed.color_index)
        if preset is not None:
            link.mood_preset = preset
        if parsed.mood_rgb is not None:
            link.reported_mood_rgb = parsed.mood_rgb
            if parsed.color_index == 2:
                self._session.custom_mood_rgb = parsed.mood_rgb
        self._publish_light_states(link)

    def _on_device_status_notify(self, link: _Link, data: bytes) -> None:
        if self._link is not link or not link.is_current():
            return
        self.forward_raw_notification(codec.DEVICE_STATUS, data)
        if link.initial_sync_done:
            return
        if self._apply_device_status(link, data) and link.device_status_subscribed:
            link.device_status_subscribed = False
            char = link.device_status_char
            if char is not None and link.unsub_task is None:
                link.unsub_task = asyncio.create_task(self._unsubscribe_one_shot(link, char))

    async def _unsubscribe_one_shot(self, link: _Link, char: BleakGATTCharacteristic) -> None:
        with suppress(BleakError, TimeoutError):
            async with self._ble_lock:
                if self._link is link and link.client.is_connected and char in link.subscribed:
                    await link.client.stop_notify(char)
                    link.subscribed.remove(char)

    def _apply_device_status(self, link: _Link, data: bytes) -> bool:
        if link.initial_sync_done:
            return False
        parsed = codec.parse_device_status_tlv(data, inverted=self.model.inverted_position)
        if parsed is None:
            return False
        link.initial_sync_done = True
        self._apply_motion_and_position(
            link,
            motion_code=parsed.motion_code,
            raw_pos_pct=parsed.raw_pos_pct,
            position_ratio=parsed.position_ratio,
        )
        return True

    def _on_event_log(self, link: _Link, data: bytes) -> None:
        if self._link is not link or not link.is_current():
            return
        self.forward_raw_notification(codec.EVENT_LOG_NOTIFY, data)
        event = codec.parse_event_notification(data, inverted=self.model.inverted_position)
        if event is None:
            return
        if (
            event.motion_code is not None
            and event.raw_pos_pct is not None
            and event.position_ratio is not None
        ):
            self._apply_motion_and_position(
                link,
                motion_code=event.motion_code,
                raw_pos_pct=event.raw_pos_pct,
                position_ratio=event.position_ratio,
            )
        updates: list[StateUpdate] = []
        if event.error_code is not None:
            link.last_error_code = event.error_code
            updates.append(FAULT(app.FAULT_STATES.get(event.error_code, "device_error")))
            if event.error_code == ErrorCode.ESTOP_ACTIVATED:
                link.estop_active = True
                updates.append(EMERGENCY_STOP(True))
            elif event.error_code == ErrorCode.NONE:
                link.estop_active = False
                updates.append(EMERGENCY_STOP(False))
        elif event.estop:
            link.estop_active = True
            link.last_error_code = ErrorCode.ESTOP_ACTIVATED
            updates.extend((EMERGENCY_STOP(True), FAULT("estop_activated")))
        if updates:
            self.forward_controller_state_updates(*updates)

    def _apply_motion_and_position(
        self,
        link: _Link,
        *,
        motion_code: int,
        raw_pos_pct: int,
        position_ratio: float,
    ) -> None:
        previous_main = app.resolve_main_light_channels(self.model, link.device_position)[0]
        link.motion_code = motion_code
        link.raw_pos_pct = raw_pos_pct
        link.device_position = position_ratio
        link.position_known = True

        cover_pct = float(codec.clamp_pct(raw_pos_pct))
        if self._notify_callback is not None:
            self._notify_callback(self.model.cover_key, cover_pct)

        motion_str: str | None
        closed: bool | None
        if motion_code == MotionCode.OPENING:
            motion_str, closed = "opening", False
        elif motion_code == MotionCode.CLOSING:
            motion_str, closed = "closing", False
        elif motion_code == MotionCode.CLOSED:
            motion_str, closed = "stopped", True
        elif motion_code == MotionCode.OPEN:
            motion_str, closed = "stopped", False
        else:
            motion_str, closed = None, None

        self.forward_controller_state_updates(MOTION_STATE(motion_str), CLOSED_STATE(closed))

        new_main = app.resolve_main_light_channels(self.model, link.device_position)[0]
        if new_main is not previous_main and link.channel_state:
            self._publish_light_states(link)

    def _on_user_list(self, link: _Link, data: bytes) -> None:
        if self._link is not link or not link.is_current():
            return
        # Registered user entries contain user names and MAC addresses; never log raw hex.
        self.forward_raw_notification(codec.USER_LIST_NOTIFY, data, log_payload=False)
        users = codec.parse_user_list_tlv(data)
        link.registered_user_count = len(users)
        self.forward_controller_state_update(REGISTERED_USERS, link.registered_user_count)

    def _on_user_name_notify(self, link: _Link, data: bytes) -> None:
        if self._link is not link or not link.is_current():
            return
        self.forward_raw_notification(codec.USER_NAME_WRITE, data, log_payload=False)

    def _build_light_updates(self, link: _Link) -> list[StateUpdate]:
        main_ch = app.resolve_main_light_channels(self.model, link.device_position)[0]
        main_info = link.channel_state.get(main_ch)
        mood_info = link.channel_state.get(LightChannel.MOOD)
        updates: list[StateUpdate] = [
            MAIN_LIGHT_ON(main_info[0] if main_info is not None else None),
            MAIN_LIGHT_BRIGHTNESS(main_info[1] if main_info is not None else None),
            MOOD_LIGHT_ON(mood_info[0] if mood_info is not None else None),
            MOOD_LIGHT_BRIGHTNESS(mood_info[1] if mood_info is not None else None),
        ]
        if self.model.has_head_light:
            head_info = link.channel_state.get(LightChannel.HEAD)
            updates.extend(
                (
                    HEAD_LIGHT_ON(head_info[0] if head_info is not None else None),
                    HEAD_LIGHT_BRIGHTNESS(head_info[1] if head_info is not None else None),
                )
            )
        known = [
            link.channel_state[ch]
            for ch in self.model.restore_channels
            if ch in link.channel_state
        ]
        if known:
            any_on = any(is_on for is_on, _ in known)
            on_levels = [br for is_on, br in known if is_on]
            level = round(sum(on_levels) / len(on_levels)) if on_levels else 0
            updates.extend((UNDER_BED_LIGHTS_ON(any_on), LIGHT_LEVEL(level)))
        if link.mood_preset is not None:
            updates.append(MOOD_PRESET(link.mood_preset))
        if link.reported_mood_rgb is not None:
            updates.append(UNDER_BED_LIGHTS_RGB(link.reported_mood_rgb))
        return updates

    def _publish_light_states(self, link: _Link) -> None:
        self.forward_controller_state_updates(*self._build_light_updates(link))

    # ---- Low-Level GATT Write ----

    async def _write_to(
        self,
        link: _Link,
        char: BleakGATTCharacteristic,
        data: bytes,
        *,
        cancel: asyncio.Event | None = None,
        track_command_write: bool = True,
        write_timeout: float = app.CONTROL_WRITE_TIMEOUT_S,
        private: bool = False,
        on_write: Callable[[], None] | None = None,
    ) -> None:
        def check_link() -> None:
            if self._live(require_auth=track_command_write) is not link:
                raise BedNotConnectedError

        previous_private = self._private_write
        self._private_write = private
        try:
            await self._write_gatt_with_retry(
                char.uuid,
                data,
                cancel_event=self._coordinator.cancel_command if cancel is None else cancel,
                response="write" in char.properties,
                characteristic=char,
                expected_client=link.client,
                before_write=check_link,
                track_command_write=track_command_write,
                settle_write=True,
                write_timeout=write_timeout,
                on_write=on_write,
            )
        finally:
            self._private_write = previous_private

    async def write_command(
        self,
        command: bytes,
        repeat_count: int = 1,
        repeat_delay_ms: int = 100,
        cancel_event: asyncio.Event | None = None,
    ) -> None:
        raise self.not_supported("raw writes")

    # ---- Motor Control ----

    async def send_motor(self, action: MotorCommand, *, cancel: asyncio.Event | None = None) -> None:
        """Send a single-shot motor command (Open, Close, or Stop)."""
        link = self._live()
        if link.motor_char is None:
            raise BedNotConnectedError("stagehands_gatt_missing")
        await self._write_to(
            link,
            link.motor_char,
            codec.mux_motor(action, v2=link.v2),
            cancel=cancel,
        )

    async def stop_all(self) -> None:
        """Send explicit STOP with a fresh cancel event so cancellation cannot suppress it."""
        await self.send_motor(MotorCommand.STOP, cancel=asyncio.Event())

    def validate_timed_movement(self, motor: str, direction: str, duration_ms: int) -> None:
        raise self.not_supported("timed movement")

    async def read_positions(self, motor_count: int = 2) -> None:
        """Perform conditional initial Device Status read (``A0.d0``) if not yet synced."""
        del motor_count
        link = self._link
        if link is None or not link.authenticated or link.initial_sync_done:
            return
        await self._read_initial_device_status(link)

    # ---- Lighting Control ----

    def _require_led_char(self, link: _Link) -> BleakGATTCharacteristic:
        if link.led_char is None:
            raise BedNotConnectedError("stagehands_gatt_missing")
        return link.led_char

    def _any_light_on(self, link: _Link) -> bool:
        return any(
            link.channel_state[ch][0]
            for ch in self.model.restore_channels
            if ch in link.channel_state
        )

    @staticmethod
    def _validate_rgb(rgb_color: tuple[int, int, int]) -> tuple[int, int, int]:
        r, g, b = rgb_color
        if any(isinstance(c, bool) or not 0 <= c <= 255 for c in (r, g, b)):
            raise invalid("stagehands_invalid_rgb")
        return (int(r), int(g), int(b))

    async def _send_all_lights_power(self, is_on: bool) -> None:
        """All-lights power and ``NONE``-firmware brightness restore (``A0.U``)."""
        link = self._live()
        led_char = self._require_led_char(link)
        explicit = link.encoding.supports_explicit_on_off
        saved_levels = self._session.brightness_before_off
        if not is_on and not explicit:
            for ch in self.model.restore_channels:
                info = link.channel_state.get(ch)
                if info is not None and info[1] > 0:
                    saved_levels[ch] = info[1]
        frames = codec.all_lights_power_frames(
            self.model.restore_channels,
            is_on,
            explicit_on_off=explicit,
            brightness_before_off=saved_levels,
            v2=link.v2,
        )
        gen = link.status_generation

        def apply_optimistic() -> None:
            if self._link is not link or link.status_generation != gen:
                return
            for ch in self.model.restore_channels:
                prior = link.channel_state.get(ch)
                if not is_on:
                    br = 0 if not explicit else (prior[1] if prior is not None else 0)
                    link.channel_state[ch] = (False, br)
                elif not explicit:
                    saved = saved_levels.get(ch, 0)
                    restored = saved if saved > 0 else 100
                    link.channel_state[ch] = (True, restored)
                else:
                    br = prior[1] if prior is not None and prior[1] > 0 else 100
                    link.channel_state[ch] = (True, br)

        projected_state = dict(link.channel_state)
        for ch in self.model.restore_channels:
            prior = projected_state.get(ch)
            if not is_on:
                br = 0 if not explicit else (prior[1] if prior is not None else 0)
                projected_state[ch] = (False, br)
            elif not explicit:
                saved = saved_levels.get(ch, 0)
                projected_state[ch] = (True, saved if saved > 0 else 100)
            else:
                br = prior[1] if prior is not None and prior[1] > 0 else 100
                projected_state[ch] = (True, br)
        updates = self._projected_updates(link, projected_state)

        with self.sent_state(
            *updates,
            is_current=lambda: self._link is link and link.status_generation == gen,
        ):
            for idx, frame in enumerate(frames):
                await self._write_to(
                    link,
                    led_char,
                    frame,
                    on_write=apply_optimistic if idx == len(frames) - 1 else None,
                )

    async def lights_on(self) -> None:
        await self._send_all_lights_power(True)

    async def lights_off(self) -> None:
        await self._send_all_lights_power(False)

    async def lights_on_rgb(
        self, rgb_color: tuple[int, int, int] | None, level: int | None
    ) -> None:
        """Apply an HA ``light.turn_on`` request (power, optional RGB, optional level)."""
        rgb = self._validate_rgb(rgb_color) if rgb_color is not None else None
        if level is not None and (isinstance(level, bool) or not 0 <= level <= 100):
            raise invalid("stagehands_invalid_brightness")
        link = self._live()
        if level is not None:
            if rgb is not None:
                await self.set_light_color(rgb)
                if self._coordinator.cancel_command.is_set():
                    note_frame_skipped()
                    return
            await self.set_light_level(level)
            return
        if rgb is not None:
            if not self._any_light_on(link):
                await self._send_all_lights_power(True)
                if self._coordinator.cancel_command.is_set():
                    note_frame_skipped()
                    return
            await self.set_light_color(rgb)
            return
        await self._send_all_lights_power(True)

    async def set_light_color_with_level(
        self, rgb_color: tuple[int, int, int], level: int
    ) -> None:
        await self.lights_on_rgb(rgb_color, level)

    async def set_light_level(self, level: int) -> None:
        """All-lights brightness (``DeviceControlViewModel.w``)."""
        if isinstance(level, bool) or not 0 <= level <= 100:
            raise invalid("stagehands_invalid_brightness")
        link = self._live()
        led_char = self._require_led_char(link)
        explicit = link.encoding.supports_explicit_on_off
        frames = codec.all_lights_brightness_frames(
            self.model.all_brightness_checked_channels,
            level,
            link.channel_state,
            explicit_on_off=explicit,
            v2=link.v2,
        )
        gen = link.status_generation

        def apply_optimistic() -> None:
            if self._link is not link or link.status_generation != gen:
                return
            for ch in self.model.restore_channels:
                if level == 0:
                    prior = link.channel_state.get(ch)
                    br = 0 if not explicit else (prior[1] if prior is not None else 0)
                    link.channel_state[ch] = (False, br)
                else:
                    link.channel_state[ch] = (True, level)
                    self._session.brightness_before_off[ch] = level

        projected_state = dict(link.channel_state)
        for ch in self.model.restore_channels:
            if level == 0:
                prior = projected_state.get(ch)
                br = 0 if not explicit else (prior[1] if prior is not None else 0)
                projected_state[ch] = (False, br)
            else:
                projected_state[ch] = (True, level)
        updates = self._projected_updates(link, projected_state)

        with self.sent_state(
            *updates,
            is_current=lambda: self._link is link and link.status_generation == gen,
        ):
            for idx, frame in enumerate(frames):
                await self._write_to(
                    link,
                    led_char,
                    frame,
                    on_write=apply_optimistic if idx == len(frames) - 1 else None,
                )

    def _resolve_role_targets(self, link: _Link, role: str) -> tuple[LightChannel, ...]:
        if role == "main":
            return app.resolve_main_light_channels(self.model, link.device_position)
        if role == "mood":
            return (LightChannel.MOOD,)
        if role == "head" and self.model.has_head_light:
            return (LightChannel.HEAD,)
        raise self.not_supported(f"{role} light")

    async def set_channel_power(self, role: str, is_on: bool) -> None:
        """Individual channel toggle (``r5/i3``): plain ``01 ch st`` even on ``NONE`` FW."""
        link = self._live()
        led_char = self._require_led_char(link)
        targets = self._resolve_role_targets(link, role)
        frames = tuple(codec.led_power(ch, is_on, v2=link.v2) for ch in targets)
        gen = link.status_generation

        def apply_optimistic() -> None:
            if self._link is not link or link.status_generation != gen:
                return
            for ch in targets:
                prior = link.channel_state.get(ch)
                br = prior[1] if prior is not None else (100 if is_on else 0)
                link.channel_state[ch] = (is_on, br)

        projected_state = dict(link.channel_state)
        for ch in targets:
            prior = projected_state.get(ch)
            br = prior[1] if prior is not None else (100 if is_on else 0)
            projected_state[ch] = (is_on, br)
        updates = self._projected_updates(link, projected_state)

        with self.sent_state(
            *updates,
            is_current=lambda: self._link is link and link.status_generation == gen,
        ):
            for idx, frame in enumerate(frames):
                await self._write_to(
                    link,
                    led_char,
                    frame,
                    on_write=apply_optimistic if idx == len(frames) - 1 else None,
                )

    async def set_channel_brightness(self, role: str, pct: int) -> None:
        """Individual channel brightness (``r5/Y2 -> r5/X2``)."""
        if isinstance(pct, bool) or not 0 <= pct <= 100:
            raise invalid("stagehands_invalid_brightness")
        link = self._live()
        led_char = self._require_led_char(link)
        targets = self._resolve_role_targets(link, role)
        explicit = link.encoding.supports_explicit_on_off
        frames = codec.channel_brightness_frames(
            targets,
            pct,
            link.channel_state,
            explicit_on_off=explicit,
            v2=link.v2,
        )
        gen = link.status_generation

        def apply_optimistic() -> None:
            if self._link is not link or link.status_generation != gen:
                return
            for ch in targets:
                if pct == 0:
                    prior = link.channel_state.get(ch)
                    br = 0 if not explicit else (prior[1] if prior is not None else 0)
                    link.channel_state[ch] = (False, br)
                else:
                    link.channel_state[ch] = (True, pct)
                    self._session.brightness_before_off[ch] = pct

        projected_state = dict(link.channel_state)
        for ch in targets:
            if pct == 0:
                prior = projected_state.get(ch)
                br = 0 if not explicit else (prior[1] if prior is not None else 0)
                projected_state[ch] = (False, br)
            else:
                projected_state[ch] = (True, pct)
        updates = self._projected_updates(link, projected_state)

        with self.sent_state(
            *updates,
            is_current=lambda: self._link is link and link.status_generation == gen,
        ):
            for idx, frame in enumerate(frames):
                await self._write_to(
                    link,
                    led_char,
                    frame,
                    on_write=apply_optimistic if idx == len(frames) - 1 else None,
                )

    async def set_light_color(self, rgb_color: tuple[int, int, int]) -> None:
        """Set custom mood RGB color (``A0.W``: ``04 02 R G B``)."""
        rgb = self._validate_rgb(rgb_color)
        link = self._live()
        led_char = self._require_led_char(link)
        gen = link.status_generation

        def apply_optimistic() -> None:
            if self._link is not link or link.status_generation != gen:
                return
            self._session.custom_mood_rgb = rgb
            link.reported_mood_rgb = rgb
            link.mood_preset = app.MOOD_PRESET_CUSTOM

        with self.sent_state(
            UNDER_BED_LIGHTS_RGB(rgb),
            MOOD_PRESET(app.MOOD_PRESET_CUSTOM),
            is_current=lambda: self._link is link and link.status_generation == gen,
        ):
            await self._write_to(
                link,
                led_char,
                codec.led_mood_rgb(*rgb, v2=link.v2),
                on_write=apply_optimistic,
            )

    async def set_mood_preset(self, option: str) -> None:
        """Select Mood tab: White (``03 00``), Warm (``03 01``), or Custom (``04 02 R G B``)."""
        if option not in app.MOOD_PRESET_OPTIONS:
            raise invalid("option_unavailable")
        link = self._live()
        led_char = self._require_led_char(link)
        gen = link.status_generation
        if option == app.MOOD_PRESET_CUSTOM:
            rgb = (
                self._session.custom_mood_rgb
                if self._session.custom_mood_rgb is not None
                else codec.DEFAULT_CUSTOM_MOOD_RGB
            )
            await self.set_light_color(rgb)
            return

        preset = _PRESET_TO_WIRE[option]

        def apply_optimistic() -> None:
            if self._link is not link or link.status_generation != gen:
                return
            link.mood_preset = option

        with self.sent_state(
            MOOD_PRESET(option),
            is_current=lambda: self._link is link and link.status_generation == gen,
        ):
            await self._write_to(
                link,
                led_char,
                codec.led_mood_preset(preset, v2=link.v2),
                on_write=apply_optimistic,
            )

    def _projected_updates(
        self, link: _Link, projected_channels: dict[LightChannel, tuple[bool, int]]
    ) -> list[StateUpdate]:
        main_ch = app.resolve_main_light_channels(self.model, link.device_position)[0]
        main_info = projected_channels.get(main_ch)
        mood_info = projected_channels.get(LightChannel.MOOD)
        updates: list[StateUpdate] = [
            MAIN_LIGHT_ON(main_info[0] if main_info is not None else None),
            MAIN_LIGHT_BRIGHTNESS(main_info[1] if main_info is not None else None),
            MOOD_LIGHT_ON(mood_info[0] if mood_info is not None else None),
            MOOD_LIGHT_BRIGHTNESS(mood_info[1] if mood_info is not None else None),
        ]
        if self.model.has_head_light:
            head_info = projected_channels.get(LightChannel.HEAD)
            updates.extend(
                (
                    HEAD_LIGHT_ON(head_info[0] if head_info is not None else None),
                    HEAD_LIGHT_BRIGHTNESS(head_info[1] if head_info is not None else None),
                )
            )
        known = [
            projected_channels[ch]
            for ch in self.model.restore_channels
            if ch in projected_channels
        ]
        if known:
            any_on = any(is_on for is_on, _ in known)
            on_levels = [br for is_on, br in known if is_on]
            level = round(sum(on_levels) / len(on_levels)) if on_levels else 0
            updates.extend((UNDER_BED_LIGHTS_ON(any_on), LIGHT_LEVEL(level)))
        return updates

    # ---- Registration Username & Diagnostic Refresh ----

    async def register_user(self, name: str) -> None:
        """Write a registration user name (max 32 UTF-8 bytes) to ``cc9762a6...0401``."""
        cleaned = name.strip()
        encoded = cleaned.encode("utf-8")
        if not cleaned or len(encoded) > codec.MAX_USER_NAME_BYTES:
            raise invalid("stagehands_invalid_user_name")
        link = self._live()
        if not _is_writable(link.user_name_char):
            raise self.not_supported("user registration")
        assert link.user_name_char is not None
        await self._write_to(
            link,
            link.user_name_char,
            codec.encode_user_name(cleaned),
            write_timeout=app.AUTH_IO_TIMEOUT_S,
            private=True,
        )

    async def refresh_status(self) -> None:
        """Refresh LED status (``0002``) and conditional initial Device Status (``A0.d0``)."""
        link = self._live()
        await self._read_initial_led_status(link)
        if not link.initial_sync_done:
            await self._read_initial_device_status(link)

    # ---- Entity Specs ----

    @property
    def motor_control_specs(self) -> tuple[MotorControlSpec, ...]:
        return (
            MotorControlSpec(
                self.model.cover_key,
                self.model.cover_translation_key,
                lambda ctrl: require_controller(ctrl, StagehandsController).send_motor(
                    MotorCommand.OPEN
                ),
                lambda ctrl: require_controller(ctrl, StagehandsController).send_motor(
                    MotorCommand.CLOSE
                ),
                lambda ctrl: ctrl.stop_all(),
                position_key=self.model.cover_key,
                max_angle=100,
                stop_scope="side",
                motion_state=MOTION_STATE,
                closed_state=CLOSED_STATE,
                icon=self.model.cover_icon,
                single_press=True,
            ),
        )

    @property
    def controller_switch_specs(self) -> tuple[ControllerSwitchSpec, ...]:
        specs = [
            ControllerSwitchSpec(
                "stagehands_main_light",
                "stagehands_main_light",
                lambda c, on: require_controller(c, StagehandsController).set_channel_power(
                    "main", on
                ),
                MAIN_LIGHT_ON,
                icon="mdi:ceiling-light",
                cancel_running=False,
                card=CARD_LIGHTING,
            ),
            ControllerSwitchSpec(
                "stagehands_mood_light",
                "stagehands_mood_light",
                lambda c, on: require_controller(c, StagehandsController).set_channel_power(
                    "mood", on
                ),
                MOOD_LIGHT_ON,
                icon="mdi:led-strip-variant",
                cancel_running=False,
                card=CARD_LIGHTING,
            ),
        ]
        if self.model.has_head_light:
            specs.append(
                ControllerSwitchSpec(
                    "stagehands_head_light",
                    "stagehands_head_light",
                    lambda c, on: require_controller(c, StagehandsController).set_channel_power(
                        "head", on
                    ),
                    HEAD_LIGHT_ON,
                    icon="mdi:lightbulb-outline",
                    cancel_running=False,
                    card=CARD_LIGHTING,
                )
            )
        return tuple(specs)

    @property
    def controller_number_specs(self) -> tuple[ControllerNumberSpec, ...]:
        specs = [
            ControllerNumberSpec(
                "stagehands_main_light_brightness",
                "stagehands_main_light_brightness",
                MAIN_LIGHT_BRIGHTNESS,
                0,
                100,
                1,
                lambda c, value: require_controller(
                    c, StagehandsController
                ).set_channel_brightness("main", int(value)),
                native_unit_of_measurement=PERCENTAGE,
                cancel_running=False,
                card=CARD_LIGHTING,
            ),
            ControllerNumberSpec(
                "stagehands_mood_light_brightness",
                "stagehands_mood_light_brightness",
                MOOD_LIGHT_BRIGHTNESS,
                0,
                100,
                1,
                lambda c, value: require_controller(
                    c, StagehandsController
                ).set_channel_brightness("mood", int(value)),
                native_unit_of_measurement=PERCENTAGE,
                cancel_running=False,
                card=CARD_LIGHTING,
            ),
        ]
        if self.model.has_head_light:
            specs.append(
                ControllerNumberSpec(
                    "stagehands_head_light_brightness",
                    "stagehands_head_light_brightness",
                    HEAD_LIGHT_BRIGHTNESS,
                    0,
                    100,
                    1,
                    lambda c, value: require_controller(
                        c, StagehandsController
                    ).set_channel_brightness("head", int(value)),
                    native_unit_of_measurement=PERCENTAGE,
                    cancel_running=False,
                    card=CARD_LIGHTING,
                )
            )
        return tuple(specs)

    @property
    def controller_select_specs(self) -> tuple[ControllerSelectSpec, ...]:
        return (
            ControllerSelectSpec(
                "stagehands_mood_preset",
                "stagehands_mood_preset",
                MOOD_PRESET,
                app.MOOD_PRESET_OPTIONS,
                lambda c, option: require_controller(c, StagehandsController).set_mood_preset(
                    option
                ),
                cancel_running=False,
                card=CARD_LIGHT_MOOD,
            ),
        )

    @property
    def controller_button_specs(self) -> tuple[ControllerButtonSpec, ...]:
        return (
            ControllerButtonSpec(
                "stagehands_refresh_status",
                "Refresh status",
                lambda c: require_controller(c, StagehandsController).refresh_status(),
                "mdi:refresh",
                translation_key="stagehands_refresh_status",
                diagnostic=True,
                inspection=True,
                cancel_movement=False,
                entity_registry_enabled_default=False,
            ),
        )

    @property
    def controller_state_sensor_specs(self) -> tuple[ControllerStateSensorSpec, ...]:
        return (
            ControllerStateSensorSpec(
                "stagehands_fault",
                "stagehands_fault",
                FAULT,
                "mdi:alert-circle-outline",
                entity_registry_enabled_default=True,
                card=CARD_UTILITY,
                entity_category=None,
            ),
            ControllerStateSensorSpec(
                "stagehands_firmware",
                "stagehands_firmware",
                FIRMWARE,
                "mdi:chip",
            ),
            ControllerStateSensorSpec(
                "stagehands_registered_users",
                "stagehands_registered_users",
                REGISTERED_USERS,
                "mdi:account-multiple-outline",
            ),
        )

    @property
    def controller_state_binary_sensor_specs(self) -> tuple[ControllerStateBinarySensorSpec, ...]:
        return (
            ControllerStateBinarySensorSpec(
                "stagehands_emergency_stop",
                "stagehands_emergency_stop",
                EMERGENCY_STOP,
                None,
                entity_registry_enabled_default=True,
                card=CARD_UTILITY,
                device_class=BinarySensorDeviceClass.SAFETY,
                entity_category=None,
            ),
        )

    # ---- Unsupported Bed-Section Methods ----

    async def _no_section(self) -> None:
        raise self.not_supported("bed sections")

    move_head_up = move_head_down = move_back_up = move_back_down = _no_section
    move_legs_up = move_legs_down = move_feet_up = move_feet_down = _no_section
    move_head_stop = move_back_stop = move_legs_stop = move_feet_stop = _no_section
    preset_flat = _no_section

    async def preset_memory(self, memory_num: int) -> None:
        raise self.not_supported("memory presets")

    program_memory = preset_memory


async def build_controller(ctx: BuildContext) -> StagehandsController:
    """Create a Stagehands controller for the configured or detected model."""
    ble_name = (
        ctx.data.get(CONF_BLE_DEVICE_NAME)
        or ctx.advertisement_local_name
        or ctx.advertisement_name
        or ctx.live_device_name
    )
    model = app.resolve_model(
        ctx.variant,
        ble_name if isinstance(ble_name, str) else None,
    )
    return StagehandsController(
        ctx.coordinator, model, manufacturer_data=ctx.manufacturer_data
    )
