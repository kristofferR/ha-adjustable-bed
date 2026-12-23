"""Execute recorded session hooks with the scanner and transport supplied in the file."""

from __future__ import annotations

import asyncio
import inspect
from contextlib import ExitStack
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from scripts.wire_inputs import StartupStep

DEFAULT_START = ("async_discover_capabilities", "start_notify")
_SESSION_HOOKS = {"async_on_connect", "async_read_device_info", "async_after_connect"}
_DIRECT_HOOKS = {
    "async_discover_capabilities",
    "async_refresh_diagnostics",
    "discover_features",
    "send_pin",
    "start_keepalive",
    "query_config",
    "sync_clock",
    "query_alarm",
}


def bluez(client: Any, writers: dict[str, bool | None], *, adapter: str = "hci0") -> str:
    """Expose BlueZ write paths. Null permits both WriteValue modes."""
    from bleak.backends.bluezdbus.client import BleakClientBlueZDBus
    from dbus_fast import MessageType

    device = f"/org/bluez/{adapter}/dev_{client.address.replace(':', '_')}"
    targets = {}
    for uuid, expected in writers.items():
        if (char := client.services.get_characteristic(uuid)) is not None:
            path = f"{device}/char{char.handle:04x}"
            char.obj = (path,)
            targets[path] = char, expected

    async def call(message: Any) -> Any:
        char, expected = targets[message.path]
        mode = message.body[1]["type"].value
        if mode not in {"request", "command"} or (
            expected is not None and expected != (mode == "request")
        ):
            raise ValueError(f"unexpected BlueZ write mode: {mode}")
        await client.write_gatt_char(char, message.body[0], response=mode == "request")
        return SimpleNamespace(error_name=None, message_type=MessageType.METHOD_RETURN, body=[])

    client._backend = Mock(
        spec=BleakClientBlueZDBus,
        _device_path=device,
        _bus=SimpleNamespace(call=call),
    )
    return device


def _adapter(stack: ExitStack, coordinator: Any, settings: dict) -> None:
    from custom_components.adjustable_bed import bluetooth_bond

    client = coordinator.client
    source, adapter = settings["source"], settings["adapter"]
    adapter_path = f"/org/bluez/{adapter}"
    device = bluez(client, {settings["write"]: None}, adapter=adapter)
    client._connected_scanner = SimpleNamespace(source=source)
    coordinator.hass.bluetooth_scanners[source] = SimpleNamespace(
        source=source,
        adapter=adapter,
        details=SimpleNamespace(scanner_type="usb"),
    )
    objects = {
        adapter_path: {"org.bluez.Adapter1": {"Address": source}},
        device: {
            "org.bluez.Device1": {
                "Address": client.address,
                "Adapter": adapter_path,
                "Connected": True,
            }
        },
    }
    tx = client.services.get_characteristic(settings["notify"])
    tx.descriptors.append(SimpleNamespace(uuid=settings["cccd"]))
    stack.enter_context(
        patch.object(bluetooth_bond, "_async_managed_objects", AsyncMock(return_value=objects))
    )


def scanner_devices_by_address(
    hass: Any, address: str, connectable: bool = True,
) -> list[SimpleNamespace]:
    """Expose recorded sightings to controllers that query a scanner after startup."""
    sightings = []
    for scanner in getattr(hass, "bluetooth_scanners", {}).values():
        # A BlueZ adapter used for bonding need not have seen an advertisement.
        if not hasattr(scanner, "serialize_discovered_devices") or (
            connectable and not scanner.connectable
        ):
            continue
        devices = scanner.serialize_discovered_devices().discovered_device_advertisement_datas
        if (pair := devices.get(address.upper())) is not None:
            device, advertisement = pair
            sightings.append(SimpleNamespace(
                scanner=scanner, ble_device=device, advertisement=advertisement,
            ))
    return sightings


def last_service_info(hass: Any, address: str, connectable: bool = True) -> Any:
    """Keep a recorded data advertisement available for post-connect actions."""
    info = getattr(hass, "wire_service_info", None)
    if info is None or info.address != address or (connectable and not info.connectable):
        return None
    return info


