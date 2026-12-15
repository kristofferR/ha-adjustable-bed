"""Admission for opt-in Keeson apps whose GATT roles must be checked live."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from bluetooth_data_tools import parse_advertisement_data
from homeassistant.components import bluetooth

from ..beds.bluez_write import native_bluez_backend
from ..beds.proxy_write import esphome_peer
from ..bluetooth_freshness import async_check_advertisement, has_fresh_advertisement_timestamp
from ..bluetooth_transport import (
    client_source,
    client_uses_esphome_proxy,
    client_uses_hci_management,
)
from ..codec import keeson
from ..const import (
    BED_TYPE_GARDAFLEX,
    BED_TYPE_HUGEL,
    BED_TYPE_LUFFABENZPRO3,
    BED_TYPE_OKIN_COWAY,
    BED_TYPE_SHERWOOD,
    BED_TYPE_SMARTREST,
    BED_TYPE_SOFLIER,
    BED_TYPE_TEMPUR_CHINA,
    BED_TYPE_TITAN_ENSO,
    CONF_GARDAFLEX_CONFIRMED_ADDRESS,
    CONF_HUGEL_CONFIRMED_ADDRESS,
    CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS,
    CONF_OKIN_COWAY_CONFIRMED_ADDRESS,
    CONF_SHERWOOD_CONFIRMED_ADDRESS,
    CONF_SMARTREST_CONFIRMED_ADDRESS,
    CONF_SOFLIER_RECEIVER_CONFIRMED,
    CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS,
    CONF_TITAN_ENSO_CONFIRMED_ADDRESS,
    KEESON_BASE_NOTIFY_CHAR_UUID,
    KEESON_BASE_SERVICE_UUID,
    KEESON_BASE_WRITE_CHAR_UUID,
)
from ..errors import (
    BedNotConnectedError,
    SherwoodManagementBackendError,
    SherwoodProxyResponseError,
    SmartrestManagementBackendError,
)
from .smartrest import NAME_FRAGMENT
from .tempur_china import matches_device_name

if TYPE_CHECKING:
    from bleak import BleakClient
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from bleak.backends.characteristic import BleakGATTCharacteristic
    from bleak_esphome.backend.client import ESPHomeClient
    from homeassistant.core import HomeAssistant

REFRESH_MS: Final = 100
TAP_MS: Final = 100
CLOCK_SETTLE_S: Final = 0.5


def _bleak_error(message: str) -> Exception:
    from bleak.exc import BleakError

    return BleakError(message)


@dataclass(frozen=True, slots=True)
class Roles:
    writer: BleakGATTCharacteristic
    response: bool
    receiver: BleakGATTCharacteristic | None = None


@dataclass(frozen=True, slots=True)
class Receiver:
    label: str
    prefixes: tuple[str, ...]
    confirmation_key: str
    confirmation_matches: Callable[[object, str], bool]
    name_fragment: str | None = None
    notification_role: bool = True
    strict_path: bool = False
    management_backend_error: Callable[[], BedNotConnectedError] | None = None
    proxy_response_writes: bool = False

    @property
    def bounded_writes(self) -> bool:
        return self.management_backend_error is not None

    def is_confirmed(self, data: Mapping[str, object], address: str) -> bool:
        return self.confirmation_matches(data.get(self.confirmation_key), address)

    def require_confirmation(self, confirmed: bool) -> None:
        if not confirmed:
            raise _bleak_error(f"{self.label} owner confirmation is required")

    def require_candidate(self, hass: HomeAssistant, address: str) -> None:
        """Require a fresh, connectable advertisement and any proven app name rule."""
        info = bluetooth.async_last_service_info(hass, address, connectable=True)
        if not self.prefixes and self.name_fragment is None:
            if (
                info is None
                or not info.connectable
                or info.address.upper() != address.upper()
                or not async_check_advertisement(hass, address, connectable_only=True).is_fresh
            ):
                raise BedNotConnectedError
            return
        raw = getattr(info, "raw", None)
        # BlueZ can carry an old local name forward on a fresh RSSI-only update.
        name = (parse_advertisement_data((raw,)).local_name or "") if isinstance(raw, bytes) else ""
        if self.name_fragment is not None:
            if (
                info is None
                or not info.connectable
                or info.address.upper() != address.upper()
                or not has_fresh_advertisement_timestamp(info)
                or self.name_fragment not in name
            ):
                raise _bleak_error(
                    f"{self.label} requires a fresh Bluetooth name containing {self.name_fragment}"
                )
            return
        if (
            info is None
            or not info.connectable
            or info.address.upper() != address.upper()
            or not async_check_advertisement(hass, address, connectable_only=True).is_fresh
            or not name.lower().startswith(self.prefixes)
        ):
            raise _bleak_error(
                f"{self.label} requires a fresh Bluetooth name starting with {' or '.join(self.prefixes)}"
            )

    def require_peer(self, client: BleakClient, address: str) -> None:
        """Check the connected peer before accepting its roles or clearing its cache."""
        if not client.is_connected or client.address.upper() != address.upper():
            raise _bleak_error(f"{self.label} could not verify the connected Bluetooth address")

    def require_route(self, client: BleakClient, expected_source: str | None) -> None:
        """Reject a known route change during qualification."""
        actual_source = client_source(client)
        if expected_source and actual_source and actual_source != expected_source:
            raise _bleak_error(f"{self.label} Bluetooth adapter changed during verification")

    def resolve_roles(self, client: BleakClient, address: str) -> Roles:
        """Resolve exact roles from a fresh table, regardless of their parent services."""
        self.require_peer(client, address)
        if self.management_backend_error is not None and client_uses_hci_management(client):
            # The management ATT queue can wait or retry past command admission.
            raise self.management_backend_error()
        writers = []
        receivers = []
        for service in client.services:
            for characteristic in service.characteristics:
                uuid = characteristic.uuid.lower()
                if uuid == KEESON_BASE_WRITE_CHAR_UUID:
                    writers.append(characteristic)
                elif uuid == KEESON_BASE_NOTIFY_CHAR_UUID:
                    receivers.append(characteristic)
        if len(writers) != 1:
            raise _bleak_error(f"{self.label} requires exactly one FFE9 characteristic")
        if self.notification_role and len(receivers) != 1:
            raise _bleak_error(f"{self.label} requires exactly one FFE4 characteristic")
        writer = writers[0]
        with_response = "write" in writer.properties
        without_response = "write-without-response" in writer.properties
        if with_response == without_response:
            raise _bleak_error(f"{self.label} requires one unambiguous FFE9 write mode")
        return Roles(writer, with_response, receivers[0] if self.notification_role else None)


class _SherwoodReceiver(Receiver):
    def resolve_roles(self, client: BleakClient, address: str) -> Roles:
        roles = super().resolve_roles(client, address)
        # ESPHome matches replies by address and handle. A late start reply
        # can therefore satisfy the release write on the same characteristic.
        if roles.response and client_uses_esphome_proxy(client):
            raise SherwoodProxyResponseError
        return roles


def confirmed_address(answer: object, address: str) -> bool:
    return isinstance(answer, str) and answer.strip().upper() == address.upper()


@dataclass(frozen=True, slots=True, kw_only=True)
class HugelRoles(Roles):
    notifier: BleakGATTCharacteristic
    backend: BleakClientBlueZDBus | None
    proxy: ESPHomeClient | None


class HugelReceiver(Receiver):
    """Admit the selected address with exact GATT roles on BlueZ or ESPHome."""

    def require_candidate(self, hass: HomeAssistant, address: str) -> None:
        if not async_check_advertisement(hass, address, connectable_only=True).is_fresh:
            raise BedNotConnectedError

    def require_route(self, client: BleakClient, expected_source: str | None) -> None:
        super().require_route(client, expected_source)
        if native_bluez_backend(client) is None and esphome_peer(client, client.address) is None:
            raise BedNotConnectedError("hugel_native_bluez")

    def resolve_roles(self, client: BleakClient, address: str) -> HugelRoles:
        self.require_peer(client, address)
        backend = native_bluez_backend(client)
        proxy = esphome_peer(client, address)
        if backend is None and proxy is None:
            raise BedNotConnectedError("hugel_native_bluez")

        def role(service_uuid: str, char_uuid: str) -> BleakGATTCharacteristic | None:
            services = [service for service in client.services if service.uuid == service_uuid]
            if len(services) != 1:
                return None
            matches = [char for char in services[0].characteristics if char.uuid == char_uuid]
            return matches[0] if len(matches) == 1 else None

        writer = role(keeson.JALON_WRITE_SERVICE, keeson.JALON_WRITE)
        notifier = role(keeson.JALON_NOTIFY_SERVICE, keeson.JALON_NOTIFY)
        if (
            writer is None or "write" not in writer.properties
            or notifier is None or not {"notify", "indicate"}.intersection(notifier.properties)
        ):
            raise BedNotConnectedError("hugel_gatt_roles")
        return HugelRoles(writer, True, notifier=notifier, backend=backend, proxy=proxy)


HUGEL_RECEIVER: Final = HugelReceiver(
    "Hugel / Motion Plus", (), CONF_HUGEL_CONFIRMED_ADDRESS, confirmed_address, strict_path=True,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class TitanRoles(Roles):
    notify: BleakGATTCharacteristic | None


class TitanReceiver(Receiver):
    """An owner-selected address and live roles, with no advertised identity rule."""

    def require_confirmation(self, confirmed: bool) -> None:
        if not confirmed:
            raise BedNotConnectedError("titan_enso_receiver")

    def require_candidate(self, hass: HomeAssistant, address: str) -> None:
        info = bluetooth.async_last_service_info(hass, address, connectable=True)
        if (
            info is None
            or not info.connectable
            or info.address.upper() != address.upper()
            or not has_fresh_advertisement_timestamp(info)
        ):
            raise BedNotConnectedError("titan_enso_receiver")

    def require_peer(self, client: BleakClient, address: str) -> None:
        if not client.is_connected or client.address.upper() != address.upper():
            raise BedNotConnectedError("titan_enso_receiver")

    def require_route(self, client: BleakClient, expected_source: str | None) -> None:
        actual_source = client_source(client)
        if expected_source and actual_source and actual_source != expected_source:
            raise BedNotConnectedError("titan_enso_receiver")

    def resolve_roles(self, client: BleakClient, address: str) -> TitanRoles:
        self.require_peer(client, address)
        if client_uses_hci_management(client):
            raise BedNotConnectedError("titan_enso_management_backend")
        writers: list[BleakGATTCharacteristic] = []
        receivers: list[BleakGATTCharacteristic] = []
        for service in client.services:
            for char in service.characteristics:
                if char.uuid.lower() == KEESON_BASE_WRITE_CHAR_UUID:
                    writers.append(char)
                elif char.uuid.lower() == KEESON_BASE_NOTIFY_CHAR_UUID:
                    receivers.append(char)
        if len(writers) != 1 or not receivers:
            raise BedNotConnectedError("titan_enso_gatt")
        writer = writers[0]
        if not {"write", "write-without-response"}.intersection(writer.properties):
            raise BedNotConnectedError("titan_enso_gatt")
        response = "write" in writer.properties
        if client_uses_esphome_proxy(client):
            # Proxy write replies match only address and handle. A start reply
            # arriving after timeout could otherwise satisfy the release write.
            if "write-without-response" not in writer.properties:
                raise BedNotConnectedError("titan_enso_proxy_write")
            response = False
        # FFE4 presence is part of the app's gate. Feedback itself is optional
        # and only used when the live table identifies an unambiguous source.
        notify = (
            receivers[0]
            if len(receivers) == 1 and {"notify", "indicate"}.intersection(receivers[0].properties)
            else None
        )
        return TitanRoles(writer, response, notify=notify)


TITAN_RECEIVER: Final = TitanReceiver(
    "Titan by Enso", (), CONF_TITAN_ENSO_CONFIRMED_ADDRESS, confirmed_address, strict_path=True,
)


@dataclass(frozen=True, slots=True, kw_only=True)
class _ServiceScopedReceiver(Receiver):
    """The Android default write mode on FFE9 under FFE5, with optional alarm feedback."""

    gatt_error: str
    proxy_error: str

    def resolve_roles(self, client: BleakClient, address: str) -> Roles:
        self.require_peer(client, address)
        if self.management_backend_error is not None and client_uses_hci_management(client):
            raise self.management_backend_error()

        def role(service_uuid: str, char_uuid: str) -> BleakGATTCharacteristic | None:
            services = [s for s in client.services if s.uuid.lower() == service_uuid]
            if len(services) != 1:
                return None
            matches = [c for c in services[0].characteristics if c.uuid.lower() == char_uuid]
            return matches[0] if len(matches) == 1 else None

        writer = role(keeson.JALON_WRITE_SERVICE, keeson.JALON_WRITE)
        if writer is None or not {"write", "write-without-response"}.intersection(writer.properties):
            raise BedNotConnectedError(self.gatt_error)
        if client_uses_esphome_proxy(client) and esphome_peer(client, address) is None:
            raise BedNotConnectedError(self.proxy_error)
        notify = role(keeson.JALON_NOTIFY_SERVICE, keeson.JALON_NOTIFY) if self.notification_role else None
        if notify is not None and not {"notify", "indicate"}.intersection(notify.properties):
            notify = None
        return Roles(writer, "write-without-response" not in writer.properties, notify)


LUFFABENZPRO3_RECEIVER: Final = _ServiceScopedReceiver(
    "LUFFABENZPRO3", (), CONF_LUFFABENZPRO3_CONFIRMED_ADDRESS, confirmed_address,
    notification_role=False, strict_path=True,
    management_backend_error=lambda: BedNotConnectedError("luffabenzpro3_management_backend"),
    proxy_response_writes=True, gatt_error="luffabenzpro3_gatt", proxy_error="luffabenzpro3_proxy_write",
)
OKIN_COWAY_RECEIVER: Final = _ServiceScopedReceiver(
    "OKIN motion Bed (Coway)", (), CONF_OKIN_COWAY_CONFIRMED_ADDRESS, confirmed_address,
    strict_path=True, proxy_response_writes=True,
    management_backend_error=lambda: BedNotConnectedError("okin_coway_management_backend"),
    gatt_error="okin_coway_gatt", proxy_error="okin_coway_proxy_write",
)


class _TempurChinaReceiver(Receiver):
    """Bind the app-confirmed receiver to a live writer with the Android default mode."""

    @property
    def bounded_writes(self) -> bool:
        return True

    def require_confirmation(self, confirmed: bool) -> None:
        if not confirmed:
            raise BedNotConnectedError("tempur_china_receiver")

    def require_candidate(self, hass: HomeAssistant, address: str) -> None:
        info = bluetooth.async_last_service_info(hass, address, connectable=True)
        if (
            info is None
            or not info.connectable
            or info.address.upper() != address.upper()
            or not has_fresh_advertisement_timestamp(info)
            or not matches_device_name(info.device.name)
        ):
            raise BedNotConnectedError("tempur_china_receiver")

    def require_route(self, client: BleakClient, expected_source: str | None) -> None:
        if expected_source is not None and client_source(client) != expected_source:
            raise BedNotConnectedError("tempur_china_route")

    def resolve_roles(self, client: BleakClient, address: str) -> Roles:
        self.require_peer(client, address)
        proxy = client_uses_esphome_proxy(client)
        if not proxy and native_bluez_backend(client) is None:
            raise BedNotConnectedError("tempur_china_route")
        services = [service for service in client.services if service.uuid.lower() == KEESON_BASE_SERVICE_UUID]
        if len(services) != 1:
            raise BedNotConnectedError("tempur_china_gatt")
        writers = [char for char in services[0].characteristics if char.uuid.lower() == KEESON_BASE_WRITE_CHAR_UUID]
        if len(writers) != 1:
            raise BedNotConnectedError("tempur_china_gatt")
        writer = writers[0]
        # Android initializes a characteristic with Write Command when both modes are present.
        response = "write-without-response" not in writer.properties
        if response and "write" not in writer.properties:
            raise BedNotConnectedError("tempur_china_gatt")
        if proxy and response:
            # ESPHome matches write responses by address and handle alone.
            raise BedNotConnectedError("tempur_china_proxy_write")
        return Roles(writer, response)


TEMPUR_CHINA_RECEIVER: Final = _TempurChinaReceiver(
    "Tempur China", (), CONF_TEMPUR_CHINA_CONFIRMED_ADDRESS, confirmed_address,
    notification_role=False, strict_path=True,
)


RECEIVERS: Final = {
    BED_TYPE_HUGEL: HUGEL_RECEIVER,
    BED_TYPE_OKIN_COWAY: OKIN_COWAY_RECEIVER,
    BED_TYPE_LUFFABENZPRO3: LUFFABENZPRO3_RECEIVER,
    BED_TYPE_TEMPUR_CHINA: TEMPUR_CHINA_RECEIVER,
    BED_TYPE_TITAN_ENSO: TITAN_RECEIVER,
    BED_TYPE_SOFLIER: Receiver(
        "Soflier", ("base-", "smb-"), CONF_SOFLIER_RECEIVER_CONFIRMED,
        lambda answer, _address: answer is True,
    ),
    BED_TYPE_GARDAFLEX: Receiver(
        "Gardaflex", ("base-",), CONF_GARDAFLEX_CONFIRMED_ADDRESS, confirmed_address,
        strict_path=True,
    ),
    BED_TYPE_SMARTREST: Receiver(
        "Smartrest Motion Bed", (), CONF_SMARTREST_CONFIRMED_ADDRESS, confirmed_address,
        name_fragment=NAME_FRAGMENT, notification_role=False, strict_path=True,
        management_backend_error=SmartrestManagementBackendError,
    ),
    BED_TYPE_SHERWOOD: _SherwoodReceiver(
        "Sherwood Bedding", (), CONF_SHERWOOD_CONFIRMED_ADDRESS, confirmed_address,
        strict_path=True,
        management_backend_error=SherwoodManagementBackendError,
    ),
}