def _scanner(stack: ExitStack, coordinator: Any, settings: dict, advertisement: str | None) -> None:
    from homeassistant.components import bluetooth

    from custom_components.adjustable_bed.bluetooth_freshness import advertisement_time_marker

    client = coordinator.client
    backend = settings["backend"]
    if backend == "bluez":
        _adapter(stack, coordinator, settings)
        return
    if backend in {"esphome", "esphome_client"}:
        from bleak_esphome.backend.client import ESPHomeClient

        client._backend = Mock(
            spec=ESPHomeClient,
            _client=object(),
            _source=settings.get("source"),
            _address_as_int=int(coordinator.address.replace(":", ""), 16),
        )
        if backend == "esphome_client":
            return

    address, source = coordinator.address, settings["source"]
    raw = bytes.fromhex(advertisement) if advertisement is not None else None
    if backend == "service_info":
        info = SimpleNamespace(
            address=address,
            device=SimpleNamespace(address=address),
            source=source,
            connectable=settings["connectable"],
            rssi=settings["rssi"],
            raw=raw,
            manufacturer_data={int(k): bytes.fromhex(v) for k, v in settings.get("manufacturer_data", {}).items()},
            service_data={k: bytes.fromhex(v) for k, v in settings.get("service_data", {}).items()},
            time=advertisement_time_marker(),
        )
        if info.manufacturer_data or info.service_data:
            coordinator.hass.wire_service_info = info
        else:
            stack.enter_context(patch.object(coordinator.hass, "wire_service_info", info, create=True))
            stack.enter_context(patch.object(bluetooth, "async_last_service_info", last_service_info))
        return
    if backend not in {"adapter", "esphome"} or raw is None:
        raise ValueError("unknown scanner backend or missing advertisement")
    device = SimpleNamespace(address=address, name=settings.get("name"))
    scanner = SimpleNamespace(
        source=source,
        connectable=settings["connectable"],
        serialize_discovered_devices=lambda: SimpleNamespace(
            discovered_device_advertisement_datas={
                address: (device, SimpleNamespace(rssi=settings["rssi"])),
            },
            discovered_device_timestamps={address: advertisement_time_marker()},
            discovered_device_raw={address: raw},
        ),
    )
    client._connected_scanner = scanner
    if coordinator.hass is not None:
        coordinator.hass.bluetooth_scanners[source] = scanner
    stack.enter_context(patch.object(bluetooth, "async_scanner_by_source", return_value=scanner))


async def run(
    controller: Any,
    steps: list[StartupStep],
    scanner: dict | None,
    advertisement: str | None,
) -> None:
    """Run hooks in order. A hook may subscribe via the real session callback."""
    coordinator = controller._coordinator
    client = coordinator.client

    async def subscribe() -> None:
        await controller.start_notify(coordinator.position)

    async def already_subscribed() -> None:
        pass

    session = SimpleNamespace(
        client=client,
        address=coordinator.address,
        hass=coordinator.hass,
        is_current=lambda: coordinator.client is client and client.is_connected,
        async_start_notify=subscribe,
        async_require_native_bond=lambda: client.pair(),
        store_device_info=lambda *_, **__: None,
        persist_capability_snapshot=lambda **_: None,
    )
    with ExitStack() as stack:
        if scanner is not None:
            _scanner(stack, coordinator, scanner, advertisement)
        for step in steps:
            if isinstance(step, dict):
                if (
                    set(step) != {"wait_ms"}
                    or type(step["wait_ms"]) is not int
                    or step["wait_ms"] <= 0
                ):
                    raise ValueError("invalid virtual startup wait")
                await asyncio.sleep(step["wait_ms"] / 1000)
            elif step == "homelink_setup":
                from custom_components.adjustable_bed.beds.homelink.transport import Session
                from custom_components.adjustable_bed.profiles.homelink import Target

                data = coordinator.entry.data
                radio = Session(
                    Target(
                        coordinator.address,
                        "local",
                        data["homelink_address"],
                        bytes.fromhex(data["homelink_key"]),
                    ),
                    client,
                )
                client.receive_advertisement = radio.receive
                controller.session = radio
                if "homelink_did" in data:
                    pending = await radio.discover()
                    if (
                        pending is None
                        or pending.did.hex() != data["homelink_did"]
                        or not await radio.register(pending)
                    ):
                        raise ValueError("registration failed")
                if not await radio.query(setup=True):
                    raise ValueError("no setup reply")
            elif step == "start_notify":
                await subscribe()
            elif step == "settle_notifications":
                await asyncio.sleep(0)
            elif step == "next_generation":
                coordinator.connection_generation += 1
            elif step == "await_startup":
                if (task := controller._startup_task) is not None:
                    await task
            elif step == "await_optional":
                if (task := controller._optional_task) is not None:
                    await task
            elif step in _SESSION_HOOKS:
                await getattr(controller, step)(session)
            elif step in {"async_on_connect:none", "async_after_connect:none"}:
                await getattr(controller, step.removesuffix(":none"))(None)
            elif step == "async_on_connect:subscribed":
                await controller.async_on_connect(
                    SimpleNamespace(async_start_notify=already_subscribed)
                )
            elif step in _DIRECT_HOOKS:
                result = getattr(controller, step)()
                if inspect.isawaitable(result):
                    result = await result
                if step == "discover_features" and result is False:
                    raise ConnectionError("receiver discovery did not complete")
            else:
                raise ValueError(f"unknown startup hook {step!r}")
